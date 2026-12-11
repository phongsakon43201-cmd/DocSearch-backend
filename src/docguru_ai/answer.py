"""ส่วนที่ 4–5: ตอบคำถามเป็น A2UI JSON (text / table / card / echarts) พร้อมอ้างอิงแหล่งที่มา

ลำดับ: ค้นหา (กรองสิทธิ์ + rerank) -> ถ้าคะแนนต่ำกว่าเกณฑ์ ตอบ "ไม่พบข้อมูลในเอกสาร"
     -> ถ้าเอกสารที่เจอเป็นตาราง Excel/CSV ให้ LLM เขียน SQL ถาม DuckDB
     -> ไม่งั้นให้ LLM สรุปคำตอบจากชิ้นเอกสาร
     -> ถ้าไม่มี LLM เปิดอยู่ ตอบแบบยกข้อความจากเอกสารที่ตรงที่สุด
"""
from __future__ import annotations

import re
import time

from . import index, llm, tables
from .config import settings

NOT_FOUND = "ไม่พบข้อมูลในเอกสาร"

A2UI_SYSTEM = """คุณคือผู้ช่วยตอบคำถามจากเอกสารองค์กร DocGuru ตอบจาก "เอกสารอ้างอิง" ที่ให้มาเท่านั้น ห้ามเดา
ตอบเป็นภาษาเดียวกับคำถาม และตอบกลับเป็น JSON object ตามโครงสร้างนี้เท่านั้น:
{"answer_text": "คำตอบสั้น กระชับ",
 "ui_type": "text" | "table" | "card" | "diagram",
 "table": {"columns": ["..."], "rows": [["..."]]} หรือ null,
 "card": {"title": "...", "fields": [{"label": "...", "value": "..."}]} หรือ null,
 "diagram": {"kind": "flow", "nodes": [{"id": "n1", "label": "..."}], "edges": [{"from": "n1", "to": "n2", "label": ""}]} หรือ null,
 "used_sources": [หมายเลขเอกสารอ้างอิงที่ใช้ เช่น 1, 2]}
ใช้ "table" เมื่อคำตอบเป็นหลายรายการที่เทียบกันได้, "card" เมื่อเป็นข้อมูลของสิ่งเดียวหลายช่อง,
"diagram" เมื่อคำถามถามถึงขั้นตอน ลำดับ หรือสายอนุมัติ (แต่ละขั้นเป็น node เชื่อมด้วย edge), นอกนั้นใช้ "text"
ถ้าเอกสารอ้างอิงไม่มีคำตอบ ให้ answer_text เป็น "ไม่พบข้อมูลในเอกสาร" และ ui_type เป็น "text\""""

SQL_SYSTEM = """คุณเขียน SQL ของ DuckDB เพื่อตอบคำถามจากตารางที่ให้มา
ตอบเป็น JSON object: {"sql": "SELECT ...", "chart": true หรือ false}
กฎ:
- ใช้เฉพาะตารางและคอลัมน์ที่ให้มา สะกดชื่อให้ตรงทุกตัวอักษร
- ครอบชื่อตารางและชื่อคอลัมน์ด้วยเครื่องหมาย "..." เสมอ (จำเป็นกับชื่อภาษาไทยหรือมีช่องว่าง) เช่น SELECT "แผนก" FROM "t_x"
- ค่าที่เป็นข้อความใช้ '...' เช่น WHERE "แผนก" = 'ไอที'
- เป็น SELECT คำสั่งเดียว ห้ามแก้ข้อมูล ห้ามอ่านไฟล์
- ถามหามากที่สุด/น้อยที่สุด ให้ ORDER BY ... LIMIT แทนการเดา
- chart เป็น true ถ้าผลลัพธ์เป็นการเทียบตัวเลขระหว่างหลายรายการ (เหมาะกับกราฟแท่ง)"""

SQL_RETRY = """SQL ก่อนหน้ารันไม่ผ่าน:
{sql}
ข้อผิดพลาดจาก DuckDB: {error}
แก้ SQL ให้รันได้ ตอบเป็น JSON object รูปแบบเดิม"""


def _valid_table(t) -> dict | None:
    if isinstance(t, dict) and isinstance(t.get("columns"), list) and isinstance(t.get("rows"), list) \
            and all(isinstance(r, list) and len(r) == len(t["columns"]) for r in t["rows"]):
        return {"columns": [str(c) for c in t["columns"]], "rows": t["rows"]}
    return None


def _valid_card(c) -> dict | None:
    if isinstance(c, dict) and isinstance(c.get("fields"), list) and all(
            isinstance(f, dict) and "label" in f and "value" in f for f in c["fields"]):
        return {"title": str(c.get("title", "")), "fields": [{"label": str(f["label"]), "value": str(f["value"])}
                                                            for f in c["fields"]]}
    return None


def _valid_diagram(d) -> dict | None:
    """node ต้องมี id ไม่ซ้ำ และ edge ต้องชี้ไป node ที่มีจริง ไม่งั้นถือว่าใช้ไม่ได้"""
    if not (isinstance(d, dict) and isinstance(d.get("nodes"), list) and d["nodes"]):
        return None
    nodes = [{"id": str(n["id"]), "label": str(n.get("label", n["id"]))} for n in d["nodes"]
             if isinstance(n, dict) and "id" in n]
    ids = {n["id"] for n in nodes}
    if len(ids) != len(nodes):
        return None
    edges = [{"from": str(e["from"]), "to": str(e["to"]), "label": str(e.get("label", ""))}
             for e in d.get("edges", []) if isinstance(e, dict) and str(e.get("from")) in ids and str(e.get("to")) in ids]
    return {"kind": str(d.get("kind", "flow")), "nodes": nodes, "edges": edges}


def _response(answer_text: str, status: str, hits: list[index.Hit], info: dict, ui_type: str = "text",
              table=None, card=None, echarts=None, sql: str | None = None, diagram=None) -> dict:
    return {
        "answer_text": answer_text,
        "status": status,  # answered | not_found | llm_unavailable | error
        "ui_type": ui_type,
        "table": table,
        "card": card,
        "diagram": diagram,
        "echarts_option": echarts,
        "citations": [{"doc_id": h.doc_id, "source": h.source, "heading": h.heading, "score": round(h.score, 3),
                       "excerpt": " ".join(h.text.split())[:300]} for h in hits],
        "sql": sql,
        "timing_ms": {k: round(v, 1) for k, v in info.items() if k.endswith("_ms")},
        "top_score": round(info.get("top_score", 0.0), 3),
        # สำหรับ E3: คะแนนความมั่นใจสเกลเดียวกับ threshold ของ E2 (0.00–1.00) และรายการบล็อกที่วาดได้ทันที
        "confidence_score": round(min(1.0, max(0.0, info.get("top_score", 0.0))), 3),
        "threshold": settings.rerank_threshold,
        "abstained": status == "not_found",
        "blocks": to_blocks(answer_text, table=table, card=card, diagram=diagram, echarts=echarts),
    }


# ---------------------------------------------------------------- A2UI blocks (ข้อเสนอสัญญากับ E3)
def _md_table(cols: list, rows: list) -> str:
    esc = lambda v: str("" if v is None else v).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    return "\n".join(["| " + " | ".join(esc(c) for c in cols) + " |", "|" + "---|" * len(cols)]
                     + ["| " + " | ".join(esc(v) for v in r) + " |" for r in rows])


def to_blocks(answer_text: str, table=None, card=None, diagram=None, echarts=None) -> list[dict]:
    """แปลงคำตอบเป็นรายการบล็อก JSON ล้วน (ไม่มีโค้ด JS / ฟังก์ชัน) ทุกบล็อกมี fallback_markdown
    ให้ Frontend ที่ยังวาดบล็อกชนิดนั้นไม่ได้แสดงเป็น Markdown แทน"""
    blocks: list[dict] = [{"type": "markdown", "markdown": answer_text}]
    if table:
        blocks.append({"type": "table", "columns": table["columns"], "rows": table["rows"],
                       "fallback_markdown": _md_table(table["columns"], table["rows"])})
    if echarts:
        data = echarts.get("series", [{}])[0].get("data", [])
        cats = echarts.get("xAxis", {}).get("data", [])
        blocks.append({"type": "echarts", "option": echarts,
                       "fallback_markdown": _md_table(["รายการ", echarts.get("series", [{}])[0].get("name", "ค่า")],
                                                      list(zip(cats, data)))})
    if card:
        blocks.append({"type": "card", "title": card["title"], "fields": card["fields"],
                       "fallback_markdown": f"**{card['title']}**\n" + "\n".join(
                           f"- {f['label']}: {f['value']}" for f in card["fields"])})
    if diagram:
        label = {n["id"]: n["label"] for n in diagram["nodes"]}
        blocks.append({"type": "diagram", "kind": diagram["kind"], "nodes": diagram["nodes"], "edges": diagram["edges"],
                       "fallback_markdown": "\n".join(
                           f"{i}. {label[e['from']]} → {label[e['to']]}" + (f" ({e['label']})" if e["label"] else "")
                           for i, e in enumerate(diagram["edges"], 1)) or "\n".join(f"- {n['label']}" for n in diagram["nodes"])})
    return blocks


def _bar_chart(cols: list[str], rows: list[list]) -> dict | None:
    if len(cols) < 2 or not rows or not all(isinstance(r[1], (int, float)) for r in rows):
        return None
    return {"xAxis": {"type": "category", "data": [str(r[0]) for r in rows]}, "yAxis": {"type": "value"},
            "tooltip": {}, "series": [{"type": "bar", "name": cols[1], "data": [r[1] for r in rows]}]}


def _clean_sql(sql) -> str:
    s = re.sub(r"^```(?:sql)?|```$", "", str(sql).strip(), flags=re.M | re.I).strip()
    return s.rstrip(";").strip()


def _table_answer(question: str, hits: list[index.Hit], groups: list[str], info: dict) -> dict | None:
    """ถ้าเอกสารที่ตรงที่สุดมีตาราง DuckDB ให้ LLM เขียน SQL"""
    tbls = tables.tables_for(hits[0].doc_id, groups)
    if not tbls:
        return None
    from .adapters import E1TabularQueryAdapter

    t0 = time.perf_counter()
    # DESCRIBE + 3 แถวตัวอย่าง + self-correction 1 รอบ อยู่ใน adapter; ไม่ผ่านอีก -> ask() ถอยไปตอบจากข้อความ
    q = E1TabularQueryAdapter().query(question, [t["table"] for t in tbls])
    sql, cols, rows, obj = q["sql"], q["columns"], q["rows"], {"chart": q["chart"]}
    info["llm_ms"] = (time.perf_counter() - t0) * 1000
    info["sql_attempts"] = q["attempts"]
    chart = _bar_chart(cols, rows) if obj.get("chart") else None
    if not rows:
        text = f"ไม่พบข้อมูลที่ตรงเงื่อนไขในตาราง {hits[0].source}"
    elif len(rows) <= 3:  # ผลสั้น: เขียนค่าออกมาเป็นประโยคเลย
        text = "; ".join(", ".join(f"{c}: {v}" for c, v in zip(cols, r)) for r in rows) + f" (จาก {hits[0].source})"
    else:
        text = f"ผลจากตาราง {hits[0].source} ({len(rows)} แถว)"
    return _response(text, "answered", hits[:1], info,
                     ui_type="echarts" if chart else "table", table={"columns": cols, "rows": rows},
                     echarts=chart, sql=sql)


def ask(question: str, groups: list[str], top_k: int = 5) -> dict:
    t_start = time.perf_counter()
    hits, info = index.search(question, groups, top_k=top_k)
    if not hits:
        info["total_ms"] = (time.perf_counter() - t_start) * 1000
        return _response(NOT_FOUND, "not_found", [], info)

    if not llm.available():
        h = hits[0]
        info["total_ms"] = (time.perf_counter() - t_start) * 1000
        return _response(" ".join(h.text.split())[:600], "llm_unavailable", hits, info)

    sql_error = None
    try:
        tab = _table_answer(question, hits, groups, info)
        if tab:
            info["total_ms"] = (time.perf_counter() - t_start) * 1000
            tab["timing_ms"]["total_ms"] = round(info["total_ms"], 1)
            return tab
    except Exception as e:  # SQL ไม่ผ่าน -> ตอบจากข้อความแทน แต่บอกเหตุผลไว้ให้ดีบัก
        sql_error = f"{type(e).__name__}: {e}"[:300]

    context = "\n\n".join(f"[{i}] ({h.source} — {h.heading})\n{h.text}" for i, h in enumerate(hits, 1))
    t0 = time.perf_counter()
    try:
        obj, usage = llm.chat_json(A2UI_SYSTEM, f"เอกสารอ้างอิง:\n{context}\n\nคำถาม: {question}")
    except Exception as e:
        info["total_ms"] = (time.perf_counter() - t_start) * 1000
        r = _response(" ".join(hits[0].text.split())[:600], "error", hits, info)
        r["error"] = f"LLM: {e}"
        return r
    info["llm_ms"] = (time.perf_counter() - t0) * 1000
    info["total_ms"] = (time.perf_counter() - t_start) * 1000

    text = str(obj.get("answer_text", "")).strip() or NOT_FOUND
    if text.startswith(NOT_FOUND):
        return _response(NOT_FOUND, "not_found", [], info)
    used = [hits[i - 1] for i in obj.get("used_sources", []) if isinstance(i, int) and 0 < i <= len(hits)] or hits[:1]
    # ตรวจโครงสร้างก่อนส่งให้หน้าเว็บ: ถ้า LLM ส่งตาราง/การ์ด/ไดอะแกรมที่ผิดรูป ให้ถอยกลับเป็นข้อความ
    ui = obj.get("ui_type")
    parts = {"table": _valid_table(obj.get("table")) if ui == "table" else None,
             "card": _valid_card(obj.get("card")) if ui == "card" else None,
             "diagram": _valid_diagram(obj.get("diagram")) if ui == "diagram" else None}
    if ui not in parts or parts[ui] is None:
        ui = "text"
    r = _response(text, "answered", used, info, ui_type=ui, **parts)
    r["usage"] = usage
    if sql_error:
        r["sql_error"] = sql_error
    return r
