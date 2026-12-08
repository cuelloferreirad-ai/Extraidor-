# Nébula Umbral — procesamiento documental local

Aplicación Tkinter para extraer PDFs con Docling/HybridChunker, auditar la extracción contra PyMuPDF/RapidFuzz, y administrar bibliotecas RAG locales. Las etapas de extracción, embeddings, exportación al índice y publicación MCP se ejecutan manualmente por separado.

## Inicio

```powershell
.\.venv\Scripts\python.exe -m pip install -r document_processor\requirements.txt
.\.venv\Scripts\python.exe document_processor\app.py
```

El primer procesamiento Docling puede descargar modelos de layout/OCR. La primera etapa de embeddings descarga localmente `sentence-transformers/all-MiniLM-L6-v2` vía Hugging Face Transformers, si no está en caché. Después el modelo se ejecuta localmente; no usa claves ni servicios remotos. El modelo ocupa varios cientos de MB y el uso de memoria depende del PDF/modelo; CPU funciona, GPU PyTorch se usa si el backend instalado la habilita (actualmente la implementación selecciona CPU).

## Flujo manual

En **Bibliotecas y pipeline** crea/renombra una biblioteca, agrega uno o varios PDFs y selecciona un documento. Cada botón ejecuta solo su etapa:

1. **Extraer y validar** usa Docling/HybridChunker, serializadores existentes, referencias reales de procedencia y la comparación PyMuPDF/RapidFuzz.
2. **Generar embeddings** usa mean pooling normalizado del modelo MiniLM y el tokenizer del mismo modelo. Reutiliza vectores cuando hashes de texto y modelo coinciden. Si un chunk excede el límite real del tokenizer, falla con detalle y solicita reprocesar con un límite menor; no trunca silenciosamente.
3. **Exportar al índice RAG** escribe el paquete y hace upsert idempotente en SQLite, limitado al documento y biblioteca correspondientes; también retira del índice chunks antiguos de ese mismo documento que ya no están en la exportación actual.
4. **Publicar/sincronizar con MCP** habilita la consulta MCP. Los documentos `needs_review` requieren activar expresamente la casilla de aceptación de advertencias; la decisión queda en el manifiesto/registro.

La siguiente etapa nunca comienza automáticamente. Los estados e historial se guardan en `libraries/catalog.json` y en los manifiestos por biblioteca. Cambiar la extracción marca etapas completadas posteriores como `stale`; deben volverse a ejecutar manualmente. Los fallos se registran y pueden reintentarse. El hilo de trabajo comunica eventos a Tkinter mediante una cola. Docling no ofrece progreso fiable durante la conversión, por lo que esa fase usa estado indeterminado; embeddings informa lotes procesados.

### Comandos PowerShell

Desde la raíz del workspace, usa `biblioteca_id` y `document_id` tal como aparecen en la salida JSON de los comandos anteriores:

```powershell
# Crear/listar/renombrar bibliotecas
.\.venv\Scripts\python.exe -m document_processor.cli biblioteca crear "Mis libros"
.\.venv\Scripts\python.exe -m document_processor.cli biblioteca listar
.\.venv\Scripts\python.exe -m document_processor.cli biblioteca renombrar LIB-xxxxxxxxxxxx "Libros técnicos"

# Agregar uno o varios PDFs y listar documentos
.\.venv\Scripts\python.exe -m document_processor.cli agregar LIB-xxxxxxxxxxxx ".\Fuentes de conocimiento\arquitectura-e-ingenieria-de-datos.pdf"
.\.venv\Scripts\python.exe -m document_processor.cli agregar LIB-xxxxxxxxxxxx ".\Fuentes de conocimiento\cdc_81908_DS1.pdf" ".\Fuentes de conocimiento\arquitectura-e-ingenieria-de-datos.pdf"
.\.venv\Scripts\python.exe -m document_processor.cli documentos LIB-xxxxxxxxxxxx

# Ejecutar cada etapa por separado; cada comando termina al concluir esa etapa
.\.venv\Scripts\python.exe -m document_processor.cli etapa LIB-xxxxxxxxxxxx DOC-xxxxxxxxxxxxxxxxxxxxxxxx extraer
.\.venv\Scripts\python.exe -m document_processor.cli etapa LIB-xxxxxxxxxxxx DOC-xxxxxxxxxxxxxxxxxxxxxxxx embeddings
.\.venv\Scripts\python.exe -m document_processor.cli etapa LIB-xxxxxxxxxxxx DOC-xxxxxxxxxxxxxxxxxxxxxxxx exportar
.\.venv\Scripts\python.exe -m document_processor.cli etapa LIB-xxxxxxxxxxxx DOC-xxxxxxxxxxxxxxxxxxxxxxxx publicar

# Solo cuando el informe marque needs_review y se acepte publicar con advertencias
.\.venv\Scripts\python.exe -m document_processor.cli etapa LIB-xxxxxxxxxxxx DOC-xxxxxxxxxxxxxxxxxxxxxxxx publicar --aceptar-advertencias
```

La CLI también acepta los nombres de etapa `extract`, `embed`, `index` y `publish`. No encadena comandos ni etapas.

## Almacenamiento y exportación

- Salidas históricas del procesador: `document_processor/output/` (se conservan).
- Bibliotecas y paquetes RAG nuevos: `libraries/<library_id>/`.
- Por documento: PDF original con su nombre, carpeta por intento de extracción (la corrida previa queda intacta), `rag/manifest.json`, `hierarchy.json`, `chunks.jsonl`, embeddings, informe JSON/Markdown e índice `rag_index.sqlite3` por biblioteca.
- El SHA-256 completo deduplica el mismo PDF dentro de una biblioteca. Documentos distintos con el mismo nombre reciben IDs distintos por hash.
- Cada chunk contiene texto original/contextualizado, páginas físicas y referencias Docling, encabezados, conteo de tokens, hashes y estado de validación.

La cobertura de exportación mide si el Markdown conserva elementos que Docling detectó. La cobertura/comparación de extracción mide texto visible según PyMuPDF frente a texto que Docling encontró. Ninguna cobertura de exportación certifica que Docling leyó todo el PDF. Páginas con texto PyMuPDF pero sin Docling, avisos de conversión (incluidas celdas de tabla descartadas), problemas de páginas o referencias críticas dejan el documento en revisión. No se infiere paginación impresa sin evidencia verificable.

## MCP

El servidor existente mantiene `saludar`, `listar_documentos`, `leer_documento` y `buscar_documentos` sobre `knowledge/*.txt`; añade `listar_bibliotecas`, `listar_libros`, `buscar_en_biblioteca`, `ver_estructura` y `obtener_fragmento`. La búsqueda combina coincidencias literales y similitud coseno local; si no se puede cargar el modelo, queda disponible la coincidencia literal. Las respuestas incluyen ID del documento/chunk, biblioteca, encabezados, páginas físicas y procedencia Docling.

`listar_libros()` muestra todos los libros publicados. `buscar_en_biblioteca(biblioteca_id, consulta, limite)` busca en todos los libros de una biblioteca; para restringir una búsqueda a un solo libro usa `buscar_en_libro(libro, consulta, limite, biblioteca_id)`. El parámetro `libro` acepta el nombre PDF, el título guardado o el `document_id`; si omites `biblioteca_id`, el nombre debe ser único entre las bibliotecas.

Ejemplo para consultar solo el libro agregado en la biblioteca `Mis libros`:

```text
buscar_en_libro(
  libro="IngenieroDeDatos.pdf",
  consulta="¿Qué responsabilidades tiene un ingeniero de datos?",
  limite=5,
  biblioteca_id="LIB-2b395dd1b834"
)
```

```powershell
.\.venv\Scripts\python.exe server.py
```

FastMCP sirve HTTP en `127.0.0.1:8001`. El catálogo/manifiesto se relee en cada consulta; una publicación desde la aplicación queda visible sin reiniciar el servidor.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q document_processor\tests
```

La integración procesa el PDF de muestra, CDC y arquitectura en directorios temporales. Se verifica auditoría de elementos, páginas y referencias, serialización, deduplicación y upsert. La suite no modifica `document_processor/output/` ni los originales en `Fuentes de conocimiento/`.

## Limitaciones abiertas

- El modelo MiniLM se descarga la primera vez y la inferencia aún se ejecuta en CPU; la cancelación segura de una conversión Docling ya iniciada no está disponible.
- La búsqueda semántica del servidor carga el modelo en cada solicitud; el resultado es local y seguro, pero puede tardar. Si el modelo no está disponible, la búsqueda vuelve a literal.
- Se bloquea un chunk que excede el límite real; el usuario debe reducir el límite configurado y repetir extracción antes de embeddings.
- OCR, imágenes y tablas dependen de los artefactos que Docling conserve. La aplicación reporta las diferencias conocidas y no declara completa una extracción con pérdidas.



