"""Interfaz de escritorio para inspeccionar extracciones Docling."""
from __future__ import annotations

import queue
import os
import subprocess
import sys
import threading
import time
from tkinter import simpledialog
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

if __package__ in (None, ""):
    # Permite el modo solicitado: python app.py desde la carpeta del proyecto.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from document_processor import config
    from document_processor.processor import process_pdf
    from document_processor.library_pipeline import LibraryStore, STAGES
else:
    from . import config
    from .processor import process_pdf
    from .library_pipeline import LibraryStore, STAGES


class DocumentProcessorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Nébula Umbral · Procesador documental")
        root.geometry("1180x780")
        root.minsize(900, 620)
        self.path: Path | None = None
        self.data: dict | None = None
        self.events: queue.Queue = queue.Queue()
        self.store = LibraryStore()
        self.started = 0.0
        self._style()
        self._header()
        self._tabs()
        self._setup_library_tab()
        self.root.after(100, self._poll)

    def _style(self):
        style = ttk.Style()
        try: style.theme_use("vista")
        except tk.TclError: style.theme_use("clam")
        style.configure("Title.TLabel", font=("Segoe UI", 17, "bold"), foreground="#16324F")
        style.configure("Sub.TLabel", font=("Segoe UI", 9), foreground="#62748A")
        style.configure("Treeview", rowheight=25)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def _header(self):
        header = ttk.Frame(self.root, padding=(18, 14)); header.pack(fill="x")
        left = ttk.Frame(header); left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="Nébula Umbral", style="Title.TLabel").pack(anchor="w")
        ttk.Label(left, text="Procesador documental local · Docling + HybridChunker", style="Sub.TLabel").pack(anchor="w", pady=(3, 0))
        ttk.Label(left, text="Límite de tokens:", style="Sub.TLabel").pack(side="left", pady=(8, 0))
        self.max_tokens_var = tk.StringVar(value=str(config.MAX_CHUNK_TOKENS))
        ttk.Spinbox(left, from_=100, to=2000, increment=50, width=7, textvariable=self.max_tokens_var).pack(side="left", padx=6, pady=(8, 0))
        actions = ttk.Frame(header); actions.pack(side="right")
        ttk.Button(actions, text="Seleccionar PDF", command=self.select_pdf).pack(side="left", padx=4)
        self.process_button = ttk.Button(actions, text="Procesar documento", command=self.process, state="disabled")
        self.process_button.pack(side="left", padx=4)
        ttk.Button(actions, text="Abrir resultados", command=self.open_results).pack(side="left", padx=4)
        self.file_label = ttk.Label(self.root, text="Ningún PDF seleccionado", padding=(20, 2), style="Sub.TLabel")
        self.file_label.pack(anchor="w")
        shortcuts = ttk.Frame(self.root, padding=(18, 2)); shortcuts.pack(fill="x")
        self.quick_buttons = {}
        for label, key in (("PDF original", "original_pdf"), ("Markdown completo", "document_md"),
                           ("Markdown chunks", "chunks_md"), ("Reporte", "quality_md"), ("Carpeta", "root")):
            button = ttk.Button(shortcuts, text=label, command=lambda k=key: self.open_artifact(k), state="disabled")
            button.pack(side="left", padx=(0, 6)); self.quick_buttons[key] = button
        bar = ttk.Frame(self.root, padding=(18, 6)); bar.pack(fill="x")
        self.progress = ttk.Progressbar(bar, maximum=100); self.progress.pack(side="left", fill="x", expand=True)
        self.status = ttk.Label(bar, text="Listo", width=40, anchor="e"); self.status.pack(side="right", padx=(12, 0))

    def _tabs(self):
        self.notebook = ttk.Notebook(self.root); self.notebook.pack(fill="both", expand=True, padx=16, pady=8)
        self.summary_tab = ttk.Frame(self.notebook, padding=14); self.notebook.add(self.summary_tab, text="Resumen")
        self.structure_tab = ttk.Frame(self.notebook, padding=10); self.notebook.add(self.structure_tab, text="Estructura documental")
        self.text_tab = ttk.Frame(self.notebook, padding=10); self.notebook.add(self.text_tab, text="Texto extraído")
        self.chunks_tab = ttk.Frame(self.notebook, padding=10); self.notebook.add(self.chunks_tab, text="Chunks")
        self.validation_tab = ttk.Frame(self.notebook, padding=12); self.notebook.add(self.validation_tab, text="Validación")
        self.files_tab = ttk.Frame(self.notebook, padding=10); self.notebook.add(self.files_tab, text="Archivos generados")
        self._setup_tree(self.structure_tab)
        self._setup_text(self.text_tab)
        self._setup_chunks(self.chunks_tab)
        self._setup_files(self.files_tab)
        self._placeholder(self.summary_tab, "Selecciona un PDF y pulsa Procesar documento.")
        self._placeholder(self.validation_tab, "Los indicadores aparecerán al terminar el procesamiento.")

    def _setup_library_tab(self):
        self.library_tab = ttk.Frame(self.notebook, padding=10); self.notebook.add(self.library_tab, text="Bibliotecas y pipeline")
        top=ttk.Frame(self.library_tab); top.pack(fill="x",pady=(0,8))
        ttk.Button(top,text="Crear biblioteca",command=self.create_library).pack(side="left",padx=3)
        ttk.Button(top,text="Renombrar",command=self.rename_library).pack(side="left",padx=3)
        ttk.Button(top,text="Agregar PDF(s)",command=self.add_library_pdfs).pack(side="left",padx=3)
        ttk.Label(top,text="Biblioteca:").pack(side="left",padx=(12,3))
        self.library_var=tk.StringVar(); self.library_combo=ttk.Combobox(top,textvariable=self.library_var,state="readonly",width=32); self.library_combo.pack(side="left"); self.library_combo.bind("<<ComboboxSelected>>",lambda _e:self.refresh_library())
        pane=ttk.Panedwindow(self.library_tab,orient="horizontal"); pane.pack(fill="both",expand=True)
        left=ttk.Frame(pane); right=ttk.Frame(pane); pane.add(left,weight=2); pane.add(right,weight=3)
        self.library_tree=ttk.Treeview(left,columns=("hash","status","stage"),show="tree headings")
        self.library_tree.heading("#0",text="Documento"); self.library_tree.heading("hash",text="SHA-256"); self.library_tree.heading("status",text="Estado"); self.library_tree.heading("stage",text="Última etapa")
        for c,w in (("hash",100),("status",100),("stage",100)): self.library_tree.column(c,width=w,stretch=False)
        self.library_tree.pack(fill="both",expand=True); self.library_tree.bind("<<TreeviewSelect>>",lambda _e:self.show_library_doc())
        self.stage_buttons={}; self.stage_bars={}; self.stage_status={}; actions=ttk.Frame(right); actions.pack(fill="x",pady=(0,8))
        for stage,label in zip(STAGES,("1. Extraer y validar","2. Generar embeddings","3. Exportar al índice RAG","4. Publicar/sincronizar con MCP")):
            row=ttk.Frame(actions); row.pack(fill="x",pady=2)
            b=ttk.Button(row,text=label,command=lambda s=stage:self.run_stage(s),width=34); b.pack(side="left",padx=3); self.stage_buttons[stage]=b
            bar=ttk.Progressbar(row,maximum=100,length=130); bar.pack(side="left",fill="x",expand=True,padx=5); self.stage_bars[stage]=bar
            status=ttk.Label(row,text="not_started",width=20,anchor="w"); status.pack(side="left"); self.stage_status[stage]=status
        self.publish_warning_var=tk.BooleanVar(value=False); ttk.Checkbutton(right,text="Acepto publicar este documento con advertencias de revisión",variable=self.publish_warning_var).pack(anchor="w",pady=(0,6))
        self.stage_text=self._text_widget(right)
        self._reload_library_choices()

    def _reload_library_choices(self):
        self.libs=self.store.libraries(); self.library_labels=[f"{x['name']}  [{x['library_id']}]" for x in self.libs]; self.library_combo["values"]=self.library_labels
        if self.libs and self.library_var.get() not in self.library_labels: self.library_var.set(self.library_labels[0])
        self.refresh_library()

    def _selected_library(self):
        i=self.library_combo.current(); return self.libs[i] if 0<=i<len(self.libs) else None

    def create_library(self):
        name=simpledialog.askstring("Crear biblioteca","Nombre de la biblioteca:",parent=self.root)
        if name:
            try: self.store.create_library(name); self._reload_library_choices()
            except Exception as e: messagebox.showerror("Biblioteca",str(e))

    def rename_library(self):
        lib=self._selected_library()
        if not lib: return
        name=simpledialog.askstring("Renombrar biblioteca","Nuevo nombre:",initialvalue=lib["name"],parent=self.root)
        if name:
            try: self.store.rename_library(lib["library_id"],name); self._reload_library_choices()
            except Exception as e: messagebox.showerror("Biblioteca",str(e))

    def add_library_pdfs(self):
        lib=self._selected_library()
        if not lib: messagebox.showinfo("Biblioteca","Crea o selecciona una biblioteca primero."); return
        files=filedialog.askopenfilenames(title="Agregar PDF(s) a la biblioteca",filetypes=[("PDF","*.pdf")])
        try:
            for f in files: self.store.add_pdf(lib["library_id"],Path(f))
            self.refresh_library()
        except Exception as e: messagebox.showerror("Agregar PDF",str(e))

    def refresh_library(self):
        if not hasattr(self,"library_tree"): return
        for iid in self.library_tree.get_children(): self.library_tree.delete(iid)
        lib=self._selected_library()
        if not lib: return
        lib=next((x for x in self.store.libraries() if x["library_id"]==lib["library_id"]),lib)
        self.libs=self.store.libraries()
        self.lib_docs={}
        for d in lib.get("documents",[]):
            self.lib_docs[d["document_id"]]=d
            self.library_tree.insert("","end",iid=d["document_id"],text=d["document_name"],values=(d["sha256"][:16]+"…",d.get("status"),d.get("last_completed_stage") or "—"))

    def show_library_doc(self):
        sel=self.library_tree.selection()
        if not sel:return
        d=self.lib_docs.get(sel[0],{}); self._set_text(self.stage_text, __import__("json").dumps({"document":d,"stages":d.get("stages",{})},ensure_ascii=False,indent=2))
        for stage,record in d.get("stages",{}).items():
            if stage in self.stage_status:
                self.stage_status[stage].configure(text=record.get("status","not_started"))
                self.stage_bars[stage].configure(mode="determinate",value=100 if record.get("status") in ("completed","needs_review") else 0)
        states={s:d.get("stages",{}).get(s,{}).get("status","not_started") for s in STAGES}
        ready={"extract":True,"embed":states["extract"] in ("completed","needs_review"),"index":states["embed"]=="completed","publish":states["index"]=="completed"}
        for stage,button in self.stage_buttons.items(): button.configure(state="normal" if ready[stage] and states[stage]!="in_progress" else "disabled")

    def run_stage(self,stage):
        lib=self._selected_library(); sel=self.library_tree.selection()
        if not lib or not sel: messagebox.showinfo("Pipeline","Selecciona una biblioteca y un documento."); return
        did=sel[0]; allow=self.publish_warning_var.get(); buttons=self.stage_buttons
        for b in buttons.values(): b.configure(state="disabled")
        start=time.perf_counter(); self.status.configure(text=f"{stage}: iniciando"); self.stage_status[stage].configure(text="in_progress"); self.stage_bars[stage].configure(mode="indeterminate"); self.stage_bars[stage].start(12)
        def worker():
            try:
                result=self.store.stage(lib["library_id"],did,stage,progress=lambda msg,pct:self.events.put(("stage_progress",stage,msg,pct)),allow_warnings=allow)
                self.events.put(("stage_done",stage,result,time.perf_counter()-start))
            except Exception as e:self.events.put(("stage_error",stage,did,str(e),time.perf_counter()-start))
        threading.Thread(target=worker,daemon=True,name=f"library-{stage}").start()

    def _setup_tree(self, parent):
        pane = ttk.Panedwindow(parent, orient="horizontal"); pane.pack(fill="both", expand=True)
        self.structure_tree = ttk.Treeview(pane, columns=("type", "page"), show="tree headings")
        self.structure_tree.heading("#0", text="Documento / elemento"); self.structure_tree.heading("type", text="Tipo"); self.structure_tree.heading("page", text="Página")
        right = ttk.Frame(pane); self.structure_detail = self._text_widget(right)
        pane.add(self.structure_tree, weight=2); pane.add(right, weight=3)
        self.structure_tree.bind("<<TreeviewSelect>>", self._show_element)

    def _setup_text(self, parent):
        toolbar = ttk.Frame(parent); toolbar.pack(fill="x", pady=(0, 6))
        ttk.Label(toolbar, text="Buscar:").pack(side="left")
        self.search_var = tk.StringVar(); entry = ttk.Entry(toolbar, textvariable=self.search_var, width=34); entry.pack(side="left", padx=6)
        ttk.Button(toolbar, text="Buscar", command=self.search_text).pack(side="left")
        self.page_choice = tk.StringVar(value="Todas las páginas")
        self.page_combo = ttk.Combobox(toolbar, textvariable=self.page_choice, state="readonly", width=20, values=["Todas las páginas"])
        self.page_combo.pack(side="left", padx=12); self.page_combo.bind("<<ComboboxSelected>>", self.show_page)
        ttk.Button(toolbar, text="Copiar", command=lambda: self.copy_text(self.extracted_text)).pack(side="right")
        self.extracted_text = self._text_widget(parent)

    def _setup_chunks(self, parent):
        toolbar = ttk.Frame(parent); toolbar.pack(fill="x", pady=(0, 6))
        ttk.Label(toolbar, text="Filtrar:").pack(side="left")
        self.chunk_filter = tk.StringVar(); ttk.Entry(toolbar, textvariable=self.chunk_filter, width=35).pack(side="left", padx=6)
        ttk.Button(toolbar, text="Aplicar", command=self.filter_chunks).pack(side="left")
        pane = ttk.Panedwindow(parent, orient="horizontal"); pane.pack(fill="both", expand=True)
        cols = ("head", "pages", "tokens", "chars", "validation")
        self.chunk_tree = ttk.Treeview(pane, columns=cols, show="headings")
        for col, label, width in zip(cols, ("Capítulo / encabezado", "Páginas", "Tokens", "Caracteres", "Estado"), (230, 75, 65, 75, 90)):
            self.chunk_tree.heading(col, text=label); self.chunk_tree.column(col, width=width, stretch=col == "head")
        right = ttk.Frame(pane); self.chunk_detail = self._text_widget(right)
        pane.add(self.chunk_tree, weight=2); pane.add(right, weight=3)
        self.chunk_tree.bind("<<TreeviewSelect>>", self._show_chunk)

    def _setup_files(self, parent):
        self.file_tree = ttk.Treeview(parent, columns=("size",), show="headings")
        self.file_tree.heading("#0", text="Archivo"); self.file_tree["show"] = "tree headings"
        self.file_tree.heading("#0", text="Archivo"); self.file_tree.heading("size", text="Tamaño")
        self.file_tree.pack(fill="both", expand=True)
        self.file_tree.bind("<Double-1>", self.open_selected_file)
        ttk.Label(parent, text="Doble clic para abrir un archivo.", style="Sub.TLabel").pack(anchor="w", pady=6)

    def _text_widget(self, parent):
        frame = ttk.Frame(parent); frame.pack(fill="both", expand=True)
        widget = tk.Text(frame, wrap="word", font=("Segoe UI", 10), padx=10, pady=8, undo=False)
        scroll = ttk.Scrollbar(frame, command=widget.yview); widget.configure(yscrollcommand=scroll.set)
        widget.pack(side="left", fill="both", expand=True); scroll.pack(side="right", fill="y")
        widget.configure(state="disabled")
        return widget

    def _placeholder(self, parent, text):
        ttk.Label(parent, text=text, style="Sub.TLabel").pack(anchor="w")

    def select_pdf(self):
        selected = filedialog.askopenfilename(title="Seleccionar documento PDF", filetypes=[("Documentos PDF", "*.pdf")])
        if not selected: return
        self.path = Path(selected)
        try:
            import pymupdf as fitz
            with fitz.open(self.path) as pdf: pages = pdf.page_count
        except Exception: pages = "?"
        size = self.path.stat().st_size / 1024 / 1024
        self.file_label.configure(text=f"{self.path.name}   ·   {size:.2f} MB   ·   {pages} páginas")
        self.process_button.configure(state="normal")

    def process(self):
        if not self.path: return
        self.process_button.configure(state="disabled"); self.started = time.perf_counter()
        self.status.configure(text="Iniciando…"); self.progress.configure(value=0)
        path = self.path
        try: max_tokens = int(self.max_tokens_var.get())
        except ValueError:
            messagebox.showerror("Configuración inválida", "El límite de tokens debe ser un número entero.")
            self.process_button.configure(state="normal"); return
        def worker():
            try:
                result = process_pdf(path, lambda state, pct: self.events.put(("progress", state, pct)), max_tokens=max_tokens)
                self.events.put(("done", result))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=worker, daemon=True, name="document-processing").start()

    def _poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress": self.status.configure(text=event[1]); self.progress.configure(value=event[2])
                elif event[0] == "done": self.data = event[1]; self._populate(); self.process_button.configure(state="normal"); self.status.configure(text=f"Terminado · {self.data['metadata']['processing_seconds']} s")
                elif event[0] == "error": self.process_button.configure(state="normal"); self.status.configure(text="Error"); messagebox.showerror("Error de procesamiento", event[1])
                elif event[0] == "stage_progress":
                    _,stage,msg,pct=event; self.status.configure(text=f"{stage}: {msg}")
                    self.stage_status[stage].configure(text=msg)
                    if stage=="embed": self.stage_bars[stage].stop(); self.stage_bars[stage].configure(mode="determinate",maximum=100,value=pct)
                elif event[0] == "stage_done":
                    _,stage,result,elapsed=event; self.stage_bars[stage].stop(); self.stage_bars[stage].configure(mode="determinate",value=100 if result["status"] in ("completed","needs_review") else 0); self.stage_status[stage].configure(text=f"{result['status']} · {elapsed:.1f}s")
                    for b in self.stage_buttons.values(): b.configure(state="normal")
                    self.refresh_library(); self.library_tree.selection_set(result["document"]["document_id"]); self.show_library_doc()
                    self.status.configure(text=f"Etapa {stage}: {result['status']} · {elapsed:.1f} s")
                    self._set_text(self.stage_text,__import__("json").dumps({"etapa":stage,"estado":result["status"],"tiempo_segundos":round(elapsed,2),"resultado":result["result"],"registro":result["document"]["stages"]},ensure_ascii=False,indent=2))
                    messagebox.showinfo("Etapa terminada",f"{stage}: {result['status']}\nTiempo: {elapsed:.1f} s\n\nLa etapa siguiente no se ejecutó.")
                elif event[0] == "stage_error":
                    _,stage,did,error,elapsed=event; self.stage_bars[stage].stop(); self.stage_bars[stage].configure(mode="determinate",value=0); self.stage_status[stage].configure(text=f"failed · {elapsed:.1f}s")
                    for b in self.stage_buttons.values(): b.configure(state="normal")
                    self.refresh_library(); self.library_tree.selection_set(did); self.show_library_doc(); self.status.configure(text=f"Etapa {stage}: falló · {elapsed:.1f} s"); messagebox.showerror("Etapa fallida",error)
        except queue.Empty: pass
        if self.root.winfo_exists(): self.root.after(100, self._poll)

    def _set_text(self, widget, text):
        widget.configure(state="normal"); widget.delete("1.0", "end"); widget.insert("1.0", text); widget.configure(state="disabled")

    def _populate(self):
        d = self.data; m = d["metadata"]
        for key, button in self.quick_buttons.items(): button.configure(state="normal")
        for child in self.summary_tab.winfo_children(): child.destroy()
        score = d["quality"]["document_quality_score"]
        ttk.Label(self.summary_tab, text=f"{score:.1f}% · {d['quality']['classification']}" if score is not None else "Evaluación incompleta", style="Title.TLabel").pack(anchor="w", pady=(2, 14))
        values = [("Documento", m["document_name"]), ("Autor", m["author"] or "No disponible"), ("Páginas", m["pages"]),
                  ("Capítulos identificados", m["element_counts"]["chapters"]), ("Secciones identificadas", m["element_counts"]["sections"]),
                  ("Párrafos", m["element_counts"]["paragraphs"]), ("Tablas", m["element_counts"]["tables"]),
                  ("Imágenes detectadas", m["element_counts"]["images"]), ("Chunks", m["chunk_count"]),
                  ("Tokens (estimados por tokenizer)", m["token_count"]), ("Tiempo", f"{m['processing_seconds']} s"), ("SHA-256", m["sha256"])]
        grid = ttk.Frame(self.summary_tab); grid.pack(fill="x")
        for i, (label, value) in enumerate(values):
            card = ttk.LabelFrame(grid, text=label, padding=10); card.grid(row=i//3, column=i%3, sticky="nsew", padx=5, pady=5)
            ttk.Label(card, text=str(value), wraplength=300).pack(anchor="w")
        for c in range(3): grid.columnconfigure(c, weight=1)
        self._populate_structure()
        self._set_text(self.extracted_text, d["markdown"])
        self.page_combo["values"] = ["Todas las páginas"] + [f"Página {p.page}" for p in d["pages"]]
        self._populate_chunks(d["chunks"])
        self._populate_validation()
        for iid in self.file_tree.get_children(): self.file_tree.delete(iid)
        for filename in d["files"]:
            p = Path(filename); relative = p.relative_to(d["output_dir"])
            self.file_tree.insert("", "end", iid=filename, text=str(relative), values=(f"{p.stat().st_size/1024:.1f} KB",))

    def _populate_structure(self):
        tree = self.structure_tree
        for iid in tree.get_children(): tree.delete(iid)
        root_id = tree.insert("", "end", text=self.data["metadata"]["document_name"], values=("document", ""), open=True)
        parents = [root_id]
        items = self.data["elements"]
        for i, item in enumerate(items):
            typ = item["type"]
            ref = item["references"]
            page = ", ".join(str(x["page"]) for x in ref)
            is_heading = typ in ("section_header", "title")
            if is_heading:
                iid = tree.insert(root_id, "end", text=(item["text"] or typ)[:100], values=(typ, page), open=False)
                parents = [root_id, iid]
            else:
                parent = parents[-1] if len(parents) > 1 else root_id
                tree.insert(parent, "end", text=(item["text"] or typ)[:85].replace("\n", " "), values=(typ, page), tags=(str(i),))
        self.element_by_id = {str(i): el for i, el in enumerate(items)}

    def _show_element(self, _event):
        sel = self.structure_tree.selection()
        if not sel: return
        item = self.structure_tree.item(sel[0]); tags = item.get("tags", [])
        if tags:
            el = self.element_by_id.get(tags[0], {})
            refs = el.get("references", [])
            self._set_text(self.structure_detail, f"Tipo: {el.get('type')}\nID: {el.get('id')}\nPáginas: {', '.join(str(r['page']) for r in refs)}\n\n{el.get('text','')}")
        else: self._set_text(self.structure_detail, f"{item['text']}\nTipo: {item['values'][0]}\nPágina: {item['values'][1]}")

    def show_page(self, _event=None):
        choice = self.page_choice.get()
        if choice == "Todas las páginas": self._set_text(self.extracted_text, self.data["markdown"]); return
        num = int(choice.split()[-1]); p = self.data["pages"][num-1]
        self._set_text(self.extracted_text, f"Página original {num}\n\n{p.docling_text or '[Sin texto extraído por Docling]'}")

    def search_text(self):
        query = self.search_var.get().strip()
        if not query: return
        widget = self.extracted_text; widget.tag_remove("hit", "1.0", "end"); widget.tag_configure("hit", background="#FFE08A")
        pos = "1.0"; count = 0
        while True:
            pos = widget.search(query, pos, stopindex="end", nocase=True)
            if not pos: break
            end = f"{pos}+{len(query)}c"; widget.tag_add("hit", pos, end); pos = end; count += 1
        widget.configure(state="normal"); widget.see("1.0"); widget.configure(state="disabled")
        self.status.configure(text=f"{count} coincidencias")

    def _populate_chunks(self, chunks):
        for iid in self.chunk_tree.get_children(): self.chunk_tree.delete(iid)
        self.chunk_by_id = {}
        for c in chunks:
            head = " › ".join(c.headings) or "(sin encabezado identificado)"
            iid = self.chunk_tree.insert("", "end", iid=c.chunk_id, values=(head, ", ".join(map(str,c.pages)), c.token_count, c.character_count, c.validation_status))
            self.chunk_by_id[iid] = c

    def filter_chunks(self):
        query = self.chunk_filter.get().casefold()
        chunks = [c for c in self.data["chunks"] if query in (c.chunk_id + " " + " ".join(c.headings) + " " + c.original_text).casefold()]
        self._populate_chunks(chunks)

    def _show_chunk(self, _event):
        sel = self.chunk_tree.selection()
        if not sel: return
        c = self.chunk_by_id.get(sel[0]);
        if c:
            import json
            self._set_text(self.chunk_detail, f"ID: {c.chunk_id}\nCapítulo / encabezados: {' › '.join(c.headings) or 'No identificados'}\nSección: {c.section}\nPáginas: {c.pages}\nTokens: {c.token_count} · caracteres: {c.character_count}\nValidación: {c.validation_status}\nHash: {c.content_hash}\n\nTEXTO ORIGINAL\n{c.original_text}\n\nTEXTO CONTEXTUALIZADO\n{c.contextualized_text}\n\nMETADATOS Y REFERENCIAS\n{json.dumps(c.metadata, ensure_ascii=False, indent=2)}")

    def _populate_validation(self):
        for child in self.validation_tab.winfo_children(): child.destroy()
        q = self.data["quality"]
        score = q["document_quality_score"]
        ttk.Label(self.validation_tab, text=f"Document Quality Score: {score:.2f}% · {q['classification']}" if score is not None else "Document Quality Score: evaluación incompleta", style="Title.TLabel").pack(anchor="w", pady=(0, 10))
        for metric in q["metrics"]:
            score_text = "No disponible" if metric["score"] is None else f"{metric['score']:.2f}%"
            frame = ttk.LabelFrame(self.validation_tab, text=f"{metric['name']}  ·  peso {metric['weight']:.0%}  ·  {score_text}", padding=8); frame.pack(fill="x", pady=3)
            ttk.Label(frame, text=metric["details"], wraplength=1000).pack(anchor="w")
            for warning in metric["warnings"]: ttk.Label(frame, text="⚠ " + warning, foreground="#A44B18", wraplength=1000).pack(anchor="w")
        if q["problematic_pages"]:
            ttk.Label(self.validation_tab, text=f"Páginas que requieren revisión: {', '.join(str(p['page']) for p in q['problematic_pages'])}", foreground="#A44B18").pack(anchor="w", pady=6)
        ttk.Label(self.validation_tab, text="Esta puntuación evalúa la calidad técnica del procesamiento. No representa exactitud absoluta.", style="Sub.TLabel", wraplength=1000).pack(anchor="w", pady=8)

    def open_results(self):
        target = self.data["output_dir"] if self.data else config.OUTPUT_DIR
        if sys.platform == "win32": subprocess.Popen(["explorer", str(target)])
        elif sys.platform == "darwin": subprocess.Popen(["open", str(target)])
        else: subprocess.Popen(["xdg-open", str(target)])

    def open_selected_file(self, _event):
        sel = self.file_tree.selection()
        if sel:
            self._open_path(Path(sel[0]))

    def _open_path(self, path: Path):
        if sys.platform == "win32": os.startfile(str(path))
        elif sys.platform == "darwin": subprocess.Popen(["open", str(path)])
        else: subprocess.Popen(["xdg-open", str(path)])

    def open_artifact(self, key: str):
        if not self.data: return
        paths = self.data["paths"]
        target = paths[key]
        self._open_path(target if key == "root" else target)

    def copy_text(self, widget):
        self.root.clipboard_clear(); self.root.clipboard_append(widget.get("1.0", "end-1c"))


def main():
    root = tk.Tk(); DocumentProcessorApp(root); root.mainloop()


if __name__ == "__main__": main()
