"""E1TabularQueryAdapter (ส่วนที่ไม่ต้องใช้ LLM) และการแบ่งชิ้นตามหน้า (page_number ใน payload)"""
from docguru_ai import index, tables
from docguru_ai.adapters import E1TabularQueryAdapter


def test_is_tabular_by_extension_or_loaded_tables(thai_financial_xlsx):
    a = E1TabularQueryAdapter()
    assert a.is_tabular("q", [{"doc_id": "x", "file_path": "/t1/data.csv"}])
    assert not a.is_tabular("q", [{"doc_id": "x", "file_path": "/t1/policy.pdf"}])
    names, _ = tables.load_tabular(thai_financial_xlsx, "docfin01")
    tables.register(names, "docfin01", thai_financial_xlsx.name, ["hr"])
    # E2 ส่งเฉพาะ sources ที่ผ่าน RBAC มาแล้ว -> adapter ใช้ตารางของ doc_id นั้นได้ แม้ไฟล์จะไม่ได้ลงท้าย .xlsx ใน path
    assert a.is_tabular("q", [{"doc_id": "docfin01", "file_path": "/t1/งบ"}])
    assert set(a._tables([{"doc_id": "docfin01"}])) == set(names)


def test_chunk_pages_keeps_page_numbers_and_heading_path():
    md = "<!-- page:1 -->\n\n# คู่มือ\n\nบทนำ\n\n<!-- page:2 -->\n\n## การลา\n\nลาพักร้อน 12 วัน\n\n<!-- page:3 -->\n\nต่อจากหน้าก่อน"
    out = index.chunk_pages(md)
    assert [(p, h) for p, h, _ in out] == [(1, "คู่มือ"), (2, "คู่มือ > การลา"), (3, "คู่มือ > การลา")]
    assert "<!-- page" not in "".join(t for _, _, t in out)


def test_no_page_marks_means_page_1():
    assert {p for p, _, _ in index.chunk_pages("# A\n\ntext")} == {1}


