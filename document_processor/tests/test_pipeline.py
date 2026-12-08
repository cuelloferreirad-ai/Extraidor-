import hashlib
import json
from pathlib import Path

import pymupdf

from document_processor import config
from document_processor.create_sample import create_sample
from document_processor.exporter import _content_norm, chunks_markdown, normalized_name
from document_processor.processor import process_pdf
from document_processor.validator import quality_report, validate_pages
from document_processor.library_pipeline import LibraryStore, STAGES


def test_validation_detects_extractor_agreement_and_missing_page():
    pages = validate_pages(["Hola mundo", ""], ["Hola mundo", "Texto PDF"])
    assert pages[0].similarity == 100
    assert pages[1].status == "sin extracción Docling"
    report = quality_report(pages, [], "DOC-X", 2)
    assert report["document_quality_score"] is not None
    assert report["evaluation_complete"] is False


def test_safe_windows_filename_and_chunks_markdown_uses_stored_values():
    assert normalized_name('bad<>:"|?*.pdf') == "bad_"
    assert _content_norm(r"WS\_Libro\_AID\_2024") == _content_norm("WS_Libro_AID_2024")
    assert _content_norm("Mertens &amp; Van Baelen") == _content_norm("Mertens & Van Baelen")
    record = {"chunk_id": "CHUNK-0001", "pages": [1, 2], "headings": ["Título"],
              "token_count": 5, "source_references": [{"element_id": "#/texts/1"}],
              "validation_status": "valid", "original_text": "Texto íntegro.",
              "contextualized_text": "# Título\n\nTexto íntegro."}
    md = chunks_markdown("prueba.pdf", [record])
    assert "Página de origen: 1, 2" in md
    assert record["original_text"] in md and record["contextualized_text"] in md
    assert md.count("## CHUNK-0001") == 1


def test_sample_pdf_creation(tmp_path):
    path = create_sample(tmp_path / "sample.pdf")
    with pymupdf.open(path) as pdf:
        assert pdf.page_count == 2
        assert "NÉBULA UMBRAL" in pdf[0].get_text()


def test_full_exports_for_available_project_pdfs(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    sample = root / "sample_data" / "prueba_documental.pdf"
    if not sample.is_file(): sample = create_sample(sample)
    candidates = [sample]
    knowledge_pdf = root.parent / "Fuentes de conocimiento" / "cdc_81908_DS1.pdf"
    if knowledge_pdf.is_file(): candidates.append(knowledge_pdf)
    architecture_pdf = root.parent / "Fuentes de conocimiento" / "arquitectura-e-ingenieria-de-datos.pdf"
    if architecture_pdf.is_file(): candidates.append(architecture_pdf)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "isolated-output")

    for pdf in candidates:
        source_hash = hashlib.sha256(pdf.read_bytes()).hexdigest()
        result = process_pdf(pdf)
        out = Path(result["output_dir"])
        paths = result["paths"]
        assert out.name.startswith(normalized_name(pdf.name) + "__DOC-")
        expected = ["metadata", "original_pdf", "document_md", "document_json", "document_txt",
                    "elements_json", "pages_json", "chunks_json", "chunks_md", "quality_json",
                    "quality_md", "log"]
        for key in expected: assert paths[key].is_file(), key
        assert (paths["source"] / pdf.name).is_file()
        assert hashlib.sha256(paths["original_pdf"].read_bytes()).hexdigest() == source_hash
        metadata = json.loads(paths["metadata"].read_text(encoding="utf-8"))
        chunk_json = json.loads(paths["chunks_json"].read_text(encoding="utf-8"))
        report = json.loads(paths["quality_json"].read_text(encoding="utf-8"))
        md = paths["document_md"].read_text(encoding="utf-8")
        assert metadata["files"]["document_md"] == "extracted/document.md"
        assert metadata["files"]["original_named_pdf"] == f"source/{pdf.name}"
        assert "<!-- Página PDF:" in md
        assert len(chunk_json) == metadata["chunk_count"]
        assert [c["chunk_id"] for c in chunk_json] == __import__("re").findall(r"^## (CHUNK-[^\r\n]+)$", paths["chunks_md"].read_text(encoding="utf-8"), __import__("re").MULTILINE)
        assert report["export_validation"]["chunks_json_matches_processor_data"] is True
        assert report["export_validation"]["original_pdf_sha256_unchanged"] is True
        assert result["export_validation"]["quality_report_md_matches_quality_report_json"] is True
        assert report["export_validation"]["overall_pass"] is True, report["export_validation"]
        # Every Docling element/text result must have been audited, and all
        # missing content is named in the machine-readable report.
        assert report["export_validation"]["eligible_docling_elements"] > 0
        assert report["export_validation"]["represented_docling_elements"] + len(report["export_validation"]["omitted_docling_elements"]) == report["export_validation"]["eligible_docling_elements"]
        assert report["export_validation"]["overall_pass"] is True
        if pdf.name == "arquitectura-e-ingenieria-de-datos.pdf":
            assert any("dropped" in w.lower() for w in metadata["conversion_warnings"])
            assert metadata["pages"] == 18 and len(chunk_json) == 97
            assert report["export_validation"]["eligible_docling_elements"] == 390
            assert report["export_validation"]["document_md_element_coverage_percent"] == 100.0
            assert {p["page"] for p in report["problematic_pages"] if p["status"] == "sin extracción Docling"} >= {3, 4}


def test_library_registry_deduplicates_by_full_hash_and_keeps_libraries_separate(tmp_path):
    sample=create_sample(tmp_path/"libro.pdf")
    store=LibraryStore(tmp_path/"libraries")
    a=store.create_library("A"); b=store.create_library("B")
    da=store.add_pdf(a["library_id"],sample); duplicate=store.add_pdf(a["library_id"],sample)
    db=store.add_pdf(b["library_id"],sample)
    assert da["document_id"]==duplicate["document_id"]==db["document_id"]
    assert len(store.libraries()[0]["documents"])==1
    assert len(store.libraries()[1]["documents"])==1
    assert da["sha256"]==hashlib.sha256(sample.read_bytes()).hexdigest()


def test_index_upsert_is_idempotent_and_publish_is_explicit(tmp_path, monkeypatch):
    sample=create_sample(tmp_path/"book.pdf"); store=LibraryStore(tmp_path/"libraries"); lib=store.create_library("A"); doc=store.add_pdf(lib["library_id"],sample)
    root=store.document_root(lib["library_id"],doc["document_id"]); (root/"extraction"/"book__DOC-x"/"chunks").mkdir(parents=True)
    (root/"extraction"/"book__DOC-x"/"extracted").mkdir(parents=True)
    (root/"extraction"/"book__DOC-x"/"validation").mkdir(parents=True)
    chunks=[{"chunk_id":"CHUNK-0001","document_id":doc["document_id"],"document_name":"book.pdf","contextualized_text":"CDC policy","headings":["Section"],"pages":[1],"source_references":[{"page":1,"element_id":"#/texts/1"}]}]
    write=root/"extraction"/"book__DOC-x"
    doc["stages"]["extract"]={"status":"completed","result":{"output_dir":str(root/"extraction")}}
    (write/"chunks"/"chunks.json").write_text(json.dumps(chunks),encoding="utf-8")
    (write/"extracted"/"elements.json").write_text(json.dumps([{"id":"#/texts/1","type":"section_header","text":"Section","level":0,"references":[{"page":1}]}]),encoding="utf-8")
    (write/"validation"/"quality_report.json").write_text("{}",encoding="utf-8"); (write/"validation"/"quality_report.md").write_text("# Quality",encoding="utf-8")
    (root/"rag").mkdir()
    (root/"rag"/"embeddings.json").write_text(json.dumps({"chunks":[{"chunk_id":"CHUNK-0001","vector":[1.0,0.0]}]}),encoding="utf-8")
    first=store._index(lib,doc); second=store._index(lib,doc)
    assert first["upserted_chunks"]==second["upserted_chunks"]==1
    with __import__("sqlite3").connect(store.root/lib["library_id"]/"rag_index.sqlite3") as db:
        db.execute("INSERT INTO chunks VALUES(?,?,?,?,?)",(lib["library_id"],doc["document_id"],"CHUNK-OLD","{}","[]"))
    store._index(lib,doc)
    with __import__("sqlite3").connect(store.root/lib["library_id"]/"rag_index.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM chunks WHERE document_id=?",(doc["document_id"],)).fetchone()[0]==1
    assert (root/"rag"/"hierarchy.json").is_file() and (root/"rag"/"chunks.jsonl").read_text().count("\n")==1
    assert store.get_document(lib["library_id"],doc["document_id"])[1]["stages"]["publish"]["status"]=="not_started"


def test_stage_completion_never_runs_next_stage_and_review_publish_is_explicit(tmp_path, monkeypatch):
    pdf=create_sample(tmp_path/"manual.pdf"); store=LibraryStore(tmp_path/"libraries"); lib=store.create_library("Manual"); doc=store.add_pdf(lib["library_id"],pdf)
    calls=[]
    monkeypatch.setattr(store,"_extract",lambda *a:(calls.append("extract") or {"status":"needs_review","warnings":["PyMuPDF/Docling gap"]}))
    monkeypatch.setattr(store,"_embed",lambda *a:(calls.append("embed") or {"count":1}))
    monkeypatch.setattr(store,"_index",lambda *a:(calls.append("index") or {"upserted_chunks":1}))
    monkeypatch.setattr(store,"_publish",lambda *a:(calls.append("publish") or {"published":True,"warnings_accepted":a[-1]}))
    result=store.stage(lib["library_id"],doc["document_id"],"extract")
    assert result["status"]=="needs_review" and calls==["extract"]
    assert result["document"]["stages"]["embed"]["status"]=="not_started"
    store.stage(lib["library_id"],doc["document_id"],"embed")
    store.stage(lib["library_id"],doc["document_id"],"index")
    import pytest
    with pytest.raises(RuntimeError,match="requiere revisión"):
        store.stage(lib["library_id"],doc["document_id"],"publish")
    published=store.stage(lib["library_id"],doc["document_id"],"publish",allow_warnings=True)
    assert calls==["extract","embed","index","publish"]
    assert published["result"]["warnings_accepted"] is True


def test_failed_retry_preserves_last_successful_stage_record(tmp_path, monkeypatch):
    pdf=create_sample(tmp_path/"retry.pdf"); store=LibraryStore(tmp_path/"libraries"); lib=store.create_library("Retry"); doc=store.add_pdf(lib["library_id"],pdf)
    outcomes=iter([{"status":"completed","artifact":"first-run"},RuntimeError("interrupted")])
    def extract(*_args):
        value=next(outcomes)
        if isinstance(value,Exception): raise value
        return value
    monkeypatch.setattr(store,"_extract",extract)
    store.stage(lib["library_id"],doc["document_id"],"extract")
    try: store.stage(lib["library_id"],doc["document_id"],"extract")
    except RuntimeError: pass
    state=store.get_document(lib["library_id"],doc["document_id"])[1]["stages"]["extract"]
    assert state["status"]=="failed"
    assert state["previous_successful_attempt"]["result"]["artifact"]=="first-run"


def test_rerun_extraction_marks_completed_downstream_stale(tmp_path, monkeypatch):
    pdf=create_sample(tmp_path/"stale.pdf"); store=LibraryStore(tmp_path/"libraries"); lib=store.create_library("Stale"); doc=store.add_pdf(lib["library_id"],pdf)
    monkeypatch.setattr(store,"_extract",lambda *_:{"status":"completed","output_dir":"attempt"})
    monkeypatch.setattr(store,"_embed",lambda *_:{"model":"test","count":1})
    monkeypatch.setattr(store,"_index",lambda *_:{"upserted_chunks":1})
    for stage in ("extract","embed","index"): store.stage(lib["library_id"],doc["document_id"],stage)
    result=store.stage(lib["library_id"],doc["document_id"],"extract")
    assert result["document"]["stages"]["embed"]["status"]=="stale"
    assert result["document"]["stages"]["index"]["status"]=="stale"
    assert result["document"]["stages"]["publish"]["status"]=="not_started"


def test_chunks_path_accepts_extraction_output_leaf(tmp_path):
    store=LibraryStore(tmp_path/"libraries")
    leaf=tmp_path/"attempt"/"IngenieroDeDatos__DOC-x"
    chunk_file=leaf/"chunks"/"chunks.json"; chunk_file.parent.mkdir(parents=True); chunk_file.write_text("[]",encoding="utf-8")
    doc={"stages":{"extract":{"result":{"output_dir":str(leaf)}}}}
    assert store._chunks_path(None,doc)==chunk_file


def test_embedding_stage_uses_real_tokenizer_count_when_model_cached(tmp_path):
    import pytest
    from transformers import AutoTokenizer
    model="sentence-transformers/all-MiniLM-L6-v2"
    try: tokenizer=AutoTokenizer.from_pretrained(model,local_files_only=True)
    except Exception: pytest.skip("Modelo MiniLM no disponible localmente; no descargar durante la suite.")
    pdf=create_sample(tmp_path/"embedding.pdf"); store=LibraryStore(tmp_path/"libraries"); lib=store.create_library("Embeddings"); doc=store.add_pdf(lib["library_id"],pdf)
    root=store.document_root(lib["library_id"],doc["document_id"]); extract=root/"extraction"/"book"/"chunks"; extract.mkdir(parents=True)
    doc["stages"]["extract"]={"status":"completed","result":{"output_dir":str(root/"extraction")}}
    text="A short text whose token count is measured with MiniLM WordPiece."
    (extract/"chunks.json").write_text(json.dumps([{"chunk_id":"CHUNK-1","contextualized_text":text}]),encoding="utf-8")
    result=store._embed(lib,doc,None)
    payload=json.loads(Path(result["embedding_file"]).read_text(encoding="utf-8"))
    assert payload["chunks"][0]["token_count"]==len(tokenizer(text,add_special_tokens=True,truncation=False)["input_ids"])
    assert len(payload["chunks"][0]["vector"])==384
