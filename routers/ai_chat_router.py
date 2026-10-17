from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import urllib.request
import json
from typing import List

router = APIRouter(prefix="/api/chat", tags=["AI Chat"])

# Zincir: services/ai/llm_gateway.llm_chat (Claude anahtar havuzu -> Gemini Pro/Flash). Anahtarlar yalnız .env.

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: List[ChatMessage]

@router.post("/")
async def chat_with_llm(req: ChatRequest):
    """
    Ana Trade Botu üzerinden LLM zincirine (Claude -> Gemini) sorgu atılmasını sağlayan endpoint.
    Frontend'den veya diğer servislerden bu uç noktaya mesaj geçmişi gönderilerek AI yanıtı alınabilir.
    """
    try:
        import asyncio
        from services.ai.llm_gateway import llm_chat
        formatted_messages = [{"role": m.role, "content": m.content} for m in req.messages]
        if not any(m["role"] == "system" for m in formatted_messages):
            formatted_messages.insert(0, {"role": "system", "content": "Uzman bir yazılım mimarı ve trade botu geliştiricisisin."})
        reply = await asyncio.to_thread(llm_chat, formatted_messages, 2000)   # kanıt kartı kuralı geçitte eklenir
        return {"reply": reply}

    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=f"LLM zinciri yanıt vermedi: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
