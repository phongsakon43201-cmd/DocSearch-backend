"""OCR Router 3 ทาง + กฎป้องกันการส่งงานผิดประเภท (ตามข้อจำกัดของแต่ละโมเดล)"""
import pytest

from docguru_ai import ocr_router as R

CPU_ONLY = {"openthai_text": True, "easyocr": True, "openthai_markdown": False, "typhoon_ocr": False,
            "paddleocr_vl": False}
WITH_GPU = {k: True for k in CPU_ONLY}


def chain(avail=CPU_ONLY, **page):
    return R.plan(R.PageInfo(**page), available=avail)


# ---------------------------------------------------------------- track a: ไทยพิมพ์บน CPU
def test_thai_printed_scan_goes_to_openthai_text_on_cpu():
    assert chain(lang="th", source="pdf_scan")[0] == "openthai_text"


def test_openthai_text_runs_without_dewarp_and_one_thread():
    assert R.OPENTHAI_TEXT_OPTIONS == {"threads": 1, "pre": {"dewarp": False}}


@pytest.mark.parametrize("page", [
    dict(lang="th", source="pdf_scan", needs_structure=True),   # ตารางที่ต้องได้ Markdown/HTML
    dict(lang="th", source="pdf_scan", handwriting=True),       # ลายมือทั้งหน้า
    dict(lang="th", source="receipt_photo"),                    # ใบเสร็จถ่ายเอียง
    dict(lang="ja", source="pdf_scan"),                         # ภาษาญี่ปุ่น
    dict(lang="multi", source="pdf_scan"),                      # หลายภาษา
])
def test_guardrails_never_send_these_to_openthai_text(page):
    for avail in (CPU_ONLY, WITH_GPU):
        assert "openthai_text" not in chain(avail, **page)


# ---------------------------------------------------------------- track b: ตาราง merge / รูปจาก LINE (GPU)
def test_thai_table_and_line_photo_prefer_openthai_markdown_on_gpu():
    assert chain(WITH_GPU, lang="th", source="pdf_scan", needs_structure=True)[0] == "openthai_markdown"
    assert chain(WITH_GPU, lang="th", source="line_photo")[0] == "openthai_markdown"


# ---------------------------------------------------------------- track c: อังกฤษ/สูตร/ลายมือ/ใบเสร็จ (GPU) + EasyOCR สำรอง
def test_receipt_photo_uses_easyocr_on_cpu_today():
    assert chain(lang="th", source="receipt_photo") == ["easyocr"]
    assert chain(WITH_GPU, lang="th", source="receipt_photo")[0] == "typhoon_ocr"


@pytest.mark.parametrize("page", [dict(lang="en", source="pdf_scan"), dict(lang="th", source="pdf_scan", math=True),
                                  dict(lang="th", source="pdf_scan", handwriting=True)])
def test_english_math_handwriting_prefer_typhoon_on_gpu(page):
    assert chain(WITH_GPU, **page)[0] == "typhoon_ocr"


# ---------------------------------------------------------------- track d: ญี่ปุ่น/หลายภาษา (GPU)
def test_japanese_goes_to_paddleocr_vl():
    assert chain(WITH_GPU, lang="ja", source="pdf_scan")[0] == "paddleocr_vl"


def test_japanese_on_cpu_has_no_engine():
    with pytest.raises(R.NoEngineAvailable):
        R.run(R.PageInfo(lang="ja", source="pdf_scan"), image=None, available=CPU_ONLY)


# ---------------------------------------------------------------- fallback
def test_generation_error_falls_back_to_next_engine(monkeypatch):
    def boom(image):
        raise R.GenerationError("hit max_tokens (finish_reason=length)")

    monkeypatch.setitem(R.ENGINES, "openthai_markdown", boom)
    monkeypatch.setitem(R.ENGINES, "typhoon_ocr", lambda image: "ข้อความจาก typhoon")
    out = R.run(R.PageInfo(lang="th", source="line_photo"), image=object(), available=WITH_GPU)
    assert out.text == "ข้อความจาก typhoon" and out.engine == "typhoon_ocr"
    assert out.attempts[0][0] == "openthai_markdown" and "GenerationError" in out.attempts[0][1]


def test_unavailable_gpu_engine_is_skipped_not_called(monkeypatch):
    called = []
    monkeypatch.setitem(R.ENGINES, "openthai_text", lambda image: called.append(1) or "ok")
    out = R.run(R.PageInfo(lang="th", source="pdf_scan"), image=object(), available=CPU_ONLY)
    assert out.engine == "openthai_text" and called == [1]


