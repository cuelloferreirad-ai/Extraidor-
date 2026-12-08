from fastmcp import FastMCP
from pathlib import Path
import json, sqlite3, math, sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from document_processor.library_pipeline import LibraryStore, _json

mcp = FastMCP("Personal RAG")
KNOWLEDGE_DIR = ROOT / "knowledge"
KNOWLEDGE_DIR.mkdir(exist_ok=True)

@mcp.tool
def saludar(nombre: str) -> str:
    """Saluda al usuario."""
    return f"Hola, {nombre}!"

@mcp.tool
def listar_documentos() -> list[str]:
    """Lista documentos de texto compatibles en knowledge/."""
    return listar_archivos()

@mcp.tool
def leer_documento(nombre: str) -> str:
    """Lee un archivo .txt local de knowledge/."""
    archivo = (KNOWLEDGE_DIR / nombre).resolve()
    if not archivo.is_relative_to(KNOWLEDGE_DIR.resolve()): return "Acceso denegado."
    if not archivo.is_file() or archivo.suffix.lower() != ".txt": return "Documento no encontrado o formato no admitido."
    return archivo.read_text(encoding="utf-8")

@mcp.tool
def buscar_documentos(palabra: str) -> list[dict]:
    """Busca literalmente palabras o frases en los .txt de knowledge/."""
    resultados=[]
    for nombre in listar_archivos():
        for numero,linea in enumerate((KNOWLEDGE_DIR/nombre).read_text(encoding="utf-8").splitlines(),1):
            if palabra.casefold() in linea.casefold(): resultados.append({"documento":nombre,"linea":numero,"contenido":linea})
    return resultados

def listar_archivos() -> list[str]:
    return [str(p.relative_to(KNOWLEDGE_DIR)) for p in KNOWLEDGE_DIR.rglob("*.txt") if p.is_file() and p.resolve().is_relative_to(KNOWLEDGE_DIR.resolve())]

def _catalog(): return LibraryStore().libraries()

@mcp.tool
def listar_bibliotecas() -> list[dict]:
    """Lista bibliotecas locales y cantidad de libros publicados."""
    result=[]
    for lib in _catalog():
        published=[d for d in lib.get("documents",[]) if d.get("stages",{}).get("publish",{}).get("status")=="completed"]
        result.append({"biblioteca_id":lib["library_id"],"nombre":lib["name"],"libros_publicados":len(published)})
    return result

@mcp.tool
def listar_libros(biblioteca_id: str="") -> list[dict]:
    """Lista libros publicados. biblioteca_id es opcional; si se omite, lista todos."""
    result=[]
    for lib in _catalog():
        if biblioteca_id and lib["library_id"]!=biblioteca_id: continue
        for d in lib.get("documents",[]):
            if d.get("stages",{}).get("publish",{}).get("status")!="completed": continue
            extraction=d.get("stages",{}).get("extract",{}).get("result",{}).get("output_dir")
            metadata=_json(Path(extraction or "")/"metadata.json",{}) if extraction else {}
            result.append({"biblioteca_id":lib["library_id"],"biblioteca":lib["name"],"document_id":d["document_id"],"nombre":d["document_name"],"titulo":metadata.get("title"),"sha256":d["sha256"]})
    return result

@mcp.tool
def buscar_en_biblioteca(biblioteca_id: str, consulta: str, limite: int=5) -> list[dict]:
    """Busca en todos los libros publicados de una biblioteca; usa buscar_en_libro para limitar a un libro."""
    lib=next((x for x in _catalog() if x["library_id"]==biblioteca_id),None)
    if not lib or not consulta.strip(): return []
    return _search_library(lib,biblioteca_id,consulta,limite)

def _search_library(lib: dict,biblioteca_id: str,consulta: str,limite: int,document_ids: set[str]|None=None) -> list[dict]:
    dbpath=ROOT/"libraries"/biblioteca_id/"rag_index.sqlite3"
    if not dbpath.is_file(): return []
    published={d["document_id"] for d in lib.get("documents",[]) if d.get("stages",{}).get("publish",{}).get("status")=="completed"}
    if document_ids is not None: published &= document_ids
    query_vector=None
    try:
        import torch
        from transformers import AutoModel, AutoTokenizer
        model_id="sentence-transformers/all-MiniLM-L6-v2"; tok=AutoTokenizer.from_pretrained(model_id); model=AutoModel.from_pretrained(model_id); model.eval()
        encoded=tok(consulta,return_tensors="pt",truncation=True,max_length=tok.model_max_length)
        with torch.no_grad(): out=model(**encoded).last_hidden_state
        mask=encoded["attention_mask"].unsqueeze(-1); q=torch.nn.functional.normalize((out*mask).sum(dim=1)/mask.sum(dim=1),dim=1)[0]
        query_vector=q.tolist()
    except Exception:
        query_vector=None
    rows=[]
    with sqlite3.connect(dbpath) as db:
        for did,cid,payload,vector in db.execute("SELECT document_id,chunk_id,payload,vector FROM chunks WHERE library_id=?",(biblioteca_id,)):
            if did not in published: continue
            chunk=json.loads(payload); text=chunk.get("contextualized_text",""); literal=consulta.casefold() in text.casefold()
            semantic=0.0
            if query_vector:
                v=json.loads(vector); semantic=sum(a*b for a,b in zip(query_vector,v))
            score=semantic + (0.35 if literal else 0)
            if score>0:
                rows.append((score,semantic,literal,did,cid,chunk))
    rows.sort(reverse=True,key=lambda x:x[0]); result=[]
    for score,semantic,literal,did,cid,c in rows[:max(1,min(int(limite),50))]:
        result.append({"texto":c.get("contextualized_text"),"documento":c.get("document_name"),"document_id":did,"biblioteca_id":biblioteca_id,"chunk_id":cid,"ruta_encabezados":c.get("headings",[]),"paginas_fisicas":c.get("pages",[]),"referencias_docling":[r.model_dump(mode="json") if hasattr(r,"model_dump") else r for r in c.get("source_references",[])],"coincidencia_literal":literal,"score_semantico":round(semantic,4),"score":round(score,4)})
    return result

@mcp.tool
def buscar_en_libro(libro: str, consulta: str, limite: int=5, biblioteca_id: str="") -> dict:
    """Busca únicamente en un libro. libro acepta nombre PDF, título o document_id; biblioteca_id es opcional si el libro es único."""
    key=libro.strip().casefold()
    if not key or not consulta.strip(): return {"error":"Indica el nombre del libro y la consulta."}
    matches=[]
    for lib in _catalog():
        if biblioteca_id and lib["library_id"]!=biblioteca_id: continue
        for d in lib.get("documents",[]):
            if d.get("stages",{}).get("publish",{}).get("status")!="completed": continue
            extraction=d.get("stages",{}).get("extract",{}).get("result",{}).get("output_dir")
            metadata=_json(Path(extraction or "")/"metadata.json",{}) if extraction else {}
            names={d["document_name"].casefold(),Path(d["document_name"]).stem.casefold(),d["document_id"].casefold()}
            if metadata.get("title"): names.add(str(metadata["title"]).casefold())
            if key in names: matches.append((lib,d,metadata))
    if not matches: return {"error":"No encontré un libro publicado con ese nombre o ID. Usa listar_libros para ver los nombres disponibles."}
    if len(matches)>1:
        return {"error":"El nombre coincide con más de un libro. Especifica biblioteca_id.","coincidencias":[{"biblioteca_id":lib["library_id"],"biblioteca":lib["name"],"document_id":d["document_id"],"nombre":d["document_name"]} for lib,d,_ in matches]}
    lib,d,metadata=matches[0]
    results=_search_library(lib,lib["library_id"],consulta,limite,{d["document_id"]})
    return {"biblioteca_id":lib["library_id"],"biblioteca":lib["name"],"libro":d["document_name"],"titulo":metadata.get("title"),"document_id":d["document_id"],"resultados":results}

@mcp.tool
def ver_estructura(document_id: str) -> dict:
    """Devuelve la jerarquía Docling guardada de un libro publicado."""
    for lib in _catalog():
        for d in lib.get("documents",[]):
            if d["document_id"]==document_id and d.get("stages",{}).get("publish",{}).get("status")=="completed":
                path=ROOT/"libraries"/lib["library_id"]/"documents"/document_id/"rag"/"hierarchy.json"
                return _json(path,{"error":"Estructura no disponible."})
    return {"error":"Libro publicado no encontrado."}

@mcp.tool
def obtener_fragmento(chunk_id: str) -> dict:
    """Recupera un chunk por ID con metadatos de cita, solo de documentos publicados."""
    for lib in _catalog():
        dbpath=ROOT/"libraries"/lib["library_id"]/"rag_index.sqlite3"
        if not dbpath.is_file(): continue
        with sqlite3.connect(dbpath) as db: row=db.execute("SELECT document_id,payload FROM chunks WHERE library_id=? AND chunk_id=?",(lib["library_id"],chunk_id)).fetchone()
        if row and any(d["document_id"]==row[0] and d.get("stages",{}).get("publish",{}).get("status")=="completed" for d in lib.get("documents",[])):
            c=json.loads(row[1]); return {"texto":c.get("contextualized_text"),"documento":c.get("document_name"),"document_id":row[0],"biblioteca_id":lib["library_id"],"chunk_id":chunk_id,"ruta_encabezados":c.get("headings",[]),"paginas_fisicas":c.get("pages",[]),"referencias_docling":c.get("source_references",[])}
    return {"error":"Fragmento publicado no encontrado."}

if __name__ == "__main__": mcp.run(transport="http",host="127.0.0.1",port=8001)
