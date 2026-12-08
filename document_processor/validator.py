import re
from rapidfuzz.fuzz import ratio
from .models import ChunkRecord, PageRecord, QualityMetric


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()


def validate_pages(docling_pages: list[str], pymupdf_pages: list[str]) -> list[PageRecord]:
    records = []
    for i in range(max(len(docling_pages), len(pymupdf_pages))):
        d = docling_pages[i] if i < len(docling_pages) else ""
        p = pymupdf_pages[i] if i < len(pymupdf_pages) else ""
        expected = bool(normalize(p))
        sim = ratio(normalize(d), normalize(p)) if normalize(d) or normalize(p) else None
        warnings = []
        status = "ok"
        if not expected:
            status = "vacía o sin texto seleccionable"
            warnings.append("PyMuPDF no encontró texto; podría ser una página escaneada.")
        elif not normalize(d):
            status = "sin extracción Docling"
            warnings.append("PyMuPDF encontró texto y Docling no.")
        records.append(PageRecord(page=i + 1, docling_text=d, pymupdf_text=p,
                                  similarity=sim, has_content=bool(normalize(d)), status=status, warnings=warnings))
    return records


def quality_report(pages: list[PageRecord], chunks: list[ChunkRecord], document_id: str, total_pages: int, max_tokens: int = 500, known_element_ids: set[str] | None = None) -> dict:
    eligible = [p for p in pages if normalize(p.pymupdf_text)]
    coverage = (sum(bool(normalize(p.docling_text)) for p in eligible) / len(eligible) * 100) if eligible else None
    concordance = (sum(p.similarity for p in eligible if p.similarity is not None) /
                   sum(p.similarity is not None for p in eligible)) if any(p.similarity is not None for p in eligible) else None
    corpus = " ".join(normalize(p.docling_text) for p in pages)
    chunk_text = " ".join(normalize(c.original_text) for c in chunks)
    # Non-duplicative coverage is approximated by unique normalized words present in chunks.
    words = re.findall(r"\w+", corpus)
    unique_words = set(words)
    covered = {w for w in unique_words if re.search(r"\b" + re.escape(w) + r"\b", chunk_text)}
    chunk_coverage = len(covered) / len(unique_words) * 100 if unique_words else None
    integrity_issues, trace_issues = [], []
    known_pages = set(range(1, total_pages + 1))
    for c in chunks:
        if not c.original_text.strip(): integrity_issues.append(f"{c.chunk_id}: vacío")
        if c.token_count <= 0: integrity_issues.append(f"{c.chunk_id}: conteo de tokens inválido")
        if c.token_count > max_tokens: integrity_issues.append(f"{c.chunk_id}: supera el límite de {max_tokens} tokens")
        if c.document_id != document_id or not c.pages or not set(c.pages).issubset(known_pages):
            trace_issues.append(f"{c.chunk_id}: documento/páginas inválidos o inexistentes")
        if not c.source_references: trace_issues.append(f"{c.chunk_id}: sin referencias Docling")
        elif known_element_ids is not None and any(ref.element_id not in known_element_ids or ref.page not in known_pages for ref in c.source_references):
            trace_issues.append(f"{c.chunk_id}: referencia a elemento o página inexistente")
    integrity = max(0, 100 - min(100, len(integrity_issues) * 20)) if chunks else None
    trace = max(0, 100 - min(100, len(trace_issues) * 20)) if chunks else None
    metric_data = [
        QualityMetric(name="Cobertura de páginas", score=coverage, weight=.20, details=f"{sum(bool(normalize(p.docling_text)) for p in eligible)}/{len(eligible)} páginas con texto procesadas"),
        QualityMetric(name="Concordancia de extracción", score=concordance, weight=.25, details="Similitud RapidFuzz promedio por página; no certifica exactitud."),
        QualityMetric(name="Cobertura de chunks", score=chunk_coverage, weight=.25, details=f"{len(covered)}/{len(unique_words)} palabras únicas del texto Docling aparecen en chunks"),
        QualityMetric(name="Integridad de chunks", score=integrity, weight=.15, details="Comprobación de vacíos, conteo y límite", warnings=integrity_issues),
        QualityMetric(name="Trazabilidad", score=trace, weight=.15, details="Documento, páginas y referencias estructurales", warnings=trace_issues),
    ]
    available = [m for m in metric_data if m.score is not None]
    score = sum(m.score * m.weight for m in available) / sum(m.weight for m in available) if available else None
    label = "Excelente" if score is not None and score >= 95 else "Buena" if score is not None and score >= 90 else "Requiere revisión" if score is not None and score >= 80 else "Insuficiente" if score is not None else "Incompleta"
    return {"document_quality_score": round(score, 2) if score is not None else None, "classification": label,
            "evaluation_complete": len(available) == len(metric_data), "metrics": [m.model_dump(mode="json") for m in metric_data],
            "critical_warnings": trace_issues + [x for x in integrity_issues if "vacío" in x],
            "problematic_pages": [p.model_dump(mode="json") for p in pages if p.status != "ok"]}
