"""ไฟล์ทดสอบสังเคราะห์ (ข้อมูลสมมติ) สำหรับ format coverage: xlsx merged cells, csv UTF-8-BOM, md, html"""
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_data(tmp_path, monkeypatch):
    """ให้ทุกเทสต์ใช้โฟลเดอร์ข้อมูลของตัวเอง (DuckDB/Qdrant แยก ไม่ชนระบบหลัก)"""
    from docguru_ai.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    for d in (settings.data_dir, settings.files_dir, settings.parsed_dir):
        d.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def thai_financial_xlsx(tmp_path) -> Path:
    """งบการเงินไทย: แถวชื่อรายงาน + แถวว่าง, หัวตาราง 2 ชั้น (merge แนวนอน), หมวดหมู่ merge แนวตั้ง,
    แถวว่างท้ายตาราง และชีตที่ 2 แบบตารางธรรมดา"""
    wb = Workbook()
    ws = wb.active
    ws.title = "งบกำไรขาดทุน"
    ws["A1"] = "บริษัท ตัวอย่าง จำกัด (มหาชน) — งบกำไรขาดทุนรายไตรมาส (หน่วย: ล้านบาท)"
    ws.merge_cells("A1:F1")
    # แถว 2 ว่าง, หัวตารางแถว 3-4
    ws["A3"], ws["B3"], ws["C3"], ws["E3"] = "หมวด", "รายการ", "ปี 2567", "ปี 2568"
    ws.merge_cells("A3:A4")  # merge แนวตั้งในหัวตาราง
    ws.merge_cells("B3:B4")
    ws.merge_cells("C3:D3")  # merge แนวนอน: ปี 2567 ครอบ Q1, Q2
    ws.merge_cells("E3:F3")
    ws["C4"], ws["D4"], ws["E4"], ws["F4"] = "Q1", "Q2", "Q1", "Q2"
    data = [
        ("รายได้", "รายได้จากการขาย", 1200.5, 1350.25, 1410, 1525.75),
        (None, "รายได้อื่น", 35, 40, 42.5, 38),
        ("ค่าใช้จ่าย", "ต้นทุนขาย", 800, 905.5, 950, 1010),
        (None, "ค่าใช้จ่ายในการบริหาร", 150, 160, 158, 171.25),
    ]
    for i, row in enumerate(data, start=5):
        for j, v in enumerate(row, start=1):
            if v is not None:
                ws.cell(i, j, v)
    ws.merge_cells("A5:A6")  # หมวด "รายได้" ครอบ 2 แถว
    ws.merge_cells("A7:A8")
    # แถว 9-10 ว่าง (ท้ายตาราง)
    ws2 = wb.create_sheet("พนักงาน")
    ws2.append(["แผนก", "จำนวนพนักงาน"])
    ws2.append(["ขาย", 12])
    ws2.append(["ไอที", 9])
    p = tmp_path / "งบการเงิน_ตัวอย่าง.xlsx"
    wb.save(p)
    return p


@pytest.fixture
def bom_csv(tmp_path) -> Path:
    p = tmp_path / "สถิติ_bom.csv"
    p.write_bytes("﻿จังหวัด,จำนวนโรงเรียน,งบประมาณ (บาท)\nเชียงใหม่,1520,\"12,500,000.50\"\nขอนแก่น,1210,9800000\n"
                  .encode("utf-8"))
    return p


@pytest.fixture
def cp874_csv(tmp_path) -> Path:
    """CSV ภาษาไทยแบบ TIS-620/cp874 (พบบ่อยใน data.go.th)"""
    p = tmp_path / "สถิติ_cp874.csv"
    p.write_bytes("จังหวัด,จำนวน\nภูเก็ต,85\nระยอง,140\n".encode("cp874"))
    return p


@pytest.fixture
def md_file(tmp_path) -> Path:
    p = tmp_path / "คู่มือ.md"
    p.write_text("# คู่มือพนักงาน\n\nบทนำของคู่มือ\n\n## การลา\n\n### ลาพักร้อน\n\nลาพักร้อนได้ปีละ 12 วันทำการ\n\n"
                 "### ลาป่วย\n\nลาป่วยเกิน 3 วันต้องมีใบรับรองแพทย์\n\n## สวัสดิการ\n\nประกันสุขภาพกลุ่ม\n", encoding="utf-8")
    return p


@pytest.fixture
def html_file(tmp_path) -> Path:
    p = tmp_path / "ราคา.html"
    p.write_text("<html><head><meta charset='utf-8'><title>ราคา</title></head><body><h1>แพ็กเกจราคา</h1>"
                 "<p>ราคารวมภาษีมูลค่าเพิ่มแล้ว</p><table><tr><th>แพ็กเกจ</th><th>ราคา (บาท)</th></tr>"
                 "<tr><td>Cloud</td><td>35,000</td></tr><tr><td>On-prem</td><td>400,000</td></tr></table></body></html>",
                 encoding="utf-8")
    return p


