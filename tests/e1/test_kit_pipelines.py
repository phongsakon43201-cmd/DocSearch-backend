"""ไปป์ไลน์ใน kit ที่ต้องพร้อมรัน live ทันทีที่ได้ Cloud API / DGX Spark: Golden Query 200 ข้อ + run_phase1_eval บน docsearch_prod"""
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(os.environ.get("DOCGURU_KIT", Path.home() / "Downloads" / "docguru_engineer1_kit" / "docguru_engineer1_kit"))
needs_kit = pytest.mark.skipif(not (KIT / "generate_golden_queries.py").exists(), reason="ไม่มี kit ในเครื่อง")
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def run(*args, cwd=KIT):
    r = subprocess.run([sys.executable, *args], cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8",
                       timeout=600)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    return r.stdout


@needs_kit
def test_golden_query_mock_builds_200_slots_and_compiles(tmp_path):
    out = run("generate_golden_queries.py", "--mock", "--out-dir", str(tmp_path))
    assert "200 slots" in out and "over 33 public docs" in out and "validation: 0 issue" in out
    rows = list(csv.DictReader((tmp_path / "golden_queries_review.csv").open(encoding="utf-8-sig")))
    cats = {c: sum(r["category"] == c for r in rows) for c in
            ("single_hop", "table_sql", "multi_hop", "cross_ocr", "refusal", "rbac_denied")}
    assert cats == {"single_hop": 55, "table_sql": 35, "multi_hop": 25, "cross_ocr": 25, "refusal": 30, "rbac_denied": 30}
    assert all(r["approved"] == "PENDING_INTERNAL_DOC" for r in rows if r["category"] == "rbac_denied")
    prompts = [json.loads(l) for l in (tmp_path / "prompts.jsonl").open(encoding="utf-8")]
    assert sum(p["count"] for p in prompts) == 170 and all("เนื้อหาเอกสาร:\n" in p["model_input"]["user"] for p in prompts)


@needs_kit
def test_golden_compile_rejects_bad_review_csv(tmp_path):
    run("generate_golden_queries.py", "--mock", "--out-dir", str(tmp_path))
    review = tmp_path / "golden_queries_review.csv"
    rows = list(csv.DictReader(review.open(encoding="utf-8-sig")))
    rows[0]["expected_doc_ids"] = "doc_999"           # เอกสารที่ไม่มีใน manifest
    rows[1]["query"] = rows[2]["query"]                # คำถามซ้ำ
    rows = rows[:-1]                                   # โควตาไม่ครบ
    with review.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    r = subprocess.run([sys.executable, "generate_golden_queries.py", "--compile-csv", str(review), "--out-jsonl",
                        str(tmp_path / "x.jsonl")], cwd=KIT, env=ENV, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode != 0
    msg = r.stdout + r.stderr
    assert "unknown doc id doc_999" in msg and "duplicate query" in msg and "quota rbac_denied" in msg


@needs_kit
def test_phase1_eval_mock_runs_docsearch_prod_path(tmp_path):
    run("run_phase1_eval.py", "--mock", "--out-dir", str(tmp_path))
    summary = {r["exp_id"]: r for r in csv.DictReader((tmp_path / "phase1_benchmark_summary.csv").open(encoding="utf-8"))}
    prod = summary["PROD"]
    assert prod["num_queries"] == "200" and float(prod["rbac_block_rate"]) == 1.0 and float(prod["refusal_rate"]) == 1.0
    traces = [json.loads(l) for l in (tmp_path / "traces" / "traces_PROD.jsonl").open(encoding="utf-8")]
    assert len(traces) == 200 and all(0.0 <= t["top_score"] <= 1.0 for t in traces)


@needs_kit
def test_phase1_eval_rejects_percent_threshold(tmp_path):
    r = subprocess.run([sys.executable, "run_phase1_eval.py", "--mock", "--rerank-threshold", "30", "--out-dir",
                        str(tmp_path)], cwd=KIT, env=ENV, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode != 0 and "0.00-1.00" in (r.stdout + r.stderr)


