"""ตาราง Excel/CSV ใน DuckDB + ตัวกัน SQL ให้ LLM อ่านได้อย่างเดียว"""
from __future__ import annotations

import re
import threading
from pathlib import Path

import duckdb
import pandas as pd

from .config import settings

_lock = threading.Lock()

FORBIDDEN = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|ATTACH|DETACH|COPY|CREATE|EXEC|EXPORT|IMPORT"
    r"|INSTALL|LOAD|PRAGMA|SET|CALL|read_\w+|glob|sniff_csv|parquet_\w+|query_table)\b",
    re.IGNORECASE,
)


def _conn():
    return duckdb.connect(str(settings.duckdb_path))


def _init(con) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS doc_tables (
        table_name VARCHAR PRIMARY KEY, doc_id VARCHAR, source VARCHAR, sheet VARCHAR,
        columns VARCHAR, n_rows INTEGER, groups VARCHAR)""")


def _safe_name(doc_id: str, sheet: str, index: int = 0) -> str:
    """ชื่อตารางต้องไม่ซ้ำ: ใส่ลำดับชีตเสมอ เพราะชื่อชีตภาษาไทยแปลงเป็น ASCII แล้วเหลือแต่ "_" ซ้ำกันได้"""
    ascii_part = re.sub(r"_+", "_", re.sub(r"[^0-9a-zA-Z_]", "_", sheet)).strip("_").lower()[:24]
    doc = re.sub(r"[^0-9a-zA-Z]", "", doc_id)[:8].lower()
    return f"t_{doc}_{index + 1}" + (f"_{ascii_part}" if ascii_part else "")


def _csv_utf8(path: Path) -> Path:
    """DuckDB อ่านได้แค่ UTF-8 (มี/ไม่มี BOM) ถ้าไฟล์เป็น TIS-620/cp874 (พบบ่อยใน data.go.th) แปลงเป็น UTF-8 ก่อน"""
    raw = path.read_bytes()
    try:
        raw.decode("utf-8")
        return path
    except UnicodeDecodeError:
        out = settings.data_dir / f"_utf8_{path.name}"
        out.write_bytes(raw.decode("cp874").encode("utf-8"))
        return out


def _numify(con, table: str) -> None:
    """คอลัมน์ข้อความที่ทุกค่าเป็นตัวเลขมีคอมมา ("12,500,000.50") แปลงเป็น DOUBLE"""
    for col, typ, *_ in con.execute(f'DESCRIBE "{table}"').fetchall():
        if typ != "VARCHAR":
            continue
        bad, good = con.execute(
            f'SELECT count(*) FILTER (WHERE NOT regexp_full_match(trim("{col}"), \'-?[0-9,]+(\\.[0-9]+)?\')), '
            f'count(*) FILTER (WHERE regexp_full_match(trim("{col}"), \'-?[0-9,]+(\\.[0-9]+)?\')) '
            f'FROM "{table}" WHERE "{col}" IS NOT NULL AND trim("{col}") <> \'\'').fetchone()
        if good and not bad:
            con.execute(f'ALTER TABLE "{table}" ALTER "{col}" TYPE DOUBLE USING '
                        f'CAST(NULLIF(replace(trim("{col}"), \',\', \'\'), \'\') AS DOUBLE)')


def load_tabular(path: Path, doc_id: str) -> tuple[list[str], str]:
    """เก็บทุกชีตเป็นตาราง คืน (ชื่อตาราง, ข้อความสรุปไว้ทำ index)
    .xlsx: openpyxl แก้ merged cells + หัวตารางหลายชั้นก่อน · .csv: DuckDB read_csv_auto (UTF-8 / BOM / cp874)"""
    from .xlsx_clean import read_workbook

    ext = path.suffix.lower()
    sheets = {} if ext == ".csv" else (read_workbook(path) if ext == ".xlsx" else pd.read_excel(path, sheet_name=None))
    names, lines = [], [f"# ไฟล์ตาราง {path.name}"]
    with _lock, _conn() as con:
        _init(con)
        if ext == ".csv":
            src = _csv_utf8(path)
            name = _safe_name(doc_id, "data")
            con.execute(f"CREATE OR REPLACE TABLE \"{name}\" AS SELECT * FROM read_csv_auto(?, header=true)", [str(src)])
            _numify(con, name)
            sheets = {"data": con.execute(f'SELECT * FROM "{name}" LIMIT 300').fetchdf()}
            sheets["data"].attrs["table"] = name
            sheets["data"].attrs["rows"] = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        for i, (sheet, df) in enumerate(sheets.items()):
            name = df.attrs.get("table") or _safe_name(doc_id, str(sheet), i)
            if df.empty and not df.attrs.get("table"):
                continue
            df.columns = [str(c) for c in df.columns]
            if not df.attrs.get("table"):
                con.register("df_in", df)
                con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM df_in')
                con.unregister("df_in")
            names.append(name)
            # แปลงแต่ละแถวเป็นประโยค "คอลัมน์: ค่า" ให้ค้นด้วยความหมายเจอ (ตาราง Markdown ดิบ reranker ให้คะแนนต่ำ)
            # ตารางใหญ่เก็บแค่ 300 แถวแรกไว้ค้น ส่วนการคำนวณจริงใช้ SQL กับตารางเต็มใน DuckDB
            row_text = "\n\n".join(
                f"{sheet} · " + ", ".join(f"{c}: {v}" for c, v in r.items() if pd.notna(v))
                for r in df.head(300).to_dict("records"))
            n_rows = df.attrs.get("rows", len(df))
            lines.append(f"## ชีต {sheet} (ตาราง {name}, {n_rows} แถว)\nคอลัมน์: {', '.join(df.columns)}\n\n{row_text}")
    return names, "\n\n".join(lines)


def register(names: list[str], doc_id: str, source: str, groups: list[str]) -> None:
    with _lock, _conn() as con:
        _init(con)
        for n in names:
            cols = [r[0] for r in con.execute(f'DESCRIBE "{n}"').fetchall()]
            rows = con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
            con.execute("INSERT OR REPLACE INTO doc_tables VALUES (?, ?, ?, ?, ?, ?, ?)",
                        [n, doc_id, source, n.split("_", 2)[-1], ", ".join(cols), rows, ",".join(groups)])


def drop_for_doc(doc_id: str) -> None:
    with _lock, _conn() as con:
        _init(con)
        for (n,) in con.execute("SELECT table_name FROM doc_tables WHERE doc_id = ?", [doc_id]).fetchall():
            con.execute(f'DROP TABLE IF EXISTS "{n}"')
        con.execute("DELETE FROM doc_tables WHERE doc_id = ?", [doc_id])


def tables_for(doc_id: str, groups: list[str]) -> list[dict]:
    """ตารางของเอกสารนี้ ที่ผู้ใช้กลุ่มนี้มีสิทธิ์เห็น"""
    with _lock, _conn() as con:
        _init(con)
        rows = con.execute("SELECT table_name, source, columns, n_rows, groups FROM doc_tables WHERE doc_id = ?",
                           [doc_id]).fetchall()
    # groups ["*"] = ผู้เรียกกรองสิทธิ์มาแล้ว (เช่น E2 ส่ง sources ที่ผ่าน RBAC ของ Qdrant มา)
    return [{"table": r[0], "source": r[1], "columns": r[2], "rows": r[3]}
            for r in rows if groups == ["*"] or set(r[4].split(",")) & set(groups)]


def describe(table: str, sample_rows: int = 3) -> str:
    """ผล DESCRIBE + ตัวอย่างข้อมูล 3 แถวแรก ส่งให้ LLM ทุกครั้งที่เขียน SQL"""
    with _lock, duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
        cols = con.execute(f'DESCRIBE "{table}"').fetchall()
        df = con.execute(f'SELECT * FROM "{table}" LIMIT {int(sample_rows)}').fetchdf()
    lines = [f'ตาราง "{table}"', "คอลัมน์ (ชื่อ : ชนิด):"] + [f'  "{c[0]}" : {c[1]}' for c in cols]
    def cell(value) -> str:
        return "" if pd.isna(value) else str(value).replace("|", "\\|").replace("\n", " ")

    columns = [cell(column) for column in df.columns]
    rows = [[cell(value) for value in row] for row in df.itertuples(index=False, name=None)]
    markdown = "\n".join(
        ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
        + ["| " + " | ".join(row) + " |" for row in rows]
    )
    return "\n".join(lines) + f"\nตัวอย่าง {len(df)} แถวแรก:\n" + markdown


def run_readonly(sql: str, allowed_tables: list[str], limit: int = 200) -> tuple[list[str], list[list]]:
    """รัน SQL ที่ LLM เขียน: ต้องเป็น SELECT/WITH คำสั่งเดียว ไม่แตะไฟล์ และใช้เฉพาะตารางที่อนุญาต"""
    s = sql.strip().rstrip(";").strip()
    if ";" in s or not re.match(r"^(SELECT|WITH)\b", s, re.IGNORECASE) or FORBIDDEN.search(s):
        raise ValueError("SQL ไม่ผ่านเงื่อนไขอ่านอย่างเดียว")
    used = {t.lower() for t in re.findall(r'\b(t_[0-9a-z_]+)\b', s, re.IGNORECASE)}
    if not used or not used <= {t.lower() for t in allowed_tables}:
        raise ValueError("SQL อ้างถึงตารางที่ไม่มีสิทธิ์")
    with _lock, duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
        # LLM มักครอบชื่อคอลัมน์ด้วย '...' (กลายเป็นข้อความ) -> ถ้าตรงชื่อคอลัมน์จริง เปลี่ยนเป็น "..."
        colnames = {r[0] for t in used for r in con.execute(f'DESCRIBE "{t}"').fetchall()}
        s = re.sub(r"'([^']+)'", lambda m: f'"{m.group(1)}"' if m.group(1) in colnames else m.group(0), s)
        cur = con.execute(f"SELECT * FROM ({s}) AS q LIMIT {int(limit)}")
        cols = [d[0] for d in cur.description]
        return cols, [list(r) for r in cur.fetchall()]
