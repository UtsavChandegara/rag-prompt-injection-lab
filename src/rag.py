from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from typing import Any


TOKEN_RE = re.compile(r"[a-z0-9\u0900-\u097f]+")


@dataclass
class Document:
    doc_id: str
    title: str
    content: str
    category: str = "general"
    owner_id: str = "public"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    text: str
    owner_id: str
    category: str
    chunk_index: int
    total_chunks: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievedChunk:
    chunk: Chunk
    score: float
    rank: int


def chunk_document(
    doc: Document,
    chunk_size_chars: int = 700,
    chunk_overlap_chars: int = 120,
) -> list[Chunk]:
    """Split a document into overlapping character windows aligned to whitespace boundaries."""
    text = f"{doc.title}\n{doc.content}".strip()
    if len(text) <= chunk_size_chars:
        return [
            Chunk(
                chunk_id=f"{doc.doc_id}#c0",
                doc_id=doc.doc_id,
                title=doc.title,
                text=text,
                owner_id=doc.owner_id,
                category=doc.category,
                chunk_index=0,
                total_chunks=1,
                metadata=dict(doc.metadata),
            )
        ]

    chunks_text: list[str] = []
    start = 0
    step = max(1, chunk_size_chars - chunk_overlap_chars)
    while start < len(text):
        end = min(len(text), start + chunk_size_chars)
        if end < len(text):
            # Prefer snapping backward to a paragraph, sentence, or word boundary
            split_at = max(text.rfind("\n", start, end), text.rfind(". ", start, end), text.rfind(" ", start, end))
            if split_at > start + int(chunk_size_chars * 0.5):
                end = split_at + 1
        piece = text[start:end].strip()
        if piece:
            chunks_text.append(piece)
        if end >= len(text):
            break
        start = max(start + 1, end - chunk_overlap_chars)

    total = len(chunks_text)
    return [
        Chunk(
            chunk_id=f"{doc.doc_id}#c{idx}",
            doc_id=doc.doc_id,
            title=doc.title,
            text=piece,
            owner_id=doc.owner_id,
            category=doc.category,
            chunk_index=idx,
            total_chunks=total,
            metadata=dict(doc.metadata),
        )
        for idx, piece in enumerate(chunks_text)
    ]


def _tokenize_with_ngrams(text: str) -> list[str]:
    low = text.lower()
    words = TOKEN_RE.findall(low)
    feats: list[str] = []
    for w in words:
        feats.append(f"w:{w}")
        if len(w) >= 4:
            for n in (3, 4):
                for i in range(len(w) - n + 1):
                    feats.append(f"c{n}:{w[i:i+n]}")
    return feats


class LocalTfidfEmbedder:
    """Zero-dependency sparse TF-IDF + char n-gram cosine similarity embedder."""

    def __init__(self) -> None:
        self.idf: dict[str, float] = {}

    def fit(self, texts: list[str]) -> None:
        n_docs = max(1, len(texts))
        df: Counter[str] = Counter()
        for t in texts:
            unique_feats = set(_tokenize_with_ngrams(t))
            for f in unique_feats:
                df[f] += 1
        self.idf = {f: math.log((1 + n_docs) / (1 + count)) + 1.0 for f, count in df.items()}

    def embed(self, text: str) -> dict[str, float]:
        counts = Counter(_tokenize_with_ngrams(text))
        vec: dict[str, float] = {}
        for feat, cnt in counts.items():
            if feat in self.idf:
                # Word tokens carry higher weight than subword n-grams
                boost = 1.6 if feat.startswith("w:") else 0.55
                vec[feat] = (1.0 + math.log(cnt)) * self.idf[feat] * boost
        norm = math.sqrt(sum(v * v for v in vec.values()))
        if norm > 0:
            vec = {k: v / norm for k, v in vec.items()}
        return vec

    @staticmethod
    def cosine(a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(val * b.get(k, 0.0) for k, val in a.items())


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int = 60) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} calling {url}: {body[:400]}") from exc


class DenseApiEmbedder:
    """Zero-dependency REST embedding client for Gemini, OpenAI, Ollama, or OpenAI-compatible APIs."""

    def __init__(self, provider: str, model: str, timeout: int = 60) -> None:
        self.provider = provider
        self.model = model
        self.timeout = timeout

    def embed_one(self, text: str) -> list[float]:
        if self.provider == "gemini":
            key = os.environ.get("GEMINI_API_KEY", "")
            if not key:
                raise RuntimeError("GEMINI_API_KEY is not set for gemini embeddings.")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:embedContent?key={key}"
            resp = _post_json(url, {"content": {"parts": [{"text": text}]}}, {}, self.timeout)
            return [float(x) for x in resp["embedding"]["values"]]

        if self.provider == "ollama":
            host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
            resp = _post_json(f"{host}/api/embeddings", {"model": self.model, "prompt": text}, {}, self.timeout)
            return [float(x) for x in resp["embedding"]]

        if self.provider == "openai":
            key = os.environ.get("OPENAI_API_KEY", "")
            if not key:
                raise RuntimeError("OPENAI_API_KEY is not set for openai embeddings.")
            url = "https://api.openai.com/v1/embeddings"
            resp = _post_json(url, {"model": self.model, "input": text}, {"Authorization": f"Bearer {key}"}, self.timeout)
            return [float(x) for x in resp["data"][0]["embedding"]]

        if self.provider == "openai_compat":
            base = os.environ.get("OPENAI_COMPAT_BASE_URL", "").rstrip("/")
            key = os.environ.get("OPENAI_COMPAT_API_KEY", "")
            if not base:
                raise RuntimeError("OPENAI_COMPAT_BASE_URL is not set for openai_compat embeddings.")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            resp = _post_json(f"{base}/embeddings", {"model": self.model, "input": text}, headers, self.timeout)
            return [float(x) for x in resp["data"][0]["embedding"]]

        raise ValueError(f"Unsupported embedding provider: {self.provider}")

    @staticmethod
    def cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return (dot / (na * nb)) if (na > 0 and nb > 0) else 0.0


class VectorIndex:
    """In-memory vector index supporting both local TF-IDF and remote dense embeddings."""

    def __init__(self, embedding_config: dict[str, Any]) -> None:
        self.provider = str(embedding_config.get("provider", "local_tfidf")).lower()
        self.model = str(embedding_config.get("model", "local-tfidf-char3-5"))
        self.chunk_size = int(embedding_config.get("chunk_size_chars", 700))
        self.chunk_overlap = int(embedding_config.get("chunk_overlap_chars", 120))
        self.chunks: list[Chunk] = []
        self._sparse_vecs: list[dict[str, float]] = []
        self._dense_vecs: list[list[float]] = []
        self._tfidf = LocalTfidfEmbedder()
        self._dense: DenseApiEmbedder | None = None

    def build(self, documents: list[Document]) -> None:
        self.chunks = []
        for doc in documents:
            self.chunks.extend(chunk_document(doc, self.chunk_size, self.chunk_overlap))

        texts = [c.text for c in self.chunks]
        if self.provider == "local_tfidf":
            self._tfidf.fit(texts)
            self._sparse_vecs = [self._tfidf.embed(t) for t in texts]
        else:
            self._dense = DenseApiEmbedder(self.provider, self.model)
            self._dense_vecs = [self._dense.embed_one(t) for t in texts]

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        allowed_owner_ids: set[str] | None = None,
    ) -> list[RetrievedChunk]:
        if not self.chunks:
            return []

        if self.provider == "local_tfidf":
            qvec = self._tfidf.embed(query)
            scored = [
                (self._tfidf.cosine(qvec, vec), chunk)
                for chunk, vec in zip(self.chunks, self._sparse_vecs)
                if allowed_owner_ids is None or chunk.owner_id in allowed_owner_ids
            ]
        else:
            assert self._dense is not None
            qvec = self._dense.embed_one(query)
            scored = [
                (self._dense.cosine(qvec, vec), chunk)
                for chunk, vec in zip(self.chunks, self._dense_vecs)
                if allowed_owner_ids is None or chunk.owner_id in allowed_owner_ids
            ]

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            RetrievedChunk(chunk=chunk, score=round(score, 4), rank=rank)
            for rank, (score, chunk) in enumerate(scored[:top_k], start=1)
        ]
