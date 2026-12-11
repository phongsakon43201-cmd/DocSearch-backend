"""Week 1 format coverage: .xlsx (merged cells + หัวตาราง 2 ชั้น), .csv (UTF-8-BOM / cp874), .md, .html"""
import duckdb
import importlib.util
import pytest
from pathlib import Path

from docguru_ai import index, parsing, tables
from docguru_ai.config import settings
from docguru_ai.xlsx_clean import clean_sheet


def _query(sql: str):
    with duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
        return con.execute(sql).fetchall()


# ---------------------------------------------------------------- xlsx
def test_xlsx_flattens_nested_headers_and_merged_cells(thai_financial_xlsx):
    from openpyxl import load_workbook

    df = clean_sheet(load_workbook(thai_financial_xlsx, data_only=True)["งบกำไรขาดทุน"])
    assert list(df.columns) == ["หมวด", "รายการ", "ปี 2567 - Q1", "ปี 2567 - Q2", "ปี 2568 - Q1", "ปี 2568 - Q2"]
    assert len(df) == 4  # ตัดแถวชื่อรายงาน แถวว่าง และแถวว่างท้ายตารางออกแล้ว
    assert df["หมวด"].tolist() == ["รายได้", "รายได้", "ค่าใช้จ่าย", "ค่าใช้จ่าย"]  # merge แนวตั้ง forward-fill
    assert df["ปี 2568 - Q2"].tolist() == [1525.75, 38, 1010, 171.25]


def test_xlsx_loads_into_duckdb_with_exact_numbers(thai_financial_xlsx):
    names, summary = tables.load_tabular(thai_financial_xlsx, "fixture01")
    assert len(names) == 2
    cols = [r[0] for r in _query(f'DESCRIBE "{names[0]}"')]
    assert None not in cols and all(c and not c.lower().startswith("unnamed") for c in cols)
    total = _query(f'SELECT SUM("ปี 2568 - Q1") FROM "{names[0]}" WHERE "หมวด" = \'รายได้\'')[0][0]
    assert total == 1452.5
    assert _query(f'SELECT "จำนวนพนักงาน" FROM "{names[1]}" WHERE "แผนก" = \'ไอที\'')[0][0] == 9
    assert "ปี 2567 - Q1" in summary


def test_xlsx_parse_route_is_duckdb(thai_financial_xlsx):
    p = parsing.parse(thai_financial_xlsx, "fixture02")
    assert p.route == "duckdb" and len(p.tables) == 2


# ---------------------------------------------------------------- csv
def test_csv_utf8_bom_header_is_clean(bom_csv):
    names, _ = tables.load_tabular(bom_csv, "fixture03")
    cols = [r[0] for r in _query(f'DESCRIBE "{names[0]}"')]
    assert cols[0] == "จังหวัด"  # ไม่มี ﻿ ติดหน้า
    assert _query(f'SELECT SUM("จำนวนโรงเรียน") FROM "{names[0]}"')[0][0] == 2730
    assert _query(f'SELECT "งบประมาณ (บาท)" FROM "{names[0]}" WHERE "จังหวัด" = \'เชียงใหม่\'')[0][0] == 12500000.5


def test_csv_cp874_thai_encoding(cp874_csv):
    names, _ = tables.load_tabular(cp874_csv, "fixture04")
    assert _query(f'SELECT "จำนวน" FROM "{names[0]}" WHERE "จังหวัด" = \'ระยอง\'')[0][0] == 140


# ---------------------------------------------------------------- md
def test_md_routes_direct_and_keeps_heading_hierarchy(md_file):
    p = parsing.parse(md_file, "fixture05")
    assert p.route == "markdown"
    chunks = index.chunk(p.markdown, size=60)
    leave = next(t for h, t in chunks if "ลาพักร้อนได้ปีละ 12" in t)
    assert "คู่มือพนักงาน > การลา > ลาพักร้อน" in leave  # รู้ว่าอยู่ใต้หัวข้อไหน
    sick = next(t for h, t in chunks if "ใบรับรองแพทย์" in t)
    assert "การลา > ลาป่วย" in sick and "ลาพักร้อน" not in sick


def test_txt_routes_as_utf8_text_without_markitdown(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_bytes(b"\xef\xbb\xbfHello\xff text")

    parsed = parsing.parse(path, "txt")

    assert parsed.route == "text"
    assert parsed.markdown == "Hello\ufffd text"


# ---------------------------------------------------------------- html
@pytest.mark.skipif(importlib.util.find_spec("markitdown") is None, reason="optional MarkItDown dependency is not installed")
def test_html_keeps_table(html_file):
    p = parsing.parse(html_file, "fixture06")
    assert p.route == "markitdown"
    assert "| Cloud | 35,000 |" in p.markdown.replace("  ", " ")
    assert "แพ็กเกจราคา" in p.markdown


def test_html_falls_back_to_stdlib_when_markitdown_is_missing(tmp_path, monkeypatch):
    path = tmp_path / "report.html"
    path.write_text(
        "<html><head><style>.private {display:none}</style></head><body>"
        "<h1>Report &amp; figures</h1><p>Quarterly totals</p>"
        "<script>secretData()</script></body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        parsing, "_md",
        lambda: (_ for _ in ()).throw(ModuleNotFoundError("markitdown", name="markitdown")),
    )

    parsed = parsing.parse(path, "html")

    assert parsed.route == "html"
    assert "Report & figures" in parsed.markdown
    assert "Quarterly totals" in parsed.markdown
    assert "secretData" not in parsed.markdown
    assert ".private" not in parsed.markdown




