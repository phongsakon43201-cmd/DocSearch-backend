"""REST API ของ Engineer 1 — เปิดดูเอกสาร API และลองยิงได้ที่ http://localhost:8080/docs

หมายเหตุสำหรับ Engineer 2: ตอนนี้ "groups" (สิทธิ์) ส่งมากับ request เพื่อทดสอบ
ระบบจริงต้องดึงจาก token ของผู้ใช้ที่ login แล้วเท่านั้น ห้ามเชื่อค่าที่ client ส่งมา
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from . import answer, index, ingest, llm, receipts
from .config import settings

app = FastAPI(title="DocGuru — Engineer 1 Backend", version="0.1.0")


def _groups(raw: str) -> list[str]:
    g = [x.strip() for x in raw.split(",") if x.strip()]
    if not g:
        raise HTTPException(400, "ต้องระบุ groups อย่างน้อย 1 กลุ่ม เช่น all หรือ all,hr")
    return g


def _save_upload(f: UploadFile) -> Path:
    tmp = Path(tempfile.mkdtemp()) / Path(f.filename or "upload.bin").name
    with tmp.open("wb") as out:
        shutil.copyfileobj(f.file, out)
    return tmp


@app.on_event("startup")
def _warmup() -> None:
    index.client()  # เปิด Qdrant ตั้งแต่เริ่ม (โมเดลจะโหลดตอนใช้ครั้งแรก)


@app.get("/health")
def health():
    return {"status": "ok", "ocr_engine": settings.ocr_engine, "llm_url": settings.llm_url,
            "llm_model": settings.llm_model, "llm_available": llm.available(),
            "embed_model": settings.embed_model, "rerank_threshold": settings.rerank_threshold,
            "documents": len(ingest.list_documents())}


@app.post("/documents", status_code=202)
def upload_document(file: UploadFile = File(...), groups: str = Form("all")):
    """อัปโหลดไฟล์เข้าคิวนำเข้า คืน job_id ไว้เช็กสถานะที่ GET /jobs/{job_id}"""
    try:
        job_id = ingest.submit(_save_upload(file), file.filename or "upload.bin", _groups(groups))
    except ValueError as e:
        raise HTTPException(415, str(e))
    return ingest.JOBS[job_id]


@app.get("/jobs/{job_id}")
def job_status(job_id: str):
    if job_id not in ingest.JOBS:
        raise HTTPException(404, "ไม่พบงานนี้")
    return {k: v for k, v in ingest.JOBS[job_id].items() if k != "trace"}


@app.get("/documents")
def documents(groups: str = "all"):
    g = set(_groups(groups))
    return [d for d in ingest.list_documents() if g & set((d["groups"] or "").split(","))]


@app.delete("/documents/{doc_id}")
def delete_document(doc_id: str):
    if not ingest.delete_document(doc_id):
        raise HTTPException(404, "ไม่พบเอกสาร")
    return {"deleted": doc_id}


class AskIn(BaseModel):
    question: str = Field(..., min_length=1, examples=["ลาพักร้อนได้กี่วัน"])
    groups: list[str] = Field(default=["all"], examples=[["all", "hr"]])
    top_k: int = Field(default=5, ge=1, le=20)


@app.post("/ask")
def ask(body: AskIn):
    """ตอบคำถามเป็น A2UI JSON: answer_text, ui_type (text/table/card/echarts), citations, timing_ms"""
    return answer.ask(body.question, body.groups or ["all"], body.top_k)


@app.post("/receipts/check")
def check_receipt(file: UploadFile = File(...), submitted_by: str = Form(...), register: bool = Form(True)):
    """ตรวจว่าใบเสร็จนี้เคยยื่นเบิกแล้วหรือยัง (register=true จะบันทึกไว้ถ้าไม่ซ้ำ)"""
    return receipts.check(_save_upload(file), file.filename or "receipt", submitted_by, register)


@app.get("/receipts")
def list_receipts():
    return receipts.list_receipts()
