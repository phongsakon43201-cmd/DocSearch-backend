"""สร้างไฟล์ตัวอย่างสัญญา A2UI ให้ Engineer 3: docs/contracts/a2ui_sample_for_e3.json
สร้างด้วยฟังก์ชันเดียวกับที่ /ask ใช้จริง (answer._response + to_blocks) ข้อมูลมาจากเอกสารทดสอบ (ข้อมูลสมมติ)
ตรวจก่อนเขียน: เป็น JSON ล้วน, ไม่มีโค้ด JS/ฟังก์ชันในทุกค่า, confidence อยู่ใน 0..1, ทุกบล็อกมี fallback_markdown

  python eval/export_a2ui_sample.py
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8")

from docguru_ai.answer import NOT_FOUND, _bar_chart, _response  # noqa: E402
from docguru_ai.index import Hit  # noqa: E402

JS_PATTERN = re.compile(r"function\s*\(|=>|\beval\(|new Function|<script", re.IGNORECASE)
OUT = ROOT / "docs" / "contracts" / "a2ui_sample_for_e3.json"


def hit(score, source, heading, text, page=1):
    return Hit(score, "doc_" + source.split(".")[0][:8], source, heading, text, page)


def examples() -> list[dict]:
    pol = "travel-expense-policy.pdf"
    table_rows = [["Hotel (per night)", "2,500", "180"], ["Meals (per day)", "600", "60"],
                  ["Local transport (per day)", "500", "40"]]
    leave_cols, leave_rows = ["แผนก", "วันลาที่ใช้ไป"], [["ขาย", 85], ["ไอที", 52], ["การตลาด", 40], ["บัญชี", 21]]
    t = {"embed_ms": 42.0, "search_ms": 6.5, "rerank_ms": 61.0, "llm_ms": 880.0, "total_ms": 990.0}
    return [
        {"name": "text", "question": "Which form code is used to submit an expense claim?",
         "response": _response("ใช้แบบฟอร์ม FM-FIN-012-A ยื่นผ่านระบบภายใน 30 วันหลังเดินทางกลับ", "answered",
                               [hit(0.96, pol, "4. Submitting a claim", "Claims must be submitted ... form FM-FIN-012-A", 1)],
                               {**t, "top_score": 0.963})},
        {"name": "table", "question": "สรุปเพดานค่าใช้จ่ายต่อวัน ในประเทศและต่างประเทศ",
         "response": _response("เพดานค่าใช้จ่ายต่อวันตามนโยบายค่าเดินทาง", "answered",
                               [hit(0.88, pol, "3. Daily allowance and limits", "Hotel (per night) 2,500 180 ...", 1)],
                               {**t, "top_score": 0.881}, ui_type="table",
                               table={"columns": ["รายการ", "ในประเทศ (บาท)", "ต่างประเทศ (USD)"], "rows": table_rows})},
        {"name": "echarts", "question": "เทียบวันลาที่ใช้ไปของแต่ละแผนก",
         "response": _response("แผนกขายใช้วันลามากที่สุด 85 วัน", "answered",
                               [hit(0.81, "leave-summary.xlsx", "ชีต Sheet1", "Sheet1 · แผนก: ขาย, วันลาที่ใช้ไป: 85")],
                               {**t, "top_score": 0.808}, ui_type="echarts",
                               table={"columns": leave_cols, "rows": leave_rows},
                               echarts=_bar_chart(leave_cols, leave_rows),
                               sql='SELECT "แผนก", SUM("วันลาที่ใช้ไป") AS "วันลาที่ใช้ไป" FROM "t_x_1_sheet1" '
                                   'GROUP BY "แผนก" ORDER BY 2 DESC')},
        {"name": "card", "question": "ใบเสร็จเลขที่ RC-2569-0042 มีรายละเอียดอะไรบ้าง",
         "response": _response("ใบเสร็จ RC-2569-0042 ยอด 535,000 บาท ชำระโดยโอนผ่านธนาคาร", "answered",
                               [hit(0.99, "test-thai.pdf", "", "ใบเสร็จรับเงิน เลขที่ RC-2569-0042 ...", 2)],
                               {**t, "top_score": 0.996}, ui_type="card",
                               card={"title": "ใบเสร็จ RC-2569-0042", "fields": [
                                   {"label": "จำนวนเงิน", "value": "535,000 บาท (รวม VAT 7%)"},
                                   {"label": "ผู้ชำระ", "value": "บริษัทตัวอย่าง จำกัด"},
                                   {"label": "วิธีชำระ", "value": "โอนเงินผ่านธนาคาร"}]})},
        {"name": "diagram", "question": "ขั้นตอนอนุมัติการเดินทางไปต่างประเทศเป็นอย่างไร",
         "response": _response("ต้องได้รับอนุมัติจากหัวหน้าก่อนจอง และผู้อำนวยการฝ่ายอย่างน้อย 14 วันก่อนเดินทาง", "answered",
                               [hit(0.91, pol, "2. Approval", "International trips also require approval ...", 1)],
                               {**t, "top_score": 0.907}, ui_type="diagram",
                               diagram={"kind": "flow", "nodes": [
                                   {"id": "n1", "label": "พนักงานยื่นคำขอ"}, {"id": "n2", "label": "หัวหน้าอนุมัติ"},
                                   {"id": "n3", "label": "ผู้อำนวยการฝ่ายอนุมัติ"}, {"id": "n4", "label": "จองการเดินทาง"}],
                                   "edges": [{"from": "n1", "to": "n2", "label": ""},
                                             {"from": "n2", "to": "n3", "label": "ต่างประเทศ ≥ 14 วันก่อนเดินทาง"},
                                             {"from": "n3", "to": "n4", "label": ""}]})},
        {"name": "abstained", "question": "บริษัทมีนโยบายที่จอดรถไหม",
         "response": _response(NOT_FOUND, "not_found", [], {**t, "top_score": 0.036, "llm_ms": 0.0})},
    ]


def check(obj, path="$"):
    """ทุกค่าต้องเป็นชนิด JSON ล้วน และไม่มีข้อความที่หน้าตาเป็นโค้ด JS"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            check(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            check(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        assert not JS_PATTERN.search(obj), f"พบโค้ด JS ที่ {path}: {obj[:60]}"
    else:
        assert obj is None or isinstance(obj, (bool, int, float)), f"ชนิดไม่ใช่ JSON ที่ {path}: {type(obj)}"


def main() -> None:
    ex = examples()
    for e in ex:
        r = e["response"]
        check(r)
        assert 0.0 <= r["confidence_score"] <= 1.0
        assert all(b["type"] == "markdown" or b.get("fallback_markdown") for b in r["blocks"])
    types = {b["type"] for e in ex for b in e["response"]["blocks"]}
    assert {"markdown", "table", "card", "echarts", "diagram"} <= types, types
    doc = {
        "contract": "DocGuru A2UI answer — proposal from Engineer 1 for Engineer 3 (please confirm or comment)",
        "version": "0.1.0",
        "notes": [
            "All values are plain JSON: no JavaScript, no functions, no HTML. ECharts 'option' contains data and "
            "static config only (no formatter callbacks).",
            "Render blocks in order. blocks[0] is always the markdown answer. Every other block has "
            "'fallback_markdown' to show when the UI cannot draw that block type.",
            "confidence_score and threshold are on the 0.00–1.00 scale (bge-reranker-v2-m3, sigmoid), the same unit "
            "as Engineer 2's QueryRequest.threshold and project_settings.threshold.",
            "abstained=true means the answer is 'ไม่พบข้อมูลในเอกสาร' and citations is empty.",
            "Legacy single-block fields (ui_type, table, card, diagram, echarts_option) are kept for compatibility.",
            "Sample data is fictional, generated by the same code path as POST /ask (answer._response).",
        ],
        "block_types": {
            "markdown": {"markdown": "string"},
            "table": {"columns": "string[]", "rows": "(string|number|null)[][]", "fallback_markdown": "string"},
            "card": {"title": "string", "fields": "{label: string, value: string}[]", "fallback_markdown": "string"},
            "echarts": {"option": "ECharts option object (JSON only)", "fallback_markdown": "string"},
            "diagram": {"kind": "'flow'", "nodes": "{id, label}[]", "edges": "{from, to, label}[]",
                        "fallback_markdown": "string"},
        },
        "examples": ex,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    json.loads(OUT.read_text(encoding="utf-8"))  # อ่านกลับได้
    print(f"เขียน {OUT} ({len(ex)} ตัวอย่าง, บล็อก: {sorted(types)})")


if __name__ == "__main__":
    main()
