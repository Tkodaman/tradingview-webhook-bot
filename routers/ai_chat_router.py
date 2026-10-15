from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import urllib.request
import json
from typing import List

router = APIRouter(prefix="/api/chat", tags=["AI Chat"])

# astra_chat.py'den alınan Token House API konfigürasyonu
# Kimlik bilgisi ve adres: services/ai/llm_gateway.py (.env: ASTRA_API_KEY, OPENAI_API_BASE)

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: List[ChatMessage]

@router.post("/")
async def chat_with_astra(req: ChatRequest):
    """
    Ana Trade Botu üzerinden GPT-5.6-Sol (Astra) modeline sorgu atılmasını sağlayan endpoint.
    Frontend'den veya diğer servislerden bu uç noktaya mesaj geçmişi gönderilerek AI yanıtı alınabilir.
    """
    try:
        import asyncio
        from services.ai.llm_gateway import astra_chat
        formatted_messages = [{"role": m.role, "content": m.content} for m in req.messages]
        if not any(m["role"] == "system" for m in formatted_messages):
            formatted_messages.insert(0, {"role": "system", "content": "Uzman bir yazılım mimarı ve trade botu geliştiricisisin."})
        reply = await asyncio.to_thread(astra_chat, formatted_messages, "cx/gpt-6-astra", 2000)   # kanıt kartı kuralı geçitte eklenir
        return {"reply": reply}

    except urllib.error.HTTPError as e:
        raise HTTPException(status_code=e.code, detail=f"API Hatası: {e.reason}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
