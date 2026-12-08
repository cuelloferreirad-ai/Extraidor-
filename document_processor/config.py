"""Configuración local del procesador documental."""
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = APP_DIR / "output"
MAX_CHUNK_TOKENS = 500
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
TOKENIZER_ID = EMBEDDING_MODEL
LIBRARY_DIR = APP_DIR.parent / "libraries"
OCR_ENABLED = True
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
