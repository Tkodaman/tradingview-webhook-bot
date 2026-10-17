"""
ONAY BEKLEYEN KARARLAR — admin'in karar vermesi gereken işler tek listede
======================================================================
Panelde liste olarak görünür; Co-Pilot gerekçeyi açıklar; admin "onayla / reddet / ertele" der.

KURAL (gerçek para): Onay yalnız KAYDEDİLİR. Bu modül hiçbir ayarı, emri ya da dosyayı kendisi değiştirmez; uygulama ayrı ve bilinçli bir
adımdır (oturumda ya da kodda). Böylece paneldeki bir tık yanlışlıkla gerçek parayı etkilemez.

Depo: data/pending_decisions.json (deploy paketine girmez; dosya yoksa başlangıç listesi kullanılır). Atomik yazım.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

PATH = os.path.join(os.getcwd(), "data", "pending_decisions.json")
ACTIONS = {"approve": "ONAYLANDI", "reject": "REDDEDİLDİ", "defer": "ERTELENDİ", "reopen": "BEKLİYOR"}
_lock = threading.Lock()

# 17 Eki 2026 itibarıyla açık kararlar (oturum özetinden). 'real_money': gerçek parayı etkileyebilir mi.
DEFAULT_ITEMS: List[Dict[str, Any]] = [
    {"id": "pm2_kill_timeout", "title": "pm2 kill_timeout artırımı",
     "why": "Yeniden başlatmalarda tv-bot SIGKILL ile kesiliyor; kapanış işleri (durum yazımı) yarım kalabilir. kill_timeout 1,6 sn'den ~10 sn'ye çıkarılabilir.",
     "risk": "Düşük: yalnız yeniden başlatma süresi birkaç saniye uzar.", "real_money": False},
    {"id": "claude_key_rotate", "title": "tc_live_ Claude anahtarının yenilenmesi",
     "why": "Anahtar havuzundaki bir anahtarın yenilenmesi gerekiyor. Yeni anahtar VPS .env'ye ve .env bekçisinin altın dosyasına birlikte yazılmalı; yoksa bekçi eskisini geri koymaz ama silinirse geri koyar.",
     "risk": "Düşük: Co-Pilot/Claude zinciri; Gemini yedeği var.", "real_money": False},
    {"id": "maker_orders", "title": "Binance TR'de limit (maker) emir",
     "why": "Kayıtlı gidiş-dönüş maliyeti bacak başına %0,15 varsayım. Gerçek komisyon TR dolum kaydından (data/tr_fill_log.jsonl) ölçülmeden karar verilmemeli; ölçüm ilk gerçek dolumla başlar.",
     "risk": "ORTA: gerçek emir davranışı değişir; dolmayan limit emir fırsat kaçırır.", "real_money": True},
    {"id": "env_overwrite_source", "title": ".env ezilme kaynağının bulunması",
     "why": "Başka bir oturum/araç yerel .env'yi VPS'e paketliyor (17 Eki 13:35-14:32 UTC arası 4 kez). env-guard onarıyor ama kaynak bilinmiyor.",
     "risk": "Düşük (bekçi var); kaynak bulunmazsa her ezilmede ~30 sn yanlış ayarla çalışma.", "real_money": False},
    {"id": "brut_loss_review", "title": "Brüt kayıp incelemesi (seçim kalitesi)",
     "why": "Gölge arena son 100 işlemde BRÜT ortalama da negatif (t=-7,5). Sorun yalnız maliyet değil; MAE/MFE dağılımına göre giriş zamanlaması ya da çıkış kuralı değişikliği önerilecek.",
     "risk": "Yalnız kâğıt/gölge aşamasında sınanır; gerçek paraya kanıtla (n>=30) geçer.", "real_money": False},
    {"id": "tr_evidence_gate", "title": "Kanıt kapısı: otonom gerçek Binance TR girişleri",
     "why": "Admin kararı (17 Eki 2026): kanıtlanmış üstünlük (ölçek kolu KABUL ya da yol radarı POZİTİF; n>=30, >=3 gün, t deneme barajını geçer: 20 kol için t>=3.02, radar için t>=2.24) çıkana kadar "
            "bot GERÇEK TR'de kendiliğinden ALMAZ (TR_LIVE_ENTRIES=false). Admin'in Binance TR'den elle aldığı varlıklar eskisi gibi sahiplenilip "
            "korunur (stop/hedef). Kanıt çıkınca bot düşünce akışında haber verir; yeniden açmak admin kararıdır.",
     "risk": "Düşük: gerçek para riski azalır; kanıtlı fırsat bekleme süresince kaçabilir.", "real_money": True},
]


APPLIED = "UYGULANDI"


def _load() -> Dict[str, Any]:
    if os.path.exists(PATH):
        try:
            with open(PATH, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("items"), list):
                have = {i.get("id") for i in d["items"]}
                d["items"] += [dict(it, status="BEKLİYOR", history=[]) for it in DEFAULT_ITEMS if it["id"] not in have]
                return d
        except (OSError, ValueError):
            pass
    return {"items": [dict(it, status="BEKLİYOR", history=[]) for it in DEFAULT_ITEMS]}


def _secrets() -> List[str]:
    return [v for v in (os.getenv("PASSPHRASE", ""), os.getenv("PANEL_PASSWORD", "")) if v and len(v) >= 4]


def scrub(note: str) -> str:
    """Not alanına yanlışlıkla yazılan şifre kaydedilmez (17 Eki: onay notuna panel şifresi yazıldı; dosyaya ve düşünce akışına düştü)."""
    s = str(note or "")[:300]
    for sec in _secrets():
        if sec in s:
            s = s.replace(sec, "[gizlendi]")
    return s


def mark_applied(item_id: str, what: str, now: Optional[float] = None, status: str = APPLIED) -> Dict[str, Any]:
    """Kararın UYGULANDIĞINI kaydeder (oturumda/kodda bilinçli uygulama sonrası; panel düğmesi bunu yapamaz). 'what' = ne yapıldı."""
    with _lock:
        d = _load()
        for it in d["items"]:
            if it["id"] == item_id:
                it["status"] = status
                it["applied"] = {"ts": round(now or time.time()), "what": str(what)[:600]}
                it.setdefault("history", []).append({"ts": round(now or time.time()), "action": "applied", "note": str(what)[:300]})
                it["history"] = it["history"][-20:]
                _save(d)
                return it
    raise ValueError(f"bilinmeyen karar: {item_id}")


def update_item(item_id: str, **fields: Any) -> Dict[str, Any]:
    """Başlık/gerekçe/risk metnini günceller (durum ve geçmiş korunur)."""
    with _lock:
        d = _load()
        for it in d["items"]:
            if it["id"] == item_id:
                it.update({k: v for k, v in fields.items() if k in ("title", "why", "risk", "real_money")})
                _save(d)
                return it
    raise ValueError(f"bilinmeyen karar: {item_id}")


def scrub_history() -> int:
    """Kayıtlı geçmiş notlarındaki şifreleri gizler. Dönen: değişen not sayısı."""
    n = 0
    with _lock:
        d = _load()
        for it in d["items"]:
            for h in it.get("history") or []:
                c = scrub(h.get("note", ""))
                if c != h.get("note", ""):
                    h["note"] = c
                    n += 1
        if n:
            _save(d)
    return n


def _save(d: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(PATH), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def list_items() -> List[Dict[str, Any]]:
    with _lock:
        return _load()["items"]


def decide(item_id: str, action: str, note: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """Kararı KAYDEDER (uygulamaz). Dönen: güncel kayıt. Bilinmeyen id/eylem ValueError."""
    if action not in ACTIONS:
        raise ValueError(f"geçersiz eylem: {action}")
    with _lock:
        d = _load()
        for it in d["items"]:
            if it["id"] == item_id:
                it["status"] = ACTIONS[action]
                it.setdefault("history", []).append({"ts": round(now or time.time()), "action": action, "note": scrub(note)})
                it["history"] = it["history"][-20:]
                _save(d)
                return it
    raise ValueError(f"bilinmeyen karar: {item_id}")


def context_text() -> str:
    try:
        items = list_items()
    except Exception:
        return "Veri yok."
    open_ = [i for i in items if i.get("status") in ("BEKLİYOR", "ERTELENDİ")]
    if not open_:
        return "Bekleyen karar yok."
    return "\n".join(f"- [{i['status']}] {i['title']}{' (GERÇEK PARA)' if i.get('real_money') else ''}: {i['why']} Risk: {i['risk']}" for i in open_)
