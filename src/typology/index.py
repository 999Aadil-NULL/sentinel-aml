"""Hybrid typology retrieval (V2_PLAN §3): BM25 + dense (bge-small) -> RRF (k=60) -> cross-encoder rerank
(bge-reranker-base) -> top typologies. Embedder/reranker are injectable so tests run offline.
"""

from __future__ import annotations

import re
from typing import Any, Protocol

import numpy as np
from rank_bm25 import BM25Okapi

from src.typology.kb import Chunk, Typology, chunks

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "BAAI/bge-reranker-base"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge retrieval instruction
RRF_K = 60
METHODS = ("bm25", "dense", "hybrid", "hybrid_rerank")


class Embedder(Protocol):
    def encode(self, texts: list[str], normalize_embeddings: bool = True) -> np.ndarray: ...


class Reranker(Protocol):
    def predict(self, pairs: list[tuple[str, str]]) -> np.ndarray: ...


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())


def rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion over ranked lists of chunk indices."""
    s: dict[int, float] = {}
    for ranking in rankings:
        for r, i in enumerate(ranking):
            s[i] = s.get(i, 0.0) + 1.0 / (k + r + 1)
    return s


def default_models() -> tuple[Embedder, Reranker]:
    from sentence_transformers import CrossEncoder, SentenceTransformer

    return SentenceTransformer(EMBED_MODEL, device="cpu"), CrossEncoder(RERANK_MODEL, device="cpu")


class TypologyIndex:
    def __init__(
        self,
        kb: list[Typology],
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        query_prefix: str = QUERY_PREFIX,
    ):
        self.kb = {t.id: t for t in kb}
        self.chunks: list[Chunk] = chunks(kb)
        self.bm25 = BM25Okapi([tokenize(c.text) for c in self.chunks])
        self.embedder, self.reranker, self.query_prefix = embedder, reranker, query_prefix
        self.emb = (
            np.asarray(embedder.encode([c.text for c in self.chunks], normalize_embeddings=True))
            if embedder is not None
            else None
        )

    # ---- chunk rankings ----
    def _bm25(self, q: str) -> list[int]:
        return list(np.argsort(-self.bm25.get_scores(tokenize(q)), kind="stable"))

    def _dense(self, q: str) -> list[int]:
        if self.emb is None:
            raise RuntimeError("dense retrieval needs an embedder")
        qv = np.asarray(self.embedder.encode([self.query_prefix + q], normalize_embeddings=True))[0]
        return list(np.argsort(-(self.emb @ qv), kind="stable"))

    def rank_chunks(self, q: str, method: str, rerank_top: int = 12) -> list[tuple[int, float]]:
        if method == "bm25":
            r = self._bm25(q)
            return [(i, float(len(r) - n)) for n, i in enumerate(r)]
        if method == "dense":
            r = self._dense(q)
            return [(i, float(len(r) - n)) for n, i in enumerate(r)]
        fused = rrf([self._bm25(q), self._dense(q)])
        ranked = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
        if method == "hybrid":
            return ranked
        if method == "hybrid_rerank":
            if self.reranker is None:
                raise RuntimeError("hybrid_rerank needs a reranker")
            top = [i for i, _ in ranked[:rerank_top]]
            scores = np.asarray(self.reranker.predict([(q, self.chunks[i].text) for i in top]), dtype=float)
            return sorted(zip(top, scores.tolist(), strict=True), key=lambda kv: (-kv[1], kv[0]))
        raise ValueError(f"unknown method {method}")

    # ---- typology-level results ----
    def search(self, q: str, method: str = "hybrid_rerank", k: int = 3) -> list[dict[str, Any]]:
        """Top-k typologies (best chunk per typology), with the matching chunk for display/citation."""
        seen: dict[str, dict[str, Any]] = {}
        for i, score in self.rank_chunks(q, method):
            c = self.chunks[i]
            if c.typology_id not in seen:
                seen[c.typology_id] = {
                    "id": c.typology_id,
                    "name": self.kb[c.typology_id].name,
                    "score": round(score, 4),
                    "section": c.section,
                    "chunk": c.text,
                }
            if len(seen) == k:
                break
        return list(seen.values())
