"""Exportaciones auditables a partir del DoclingDocument y de los JSON guardados."""
import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any

import pymupdf
from docling_core.types.doc import ImageRefMode


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def normalized_name(filename: str) -> str:
    """Windows-safe, readable stem while retaining Unicode letters."""
    stem = Path(filename).stem
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    stem = re.sub(r"\s+", "_", stem)
    stem = re.sub(r"_+", "_", stem) or "documento"
    if stem.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        stem = f"_{stem}"
    return stem[:100]


def output_layout(root: Path, original_name: str, document_id: str) -> dict[str, Path]:
    base = root / f"{normalized_name(original_name)}__{document_id}"
    return {
        "root": base,
        "metadata": base / "metadata.json",
        "source": base / "source",
        "original_pdf": base / "source" / "original.pdf",
        "extracted": base / "extracted",
        "document_md": base / "extracted" / "document.md",
        "document_json": base / "extracted" / "document.json",
        "document_txt": base / "extracted" / "document.txt",
        "elements_json": base / "extracted" / "elements.json",
        "pages_json": base / "extracted" / "pages.json",
        "resources": base / "extracted" / "resources",
        "chunks": base / "chunks",
        "chunks_json": base / "chunks" / "chunks.json",
        "chunks_md": base / "chunks" / "chunks.md",
        "validation": base / "validation",
        "quality_json": base / "validation" / "quality_report.json",
        "quality_md": base / "validation" / "quality_report.md",
        "log": base / "validation" / "processing.log",
    }


def _markdown_page_sequence(elements: list[dict]) -> list[int]:
    """Distinct physical pages represented by body elements, in Docling reading order."""
    pages: list[int] = []
    for element in elements:
        refs = element.get("references", [])
        # One item can span more than one page (notably a table). Keep it whole;
        # its multi-page provenance is also written immediately before the item.
        if refs:
            page = int(refs[0]["page"])
            if not pages or pages[-1] != page:
                pages.append(page)
    return pages


def _add_page_markers(markdown: str, elements: list[dict]) -> tuple[str, list[str]]:
    """Label Docling's real page-boundary tokens without splitting serialized items."""
    marker = "<!-- NEBULA_UMBRAL_PAGE_BREAK -->"
    breaks = markdown.count(marker)
    sequence = _markdown_page_sequence(elements)
    warnings: list[str] = []
    if not sequence:
        return markdown, ["Docling no proporcionó referencias físicas de página para el contenido exportado."]
    expected = max(0, len(sequence) - 1)
    if breaks != expected:
        warnings.append(f"Los marcadores de salto de Docling ({breaks}) no coinciden con las transiciones de procedencia ({expected}). Se conservan los saltos reales y se informa el desajuste.")
    current = 0
    # Initial marker marks the first source page with content. The official page
    # break placeholders then identify subsequent transitions in reading order.
    markdown = f"<!-- Página PDF: {sequence[0]} -->\n\n" + markdown
    while marker in markdown:
        current += 1
        page = sequence[current] if current < len(sequence) else None
        comment = f"<!-- Página PDF: {page} -->" if page is not None else "<!-- Salto de página PDF detectado por Docling; página sin referencia resoluble -->"
        markdown = markdown.replace(marker, comment, 1)
    return markdown, warnings


def export_document(doc: Any, paths: dict[str, Path], elements: list[dict], verified_title: str | None = None) -> dict[str, Any]:
    """Use Docling's official Markdown/JSON/text serializers for the full document."""
    structured = doc.export_to_dict()
    paths["resources"].mkdir(parents=True, exist_ok=True)
    # Referenced images are materialized locally when the conversion retained them.
    try:
        markdown = doc.export_to_markdown(
            page_break_placeholder="<!-- NEBULA_UMBRAL_PAGE_BREAK -->",
            image_mode=ImageRefMode.REFERENCED,
            image_dir=paths["resources"],
            image_uri_prefix="resources",
            traverse_pictures=True,
        )
    except Exception as exc:
        # Keep Docling's complete official Markdown serialization even when a
        # picture artifact is unavailable; the audit records this limitation.
        markdown = doc.export_to_markdown(page_break_placeholder="<!-- NEBULA_UMBRAL_PAGE_BREAK -->", traverse_pictures=True)
        image_warning = f"Docling no pudo exportar imágenes como recursos referenciados: {exc}"
    else:
        image_warning = None

    markdown, page_warnings = _add_page_markers(markdown, elements)
    # A title is promoted only if verified in PDF metadata and matched to the
    # first Docling heading, preserving the heading text exactly.
    if verified_title:
        first_heading = next((e["text"].strip() for e in elements if e.get("type") in {"section_header", "title"} and e.get("text", "").strip()), None)
        if first_heading and _norm(first_heading) == _norm(verified_title):
            pattern = re.compile(r"(?m)^#{1,6}\s+" + re.escape(first_heading) + r"\s*$")
            markdown, count = pattern.subn("# " + first_heading, markdown, count=1)
            if not count:
                page_warnings.append("El título verificado no se pudo promover en el Markdown exportado.")

    paths["document_json"].write_text(json.dumps(structured, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["document_md"].write_text(markdown, encoding="utf-8")
    plain = doc.export_to_text(traverse_pictures=True)
    paths["document_txt"].write_text(plain, encoding="utf-8")
    return {"markdown": markdown, "plain_text": plain, "structured": structured,
            "warnings": page_warnings + ([image_warning] if image_warning else []),
            "resource_files": [str(p) for p in paths["resources"].rglob("*") if p.is_file()]}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()


def _content_norm(text: str) -> str:
    # Docling escapes Markdown punctuation (especially underscores in IDs and
    # URLs); unescape first so the audit compares rendered meaning to source.
    text = html.unescape(text or "")
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>])", r"\1", text)
    return re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).casefold().strip()


def _eligible_text(doc: Any) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for item, _level in doc.iterate_items(traverse_pictures=True):
        label = getattr(getattr(item, "label", None), "value", str(getattr(item, "label", "item")))
        if label == "table":
            try:
                text = item.export_to_markdown(doc=doc)
            except Exception:
                text = " ".join(cell._get_text(doc=doc) for row in item.data.grid for cell in row)
        else:
            text = getattr(item, "text", "") or ""
        text = _norm(text)
        if text:
            items.append((str(getattr(item, "self_ref", "")), text))
    return items


def validate_exports(doc: Any, paths: dict[str, Path], original_pdf: Path, source_hash: str,
                     metadata: dict, chunks: list[dict], report: dict,
                     elements: list[dict]) -> dict:
    """Evidence-backed export audit; never treats file size as completeness."""
    markdown = paths["document_md"].read_text(encoding="utf-8") if paths["document_md"].is_file() else ""
    md_norm = _content_norm(markdown)
    eligible = _eligible_text(doc)
    represented: list[str] = []
    omitted: list[dict] = []
    for ref, text in eligible:
        target = _content_norm(text)
        # Whole normalized item matching catches omissions while tolerating
        # whitespace and Markdown decoration. Tables are checked cell by cell
        # through their Docling Markdown serialization above.
        raw_text = html.unescape(text)
        if (target and target in md_norm) or (not target and raw_text in markdown):
            represented.append(ref)
        else:
            omitted.append({"element_id": ref, "text": text[:240]})

    page_refs = sorted({int(ref["page"]) for e in elements for ref in e.get("references", [])})
    marker_pages = [int(n) for n in re.findall(r"<!-- Página PDF: (\d+) -->", markdown)]
    actual_pages = int(metadata.get("pages", 0))
    bad_marker_pages = sorted(set(n for n in marker_pages if n < 1 or n > actual_pages))
    if len(chunks):
        chunk_md = paths["chunks_md"].read_text(encoding="utf-8") if paths["chunks_md"].is_file() else ""
        stored_chunks = json.loads(paths["chunks_json"].read_text(encoding="utf-8"))
        chunk_json_exact = stored_chunks == chunks
        chunk_ids = [c["chunk_id"] for c in stored_chunks]
        chunk_md_ids = re.findall(r"^## (CHUNK-[^\r\n]+)$", chunk_md, re.MULTILINE)
        chunks_ok = chunk_ids == chunk_md_ids
        chunks_content_ok = all(c.get("original_text", "") in chunk_md and c.get("contextualized_text", "") in chunk_md for c in chunks)
    else:
        chunk_md = paths["chunks_md"].read_text(encoding="utf-8") if paths["chunks_md"].exists() else ""
        stored_chunks = json.loads(paths["chunks_json"].read_text(encoding="utf-8")) if paths["chunks_json"].exists() else []
        chunk_json_exact = stored_chunks == chunks
        chunks_ok = not chunk_md.strip()
        chunks_content_ok = chunks_ok
    report_md = paths["quality_md"].read_text(encoding="utf-8") if paths["quality_md"].is_file() else ""
    report_md_ok = report_md == quality_markdown(metadata, report)
    original_hash = hashlib.sha256(original_pdf.read_bytes()).hexdigest()
    file_hash_ok = original_hash == source_hash
    root = paths["root"]
    paths_ok = all((root / Path(route)).is_file() for route in metadata.get("files", {}).values())
    start_text_ok = bool(eligible and _content_norm(eligible[0][1])[:80] in md_norm)
    middle_text_ok = bool(eligible and _content_norm(eligible[len(eligible)//2][1])[:80] in md_norm)
    end_text_ok = bool(eligible and _content_norm(eligible[-1][1])[:80] in md_norm)
    checks = {
        "document_md_exists_and_nonempty": paths["document_md"].is_file() and (bool(markdown.strip()) if eligible else True),
        "eligible_docling_elements": len(eligible),
        "represented_docling_elements": len(represented),
        "omitted_docling_elements": omitted,
        "document_md_element_coverage_percent": round(len(represented)/len(eligible)*100, 2) if eligible else None,
        "beginning_middle_end_content_present": {"beginning": start_text_ok, "middle": middle_text_ok, "end": end_text_ok},
        "heading_sources_are_docling": all(
            _content_norm(e.get("text", "")) in md_norm for e in elements
            if e.get("type") in {"section_header", "title"} and _content_norm(e.get("text", ""))),
        "page_markers": marker_pages,
        "page_references_from_docling": page_refs,
        "invalid_page_markers": bad_marker_pages,
        "chunks_md_has_all_chunks_in_json_order": chunks_ok,
        "chunks_json_matches_processor_data": chunk_json_exact,
        "chunks_md_preserves_original_and_contextualized_text": chunks_content_ok,
        "quality_report_md_matches_quality_report_json": report_md_ok,
        "original_pdf_sha256_unchanged": file_hash_ok,
        "metadata_file_paths_exist": paths_ok,
    }
    checks["all_text_elements_represented"] = not omitted
    checks["page_references_valid"] = not bad_marker_pages and all(1 <= p <= actual_pages for p in page_refs)
    checks["overall_pass"] = all([
        checks["document_md_exists_and_nonempty"], checks["all_text_elements_represented"],
        all(checks["beginning_middle_end_content_present"].values()) if eligible else True,
        checks["page_references_valid"], chunks_ok, chunk_json_exact, chunks_content_ok,
        report_md_ok, file_hash_ok, paths_ok,
    ])
    return checks


def chunks_markdown(document_name: str, chunks: list[dict]) -> str:
    lines = ["# Fragmentos documentales", "", f"Documento: {document_name}", "", f"Total de chunks: {len(chunks)}", ""]
    for chunk in chunks:
        pages = ", ".join(str(p) for p in chunk.get("pages", [])) or "Sin referencia"
        headings = " › ".join(chunk.get("headings", [])) or "No identificado"
        refs = ", ".join(r.get("element_id") or "" for r in chunk.get("source_references", [])) or "Sin referencias"
        lines += ["---", "", f"## {chunk['chunk_id']}", "", f"- Página de origen: {pages}",
                  f"- Encabezado: {headings}", f"- Tokens: {chunk.get('token_count', 0)}",
                  f"- Referencias: {refs}", f"- Validación: {chunk.get('validation_status', 'pending')}", "",
                  "### Contenido original", "", chunk.get("original_text", ""), "",
                  "### Contenido contextualizado", "", chunk.get("contextualized_text", ""), ""]
    return "\n".join(lines).rstrip() + "\n"


def quality_markdown(metadata: dict, report: dict) -> str:
    q = report.get("document_quality_score")
    score = f"{q:.2f}%" if q is not None else "No disponible"
    counts = metadata.get("element_counts", {})
    total_elements = metadata.get("element_count", sum(counts.values()))
    lines = ["# Informe de calidad documental", "", f"- **Documento:** {metadata.get('document_name')}",
             f"- **ID:** {metadata.get('document_id')}", f"- **Título:** {metadata.get('title') or 'No disponible'}",
             f"- **Autor:** {metadata.get('author') or 'No disponible'}", f"- **Fecha de procesamiento:** {metadata.get('created_at')}",
             f"- **Páginas:** {metadata.get('pages')}", f"- **Elementos documentales contabilizados:** {total_elements}",
             f"- **Chunks:** {metadata.get('chunk_count')}", f"- **Tokens:** {metadata.get('token_count')}",
             f"- **Tiempo de procesamiento:** {metadata.get('processing_seconds')} s", "",
             "## Puntuación global", "", f"**{score} · {report.get('classification', 'Sin clasificación')}**",
             "", "Calidad técnica del procesamiento documental; no representa exactitud absoluta del conocimiento.",
             "", "## Métricas", "", "| Métrica | Resultado | Peso | Detalle |", "|---|---:|---:|---|"]
    for metric in report.get("metrics", []):
        val = "No disponible" if metric.get("score") is None else f"{metric['score']:.2f}%"
        detail = str(metric.get("details", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {metric['name']} | {val} | {metric.get('weight', 0):.0%} | {detail} |")
    lines += ["", "## Fórmula y ponderaciones", "",
              "Puntuación = suma de (métrica disponible × peso) ÷ suma de los pesos disponibles.", "",
              "| Componente | Peso |", "|---|---:|"]
    for metric in report.get("metrics", []): lines.append(f"| {metric['name']} | {metric.get('weight', 0):.0%} |")
    lines += ["", f"Evaluación completa: **{'Sí' if report.get('evaluation_complete') else 'No'}**.", "",
              "## Advertencias", ""]
    warnings = list(report.get("critical_warnings", []))
    warnings += [w for metric in report.get("metrics", []) for w in metric.get("warnings", [])]
    warnings += metadata.get("export_limitations", [])
    if warnings:
        lines.extend(f"- {w}" for w in dict.fromkeys(warnings))
    else: lines.append("Sin advertencias registradas.")
    lines += ["", "## Páginas problemáticas", ""]
    bad_pages = report.get("problematic_pages", [])
    if bad_pages:
        lines += ["| Página PDF | Estado | Advertencias |", "|---:|---|---|"]
        for p in bad_pages: lines.append(f"| {p['page']} | {p.get('status')} | {'; '.join(p.get('warnings', []))} |")
    else: lines.append("No se registraron páginas problemáticas.")
    lines += ["", "## Exportación y elementos no verificables", ""]
    audit = report.get("export_validation", {})
    lines.append(f"Auditoría de exportación: **{'Aprobada' if audit.get('overall_pass') else 'Revisar'}**.")
    lines.append(f"Elementos Docling representados: {audit.get('represented_docling_elements', 'No disponible')} / {audit.get('eligible_docling_elements', 'No disponible')}.")
    omitted = audit.get("omitted_docling_elements", [])
    if omitted:
        lines += ["", "Elementos omitidos/no verificables:"]
        lines.extend(f"- `{x.get('element_id')}`: {x.get('text')}" for x in omitted)
    elif audit: lines.append("No se detectaron elementos textuales omitidos.")
    return "\n".join(lines) + "\n"


def verify_report_markdown(report: dict, markdown: str) -> bool:
    score = report.get("document_quality_score")
    score_text = f"{score:.2f}%" if score is not None else "No disponible"
    return score_text in markdown and all(metric["name"] in markdown for metric in report.get("metrics", []))


def original_pdf_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pdf_title_author(path: Path) -> tuple[str | None, str | None, dict[str, Any]]:
    with pymupdf.open(path) as doc:
        info = doc.metadata or {}
    return info.get("title") or None, info.get("author") or None, info
