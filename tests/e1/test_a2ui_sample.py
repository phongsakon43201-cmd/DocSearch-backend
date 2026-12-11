"""ตัวอย่างสัญญา A2UI สำหรับ E3: สร้างได้ ตรวจผ่าน และไฟล์ที่ commit ไว้ตรงกับโค้ดปัจจุบัน"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _module():
    spec = importlib.util.spec_from_file_location("export_a2ui_sample", ROOT / "eval" / "e1" / "export_a2ui_sample.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_sample_examples_are_pure_json_with_fallbacks():
    m = _module()
    for e in m.examples():
        m.check(e["response"])
        json.dumps(e["response"], ensure_ascii=False)
        blocks = e["response"]["blocks"]
        assert blocks[0]["type"] == "markdown"
        assert all(b.get("fallback_markdown") for b in blocks[1:])


def test_js_is_rejected():
    m = _module()
    try:
        m.check({"option": {"tooltip": {"formatter": "function (p) { return p.name }"}}})
    except AssertionError:
        return
    raise AssertionError("ควรปฏิเสธ formatter ที่เป็นฟังก์ชัน JS")


def test_abstained_example():
    m = _module()
    r = next(e for e in m.examples() if e["name"] == "abstained")["response"]
    assert r["abstained"] and r["citations"] == [] and r["confidence_score"] < r["threshold"]
    assert r["answer_text"] == "ไม่พบในเอกสาร"


def test_exported_file_matches_generator():
    out = ROOT / "docs" / "contracts" / "a2ui_sample_for_e3.json"
    assert out.exists(), "รัน python eval/export_a2ui_sample.py"
    assert json.loads(out.read_text(encoding="utf-8"))["examples"] == json.loads(json.dumps(_module().examples(),
                                                                                             ensure_ascii=False))


