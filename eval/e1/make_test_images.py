"""สร้างภาพทดสอบด้วย Edge (วาดภาษาไทยถูกต้อง เฉลยจึงตรงกับภาพ 100%)

  eval/ocr/<id>.png + <id>.txt    ชุดวัด CER ของ OCR (ไทย / อังกฤษ / ผสม)
  eval/receipts/*.png|jpg         ชุดทดสอบตรวจใบเสร็จซ้ำ 3 ชั้น
ข้อมูลทั้งหมดเป็นข้อมูลสมมติ
"""
import html
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
ROOT = Path(__file__).resolve().parent


def render(lines: list[str], out: Path, font: str = "Tahoma", size: int = 26, width: int = 1100,
           style: str = "") -> None:
    body = "".join(f"<p>{html.escape(l)}</p>" for l in lines)
    page = (f"<html><head><meta charset='utf-8'><style>body{{margin:40px;background:#fff;color:#111;"
            f"font:{size}px '{font}';{style}}}p{{margin:0 0 .6em}}</style></head><body>{body}</body></html>")
    height = 80 + len(lines) * int(size * 1.9)
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "p.html"
        src.write_text(page, encoding="utf-8")
        subprocess.run([EDGE, "--headless", "--disable-gpu", "--hide-scrollbars", f"--window-size={width},{height}",
                        f"--screenshot={out}", src.as_uri()], check=True, capture_output=True, timeout=60)


OCR_SET = {
    "th_policy": ["ระเบียบการเบิกค่าเดินทางภายในประเทศ", "พนักงานต้องยื่นคำขอเบิกภายใน 30 วันนับจากวันเดินทางกลับ",
                  "ค่าที่พักเบิกได้ไม่เกินคืนละ 2,500 บาท และต้องแนบใบเสร็จตัวจริงทุกครั้ง"],
    "th_receipt": ["ใบเสร็จรับเงิน / ใบกำกับภาษี", "เลขที่ RC-2569-0042 วันที่ 10 ธันวาคม 2569",
                   "ได้รับเงินจาก บริษัท ตัวอย่างการค้า จำกัด", "จำนวนเงินรวมทั้งสิ้น 535,000.00 บาท"],
    "th_hr": ["ประกาศฝ่ายทรัพยากรบุคคล", "พนักงานประจำมีสิทธิ์ลาพักร้อนปีละ 12 วันทำการ",
              "การลาป่วยเกิน 3 วันติดต่อกันต้องแนบใบรับรองแพทย์"],
    "th_small": ["ข้อมูลส่วนบุคคลของพนักงานถือเป็นความลับ ห้ามเปิดเผยต่อบุคคลภายนอก",
                 "ผู้ฝ่าฝืนจะถูกพิจารณาโทษทางวินัยตามระเบียบของบริษัท"],
    "en_policy": ["Travel and Expense Policy", "Claims must be submitted within 30 days after the trip ends.",
                  "Hotel limit for international trips is 180 USD per night."],
    "mixed": ["แบบฟอร์ม FM-FIN-012-A ใช้สำหรับเบิกค่าใช้จ่าย (Expense Claim)",
              "ติดต่อ Finance helpdesk ต่อ 4120 หรืออีเมล finance@example.com"],
}

RECEIPT_A = ["ร้านเครื่องเขียนตัวอย่าง", "เลขประจำตัวผู้เสียภาษี 0105551234567", "ใบเสร็จรับเงิน เลขที่ INV-2569-0101",
             "วันที่ 5 ธันวาคม 2569", "รวมทั้งสิ้น 12,500.00 บาท"]
RECEIPT_B = ["ร้านอาหารตัวอย่าง", "เลขประจำตัวผู้เสียภาษี 0105559876543", "ใบเสร็จรับเงิน เลขที่ INV-2569-0777",
             "วันที่ 8 ธันวาคม 2569", "รวมทั้งสิ้น 1,250.00 บาท"]


def main() -> None:
    ocr = ROOT / "ocr"
    ocr.mkdir(exist_ok=True)
    for name, lines in OCR_SET.items():
        render(lines, ocr / f"{name}.png", size=18 if name == "th_small" else 26)
        (ocr / f"{name}.txt").write_text("\n".join(lines), encoding="utf-8")

    rc = ROOT / "receipts"
    rc.mkdir(exist_ok=True)
    render(RECEIPT_A, rc / "1_receipt_A.png", width=800)
    # ภาพเดิมแต่ย่อขนาดและบันทึกเป็น JPEG (เหมือนส่งต่อทาง LINE) -> ควรจับได้ชั้นที่ 2
    img = Image.open(rc / "1_receipt_A.png").convert("RGB")
    img.resize((640, int(img.height * 640 / img.width))).save(rc / "2_receipt_A_resaved.jpg", quality=70)
    # ใบเสร็จเดิมแต่พิมพ์/ถ่ายใหม่หน้าตาต่างไป (ฟอนต์ ขนาด สี) -> ภาพไม่ซ้ำ ต้องจับจากเลขที่+ยอดเงิน (ชั้นที่ 3)
    render(["*** สำเนา ***"] + RECEIPT_A[::-1], rc / "3_receipt_A_retyped.png", font="Leelawadee UI", size=30, width=900,
           style="background:#f3efe2;letter-spacing:1px")
    render(RECEIPT_B, rc / "4_receipt_B.png", width=800)
    # ร้านเดียวกับ A (แม่แบบเดียวกัน pHash ใกล้) แต่คนละใบ -> ต้องไม่ถือว่าซ้ำ
    render(RECEIPT_A[:2] + ["ใบเสร็จรับเงิน เลขที่ INV-2569-0102", "วันที่ 6 ธันวาคม 2569", "รวมทั้งสิ้น 3,200.00 บาท"],
           rc / "5_receipt_A_shop_next.png", width=800)
    # ใบเดียวกับ A แต่เลขที่ใบเสร็จเลือน (อ่านไม่ได้) -> ข้อมูลไม่ครบ ต้องส่งคนตรวจ
    render(RECEIPT_A[:2] + ["ใบเสร็จรับเงิน"] + RECEIPT_A[3:], rc / "6_receipt_A_no_number.png", width=800)
    print("สร้างภาพทดสอบแล้ว:", ocr, rc)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
