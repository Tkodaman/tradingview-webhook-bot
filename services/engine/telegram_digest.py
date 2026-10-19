"""
TELEGRAM GERÇEK VERİ BİLDİRİMLERİ — LLM yok, tekrar yok (kullanıcı isteği 2026-10-16)
=====================================================================================
Eski 15 dk raporu var olmayan bir uçtan (/api/market/live-stream: 404) kasayı okuyup her seferinde '0 pozisyon, $0' ve aynı
'piyasa sakin' cümlesini yazıyordu; fırsat filtresi (skor>=60 & hacim>=1.8x) canlı tahtada neredeyse hiç oluşmuyordu.
Bu modül iki şey üretir (SAF fonksiyonlar, test edilebilir; ağ/Telegram çağrısı telegram_ai_agent'tadır):
  1. OLAYLAR (diff_positions): yeni pozisyon, stop yükseldi / kâr kilitlendi, iz süren stop / başa-baş devrede, stopa / hedefe yaklaştı,
     kapandı (neden + net). Gerçek pozisyonlar anlık; kâğıt defter olayları özete toplanır (sel olmasın).
  2. ÖZET (build_digest): kasa (gerçek TR + borsa yedek stopu, Alpaca, kâğıt), podyum (ilk 4 + neden girilmiyor + kanıta dayalı profil
     uyarısı), turnuva duruşları, senaryo. İçerik parmak izi değişmediyse GÖNDERİLMEZ (en geç 60 dk'da bir gönderilir).
Profil uyarısı eşikleri tahta ölçümünden (tools/penalty_rule_study.py, 500 örnek, +4/-2/180dk): atr_pct<0.5 isabet %2.1,
hacim<0.8 %4.9, geç-kalma %7.5 — TEK REJİM ölçümüdür, kâr garantisi değildir.
"""
from __future__ import annotations

import hashlib
import html
import time
from typing import Any, Dict, List, Optional, Tuple

SL_MOVE_PCT = 0.3          # stop bu kadar (%) yükselirse bildirilir
NEAR_PCT = 0.8             # fiyat stopa/hedefe bu kadar (%) yakınsa bir kez uyarılır
NEAR_RESET_PCT = 1.5       # uzaklık bunu aşınca uyarı yeniden kurulur
DIGEST_MAX_SILENCE_S = 3600.0

REASONS = {
    "CLOSED_TP": "hedef (TP)", "CLOSED_SL": "stop (SL)", "CLOSED_TRAILING": "iz süren stop", "CLOSED_SL_BORSA": "borsa yedek stopu",
    "CLOSED_SMART_MONEY_DUMP": "akıllı para çıkışı", "CLOSED_TIME_STOP": "süre stopu", "CLOSED_FLASH_CRASH": "ani çöküş kalkanı",
    "CLOSED_VOLUME_FADE": "hacim söndü", "CLOSED_REALLOCATE": "sermaye yeniden dağıtımı", "CLOSED_EARLY_ML": "ML erken çıkış",
    "CLOSED_OFFLINE_SYNC": "borsa senkronu", "MANUAL_CLOSE": "elle kapatma", "CLOSED_ROTATION_TAKE_PROFIT": "rotasyon kâr al",
    "CLOSED_ROTATION_STALLED": "rotasyon (durgun)",
}
PHASES = {
    "RELATIVE_STRENGTH": "göreli güç", "ACCUMULATION": "birikim", "COILED_SPRING": "sıkışma (VCP)", "EARLY_EXPLOSION": "erken patlama",
    "FRESH_BREAKOUT": "taze kırılım", "WHALE_WAVE": "balina dalgası", "CONTINUATION": "devam", "LATE_MOMENTUM": "geç momentum",
    "PULLBACK": "geri çekilme", "PANIC_DUMP": "panik düşüş", "TRAP_DISTRIBUTION": "dağıtım tuzağı", "NEUTRAL": "nötr",
    "PEAK_RISK": "zirve riski", "REVERSAL_MONITOR": "dönüş izleme",
}


def esc(v: Any) -> str:
    return html.escape(str(v), quote=False)


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d
    except (TypeError, ValueError):
        return d


def pos_key(p: Dict[str, Any]) -> str:
    # giriş fiyatı da anahtarda: API aynı sembolün ikinci pozisyonuna ilkinin opened_at'ini yazabiliyor (çakışma -> pozisyon kaybolurdu)
    return f"{p.get('symbol')}|{p.get('opened_at')}|{round(_f(p.get('entry_price')), 6)}|{'K' if p.get('is_paper') else 'G'}"


def money(p: Dict[str, Any], v: float) -> str:
    return f"{v:+,.2f} ₺" if str(p.get("currency", "")).upper() == "TRY" else f"{v:+,.2f} $"


def px(v: float) -> str:
    return f"{v:,.6g}" if abs(v) < 1000 else f"{v:,.2f}"


def venue(p: Dict[str, Any]) -> str:
    if p.get("is_paper"):
        return "KÂĞIT"
    b = str(p.get("broker", "")).upper()
    return "TR GERÇEK" if "TR" in b else ("ALPACA" if "ALPACA" in b else b or "GERÇEK")


def diff_positions(prev: Dict[str, Dict[str, Any]], positions: List[Dict[str, Any]], history: List[Dict[str, Any]],
                   first_run: bool = False) -> Tuple[List[str], List[str], Dict[str, Dict[str, Any]]]:
    """SAF: (gerçek pozisyon olay mesajları, kâğıt olay satırları, yeni durum). first_run: durum yoksa yalnız durum kurulur
    (restart'ta 'yeni pozisyon' seli olmasın)."""
    live, paper, state = [], [], {}
    cur = {pos_key(p): p for p in positions if str(p.get("status", "OPEN")) == "OPEN"}
    for k, p in cur.items():
        sym, price = p.get("symbol"), _f(p.get("current_price"))
        entry, sl, tp = _f(p.get("entry_price")), _f(p.get("stop_loss_price")), _f(p.get("target_profit_price"))
        pct = _f(p.get("unrealized_pnl_pct"))
        old = prev.get(k)
        st = {"sl": sl, "trail": bool(p.get("trailing_stop_activated")), "be": bool(p.get("break_even_activated")),
              "near_sl": False, "near_tp": False, "paper": bool(p.get("is_paper")), "sym": sym, "cur": p.get("currency")}
        msgs: List[str] = []
        if old is None:
            if not first_run:
                bk = f" | borsa yedek stopu {px(_f(p.get('backup_stop_price')))}" if _f(p.get("backup_stop_price")) > 0 else ""
                msgs.append(f"🟢 <b>YENİ POZİSYON</b> {esc(sym)} [{venue(p)}]\nGiriş {px(entry)} | SL {px(sl)} | TP {px(tp)}{bk}")
        else:
            if sl > 0 and old.get("sl", 0) > 0 and sl > old["sl"] * (1 + SL_MOVE_PCT / 100.0):
                lock = (sl / entry - 1) * 100 if entry > 0 else 0.0
                tail = f" — <b>kâr kilitli</b>: stop girişin %{lock:.2f} üstünde" if lock > 0 else f" — risk girişin %{abs(lock):.2f} altına daraldı"
                msgs.append(f"🔒 <b>STOP YÜKSELDİ</b> {esc(sym)} [{venue(p)}]: {px(old['sl'])} → {px(sl)}{tail} (anlık %{pct:+.2f})")
            if st["trail"] and not old.get("trail"):
                msgs.append(f"🧲 <b>İZ SÜREN STOP DEVREDE</b> {esc(sym)} [{venue(p)}]: zirve {px(_f(p.get('highest_price_seen')))}, stop {px(sl)} (anlık %{pct:+.2f})")
            if st["be"] and not old.get("be"):
                msgs.append(f"⚖️ <b>BAŞA-BAŞ</b> {esc(sym)} [{venue(p)}]: stop giriş seviyesine çekildi, sermaye korumada")
            st["near_sl"], st["near_tp"] = old.get("near_sl", False), old.get("near_tp", False)
        if price > 0 and sl > 0:
            d_sl = (price - sl) / price * 100
            if d_sl <= NEAR_PCT and not st["near_sl"] and old is not None:
                msgs.append(f"⚠️ <b>STOPA YAKIN</b> {esc(sym)} [{venue(p)}]: fiyat {px(price)}, stop {px(sl)} (%{d_sl:.2f} uzakta, anlık %{pct:+.2f})")
                st["near_sl"] = True
            elif d_sl > NEAR_RESET_PCT:
                st["near_sl"] = False
        if price > 0 and tp > 0:
            d_tp = (tp - price) / price * 100
            if d_tp <= NEAR_PCT and not st["near_tp"] and old is not None:
                msgs.append(f"🎯 <b>HEDEFE YAKIN</b> {esc(sym)} [{venue(p)}]: fiyat {px(price)}, hedef {px(tp)} (%{d_tp:.2f} kaldı, anlık %{pct:+.2f})")
                st["near_tp"] = True
            elif d_tp > NEAR_RESET_PCT:
                st["near_tp"] = False
        (paper if st["paper"] else live).extend(msgs)
        state[k] = st
    if not first_run:
        for k, old in prev.items():
            if k in cur:
                continue
            sym = old.get("sym")
            h = next((t for t in history if str(t.get("symbol")) == str(sym)), None)
            if h:
                net = _f(h.get("net_pnl"))
                why = REASONS.get(str(h.get("reason")), str(h.get("reason") or "?"))
                icon = "✅" if net > 0 else ("❌" if net < 0 else "➖")
                unit = "₺" if str(old.get("cur", "")).upper() == "TRY" else "$"
                line = (f"{icon} <b>KAPANDI</b> {esc(sym)} [{'KÂĞIT' if old.get('paper') else 'GERÇEK'}]: {esc(why)} | "
                        f"giriş {px(_f(h.get('entry_price')))} → çıkış {px(_f(h.get('exit_price')))} | net {net:+,.2f} {unit}")
            else:
                line = f"➖ <b>KAPANDI</b> {esc(sym)} [{'KÂĞIT' if old.get('paper') else 'GERÇEK'}] (kapanış kaydı henüz yok)"
            (paper if old.get("paper") else live).append(line)
    return live, paper, state


def profile_warnings(r: Dict[str, Any]) -> List[str]:
    """Kanıta dayalı (tek rejim ölçümü) zayıf profil işaretleri."""
    w = []
    if 0 < _f(r.get("atr_pct"), 1.0) < 0.5:
        w.append("yavaş (ATR<%0.5: +%4 için zayıf)")
    if 0 < _f(r.get("volume_ratio"), 1.0) < 0.8:
        w.append("sessiz hacim")
    if r.get("is_late_fomo"):
        w.append("geç kalınmış")
    return w


def podium_lines(rows: List[Dict[str, Any]], n: int = 4) -> Tuple[List[str], List[str]]:
    """(satırlar, sembol listesi). Podyum-uygunlar önce; hiç yoksa ilk sıralar 'neden girilmiyor' ile."""
    rows = sorted(rows, key=lambda r: _f(r.get("rank_index"), 9999))
    elig = [r for r in rows if r.get("podium_eligible")][:n]
    pick = elig or rows[:n]
    out = []
    for r in pick:
        phase = PHASES.get(str(r.get("momentum_phase")), str(r.get("momentum_phase") or "?"))
        gate = "GİRİŞE AÇIK" if r.get("decision_gate") == "ALLOW_ENTRY" else ("VERİ YOK" if r.get("decision_gate") == "DATA_BLOCKED" else "KAPALI")
        ready = " | kalıcılık ✓" if r.get("entry_ready") else ""
        warn = profile_warnings(r)
        wtxt = f"\n   ⚠️ {esc(', '.join(warn))}" if warn else ""
        out.append(f"{int(_f(r.get('rank_index'), 0))}. <b>{esc(r.get('symbol'))}</b> {px(_f(r.get('price')))} (%{_f(r.get('change_pct')):+.2f}) "
                   f"| {esc(phase)} | {gate}{ready} | RSI {_f(r.get('rsi')):.0f} hacim {_f(r.get('volume_ratio')):.2f}x{wtxt}")
    return out, [str(r.get("symbol")) for r in pick]


def build_digest(positions: List[Dict[str, Any]], grouped: Dict[str, List[Dict[str, Any]]], truth: Dict[str, Any],
                 prev: Dict[str, Any], paper_events: List[str], now: Optional[float] = None, tz_label: str = "") -> Tuple[Optional[str], Dict[str, Any]]:
    """SAF: (gönderilecek metin ya da None, yeni durum). Parmak izi değişmediyse ve 60 dk dolmadıysa None (tekrar YOK)."""
    now = time.time() if now is None else now
    real = [p for p in positions if not p.get("is_paper")]
    paper = [p for p in positions if p.get("is_paper")]
    lines: List[str] = [f"🛰️ <b>KARARGAH ÖZETİ</b> {esc(tz_label)}"]
    lines.append("\n💼 <b>Gerçek pozisyonlar</b>" if real else "\n💼 Gerçek pozisyon yok")
    for p in real:
        sl, bk = _f(p.get("stop_loss_price")), _f(p.get("backup_stop_price"))
        flag = " 🧲iz" if p.get("trailing_stop_activated") else ""
        lock = " 🔒kâr kilitli" if sl > _f(p.get("entry_price")) > 0 else ""
        bks = f" | borsa stopu {px(bk)}" if bk > 0 else (" | borsa stopu YOK" if "TR" in venue(p) else "")
        lines.append(f"• {esc(p.get('symbol'))} [{venue(p)}] %{_f(p.get('unrealized_pnl_pct')):+.2f} ({money(p, _f(p.get('unrealized_pnl')))}) "
                     f"| SL {px(sl)} TP {px(_f(p.get('target_profit_price')))}{bks}{flag}{lock}")
    if paper:
        tot = sum(_f(p.get("unrealized_pnl")) for p in paper)
        dup = {}
        for p in paper:
            dup[(p.get("symbol"), p.get("opened_at"))] = dup.get((p.get("symbol"), p.get("opened_at")), 0) + 1
        dups = [s for (s, _o), c in dup.items() if c > 1]
        lines.append(f"🧪 Kâğıt defter: {len(paper)} pozisyon, açık K/Z {tot:+.2f} $" + (f" | ⚠️ kopya kayıt: {esc(', '.join(dups))}" if dups else ""))
    if paper_events:
        lines.append("🧪 Son kâğıt olaylar:\n" + "\n".join("   " + e for e in paper_events[-6:]))
    pod, syms = podium_lines((grouped or {}).get("CRYPTO", []))
    prev_syms = prev.get("podium", [])
    lines.append("\n🏁 <b>Kripto podyumu</b>")
    lines.extend(pod or ["(tahta verisi yok)"])
    new_in = [s for s in syms if s not in prev_syms] if prev_syms else []
    out_of = [s for s in prev_syms if s not in syms] if prev_syms else []
    if new_in or out_of:
        lines.append(f"↕️ Değişim: {'girdi ' + esc(', '.join(new_in)) if new_in else ''}{' | ' if new_in and out_of else ''}{'çıktı ' + esc(', '.join(out_of)) if out_of else ''}")
    st = (truth or {}).get("strategy_tournament") or {}
    sc = ((truth or {}).get("scenario") or {}).get("CRYPTO") or {}
    rv = ((truth or {}).get("rank_variant_tournament") or {}).get("ileri") or {}
    lead = max(((k, v) for k, v in rv.items() if v.get("n") and k != "TAHTA"), key=lambda kv: kv[1].get("ort_net_%") or -99, default=None)
    tline = f"\n🧭 Senaryo: {esc(sc.get('scenario', '?'))}/{esc(sc.get('posture', '?'))} | turnuva duruşu: <b>{esc(st.get('stance', '?'))}</b>"
    fam = st.get("families") or {}
    if fam:
        tline += " (" + ", ".join(f"{esc(k)} n={v.get('n')} net %{v.get('ort_net_%')}" for k, v in fam.items()) + ")"
    if lead:
        tline += f"\n🏎️ Sıralama turnuvası lideri (ileri): {esc(lead[0])} n={lead[1]['n']} net %{lead[1]['ort_net_%']}"
    lines.append(tline)
    fp_src = "|".join([f"{p.get('symbol')}:{round(_f(p.get('unrealized_pnl_pct')) * 2) / 2}:{round(_f(p.get('stop_loss_price')), 4)}" for p in real]
                      + [",".join(syms), str(st.get("stance")), str(sc.get("scenario")), str(len(paper))])
    # kâğıt olay sayısı parmak izine GİRMEZ: gönderimden sonra olaylar temizlenince aynı özet yeniden gidiyordu (tekrar)
    fp = hashlib.sha1(fp_src.encode("utf-8")).hexdigest()[:16]
    silent_too_long = now - float(prev.get("sent_ts", 0.0) or 0.0) >= DIGEST_MAX_SILENCE_S
    new_state = dict(prev)
    if fp == prev.get("fp") and not silent_too_long:
        return None, new_state
    new_state.update(fp=fp, sent_ts=now, podium=syms)        # podyum değişimi son GÖNDERİLEN özete göre ölçülür
    return "\n".join(lines), new_state
