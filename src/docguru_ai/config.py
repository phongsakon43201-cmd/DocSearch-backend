"""ค่าตั้งทั้งหมดของระบบ อ่านจาก environment variable หรือไฟล์ .env (ดู .env.example)"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_prefix="DOCGURU_", extra="ignore")

    data_dir: Path = ROOT / "data"

    # --- Qdrant: ใส่ URL เพื่อใช้ Qdrant server (Docker qdrant/qdrant:v1.19.2) ให้หลายโปรแกรมใช้พร้อมกันได้
    #     เว้นว่าง = โหมดไฟล์ในเครื่อง (เปิดได้ทีละโปรแกรม)
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    tenant_id: str = "default"  # payload tenant_id ตามสัญญา E2 (ระบบจริง E2 ส่ง tenant ของผู้ใช้มา)

    # --- OCR: "easyocr" / "rapidocr" (ในเครื่อง, CPU ได้) หรือ "typhoon" (Typhoon OCR ผ่าน vLLM/OpenAI-compatible API)
    ocr_engine: str = "easyocr"
    typhoon_url: str = "http://localhost:8002/v1"
    typhoon_model: str = "scb10x/typhoon-ocr1.5-2b"
    # OCR Router (ocr_router.py): CPU = openthai_text / easyocr, GPU = endpoint OpenAI-compatible ด้านล่าง
    openthai_dir: Path = ROOT / "models" / "OpenThai2.2-OCR-Text"
    openthai_md_url: str = ""   # เช่น http://dgx-spark:8005/v1 (iapp OpenThai2.2-OCR-Markdown, GPU environment แยก)
    # Set only after the selected OCR model's commercial license is confirmed.
    openthai_md_model: str = ""
    paddle_url: str = ""        # เช่น http://dgx-spark:8003/v1 (PaddleOCR-VL)
    paddle_model: str = "PaddlePaddle/PaddleOCR-VL"

    # --- Embedding / Reranker (รันในเครื่องผ่าน FlagEmbedding)
    embed_model: str = "BAAI/bge-m3"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    device: str = "cpu"  # "cuda" บนเครื่องที่มี GPU / DGX Spark
    rerank_threshold: float = 0.30  # ต่ำกว่านี้ตอบ "ไม่พบข้อมูลในเอกสาร"
    chunk_chars: int = 1200
    chunk_overlap: int = 120

    # --- Local LLM (OpenAI-compatible: vLLM / Ollama). ไม่มี LLM ก็ยังตอบแบบยกข้อความจากเอกสารได้
    llm_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_api_key: str = "local"
    llm_timeout: float = 120.0

    @property
    def qdrant_path(self) -> Path:
        return self.data_dir / "qdrant"

    @property
    def duckdb_path(self) -> Path:
        return self.data_dir / "docguru.duckdb"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def parsed_dir(self) -> Path:
        return self.data_dir / "parsed"


settings = Settings()
for _d in (settings.data_dir, settings.files_dir, settings.parsed_dir):
    _d.mkdir(parents=True, exist_ok=True)
