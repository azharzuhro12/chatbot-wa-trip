from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import numpy as np
from google import genai

from app.config import DOCS_DIR, INDEX_DIR, get_settings


def chunk_markdown(
    text: str,
    source: str,
    *,
    max_chars: int = 900,
    overlap: int = 150,
) -> list[dict[str, Any]]:
    """Split a Markdown document by headings while preserving section context."""
    lines = text.splitlines()
    doc_title = ""
    sections: list[tuple[str, list[str]]] = []
    current_heading = ""
    current_lines: list[str] = []

    for line in lines:
        if line.startswith("# ") and not doc_title:
            doc_title = line.lstrip("# ").strip()
            current_lines.append(line)
        elif re.match(r"^#{2,3}\s+", line):
            if current_lines:
                sections.append((current_heading or doc_title or source, current_lines))
            current_heading = re.sub(r"^#{2,3}\s+", "", line).strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_heading or doc_title or source, current_lines))

    chunks: list[dict[str, Any]] = []
    for section_name, sec_lines in sections:
        body = "\n".join(sec_lines).strip()
        if not body:
            continue

        prefix = f"{doc_title}\n" if doc_title and not body.startswith(f"# {doc_title}") else ""
        full_text = f"{prefix}{body}".strip()

        if len(full_text) <= max_chars:
            chunks.append(
                {
                    "source": source,
                    "section": section_name,
                    "text": full_text,
                }
            )
            continue

        start = 0
        while start < len(full_text):
            end = start + max_chars
            piece = full_text[start:end].strip()
            if piece:
                chunks.append(
                    {
                        "source": source,
                        "section": section_name,
                        "text": piece,
                    }
                )
            if end >= len(full_text):
                break
            start = max(end - overlap, start + 1)

    return chunks


def load_and_chunk_docs(docs_dir: Path = DOCS_DIR) -> list[dict[str, Any]]:
    if not docs_dir.is_dir():
        raise FileNotFoundError(f"Docs directory not found: {docs_dir}")

    md_files = sorted(docs_dir.glob("*.md"))
    if not md_files:
        raise FileNotFoundError(f"No .md files found in {docs_dir}")

    all_chunks: list[dict[str, Any]] = []
    for path in md_files:
        content = path.read_text(encoding="utf-8")
        file_chunks = chunk_markdown(content, source=path.name)
        all_chunks.extend(file_chunks)

    for idx, chunk in enumerate(all_chunks):
        chunk["id"] = idx
    return all_chunks


def build_index(
    docs_dir: Path = DOCS_DIR,
    index_dir: Path = INDEX_DIR,
    *,
    batch_size: int = 20,
    client: Any | None = None,
) -> dict[str, Any]:
    """Chunk Markdown docs, embed with Gemini, and persist static numpy index."""
    settings = get_settings()
    chunks = load_and_chunk_docs(docs_dir=docs_dir)

    if client is None:
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is required to run ingestion.")
        client = genai.Client(api_key=settings.gemini_api_key)

    vectors: list[list[float]] = []
    for i in range(0, len(chunks), batch_size):
        batch_texts = [c["text"] for c in chunks[i : i + batch_size]]
        response = client.models.embed_content(
            model=settings.embed_model,
            contents=batch_texts,
        )
        for emb in response.embeddings:
            vectors.append(list(emb.values))

    embeddings = np.asarray(vectors, dtype=np.float32)
    index_dir.mkdir(parents=True, exist_ok=True)
    np.save(index_dir / "embeddings.npy", embeddings)
    (index_dir / "chunks.json").write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "docs_count": len(list(docs_dir.glob("*.md"))),
        "chunks_count": len(chunks),
        "embedding_dim": int(embeddings.shape[1]) if embeddings.ndim == 2 else 0,
        "index_dir": str(index_dir),
    }


if __name__ == "__main__":
    summary = build_index()
    print(json.dumps(summary, ensure_ascii=False, indent=2))

