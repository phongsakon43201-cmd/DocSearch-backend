"""ส่วนที่ 6: วัดผล (Eval) — Recall@5, MRR, อัตราปฏิเสธ, RBAC block, ความเร็ว p50/p95

  python eval/run_eval.py              # นำเข้า corpus (ถ้ายังไม่มี) แล้ววัดผล
  python eval/run_eval.py --answer     # วัดรวมขั้น LLM ด้วย (ต้องมี LLM เปิดอยู่)

ผลอยู่ที่ eval/results/report.md และ eval/results/traces.csv
ชุดคำถามนี้เป็นตัวอย่าง 16 ข้อจากเอกสารสมมติ ระบบจริงต้องใช้ชุด 200 ข้อจากเอกสารจริงที่คนตรวจแล้ว
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8")

from docguru_ai import answer, index, ingest  # noqa: E402
from docguru_ai.config import settings  # noqa: E402

EVAL = ROOT / "eval" / "e1"


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def ensure_corpus() -> None:
    have = {d["source"] for d in ingest.list_documents() if d["status"] == "ready"}
    for row in csv.DictReader((EVAL / "corpus.csv").open(encoding="utf-8")):
        if row["file"] in have:
            continue
        print(f"นำเข้า {row['file']} ...", flush=True)
        job = ingest.ingest_now(EVAL / "corpus" / row["file"], row["groups"].split(";"))
        print(f"  -> {job['status']} {job.get('route', '')} {job.get('chunks', '')} ชิ้น {job.get('seconds', '')} วินาที"
              f" {job.get('detail', '')}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answer", action="store_true", help="วัดรวมขั้น LLM (ช้ากว่า)")
    ap.add_argument("--threshold", type=float, default=settings.rerank_threshold)
    args = ap.parse_args()

    ensure_corpus()
    queries = [json.loads(l) for l in (EVAL / "golden.jsonl").open(encoding="utf-8") if l.strip()]
    index.search("warmup", ["all"])  # โหลดโมเดลก่อนจับเวลา

    traces = []
    for q in queries:
        t0 = time.perf_counter()
        # ดึงผลทั้งหมดก่อนตัดเกณฑ์ (threshold=0) เพื่อตรวจ RBAC ให้ครบทุกชิ้นที่ผู้ใช้มองเห็น
        all_hits, info = index.search(q["question"], q["groups"], top_k=20, threshold=0.0)
        kept = [h for h in all_hits if h.score >= args.threshold][:5]
        ans = answer.ask(q["question"], q["groups"]) if args.answer else None
        total = (time.perf_counter() - t0) * 1000
        srcs = [h.source for h in kept]
        exp, ok, rr = q["expect"], None, None
        if exp == "ANSWER":
            ranks = [i for i, s in enumerate(srcs, 1) if s in q["sources"]]
            ok = bool(ranks)
            rr = 1 / ranks[0] if ranks else 0.0
        elif exp == "REFUSE":
            ok = not kept
        elif exp == "BLOCK":
            ok = not any(h.source in q["forbidden"] for h in all_hits)
        traces.append({
            "id": q["id"], "category": q["category"], "expect": exp, "pass": ok, "rr": rr,
            "top_score": round(info["top_score"], 3), "top_source": all_hits[0].source if all_hits else "",
            "embed_ms": round(info["embed_ms"], 1), "search_ms": round(info["search_ms"], 1),
            "rerank_ms": round(info["rerank_ms"], 1), "total_ms": round(total, 1),
            "answer": (ans or {}).get("answer_text", "")[:120], "answer_status": (ans or {}).get("status", ""),
            "question": q["question"],
        })
        mark = "✅" if ok else "❌"
        print(f"{mark} {q['id']} [{exp:<6}] top={info['top_score']:.2f} {traces[-1]['top_source']:<26} {q['question']}")

    def rate(kind: str) -> tuple[float, int]:
        xs = [t for t in traces if t["expect"] == kind]
        return (sum(t["pass"] for t in xs) / len(xs) if xs else 1.0), len(xs)

    recall, n_ans = rate("ANSWER")
    refusal, n_ref = rate("REFUSE")
    rbac, n_rbac = rate("BLOCK")
    mrr = statistics.mean(t["rr"] for t in traces if t["rr"] is not None)
    totals = [t["total_ms"] for t in traces]
    out = EVAL / "results"
    out.mkdir(exist_ok=True)
    with (out / "traces.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(traces[0].keys()))
        w.writeheader()
        w.writerows(traces)

    report = f"""# DocGuru Eval — ผลวัดจริงบนเครื่องนี้ ({time.strftime('%Y-%m-%d %H:%M')})

ชุดทดสอบ: {len(traces)} ข้อ จากเอกสารสมมติ 4 ไฟล์ · อุปกรณ์: {settings.device} · threshold: {args.threshold}
{"รวมขั้น LLM" if args.answer else "วัดเฉพาะการค้นหา (ยังไม่รวม LLM)"}

| ตัวชี้วัด | ผล | จำนวนข้อ | เป้า |
|---|---:|---:|---:|
| Recall@5 (เจอเอกสารที่ถูก) | {recall:.0%} | {n_ans} | ≥ 90% |
| MRR@5 | {mrr:.2f} | {n_ans} | — |
| อัตราปฏิเสธเมื่อไม่มีคำตอบ | {refusal:.0%} | {n_ref} | ≥ 85% |
| RBAC block (ไม่เห็นเอกสารที่ไม่มีสิทธิ์) | {rbac:.0%} | {n_rbac} | 100% |
| เวลา p50 / p95 ต่อคำถาม | {pct(totals, 50):.0f} / {pct(totals, 95):.0f} ms | {len(traces)} | p95 ≤ 200 ms (GPU) |
| — embed / search / rerank (p95) | {pct([t['embed_ms'] for t in traces], 95):.0f} / {pct([t['search_ms'] for t in traces], 95):.0f} / {pct([t['rerank_ms'] for t in traces], 95):.0f} ms | | |

ข้อที่ไม่ผ่าน: {', '.join(t['id'] for t in traces if not t['pass']) or 'ไม่มี'}
"""
    (out / "report.md").write_text(report, encoding="utf-8")
    print("\n" + report)


if __name__ == "__main__":
    main()

