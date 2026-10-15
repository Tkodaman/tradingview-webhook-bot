"""
TEK LLM GEÇİDİ — anahtar/adres tek yerden, tüm admin-yüzlü sohbetlere aynı 'kanıt kartı' kuralı
==============================================================================================
Eskiden Co-Pilot (Gemini + Astra yedeği), /api/chat (Astra), ses motoru (Astra) ve Telegram ajanı (Gemini) kendi anahtarını,
adresini ve kendi kurallarını taşıyordu; anahtarlar kaynağa düz yazılıydı ve her biri sayıyı farklı 'yorumluyordu'.
Bu modül:
  * kimlik bilgisini YALNIZ .env'den okur (ASTRA_API_KEY / OPENAI_API_KEY, OPENAI_API_BASE),
  * EVIDENCE_RULE: modele "yalnız verilen bağlamdaki sayıları kullan, yoksa 'veri yok' de" kuralını ekler,
  * astra_chat(): OpenAI-uyumlu tek senkron çağrı (urllib; ek bağımlılık yok).
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Dict, List, Optional, Tuple

DEFAULT_BASE = "https://tokens.deployapp.space/v1"
DEFAULT_MODEL = "cx/gpt-6-astra"

EVIDENCE_RULE = (
    "KANIT KARTI KURALI: Fiyat, yüzde, skor, hacim, isabet ve olasılık gibi her sayıyı YALNIZ bu mesajdaki bağlamdan (karar izi, "
    "sistem gerçekliği, kaçırılan yükselenler, portföy) al. Bağlamda olmayan sayı ya da olay üretme; bilmiyorsan 'veri yok' de. "
    "Emir defteri derinliği, karanlık havuz, takas ve kurumsal alıcı kimliği sisteme BAĞLI DEĞİLDİR; bunları iddia etme. "
    "'Kesin kazanç' deme; öneriyi kanıt düzeyiyle (ölçüldü / tahmin / kanıt yetersiz) birlikte ver."
)


def astra_credentials(prefer: str = "astra") -> Tuple[str, str]:
    """(anahtar, taban adres). prefer='astra' -> ASTRA_API_KEY önce; 'openai' -> OPENAI_API_KEY önce (Co-Pilot'un eski sırası).
    Anahtar yoksa boş döner; çağıran taraf anlaşılır hata verir."""
    a, o = os.environ.get("ASTRA_API_KEY"), os.environ.get("OPENAI_API_KEY")
    key = (a or o or "") if prefer == "astra" else (o or a or "")
    base = (os.environ.get("OPENAI_API_BASE") or DEFAULT_BASE).rstrip("/")
    return key, base


def with_evidence_rule(system_prompt: Optional[str]) -> str:
    sp = (system_prompt or "").rstrip()
    return sp if EVIDENCE_RULE in sp else (sp + "\n\n" + EVIDENCE_RULE).strip()


def astra_chat(messages: List[Dict[str, str]], model: str = DEFAULT_MODEL, max_tokens: int = 2000, timeout: float = 60.0) -> str:
    key, base = astra_credentials()
    if not key:
        raise RuntimeError("LLM anahtarı yok: .env içinde ASTRA_API_KEY (ya da OPENAI_API_KEY) tanımlayın")
    msgs = list(messages)
    if msgs and msgs[0].get("role") == "system":
        msgs[0] = {"role": "system", "content": with_evidence_rule(msgs[0].get("content"))}
    else:
        msgs.insert(0, {"role": "system", "content": with_evidence_rule("")})
    req = urllib.request.Request(f"{base}/chat/completions",
                                 data=json.dumps({"model": model, "messages": msgs, "max_tokens": max_tokens, "stream": False}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"]
