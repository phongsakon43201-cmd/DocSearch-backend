from __future__ import annotations

import asyncio
import inspect
import json
from datetime import date
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from docguru_backend.duckdb_router import DuckDBRouter, TabularQueryAdapter, TabularQueryResult
from docguru_backend.embeddings import EmbedderUnavailable
from docguru_backend.rerank_client import RerankClient, RerankerAdapter


class QueryQuotaExceeded(Exception):
    pass


class QueryTenantNotFound(Exception):
    pass


ABSTENTION_ANSWER = "ไม่พบในเอกสาร"


@dataclass(frozen=True)
class GeneratedAnswer:
    answer_text: str
    a2ui_blocks: list[dict]


@runtime_checkable
class AnswerGeneratorAdapter(Protocol):
    def generate(
        self, question: str, ranked_chunks: list[dict], *,
        system_prompt: str | None = None, answer_language: str | None = None,
    ) -> GeneratedAnswer: ...


class QueryService:
    def __init__(
        self,
        pool,
        qdrant_store,
        *,
        reranker: RerankerAdapter | None = None,
        duckdb_router: TabularQueryAdapter | None = None,
        answer_generator: AnswerGeneratorAdapter | None = None,
    ):
        self._pool = pool
        self._qdrant = qdrant_store
        self._reranker = reranker or RerankClient()
        self._duckdb = duckdb_router or DuckDBRouter()
        self._answer_generator = answer_generator

    async def query(self, *, tenant_id, question, user_id=None, session_id=None,
                    user_roles=(), file_path_prefix=None, limit=10, threshold=None,
                    project_id=None, system_prompt=None, answer_language=None,
                    memory_enabled=None, memory_turns=None):
        quota = await self._precheck_quota(tenant_id)
        if self._qdrant is None:
            raise EmbedderUnavailable("No query embedder is configured")
        if self._qdrant.embedder is None:
            raise EmbedderUnavailable("No embedder is configured")
        try:
            dense = await asyncio.to_thread(self._qdrant.embedder, question)
        except Exception as error:
            raise EmbedderUnavailable("Configured embedder is unavailable") from error
        sparse_indices, sparse_values = self._qdrant.sparse_query_vectors(question)
        affinity = session_id or user_id
        result = await asyncio.to_thread(
            self._qdrant.hybrid_query_rrf,
            tenant_id=tenant_id,
            user_roles=user_roles,
            dense_vector=dense,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            limit=limit,
            file_path_prefix=file_path_prefix,
            route_affinity=affinity,
        )
        candidates = [
            {"score": float(point.score or 0), **(point.payload or {})}
            for point in result.points
        ]
        candidates = self._reranker.rank(question, candidates)
        abstained, top_score = self._reranker.abstains(candidates)
        effective_threshold = threshold if threshold is not None else self._reranker.threshold
        if threshold is not None:
            abstained = top_score < effective_threshold
        a2ui_blocks = None
        if abstained:
            answer = ABSTENTION_ANSWER
            answer_text = answer
            sources = []
        elif candidates and self._duckdb.is_tabular(question, candidates):
            tabular_result = await asyncio.to_thread(self._duckdb.answer, question, candidates)
            if isinstance(tabular_result, TabularQueryResult):
                answer = tabular_result.answer_text
                answer_text = tabular_result.answer_text
                a2ui_blocks = tabular_result.a2ui_blocks
            elif isinstance(tabular_result, dict):
                answer = tabular_result
                answer_text = json.dumps(tabular_result, ensure_ascii=False)
            else:
                answer = str(tabular_result)
                answer_text = answer
            sources = candidates[:limit]
        elif self._answer_generator is not None:
            generated = await asyncio.to_thread(
                self._answer_generator.generate, question, candidates[:limit],
                system_prompt=system_prompt, answer_language=answer_language,
            )
            if inspect.isawaitable(generated):
                generated = await generated
            answer = generated.answer_text
            answer_text = generated.answer_text
            a2ui_blocks = generated.a2ui_blocks
            sources = candidates[:limit]
        else:
            answer = candidates[0].get("chunk_text", "") if candidates else ABSTENTION_ANSWER
            answer_text = answer
            abstained = not bool(candidates)
            if abstained:
                sources = []
            else:
                sources = candidates[:limit]
        await self._debit_and_log(
            tenant_id=tenant_id, user_id=user_id, session_id=session_id,
            question=question, answer=answer_text, abstained=abstained, project_id=project_id,
            top_score=top_score, threshold=effective_threshold, quota=quota,
        )
        response = {
            "answer": answer,
            "abstained": abstained,
            "top_score": top_score,
            "threshold": effective_threshold,
            "sources": sources,
        }
        if a2ui_blocks is not None:
            response["a2ui_blocks"] = a2ui_blocks
        if project_id is not None:
            response["project_id"] = project_id
            response["settings"] = {
                "system_prompt": system_prompt, "answer_language": answer_language,
                "memory_enabled": memory_enabled, "memory_turns": memory_turns,
            }
        return response

    async def _precheck_quota(self, tenant_id):
        async with self._pool.acquire() as connection:
            quota = await connection.fetchrow(
                "SELECT plan_type, query_limit_monthly, queries_used_month, query_month, date_trunc('month', now())::date AS current_month FROM tenant_quotas WHERE tenant_id=$1",
                tenant_id,
            )
        if quota is None:
            raise QueryTenantNotFound
        used = quota["queries_used_month"] if quota["query_month"] == quota["current_month"] else 0
        if (quota["plan_type"] == "cloud" and quota["query_limit_monthly"] is not None
                and used >= quota["query_limit_monthly"]):
            raise QueryQuotaExceeded
        return dict(quota)

    async def _debit_and_log(self, *, tenant_id, user_id, session_id, question,
                             answer, abstained, top_score, threshold, quota, project_id=None):
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                if quota["plan_type"] == "on_premise":
                    row = await connection.fetchrow(
                        """INSERT INTO chat_history
                           (tenant_id,user_id,session_id,question,answer,abstained,top_score,threshold,project_id)
                           SELECT $1,$2,$3,$4,$5,$6,$7,$8,$9
                           WHERE EXISTS (SELECT 1 FROM tenant_quotas
                                         WHERE tenant_id=$1 AND plan_type='on_premise')
                           RETURNING id""",
                        tenant_id, user_id, session_id, question, answer, abstained, top_score, threshold, project_id,
                    )
                    if row is not None:
                        return
                quota = await connection.fetchrow(
                    "SELECT plan_type, query_limit_monthly, queries_used_month, query_month, date_trunc('month', now())::date AS current_month FROM tenant_quotas WHERE tenant_id=$1 FOR UPDATE",
                    tenant_id,
                )
                if quota is None:
                    raise QueryTenantNotFound
                month_start = quota["current_month"]
                used = quota["queries_used_month"] if quota["query_month"] == month_start else 0
                if (quota["plan_type"] == "cloud" and quota["query_limit_monthly"] is not None
                        and used >= quota["query_limit_monthly"]):
                    raise QueryQuotaExceeded
                if quota["plan_type"] == "cloud":
                    await connection.execute(
                        "UPDATE tenant_quotas SET queries_used_month=$2+1, query_month=$3 WHERE tenant_id=$1",
                        tenant_id,
                        used,
                        month_start,
                    )
                await connection.execute(
                    """INSERT INTO chat_history
                       (tenant_id,user_id,session_id,question,answer,abstained,top_score,threshold,project_id)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                    tenant_id, user_id, session_id, question, answer, abstained, top_score, threshold, project_id,
                )

    async def export_chat_logs(self, *, tenant_id, start_date=None, end_date=None,
                               dislike=None, limit=1000, offset=0):
        start_date = date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
        end_date = date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
        async with self._pool.acquire() as connection:
            exists = await connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM tenant_quotas WHERE tenant_id=$1)", tenant_id
            )
            if not exists:
                raise QueryTenantNotFound
            async with connection.transaction():
                async for row in connection.cursor(
                    """SELECT created_at, dislike, question, answer FROM chat_history
                   WHERE tenant_id=$1 AND ($2::date IS NULL OR created_at::date >= $2::date)
                     AND ($3::date IS NULL OR created_at::date <= $3::date)
                     AND ($4::boolean IS NULL OR dislike=$4)
                   ORDER BY created_at,id LIMIT $5 OFFSET $6""",
                    tenant_id, start_date, end_date, dislike, limit, offset,
                    prefetch=100,
                ):
                    yield row
