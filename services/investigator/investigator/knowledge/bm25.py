from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from investigator.redaction import redact_text

TOKEN_RE = re.compile(r"[a-z0-9_.-]+")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class KnowledgeChunk:
    chunk_id: str
    path: str
    title: str
    tags: set[str]
    text: str
    reviewed: bool = False


def _parse_doc(path: Path, root: Path) -> list[KnowledgeChunk]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta: dict[str, str] = {}
    m = FRONTMATTER_RE.match(raw)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()
        raw = raw[m.end() :]
    tags = {t.strip().lower() for t in meta.get("tags", "").split(",") if t.strip()}
    if meta.get("reviewed", "").lower() in {"true", "yes"}:
        tags.add("human-reviewed")
    rel = str(path.relative_to(root))
    chunks: list[KnowledgeChunk] = []
    current_title = meta.get("title") or path.stem.replace("_", " ")
    buf: list[str] = []
    for line in raw.splitlines():
        if line.startswith("## "):
            if buf:
                chunks.append(
                    KnowledgeChunk(
                        chunk_id=f"{rel}#{len(chunks)}",
                        path=rel,
                        title=current_title,
                        tags=tags | _extract_tags(current_title),
                        text=redact_text("\n".join(buf).strip())[:2500],
                        reviewed=meta.get("reviewed", "").lower() in {"true", "yes"},
                    )
                )
                buf = []
            current_title = line[3:].strip()
        else:
            buf.append(line)
    if buf:
        chunks.append(
            KnowledgeChunk(
                chunk_id=f"{rel}#{len(chunks)}",
                path=rel,
                title=current_title,
                tags=tags | _extract_tags(current_title),
                text=redact_text("\n".join(buf).strip())[:2500],
                reviewed=meta.get("reviewed", "").lower() in {"true", "yes"},
            )
        )
    return [c for c in chunks if c.text]


def _extract_tags(text: str) -> set[str]:
    return {t.lower() for t in TOKEN_RE.findall(text) if len(t) > 2}


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if len(t) > 1]


def load_chunks(knowledge_dir: str | Path) -> list[KnowledgeChunk]:
    root = Path(knowledge_dir)
    if not root.is_dir():
        return []
    out: list[KnowledgeChunk] = []
    for p in sorted(root.rglob("*.md")):
        out.extend(_parse_doc(p, root))
    return out


class BM25:
    """Deterministic BM25 over markdown docs/runbooks/reviewed past incidents.

    Retrieved text is LLM context only, never evidence for a diagnosis.
    """

    def __init__(self, chunks: list[KnowledgeChunk], k1: float = 1.5, b: float = 0.75):
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.docs = [tokenize(f"{c.title} {c.tags} {c.text}") for c in chunks]
        self.avgdl = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        self.df: dict[str, int] = {}
        for d in self.docs:
            for term in set(d):
                self.df[term] = self.df.get(term, 0) + 1
        self.n = max(1, len(chunks))

    def search(self, query: str, *, allowed_tags: set[str] | None = None, top_k: int = 5) -> list[tuple[KnowledgeChunk, float]]:
        q = tokenize(query)
        if not q:
            return []
        scored: list[tuple[KnowledgeChunk, float]] = []
        for chunk, doc in zip(self.chunks, self.docs, strict=False):
            if allowed_tags:
                if not (chunk.tags & allowed_tags) and "runbook" not in chunk.path.lower() and not chunk.reviewed:
                    continue
            tf: dict[str, int] = {}
            for t in doc:
                tf[t] = tf.get(t, 0) + 1
            score = 0.0
            for term in q:
                f = tf.get(term, 0)
                if not f:
                    continue
                idf = math.log(1.0 + (self.n - self.df.get(term, 0) + 0.5) / (self.df.get(term, 0) + 0.5))
                denom = f + self.k1 * (1 - self.b + self.b * len(doc) / max(1.0, self.avgdl))
                score += idf * (f * (self.k1 + 1)) / denom
            if score > 0:
                scored.append((chunk, round(score, 4)))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]


def retrieve_for_snapshot(
    knowledge_dir: str | Path,
    query: str,
    neighborhood: list[str],
    *,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Filter candidate docs to graph neighbourhood tags (plus runbooks/reviewed incidents)."""
    chunks = load_chunks(knowledge_dir)
    allowed = {t.lower() for t in neighborhood} | {c.replace("_", "-") for c in neighborhood}
    hits = BM25(chunks).search(query, allowed_tags=allowed, top_k=top_k)
    return [{"chunk_id": c.chunk_id, "path": c.path, "score": s, "reviewed": c.reviewed, "text": c.text} for c, s in hits]
