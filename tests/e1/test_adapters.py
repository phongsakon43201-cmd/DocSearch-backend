"""E1TabularQueryAdapter (ส่วนที่ไม่ต้องใช้ LLM) และการแบ่งชิ้นตามหน้า (page_number ใน payload)"""
import pytest

from docguru_ai import index, tables
from docguru_ai.adapters import E1TabularQueryAdapter


def test_csv_query_returns_answer_and_a2ui_table_without_optional_tabulate(tmp_path, monkeypatch):
    csv_path = tmp_path / "people.csv"
    csv_path.write_text("name\nA\nB\n", encoding="utf-8")
    names, _ = tables.load_tabular(csv_path, "csvquery01")
    tables.register(names, "csvquery01", csv_path.name, ["*"])
    monkeypatch.setattr(
        "docguru_ai.llm.chat_json",
        lambda *_args, **_kwargs: ({"sql": f'SELECT name FROM "{names[0]}"', "chart": False}, {}),
    )
    monkeypatch.setattr("docguru_ai.llm.available", lambda: True)

    result = E1TabularQueryAdapter().answer(
        "list the names", [{"doc_id": "csvquery01", "file_path": str(csv_path)}],
    )

    assert result.answer_text == "name: A; name: B"
    assert result.a2ui_blocks == [
        {"type": "markdown", "markdown": "name: A; name: B"},
        {"type": "table", "columns": ["name"], "rows": [["A"], ["B"]],
         "fallback_markdown": "| name |\n|---|\n| A |\n| B |"},
    ]


def test_vllm_csv_query_stays_fail_closed_when_llm_is_unavailable(tmp_path, monkeypatch):
    csv_path = tmp_path / "people-vllm.csv"
    csv_path.write_text("name\nA\n", encoding="utf-8")
    monkeypatch.setattr(tables.settings, "data_dir", tmp_path)
    names, _ = tables.load_tabular(csv_path, "csvvllm01")
    tables.register(names, "csvvllm01", csv_path.name, ["*"])
    monkeypatch.setenv("EMBEDDER_MODE", "vllm")
    monkeypatch.setattr("docguru_ai.llm.available", lambda: False)
    monkeypatch.setattr(
        "docguru_ai.llm.chat_json",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("LLM unavailable")),
    )

    with pytest.raises(RuntimeError, match="LLM unavailable"):
        E1TabularQueryAdapter().answer(
            "list names", [{"doc_id": "csvvllm01", "file_path": str(csv_path)}],
        )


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


