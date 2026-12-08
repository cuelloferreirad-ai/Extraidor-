import hashlib
import re
from typing import Any

from docling.chunking import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from .models import ChunkRecord, SourceReference


def _plain(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def make_chunks(doc: Any, document_id: str, document_name: str, max_tokens: int = 500) -> list[ChunkRecord]:
    # Docling's default tokenizer is explicitly the MiniLM wordpiece tokenizer;
    # HybridChunker preserves document hierarchy and applies token-aware splitting.
    default_tokenizer = HybridChunker().tokenizer
    tokenizer = HuggingFaceTokenizer(tokenizer=default_tokenizer.tokenizer, max_tokens=max_tokens)
    chunker = HybridChunker(tokenizer=tokenizer, merge_peers=True)
    chunks: list[ChunkRecord] = []
    for index, item in enumerate(chunker.chunk(dl_doc=doc), 1):
        original = item.text.strip()
        contextualized = chunker.contextualize(item).strip()
        meta = _plain(getattr(item, "meta", None)) or {}
        headings = meta.get("headings", []) if isinstance(meta, dict) else []
        pages, refs = set(), []
        if isinstance(meta, dict):
            for ref in meta.get("doc_items", []) or []:
                ref = ref if isinstance(ref, dict) else {}
                provs = ref.get("prov", []) or []
                for prov in provs:
                    p = prov.get("page_no")
                    if p is not None:
                        pages.add(int(p))
                        refs.append(SourceReference(page=int(p), element_id=ref.get("self_ref"), label=ref.get("label")))
        count = len(re.findall(r"\w+|[^\w\s]", contextualized, flags=re.UNICODE))
        # Prefer Docling's tokenizer count when available.
        try:
            count = chunker.tokenizer.count_tokens(contextualized)
        except Exception:
            pass
        digest = hashlib.sha256(original.encode("utf-8")).hexdigest()
        chunks.append(ChunkRecord(
            chunk_id=f"CHUNK-{index:04d}", document_id=document_id, document_name=document_name,
            headings=[str(h) for h in headings], section=str(headings[-1]) if headings else None,
            pages=sorted(pages), original_text=original, contextualized_text=contextualized,
            token_count=int(count), character_count=len(original), source_references=refs,
            content_hash=digest, metadata=meta,
        ))
    return chunks
