import json
import asyncio
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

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
            # TRY pozisyonu '$' ile ve 2 haneye yuvarlanarak gösteriliyordu (0.06'lık coin kayboluyordu): para birimi + anlamlı basamak
            _try = str(p.symbol).upper().endswith("TRY") or bool(getattr(p, "is_binance_tr", False))
            _cur = "₺" if _try else "$"
            _kind = "GERÇEK" if (not getattr(p, "is_paper", False) and _try) else "kâğıt"
            positions.append(f"- {p.symbol} ({_kind}): {p.side} | Giriş: {_cur}{p.entry_price:.6g} | Stop: {_cur}{float(p.stop_loss_price or 0):.6g} | "
                             f"Hedef: {_cur}{float(p.target_profit_price or 0):.6g} | Adet: {p.quantity:.6g} | PnL: {_cur}{p.unrealized_pnl:.2f}")
    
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

    # KÂR TEŞHİSİ: panel grafikleri ve düşünce sesiyle AYNI sayılar (services/engine/profit_insights)
    profit_str = "Veri yok."
    try:
        from services.engine import profit_insights as _pi
        profit_str = _pi.context_text(_pi.cached_snapshot())
    except Exception:
        pass

    # OLASILIK ALANI: mesajda geçen semboller için varlığın kendi rejimindeki P(TP önce) ve başabaş (behavior_atlas)
    pf_str = ""
    try:
        import re as _re2
        from services.engine import rank_bridge as _rb
        _seen = set()
        for tok in _re2.findall(r"[A-Za-z0-9]{2,12}", user_text or ""):
            t = tok.upper()
            for cand in (t, t + "USDT"):
                r = _rb.get_row(cand, 180.0)
                if r and cand not in _seen and len(_seen) < 3:
                    _seen.add(cand)
                    pf = r.get("pfield") or {}
                    plan = r.get("plan") or {}
                    pf_str += (f"- {cand}: P(TP önce)={pf.get('p_tp_first', 'veri yok')} | başabaş={pf.get('breakeven', 'veri yok')} | "
                               f"veto={pf.get('veto')} | n={pf.get('n', 0)} | plan TP %{plan.get('tp_pct', '?')} / SL %{plan.get('sl_pct', '?')}\n")
    except Exception:
        pass
    if not pf_str:
        pf_str = "Mesajda canlı listede olasılık alanı olan sembol yok."

    # JETON EKONOMİSİ (graphify uyarlaması): bağlam bölümlere ayrılır, yalnız soruyla ilgili bölümler bütçe içinde gönderilir.
    from services.ai import token_economy as _te
    _no_trace = trace_str.startswith("Mesajda canlı listedeki")
    _no_pf = pf_str.startswith("Mesajda canlı listede")
    _secs = [
        _te.section("çekirdek", f"""Sen 'Derin Masa'nın süper zeki Yapay Zeka Yardımcı Pilotusun (Co-Pilot).
Görevin: Kullanıcıya kripto, borsa (BIST/NASDAQ) ve genel fon yönetimi konusunda en proaktif, net ve taktiksel tavsiyeleri vermek.
Cevapların kısa, vurucu ve net olsun. Bağlamda olmayan sayıyı UYDURMA; bilmiyorsan 'veri yok' de.
---
ANLIK KASA: Toplam ${bal:.2f} | Boşta nakit ${cash:.2f}
AKTİF POZİSYONLAR:
{pos_str}""", always=True),
        _te.section("karar_izi", "KARAR İZİ (sorulan semboller; canlı matristen, kesin değerler):\n" + trace_str, always=not _no_trace,
                    keywords=() if not _no_trace else ("__yok__",)),
        _te.section("olasılık", "OLASILIK ALANI (sorulan semboller):\n" + pf_str, always=not _no_pf, keywords=() if not _no_pf else ("__yok__",)),
        _te.section("yükselenler", "SON 2 SAATİN EN ÇOK YÜKSELENLERİ (elenme nedenleriyle):\n" + mr_str +
                    "\n(Eşik önerisi yalnız kapı kanıtında n>=30 varsa; yoksa 'kanıt yetersiz'.)",
                    keywords=("yüksel", "yukselen", "kaçır", "kacir", "elen", "neden", "fırsat", "firsat", "pump", "kapı", "kapi", "patla", "aday", "dyl", "sıra")),
        _te.section("kâr", "KÂR TEŞHİSİ (panel ile aynı sayılar):\n" + profit_str +
                    "\nKURAL: kâr sorularında önce kâr şelalesi ve karar hunisi; her sayının yanında n; n<30 ise kesin öneri yok; gerçek para için kapı gevşetme önerme.",
                    keywords=("kâr", "kar", "zarar", "kayıp", "kayip", "şelale", "huni", "maliyet", "ne yapmalı", "kazan", "performans", "isabet", "neden")),
    ]
    _txt, _meta = _te.select_context(_secs, user_text, budget_tokens=1200)
    _te.note_pruned(_meta["saved_tokens"])
    return _txt + "\n---\n"


@router.post("/stream")
async def chat_copilot_stream(req: CopilotRequest):
    import os
    
    try:
        _last_user = next((m.content for m in reversed(req.messages) if m.role == "user"), "")
        from services.ai.llm_gateway import with_evidence_rule, llm_chat
        system_prompt = with_evidence_rule(_build_system_context(_last_user)) if req.include_context else with_evidence_rule("")

        async def event_generator():
            # Zincir: Claude anahtar havuzu -> Gemini Pro/Flash (Astra/OpenAI kaldırıldı). model_name/api_key istemciden gelse de kullanılmaz:
            # sağlayıcı ve anahtarlar yalnız sunucu .env'inden seçilir.
            try:
                messages = [{"role": "system", "content": system_prompt}]
                messages += [{"role": "assistant" if m.role in ("assistant", "model") else "user", "content": m.content} for m in req.messages]
                text = await asyncio.to_thread(llm_chat, messages, 2000)
                for i in range(0, len(text), 120):          # akış biçimini koru (arayüz SSE bekliyor)
                    yield "data: " + json.dumps({'text': text[i:i + 120]}) + "\n\n"
                    await asyncio.sleep(0.01)
                yield "data: [DONE]\n\n"
            except Exception as e:
                yield "data: " + json.dumps({'error': 'LLM zinciri yanıt vermedi: ' + str(e)[:200]}) + "\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
