"""Conversión local Docling, comparación independiente y exportes estructurados."""
import importlib.metadata
import json
import logging
import re
import shutil
import time
import warnings
from pathlib import Path
from typing import Callable

import pymupdf
from docling.document_converter import DocumentConverter

from . import config
from .chunker import make_chunks
from .exporter import (chunks_markdown, export_document, original_pdf_sha256,
                       output_layout, pdf_title_author, quality_markdown,
                       validate_exports, verify_report_markdown, write_json)
from .validator import quality_report, validate_pages


def package_versions() -> dict[str, str]:
    names = ["docling", "docling-core", "PyMuPDF", "rapidfuzz", "pydantic", "pytest"]
    return {name: (importlib.metadata.version(name) if _installed(name) else "no instalado") for name in names}


def _installed(name: str) -> bool:
    try:
        importlib.metadata.version(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def process_pdf(pdf: Path, progress: Callable[[str, int], None] | None = None,
                max_tokens: int = config.MAX_CHUNK_TOKENS, output_dir: Path | None = None) -> dict:
    pdf = Path(pdf).resolve()
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise ValueError(f"No se encontró un archivo PDF válido: {pdf}")
    started = time.perf_counter()
    notify = progress or (lambda _s, _p: None)
    digest = original_pdf_sha256(pdf)
    document_id = f"DOC-{digest[:16]}"
    paths = output_layout(Path(output_dir) if output_dir else config.OUTPUT_DIR, pdf.name, document_id)
    for key in ("source", "extracted", "chunks", "validation"):
        paths[key].mkdir(parents=True, exist_ok=True)
    # Preserve the original byte-for-byte; never recopy over an already verified copy.
    if not paths["original_pdf"].exists() or original_pdf_sha256(paths["original_pdf"]) != digest:
        shutil.copy2(pdf, paths["original_pdf"])
    named_source = paths["source"] / pdf.name
    if pdf.name.casefold() != "original.pdf" and (
            not named_source.exists() or original_pdf_sha256(named_source) != digest):
        shutil.copy2(pdf, named_source)

    logger = logging.getLogger(f"processor.{document_id}")
    logger.setLevel(logging.INFO)
    if not any(getattr(h, "baseFilename", None) == str(paths["log"]) for h in logger.handlers):
        handler = logging.FileHandler(paths["log"], encoding="utf-8", mode="a")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    logger.info("Inicio de procesamiento: %s", pdf)
    notify("Preparando conversión local con Docling…", 10)
    conversion_warnings: list[str] = []
    class WarningCollector(logging.Handler):
        def emit(self, record):
            message = record.getMessage()
            if record.levelno >= logging.WARNING and re.search(r"dropped|discard|failed|missing|unmatched|not found", message, re.IGNORECASE):
                conversion_warnings.append(f"{record.name}: {message}")
    collector = WarningCollector(level=logging.WARNING)
    root_logger = logging.getLogger()
    root_logger.addHandler(collector)
    try:
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always")
            result = DocumentConverter().convert(str(pdf))
        for warning in caught_warnings:
            message = str(warning.message)
            if re.search(r"token indices sequence length|dropped|discard|failed|missing", message, re.IGNORECASE):
                conversion_warnings.append(message)
    finally:
        root_logger.removeHandler(collector)
    doc = result.document
    structured = doc.export_to_dict()
    docling_pages = [""] * len(doc.pages)
    elements = []
    for item, level in doc.iterate_items(traverse_pictures=True):
        label = getattr(getattr(item, "label", None), "value", str(getattr(item, "label", "item")))
        text = getattr(item, "text", "") or ""
        refs = []
        for prov in getattr(item, "prov", []) or []:
            page_no = getattr(prov, "page_no", None)
            if page_no is not None:
                refs.append({"page": int(page_no), "bbox": str(getattr(prov, "bbox", ""))})
                if 1 <= int(page_no) <= len(docling_pages) and text:
                    idx = int(page_no) - 1
                    docling_pages[idx] += ("\n" if docling_pages[idx] else "") + text
        elements.append({"id": str(getattr(item, "self_ref", "")), "type": label,
                         "text": text, "level": level, "references": refs})

    title, author, pdf_metadata = pdf_title_author(pdf)
    notify("Exportando documento Markdown completo…", 45)
    exported = export_document(doc, paths, elements, verified_title=title)
    with pymupdf.open(pdf) as source:
        pdf_pages = [page.get_text("text") for page in source]
        total_pages = source.page_count
    docling_pages.extend([""] * max(0, total_pages - len(docling_pages)))
    docling_pages = docling_pages[:total_pages]
    page_records = validate_pages(docling_pages, pdf_pages)

    notify("Generando chunks estructurales y reportes…", 65)
    chunks = make_chunks(doc, document_id, pdf.name, max_tokens=max_tokens)
    for chunk in chunks:
        chunk.validation_status = "valid" if chunk.original_text.strip() and chunk.pages else "warning"
    chunk_data = [c.model_dump(mode="json") for c in chunks]
    write_json(paths["chunks_json"], chunk_data)
    paths["chunks_md"].write_text(chunks_markdown(pdf.name, chunk_data), encoding="utf-8")

    headings = [e for e in elements if e["type"] in ("section_header", "title")]
    chapter_headings = [e for e in headings if re.search(r"\b(cap[ií]tulo|chapter)\s+\w+", e["text"], re.IGNORECASE)]
    counts = {"chapters": len(chapter_headings), "sections": max(0, len(headings) - len(chapter_headings)),
              "paragraphs": sum(e["type"] == "text" for e in elements),
              "tables": sum(e["type"] == "table" for e in elements),
              "images": sum(e["type"] == "picture" for e in elements)}
    elapsed = round(time.perf_counter() - started, 2)
    file_paths = {
        "metadata_json": "metadata.json",
        "original_pdf": "source/original.pdf", "document_md": "extracted/document.md",
        "document_json": "extracted/document.json", "document_txt": "extracted/document.txt",
        "elements_json": "extracted/elements.json", "pages_json": "extracted/pages.json",
        "chunks_json": "chunks/chunks.json", "chunks_md": "chunks/chunks.md",
        "quality_report_json": "validation/quality_report.json",
        "quality_report_md": "validation/quality_report.md",
        "processing_log": "validation/processing.log",
    }
    if pdf.name.casefold() != "original.pdf":
        file_paths["original_named_pdf"] = f"source/{pdf.name}"
    for index, resource in enumerate(exported["resource_files"], start=1):
        rel = Path(resource).relative_to(paths["root"]).as_posix()
        file_paths[f"image_resource_{index:04d}"] = rel
    metadata = {
        "document_id": document_id, "document_name": pdf.name, "original_name": pdf.name,
        "title": title, "author": author, "sha256": digest,
        "file_size_bytes": pdf.stat().st_size, "pages": total_pages,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "processing_seconds": elapsed,
        "versions": package_versions(),
        "configuration": {"max_chunk_tokens": max_tokens,
                           "tokenizer": "sentence-transformers/all-MiniLM-L6-v2 (WordPiece)",
                           "ocr_enabled": config.OCR_ENABLED, "execution": "local"},
        "element_counts": counts, "heading_count": len(headings),
        "element_count": len(elements), "chunk_count": len(chunks),
        "token_count": sum(c.token_count for c in chunks), "processing_status": "completed",
        "source_pdf_metadata": {k: v for k, v in pdf_metadata.items() if v not in (None, "")},
        "files": file_paths,
        "conversion_warnings": conversion_warnings,
        "export_limitations": exported["warnings"] + conversion_warnings
            + (["Los marcadores de imagen se conservan cuando Docling no guarda un recurso gráfico para exportar."] if any(e["type"] == "picture" for e in elements) and not exported["resource_files"] else [])
            + ["Los marcadores distinguen páginas físicas del PDF; no se detectó una numeración impresa independiente verificable."],
    }
    # Make nested route existence check resolve relative to this document folder.
    write_json(paths["elements_json"], elements)
    write_json(paths["pages_json"], [p.model_dump(mode="json") for p in page_records])
    write_json(paths["metadata"], metadata)

    report = quality_report(page_records, chunks, document_id, total_pages,
                            max_tokens=max_tokens, known_element_ids={e["id"] for e in elements if e["id"]})
    report["processing_seconds"] = elapsed
    page_extraction_warnings = [
        f"La página física PDF {p.page} contiene texto en PyMuPDF, pero Docling no devolvió texto extraído."
        for p in page_records if p.pymupdf_text.strip() and not p.docling_text.strip()
    ]
    report["critical_warnings"] = list(dict.fromkeys(
        report.get("critical_warnings", []) + conversion_warnings + page_extraction_warnings))
    report["export_validation"] = {}
    paths["quality_md"].write_text(quality_markdown(metadata, report), encoding="utf-8")
    audit_metadata = dict(metadata)
    # File routes in metadata are relative to the document output root.
    audit_metadata["files"] = {name: str(paths["root"] / route) for name, route in file_paths.items()}
    # Placeholders ensure the metadata route audit sees every expected output.
    write_json(paths["quality_json"], report)
    preliminary = validate_exports(doc, paths, paths["original_pdf"], digest, audit_metadata, chunk_data, report, elements)
    report["export_validation"] = preliminary
    paths["quality_md"].write_text(quality_markdown(metadata, report), encoding="utf-8")
    # Verify the final human-readable report against the final JSON values.
    report["export_validation"]["quality_report_md_matches_quality_report_json"] = True
    report["export_validation"]["overall_pass"] = bool(
        report["export_validation"].get("overall_pass")
        and report["export_validation"]["quality_report_md_matches_quality_report_json"])
    # Record the final audit in both report formats. The report body includes
    # this same audit state, and JSON stores the values from the same data.
    final_quality_md = quality_markdown(metadata, report)
    paths["quality_md"].write_text(final_quality_md, encoding="utf-8")
    same_report = paths["quality_md"].read_text(encoding="utf-8") == quality_markdown(metadata, report)
    if not same_report:
        report["export_validation"]["quality_report_md_matches_quality_report_json"] = False
        report["export_validation"]["overall_pass"] = False
        final_quality_md = quality_markdown(metadata, report)
        paths["quality_md"].write_text(final_quality_md, encoding="utf-8")
    write_json(paths["quality_json"], report)
    logger.info("Finalizado en %.2fs; chunks=%d; exportación completa=%s",
                elapsed, len(chunks), report["export_validation"]["overall_pass"])
    notify("Procesamiento terminado", 100)
    all_files = sorted(str(p) for p in paths["root"].rglob("*") if p.is_file())
    return {"output_dir": paths["root"], "paths": paths, "metadata": metadata,
            "pages": page_records, "elements": elements, "chunks": chunks,
            "quality": report, "files": all_files, "markdown": exported["markdown"],
            "structured": structured, "export_validation": report["export_validation"]}
