# WF-003 Research Report: การจัดสรรโมเดล Local LLM และ Embedding บน NVIDIA DGX Spark

รายงานผลการสืบค้นสำหรับ Ticket **WF-003** เพื่อเลือกโมเดล Local LLM (สำหรับ PageIndex) และ Embedding Serving Stack (`BGE-M3` + `Qwen3-Embedding`) บนสเปก **NVIDIA DGX Spark** (Grace Blackwell GB10, **128 GB Unified Memory**, **Memory Bandwidth 273 GB/s**, รองรับ FP4)

## 1. ข้อค้นพบสำคัญเรื่องคอขวด Memory Bandwidth (273 GB/s)

จากผล Benchmark จริงบนเครื่อง [NVIDIA DGX Spark (GPUwerk, Nov 2026)](https://gpuwerk.com/docs/benchmarks/) และ [การวิเคราะห์ Memory Bandwidth](https://www.google.com/search?q=https%3A%2F%2Fwww.betterclaw.io%2Fblog%2Fdgx-spark-memory-bandwidth-ai-agents) พบความแตกต่างชัดเจนระหว่างโมเดลแบบ **Dense ขนาดใหญ่** กับ **Sparse MoE (Mixture of Experts)**:

| โมเดล (Local LLM) | รูปแบบ / Engine | Active Params | Decode (c=1) | Load (c=8) | ความเหมาะสมกับ PageIndex (SLA ≤ 5s) | 
| ----- | ----- | ----- | ----- | ----- | ----- | 
| **Qwen3-30B-A3B** (MoE) | 4-bit / vLLM | \~3B (\~1.7 GB active) | **77.1 tok/s** | **313.4 agg tok/s** | **แนะนำสูงสุด** — เร็วพอสำหรับ Multi-step Tree Search | 
| **Qwen3-Coder 30B-A3B** (MoE) | AWQ 4-bit / vLLM | \~3B | **80.9 tok/s** | **35.2 tok/s/req** | เหมาะมากกับงาน JSON/Structured Tree Parsing | 
| **Gemma-4-26B-A4B** (MoE) | NVFP4 / vLLM | \~4B | **54.9 tok/s** | **303.6 agg tok/s** | ตัวเลือกรองที่ดี (TTFT 94 ms) | 
| **Llama 3.3 70B** (Dense) | AWQ 4-bit / vLLM | 70B (\~37 GB active) | 6.0 tok/s | 5.2 tok/s/req | **ไม่แนะนำ** — ช้าเกินเกณฑ์ 5 วินาทีเมื่อรันหลาย Step | 

**ข้อสรุปสำหรับ PageIndex (E8):** ห้ามใช้โมเดล Dense ขนาด 49B–70B บน DGX Spark เพราะคอขวด 273 GB/s จะทำให้ความเร็วตกเหลือ \~6 tok/s ให้เลือกใช้ **Sparse MoE 4-bit/NVFP4 อย่าง `Qwen3-30B-A3B`** ผ่าน `vLLM` ซึ่งอ่านน้ำหนักเพียง \~1.7 GB ต่อ Token ทำให้ได้ความเร็ว \~77–80 tok/s และยังคงเกิน 35 tok/s/req เมื่อมีผู้ใช้พร้อมกัน 8–10 คน

## 2. งบประมาณหน่วยความจำรวมบน 128 GB Unified Memory

เมื่อรันทั้ง Stack พร้อมกันแบบ Air-gapped บนเครื่องเดียว สามารถจัดสรร Memory Budget ได้อย่างปลอดภัยโดยเหลือพื้นที่สำรอง (Headroom) มากกว่า 60 GB:

| Component | โมเดล / Config ที่แนะนำ | Memory ประมาณการ | หมายเหตุ | 
| ----- | ----- | ----- | ----- | 
| **Local LLM (PageIndex)** | `Qwen3-30B-A3B` (4-bit / NVFP4 + KV Cache) | \~24–28 GB | รันผ่าน `vLLM` (OpenAI-compatible API พอร์ต `8000`) | 
| **Embedding Model (E1–E6)** | `BAAI/bge-m3` (568M, FP16) | \~2.5 GB | รองรับ Dense + Sparse ภาษาไทย | 
| **Embedding Model (E7)** | `Qwen/Qwen3-Embedding-4B` (FP16) หรือ `0.6B` | \~8.5 GB (4B) / \~1.5 GB (0.6B) | รองรับ MRL 32–2560d (4B) / 32–1024d (0.6B) | 
| **Document Parsing** | `Docling Serve` (RapidOCR PP-OCRv5 + VLM) | \~4–8 GB | เปิด `DOCLING_SERVE_FREE_VRAM_ON_IDLE` หรือใช้ตามรอบ Parse | 
| **Vector DB (Qdrant)** | Qdrant v1.18+ (TurboQuant / Scalar in RAM) | \~2–4 GB | เก็บ Original Float32 ไว้บน NVMe Disk (`on_disk=True`) | 
| **RAGFlow + OS + Buffers** | RAGFlow Stack + Linux OS | \~12–16 GB | รันใน Docker แยก Network เดียวกัน | 
| **รวมทั้งหมด** | **Full Phase 1 Stack พร้อมกัน** | **\~53–67 GB / 128 GB** | **ปลอดภัย ไม่เกิด OOM (เหลือ Headroom >60 GB)** | 

## 3. แนวทางตั้งค่า Qwen3-Embedding และ MRL 512d

จากเอกสารทางการของ [Qwen3-Embedding](https://huggingface.co/Qwen/Qwen3-Embedding-8B) และ [Qwen3-Embedding-0.6B](https://www.google.com/search?q=https%3A%2F%2Fwww.developersdigest.tech%2Fmodels%2Fembeddings%2Fqwen3-embedding-0-6b) มี 3 จุดที่ทีมต้องตั้งค่าให้ถูกก่อนเริ่ม `WF-005`:

1. **ต้องใส่ Task Instruction ฝั่ง Query เสมอ:** การไม่ใส่ Instruction นำหน้า Query (เช่น `"Instruct: Given a Thai query, retrieve relevant passages that answer the query\nQuery: ..."`) ทำให้คะแนน Retrieval ตกลง **1%–5%** (ฝั่ง Document ไม่ต้องใส่ Instruction)

2. **MRL Truncation (512d):** ตัด Vector เอาเฉพาะ 512 มิติแรกแล้วทำ **L2 Normalization** ซ้ำก่อนยิงเข้า Qdrant Cosine Collection

3. **เวอร์ชัน Library:** หากใช้ `sentence-transformers` หรือ `transformers` ต้องใช้ `transformers >= 4.51.0` เพื่อป้องกัน `KeyError: 'qwen3'` หรือรันผ่าน `vLLM` / Text Embeddings Inference (TEI) แยก Container

## 4. มติที่แนะนำสำหรับ WF-003

* **Local LLM สำหรับ PageIndex (E8):** `Qwen3-30B-A3B` (4-bit / NVFP4) บน `vLLM`

* **Embedding สำหรับ E1–E6:** `BAAI/bge-m3`

* **Embedding สำหรับ E7:** `Qwen/Qwen3-Embedding-4B` (ตัด MRL 512d + ใส่ Query Instruction) สำหรับ DGX Spark และเทียบกับ `Qwen/Qwen3-Embedding-0.6B` หากต้องการโหมดเบา