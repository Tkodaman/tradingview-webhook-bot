import json
import asyncio
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import google.generativeai as genai

from services.market_feed.live_stream import live_trade_manager

router = APIRouter(prefix="/api/copilot", tags=["Co-Pilot Chat"])

class CopilotMessage(BaseModel):
    role: str
    content: str

class CopilotRequest(BaseModel):
    messages: List[CopilotMessage]
    model_name: str = "gemini-1.5-flash"
    api_key: Optional[str] = None
    include_context: bool = True

def _build_system_context(user_text: str = "") -> str:
    # Portfolio statüsünü çek
    bal = live_trade_manager.account_balance
    cash = live_trade_manager.available_cash
    
    positions = []
    for p in live_trade_manager.positions.values():
        if p.status in ["OPEN", "SHADOW_OPEN"]:
            positions.append(f"- {p.symbol}: {p.side} | Giriş: ${p.entry_price:.2f} | Adet: {p.quantity} | PnL: ${p.unrealized_pnl:.2f}")
    
    pos_str = "\n".join(positions) if positions else "Açık pozisyon yok."
    
    # Panel ile aynı canlı veri: son 2 saatin yükselenleri + elenme nedenleri + kapı kanıtı (Co-Pilot 'neden elendi?' sorusuna gerçek veriyle yanıt verir)
    mr_str = "Veri yok."
    try:
        from routers.market_router import _matrix_cache
        mr = ((_matrix_cache.get("data") or {}).get("missed_risers")) or {}
        lines = [f"- {i['symbol']} ({i['market']}): 2sa %{i['pct_2h']:+.1f} | {i['status']} | RSI {i.get('rsi')} | " +
                 ("; ".join(r['text'] for r in i.get('reasons', [])) or "engel yok") for i in (mr.get("items") or [])]
        gl = [f"- {g['label']}: n={g['n']}, kaçırılan {g['missed']}, ort. sonra %{g['avg_after']} -> {g['advice']}" for g in (mr.get("gates") or [])]
        if lines or gl:
            mr_str = "\n".join(lines) + ("\nKAPI KANITI:\n" + "\n".join(gl) if gl else "")
    except Exception:
        pass

    # KARAR İZİ: kullanıcı mesajında geçen semboller için canlı matristen deterministik iz (Co-Pilot sayı uydurmasın)
    trace_str = ""
    try:
        import re as _re
        from routers.market_router import _matrix_cache
        from services.engine.decision_trace import explain_from_cache
        seen = set()
        for tok in _re.findall(r"[A-Za-z0-9]{2,12}", user_text or ""):
            t = tok.upper()
            if t in seen or len(seen) >= 3:
                continue
            tr = explain_from_cache(_matrix_cache.get("data"), t)
            if tr:
                seen.add(t)
                trace_str += "\n".join(tr["lines"]) + "\n"
    except Exception:
        pass
    if not trace_str:
        trace_str = "Mesajda canlı listedeki bir sembol yok."

    return f"""Sen 'Derin Masa'nın süper zeki Yapay Zeka Yardımcı Pilotusun (Co-Pilot).
Görevin: Kullanıcıya kripto, borsa (BIST/NASDAQ) ve genel fon yönetimi konusunda en proaktif, net ve taktiksel tavsiyeleri vermek.
Eğer analiz yaparsan, teknik (RSI, Trend, Hacim) ve temel (Psikoloji, Risk) detayları sentezle.
Cevapların kısa, vurucu ve net olsun. Asla uzun, sıkıcı metinler yazma. Kararlı ol. "Şunu yapmalısın" demekten çekinme.

---
ANLIK KASA VE PORTFÖY DURUMU:
Toplam Kasa: ${bal:.2f}
Boşta (Kullanılabilir) Nakit: ${cash:.2f}

AKTİF POZİSYONLAR:
{pos_str}

SON 2 SAATİN EN ÇOK YÜKSELENLERİ (panel şeridi, elenme nedenleriyle):
{mr_str}
(Eşik önerisi yalnız kapı kanıtında n>=30 varsa yapılabilir; yoksa 'kanıt yetersiz' de.)

KARAR İZİ (sorulan semboller; canlı matristen, kesin değerler — bunların dışında sayı UYDURMA, bilmiyorsan 'veri yok' de):
{trace_str}
---
"""

@router.post("/stream")
async def chat_copilot_stream(req: CopilotRequest):
    import os
    
    try:
        model_name = req.model_name
        if not model_name or "gemini" in model_name.lower():
            model_name = "gemini-flash-lite-latest" # Force upgrade legacy frontend requests to latest
            
        _last_user = next((m.content for m in reversed(req.messages) if m.role == "user"), "")
        from services.ai.llm_gateway import with_evidence_rule, astra_credentials
        system_prompt = with_evidence_rule(_build_system_context(_last_user)) if req.include_context else with_evidence_rule("")
            
        async def event_generator():
            try:
                if "gemini" in model_name:
                    from dotenv import load_dotenv
                    load_dotenv(override=True)
                    
                    api_key = req.api_key
                    if not api_key or str(api_key).strip() == "" or api_key == "undefined":
                        api_key = os.environ.get("GEMINI_API_KEY")
                        
                    if not api_key:
                        raise Exception("Gemini API Key eksik. Sunucu ayarlarını kontrol edin.")
                        
                    genai.configure(api_key=api_key)
                    # Use generation_config for system prompt in older SDK versions if system_instruction fails, but system_instruction is supported in recent versions
                    model = genai.GenerativeModel(model_name=model_name, system_instruction=system_prompt)
                    
                    formatted_messages = []
                    for m in req.messages:
                        formatted_messages.append({"role": "user" if m.role == "user" else "model", "parts": [m.content]})
                        
                    response = await model.generate_content_async(formatted_messages, stream=True)
                    
                    async for chunk in response:
                        if chunk.text:
                            yield f"data: {json.dumps({'text': chunk.text})}\n\n"
                            await asyncio.sleep(0.01)
                            
                else:
                    # OpenAI / Astra (Pro) fallback
                    from openai import AsyncOpenAI
                    
                    # ai_chat_router.py'deki Pro key veya .env
                    api_key, base_url = astra_credentials(prefer="openai")   # tek geçit (.env)
                    
                    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
                    
                    messages = []
                    if system_prompt:
                        messages.append({"role": "system", "content": system_prompt})
                    
                    for m in req.messages:
                        messages.append({"role": m.role, "content": m.content})
                        
                    response = await client.chat.completions.create(
                        model="cx/gpt-6-astra" if "astra" in model_name else model_name,
                        messages=messages,
                        stream=True,
                        max_tokens=2000
                    )
                    
                    async for chunk in response:
                        if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                            yield f"data: {json.dumps({'text': chunk.choices[0].delta.content})}\n\n"
                            await asyncio.sleep(0.01)

                yield "data: [DONE]\n\n"
            except Exception as e:
                err_msg = str(e)
                if "429" in err_msg or "quota" in err_msg.lower():
                    # 429 Fallback Zırhı
                    fallback_text = "\n\n🚨 [KRİZ MÜHENDİSİ UYARISI]: Ana haberleşme ağı (API) kota sınırına (Hata 429) ulaştı veya Sunucu IP'si kısıtlandı! Lütfen arayüzden 'Gemini' veya diğer kota dostu modelleri seçiniz veya API anahtarınızı güncelleyiniz."
                    yield f"data: {json.dumps({'text': fallback_text})}\n\n"
                    yield "data: [DONE]\n\n"
                else:
                    yield f"data: {json.dumps({'error': err_msg})}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
