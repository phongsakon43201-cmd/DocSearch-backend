"""OCR Router 3 ทาง (+ทางญี่ปุ่น) พร้อมกฎป้องกันการส่งงานผิดประเภทตามข้อจำกัดของแต่ละโมเดล

  a) openthai_text      ไทย/อังกฤษ "ตัวพิมพ์" บน CPU (iapp OpenThai2.2-OCR-Text v2.2.1, Apache-2.0)
                        วัดแล้ว: ไทย CER 0.54% 2.5 วิ/หน้า (EasyOCR 3.27% 57.5 วิ/หน้า) บนเครื่อง E1
                        ห้ามใช้กับ: ตารางที่ต้องได้โครงสร้าง Markdown/HTML, ลายมือทั้งหน้า, ใบเสร็จถ่ายเอียง,
                        ภาษาญี่ปุ่น/หลายภาษา (โมเดลรองรับไทย+อังกฤษตัวพิมพ์เท่านั้น ไม่ทำตาราง)
  b) openthai_markdown  ตารางไทยที่มี merged cells และรูปเอกสารจาก LINE (GPU, DGX Spark)
                        iapp OpenThai2.2-OCR-Markdown (nemotron_parse + DFlash2) ต้องรันใน environment GPU แยก
                        ตัดคำตอบเพราะชน max_tokens -> GenerationError -> ใช้เอนจินถัดไป
  c) typhoon_ocr        อังกฤษเป็นหลัก, สูตรคณิตศาสตร์, ลายมือ, ใบเสร็จถ่ายเอียง (GPU)
                        ระหว่างยังไม่มี GPU: ใบเสร็จใช้ EasyOCR (ผ่านเทสต์ใบเสร็จซ้ำ 7/7)
  d) paddleocr_vl       ญี่ปุ่นและหลายภาษา (GPU, PaddleOCR-VL 0.9B, Apache-2.0)

plan() คืนลำดับเอนจินที่ลองได้ (ตัวหลักก่อน แล้วตัวสำรอง) เฉพาะตัวที่เปิดใช้งานได้จริง
run() ลองทีละตัว ถ้าตัวไหนพัง (รวม GenerationError) ใช้ตัวถัดไป และบันทึกทุกครั้งที่ลอง
"""
from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass, field

from .config import settings

OPENTHAI_TEXT_OPTIONS = {"threads": 1, "pre": {"dewarp": False}}  # ~450 MB RAM/worker; dewarp ใช้กับรูปหน้ากระดาษโค้งเท่านั้น


class GenerationError(RuntimeError):
    """VLM ตอบไม่จบเพราะชน max_tokens (finish_reason = length) ผลถูกตัด ใช้ไม่ได้"""


class NoEngineAvailable(RuntimeError):
    pass


@dataclass
class PageInfo:
    lang: str = "th"                 # th | en | ja | multi
    source: str = "pdf_scan"         # pdf_scan | image | receipt_photo | line_photo
    needs_structure: bool = False    # ตารางที่ต้องได้ Markdown/HTML (merged cells)
    handwriting: bool = False
    math: bool = False


@dataclass
class OcrResult:
    text: str
    engine: str
    attempts: list = field(default_factory=list)  # [(engine, error)] ของตัวที่ลองแล้วพัง
    seconds: float = 0.0


def _openthai_text_allowed(p: PageInfo) -> bool:
    return (p.lang in ("th", "en") and not p.needs_structure and not p.handwriting
            and p.source not in ("receipt_photo",))


def plan(page: PageInfo, available: dict | None = None) -> list[str]:
    avail = available if available is not None else availability()
    if page.lang in ("ja", "multi"):
        order = ["paddleocr_vl", "typhoon_ocr"]
    elif page.source == "receipt_photo":
        order = ["typhoon_ocr", "easyocr"]
    elif page.needs_structure or page.source == "line_photo":
        order = ["openthai_markdown", "typhoon_ocr", "openthai_text", "easyocr"]
    elif page.handwriting or page.math or page.lang == "en":
        order = ["typhoon_ocr", "openthai_text", "easyocr"]
    else:  # ไทยตัวพิมพ์
        order = ["openthai_text", "easyocr"]
    return [e for e in order if avail.get(e) and (e != "openthai_text" or _openthai_text_allowed(page))]


def run(page: PageInfo, image, available: dict | None = None) -> OcrResult:
    engines = plan(page, available)
    if not engines:
        raise NoEngineAvailable(f"ไม่มีเอนจิน OCR ที่ใช้ได้สำหรับ {page} (ต้องใช้ GPU: paddleocr_vl / typhoon_ocr)")
    attempts = []
    for name in engines:
        t0 = time.perf_counter()
        try:
            text = ENGINES[name](image)
            return OcrResult(text, name, attempts, time.perf_counter() - t0)
        except Exception as e:  # GenerationError, endpoint ล่ม ฯลฯ -> ตัวถัดไป
            attempts.append((name, f"{type(e).__name__}: {str(e)[:200]}"))
    raise NoEngineAvailable(f"ทุกเอนจินล้มเหลว: {attempts}")


# ---------------------------------------------------------------- ความพร้อมของเอนจิน
_avail_cache: tuple[float, dict] = (0.0, {})


def _url_up(url: str) -> bool:
    if not url:
        return False
    import httpx
    try:
        return httpx.get(f"{url.rstrip('/')}/models", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def availability() -> dict:
    global _avail_cache
    if time.time() - _avail_cache[0] < 60:
        return _avail_cache[1]
    a = {"openthai_text": (settings.openthai_dir / "det.onnx").exists(), "easyocr": True,
         "openthai_markdown": _url_up(settings.openthai_md_url), "typhoon_ocr": _url_up(settings.typhoon_url),
         "paddleocr_vl": _url_up(settings.paddle_url)}
    _avail_cache = (time.time(), a)
    return a


# ---------------------------------------------------------------- adapters
def _pil(image):
    from PIL import Image
    if isinstance(image, (str, bytes)) or hasattr(image, "__fspath__"):
        return Image.open(image).convert("RGB")
    return image.convert("RGB")


_openthai = None


def _openthai_text(image) -> str:
    global _openthai
    if _openthai is None:
        import sys
        sys.path.insert(0, str(settings.openthai_dir))
        from runtime.line_engine import LineOCR  # โค้ดที่มากับโมเดล (อ่านตรวจแล้ว ไม่มีเรียกเครือข่าย)
        _openthai = LineOCR(str(settings.openthai_dir), **OPENTHAI_TEXT_OPTIONS)
    return _openthai.read(_pil(image))["text"]


def _easyocr(image) -> str:
    from .parsing import ocr_image
    return ocr_image(_pil(image))


def _vlm(url: str, model: str, prompt: str, image, max_tokens: int = 4096) -> str:
    """OpenAI-compatible vision API (vLLM) ใช้กับ typhoon / paddleocr_vl / openthai_markdown"""
    import httpx
    buf = io.BytesIO()
    _pil(image).save(buf, format="PNG")
    r = httpx.post(f"{url.rstrip('/')}/chat/completions", timeout=300, json={
        "model": model, "temperature": 0.0, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}}]}]})
    r.raise_for_status()
    choice = r.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise GenerationError(f"{model} ชน max_tokens={max_tokens} ผลถูกตัด")
    return choice["message"]["content"].strip()


def _openthai_markdown(image) -> str:
    # สตับ: OpenThai2.2-OCR-Markdown (nemotron_parse, DocumentParser orient=True, dewarp=True) รันใน environment GPU แยก
    # แล้วเปิดเป็น OpenAI-compatible endpoint ที่ DOCGURU_OPENTHAI_MD_URL
    return _vlm(settings.openthai_md_url, settings.openthai_md_model, "Convert this document page to Markdown.", image)


def _typhoon(image) -> str:
    return _vlm(settings.typhoon_url, settings.typhoon_model,
                "Extract all text from this document page in natural reading order. Return Markdown. "
                "Render tables as Markdown tables. Keep Thai text exactly as written.", image)


def _paddle(image) -> str:
    return _vlm(settings.paddle_url, settings.paddle_model, "OCR:", image)


ENGINES = {"openthai_text": _openthai_text, "easyocr": _easyocr, "openthai_markdown": _openthai_markdown,
           "typhoon_ocr": _typhoon, "paddleocr_vl": _paddle}
