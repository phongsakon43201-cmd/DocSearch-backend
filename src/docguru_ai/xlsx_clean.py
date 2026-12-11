"""ทำความสะอาดชีต Excel ก่อนเข้า DuckDB (openpyxl, MIT)

1. ยกเลิก merged cells ทุกช่วง แล้วเติมค่ามุมซ้ายบนลงทุกช่องในช่วงนั้น (ทั้งแนวนอนและแนวตั้ง)
2. ตัดแถวชื่อรายงาน/แถวว่างด้านบน และแถว/คอลัมน์ว่างด้านท้าย
3. หัวตารางหลายชั้น (เช่น "ปี 2567" ครอบ "Q1, Q2") รวมเป็นชื่อคอลัมน์เดียวที่ไม่ซ้ำ "ปี 2567 - Q1"
4. แปลงคอลัมน์ตัวเลขที่เก็บเป็นข้อความ ("12,500.50") เป็นตัวเลขจริง
"""
from __future__ import annotations

import re

import pandas as pd

MAX_HEADER_ROWS = 3


def _is_num(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    return isinstance(v, str) and bool(re.fullmatch(r"\s*-?[\d,]+(\.\d+)?\s*", v)) and any(c.isdigit() for c in v)


def _filled(row) -> int:
    return sum(v is not None and str(v).strip() != "" for v in row)


def unmerge_fill(ws) -> None:
    for rng in list(ws.merged_cells.ranges):
        value = ws.cell(rng.min_row, rng.min_col).value
        ws.unmerge_cells(str(rng))
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                ws.cell(r, c).value = value


def clean_sheet(ws) -> pd.DataFrame:
    unmerge_fill(ws)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    while rows and _filled(rows[-1]) == 0:  # แถวว่างท้ายตาราง
        rows.pop()
    if not rows:
        return pd.DataFrame()
    width = max(len(r) for r in rows)
    rows = [r + [None] * (width - len(r)) for r in rows]
    keep = [c for c in range(width) if any(r[c] not in (None, "") for r in rows)]  # คอลัมน์ว่างทั้งคอลัมน์
    rows = [[r[c] for c in keep] for r in rows]
    width = len(keep)

    # แถวเริ่มหัวตาราง: แถวแรกที่มีค่าเกินครึ่งของความกว้าง และไม่ใช่แถวชื่อรายงาน (ค่าเดียวกันทั้งแถวจากการ merge)
    start = 0
    for i, r in enumerate(rows):
        vals = [v for v in r if v not in (None, "")]
        if len(vals) >= max(2, width // 2) and len({str(v) for v in vals}) > 1:
            start = i
            break
    # แถวหัวตาราง: แถวที่ไม่มีตัวเลข ต่อกันไม่เกิน 3 แถว (แถวแรกที่มีตัวเลขคือข้อมูล)
    end = start + 1
    while end < len(rows) and end - start < MAX_HEADER_ROWS and not any(_is_num(v) for v in rows[end]) \
            and end + 1 < len(rows):
        end += 1
    header_rows, data = rows[start:end], rows[end:]

    names, seen = [], {}
    for c in range(width):
        parts: list[str] = []
        for hr in header_rows:
            v = hr[c]
            s = "" if v is None else re.sub(r"\s+", " ", str(v)).strip()
            if s and s not in parts:
                parts.append(s)
        name = " - ".join(parts) or f"col_{c + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        names.append(name)

    df = pd.DataFrame([r for r in data if _filled(r)], columns=names)
    for col in df.columns:  # ข้อความตัวเลข -> ตัวเลข ถ้าค่าที่มีในคอลัมน์เป็นตัวเลขอย่างน้อย 90%
        s = df[col]
        nonnull = s.dropna()
        if len(nonnull) and not pd.api.types.is_numeric_dtype(s) and sum(_is_num(v) for v in nonnull) / len(nonnull) >= 0.9:
            df[col] = pd.to_numeric(s.map(lambda v: str(v).replace(",", "").strip() if v is not None else None),
                                    errors="coerce")
    return df


def read_workbook(path) -> dict[str, pd.DataFrame]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)  # ใช้ค่าที่คำนวณแล้ว ไม่ใช่สูตร
    return {ws.title: clean_sheet(ws) for ws in wb.worksheets if ws.max_row > 0}
