"""ภาษาไทย: เก็บกวาดข้อความจาก PDF และตัดคำด้วย PyThaiNLP"""
import re

MARKS = "ัิ-ฺ็-๎"  # สระบน/ล่าง วรรณยุกต์


def fix_thai(text: str) -> str:
    """'บริ ษั ท' -> 'บริษัท' และลบบรรทัดที่มีแต่วรรณยุกต์ลอย"""
    text = re.sub(rf"(?m)^[ \t]*[{MARKS}][{MARKS} \t]*\n?", "", text)
    text = re.sub(rf"([{MARKS}])[ ]+(?=[ก-๎])", r"\1", text)
    text = re.sub(rf"[ ]+([{MARKS}])", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def tokenize(text: str) -> list[str]:
    """ตัดคำไทย (newmm) ภาษาอังกฤษ/ตัวเลขแยกตามช่องว่าง ใช้กับคำค้นแบบ keyword"""
    from pythainlp.tokenize import word_tokenize

    return [t.strip().lower() for t in word_tokenize(text, engine="newmm", keep_whitespace=False) if t.strip()]
