"""ส่วนที่ 1–2: แยกท่อตามชนิดไฟล์ + OCR ไทยแบบสลับเอนจินได้

  .docx .pptx                      -> MarkItDown
  .html .htm                       -> MarkItDown or stdlib HTML text extraction
  .txt .md                         -> UTF-8 text
  .pdf                             -> Docling (โครงสร้าง+ตาราง จาก text layer) และหน้าที่ไม่มี text layer
                                     หรือฟอนต์ไทยเสีย -> EasyOCR ทั้งหน้า (ไม่ผ่าน layout ของ Docling ซึ่งทำบรรทัดหาย)
  รูปภาพ                            -> EasyOCR ตรง
                                     หรือ Typhoon OCR ทั้งหน้า เมื่อ DOCGURU_OCR_ENGINE=typhoon
  .xlsx .xls .csv                  -> DuckDB (ถามด้วย SQL) + สรุปหัวตารางไว้ให้ค้นเจอ
  .pst                             -> อีเมล Outlook ผ่าน pypff (หัวเรื่อง ผู้ส่ง วันที่ เนื้อหา ไฟล์แนบ)
"""
from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from . import tables
from .config import settings
from .thai import fix_thai

OFFICE = {".docx", ".pptx", ".html", ".htm", ".txt"}
MARKDOWN = {".md", ".markdown"}  # เป็น Markdown อยู่แล้ว อ่านตรง ไม่ต้องแปลง (คงลำดับหัวข้อเดิม)
TABULAR = {".xlsx", ".xls", ".csv"}
IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SUPPORTED = OFFICE | MARKDOWN | TABULAR | IMAGES | {".pdf", ".pst"}


@dataclass
class Parsed:
    route: str
    markdown: str
    pages: int = 0
    tables: list[str] = field(default_factory=list)  # ชื่อตารางใน DuckDB


class _HTMLTextExtractor(HTMLParser):
    """Extract visible text from HTML when MarkItDown is unavailable."""

    _BLOCK_TAGS = {"address", "article", "br", "div", "footer", "h1", "h2", "h3", "h4",
                   "h5", "h6", "header", "li", "ol", "p", "section", "table", "td", "th", "tr", "ul"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag, _attrs):
        if tag in {"script", "style"}:
            self._hidden_depth += 1
        elif tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self._hidden_depth:
            self._hidden_depth -= 1
        elif tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._hidden_depth:
            self.parts.append(data)

    def text(self) -> str:
        return " ".join("".join(self.parts).split())


def _parse_html(path: Path) -> str:
    try:
        return fix_thai(_md().convert(str(path)).text_content or "")
    except ModuleNotFoundError as error:
        if error.name != "markitdown":
            raise
        extractor = _HTMLTextExtractor()
        extractor.feed(path.read_text(encoding="utf-8-sig", errors="replace"))
        return fix_thai(extractor.text())


_markitdown = None
_docling: dict = {}


def _md():
    global _markitdown
    if _markitdown is None:
        from markitdown import MarkItDown
        _markitdown = MarkItDown()
    return _markitdown


def _docling_converter(engine: str | None = None):
    """engine: easyocr (th+en พร้อมกัน) หรือ rapidocr (PP-OCRv5 รับได้ภาษาเดียว จึงใช้ th ซึ่งอ่านอังกฤษได้ด้วย)"""
    engine = engine or (settings.ocr_engine if settings.ocr_engine in ("easyocr", "rapidocr") else "easyocr")
    if engine not in _docling:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import EasyOcrOptions, PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

        # engine "none" = ใช้ text layer อย่างเดียว (หน้าที่ต้อง OCR จัดการใน parse_pdf ด้วย EasyOCR ตรง)
        opts = PdfPipelineOptions(do_ocr=engine != "none", do_table_structure=True)
        opts.ocr_options = (RapidOcrOptions(lang=["th"], replace_broken_text_layer=True) if engine == "rapidocr"
                            else EasyOcrOptions(lang=["th", "en"], replace_broken_text_layer=True))
        _docling[engine] = DocumentConverter(format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=opts),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts),
        })
    return _docling[engine]


# ---------------------------------------------------------------- OCR ตรง (ไม่ผ่าน layout ของ Docling)
# วัดแล้ว: ภาพไทย 6 ภาพ EasyOCR ตรง CER 2.9% แต่ผ่าน Docling 48.9% เพราะขั้นจัดหน้าทำทั้งบรรทัดหาย
_easy = None


def ocr_image(img) -> str:
    """img: path หรือ PIL image -> ข้อความเรียงบนลงล่าง ซ้ายไปขวา (รวมคำที่อยู่บรรทัดเดียวกัน)"""
    global _easy
    import numpy as np

    if _easy is None:
        import easyocr
        _easy = easyocr.Reader(["th", "en"], gpu=settings.device != "cpu", verbose=False)
    arr = np.array(img.convert("RGB")) if hasattr(img, "convert") else str(img)
    boxes = _easy.readtext(arr, detail=1, paragraph=False)
    items = sorted(((min(p[1] for p in b), (min(p[1] for p in b) + max(p[1] for p in b)) / 2,
                     max(p[1] for p in b) - min(p[1] for p in b), min(p[0] for p in b), t)
                    for b, t, _ in boxes), key=lambda x: (x[1], x[3]))
    lines: list[list] = []
    for top, mid, h, x, t in items:  # อยู่บรรทัดเดียวกันถ้าจุดกึ่งกลางห่างไม่เกินครึ่งความสูงตัวอักษร
        if lines and abs(lines[-1][0] - mid) <= max(h, lines[-1][1]) / 2:
            lines[-1][2].append((x, t))
        else:
            lines.append([mid, h, [(x, t)]])
    return "\n".join(" ".join(t for _, t in sorted(words)) for _, _, words in lines)


def _page_text_ok(text: str) -> bool:
    """หน้า PDF มี text layer ที่ใช้ได้ไหม (ว่าง หรือเป็นอักขระขยะจากฟอนต์ไทยเสีย = ใช้ไม่ได้)"""
    s = "".join(text.split())
    if len(s) < 20:
        return False
    good = sum(ch.isalnum() or "฀" <= ch <= "๿" or ch in ".,:;()-/%&'\"" for ch in s)
    return good / len(s) > 0.85


def parse_pdf(path: Path, page_info=None) -> tuple[str, int, dict]:
    """Docling อ่านโครงสร้างและตารางจาก text layer; หน้าที่ไม่มี text layer หรือฟอนต์เสีย ส่งเข้า OCR Router
    คืน (markdown, จำนวนหน้า, {เลขหน้า: เอนจินที่ใช้})"""
    import pypdfium2 as pdfium

    from . import ocr_router

    pdf = pdfium.PdfDocument(str(path))
    bad = [i + 1 for i, p in enumerate(pdf) if not _page_text_ok(p.get_textpage().get_text_range())]
    doc = _docling_converter("none").convert(path).document if len(bad) < len(pdf) else None
    parts, used = [], {}
    for n in range(1, len(pdf) + 1):
        parts.append(f"<!-- page:{n} -->")  # ให้ index เก็บ page_number ของแต่ละชิ้นได้ (payload ตามสัญญา E2)
        if n in bad:
            r = ocr_router.run(page_info or ocr_router.PageInfo(source="pdf_scan"),
                               pdf[n - 1].render(scale=200 / 72).to_pil())
            used[n] = r.engine
            parts.append(r.text)
        else:
            parts.append(doc.export_to_markdown(page_no=n))
    return "\n\n".join(p for p in parts if p.strip()), len(pdf), used


# ---------------------------------------------------------------- Typhoon OCR
TYPHOON_PROMPT = (
    "Extract all text from this document page in natural reading order. "
    "Return Markdown. Render tables as Markdown tables. Keep Thai text exactly as written."
)


def _page_images(path: Path, dpi: int = 200) -> list[bytes]:
    if path.suffix.lower() in IMAGES:
        return [path.read_bytes()]
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    out = []
    for page in pdf:
        buf = io.BytesIO()
        page.render(scale=dpi / 72).to_pil().save(buf, format="PNG")
        out.append(buf.getvalue())
    return out


def ocr_typhoon(path: Path) -> tuple[str, int]:
    """ส่งทีละหน้าไปที่ Typhoon OCR (OpenAI-compatible vision API บน vLLM)"""
    import httpx

    pages = _page_images(path)
    texts = []
    for img in pages:
        r = httpx.post(
            f"{settings.typhoon_url.rstrip('/')}/chat/completions",
            json={
                "model": settings.typhoon_model,
                "temperature": 0.0,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": TYPHOON_PROMPT},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(img).decode()}},
                ]}],
            },
            timeout=300,
        )
        r.raise_for_status()
        texts.append(r.json()["choices"][0]["message"]["content"].strip())
    return "\n\n".join(texts), len(pages)


# ---------------------------------------------------------------- PST (Outlook)
def parse_pst(path: Path) -> str:
    import pypff

    f = pypff.file()
    f.open(str(path))
    lines: list[str] = []

    def walk(folder, trail: str):
        for i in range(folder.number_of_sub_messages):
            m = folder.get_sub_message(i)
            body = m.plain_text_body or b""
            if isinstance(body, bytes):
                body = body.decode("utf-8", errors="ignore")
            attach = [m.get_attachment(j).name or f"attachment-{j}" for j in range(m.number_of_attachments)]
            lines.append(f"## {m.subject or '(no subject)'}\n\n"
                         f"โฟลเดอร์: {trail} · ผู้ส่ง: {m.sender_name or '-'} · วันที่: {m.delivery_time or '-'}"
                         + (f" · ไฟล์แนบ: {', '.join(attach)}" if attach else "")
                         + f"\n\n{body.strip()}\n")
        for i in range(folder.number_of_sub_folders):
            sub = folder.get_sub_folder(i)
            walk(sub, f"{trail}/{sub.name}")

    walk(f.get_root_folder(), "")
    f.close()
    return "\n".join(lines)


# ---------------------------------------------------------------- Router
def parse(path: Path, doc_id: str, page_info=None) -> Parsed:
    """page_info: ocr_router.PageInfo บอกภาษา/ชนิดหน้า (เช่น source="receipt_photo") ให้ OCR Router เลือกเอนจิน"""
    ext = path.suffix.lower()
    if ext in TABULAR:
        names, summary = tables.load_tabular(path, doc_id)
        return Parsed("duckdb", summary, tables=names)
    if ext in MARKDOWN:
        return Parsed("markdown", path.read_text(encoding="utf-8-sig"))
    if ext == ".txt":
        return Parsed("text", fix_thai(path.read_text(encoding="utf-8-sig", errors="replace")))
    if ext in {".html", ".htm"}:
        return Parsed("html", _parse_html(path))
    if ext in {".docx", ".pptx"}:
        return Parsed("markitdown", fix_thai(_md().convert(str(path)).text_content or ""))
    if ext == ".pst":
        return Parsed("pypff", parse_pst(path))
    if ext == ".pdf" or ext in IMAGES:
        if settings.ocr_engine == "typhoon":
            text, pages = ocr_typhoon(path)
            return Parsed("typhoon_ocr", fix_thai(text), pages=pages)
        from . import ocr_router

        if ext in IMAGES:
            r = ocr_router.run(page_info or ocr_router.PageInfo(source="image"), path)
            return Parsed(r.engine, fix_thai(r.text), pages=1)
        md, pages, used = parse_pdf(path, page_info)
        engines = sorted(set(used.values()))
        route = "docling" + (f"+{'+'.join(engines)}(p{','.join(map(str, used))})" if used else "")
        return Parsed(route, fix_thai(md), pages=pages)
    raise ValueError(f"ยังไม่รองรับไฟล์ {ext}")
