"""CLI para administrar bibliotecas y ejecutar etapas RAG manualmente."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from .library_pipeline import LibraryStore, STAGES

STAGE_ALIASES = {
    "extract": "extract", "extraer": "extract", "validar": "extract",
    "embed": "embed", "embeddings": "embed", "embedding": "embed",
    "index": "index", "indice": "index", "índice": "index", "exportar": "index",
    "publish": "publish", "publicar": "publish", "sync": "publish", "sincronizar": "publish",
}


def parser():
    p=argparse.ArgumentParser(prog="python -m document_processor.cli",description="Gestiona bibliotecas documentales y etapas manuales del RAG local.")
    sub=p.add_subparsers(dest="command",required=True)
    lib=sub.add_parser("biblioteca",aliases=["library"],help="Crear, listar o renombrar bibliotecas")
    ls=lib.add_subparsers(dest="action",required=True)
    ls.add_parser("listar",aliases=["list"],help="Lista bibliotecas")
    create=ls.add_parser("crear",aliases=["create"],help="Crea una biblioteca"); create.add_argument("nombre")
    rename=ls.add_parser("renombrar",aliases=["rename"],help="Renombra una biblioteca"); rename.add_argument("biblioteca_id"); rename.add_argument("nombre")
    add=sub.add_parser("agregar",aliases=["add"],help="Agrega uno o varios PDFs a una biblioteca"); add.add_argument("biblioteca_id"); add.add_argument("pdf",nargs="+")
    docs=sub.add_parser("documentos",aliases=["documents"],help="Lista los documentos de una biblioteca"); docs.add_argument("biblioteca_id")
    run=sub.add_parser("etapa",aliases=["stage"],help="Ejecuta exactamente una etapa y se detiene")
    run.add_argument("biblioteca_id"); run.add_argument("document_id"); run.add_argument("etapa",choices=sorted(STAGE_ALIASES)); run.add_argument("--aceptar-advertencias",action="store_true",help="Permite publicar un documento needs_review")
    return p


def main(argv=None):
    args=parser().parse_args(argv); store=LibraryStore()
    if args.command in ("biblioteca","library"):
        if args.action in ("listar","list"): result=store.libraries()
        elif args.action in ("crear","create"): result=store.create_library(args.nombre)
        else: result=store.rename_library(args.biblioteca_id,args.nombre)
    elif args.command in ("agregar","add"):
        result=[store.add_pdf(args.biblioteca_id,Path(pdf)) for pdf in args.pdf]
    elif args.command in ("documentos","documents"):
        result=store._library(args.biblioteca_id).get("documents",[])
    else:
        stage=STAGE_ALIASES[args.etapa]
        outcome=store.stage(args.biblioteca_id,args.document_id,stage,allow_warnings=args.aceptar_advertencias)
        result={"etapa":outcome["stage"],"estado":outcome["status"],"resultado":outcome["result"],"registro":outcome["document"]["stages"][stage]}
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))

if __name__=="__main__": main()
