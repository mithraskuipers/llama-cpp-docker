#!/usr/bin/env python3
"""Local RAG pipeline: scan, parse, chunk, embed, index and hybrid search.

Ported from the GPL-3.0 local-rag-manager project's lib/rag_pipeline.py and
adapted to this project's layout. It is run as a subprocess by app/rag.py
(which sets up a dedicated .rag-venv for the heavy dependencies) and can also
serve as an MCP stdio tool for OpenCode.

Commands:
  scan    list supported files and write a source_scan.json report
  preview show the first chunks of a few files
  ingest  incrementally build/update the ChromaDB + BM25 index
  search  hybrid (vector + BM25) retrieval for a query
  stats   index statistics
  mcp     run the OpenCode MCP stdio server exposing search_notes
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

DEFAULTS: dict[str, Any] = {
    "embedding_model": "BAAI/bge-small-en-v1.5",
    "collection_name": "rag_knowledge",
    "chunk_size": 2200,
    "chunk_overlap": 300,
    "extensions": [
        ".md", ".markdown", ".txt", ".rst", ".log",
        ".pdf", ".json", ".jsonl", ".yaml", ".yml", ".toml",
        ".csv", ".tsv", ".xml", ".html", ".htm",
        ".py", ".sh", ".bash", ".zsh", ".ps1", ".js", ".jsx",
        ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".h", ".cpp",
        ".cs", ".php", ".rb", ".pl", ".sql", ".graphql", ".gql",
        ".ini", ".cfg", ".conf", ".env.example",
    ],
    "exclude_dirs": [
        ".git", ".obsidian", ".venv", "venv", "__pycache__",
        "node_modules", ".next", "dist", "build", ".cache",
    ],
    "exclude_files": [".DS_Store", "Thumbs.db"],
    "max_file_mb": 30,
    "batch_size": 48,
    "top_k": 8,
    "rrf_k": 60,
    "device": "auto",
    "follow_symlinks": False,
    "ocr_enabled": False,
    "ocr_languages": "eng",
}


def load_settings(path: Path) -> dict[str, Any]:
    settings = DEFAULTS.copy()
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                settings.update(loaded)
        except Exception as exc:
            raise RuntimeError(f"Cannot read settings {path}: {exc}") from exc
    return settings


def save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def excluded(path: Path, root: Path, settings: dict[str, Any]) -> bool:
    rel = path.relative_to(root)
    excluded_dirs = set(settings["exclude_dirs"])
    if any(part in excluded_dirs for part in rel.parts[:-1]):
        return True
    if path.name in set(settings["exclude_files"]):
        return True
    return False


def discover(root: Path, settings: dict[str, Any], recursive: bool = True) -> list[Path]:
    allowed = {str(x).lower() if str(x).startswith(".") else "." + str(x).lower()
               for x in settings["extensions"]}
    files: list[Path] = []
    candidates = root.rglob("*") if recursive else root.iterdir()
    for path in candidates:
        try:
            if not path.is_file() or excluded(path, root, settings):
                continue
            if path.is_symlink() and not settings.get("follow_symlinks", False):
                continue
            if path.suffix.lower() not in allowed:
                continue
            if path.stat().st_size > int(settings["max_file_mb"]) * 1024 * 1024:
                continue
            files.append(path)
        except (OSError, ValueError):
            continue
    return sorted(files, key=lambda p: str(p).lower())


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self.hidden += 1
        elif tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "pre"} and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg"} and self.hidden:
            self.hidden -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "pre"} and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden and data.strip():
            self.parts.append(data)


def extract_text(path: Path) -> tuple[str, dict[str, Any]]:
    ext = path.suffix.lower()
    meta: dict[str, Any] = {"file_type": ext.lstrip(".") or "unknown"}
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = []
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append(f"[PDF page {number}]\n{text}")
        meta["page_count"] = len(reader.pages)
        return "\n\n".join(pages), meta
    if ext in {".csv", ".tsv"}:
        delimiter = "\t" if ext == ".tsv" else ","
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = list(csv.reader(f, delimiter=delimiter))
        return "\n".join(" | ".join(cell for cell in row) for row in rows), meta
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if ext in {".html", ".htm"}:
        parser = TextExtractor()
        parser.feed(raw)
        return html.unescape(" ".join(" ".join(parser.parts).split())), meta
    if ext == ".xml":
        try:
            root = ET.fromstring(raw)
            return "\n".join(line for line in ET.tostring(root, encoding="unicode").splitlines()), meta
        except ET.ParseError:
            return raw, meta
    if ext in {".json", ".jsonl"}:
        if ext == ".jsonl":
            output = []
            for line_no, line in enumerate(raw.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    output.append(f"Record {line_no}:\n" + json.dumps(json.loads(line), ensure_ascii=False, indent=2))
                except json.JSONDecodeError:
                    output.append(line)
            return "\n\n".join(output), meta
        try:
            return json.dumps(json.loads(raw), ensure_ascii=False, indent=2), meta
        except json.JSONDecodeError:
            return raw, meta
    if ext in {".yaml", ".yml"}:
        try:
            import yaml
            obj = yaml.safe_load(raw)
            return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True), meta
        except Exception:
            return raw, meta
    return raw, meta


def split_markdown_blocks(text: str) -> list[str]:
    """Keep fenced code blocks together; split ordinary prose on blank lines."""
    lines = text.splitlines()
    blocks: list[str] = []
    current: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in lines:
        stripped = line.lstrip()
        fence = re.match(r"(```+|~~~+)", stripped)
        if fence_char is None and fence:
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            fence_char = fence.group(1)[0]
            fence_len = len(fence.group(1))
            current.append(line)
            continue
        if fence_char is not None:
            current.append(line)
            close = re.match(r"(```+|~~~+)\s*$", stripped)
            if close and close.group(1)[0] == fence_char and len(close.group(1)) >= fence_len:
                blocks.append("\n".join(current).strip())
                current = []
                fence_char = None
            continue
        if not line.strip():
            if current:
                blocks.append("\n".join(current).strip())
                current = []
        else:
            current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]


def split_oversize(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]
    pieces: list[str] = []
    current = ""
    for line in block.splitlines():
        if len(line) > limit:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(line[i:i+limit] for i in range(0, len(line), limit))
        elif current and len(current) + len(line) + 1 > limit:
            pieces.append(current)
            current = line
        else:
            current = (current + "\n" + line).strip()
    if current:
        pieces.append(current)
    return pieces


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    if size < 200:
        raise ValueError("chunk_size must be at least 200 characters")
    if overlap < 0 or overlap >= size:
        raise ValueError("chunk_overlap must be >= 0 and smaller than chunk_size")
    blocks: list[str] = []
    for block in split_markdown_blocks(text):
        blocks.extend(split_oversize(block, size))
    chunks: list[str] = []
    current = ""
    for block in blocks:
        candidate = (current + "\n\n" + block).strip() if current else block
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if overlap and chunks:
            tail = chunks[-1][-overlap:]
            current = (tail + "\n\n" + block).strip()
            if len(current) > size:
                current = block
        else:
            current = block
    if current:
        chunks.append(current)
    result: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk and chunk not in seen:
            result.append(chunk)
            seen.add(chunk)
    return result


def document_chunks(root: Path, paths: list[Path], settings: dict[str, Any], source_name: str = "") -> tuple[list[dict[str, Any]], dict[str, str]]:
    docs: list[dict[str, Any]] = []
    hashes: dict[str, str] = {}
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if source_name:
            rel = f"{source_name}/{rel}" if rel != "." else source_name
        try:
            digest = sha256_file(path)
            hashes[rel] = digest
            text, file_meta = extract_text(path)
            if not text.strip():
                continue
            chunks = chunk_text(text, int(settings["chunk_size"]), int(settings["chunk_overlap"]))
            title = path.stem
            for idx, chunk in enumerate(chunks):
                heading_match = re.search(r"(?m)^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", chunk)
                section = heading_match.group(1) if heading_match else title
                uid = hashlib.sha256(f"{rel}\0{digest}\0{idx}\0{chunk}".encode("utf-8")).hexdigest()
                docs.append({
                    "id": uid,
                    "text": chunk,
                    "metadata": {
                        "source": rel,
                        "title": title,
                        "section": section[:500],
                        "chunk_index": idx,
                        "file_type": str(file_meta.get("file_type", path.suffix.lstrip("."))),
                        "file_hash": digest,
                    },
                })
        except Exception as exc:
            print(f"WARNING: Could not process {rel}: {exc}", file=sys.stderr)
    return docs, hashes


def make_model(settings: dict[str, Any]) -> tuple[SentenceTransformer, str]:
    import torch
    from sentence_transformers import SentenceTransformer

    device = str(settings.get("device", "auto"))
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but torch.cuda.is_available() is false.")
    print(f"Loading embedding model: {settings['embedding_model']} ({device})")
    model = SentenceTransformer(settings["embedding_model"], device=device)
    return model, device


def embed_documents(model: SentenceTransformer, texts: list[str], batch_size: int) -> list[list[float]]:
    vectors = model.encode(
        texts, batch_size=batch_size, show_progress_bar=True,
        convert_to_numpy=True, normalize_embeddings=True,
    )
    return vectors.tolist()


def open_collection(index_dir: Path, name: str):
    import chromadb

    client = chromadb.PersistentClient(path=str(index_dir))
    return client, client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"})


def bm25_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9_./:+#-]+", text.lower())


def rebuild_bm25(manifest: dict[str, Any], path: Path) -> None:
    entries = manifest.get("chunks", [])
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "chunks": [
            {"id": item["id"], "text": item["text"], "metadata": item["metadata"],
             "tokens": bm25_tokens(item["text"])}
            for item in entries
        ],
    }
    save_json_atomic(path, payload)


def load_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"files": {}, "chunks": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("files", {})
            data.setdefault("chunks", [])
            return data
    except Exception:
        pass
    raise RuntimeError(f"Manifest is unreadable: {path}. Back it up before continuing.")


def source_roots(args: argparse.Namespace) -> list[tuple[str, Path]]:
    roots = [Path(source).resolve() for source in args.source]
    names = list(args.source_name or [])
    return [(names[i] if i < len(names) else root.name or f"source-{i + 1}", root)
            for i, root in enumerate(roots)]


def discover_sources(args: argparse.Namespace, settings: dict[str, Any]) -> list[tuple[str, Path, list[Path]]]:
    return [(name, root, discover(root, settings, recursive=not args.no_recursive)) for name, root in source_roots(args)]


def do_scan(args: argparse.Namespace) -> None:
    settings = load_settings(Path(args.settings))
    sources = discover_sources(args, settings)
    paths = [path for _, _, files in sources for path in files]
    counts = Counter(p.suffix.lower() or "[no extension]" for p in paths)
    total_bytes = sum(p.stat().st_size for p in paths)
    print("\nSOURCE SCAN")
    print(f"+{'-' * 22}+{'-' * 60}+")
    for label, value in [("Sources", ", ".join(name for name, _, _ in sources)), ("Supported files", f"{len(paths):,}"), ("Total size", f"{total_bytes/1024/1024:,.2f} MiB")]:
        print(f"| {label:<20} | {str(value)[:58]:<58} |")
    print(f"+{'-' * 22}+{'-' * 60}+")
    if counts:
        print("\nFILES BY TYPE")
        print(f"+{'-' * 20}+{'-' * 12}+")
        print(f"| {'File type':<18} | {'Files':>10} |")
        print(f"+{'-' * 20}+{'-' * 12}+")
        for ext, count in sorted(counts.items()):
            print(f"| {ext[:18]:<18} | {count:>10,} |")
        print(f"+{'-' * 20}+{'-' * 12}+")
    report = {"sources": [{"name": name} for name, _, _ in sources], "files": len(paths), "bytes": total_bytes,
              "extensions": dict(counts), "scanned_at": datetime.now(timezone.utc).isoformat()}
    save_json_atomic(Path(args.reports) / "source_scan.json", report)


def do_preview(args: argparse.Namespace) -> None:
    settings = load_settings(Path(args.settings))
    sources = discover_sources(args, settings)
    selected = [(name if len(sources) > 1 else "", root, path) for name, root, files in sources for path in files]
    if not selected:
        print("No supported files found.")
        return
    selected = selected[:max(1, args.limit)]
    docs = []
    for name, root, path in selected:
        source_docs, _ = document_chunks(root, [path], settings, name)
        docs.extend(source_docs)
    print(f"Previewing {len(selected)} file(s), {len(docs)} chunk(s):")
    for item in docs[:max(1, args.limit)]:
        print("\n" + "=" * 78)
        print(f"Source: {item['metadata']['source']} | Chunk: {item['metadata']['chunk_index']}")
        print("-" * 78)
        print(item["text"][:1600])
        if len(item["text"]) > 1600:
            print("...[preview truncated]")


def do_ingest(args: argparse.Namespace) -> None:
    index_dir = Path(args.index)
    settings_path = Path(args.settings)
    manifest_path = index_dir / "manifest.json"
    bm25_path = index_dir / "bm25.json"
    index_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings(settings_path)
    sources = discover_sources(args, settings)
    paths = [path for _, _, files in sources for path in files]
    docs: list[dict[str, Any]] = []
    current_hashes: dict[str, str] = {}
    for name, root, source_paths in sources:
        source_docs, source_hashes = document_chunks(root, source_paths, settings, name if len(sources) > 1 else "")
        docs.extend(source_docs)
        current_hashes.update(source_hashes)
    manifest = load_manifest(manifest_path)
    previous_files = manifest.get("files", {})
    previous_chunks = manifest.get("chunks", [])
    changed = {rel for rel, digest in current_hashes.items() if previous_files.get(rel) != digest}
    deleted = set(previous_files) - set(current_hashes)
    if args.rebuild:
        changed = set(current_hashes)
        deleted = set(previous_files)
    changed_docs = [d for d in docs if d["metadata"]["source"] in changed]
    old_changed_ids = [d["id"] for d in previous_chunks
                       if d["metadata"]["source"] in changed or d["metadata"]["source"] in deleted]
    new_ids = {d["id"] for d in changed_docs}
    stale_ids = [uid for uid in old_changed_ids if uid not in new_ids]

    print(f"Sources: {', '.join(name for name, _, _ in sources)}")
    print(f"Discovered files: {len(paths)}")
    print(f"Changed/new files: {len(changed)} | Deleted files: {len(deleted)}")
    print(f"Chunks to add/update: {len(changed_docs)} | Old chunks to remove: {len(stale_ids)}")
    if not changed and not deleted and not args.rebuild and manifest_path.is_file() and bm25_path.is_file():
        print("Index is already up to date.")
        return

    client, collection = open_collection(index_dir, settings["collection_name"])
    if args.rebuild:
        temp_name = settings["collection_name"] + "_rebuild_tmp"
        try:
            client.delete_collection(temp_name)
        except Exception:
            pass
        target_collection = client.create_collection(name=temp_name, metadata={"hnsw:space": "cosine"})
    else:
        target_collection = collection

    if changed_docs:
        import torch

        model, device = make_model(settings)
        batch_size = int(settings["batch_size"])
        for start in range(0, len(changed_docs), batch_size):
            batch = changed_docs[start:start+batch_size]
            vectors = embed_documents(model, [d["text"] for d in batch], batch_size)
            target_collection.upsert(
                ids=[d["id"] for d in batch],
                documents=[d["text"] for d in batch],
                embeddings=vectors,
                metadatas=[d["metadata"] for d in batch],
            )
            print(f"Indexed {min(start+len(batch), len(changed_docs))}/{len(changed_docs)} chunks")
        del model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    if args.rebuild:
        try:
            client.delete_collection(settings["collection_name"])
        except Exception:
            pass
        final_collection = client.get_or_create_collection(
            name=settings["collection_name"], metadata={"hnsw:space": "cosine"}
        )
        total = target_collection.count()
        offset = 0
        while offset < total:
            batch = target_collection.get(limit=500, offset=offset, include=["documents", "metadatas", "embeddings"])
            if batch["ids"]:
                final_collection.upsert(
                    ids=batch["ids"], documents=batch["documents"],
                    metadatas=batch["metadatas"], embeddings=batch["embeddings"],
                )
            offset += len(batch["ids"])
        client.delete_collection(temp_name)
        collection = final_collection
    else:
        if stale_ids:
            collection.delete(ids=stale_ids)

    if args.rebuild:
        final_docs = docs
        final_files = current_hashes
    else:
        retained = [d for d in previous_chunks
                    if d["metadata"]["source"] not in changed and d["metadata"]["source"] not in deleted]
        final_docs = retained + changed_docs
        final_files = {**{k: v for k, v in previous_files.items() if k not in deleted and k not in changed},
                       **{k: v for k, v in current_hashes.items() if k in changed}}
    new_manifest = {
        "sources": [{"name": name} for name, _, _ in sources],
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "files": final_files,
        "chunks": final_docs,
    }
    save_json_atomic(manifest_path, new_manifest)
    rebuild_bm25(new_manifest, bm25_path)
    report = {
        "sources": [{"name": name} for name, _, _ in sources], "files_indexed": len(final_files),
        "chunks_indexed": len(final_docs), "changed_files": len(changed),
        "deleted_files": len(deleted), "updated_at": new_manifest["updated_at"],
        "embedding_model": settings["embedding_model"], "device": settings.get("device", "auto"),
    }
    save_json_atomic(Path(args.reports) / "last_ingestion.json", report)
    print("\nINGESTION COMPLETE")
    print(f"+{'-' * 22}+{'-' * 70}+")
    for label, value in [("Files indexed", f"{len(final_files):,}"), ("Chunks indexed", f"{len(final_docs):,}"), ("Vector store", index_dir), ("Keyword index", bm25_path)]:
        print(f"| {label:<20} | {str(value)[:68]:<68} |")
    print(f"+{'-' * 22}+{'-' * 70}+")


def search_matches(args: argparse.Namespace) -> list[dict]:
    index_dir = Path(args.index)
    settings = load_settings(Path(args.settings))
    manifest = load_manifest(index_dir / "manifest.json")
    entries = manifest.get("chunks", [])
    if not entries:
        return []
    import torch
    from rank_bm25 import BM25Okapi

    _, collection = open_collection(index_dir, settings["collection_name"])
    query = args.query.strip()
    model, _ = make_model(settings)
    vector = model.encode([query], normalize_embeddings=True, convert_to_numpy=True).tolist()
    vector_results = collection.query(
        query_embeddings=vector, n_results=min(max(args.top_k * 4, args.top_k), max(1, collection.count())),
        include=["documents", "metadatas", "distances"],
    )
    vector_rank: dict[str, int] = {}
    for rank, uid in enumerate(vector_results["ids"][0], 1):
        vector_rank[uid] = rank

    bm25_rank: dict[str, int] = {}
    bm25_data = json.loads((index_dir / "bm25.json").read_text(encoding="utf-8"))
    corpus = [item.get("tokens", []) for item in bm25_data.get("chunks", [])]
    if corpus and any(corpus):
        bm25 = BM25Okapi(corpus)
        scores = bm25.get_scores(bm25_tokens(query))
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        for rank, idx in enumerate(ranked[:args.top_k * 4], 1):
            bm25_rank[bm25_data["chunks"][idx]["id"]] = rank

    rrf_k = int(settings["rrf_k"])
    fused: dict[str, float] = {}
    for uid, rank in vector_rank.items():
        fused[uid] = fused.get(uid, 0.0) + 1.0 / (rrf_k + rank)
    for uid, rank in bm25_rank.items():
        fused[uid] = fused.get(uid, 0.0) + 1.0 / (rrf_k + rank)
    lookup = {item["id"]: item for item in entries}
    ordered = sorted(fused, key=fused.get, reverse=True)[:args.top_k]
    matches = []
    limit = max(500, args.max_chars)
    for uid in ordered:
        item = lookup.get(uid)
        if not item:
            continue
        meta = item["metadata"]
        text = item["text"]
        matches.append({
            "source": meta.get("source"), "section": meta.get("section"),
            "chunk": meta.get("chunk_index"), "file_type": meta.get("file_type"),
            "score": fused[uid], "text": text[:limit], "truncated": len(text) > limit,
        })
    del model
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return matches


def do_search(args: argparse.Namespace, *, output: TextIO | None = None, source_refs: bool = False) -> None:
    matches = search_matches(args)
    if getattr(args, "browser_json", False):
        print("RAG_SEARCH_JSON " + json.dumps(matches))
        return
    if not matches:
        print("No matching passages. Run ingestion first if the index is empty.", file=output)
        return
    if source_refs:
        paths = list(dict.fromkeys(item["source"] for item in matches if item["source"]))
        print("RAG_SOURCE_REFS " + json.dumps(paths), file=output)
    print(f"\nQuery: {args.query.strip()}\n", file=output)
    for number, item in enumerate(matches, 1):
        print("=" * 84, file=output)
        print(f"[{number}] {item['source']} | {item['section']} | chunk {item['chunk']}", file=output)
        print(f"Score: {item['score']:.5f} | Type: {item['file_type']}", file=output)
        print("-" * 84, file=output)
        print(item["text"], file=output)
        if item["truncated"]:
            print("\n...[result truncated]", file=output)


def do_stats(args: argparse.Namespace) -> None:
    settings = load_settings(Path(args.settings))
    manifest_path = Path(args.index) / "manifest.json"
    manifest = load_manifest(manifest_path)
    files = manifest.get("files", {})
    chunks = manifest.get("chunks", [])
    try:
        _, collection = open_collection(Path(args.index), settings["collection_name"])
        vector_count = collection.count()
    except Exception:
        vector_count = 0
    types = Counter(d["metadata"].get("file_type", "unknown") for d in chunks)
    rows = [
        ("Sources", ", ".join(item.get("name", "") for item in manifest.get("sources", [])) or manifest.get("source", "not ingested")),
        ("Files", f"{len(files):,}"),
        ("Chunks", f"{len(chunks):,}"),
        ("Vector records", f"{vector_count:,}"),
        ("Embedding model", settings["embedding_model"]),
        ("Chunk size / overlap", f"{settings['chunk_size']} / {settings['chunk_overlap']}"),
    ]
    label_width = max(18, max((len(label) for label, _ in rows), default=18))
    value_width = max(24, min(88, max((len(str(value)) for _, value in rows), default=24)))
    border = f"+{'-' * (label_width + 2)}+{'-' * (value_width + 2)}+"
    print("\nINDEX STATISTICS")
    print(border)
    print(f"| {'Metric':<{label_width}} | {'Value':<{value_width}} |")
    print(border)
    for label, value in rows:
        print(f"| {label:<{label_width}} | {str(value)[:value_width]:<{value_width}} |")
    print(border)
    if types:
        print("\nCHUNKS BY FILE TYPE")
        print(f"+{'-' * 20}+{'-' * 12}+")
        print(f"| {'File type':<18} | {'Chunks':>10} |")
        print(f"+{'-' * 20}+{'-' * 12}+")
        for ext, count in sorted(types.items()):
            print(f"| {ext[:18]:<18} | {count:>10,} |")
        print(f"+{'-' * 20}+{'-' * 12}+")


def do_mcp(args: argparse.Namespace) -> None:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise SystemExit("MCP support is not installed. Run the RAG setup step to install RAG packages.") from exc

    server = FastMCP("Local RAG")

    @server.tool()
    def search_notes(query: str, top_k: int = 5) -> str:
        """Search the configured local knowledge index and return relevant excerpts."""
        output = io.StringIO()
        search_args = argparse.Namespace(
            index=args.index, settings=args.settings, query=query,
            top_k=max(1, min(int(top_k), 20)), max_chars=2200,
        )
        do_search(search_args, output=output, source_refs=os.environ.get("LLAMA_CHAT_SOURCE_REFS") == "1")
        result = output.getvalue().strip()
        return result or "No matching notes found."

    server.run(transport="stdio")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["scan", "preview", "ingest", "search", "stats", "mcp"])
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--source-name", action="append", default=[])
    parser.add_argument("--no-recursive", action="store_true", help="Only include files directly inside each source folder")
    parser.add_argument("--index", required=True)
    parser.add_argument("--reports", required=True)
    parser.add_argument("--settings", required=True)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--query", default="")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--max-chars", type=int, default=2400)
    parser.add_argument("--browser-json", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    if args.command in {"scan", "preview", "ingest"}:
        missing = [source for source in args.source if not Path(source).is_dir()]
        if missing:
            raise SystemExit("Source directory does not exist: " + ", ".join(missing))
    if args.command == "scan":
        do_scan(args)
    elif args.command == "preview":
        do_preview(args)
    elif args.command == "ingest":
        do_ingest(args)
    elif args.command == "search":
        do_search(args)
    elif args.command == "stats":
        do_stats(args)
    elif args.command == "mcp":
        do_mcp(args)


if __name__ == "__main__":
    main()
