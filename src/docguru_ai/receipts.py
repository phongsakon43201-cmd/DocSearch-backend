"""ส่วนที่ 5: ตรวจใบเสร็จเบิกซ้ำ (ไม่ใช้ RAG)

ผลลัพธ์ status มี 3 แบบ: "duplicate" (ซ้ำแน่นอน) / "ok" (ไม่ซ้ำ) / "human_review" (ให้เจ้าหน้าที่ตรวจ)

  ชั้น 1  EXACT_FILE    ไฟล์เดียวกันทุก byte (SHA-256)                      -> duplicate
  ชั้น 2  pHash         ภาพหน้าตาใกล้กัน -> "แค่ตัวเรียกตรวจชั้น 3" ห้ามตัดสินว่าซ้ำเอง
                        (ใบเสร็จร้านเดียวกันใช้แม่แบบเดียวกัน pHash จึงใกล้กันแม้คนละใบ)
  ชั้น 3  SAME_RECEIPT  เลขผู้เสียภาษี + เลขที่ใบเสร็จ + วันที่ + ยอดเงิน ตรงครบ 4 ช่อง -> duplicate
          HUMAN_REVIEW  ข้อมูลที่อ่านได้ตรงกันแต่อ่านไม่ครบ 4 ช่อง (หรือ pHash ใกล้แต่ชั้น 3 ไม่ครบ) -> human_review
          ข้อมูลช่องใดช่องหนึ่งขัดกัน = คนละใบแน่นอน -> ไม่ถือว่าซ้ำ
"""
from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path

from . import parsing, tables
from .ingest import sha256_of

PHASH_MAX_DISTANCE = 6
KEYS = ("tax_id", "receipt_no", "receipt_date", "amount")
_MARKS = r"[ัิ-ฺ็-๎]"  # สระบน/ล่าง วรรณยุกต์ ที่ OCR มักทำหาย


def _strip(s: str) -> str:
    return re.sub(_MARKS, "", s)


_MONTHS = {_strip(m): i for i, m in enumerate(
    ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน",
     "ตุลาคม", "พฤศจิกายน", "ธันวาคม"], start=1)}
_MONTHS.update({m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)})


def _init(con) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS receipts (
        receipt_id VARCHAR PRIMARY KEY, file_name VARCHAR, sha256 VARCHAR, phash VARCHAR,
        tax_id VARCHAR, receipt_no VARCHAR, amount DOUBLE, submitted_by VARCHAR, created_at TIMESTAMP)""")
    con.execute("ALTER TABLE receipts ADD COLUMN IF NOT EXISTS receipt_date VARCHAR")
    # ตรวจซ้ำแยกตาม tenant (บริษัท A ต้องไม่เห็นใบเสร็จของบริษัท B) — แถวเดิมก่อนมี tenant นับเป็น "default"
    con.execute("ALTER TABLE receipts ADD COLUMN IF NOT EXISTS tenant_id VARCHAR DEFAULT 'default'")


def _q(sql: str, params=None, fetch: bool = True):
    with tables._lock, tables._conn() as con:
        _init(con)
        cur = con.execute(sql, params or [])
        return cur.fetchall() if fetch else None


def _phash(path: Path) -> str | None:
    import imagehash
    from PIL import Image

    try:
        if path.suffix.lower() == ".pdf":
            import pypdfium2 as pdfium
            img = pdfium.PdfDocument(str(path))[0].render(scale=1.5).to_pil()
        else:
            img = Image.open(io.BytesIO(path.read_bytes()))
        return str(imagehash.phash(img.convert("L")))
    except Exception:
        return None


def _date(t: str) -> str | None:
    """'5 ธันวาคม 2569' / '05/12/2026' / '5 Dec 2026' -> '2026-12-05' (ปี พ.ศ. แปลงเป็น ค.ศ.)"""
    day = month = year = None
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*([฀-๿a-zA-Z]{3,12})\.?,?\s*(\d{4})(?!\d)", t):
        name = m.group(2).lower()[:3] if m.group(2).isascii() else m.group(2)
        if name in _MONTHS:
            day, month, year = int(m.group(1)), _MONTHS[name], int(m.group(3))
            break
    if day is None:
        m = re.search(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)", t)
        if m:
            day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not day:
        return None
    year = year - 543 if year > 2400 else year
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def extract_fields(text: str) -> dict:
    """ดึงเลขผู้เสียภาษี เลขที่ใบเสร็จ วันที่ และยอดเงิน จากข้อความ OCR (ไทย/อังกฤษ)
    ลบสระบน/ล่างและวรรณยุกต์ก่อนหาคำนำหน้า เพราะ OCR มักทำหาย (รวมทั้งสิ้น -> รวมทังสิน)"""
    t = _strip(" ".join(text.split()))
    t = re.sub(r"(?<=[฀-๿]) (?=[฀-๿])", "", t)  # OCR เว้นวรรคกลางคำ: "รวม ทั้งสิ้น"
    tax = None
    for m in re.finditer(r"(?<![\d])(\d[\d\- ]{11,17}\d)(?![\d])", t):
        digits = re.sub(r"\D", "", m.group(1))
        if len(digits) == 13:
            tax = digits
            break
    # คำนำหน้าเขียนแบบไม่มีสระบน/วรรณยุกต์ ให้ตรงกับข้อความที่ลบแล้ว (เลขที่ -> เลขท, ทั้งสิ้น -> ทงสน)
    no = re.search(r"(?:เลขท|No\.?|Receipt\s*No\.?|Invoice\s*No\.?|Tax\s*Invoice\s*No\.?)\s*[:#]?\s*"
                   r"([^\s\d]{0,4}[-/]?\d[\w\-/]{2,})", t, re.IGNORECASE)  # คำนำหน้าอาจโดน OCR อ่านเพี้ยน (INV -> /NV)
    amounts = [float(a.replace(",", "")) for a in re.findall(
        r"(?:จานวนเงน|จำนวนเงน|รวมทงสน|รวมเงน|ยอดรวม|ยอดสทธ|Grand\s*Total|Total|Amount)\D{0,25}?"
        r"(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)", t, re.IGNORECASE)]
    return {"tax_id": tax, "receipt_no": no.group(1).upper() if no else None, "receipt_date": _date(t),
            "amount": max(amounts) if amounts else None}


def _norm(key: str, v):
    """ค่าที่ใช้เทียบ: เลขที่ใบเสร็จเทียบเฉพาะตัวเลข (OCR อ่าน INV เป็น /NV ได้)"""
    if v is None:
        return None
    if key == "receipt_no":
        d = re.sub(r"\D", "", v)
        return d if len(d) >= 4 else None
    return v


def compare(a: dict, b: dict) -> str:
    """'match' ครบ 4 ช่องตรงกัน / 'partial' ที่อ่านได้ตรงกันแต่ไม่ครบ / 'conflict' มีช่องขัดกัน / 'none' ไม่มีช่องร่วม"""
    both = [(k, _norm(k, a[k]), _norm(k, b[k])) for k in KEYS]
    shared = [(x, y) for _, x, y in both if x is not None and y is not None]
    if any(x != y for x, y in shared):
        return "conflict"
    if len(shared) == len(KEYS):
        return "match"
    # ต้องมีหลักฐานพอสมควรจึงส่งคนตรวจ: ยอดเงินตรง + (เลขผู้เสียภาษี หรือ เลขที่ใบเสร็จ) ตรง
    keys = {k for k, x, y in both if x is not None and y is not None}
    return "partial" if "amount" in keys and keys & {"tax_id", "receipt_no"} else "none"


def check(path: Path, file_name: str, submitted_by: str, register: bool = True, tenant_id: str = "default") -> dict:
    digest = sha256_of(path)
    ph = _phash(path)
    from .ocr_router import PageInfo

    # ใบเสร็จถ่ายจากมือถือ (อาจเอียง): ห้ามใช้ openthai_text -> router ส่ง typhoon_ocr (GPU) หรือ EasyOCR (CPU)
    fields = extract_fields(parsing.parse(path, f"rcpt_{digest[:8]}", PageInfo(source="receipt_photo")).markdown)
    complete = all(_norm(k, fields[k]) is not None for k in KEYS)

    def result(status: str, reason: str, row=None, signals=None, warning=None) -> dict:
        r = {"status": status, "is_duplicate": {"duplicate": True, "ok": False}.get(status),  # human_review -> null
             "reason": reason, "signals": signals or [], "fields": fields, "warning": warning}
        if row:
            r.update(matched_receipt_id=row["receipt_id"], matched_submitted_by=row["submitted_by"],
                     matched_at=str(row["created_at"]))
        return r

    cols = ["receipt_id", "submitted_by", "created_at", "phash", *KEYS]
    rows = [dict(zip(cols, r)) for r in _q(f"SELECT {', '.join(cols)} FROM receipts WHERE tenant_id = ?", [tenant_id])]

    exact = _q("SELECT receipt_id, submitted_by, created_at FROM receipts WHERE sha256 = ? AND tenant_id = ?",
               [digest, tenant_id])
    if exact:
        return result("duplicate", "EXACT_FILE", dict(zip(["receipt_id", "submitted_by", "created_at"], exact[0])),
                      ["sha256"])

    import imagehash
    review = None
    for row in rows:
        near = bool(ph and row["phash"] and imagehash.hex_to_hash(ph) - imagehash.hex_to_hash(row["phash"])
                    <= PHASH_MAX_DISTANCE)
        verdict = compare(fields, row)
        signals = (["phash_near"] if near else []) + [f"fields_{verdict}"]
        if verdict == "match":
            return result("duplicate", "SAME_RECEIPT", row, signals)
        if verdict == "conflict":
            continue  # คนละใบแน่นอน แม้ภาพจะคล้าย
        if review is None and (verdict == "partial" or near):
            review = (row, signals)

    if review:
        return result("human_review", "HUMAN_REVIEW", review[0], review[1],
                      "ข้อมูลที่อ่านได้ตรงกับใบที่เคยยื่น แต่อ่านไม่ครบ (เลขผู้เสียภาษี/เลขที่/วันที่/ยอดเงิน) ให้เจ้าหน้าที่ตรวจ")

    out = result("ok", "OK", warning=None if complete else
                 "อ่านข้อมูลใบเสร็จไม่ครบ 4 ช่อง ระบบตรวจซ้ำได้ไม่เต็มที่ ควรให้เจ้าหน้าที่ดู")
    if register:
        import uuid
        rid = f"R{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:10]}"  # ไม่ซ้ำแม้ไฟล์เดียวกันยื่นใน tenant อื่นวินาทีเดียวกัน
        _q("INSERT INTO receipts (receipt_id, file_name, sha256, phash, tax_id, receipt_no, amount, submitted_by, "
           "created_at, receipt_date, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
           [rid, file_name, digest, ph, fields["tax_id"], fields["receipt_no"], fields["amount"], submitted_by,
            datetime.now(), fields["receipt_date"], tenant_id], fetch=False)
        out["receipt_id"] = rid
    return out


def list_receipts(tenant_id: str = "default") -> list[dict]:
    cols = ["receipt_id", "file_name", "tax_id", "receipt_no", "receipt_date", "amount", "submitted_by", "created_at"]
    return [dict(zip(cols, r)) for r in _q(f"SELECT {', '.join(cols)} FROM receipts WHERE tenant_id = ? "
                                           "ORDER BY created_at DESC", [tenant_id])]
