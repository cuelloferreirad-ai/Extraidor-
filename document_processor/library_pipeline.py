"""Persistencia local de bibliotecas y etapas explícitas del pipeline RAG."""
from __future__ import annotations
import hashlib, importlib.metadata, json, shutil, sqlite3, time, uuid
from pathlib import Path
from typing import Callable

from . import config
from .exporter import write_json

STAGES = ("extract", "embed", "index", "publish")
STATUSES = {"not_started", "in_progress", "completed", "needs_review", "incomplete", "failed", "cancelled", "stale"}
MODEL = config.EMBEDDING_MODEL


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""): h.update(block)
    return h.hexdigest()


def _json(path: Path, default):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return default

class LibraryStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or config.LIBRARY_DIR)
        self.root.mkdir(parents=True, exist_ok=True)
        self.catalog_path = self.root / "catalog.json"
        if not self.catalog_path.exists(): write_json(self.catalog_path, {"libraries": []})

    def libraries(self): return _json(self.catalog_path, {"libraries": []}).get("libraries", [])
    def create_library(self, name: str) -> dict:
        name = name.strip()
        if not name: raise ValueError("El nombre de biblioteca es obligatorio.")
        if any(x["name"].casefold() == name.casefold() for x in self.libraries()): raise ValueError("Ya existe una biblioteca con ese nombre.")
        entry = {"library_id": "LIB-" + uuid.uuid4().hex[:12], "name": name, "created_at": _now(), "documents": []}
        data = _json(self.catalog_path, {"libraries": []}); data["libraries"].append(entry); write_json(self.catalog_path, data)
        write_json(self.root / entry["library_id"] / "manifest.json", self._manifest(entry))
        return entry
    def rename_library(self, library_id: str, name: str):
        data = _json(self.catalog_path, {"libraries": []}); entry = self._library(library_id, data)
        if any(x["library_id"] != library_id and x["name"].casefold() == name.strip().casefold() for x in data["libraries"]): raise ValueError("Ya existe una biblioteca con ese nombre.")
        entry["name"] = name.strip(); write_json(self.catalog_path, data); self._save_manifest(entry); return entry
    def _library(self, library_id, data=None):
        data = data or _json(self.catalog_path, {"libraries": []})
        entry = next((x for x in data["libraries"] if x["library_id"] == library_id), None)
        if not entry: raise KeyError(f"Biblioteca no encontrada: {library_id}")
        return entry
    def _manifest(self, lib): return {"library_id":lib["library_id"], "name":lib["name"], "documents":lib["documents"], "embedding_model":MODEL, "updated_at":_now()}
    def _save_manifest(self, lib): write_json(self.root / lib["library_id"] / "manifest.json", self._manifest(lib))
    def add_pdf(self, library_id: str, path: Path) -> dict:
        path=Path(path).resolve()
        if path.suffix.lower() != ".pdf" or not path.is_file(): raise ValueError("Selecciona un PDF válido.")
        data=_json(self.catalog_path,{"libraries":[]}); lib=self._library(library_id,data); digest=sha256(path)
        found=next((d for d in lib["documents"] if d["sha256"]==digest),None)
        if found: return found
        doc_id="DOC-"+digest[:24]; root=self.root/library_id/"documents"/doc_id; source=root/"source"/path.name; source.parent.mkdir(parents=True,exist_ok=True)
        if source.exists() and sha256(source)!=digest: raise RuntimeError("Conflicto de nombre y hash; se conserva el original existente.")
        if not source.exists(): shutil.copy2(path,source)
        doc={"document_id":doc_id,"document_name":path.name,"sha256":digest,"source":str(source.relative_to(self.root/library_id)),"added_at":_now(),"status":"not_started","last_completed_stage":None,"stages":{s:{"status":"not_started"} for s in STAGES}}
        lib["documents"].append(doc); write_json(self.catalog_path,data); self._save_manifest(lib); return doc
    def get_document(self, library_id, document_id):
        lib=self._library(library_id); return lib,next(d for d in lib["documents"] if d["document_id"]==document_id)
    def document_root(self, library_id, document_id): return self.root/library_id/"documents"/document_id
    def stage(self, library_id: str, document_id: str, stage: str, progress: Callable | None = None, allow_warnings: bool = False):
        if stage not in STAGES: raise ValueError(stage)
        lib,doc=self.get_document(library_id,document_id); source=self.root/library_id/doc["source"]
        if sha256(source)!=doc["sha256"]: raise RuntimeError("El hash del PDF cambió; vuelve a agregarlo como documento nuevo.")
        if stage!="extract" and doc["stages"]["extract"].get("status") not in ("completed","needs_review"): raise RuntimeError("Completa extracción y validación primero.")
        if stage=="index" and doc["stages"]["embed"].get("status")!="completed": raise RuntimeError("Genera embeddings antes de exportar al índice.")
        if stage=="publish" and doc["stages"]["index"].get("status")!="completed": raise RuntimeError("Exporta al índice antes de publicar.")
        now=_now(); previous=doc["stages"].get(stage,{})
        if stage=="embed" and previous.get("result",{}).get("model") not in (None,MODEL):
            for later in STAGES[2:]:
                if doc["stages"][later].get("status")=="completed": doc["stages"][later]={**doc["stages"][later],"status":"stale","invalidated_at":now,"reason":"Cambió el modelo de embeddings."}
        if stage=="extract" and previous.get("status")=="completed":
            for later in STAGES[1:]:
                if doc["stages"][later].get("status")=="completed": doc["stages"][later]={**doc["stages"][later],"status":"stale","invalidated_at":now}
        record={"status":"in_progress","started_at":now,"input_hash":doc["sha256"],"warnings":[],"errors":[]}
        if previous.get("status") in ("completed","needs_review"):
            record["previous_successful_attempt"]=previous
        elif previous.get("previous_successful_attempt"):
            record["previous_successful_attempt"]=previous["previous_successful_attempt"]
        doc["stages"][stage]=record; self._save(lib)
        try:
            if stage=="extract": result=self._extract(lib,doc,source,progress)
            elif stage=="embed": result=self._embed(lib,doc,progress)
            elif stage=="index": result=self._index(lib,doc)
            else:
                if doc["stages"]["extract"].get("status")=="needs_review" and not allow_warnings: raise RuntimeError("Documento requiere revisión. Habilita publicación con advertencias de forma explícita.")
                result=self._publish(lib,doc,allow_warnings)
            status=result.pop("status","completed")
            record.update({"status":status,"ended_at":_now(),"result":result,"config":{"embedding_model":MODEL if stage in ("embed","index","publish") else None},"output_hash":_hash_json(result)})
            doc["status"]=status; doc["last_completed_stage"]=stage if status in ("completed","needs_review") else doc.get("last_completed_stage")
            self._save(lib)
            return {"stage":stage,"status":status,"document":doc,"result":result}
        except Exception as exc:
            record.update({"status":"failed","ended_at":_now(),"errors":[str(exc)]}); doc["status"]="failed"; self._save(lib); raise
    def _save(self,lib):
        data=_json(self.catalog_path,{"libraries":[]}); old=self._library(lib["library_id"],data); old.update(lib); write_json(self.catalog_path,data); self._save_manifest(old)
    def _extract(self,lib,doc,source,progress):
        from .processor import process_pdf
        attempt=time.strftime("attempt-%Y%m%dT%H%M%S-")+uuid.uuid4().hex[:8]
        out=self.document_root(lib["library_id"],doc["document_id"])/"extraction"/attempt
        result=process_pdf(source,progress=progress,max_tokens=config.MAX_CHUNK_TOKENS,output_dir=out)
        report=result["quality"]; warnings=report.get("critical_warnings",[]); missing=any(p.pymupdf_text.strip() and not p.docling_text.strip() for p in result["pages"])
        dropped=any("dropped" in str(w).lower() or "discard" in str(w).lower() for w in warnings+result["metadata"].get("conversion_warnings",[]))
        status="needs_review" if missing or dropped or warnings else "completed"
        return {"status":status,"output_dir":str(result["output_dir"]),"quality_report":str(result["paths"]["quality_json"]),"pages":result["metadata"]["pages"],"chunks":len(result["chunks"]),"export_coverage_percent":report.get("export_validation",{}).get("document_md_element_coverage_percent"),"extraction_warnings":warnings,"conversion_warnings":result["metadata"].get("conversion_warnings",[])}
    def _embed(self,lib,doc,progress):
        import torch
        from transformers import AutoModel, AutoTokenizer
        package=self.document_root(lib["library_id"],doc["document_id"])/"rag"; package.mkdir(parents=True,exist_ok=True)
        chunks_path=self._chunks_path(lib,doc)
        chunks=_json(chunks_path,[]); existing=_json(package/"embeddings.json",{})
        source_hashes=[hashlib.sha256(c["contextualized_text"].encode()).hexdigest() for c in chunks]
        if existing.get("model")==MODEL and [v.get("text_hash") for v in existing.get("chunks",[])]==source_hashes:
            return {"embedding_file":str(package/"embeddings.json"),"model":MODEL,"dimension":existing.get("dimension",0),"count":len(source_hashes),"tokenizer":existing.get("tokenizer"),"tokenizer_limit":existing.get("tokenizer_limit"),"reused":True}
        tok=AutoTokenizer.from_pretrained(MODEL); model=AutoModel.from_pretrained(MODEL); model.eval(); vectors=[]; counts=[]
        with torch.no_grad():
            for i,c in enumerate(chunks):
                text=c["contextualized_text"]; ids=tok(text,add_special_tokens=True,truncation=False)["input_ids"]; counts.append(len(ids))
                # Never truncate silently: split at tokenizer boundaries and retain chunk provenance in each subvector.
                if len(ids)>tok.model_max_length: raise ValueError(f"{c['chunk_id']} excede el límite real del tokenizer ({len(ids)} > {tok.model_max_length}). Reprocesa con un límite menor.")
                encoded=tok(text,return_tensors="pt",truncation=True,max_length=tok.model_max_length,padding=True)
                with torch.no_grad(): out=model(**encoded).last_hidden_state
                mask=encoded["attention_mask"].unsqueeze(-1); vec=((out*mask).sum(dim=1)/mask.sum(dim=1)).squeeze(0); vec=torch.nn.functional.normalize(vec,dim=0)
                vectors.append(vec.cpu().tolist())
                if progress: progress(f"Embedding {i+1}/{len(chunks)}",int((i+1)*100/max(1,len(chunks))))
        payload={"provider":"Hugging Face Transformers local","provider_version":importlib.metadata.version("transformers"),"torch_version":importlib.metadata.version("torch"),"model":MODEL,"model_revision":getattr(model.config,"_commit_hash",None) or "resolved-local-cache","dimension":len(vectors[0]) if vectors else 0,"tokenizer":tok.name_or_path,"tokenizer_version":importlib.metadata.version("tokenizers"),"tokenizer_limit":tok.model_max_length,"created_at":_now(),"document_id":doc["document_id"],"library_id":lib["library_id"],"chunks":[{"chunk_id":c["chunk_id"],"text_hash":h,"token_count":n,"vector":v} for c,n,v,h in zip(chunks,counts,vectors,source_hashes)]}
        write_json(package/"embeddings.json",payload); return {"embedding_file":str(package/"embeddings.json"),"model":MODEL,"dimension":payload["dimension"],"count":len(vectors),"tokenizer":payload["tokenizer"],"tokenizer_limit":tok.model_max_length}
    def _index(self,lib,doc):
        dbpath=self.root/lib["library_id"]/"rag_index.sqlite3"; root=self.document_root(lib["library_id"],doc["document_id"]); chunk_file=self._chunks_path(lib,doc); chunks=_json(chunk_file,[]); vectors=_json(root/"rag"/"embeddings.json",{}).get("chunks",[])
        if len(chunks)!=len(vectors): raise ValueError("El archivo de embeddings no coincide con los chunks.")
        for chunk in chunks: chunk["library_id"]=lib["library_id"]
        with sqlite3.connect(dbpath) as db:
            db.execute("CREATE TABLE IF NOT EXISTS chunks (library_id TEXT, document_id TEXT, chunk_id TEXT, payload TEXT, vector TEXT, PRIMARY KEY(library_id, document_id, chunk_id))")
            for c,v in zip(chunks,vectors): db.execute("INSERT INTO chunks VALUES(?,?,?,?,?) ON CONFLICT(library_id,document_id,chunk_id) DO UPDATE SET payload=excluded.payload,vector=excluded.vector",(lib["library_id"],doc["document_id"],c["chunk_id"],json.dumps(c,ensure_ascii=False),json.dumps(v["vector"])))
            current_ids=[c["chunk_id"] for c in chunks]
            if current_ids:
                marks=",".join("?" for _ in current_ids)
                db.execute(f"DELETE FROM chunks WHERE library_id=? AND document_id=? AND chunk_id NOT IN ({marks})",(lib["library_id"],doc["document_id"],*current_ids))
            else:
                db.execute("DELETE FROM chunks WHERE library_id=? AND document_id=?",(lib["library_id"],doc["document_id"]))
            db.commit(); n=db.execute("SELECT count(*) FROM chunks WHERE library_id=? AND document_id=?",(lib["library_id"],doc["document_id"])).fetchone()[0]
        package=root/"rag"; hierarchy=self._hierarchy(root,doc); hierarchy["library_id"]=lib["library_id"]; write_json(package/"hierarchy.json",hierarchy); write_json(package/"chunks.jsonl",chunks)
        (package/"chunks.jsonl").write_text("".join(json.dumps(c,ensure_ascii=False)+"\n" for c in chunks),encoding="utf-8")
        extraction_root=Path(doc["stages"]["extract"]["result"]["output_dir"])
        quality_path=extraction_root/"validation"/"quality_report.json"
        if not quality_path.is_file(): quality_path=next(extraction_root.glob("*/validation/quality_report.json"))
        quality=_json(quality_path,{})
        write_json(package/"quality_report.json",quality)
        quality_md=extraction_root/"validation"/"quality_report.md"
        if not quality_md.is_file(): quality_md=next(extraction_root.glob("*/validation/quality_report.md"))
        (package/"quality_report.md").write_text(quality_md.read_text(encoding="utf-8"),encoding="utf-8")
        write_json(package/"manifest.json",{"library_id":lib["library_id"],"library_name":lib["name"],"document_id":doc["document_id"],"document_name":doc["document_name"],"sha256":doc["sha256"],"embedding_model":MODEL,"created_at":_now(),"configuration":{"max_chunk_tokens":config.MAX_CHUNK_TOKENS,"tokenizer":MODEL},"states":doc["stages"],"quality":{"document_quality_score":quality.get("document_quality_score"),"critical_warnings":quality.get("critical_warnings",[])},"files":["manifest.json","hierarchy.json","chunks.jsonl","quality_report.json","quality_report.md","embeddings.json"]})
        return {"index":str(dbpath),"upserted_chunks":n,"package":str(package)}
    def _hierarchy(self,root,doc):
        extraction_root=Path(doc["stages"]["extract"]["result"]["output_dir"])
        element=extraction_root/"extracted"/"elements.json"
        if not element.is_file(): element=next(extraction_root.glob("*/extracted/elements.json"))
        elems=_json(element,[]); nodes=[]; parent=None; stack=[]
        for i,e in enumerate(elems):
            node_id=e.get("id") or f"element-{i}"; typ=e.get("type"); depth=int(e.get("level",0) or 0); ishead=typ in ("title","section_header")
            if ishead:
                while stack and stack[-1][0]>=depth: stack.pop()
                parent=stack[-1][1] if stack else None; stack.append((depth,node_id))
            else: parent=stack[-1][1] if stack else None
            nodes.append({"node_id":node_id,"parent_id":parent,"children":[],"type":typ,"text":e.get("text",""),"references":e.get("references",[])})
        lookup={n["node_id"]:n for n in nodes}
        for n in nodes:
            if n["parent_id"] in lookup: lookup[n["parent_id"]]["children"].append(n["node_id"])
        return {"document_id":doc["document_id"],"nodes":nodes}
    def _chunks_path(self,lib,doc):
        extraction_root=Path(doc["stages"]["extract"]["result"]["output_dir"])
        direct=extraction_root/"chunks"/"chunks.json"
        return direct if direct.is_file() else next(extraction_root.glob("*/chunks/chunks.json"))
    def _publish(self,lib,doc,allow):
        doc["published_at"]=_now(); doc["published_with_warnings"]=bool(allow); return {"library_id":lib["library_id"],"document_id":doc["document_id"],"published":True,"warnings_accepted":bool(allow)}

def _now(): return time.strftime("%Y-%m-%dT%H:%M:%S%z")
def _hash_json(value): return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
