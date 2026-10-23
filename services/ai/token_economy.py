"""
JETON EKONOMİSİ — graphify'ın "ham içeriği okuma, soruya göre kapsamlanmış alt grafiği sorgula" fikrinin bota uyarlaması (23 Eki 2026)
==================================================================================================================================
graphify (Graphify-Labs/graphify) asistanın jeton harcamasını üç yolla düşürür: (1) yapıyı LLM'siz çıkarır (AST), (2) her soruya tüm
dosyaları değil yalnız ilgili alt grafiği verir, (3) çıkarımı önbellekler ve yalnız değişeni yeniden işler. Bottaki karşılıkları:
  * BÖLÜMLÜ BAĞLAM (select_context): sistem bağlamı düğümlere (bölüm) ayrılır; her bölümün anahtar kelimeleri soruyla eşleşir; çekirdek
    bölümler her zaman, diğerleri ilgi puanı sırasıyla JETON BÜTÇESİ dolana kadar eklenir. "Her mesajda her şeyi gönder" biter.
  * YANIT ÖNBELLEĞİ (cache_get/cache_put): aynı mesaj listesi (aynı canlı veri) kısa süre içinde tekrar faturalanmaz.
  * SAYAÇ (meter): çağıran modül başına tahmini girdi/çıktı jetonu, önbellek isabeti ve bağlam budamasının kazandırdığı jeton
    (data/llm_usage.json) -> tasarruf ölçülür, iddia edilmez.
Jeton tahmini: Türkçe metinde ~3,5 karakter/jeton (sağlayıcı sayacı değil; yalnız göreli kıyas için).
Hiçbir bölüm uydurulmaz; seçici yalnız var olan metni dahil eder ya da dışarıda bırakır.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

CHARS_PER_TOKEN = 3.5
CACHE_TTL_S = 600.0
CACHE_MAX = 200
USAGE_PATH = os.path.join("data", "llm_usage.json")
FLUSH_S = 60.0
_lock = threading.Lock()
_cache: Dict[str, Tuple[float, str]] = {}
_usage: Dict[str, Any] = {"since": time.time(), "callers": {}, "pruned_tokens": 0, "cache_hits": 0}
_last_flush = [0.0]

_TR = str.maketrans("ÇĞİIÖŞÜÂÎÛçğıöşüâîû", "cgiiosuaiucgiosuaiu")


def est_tokens(text: str) -> int:
    return int(len(text or "") / CHARS_PER_TOKEN + 0.5)


def _norm(s: str) -> str:
    return (s or "").translate(_TR).lower()


def _words(s: str) -> set:
    return set(re.findall(r"[a-z0-9]{3,}", _norm(s)))


# ── bölümlü bağlam (alt grafik seçimi) ─────────────────────────────────────────────────────────────
def section(name: str, text: str, keywords: Sequence[str] = (), always: bool = False, priority: float = 0.0) -> Dict[str, Any]:
    return {"name": name, "text": text or "", "keywords": [_norm(k) for k in keywords], "always": always, "priority": priority}


def select_context(sections: List[Dict[str, Any]], question: str, budget_tokens: int = 1200) -> Tuple[str, Dict[str, Any]]:
    """SAF. Çekirdek (always) bölümler her zaman; diğerleri: soru kelimeleri x bölüm anahtarları (ve bölüm metnindeki sembol eşleşmesi) puanı > 0
    olanlar, puan + öncelik sırasıyla bütçe dolana kadar. Bütçeyi aşan son bölüm satır satır kırpılır (yarım satır yok)."""
    qw = _words(question)
    qn = _norm(question)
    scored = []
    for i, s in enumerate(sections):
        if not s["text"].strip():
            continue
        hit = sum(1 for k in s["keywords"] if k and ((len(k) >= 4 and k in qn) or k in qw))   # kısa anahtar: tam kelime ("kar" != "karar")
        if not s["always"] and hit == 0:
            sym_hit = any(w.upper() in s["text"] for w in re.findall(r"[A-Za-z]{2,10}", question or "") if len(w) >= 3 and w.isupper())
            hit = 1 if sym_hit else 0
        scored.append((0 if s["always"] else 1, -(hit + s["priority"]), i, s, hit))
    scored.sort(key=lambda x: (x[0], x[1], x[2]))
    used, parts, kept, dropped = 0, [], [], []
    full = sum(est_tokens(s["text"]) for s in sections)
    for _, _, _, s, hit in scored:
        if not s["always"] and hit == 0:
            dropped.append(s["name"])
            continue
        t = est_tokens(s["text"])
        if s["always"] or used + t <= budget_tokens:
            parts.append(s["text"]); kept.append(s["name"]); used += t
            continue
        room = budget_tokens - used
        if room > 40:
            lines, acc = [], 0
            for ln in s["text"].splitlines():
                lt = est_tokens(ln) + 1
                if acc + lt > room:
                    break
                lines.append(ln); acc += lt
            if lines:
                parts.append("\n".join(lines) + "\n(… bütçe nedeniyle kırpıldı)"); kept.append(s["name"] + "*"); used += acc
                continue
        dropped.append(s["name"])
    meta = {"kept": kept, "dropped": dropped, "tokens": used, "full_tokens": full, "saved_tokens": max(0, full - used)}
    return "\n\n".join(parts), meta


# ── yanıt önbelleği ────────────────────────────────────────────────────────────────────────────────
def _key(messages: List[Dict[str, str]], max_tokens: int) -> str:
    raw = json.dumps([[m.get("role"), m.get("content")] for m in messages], ensure_ascii=False) + f"|{max_tokens}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cache_get(messages: List[Dict[str, str]], max_tokens: int, now: Optional[float] = None) -> Optional[str]:
    now = time.time() if now is None else now
    k = _key(messages, max_tokens)
    with _lock:
        hit = _cache.get(k)
        if hit and now - hit[0] <= CACHE_TTL_S:
            _usage["cache_hits"] += 1
            return hit[1]
        if hit:
            _cache.pop(k, None)
    return None


def cache_put(messages: List[Dict[str, str]], max_tokens: int, out: str, now: Optional[float] = None) -> None:
    if not out or str(out).startswith("["):
        return                                 # hata/çevrimdışı yanıt önbelleklenmez
    now = time.time() if now is None else now
    with _lock:
        if len(_cache) >= CACHE_MAX:
            for k in sorted(_cache, key=lambda x: _cache[x][0])[: CACHE_MAX // 4]:
                _cache.pop(k, None)
        _cache[_key(messages, max_tokens)] = (now, out)


# ── sayaç ──────────────────────────────────────────────────────────────────────────────────────────
def _caller() -> str:
    for fr in inspect.stack()[2:12]:
        mod = fr.frame.f_globals.get("__name__", "")
        if mod and not mod.startswith(("services.ai.token_economy", "services.ai.claude_agent", "services.ai.llm_gateway", "services.ai.llm_master_agent")):
            return mod
    return "?"


def meter(messages: List[Dict[str, str]], out: Optional[str], cached: bool = False, caller: Optional[str] = None) -> None:
    try:
        c = caller or _caller()
        tin = sum(est_tokens(m.get("content", "")) for m in messages)
        tout = est_tokens(out or "")
        with _lock:
            row = _usage["callers"].setdefault(c, {"calls": 0, "in_tokens": 0, "out_tokens": 0, "cached": 0, "max_in": 0})
            row["calls"] += 1
            if cached:
                row["cached"] += 1
            else:
                row["in_tokens"] += tin
                row["out_tokens"] += tout
            row["max_in"] = max(row["max_in"], tin)
        _flush()
    except Exception:
        pass


def note_pruned(saved_tokens: int) -> None:
    with _lock:
        _usage["pruned_tokens"] += int(max(0, saved_tokens))


def _flush(force: bool = False) -> None:
    now = time.time()
    if not force and now - _last_flush[0] < FLUSH_S:
        return
    _last_flush[0] = now
    try:
        with _lock:
            snap = json.loads(json.dumps(_usage))
        os.makedirs(os.path.dirname(USAGE_PATH) or ".", exist_ok=True)
        tmp = USAGE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(snap, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, USAGE_PATH)
    except Exception:
        pass


def report() -> Dict[str, Any]:
    with _lock:
        snap = json.loads(json.dumps(_usage))
    tot_in = sum(r["in_tokens"] for r in snap["callers"].values())
    tot_out = sum(r["out_tokens"] for r in snap["callers"].values())
    snap["totals"] = {"in_tokens": tot_in, "out_tokens": tot_out, "cache_hits": snap["cache_hits"], "pruned_tokens": snap["pruned_tokens"],
                      "note": "tahmini (~3,5 karakter/jeton); göreli kıyas içindir"}
    snap["top"] = sorted(([k, v["in_tokens"], v["calls"]] for k, v in snap["callers"].items()), key=lambda x: -x[1])[:10]
    return snap
