"""เรียก Local LLM ผ่าน OpenAI-compatible API (vLLM / Ollama) — เปลี่ยนโมเดลได้แค่แก้ config"""
from __future__ import annotations

import json
import re
import time

import httpx

from .config import settings

_last_check = (0.0, False)


def available() -> bool:
    """เช็กว่ามี LLM เปิดอยู่ไหม (จำผลไว้ 30 วินาที)"""
    global _last_check
    if time.time() - _last_check[0] < 30:
        return _last_check[1]
    try:
        ok = httpx.get(f"{settings.llm_url.rstrip('/')}/models", timeout=2,
                       headers={"Authorization": f"Bearer {settings.llm_api_key}"}).status_code == 200
    except httpx.HTTPError:
        ok = False
    _last_check = (time.time(), ok)
    return ok


def chat_json(system: str, user: str, max_tokens: int = 1500) -> tuple[dict, dict]:
    """ให้ LLM ตอบเป็น JSON object คืน (object, usage)"""
    qwen3 = "qwen3" in settings.llm_model.lower()
    body = {
        "model": settings.llm_model,
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        # /no_think ปิดโหมดคิดยาวของ Qwen3 (ใส่เฉพาะ Qwen3 เพราะโมเดลอื่น/Cloud API ไม่รู้จัก)
        "messages": [{"role": "system", "content": system + ("\n/no_think" if qwen3 else "")},
                     {"role": "user", "content": user}],
    }
    if ":11434" in settings.llm_url:  # Ollama: ปิดการคิดตรง ๆ ไม่งั้นใช้ token หมดก่อนตอบ (ได้ content ว่าง)
        body["reasoning_effort"] = "none"
    if qwen3 and "vllm" in settings.llm_url.lower():
        body["chat_template_kwargs"] = {"enable_thinking": False}
    r = httpx.post(f"{settings.llm_url.rstrip('/')}/chat/completions",
                   headers={"Authorization": f"Bearer {settings.llm_api_key}"}, json=body, timeout=settings.llm_timeout)
    r.raise_for_status()
    body = r.json()
    text = body["choices"][0]["message"]["content"] or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError(f"LLM ไม่ได้ตอบเป็น JSON: {text[:200]}")
    return json.loads(m.group(0)), body.get("usage", {})
