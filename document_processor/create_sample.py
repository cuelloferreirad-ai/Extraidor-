from pathlib import Path
import fitz


def create_sample(destination: Path | None = None) -> Path:
    destination = destination or Path(__file__).resolve().parent / "sample_data" / "prueba_documental.pdf"
    destination.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 60), "NÉBULA UMBRAL · DOCUMENTO DE PRUEBA", fontsize=18, fontname="helv")
    page.insert_text((72, 105), "Capítulo 1. Procesamiento documental", fontsize=15, fontname="helv")
    page.insert_text((72, 135), "1.1 Objetivo", fontsize=12, fontname="helv")
    page.insert_textbox(fitz.Rect(72, 155, 520, 235), "Este documento de prueba comprueba la extracción local de texto estructurado. Docling identifica encabezados, párrafos y referencias de página para su inspección.", fontsize=11, fontname="helv", lineheight=1.35)
    page.insert_text((72, 265), "Elementos del flujo", fontsize=12, fontname="helv")
    page.insert_textbox(fitz.Rect(82, 285, 510, 350), "• Seleccionar un PDF\n• Extraer su estructura y contenido\n• Crear fragmentos con contexto", fontsize=11, fontname="helv", lineheight=1.35)
    page.insert_text((72, 390), "Tabla 1. Métricas ilustrativas", fontsize=11, fontname="helv")
    page.draw_rect(fitz.Rect(72, 410, 500, 480), color=(0.2,0.35,0.5), width=0.7)
    page.draw_line((72, 433), (500, 433), color=(0.2,0.35,0.5)); page.draw_line((72, 456), (500, 456), color=(0.2,0.35,0.5)); page.draw_line((280,410),(280,480),color=(0.2,0.35,0.5))
    for y, left, right in [(426,"Métrica","Valor"),(449,"Páginas","1"),(472,"Origen","PDF local")]:
        page.insert_text((80,y), left, fontsize=9); page.insert_text((290,y), right, fontsize=9)
    page = doc.new_page()
    page.insert_text((72, 60), "Capítulo 2. Validación", fontsize=15, fontname="helv")
    page.insert_text((72, 92), "2.1 Referencias", fontsize=12, fontname="helv")
    page.insert_textbox(fitz.Rect(72, 115, 520, 230), "La concordancia de extracción compara los resultados de Docling y PyMuPDF. Una similitud elevada indica acuerdo entre extractores y no demuestra exactitud absoluta. Cada fragmento debe apuntar al documento y a páginas de origen existentes.", fontsize=11, fontname="helv", lineheight=1.35)
    doc.set_metadata({"title":"Documento de prueba Nébula Umbral", "author":"Nébula Umbral"})
    doc.save(destination); doc.close()
    return destination


if __name__ == "__main__": print(create_sample())
