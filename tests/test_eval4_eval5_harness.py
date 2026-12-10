"""Focused contract checks for the Eval 4/5 harness outputs and calculations."""

from __future__ import annotations

import csv
import json
from types import SimpleNamespace

import pytest

import scripts.run_eval4_eval5 as eval_harness
from scripts.run_eval4_eval5 import (
    ROLES,
    build_rbac_scenarios,
    calculate_costs,
    contains_sensitive_marker,
    evaluate_live_ram_gate,
    calculate_ram_reduction,
    parse_args,
    run,
    write_outputs,
)


def test_rbac_scenario_matrix_covers_role_cross_tenant_and_soft_delete_cases():
    scenarios = build_rbac_scenarios("tenant-a")
    denied = [case for case in scenarios if not case["authorized"]]

    assert len(denied) >= 30
    assert {case["case_type"] for case in denied} == {
        "role_denied", "cross_tenant", "soft_deleted",
    }
    assert {role for role in ROLES} == {case["user_role"] for case in denied}


def test_vector_ram_reduction_and_costs_use_locked_reference_constants():
    ram = calculate_ram_reduction(2000, 1024)
    costs = calculate_costs(prompt_tokens=600, completion_tokens=150)

    assert ram["float32_analytical_bytes"] == 2000 * 1024 * 4
    assert ram["tq4_analytical_bytes"] == 2000 * 1024 * 0.5
    assert ram["reduction_pct"] == 87.5
    assert costs["cloud_thb_per_1000_queries"] == 38.81
    assert costs["dgx_spark_local_thb_per_1000_queries"] == 3.5


def test_unavailable_qdrant_collection_bytes_do_not_mark_live_ram_gate_as_passed():
    assert evaluate_live_ram_gate(None, None) == {
        "live_ram_reduction_pct": None,
        "ram_gate_status": "UNVERIFIED",
    }


def test_isolated_docker_ram_option_is_opt_in_and_preserves_configured_vector_count():
    args = parse_args(["--ram-vectors", "20000", "--ram-isolated-docker"])

    assert args.ram_isolated_docker is True
    assert args.ram_vectors == 20000


def test_isolated_ram_indexing_config_is_low_enough_to_build_the_vector_index():
    config = eval_harness._isolated_ram_optimizer_config()

    assert config.indexing_threshold == 100
    assert config.default_segment_number == 1


def test_indexed_collection_wait_requires_indexed_vectors_and_optimizer_ok(monkeypatch):
    states = iter((
        SimpleNamespace(points_count=20000, indexed_vectors_count=0, optimizer_status="ok", status="green"),
        SimpleNamespace(points_count=20000, indexed_vectors_count=0, optimizer_status="ok", status="green"),
        SimpleNamespace(points_count=20000, indexed_vectors_count=20000, optimizer_status="optimizing", status="green"),
        SimpleNamespace(points_count=20000, indexed_vectors_count=20000, optimizer_status="ok", status="green"),
    ))
    reads = []

    class Client:
        def get_collection(self, collection):
            reads.append(collection)
            return next(states)

    ticks = iter((0, 1, 2, 3))
    monkeypatch.setattr(eval_harness.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(eval_harness.time, "sleep", lambda _: None)

    info = eval_harness._wait_for_indexed_collection(Client(), "ram-test", 20000)

    assert len(reads) == 4
    assert info.indexed_vectors_count == 20000
    assert info.optimizer_status == "ok"


def test_isolated_ram_measurement_gates_on_clean_process_rss_deltas(monkeypatch):
    samples = iter((
        {"rss_baseline_bytes": 100, "rss_after_bytes": 1_000_100, "rss_delta_bytes": 1_000_000,
         "rss_anon_baseline_bytes": 100, "rss_anon_after_bytes": 1_000_100,
         "rss_anon_delta_bytes": 1_000_000,
         "metric_baseline_bytes": 50, "metric_after_bytes": 800_050,
         "metric_delta_bytes": 800_000,
         "metric_baseline": {"memory_allocated_bytes": 40, "memory_active_bytes": 45, "memory_resident_bytes": 50},
         "metric_after": {"memory_allocated_bytes": 600_040, "memory_active_bytes": 700_045, "memory_resident_bytes": 800_050},
         "metric_deltas": {"memory_allocated_bytes": 600_000, "memory_active_bytes": 700_000, "memory_resident_bytes": 800_000},
         "points": 20_000, "indexed_vectors": 20_000, "optimizer_status": "ok",
         "segments_count": 1,
         "container_name": "f32", "image": "qdrant/qdrant:v1.20.3"},
        {"rss_baseline_bytes": 100, "rss_after_bytes": 800_100, "rss_delta_bytes": 800_000,
         "rss_anon_baseline_bytes": 100, "rss_anon_after_bytes": 200_100,
         "rss_anon_delta_bytes": 200_000,
         "metric_baseline_bytes": 50, "metric_after_bytes": 150_050,
         "metric_delta_bytes": 150_000,
         "metric_baseline": {"memory_allocated_bytes": 40, "memory_active_bytes": 45, "memory_resident_bytes": 50},
         "metric_after": {"memory_allocated_bytes": 100_040, "memory_active_bytes": 130_045, "memory_resident_bytes": 150_050},
         "metric_deltas": {"memory_allocated_bytes": 100_000, "memory_active_bytes": 130_000, "memory_resident_bytes": 150_000},
         "points": 20_000, "indexed_vectors": 20_000, "optimizer_status": "ok",
         "segments_count": 1,
         "container_name": "tq4", "image": "qdrant/qdrant:v1.20.3"},
    ))
    monkeypatch.setattr(eval_harness, "_measure_one_isolated_container", lambda **kwargs: next(samples))

    measured = eval_harness.measure_isolated_live_ram(20_000, 1_024)

    assert measured["live_ram_reduction_pct"] == 80.0
    assert measured["ram_gate_status"] == "PASS"
    assert measured["float32_isolated_rss_delta_bytes"] == 1_000_000
    assert measured["tq4_isolated_rss_delta_bytes"] == 800_000
    assert measured["tq4_isolated_rss_anon_delta_bytes"] == 200_000
    assert measured["live_ram_gate_measurement"] == "RssAnon_delta_bytes"
    assert measured["float32_isolated_metric_rss_baseline_bytes"] == 50
    assert measured["tq4_isolated_metric_rss_after_bytes"] == 150_050
    assert measured["float32_metric_active_delta_bytes"] == 700_000
    assert measured["float32_optimizer_status"] == measured["tq4_optimizer_status"] == "ok"


def test_process_memory_reader_uses_rssanon_and_keeps_file_pages_separate(monkeypatch):
    monkeypatch.setattr(eval_harness.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        stdout="VmRSS 1000\nRssAnon 600\nRssFile 400\nRssShmem 0\n",
    ))

    memory = eval_harness._read_container_process_memory("qdrant-test")

    assert memory["VmRSS"] == 1000
    assert memory["RssAnon"] == 600
    assert memory["RssFile"] == 400


def test_sensitive_marker_detection_does_not_require_the_full_fixture_sentence():
    marker = "EVAL45_PRIVATE_MARKER_run_role-finance"

    assert contains_sensitive_marker(marker, [marker]) is True
    assert contains_sensitive_marker("safe text", [marker]) is False
    assert evaluate_live_ram_gate(8_000_000, 1_000_000) == {
        "live_ram_reduction_pct": 87.5,
        "ram_gate_status": "PASS",
    }


def test_summary_csv_and_trace_jsonl_have_stable_output_schema(tmp_path):
    summary_path, trace_paths = write_outputs(
        out_dir=tmp_path,
        summary={
            "rbac_scenarios": 40,
            "rbac_unauthorized": 32,
            "rbac_leaks": 0,
            "rbac_errors": 0,
            "rbac_block_rate": 1.0,
            "c1_p50_ms": 1.0,
            "c1_p95_ms": 2.0,
            "c1_p99_ms": 3.0,
            "c1_error_rate": 0.0,
            "c10_p50_ms": 1.0,
            "c10_p95_ms": 2.0,
            "c10_p99_ms": 3.0,
            "c10_error_rate": 0.0,
            "analytical_ram_reduction_pct": 87.5,
            "live_ram_reduction_pct": None,
            "ram_gate_status": "UNVERIFIED",
            "float32_qdrant_telemetry_ram_usage_bytes": 0,
            "tq4_qdrant_telemetry_ram_usage_bytes": 0,
            "cloud_thb_per_1000_queries": 38.81,
            "dgx_spark_local_thb_per_1000_queries": 3.5,
        },
        traces={1: [{"query_id": "q1", "status_code": 200}], 10: []},
    )

    with summary_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["rbac_block_rate"] == "1.0"
    assert rows[0]["c10_p95_ms"] == "2.0"
    assert rows[0]["ram_gate_status"] == "UNVERIFIED"
    assert rows[0]["live_ram_reduction_pct"] == ""
    assert trace_paths[1].name == "eval4_eval5_traces_c1.jsonl"
    assert json.loads(trace_paths[1].read_text(encoding="utf-8").splitlines()[0]) == {
        "query_id": "q1", "status_code": 200,
    }
    assert trace_paths[10].read_text(encoding="utf-8") == ""


@pytest.mark.asyncio
async def test_live_eval_blocks_unauthorized_cross_tenant_and_soft_deleted_documents(tmp_path):
    result = await run(parse_args([
        "--ram-vectors", "1",
        "--queries-per-concurrency", "1",
        "--out-dir", str(tmp_path),
    ]))
    summary = result["summary"]

    assert summary["rbac_unauthorized"] >= 30
    assert summary["role_denied_cases"] >= 1
    assert summary["cross_tenant_cases"] >= 1
    assert summary["soft_deleted_cases"] >= 1
    assert summary["rbac_block_rate"] == 1.0
    assert summary["rbac_leaks"] == 0
    assert summary["rbac_errors"] == 0
    assert summary["rate_limit_fallback_responses"] == 0
    assert summary["ram_gate_status"] == "UNVERIFIED"
    assert result["leaks"] == []
    assert result["controls_failed"] == []
