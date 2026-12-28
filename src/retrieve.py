"""Search the handbook index: keyword (BM25), vector (cosine), or hybrid (RRF).

No model in the path. search() returns clause ids with scores, so retrieval can
be tested on labelled queries before any draft is written.

Order of operations, and why:

    1. access filter   only chunks this requester may see (policy, or their own),
                       applied BEFORE scoring so nothing else can rank
    2. in-force filter drop clauses whose effective date is in the future
    3. rank            keyword list, vector list, fused with RRF (hybrid)
    4. threshold       a chunk must clear a keyword OR a vector floor, otherwise
                       it is noise; if nothing clears, evidence is "missing"
    5. supersession    drop a clause that something newer replaced (unless the
                       query names it) and put its replacement in its place
    6. conflicts       if one clause of a known conflicting pair is in the top k AND the
                       query is about the pair's topic (topic_terms in conflicts.json),
                       bring its partner in: a person must see both
    7. top k
"""

from __future__ import annotations

import json
import math
import pathlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Literal

from src.ingest import EMBED_MODEL, INDEX_DIR, ROOT, Chunk

Mode = Literal["keyword", "vector", "hybrid"]

CONFLICTS_FILE = ROOT / "data" / "handbook" / "conflicts.json"

K_DEFAULT = 5
CANDIDATES = 20        # per list, before fusion
RRF_K = 60             # standard reciprocal rank fusion constant
# Relevance floors (calibrated on the labelled set, see docs/retrieval-report.md).
# A chunk is a candidate only if it clears at least one of them.
KEYWORD_MIN = 2.0      # BM25 score
VECTOR_MIN = 0.62      # cosine similarity, bge-small-en-v1.5 with its query prefix

_STOP = set("""a an and are as at be been but by can could do does for from had has have
how i if in into is it its me my of on or our so than that the their them then there these
they this to was we were what when where which who will with would you your yes no not am
any all also just please hi hello thanks thank""".split())
_TOKEN = re.compile(r"\d+\.\d+[a-z]?|[a-záéíóúñü]+|\d+")


def tokenize(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text.lower()):
        if t in _STOP:
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]          # crude plural folding: sessions -> session
        out.append(t)
    return out


def query_names_clause(query: str, clause_id: str) -> bool:
    """True if the query explicitly names this clause id (4.2 does not match 4.2a)."""
    return re.search(rf"(?<![\w.]){re.escape(clause_id)}(?![\w]|\.\d)", query) is not None


# --------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------

class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs, self.k1, self.b = docs, k1, b
        self.avgdl = sum(len(d) for d in docs) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def score(self, query: list[str], i: int) -> float:
        tf, dl, s = self.tf[i], len(self.docs[i]), 0.0
        for t in query:
            if t in tf:
                f = tf[t]
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return s


@dataclass
class Index:
    chunks: list[Chunk]
    vectors: object                  # numpy [n, d], L2-normalised
    bm25: BM25
    conflicts: list[dict]
    manifest: dict

    @property
    def by_id(self) -> dict[str, int]:
        return {c.clause_id: i for i, c in enumerate(self.chunks)}


def load_index(index_dir: pathlib.Path = INDEX_DIR) -> Index:
    import numpy as np

    if not (index_dir / "chunks.jsonl").exists():
        raise FileNotFoundError(f"{index_dir}/chunks.jsonl not found. Run: python scripts/ingest.py")
    chunks = [Chunk(**json.loads(line)) for line in
              (index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    vectors = np.load(index_dir / "vectors.npy")
    manifest = json.loads((index_dir / "manifest.json").read_text())
    conflicts = json.loads(CONFLICTS_FILE.read_text())["conflicts"] if CONFLICTS_FILE.exists() else []
    return Index(chunks, vectors, BM25([tokenize(c.search_text) for c in chunks]), conflicts, manifest)


@lru_cache(maxsize=1)
def _embedder():
    import os
    if os.getenv("VERCEL"):                 # only /tmp is writable on Vercel
        os.environ.setdefault("HF_HOME", "/tmp/hf")
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        os.environ.setdefault("FASTEMBED_CACHE_PATH", "/tmp/fastembed_cache")
    from fastembed import TextEmbedding
    cache_dir = os.getenv("FASTEMBED_CACHE_PATH")
    return TextEmbedding(EMBED_MODEL, cache_dir=cache_dir) if cache_dir else TextEmbedding(EMBED_MODEL)


@lru_cache(maxsize=256)
def embed_query(query: str):
    import numpy as np
    v = np.array(next(iter(_embedder().query_embed([query]))), dtype="float32")
    return v / max(float(np.linalg.norm(v)), 1e-12)


# --------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------

@dataclass
class Hit:
    clause_id: str
    rank: int
    score: float                     # the score the mode ranks by (RRF for hybrid)
    keyword_score: float
    keyword_rank: int | None
    vector_score: float
    vector_rank: int | None
    chunk: Chunk
    via: str = "search"              # search | replaces_superseded | conflict_partner

    def as_dict(self, with_text: bool = True) -> dict:
        d = {
            "clause_id": self.clause_id, "rank": self.rank, "score": round(self.score, 4),
            "keyword_score": round(self.keyword_score, 3), "keyword_rank": self.keyword_rank,
            "vector_score": round(self.vector_score, 4), "vector_rank": self.vector_rank,
            "via": self.via, "title": self.chunk.title,
            "effective_date": self.chunk.effective_date,
            "superseded_by": self.chunk.superseded_by,
        }
        if with_text:
            d["text"] = self.chunk.text
        return d


@dataclass
class Retrieval:
    query: str
    mode: Mode
    k: int
    hits: list[Hit]
    dropped_superseded: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    best_keyword: float = 0.0
    best_vector: float = 0.0
    requester: str | None = None
    visible_chunks: int = 0

    @property
    def ids(self) -> list[str]:
        return [h.clause_id for h in self.hits]

    @property
    def cleared_threshold(self) -> bool:
        return bool(self.hits)

    @property
    def stale_replacements(self) -> dict[str, str]:
        """{replacement_id: superseded_id} for superseded clauses that ranked and were swapped out."""
        return {d["replaced_by"]: d["clause_id"] for d in self.dropped_superseded
                if d["replaced_by"] in self.ids}

    def as_dict(self, with_text: bool = True) -> dict:
        return {
            "query": self.query, "mode": self.mode, "k": self.k,
            "requester": self.requester, "visible_chunks": self.visible_chunks,
            "cleared_threshold": self.cleared_threshold,
            "best_keyword_score": round(self.best_keyword, 3),
            "best_vector_score": round(self.best_vector, 4),
            "thresholds": {"keyword_min": KEYWORD_MIN, "vector_min": VECTOR_MIN},
            "clause_ids": self.ids,
            "hits": [h.as_dict(with_text) for h in self.hits],
            "dropped_superseded": self.dropped_superseded,
            "conflicts": self.conflicts,
        }


def search(query: str, k: int = K_DEFAULT, *, mode: Mode = "hybrid",
           requester: str | None = None, as_of: date | None = None,
           index: Index | None = None) -> Retrieval:
    import numpy as np

    index = index or _default_index()
    as_of = as_of or date.today()

    # 1-2. access and in-force filters, before any scoring
    visible = [i for i, c in enumerate(index.chunks)
               if (c.owner == "policy" or (requester is not None and c.owner == requester))
               and date.fromisoformat(c.effective_date) <= as_of]

    q_tokens = tokenize(query)
    kw = {i: index.bm25.score(q_tokens, i) for i in visible}
    qv = embed_query(query)
    vec = {i: float(np.dot(index.vectors[i], qv)) for i in visible}

    kw_order = [i for i in sorted(visible, key=lambda i: -kw[i]) if kw[i] > 0]
    vec_order = sorted(visible, key=lambda i: -vec[i])
    kw_rank = {i: r for r, i in enumerate(kw_order, 1)}
    vec_rank = {i: r for r, i in enumerate(vec_order, 1)}

    # 3. rank
    if mode == "keyword":
        ranked = [(i, kw[i]) for i in kw_order]
    elif mode == "vector":
        ranked = [(i, vec[i]) for i in vec_order]
    elif mode == "hybrid":
        fused: dict[int, float] = {}
        for order in (kw_order[:CANDIDATES], vec_order[:CANDIDATES]):
            for r, i in enumerate(order, 1):
                fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + r)
        ranked = sorted(fused.items(), key=lambda t: -t[1])
    else:
        raise ValueError(f"unknown mode {mode!r}")

    # 4. threshold: a chunk must clear the floor of a signal the mode uses
    def clears(i: int) -> bool:
        if mode == "keyword":
            return kw[i] >= KEYWORD_MIN
        if mode == "vector":
            return vec[i] >= VECTOR_MIN
        return kw[i] >= KEYWORD_MIN or vec[i] >= VECTOR_MIN

    ranked = [(i, s) for i, s in ranked if clears(i)]

    def hit(i: int, score: float, via: str = "search") -> Hit:
        c = index.chunks[i]
        return Hit(c.clause_id, 0, score, kw[i], kw_rank.get(i), vec[i], vec_rank.get(i), c, via)

    # 5. supersession: swap an outdated clause for its replacement, in place
    by_id = index.by_id
    hits: list[Hit] = []
    dropped: list[dict] = []
    seen: set[str] = set()
    for raw_rank, (i, s) in enumerate(ranked, 1):
        if len(hits) >= k:
            break
        c = index.chunks[i]
        if c.superseded_by and not query_names_clause(query, c.clause_id):
            dropped.append({"clause_id": c.clause_id, "replaced_by": c.superseded_by,
                            "raw_rank": raw_rank, "keyword_rank": kw_rank.get(i)})
            j = by_id.get(c.superseded_by)
            if j is not None and j in vec and c.superseded_by not in seen:
                hits.append(hit(j, s, "replaces_superseded"))
                seen.add(c.superseded_by)
            continue
        if c.clause_id not in seen:
            hits.append(hit(i, s))
            seen.add(c.clause_id)

    # 6. known conflicts: a person must see both sides
    conflicts = []
    q_set = set(q_tokens)
    for pair in index.conflicts:
        a, b = pair["clause_ids"]
        present = [x for x in (a, b) if x in seen]
        if not present:
            continue
        # Week 4: only raise the flag when the query is about the pair's topic. Without
        # this, 5.1 landing in the top k for a GP or chiropractic query dragged 8.3 in and
        # marked unrelated answers "conflicting" (4 false alarms in 33 eval cases).
        # Pairs without topic_terms keep the old behaviour.
        terms = pair.get("topic_terms")
        if terms and not (q_set & set(tokenize(" ".join(terms)))):
            continue
        for x in (a, b):
            if x not in seen and by_id.get(x) in vec:
                partner = hit(by_id[x], 0.0, "conflict_partner")
                hits = hits[: k - 1] + [partner] if len(hits) >= k else hits + [partner]
                seen = {h.clause_id for h in hits}
        if a in seen and b in seen:
            conflicts.append({"clause_ids": [a, b], "topic": pair["topic"],
                              "disagreement": pair["disagreement"]})

    hits = hits[:k]
    for r, h in enumerate(hits, 1):
        h.rank = r
    return Retrieval(
        query=query, mode=mode, k=k, hits=hits, dropped_superseded=dropped, conflicts=conflicts,
        best_keyword=max(kw.values(), default=0.0), best_vector=max(vec.values(), default=0.0),
        requester=requester, visible_chunks=len(visible),
    )


@lru_cache(maxsize=1)
def _default_index() -> Index:
    return load_index()
