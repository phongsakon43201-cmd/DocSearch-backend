"""เทียบ OCR บน CPU: Docling + EasyOCR (th,en) กับ Docling + RapidOCR (PP-OCRv5, th)
วัด CER / WER เทียบเฉลยใน eval/ocr/*.txt (ภาพสร้างจาก make_test_images.py)
ผล: eval/results/ocr_compare.md

  python eval/ocr_compare.py
"""
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8")

from rapidfuzz.distance import Levenshtein  # noqa: E402

from docguru_ai.parsing import _docling_converter, ocr_image  # noqa: E402
from docguru_ai.thai import fix_thai, tokenize  # noqa: E402


def norm(t: str) -> str:
    t = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)", " ", t)
    t = t.replace("|", " ")
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*|(\*\*|__|\*|`)", "", t)
    t = re.sub(r"(?m)^\s*-{3,}\s*$", "", t)
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", t)).strip()


def cer_wer(pred: str, ref: str) -> tuple[float, float]:
    p, r = norm(pred), norm(ref)
    cer = Levenshtein.distance(p, r) / max(1, len(r))
    pw, rw = tokenize(p), tokenize(r)
    return cer, Levenshtein.distance(pw, rw) / max(1, len(rw))


ENGINES = ("docling+easyocr", "docling+rapidocr", "easyocr_direct")  # easyocr_direct = ที่ระบบใช้จริง


def run(engine: str, f: Path) -> str:
    if engine == "easyocr_direct":
        return ocr_image(f)
    return _docling_converter(engine.split("+")[1]).convert(f).document.export_to_markdown()


def main() -> None:
    files = sorted((ROOT / "eval" / "e1" / "ocr").glob("*.png"))
    rows, outputs = [], {}
    for engine in ENGINES:
        run(engine, files[0])  # โหลดโมเดลก่อนจับเวลา
        for f in files:
            t0 = time.perf_counter()
            text = fix_thai(run(engine, f))
            sec = time.perf_counter() - t0
            cer, wer = cer_wer(text, f.with_suffix(".txt").read_text(encoding="utf-8"))
            lang = "en" if f.stem.startswith("en") else ("mixed" if f.stem == "mixed" else "th")
            rows.append((engine, f.stem, lang, cer, wer, sec))
            outputs[(engine, f.stem)] = norm(text)
            print(f"{engine:<9} {f.stem:<11} CER {cer:6.1%}  WER {wer:6.1%}  {sec:5.1f}s")

    lines = ["# เทียบ OCR บน CPU (ภาพทดสอบสังเคราะห์ 6 ภาพ, เฉลยตรง 100%)", "",
             "| Engine | ภาษา | CER เฉลี่ย | ความแม่นตัวอักษร | WER เฉลี่ย | วินาที/ภาพ |", "|---|---|---:|---:|---:|---:|"]
    for engine in ENGINES:
        for lang in ("th", "en", "mixed"):
            g = [r for r in rows if r[0] == engine and r[2] == lang]
            if g:
                c = statistics.mean(r[3] for r in g)
                lines.append(f"| {engine} | {lang} ({len(g)}) | {c:.1%} | {max(0, 1 - c):.1%} | "
                             f"{statistics.mean(r[4] for r in g):.1%} | {statistics.mean(r[5] for r in g):.1f} |")
    lines += ["", "## ข้อความที่อ่านได้", ""]
    for f in files:
        lines.append(f"**{f.stem}** — เฉลย: {norm(f.with_suffix('.txt').read_text(encoding='utf-8'))}")
        for engine in ENGINES:
            lines.append(f"- {engine}: {outputs[(engine, f.stem)]}")
        lines.append("")
    out = ROOT / "eval" / "e1" / "results"
    out.mkdir(exist_ok=True)
    (out / "ocr_compare.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))


if __name__ == "__main__":
    main()

