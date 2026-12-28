"""Ingest the Harbourline handbook into citable chunks and build two indexes.

    handbook.md  ->  chunks (one per clause)  ->  index/chunks.jsonl  (text + metadata)
                                              ->  index/vectors.npy  (one embedding per chunk)
                                              ->  index/manifest.json

A chunk is the unit a reply can cite, so the split is on clause headings, never
on character count. A heading without a clause id (marketing copy, a scanned
brochure) is not citable and is dropped; the drop is recorded in the manifest.

Access boundary: only files under data/handbook/ are read. Customer records
live elsewhere (data/customers/) and never enter this index.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
HANDBOOK_DIR = ROOT / "data" / "handbook"
DEFAULT_HANDBOOK = HANDBOOK_DIR / "harbourline-handbook.md"
INDEX_DIR = ROOT / "index"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"

_CLAUSE_HEADING = re.compile(r"^###\s+Clause\s+(?P<id>\d+\.\d+[a-z]?)\s+[—-]\s+(?P<title>.+?)\s*$")
_ANY_HEADING = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*$")
_EFFECTIVE = re.compile(r"^Effective:\s*(\d{4}-\d{2}-\d{2})\s*$")
_SUPERSEDED = re.compile(r"^Superseded by:\s*(\d+\.\d+[a-z]?)\s*$")


class IngestError(ValueError):
    """The handbook breaks the format the ingester relies on."""


@dataclass(frozen=True)
class Chunk:
    clause_id: str
    title: str
    section: str
    effective_date: str            # ISO date
    superseded_by: str | None      # clause id that replaced this one, or None
    text: str                      # the citable rule, metadata lines removed
    document: str                  # repo-relative source path
    owner: str = "policy"          # access scope: "policy" = visible to every support agent

    @property
    def search_text(self) -> str:
        """What both indexes see: the title carries the topic words."""
        return f"Clause {self.clause_id} {self.title}. {self.text}"


@dataclass(frozen=True)
class Dropped:
    heading: str
    reason: str


def _assert_in_handbook_dir(path: pathlib.Path) -> None:
    resolved = path.resolve()
    if HANDBOOK_DIR.resolve() not in resolved.parents:
        raise IngestError(
            f"{path} is outside {HANDBOOK_DIR.relative_to(ROOT)}/. The retrieval corpus "
            "is the policy set only; customer records never enter it."
        )


def chunk_handbook(path: pathlib.Path = DEFAULT_HANDBOOK) -> tuple[list[Chunk], list[Dropped]]:
    """Split on headings. Keep clause sections, drop the rest (and say why)."""
    path = pathlib.Path(path)
    _assert_in_handbook_dir(path)
    document = str(path.resolve().relative_to(ROOT))
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)   # file notes are not handbook text

    chunks: list[Chunk] = []
    dropped: list[Dropped] = []
    section = ""
    current: dict | None = None   # the section being collected

    def close() -> None:
        if current is None:
            return
        body = "\n".join(current["lines"]).strip()
        if current["clause_id"] is None:
            if body:
                dropped.append(Dropped(current["heading"], "no clause id: not citable"))
            return
        effective, superseded, text_lines = None, None, []
        for line in body.splitlines():
            if m := _EFFECTIVE.match(line):
                effective = m.group(1)
            elif m := _SUPERSEDED.match(line):
                superseded = m.group(1)
            else:
                text_lines.append(line)
        text = " ".join(" ".join(text_lines).split())
        cid = current["clause_id"]
        if effective is None:
            raise IngestError(f"clause {cid} has no 'Effective: YYYY-MM-DD' line")
        date.fromisoformat(effective)
        if not text:
            raise IngestError(f"clause {cid} is a heading with no rule text")
        chunks.append(Chunk(cid, current["title"], section, effective, superseded, text, document))

    for line in raw.splitlines():
        if m := _CLAUSE_HEADING.match(line):
            close()
            current = {"clause_id": m.group("id"), "title": m.group("title"),
                       "heading": line.strip("# ").strip(), "lines": []}
        elif m := _ANY_HEADING.match(line):
            close()
            level = len(m.group(1))
            if level <= 2:
                section = m.group("title")
            current = {"clause_id": None, "title": m.group("title"),
                       "heading": m.group("title"), "lines": []}
        elif current is not None:
            current["lines"].append(line)
    close()

    ids = [c.clause_id for c in chunks]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise IngestError(f"duplicate clause ids: {dupes}")
    for c in chunks:
        if c.superseded_by and c.superseded_by not in ids:
            raise IngestError(f"clause {c.clause_id} is superseded by {c.superseded_by}, "
                              "which is not in the handbook")
    return chunks, dropped


def embed(texts: list[str]):
    """Local embeddings (no API key, deterministic). Returns float32 [n, 384],
    L2-normalised so a dot product is cosine similarity."""
    import numpy as np
    from fastembed import TextEmbedding

    model = TextEmbedding(EMBED_MODEL)
    vecs = np.array(list(model.embed(texts)), dtype="float32")
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.clip(norms, 1e-12, None)


def build_index(handbook: pathlib.Path = DEFAULT_HANDBOOK,
                out_dir: pathlib.Path = INDEX_DIR) -> dict:
    """Chunk, embed, write. Returns the manifest."""
    import numpy as np

    chunks, dropped = chunk_handbook(handbook)
    vectors = embed([c.search_text for c in chunks])

    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "chunks.jsonl").open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
    np.save(out_dir / "vectors.npy", vectors)

    handbook = pathlib.Path(handbook)
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "handbook": str(handbook.resolve().relative_to(ROOT)),
        "handbook_sha256": hashlib.sha256(handbook.read_bytes()).hexdigest(),
        "embedding_model": EMBED_MODEL,
        "chunks": len(chunks),
        "clause_ids": [c.clause_id for c in chunks],
        "superseded": {c.clause_id: c.superseded_by for c in chunks if c.superseded_by},
        "dropped_sections": [asdict(d) for d in dropped],
        "owners": sorted({c.owner for c in chunks}),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return manifest
