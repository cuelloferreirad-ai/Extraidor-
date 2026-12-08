# Export Change Log

## Identidad visual

- Se reemplazó la marca visible anterior por **Nébula Umbral** en la ventana, documentación y PDF de muestra. Los marcadores internos usan el nuevo nombre; los artefactos históricos no se modificaron.


## Pipeline manual de bibliotecas (2026-12-06)

- `document_processor/library_pipeline.py`: agrega registro durable de bibliotecas/documentos por SHA-256, estados por etapa, manifiestos, exportación RAG e índice SQLite local con upsert idempotente y embeddings Transformers locales.
- `document_processor/cli.py`: agrega comandos para crear/listar/renombrar bibliotecas, agregar/listar PDFs y ejecutar individualmente cada etapa desde PowerShell.
- `document_processor/app.py`: agrega pestaña de bibliotecas, importación múltiple de PDFs, controles de extracción/embeddings/índice/publicación separados, registro de etapa y actualizaciones por cola de eventos.
- `document_processor/processor.py`: permite indicar un directorio de salida por biblioteca sin cambiar el comportamiento histórico por defecto.
- `server.py`: conserva las herramientas FastMCP `.txt`, agrega listado/búsqueda/recuperación de bibliotecas y permite `buscar_en_libro` para restringir por nombre o ID. La publicación se vuelve visible en consultas sin reiniciar.
- `document_processor/config.py`, `requirements.txt`, `README.md`: configuran el almacenamiento compartido y documentan modelo, flujo y requisitos.
- `document_processor/tests/test_pipeline.py`: refuerza el caso arquitectura y agrega pruebas de deduplicación por biblioteca y upsert.

## Decisiones y preservación

- No se movieron ni sobrescribieron salidas existentes. Nuevos resultados del flujo se escriben en `libraries/<library_id>/documents/<document_id>/`.
- Se eligió SQLite con vectores JSON por ser local, portable y suficiente para el tamaño inicial; cosine se calcula en Python. El upsert retira IDs antiguos únicamente del documento actual. No hay servidor vectorial externo.
- Los embeddings usan `sentence-transformers/all-MiniLM-L6-v2` a través de Transformers ya presente en el entorno. La descarga inicial requiere red; el runtime posterior es local.
- La extracción y validación siguen basadas en Docling, HybridChunker, PyMuPDF y RapidFuzz. El informe separa cobertura de serialización Markdown de pérdidas de extracción.
- Publicación de documentos con advertencias exige aceptación explícita y conserva el indicador en el registro.

## Pruebas solicitadas y estado

Se ejecutó `python -m compileall` y finalmente `python -m pytest -q document_processor/tests` en este workspace, con artefactos de procesamiento en `tmp_path`: **9 pruebas pasaron en 110,90 s** (un aviso de deprecación de `fitz`). La suite cubre el modelo MiniLM/tokenizer si está disponible en caché y usa un índice fixture para la prueba de idempotencia. Luego se añadió la prueba de invalidación `stale` y la poda de chunks antiguos; las pruebas enfocadas posteriores pasaron: **6 en 15,26 s** y la prueba de upsert/poda en **6,35 s**.

Se comprobó con FastMCP 4.2.7 que registra las nueve herramientas (`saludar`, las tres herramientas `.txt` existentes y las cinco herramientas nuevas de biblioteca). Las funciones legadas `listar_documentos` y `listar_bibliotecas` se invocaron correctamente.

El caso `arquitectura-e-ingenieria-de-datos.pdf` conserva las señales históricas: 18 páginas, 97 chunks, 390 elementos Docling exportados al 100 %, páginas 3–4 con texto solo en PyMuPDF y aviso de dos celdas descartadas. La exportación íntegra de los 390 elementos Docling no marca extracción completa.

## Pendientes conocidos

- No hay cancelación segura de una conversión Docling activa.
- La búsqueda MCP carga el modelo local por solicitud; conviene cachear el modelo en memoria en una iteración posterior.
- La prueba de embeddings usa la caché local presente en este entorno; si el modelo no está en caché, se omite sin descargarlo durante pytest. La aplicación descarga el modelo en la primera ejecución manual de embeddings.
- Sin numeración impresa verificable se citan páginas físicas del PDF.

## Corrección posterior — `IngenieroDeDatos.pdf`

- La primera ejecución de embeddings falló porque el manifiesto apunta directamente a la carpeta final de extracción; la búsqueda anterior esperaba un nivel de subcarpeta adicional. Se corrigieron las rutas de chunks, jerarquía e informes para admitir la carpeta final directa y la estructura anidada de fixtures.
- Prueba enfocada de la ruta directa y upsert: **2 pasaron**. `compileall` terminó correctamente.
- Se reintentó manualmente solo la etapa embeddings del libro, sin repetir extracción ni ejecutar el índice. Resultado: **completed**, 14 chunks, 384 dimensiones, tokenizer MiniLM (límite 512). El índice y la publicación siguen pendientes de una acción explícita.



