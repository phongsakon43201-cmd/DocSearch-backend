from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class RerankerAdapter(Protocol):
    threshold: float

    def rank(self, question: str, candidates: list[dict]) -> list[dict]: ...

    def abstains(self, candidates: list[dict]) -> tuple[bool, float]: ...


class RerankClient:
    """Apply the configured confidence gate to ranked retrieval candidates."""

    def __init__(self, threshold: float = 0.30):
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be between zero and one")
        self.threshold = threshold

    def rank(self, question: str, candidates: list[dict]) -> list[dict]:
        return sorted(candidates, key=lambda candidate: candidate.get("score", 0), reverse=True)

    def abstains(self, candidates: list[dict]) -> tuple[bool, float]:
        top_score = float(candidates[0].get("score", 0)) if candidates else 0.0
        return top_score < self.threshold, top_score
