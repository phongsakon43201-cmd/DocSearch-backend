"""Shared embedding behavior for production and deterministic local development."""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter

from docguru_backend.contracts import DENSE_DIMENSIONS


class EmbedderUnavailable(Exception):
    """The configured embedding implementation could not produce a vector."""


def embedder_mode() -> str:
    mode = os.getenv("EMBEDDER_MODE", "vllm").strip().lower()
    if mode not in {"vllm", "deterministic"}:
        raise ValueError("EMBEDDER_MODE must be 'vllm' or 'deterministic'")
    return mode


def deterministic_dense_embedding(text: str) -> list[float]:
    """Return a stable, CPU-only lexical vector with the docsearch_prod dimension."""
    normalized = text.lower()
    try:
        from docguru_ai.contract import pretokenize

        tokens = pretokenize(normalized).split()
    except (ImportError, ModuleNotFoundError):
        tokens = re.findall(r"\w+|[^\w\s]", normalized, flags=re.UNICODE)

    # Character n-grams provide useful overlap for Thai text and for partial terms.
    features = Counter(tokens)
    for token in tokens:
        padded = f"^{token}$"
        features.update(padded[index:index + 3] for index in range(max(0, len(padded) - 2)))

    vector = [0.0] * DENSE_DIMENSIONS
    for feature, count in features.items():
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % DENSE_DIMENSIONS
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + math.log1p(count))

    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude == 0:
        vector[0] = 1.0
    else:
        vector = [value / magnitude for value in vector]
    return vector
