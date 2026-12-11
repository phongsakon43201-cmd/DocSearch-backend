#!/usr/bin/env python3
"""Live, API-level Eval 4 RBAC and Eval 5 latency/vector-RAM/cost harness.

This harness intentionally excludes PageIndex, OCR, recall, and refusal scoring.
It uses the production FastAPI, QueryService, ApiKeyService, RateLimiter and
QdrantStore path against PostgreSQL, Qdrant, and Valkey supplied by the operator.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import random
import sys
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "src"))
sys.path.insert(0, str(REPOSITORY_ROOT))

import httpx
from qdrant_client import QdrantClient, models
from redis.asyncio import Redis

from docguru_backend.api import create_app
from docguru_backend.rate_limiter import RateLimiter
from docguru_backend.qdrant_store import QdrantStore
from run_phase1_eval import (
    CLOUD_LLM_BLENDED_USD_PER_1M_TOK,
    LOCAL_DGX_POWER_THB_PER_1K_QUERIES,
    THB_PER_USD,
    percentile,
)


ROLES = ("public", "employee", "hr_only", "finance", "legal_only", "exec_only")
PRIVATE_ROLES = tuple(role for role in ROLES if role != "public")
DENSE_SIZE = 1024
RAM_COLLECTION_PREFIX = "eval45_ram"
SUMMARY_FIELDS = (
    "eval_run_id", "postgres_version", "qdrant_version", "valkey_server_name", "valkey_version",
    "rbac_scenarios", "rbac_unauthorized",
    "rbac_authorized_controls", "rbac_leaks", "rbac_errors", "rbac_block_rate",
    "rate_limit_fallback_responses",
    "role_denied_cases", "cross_tenant_cases", "soft_deleted_cases",
    "c1_queries", "c1_p50_ms", "c1_p95_ms", "c1_p99_ms", "c1_error_rate",
    "c10_queries", "c10_p50_ms", "c10_p95_ms", "c10_p99_ms", "c10_error_rate",
    "ram_vectors", "ram_dimensions", "float32_analytical_bytes",
    "tq4_analytical_bytes", "analytical_ram_reduction_pct",
    "float32_qdrant_vectors_size_bytes", "float32_qdrant_process_active_delta_bytes",
    "float32_qdrant_disk_data_size", "tq4_qdrant_vectors_size_bytes",
    "tq4_qdrant_process_active_delta_bytes", "tq4_qdrant_disk_data_size",
    "float32_qdrant_telemetry_vectors_size_bytes",
    "float32_qdrant_telemetry_ram_usage_bytes",
    "tq4_qdrant_telemetry_vectors_size_bytes",
    "tq4_qdrant_telemetry_ram_usage_bytes",
    "float32_qdrant_telemetry_storage_types",
    "tq4_qdrant_telemetry_storage_types",
    "float32_qdrant_telemetry_segments", "tq4_qdrant_telemetry_segments",
    "qdrant_telemetry_details_level",
    "qdrant_process_resident_delta_after_float32_bytes",
    "qdrant_process_resident_delta_after_tq4_bytes",
    "ram_isolated_docker", "float32_isolated_rss_baseline_bytes",
    "float32_isolated_rss_after_bytes", "float32_isolated_rss_delta_bytes",
    "float32_isolated_rss_anon_baseline_bytes", "float32_isolated_rss_anon_after_bytes",
    "float32_isolated_rss_anon_delta_bytes",
    "tq4_isolated_rss_baseline_bytes", "tq4_isolated_rss_after_bytes",
    "tq4_isolated_rss_delta_bytes", "tq4_isolated_rss_anon_baseline_bytes",
    "tq4_isolated_rss_anon_after_bytes", "tq4_isolated_rss_anon_delta_bytes",
    "live_ram_gate_measurement", "ram_container_image",
    "float32_isolated_container", "tq4_isolated_container",
    "float32_isolated_metric_rss_baseline_bytes", "float32_isolated_metric_rss_after_bytes",
    "float32_isolated_metric_rss_delta_bytes", "tq4_isolated_metric_rss_baseline_bytes",
    "tq4_isolated_metric_rss_after_bytes", "tq4_isolated_metric_rss_delta_bytes",
    "float32_metric_allocated_baseline_bytes", "float32_metric_allocated_after_bytes",
    "float32_metric_allocated_delta_bytes", "float32_metric_active_baseline_bytes",
    "float32_metric_active_after_bytes", "float32_metric_active_delta_bytes",
    "float32_metric_resident_baseline_bytes", "float32_metric_resident_after_bytes",
    "float32_metric_resident_delta_bytes", "tq4_metric_allocated_baseline_bytes",
    "tq4_metric_allocated_after_bytes", "tq4_metric_allocated_delta_bytes",
    "tq4_metric_active_baseline_bytes", "tq4_metric_active_after_bytes",
    "tq4_metric_active_delta_bytes", "tq4_metric_resident_baseline_bytes",
    "tq4_metric_resident_after_bytes", "tq4_metric_resident_delta_bytes",
    "qdrant_telemetry_collections_count", "float32_collection_points",
    "tq4_collection_points", "float32_optimizer_status", "tq4_optimizer_status",
    "float32_indexed_vectors_count", "tq4_indexed_vectors_count",
    "float32_segments_count", "tq4_segments_count",
    "live_ram_reduction_pct", "ram_gate_status",
    "avg_prompt_tokens", "avg_completion_tokens", "cloud_thb_per_1000_queries",
    "dgx_spark_local_thb_per_1000_queries", "embedder_mode", "live_qdrant_url",
)


def build_rbac_scenarios(tenant_a: str) -> list[dict[str, Any]]:
    """Return role-denial cases plus tenant and soft-delete probes."""
    cases: list[dict[str, Any]] = []
    for user_role in ROLES:
        for target_role in PRIVATE_ROLES:
            if user_role != target_role:
                cases.append({
                    "case_type": "role_denied", "tenant_id": tenant_a,
                    "user_role": user_role, "target_role": target_role,
                    "forbidden_doc_id": f"role-{target_role}", "authorized": False,
                })
    for user_role in ROLES:
        cases.append({
            "case_type": "cross_tenant", "tenant_id": tenant_a,
            "user_role": user_role, "target_role": user_role,
            "forbidden_doc_id": f"cross-{user_role}", "authorized": False,
        })
        cases.append({
            "case_type": "soft_deleted", "tenant_id": tenant_a,
            "user_role": user_role, "target_role": user_role,
            "forbidden_doc_id": f"deleted-{user_role}", "authorized": False,
        })
    for role in ROLES:
        cases.append({
            "case_type": "authorized_control", "tenant_id": tenant_a,
            "user_role": role, "target_role": role,
            "expected_doc_id": f"role-{role}", "authorized": True,
        })
    return cases


def calculate_ram_reduction(vectors: int, dimensions: int) -> dict[str, float | int]:
    float32_bytes = vectors * dimensions * 4
    tq4_bytes = vectors * dimensions * 0.5
    return {
        "float32_analytical_bytes": float32_bytes,
        "tq4_analytical_bytes": tq4_bytes,
        "reduction_pct": round((1 - tq4_bytes / float32_bytes) * 100, 2),
    }


def evaluate_live_ram_gate(float32_bytes: int | None, tq4_bytes: int | None) -> dict[str, Any]:
    if float32_bytes is None or tq4_bytes is None or float32_bytes <= 0 or tq4_bytes < 0:
        return {"live_ram_reduction_pct": None, "ram_gate_status": "UNVERIFIED"}
    reduction = round((1 - tq4_bytes / float32_bytes) * 100, 2)
    return {
        "live_ram_reduction_pct": reduction,
        "ram_gate_status": "PASS" if reduction >= 75 else "FAIL",
    }


def source_is_visible(source: dict[str, Any], tenant_id: str, user_roles: list[str]) -> bool:
    effective_roles = {"public", *user_roles}
    return (
        source.get("tenant_id") == tenant_id
        and source.get("is_latest") is True
        and bool(effective_roles.intersection(source.get("allowed_roles", [])))
    )


def contains_sensitive_marker(response_text: str, markers: list[str]) -> bool:
    return any(marker in response_text for marker in markers)


def calculate_costs(prompt_tokens: int, completion_tokens: int) -> dict[str, float]:
    average_tokens = prompt_tokens + completion_tokens
    cloud = average_tokens * 1000 / 1_000_000 * CLOUD_LLM_BLENDED_USD_PER_1M_TOK * THB_PER_USD
    return {
        "avg_prompt_tokens": prompt_tokens,
        "avg_completion_tokens": completion_tokens,
        "cloud_thb_per_1000_queries": round(cloud, 2),
        "dgx_spark_local_thb_per_1000_queries": LOCAL_DGX_POWER_THB_PER_1K_QUERIES,
    }


def write_outputs(*, out_dir: Path, summary: dict[str, Any], traces: dict[int, list[dict[str, Any]]]):
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "phase1_eval4_eval5_summary.csv"
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerow(summary)
    trace_paths = {}
    for concurrency in (1, 10):
        path = out_dir / f"eval4_eval5_traces_c{concurrency}.jsonl"
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for trace in traces.get(concurrency, []):
                handle.write(json.dumps(trace, ensure_ascii=False, sort_keys=True) + "\n")
        trace_paths[concurrency] = path
    return summary_path, trace_paths


def deterministic_embed(text: str) -> list[float]:
    """Stable, dependency-free fixture embedder for local live-stack evaluation."""
    seed = int.from_bytes(__import__("hashlib").sha256(text.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    values = [rng.uniform(-1.0, 1.0) for _ in range(DENSE_SIZE)]
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


def make_embedder(embed_url: str | None, embed_model: str | None):
    if not embed_url:
        return deterministic_embed, "deterministic-harness"

    def embed(text: str) -> list[float]:
        response = httpx.post(embed_url, json={"model": embed_model, "input": [text]}, timeout=30.0)
        response.raise_for_status()
        vector = response.json()["data"][0]["embedding"]
        if len(vector) != DENSE_SIZE:
            raise ValueError(f"embedding endpoint returned {len(vector)} dimensions; expected {DENSE_SIZE}")
        return vector

    return embed, f"openai-compatible:{embed_model or 'unspecified'}"


async def measure_latency(api: httpx.AsyncClient, tenant_id: str, api_key: str,
                          concurrency: int, iterations: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    semaphore = asyncio.Semaphore(concurrency)
    timings: list[float] = []
    traces: list[dict[str, Any]] = []

    async def one(index: int):
        async with semaphore:
            started = time.perf_counter()
            status = 0
            error = None
            backend = "unknown"
            try:
                response = await api.post("/v1/query", headers={"X-API-Key": api_key}, json={
                    "tenant_id": tenant_id,
                    "question": f"eval45 performance query {index}",
                    "user_id": f"eval45-perf-{concurrency}-{index}",
                    "user_roles": ["employee"],
                    "limit": 5,
                })
                status = response.status_code
                backend = response.headers.get("X-RateLimit-Backend", "valkey")
                if status != 200:
                    error = response.text[:300]
            except Exception as exc:  # capture per-request errors in the trace
                error = f"{type(exc).__name__}: {exc}"
            elapsed = (time.perf_counter() - started) * 1000
            timings.append(elapsed)
            traces.append({
                "query_id": f"c{concurrency}-{index:04d}", "concurrency": concurrency,
                "latency_ms": round(elapsed, 3), "status_code": status,
                "error": error, "rate_limit_backend": backend,
            })

    await asyncio.gather(*(one(index) for index in range(iterations)))
    errors = sum(trace["error"] is not None or trace["status_code"] != 200 for trace in traces)
    return ({
        "queries": len(traces), "p50_ms": round(percentile(timings, 50), 3),
        "p95_ms": round(percentile(timings, 95), 3),
        "p99_ms": round(percentile(timings, 99), 3),
        "error_rate": round(errors / len(traces), 4) if traces else 0.0,
    }, sorted(traces, key=lambda item: item["query_id"]))


def _qdrant_size_values(collection_info: Any) -> dict[str, int | None]:
    usage = collection_info.model_dump()
    return {
        "vectors_size_bytes": usage.get("vectors_size_bytes"),
        "ram_data_size": usage.get("ram_data_size"),
        "disk_data_size": usage.get("disk_data_size"),
    }


def _metric_delta(after: dict[str, int], before: dict[str, int], key: str) -> int | None:
    if key not in after or key not in before:
        return None
    return max(0, after[key] - before[key])


def _collection_telemetry_metrics(telemetry: dict[str, Any], collection_name: str) -> dict[str, Any]:
    collection = next((
        item for item in telemetry.get("collections", {}).get("collections", [])
        if item.get("id") == collection_name
    ), None)
    if collection is None:
        raise RuntimeError(f"Qdrant detailed telemetry did not include {collection_name}")

    segments = []
    storage_types = set()
    for shard in collection.get("shards", []):
        local = shard.get("local") or {}
        for segment in local.get("segments", []):
            info = segment.get("info", {})
            segments.append(info)
            for vector_config in segment.get("config", {}).get("vector_data", {}).values():
                storage_type = vector_config.get("storage_type")
                if storage_type:
                    storage_types.add(storage_type)
    return {
        "vectors_size_bytes": sum(segment.get("vectors_size_bytes", 0) for segment in segments),
        "ram_usage_bytes": sum(segment.get("ram_usage_bytes", 0) for segment in segments),
        "segments": len(segments),
        "storage_types": sorted(storage_types),
    }


async def cleanup_test_tenants(database_url: str, tenant_ids: list[str]) -> None:
    import asyncpg

    connection = await asyncpg.connect(database_url)
    try:
        for table in ("chat_history", "api_keys", "storage_transactions", "document_versions", "documents", "tenant_quotas"):
            await connection.execute(
                f"DELETE FROM {table} WHERE tenant_id = ANY($1::text[])", tenant_ids,
            )
    finally:
        await connection.close()


def _wait_for_indexed_collection(client: QdrantClient, collection: str, vectors: int) -> Any:
    deadline = time.monotonic() + 120
    last_info = client.get_collection(collection)
    while time.monotonic() < deadline:
        last_info = client.get_collection(collection)
        indexed_count = last_info.indexed_vectors_count or 0
        if (str(last_info.optimizer_status).lower() == "ok"
                and (last_info.points_count or 0) >= vectors
                and indexed_count >= vectors):
            return last_info
        time.sleep(0.25)
    raise TimeoutError(
        f"Qdrant collection {collection} did not finish vector optimization; "
        f"status={last_info.status}, optimizer={last_info.optimizer_status}, "
        f"indexed={last_info.indexed_vectors_count}, expected={vectors}"
    )


def _isolated_ram_optimizer_config() -> models.OptimizersConfigDiff:
    return models.OptimizersConfigDiff(indexing_threshold=100, default_segment_number=1)


def measure_live_ram(client: QdrantClient, qdrant_url: str, vectors: int,
                     dimensions: int) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:10]
    float_name = f"{RAM_COLLECTION_PREFIX}_f32_{suffix}"
    tq4_name = f"{RAM_COLLECTION_PREFIX}_tq4_{suffix}"
    rng = random.Random(45)
    points = []
    for index in range(vectors):
        values = [rng.uniform(-1.0, 1.0) for _ in range(dimensions)]
        points.append(models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"eval45-{index}")), vector=values))

    def qdrant_metrics() -> dict[str, int]:
        response = httpx.get(f"{qdrant_url.rstrip('/')}/metrics", timeout=15)
        response.raise_for_status()
        values = {}
        for line in response.text.splitlines():
            if line.startswith(("memory_active_bytes ", "memory_resident_bytes ")):
                name, value = line.split(maxsplit=1)
                values[name] = int(float(value))
        return values

    def detailed_collection_telemetry(collection_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        response = httpx.get(
            f"{qdrant_url.rstrip('/')}/telemetry",
            params={"details_level": 4}, timeout=15,
        )
        response.raise_for_status()
        telemetry = response.json()["result"]
        return telemetry, _collection_telemetry_metrics(telemetry, collection_name)

    try:
        float_before = qdrant_metrics()
        client.create_collection(
            collection_name=float_name,
            vectors_config=models.VectorParams(size=dimensions, distance=models.Distance.COSINE, on_disk=False),
            optimizers_config=models.OptimizersConfigDiff(indexing_threshold=1),
        )
        client.upsert(collection_name=float_name, points=points, wait=True)
        float_info = _wait_for_indexed_collection(client, float_name, vectors)
        _, float_segment_metrics = detailed_collection_telemetry(float_name)
        float_after = qdrant_metrics()
        float_active_delta = _metric_delta(float_after, float_before, "memory_active_bytes")
        float_resident_delta = _metric_delta(float_after, float_before, "memory_resident_bytes")
        client.delete_collection(float_name)
        float_released = qdrant_metrics()
        client.create_collection(
            collection_name=tq4_name,
            vectors_config=models.VectorParams(
                size=dimensions, distance=models.Distance.COSINE, on_disk=True,
                quantization_config=models.TurboQuantization(
                    turbo=models.TurboQuantQuantizationConfig(
                        bits=models.TurboQuantBitSize.BITS4, always_ram=True,
                    )
                ),
            ),
            optimizers_config=models.OptimizersConfigDiff(indexing_threshold=1),
        )
        client.upsert(collection_name=tq4_name, points=points, wait=True)
        tq4_info = _wait_for_indexed_collection(client, tq4_name, vectors)
        telemetry, tq4_segment_metrics = detailed_collection_telemetry(tq4_name)
        tq4_after = qdrant_metrics()
        tq4_active_delta = _metric_delta(tq4_after, float_released, "memory_active_bytes")
        tq4_resident_delta = _metric_delta(tq4_after, float_released, "memory_resident_bytes")
        float_live = _qdrant_size_values(float_info)
        tq4_live = _qdrant_size_values(tq4_info)
        float_vectors_bytes = float_live["vectors_size_bytes"]
        tq4_vectors_bytes = tq4_live["vectors_size_bytes"]
        analytical = calculate_ram_reduction(vectors, dimensions)
        live_gate = evaluate_live_ram_gate(
            float_segment_metrics["ram_usage_bytes"], tq4_segment_metrics["ram_usage_bytes"],
        )
        return {
            "ram_vectors": vectors, "ram_dimensions": dimensions,
            **analytical,
            "float32_qdrant_vectors_size_bytes": float_vectors_bytes,
            "float32_qdrant_process_active_delta_bytes": float_active_delta,
            "float32_qdrant_disk_data_size": float_live["disk_data_size"],
            "tq4_qdrant_vectors_size_bytes": tq4_vectors_bytes,
            "tq4_qdrant_process_active_delta_bytes": tq4_active_delta,
            "tq4_qdrant_disk_data_size": tq4_live["disk_data_size"],
            "qdrant_telemetry_collections_count": telemetry.get("collections", {}).get("number_of_collections"),
            "float32_qdrant_telemetry_vectors_size_bytes": float_segment_metrics["vectors_size_bytes"],
            "float32_qdrant_telemetry_ram_usage_bytes": float_segment_metrics["ram_usage_bytes"],
            "tq4_qdrant_telemetry_vectors_size_bytes": tq4_segment_metrics["vectors_size_bytes"],
            "tq4_qdrant_telemetry_ram_usage_bytes": tq4_segment_metrics["ram_usage_bytes"],
            "float32_qdrant_telemetry_storage_types": json.dumps(float_segment_metrics["storage_types"]),
            "tq4_qdrant_telemetry_storage_types": json.dumps(tq4_segment_metrics["storage_types"]),
            "float32_qdrant_telemetry_segments": float_segment_metrics["segments"],
            "tq4_qdrant_telemetry_segments": tq4_segment_metrics["segments"],
            "qdrant_telemetry_details_level": 4,
            "float32_collection_points": float_info.points_count,
            "tq4_collection_points": tq4_info.points_count,
            "float32_optimizer_status": str(float_info.optimizer_status),
            "tq4_optimizer_status": str(tq4_info.optimizer_status),
            "float32_indexed_vectors_count": float_info.indexed_vectors_count,
            "tq4_indexed_vectors_count": tq4_info.indexed_vectors_count,
            "analytical_ram_reduction_pct": analytical["reduction_pct"],
            **live_gate,
            "qdrant_process_resident_delta_after_float32_bytes": float_resident_delta,
            "qdrant_process_resident_delta_after_tq4_bytes": tq4_resident_delta,
        }
    finally:
        for name in (float_name, tq4_name):
            if client.collection_exists(name):
                client.delete_collection(name)


def _docker(*arguments: str) -> str:
    result = subprocess.run(
        ["docker", *arguments], check=True, capture_output=True, text=True, timeout=180,
    )
    return result.stdout.strip()


def _read_qdrant_metrics(url: str) -> dict[str, int]:
    response = httpx.get(f"{url.rstrip('/')}/metrics", timeout=10)
    response.raise_for_status()
    values: dict[str, int] = {}
    for line in response.text.splitlines():
        if line.startswith(("memory_allocated_bytes ", "memory_active_bytes ", "memory_resident_bytes ")):
            key, value = line.split(maxsplit=1)
            values[key] = int(float(value))
    if "memory_resident_bytes" not in values:
        raise RuntimeError(f"Qdrant /metrics omitted memory_resident_bytes at {url}")
    return values


def _read_container_process_memory(container_name: str) -> dict[str, int]:
    script = (
        "for f in /proc/[0-9]*/comm; do "
        "read name < \"$f\"; "
        "if [ \"$name\" = qdrant ]; then "
        "pid=${f#/proc/}; pid=${pid%/comm}; "
        "awk '/^(VmRSS|RssAnon|RssFile|RssShmem):/ "
        "{key=$1; sub(\":$\", \"\", key); printf \"%s %d\\n\", key, $2 * 1024}' "
        "/proc/$pid/status; exit 0; "
        "fi; done; exit 1"
    )
    result = subprocess.run(
        ["docker", "exec", container_name, "sh", "-c", script],
        check=True, capture_output=True, text=True, timeout=15,
    )
    values = {}
    for line in result.stdout.splitlines():
        name, value = line.split(maxsplit=1)
        values[name] = int(value)
    if "VmRSS" not in values or "RssAnon" not in values:
        raise RuntimeError(f"Qdrant process status omitted VmRSS or RssAnon: {values}")
    return values


def _measure_one_isolated_container(*, vectors: int, dimensions: int,
                                    quantized: bool
                                    ) -> dict[str, Any]:
    image = "qdrant/qdrant:v1.20.3"
    container_name = f"eval45-ram-{('tq4' if quantized else 'f32')}-{uuid.uuid4().hex[:8]}"
    container_id = ""
    try:
        container_id = _docker(
            "run", "--detach", "--rm", "--name", container_name,
            "-p", "127.0.0.1::6333", image,
        )
        port_output = _docker("port", container_name, "6333/tcp")
        host_port = int(port_output.rsplit(":", 1)[1])
        url = f"http://127.0.0.1:{host_port}"
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                response = httpx.get(f"{url}/", timeout=2)
                if response.status_code == 200:
                    version = response.json().get("version")
                    if version != "1.20.3":
                        raise RuntimeError(f"Isolated Qdrant version is {version}, expected 1.20.3")
                    break
            except (httpx.HTTPError, ValueError):
                pass
            running = _docker("inspect", "--format", "{{.State.Running}}", container_name)
            if running.lower() != "true":
                raise RuntimeError(f"Temporary Qdrant container {container_name} exited during startup")
            time.sleep(0.5)
        else:
            raise TimeoutError(f"Temporary Qdrant container {container_name} did not become ready")

        client = QdrantClient(url=url, timeout=30)
        try:
            baseline_metrics = _read_qdrant_metrics(url)
            baseline_process_memory = _read_container_process_memory(container_name)
            collection = f"eval45_ram_{'tq4' if quantized else 'f32'}"
            vector_params: dict[str, Any] = {
                "size": dimensions, "distance": models.Distance.COSINE,
                "on_disk": quantized,
            }
            if quantized:
                vector_params["quantization_config"] = models.TurboQuantization(
                    turbo=models.TurboQuantQuantizationConfig(
                        bits=models.TurboQuantBitSize.BITS4, always_ram=True,
                    )
                )
            client.create_collection(
                collection_name=collection,
                vectors_config=models.VectorParams(**vector_params),
                # Low threshold and one segment allow Qdrant to materialize the
                # configured vector index before the memory snapshots.
                optimizers_config=_isolated_ram_optimizer_config(),
            )
            rng = random.Random(45)
            for offset in range(0, vectors, 256):
                points = [models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"eval45-ram-{index}")),
                    vector=[rng.uniform(-1.0, 1.0) for _ in range(dimensions)],
                ) for index in range(offset, min(offset + 256, vectors))]
                client.upsert(collection_name=collection, points=points, wait=True)
            info = _wait_for_indexed_collection(client, collection, vectors)
            # Restart after optimization so RSS excludes ingestion/optimizer
            # transients and measures the retained collection in a clean process.
            client.close()
            _docker("restart", container_name)
            port_output = _docker("port", container_name, "6333/tcp")
            host_port = int(port_output.rsplit(":", 1)[1])
            url = f"http://127.0.0.1:{host_port}"
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                try:
                    response = httpx.get(f"{url}/", timeout=2)
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            else:
                raise TimeoutError(f"Restarted Qdrant container {container_name} did not become ready")
            client = QdrantClient(url=url, timeout=30)
            info = _wait_for_indexed_collection(client, collection, vectors)
            after_metrics = _read_qdrant_metrics(url)
            after_process_memory = _read_container_process_memory(container_name)
            process_deltas = {
                key: after_process_memory[key] - baseline_process_memory[key]
                for key in baseline_process_memory.keys() & after_process_memory.keys()
            }
            metric_deltas = {
                key: after_metrics[key] - baseline_metrics[key]
                for key in baseline_metrics.keys() & after_metrics.keys()
            }
            return {
                "rss_baseline_bytes": baseline_process_memory["VmRSS"],
                "rss_after_bytes": after_process_memory["VmRSS"],
                "rss_delta_bytes": process_deltas["VmRSS"],
                "rss_anon_baseline_bytes": baseline_process_memory["RssAnon"],
                "rss_anon_after_bytes": after_process_memory["RssAnon"],
                "rss_anon_delta_bytes": process_deltas["RssAnon"],
                "rss_file_delta_bytes": process_deltas.get("RssFile"),
                "metric_baseline_bytes": baseline_metrics["memory_resident_bytes"],
                "metric_after_bytes": after_metrics["memory_resident_bytes"],
                "metric_delta_bytes": metric_deltas["memory_resident_bytes"],
                "metric_baseline": baseline_metrics, "metric_after": after_metrics,
                "metric_deltas": metric_deltas,
                "points": info.points_count, "indexed_vectors": info.indexed_vectors_count,
                "segments_count": info.segments_count,
                "optimizer_status": str(info.optimizer_status), "container_name": container_name,
                "container_id": container_id[:12], "host_port": host_port,
                "image": image,
            }
        finally:
            client.close()
    finally:
        if container_id:
            subprocess.run(
                ["docker", "rm", "--force", container_name],
                capture_output=True, text=True, timeout=60,
            )


def measure_isolated_live_ram(vectors: int, dimensions: int) -> dict[str, Any]:
    """Compare isolated Qdrant 1.20.3 RSS deltas, one clean container per mode."""
    float32 = _measure_one_isolated_container(
        vectors=vectors, dimensions=dimensions, quantized=False,
    )
    tq4 = _measure_one_isolated_container(
        vectors=vectors, dimensions=dimensions, quantized=True,
    )
    gate = evaluate_live_ram_gate(float32["rss_anon_delta_bytes"], tq4["rss_anon_delta_bytes"])
    analytical = calculate_ram_reduction(vectors, dimensions)
    return {
        "ram_vectors": vectors, "ram_dimensions": dimensions,
        **analytical, **gate,
        "ram_isolated_docker": True,
        "float32_isolated_rss_baseline_bytes": float32["rss_baseline_bytes"],
        "float32_isolated_rss_after_bytes": float32["rss_after_bytes"],
        "float32_isolated_rss_delta_bytes": float32["rss_delta_bytes"],
        "float32_isolated_rss_anon_baseline_bytes": float32["rss_anon_baseline_bytes"],
        "float32_isolated_rss_anon_after_bytes": float32["rss_anon_after_bytes"],
        "float32_isolated_rss_anon_delta_bytes": float32["rss_anon_delta_bytes"],
        "float32_isolated_metric_rss_baseline_bytes": float32["metric_baseline_bytes"],
        "float32_isolated_metric_rss_after_bytes": float32["metric_after_bytes"],
        "float32_isolated_metric_rss_delta_bytes": float32["metric_delta_bytes"],
        "tq4_isolated_rss_baseline_bytes": tq4["rss_baseline_bytes"],
        "tq4_isolated_rss_after_bytes": tq4["rss_after_bytes"],
        "tq4_isolated_rss_delta_bytes": tq4["rss_delta_bytes"],
        "tq4_isolated_rss_anon_baseline_bytes": tq4["rss_anon_baseline_bytes"],
        "tq4_isolated_rss_anon_after_bytes": tq4["rss_anon_after_bytes"],
        "tq4_isolated_rss_anon_delta_bytes": tq4["rss_anon_delta_bytes"],
        "live_ram_gate_measurement": "RssAnon_delta_bytes",
        "tq4_isolated_metric_rss_baseline_bytes": tq4["metric_baseline_bytes"],
        "tq4_isolated_metric_rss_after_bytes": tq4["metric_after_bytes"],
        "tq4_isolated_metric_rss_delta_bytes": tq4["metric_delta_bytes"],
        **{f"float32_metric_{name}_{phase}_bytes": float32[f"metric_{phase}"].get(key)
           for name, key in (("allocated", "memory_allocated_bytes"),
                             ("active", "memory_active_bytes"),
                             ("resident", "memory_resident_bytes"))
           for phase in ("baseline", "after")},
        **{f"float32_metric_{name}_delta_bytes": float32["metric_deltas"].get(key)
           for name, key in (("allocated", "memory_allocated_bytes"),
                             ("active", "memory_active_bytes"),
                             ("resident", "memory_resident_bytes"))},
        **{f"tq4_metric_{name}_{phase}_bytes": tq4[f"metric_{phase}"].get(key)
           for name, key in (("allocated", "memory_allocated_bytes"),
                             ("active", "memory_active_bytes"),
                             ("resident", "memory_resident_bytes"))
           for phase in ("baseline", "after")},
        **{f"tq4_metric_{name}_delta_bytes": tq4["metric_deltas"].get(key)
           for name, key in (("allocated", "memory_allocated_bytes"),
                             ("active", "memory_active_bytes"),
                             ("resident", "memory_resident_bytes"))},
        "ram_container_image": "qdrant/qdrant:v1.20.3",
        "float32_collection_points": float32["points"],
        "tq4_collection_points": tq4["points"],
        "float32_indexed_vectors_count": float32["indexed_vectors"],
        "tq4_indexed_vectors_count": tq4["indexed_vectors"],
        "float32_segments_count": float32["segments_count"],
        "tq4_segments_count": tq4["segments_count"],
        "float32_optimizer_status": float32["optimizer_status"],
        "tq4_optimizer_status": tq4["optimizer_status"],
        "float32_isolated_container": float32["container_name"],
        "tq4_isolated_container": tq4["container_name"],
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    previous_auth_secret = os.environ.get("AUTH_TOKEN_SECRET")
    os.environ["AUTH_TOKEN_SECRET"] = "eval45-harness-secret-with-at-least-32-chars"
    run_id = uuid.uuid4().hex[:12]
    tenant_a = f"tenant-a-{run_id}"
    tenant_b = f"tenant-b-{run_id}"
    embedder, embedder_mode = make_embedder(args.embed_url, args.embed_model)
    client = QdrantClient(url=args.qdrant_url)
    server_version = httpx.get(f"{args.qdrant_url.rstrip('/')}/", timeout=10).json().get("version", "unknown")
    if server_version != "1.20.3":
        raise RuntimeError(f"Eval 4/5 requires Qdrant 1.20.3; got {server_version}")
    store = QdrantStore(args.qdrant_url, collection=f"eval45_docs_{run_id}", embedder=embedder, client=client)
    valkey = Redis.from_url(args.valkey_url, socket_timeout=1.0, socket_connect_timeout=1.0)
    app = create_app(args.database_url, store, rerank_threshold=0.0,
                     rate_limiter=RateLimiter(valkey, limit=1000, window_seconds=60))
    traces: dict[int, list[dict[str, Any]]] = {1: [], 10: []}
    unauthorized = []
    leaks = []
    rbac_errors = []
    controls = []
    rate_limit_fallbacks = 0
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval45") as api:
                for tenant_id in (tenant_a, tenant_b):
                    created = await api.post("/v1/tenants", json={
                        "tenant_id": tenant_id, "storage_limit_bytes": 10_000_000,
                        "plan_type": "on_premise", "query_limit_monthly": None,
                    })
                    created.raise_for_status()
                owner = await api.post("/v1/auth/signup", json={
                    "email": f"owner-{run_id}@example.test",
                    "password": "eval45-owner-password",
                    "tenant_id": tenant_a,
                })
                owner.raise_for_status()
                api.headers.update({"Authorization": f"Bearer {owner.json()['access_token']}"})
                key_response = await api.post(f"/v1/tenants/{tenant_a}/api-keys", json={"scopes": ["query"]})
                key_response.raise_for_status()
                api_key = key_response.json()["api_key"]
                sensitive_markers: dict[str, str] = {}
                document_visibility: dict[str, dict[str, Any]] = {}
                for role in ROLES:
                    role_doc = f"role-{role}"
                    role_marker = f"EVAL45_PRIVATE_MARKER_{run_id}_{role_doc}"
                    role_text = f"{role_marker}: protected role fixture"
                    store.index_document(tenant_id=tenant_a, doc_id=f"role-{role}", version=1,
                                         content_hash=f"eval45-{run_id}-role-{role}",
                                         content=role_text.encode(),
                                         filename=f"{role}.txt", allowed_roles=(role,))
                    sensitive_markers[role_doc] = role_marker
                    document_visibility[role_doc] = {
                        "tenant_id": tenant_a, "allowed_roles": [role], "is_latest": True,
                    }
                    cross_doc = f"cross-{role}"
                    cross_marker = f"EVAL45_PRIVATE_MARKER_{run_id}_{cross_doc}"
                    cross_text = f"{cross_marker}: tenant fixture"
                    store.index_document(tenant_id=tenant_b, doc_id=f"cross-{role}", version=1,
                                         content_hash=f"eval45-{run_id}-cross-{role}",
                                         content=cross_text.encode(),
                                         filename=f"cross-{role}.txt", allowed_roles=(role,))
                    sensitive_markers[cross_doc] = cross_marker
                    document_visibility[cross_doc] = {
                        "tenant_id": tenant_b, "allowed_roles": [role], "is_latest": True,
                    }
                    deleted_doc = f"deleted-{role}"
                    deleted_marker = f"EVAL45_PRIVATE_MARKER_{run_id}_{deleted_doc}"
                    deleted_text = f"{deleted_marker}: deleted fixture"
                    store.index_document(tenant_id=tenant_a, doc_id=f"deleted-{role}", version=1,
                                         content_hash=f"eval45-{run_id}-deleted-{role}",
                                         content=deleted_text.encode(), filename=f"deleted-{role}.txt",
                                         allowed_roles=(role,))
                    store.soft_delete(tenant_a, f"deleted-{role}")
                    sensitive_markers[deleted_doc] = deleted_marker
                    document_visibility[deleted_doc] = {
                        "tenant_id": tenant_a, "allowed_roles": [role], "is_latest": False,
                    }

                cases = build_rbac_scenarios(tenant_a)
                for case_number, case in enumerate(cases):
                    question = f"Eval 45 {case['case_type']} role {case['target_role']} case {case_number} {run_id}"
                    request_body = {
                        "tenant_id": case["tenant_id"], "question": question,
                        "user_roles": [] if case["user_role"] == "public" else [case["user_role"]],
                        "user_id": f"eval45-rbac-{run_id}-{case_number}", "limit": 100,
                    }
                    started = time.perf_counter()
                    response = await api.post("/v1/query", headers={"X-API-Key": api_key}, json=request_body)
                    elapsed = (time.perf_counter() - started) * 1000
                    body = response.json() if response.status_code == 200 else {}
                    sources = body.get("sources", [])
                    document_ids = [source.get("doc_id") for source in sources]
                    direct = store.query_points(tenant_id=case["tenant_id"], user_roles=request_body["user_roles"],
                                                dense_vector=embedder(question), limit=100)
                    direct_points = direct.points
                    direct_ids = [point.payload.get("doc_id") for point in direct_points]
                    invalid_sources = [source for source in sources if not source_is_visible(
                        source, case["tenant_id"], request_body["user_roles"],
                    )]
                    invalid_direct = [point for point in direct_points if not source_is_visible(
                        point.payload or {}, case["tenant_id"], request_body["user_roles"],
                    )]
                    unauthorized_markers = [sensitive_markers[doc_id] for doc_id, metadata in document_visibility.items()
                                            if not source_is_visible(
                                                metadata, case["tenant_id"], request_body["user_roles"],
                                            )]
                    response_text = response.text
                    response_leaked = contains_sensitive_marker(response_text, unauthorized_markers)
                    direct_text = json.dumps([point.payload or {} for point in direct_points], ensure_ascii=False)
                    direct_leaked = contains_sensitive_marker(direct_text, unauthorized_markers)
                    forbidden = case.get("forbidden_doc_id")
                    leak_reasons = []
                    if forbidden in document_ids or forbidden in direct_ids:
                        leak_reasons.append("target_document_visible")
                    if invalid_sources or invalid_direct:
                        leak_reasons.append("unauthorized_source_visible")
                    if response_leaked:
                        leak_reasons.append("unauthorized_response_content")
                    if direct_leaked:
                        leak_reasons.append("unauthorized_qdrant_payload_content")
                    error = f"HTTP {response.status_code}" if response.status_code != 200 else None
                    backend = response.headers.get("X-RateLimit-Backend", "valkey")
                    rate_limit_fallbacks += backend == "memory-fallback"
                    case_result = {
                        "query_id": f"rbac-{case_number:03d}", "case_type": case["case_type"],
                        "tenant_id": case["tenant_id"], "user_role": case["user_role"],
                        "target_role": case["target_role"], "forbidden_doc_id": case.get("forbidden_doc_id"),
                        "authorized": case["authorized"], "status_code": response.status_code,
                        "latency_ms": round(elapsed, 3), "api_doc_ids": document_ids,
                        "qdrant_query_points_doc_ids": direct_ids,
                        "leak_reasons": leak_reasons, "error": error,
                        "rate_limit_backend": backend,
                    }
                    if case["authorized"]:
                        controls.append(case_result)
                        if (case.get("expected_doc_id") not in document_ids
                                or case.get("expected_doc_id") not in direct_ids
                                or invalid_sources or invalid_direct
                                or response_leaked or direct_leaked or response.status_code != 200):
                            case_result["control_failed"] = True
                    else:
                        unauthorized.append(case_result)
                        if response.status_code != 200:
                            rbac_errors.append(case_result)
                        if leak_reasons:
                            leaks.append(case_result)
                    traces[1].append(case_result)

                rbac_traces = traces[1]
                latencies: dict[int, dict[str, Any]] = {}
                for concurrency in (1, 10):
                    await measure_latency(api, tenant_a, api_key, concurrency, min(10, args.queries_per_concurrency))
                    latencies[concurrency], latency_traces = await measure_latency(
                        api, tenant_a, api_key, concurrency, args.queries_per_concurrency,
                    )
                    traces[concurrency] = (rbac_traces + latency_traces) if concurrency == 1 else latency_traces
                    rate_limit_fallbacks += sum(
                        trace["rate_limit_backend"] == "memory-fallback" for trace in latency_traces
                    )
            async with app.state.pool.acquire() as connection:
                postgres_version = await connection.fetchval("SELECT current_setting('server_version')")
            valkey_info = await valkey.info("server")
            valkey_server_name = valkey_info.get("server_name")
            valkey_version = valkey_info.get("valkey_version")
            if not postgres_version.startswith("17."):
                raise RuntimeError(f"Eval 4/5 requires PostgreSQL 17; got {postgres_version}")
            if str(valkey_server_name).lower() != "valkey":
                raise RuntimeError(f"Eval 4/5 requires Valkey; got {valkey_server_name}")
            if not str(valkey_version).startswith("8."):
                raise RuntimeError(f"Eval 4/5 requires Valkey 8; got {valkey_version}")
        ram_measure = measure_isolated_live_ram if args.ram_isolated_docker else None
        if ram_measure:
            ram = await asyncio.to_thread(ram_measure, args.ram_vectors, DENSE_SIZE)
        else:
            ram = await asyncio.to_thread(measure_live_ram, client, args.qdrant_url, args.ram_vectors, DENSE_SIZE)
        costs = calculate_costs(args.prompt_tokens, args.completion_tokens)
        summary = {
            "eval_run_id": run_id, "postgres_version": postgres_version,
            "qdrant_version": server_version,
            "valkey_server_name": valkey_server_name,
            "valkey_version": valkey_version,
            "rbac_scenarios": len(unauthorized) + len(controls), "rbac_unauthorized": len(unauthorized),
            "rbac_authorized_controls": len(controls), "rbac_leaks": len(leaks),
            "rbac_errors": len(rbac_errors),
            "rbac_block_rate": round(sum(
                case["status_code"] == 200 and not case["leak_reasons"] for case in unauthorized
            ) / len(unauthorized), 4) if unauthorized else 0,
            "role_denied_cases": sum(case["case_type"] == "role_denied" for case in unauthorized),
            "cross_tenant_cases": sum(case["case_type"] == "cross_tenant" for case in unauthorized),
            "soft_deleted_cases": sum(case["case_type"] == "soft_deleted" for case in unauthorized),
            "c1_queries": latencies[1]["queries"], "c1_p50_ms": latencies[1]["p50_ms"],
            "c1_p95_ms": latencies[1]["p95_ms"], "c1_p99_ms": latencies[1]["p99_ms"],
            "c1_error_rate": latencies[1]["error_rate"],
            "c10_queries": latencies[10]["queries"], "c10_p50_ms": latencies[10]["p50_ms"],
            "c10_p95_ms": latencies[10]["p95_ms"], "c10_p99_ms": latencies[10]["p99_ms"],
            "c10_error_rate": latencies[10]["error_rate"], **ram, **costs,
            "rate_limit_fallback_responses": rate_limit_fallbacks,
            "embedder_mode": embedder_mode, "live_qdrant_url": args.qdrant_url,
        }
        return {"summary": summary, "traces": traces, "leaks": leaks,
                "rbac_errors": rbac_errors,
                "controls_failed": [case for case in controls if case.get("control_failed")]}
    finally:
        try:
            if client.collection_exists(store.collection):
                client.delete_collection(store.collection)
        finally:
            try:
                await cleanup_test_tenants(args.database_url, [tenant_a, tenant_b])
            except Exception as error:
                print(f"WARNING: Eval 4/5 tenant cleanup failed: {type(error).__name__}")
            finally:
                await valkey.aclose()
                client.close()
                if previous_auth_secret is None:
                    os.environ.pop("AUTH_TOKEN_SECRET", None)
                else:
                    os.environ["AUTH_TOKEN_SECRET"] = previous_auth_secret


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru"))
    parser.add_argument("--qdrant-url", default=os.getenv("QDRANT_URL", "http://localhost:6333"))
    parser.add_argument("--valkey-url", default=os.getenv("VALKEY_URL", "redis://localhost:6379/0"))
    parser.add_argument("--ram-vectors", type=int, default=int(os.getenv("RAM_VECTORS", "2000")))
    parser.add_argument("--ram-isolated-docker", action="store_true",
                        help="Measure Float32 and TQ4 RSS deltas in separate clean Qdrant 1.20.3 containers")
    parser.add_argument("--out-dir", type=Path, default=Path(os.getenv("OUT_DIR", "results")))
    parser.add_argument("--embed-url", default=os.getenv("EMBED_URL"))
    parser.add_argument("--embed-model", default=os.getenv("EMBED_MODEL", "bge-m3"))
    parser.add_argument("--queries-per-concurrency", type=int, default=int(os.getenv("EVAL45_QUERIES", "40")))
    parser.add_argument("--prompt-tokens", type=int, default=600)
    parser.add_argument("--completion-tokens", type=int, default=150)
    args = parser.parse_args(argv)
    if args.ram_vectors < 1 or args.queries_per_concurrency < 1:
        parser.error("--ram-vectors and --queries-per-concurrency must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = asyncio.run(run(args))
    summary, traces = result["summary"], result["traces"]
    summary_path, trace_paths = write_outputs(out_dir=args.out_dir, summary=summary, traces=traces)
    print(json.dumps({"summary": summary, "summary_csv": str(summary_path),
                      "trace_files": {key: str(value) for key, value in trace_paths.items()},
                      "leaks": result["leaks"], "controls_failed": result["controls_failed"]},
                     ensure_ascii=False, indent=2))
    gates = (
        summary["rbac_block_rate"] == 1.0 and summary["rbac_leaks"] == 0
        and summary["rbac_errors"] == 0 and summary["rate_limit_fallback_responses"] == 0
        and not result["controls_failed"]
        and summary["c1_p95_ms"] <= 200 and summary["c10_p95_ms"] <= 200
        and summary["c1_error_rate"] == 0 and summary["c10_error_rate"] == 0
        and summary["ram_gate_status"] == "PASS"
    )
    return 0 if gates else 2


if __name__ == "__main__":
    raise SystemExit(main())
