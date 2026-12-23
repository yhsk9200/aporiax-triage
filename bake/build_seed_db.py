"""Build and bake the read-only SQLite seed database with dual embeddings.

Steps:
1. Create SQLite 8-table schema from backend/domains/aiops/schema.sql.
2. Load 7 core incident scenarios (INC-101 ~ INC-107) and telemetry/deployments/logs.
3. Chunk markdown runbooks and ADRs under backend/domains/aiops/runbooks/.
4. Generate embeddings via Ollama (nomic-embed-text with 'search_document:' prefix)
   and optionally Google Gemini (gemini-embedding-001 when GEMINI_API_KEY is set).
5. Write baked SQLite atomically to --output (default: baked/triage_seed.sqlite).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import get_settings
from backend.domains.aiops.seed_scenarios import load_seed_scenarios

RUNBOOKS_DIR = PROJECT_ROOT / "backend" / "domains" / "aiops" / "runbooks"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "baked" / "triage_seed.sqlite"


@dataclass(frozen=True)
class RunbookChunk:
    """Single chunk parsed from a runbook or ADR markdown document."""

    chunk_id: str
    doc_id: str
    title: str
    section: str
    content: str

    @property
    def embed_input(self) -> str:
        return f"{self.title}\n## {self.section}\n{self.content}"


def chunk_markdown_file(path: Path) -> list[RunbookChunk]:
    """Split a markdown file by '##' headings into deterministic RunbookChunk objects."""
    raw = path.read_text(encoding="utf-8").strip()
    doc_id = path.stem

    title = doc_id
    lines = raw.splitlines()
    body_lines: list[str] = []
    for line in lines:
        if line.startswith("# ") and title == doc_id:
            title = line[2:].strip()
        else:
            body_lines.append(line)

    body = "\n".join(body_lines).strip()
    sections = re.split(r"(?m)^##\s+", body)

    chunks: list[RunbookChunk] = []
    idx = 0
    for block in sections:
        block = block.strip()
        if not block:
            continue
        block_lines = block.splitlines()
        if len(block_lines) > 1 or re.match(r"^(?!#)", block_lines[0]):
            section_name = block_lines[0].strip()
            content = "\n".join(block_lines[1:]).strip()
            if not content:
                content = section_name
        else:
            section_name = "Overview"
            content = block

        idx += 1
        chunk_id = f"CHK-{doc_id}-{idx:02d}"
        chunks.append(
            RunbookChunk(
                chunk_id=chunk_id,
                doc_id=doc_id,
                title=title,
                section=section_name,
                content=content,
            )
        )

    if not chunks and raw:
        chunks.append(
            RunbookChunk(
                chunk_id=f"CHK-{doc_id}-01",
                doc_id=doc_id,
                title=title,
                section="Overview",
                content=raw,
            )
        )
    return chunks


def collect_runbook_chunks(runbooks_dir: Path = RUNBOOKS_DIR) -> list[RunbookChunk]:
    """Collect and deterministically sort all markdown runbook/ADR chunks."""
    if not runbooks_dir.exists():
        raise FileNotFoundError(f"Runbooks directory not found: {runbooks_dir}")

    all_chunks: list[RunbookChunk] = []
    for md_path in sorted(runbooks_dir.glob("*.md")):
        all_chunks.extend(chunk_markdown_file(md_path))
    return all_chunks


def deterministic_dry_run_embedding(text: str, dims: int = 768) -> list[float]:
    """Generate a deterministic normalized vector for offline --dry-run verification."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    values: list[float] = []
    for i in range(dims):
        b = digest[i % len(digest)]
        signed = ((b + (i * 17)) % 256) - 128
        values.append(float(signed))
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [round(v / norm, 6) for v in values]


def embed_ollama_batch(
    texts: Sequence[str],
    *,
    base_url: str,
    model: str,
    timeout: float = 60.0,
) -> list[list[float]]:
    """Embed texts using Ollama /api/embed with nomic-embed-text 'search_document:' prefix."""
    prefixed = [f"search_document: {text}" for text in texts]
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout) as client:
        resp = client.post(
            "/api/embed",
            json={"model": model, "input": prefixed},
        )
        if resp.status_code == 200:
            data = resp.json()
            embeddings = data.get("embeddings")
            if isinstance(embeddings, list) and len(embeddings) == len(prefixed):
                return embeddings

        # Fallback to legacy single-prompt /api/embeddings endpoint
        results: list[list[float]] = []
        for item in prefixed:
            single = client.post(
                "/api/embeddings",
                json={"model": model, "prompt": item},
            )
            single.raise_for_status()
            vec = single.json()["embedding"]
            results.append(vec)
        return results


def embed_gemini_single(
    text: str,
    *,
    api_key: str,
    model: str = "gemini-embedding-001",
    timeout: float = 30.0,
) -> list[float]:
    """Embed a single document chunk using Google Gemini Embedding API."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    payload = {
        "model": f"models/{model}",
        "content": {"parts": [{"text": text}]},
        "taskType": "RETRIEVAL_DOCUMENT",
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()["embedding"]["values"]


def embed_gemini_batch(
    texts: Sequence[str],
    *,
    api_key: str,
    model: str = "gemini-embedding-001",
    timeout: float = 60.0,
) -> list[list[float]]:
    """Embed all chunks in a single Gemini batchEmbedContents call, falling back to single."""
    if not texts:
        return []
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    payload = {
        "requests": [
            {
                "model": f"models/{model}",
                "content": {"parts": [{"text": t}]},
                "taskType": "RETRIEVAL_DOCUMENT",
            }
            for t in texts
        ]
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code == 200:
            embeddings = resp.json().get("embeddings")
            if isinstance(embeddings, list) and len(embeddings) == len(texts):
                return [item["values"] for item in embeddings]

    return [
        embed_gemini_single(t, api_key=api_key, model=model, timeout=timeout)
        for t in texts
    ]


def populate_database(
    conn: sqlite3.Connection,
    *,
    dry_run: bool = False,
    skip_gemini: bool = False,
    ollama_base_url: str | None = None,
    ollama_model: str | None = None,
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    runbooks_dir: Path = RUNBOOKS_DIR,
) -> dict[str, int]:
    """Build schema, load 7 scenarios, chunk runbooks, and store dual embeddings."""
    settings = get_settings()
    counts = load_seed_scenarios(conn)
    chunks = collect_runbook_chunks(runbooks_dir)

    if dry_run:
        ollama_vectors = [
            deterministic_dry_run_embedding(f"search_document: {c.embed_input}")
            for c in chunks
        ]
        gemini_vectors: list[list[float] | None] = [
            deterministic_dry_run_embedding(f"gemini: {c.embed_input}")
            for c in chunks
        ]
    else:
        resolved_ollama_url = ollama_base_url or settings.ollama_base_url
        resolved_ollama_model = ollama_model or settings.ollama_embed_model
        ollama_vectors = embed_ollama_batch(
            [c.embed_input for c in chunks],
            base_url=resolved_ollama_url,
            model=resolved_ollama_model,
        )

        resolved_gemini_key = (
            None if skip_gemini else (gemini_api_key or settings.gemini_api_key)
        )
        resolved_gemini_model = gemini_model or settings.gemini_embed_model
        gemini_vectors = []
        if resolved_gemini_key:
            gemini_vectors = embed_gemini_batch(
                [c.embed_input for c in chunks],
                api_key=resolved_gemini_key,
                model=resolved_gemini_model,
            )
        else:
            gemini_vectors = [None for _ in chunks]

    rows = []
    gemini_populated = 0
    for chunk, vec_o, vec_g in zip(chunks, ollama_vectors, gemini_vectors, strict=True):
        if vec_g is not None:
            gemini_populated += 1
        rows.append(
            (
                chunk.chunk_id,
                chunk.doc_id,
                chunk.title,
                chunk.section,
                chunk.content,
                json.dumps(vec_o),
                json.dumps(vec_g) if vec_g is not None else None,
            )
        )

    with conn:
        conn.execute("DELETE FROM runbook_chunks")
        conn.executemany(
            """
            INSERT INTO runbook_chunks (
                chunk_id, doc_id, title, section, content,
                embedding_ollama_json, embedding_gemini_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    counts["runbook_chunks"] = len(rows)
    counts["ollama_embeddings"] = len(ollama_vectors)
    counts["gemini_embeddings"] = gemini_populated
    return counts


def build_seed_db(
    output_path: Path = DEFAULT_OUTPUT_PATH,
    *,
    dry_run: bool = False,
    skip_gemini: bool = False,
) -> dict[str, int]:
    """Run seed baking either in-memory (--dry-run) or atomically to output_path."""
    if dry_run:
        conn = sqlite3.connect(":memory:")
        try:
            return populate_database(conn, dry_run=True, skip_gemini=True)
        finally:
            conn.close()

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    conn = sqlite3.connect(tmp_path)
    try:
        counts = populate_database(conn, dry_run=False, skip_gemini=skip_gemini)
        conn.commit()
    except Exception:
        conn.close()
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    else:
        conn.close()

    os.replace(tmp_path, output_path)
    return counts


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bake aporiax-triage seed SQLite DB with dual embeddings."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output SQLite file path (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate schema, seeds, and chunking in-memory without calling external APIs or writing output.",
    )
    parser.add_argument(
        "--skip-gemini",
        action="store_true",
        help="Skip Gemini embedding generation even if GEMINI_API_KEY is set.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    counts = build_seed_db(
        output_path=args.output,
        dry_run=args.dry_run,
        skip_gemini=args.skip_gemini,
    )
    mode_label = "DRY-RUN" if args.dry_run else f"BAKED -> {args.output}"
    print(f"[{mode_label}] {json.dumps(counts, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
