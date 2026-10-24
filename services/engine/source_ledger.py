"""
KAYNAK DEFTERİ — canlı manuel alımlar, botun otonom girişleri ve gölge arena birikimi AYRI gruplar olarak ölçülür.
==================================================================================================================
Neden (24 Eki 2026): trade_history girişin kimden geldiğini (admin MANUEL mi, bot OTONOM mu) kaydetmiyordu; admin seçimi ile podyum
kıyaslanamıyordu ve deneyim belleğinde iki kaynak karışıyordu. Burada:
  * Her kapanış (kısmi dahil) salt-ekleme jsonl'e kaynağıyla ve GİRİŞ ANI bağlamıyla (konsey rejimi, tape, DYL sırası, rütbe, faz,
    podyum/flash bayrağı) yazılır. Bağlam kapanışta değil girişte kaydedilir (sonuç sızıntısı yok).
  * Karne üç grubu (MANUEL / OTONOM / GÖLGE = darwin_arena_closed.jsonl) rejim x pazar kırılımıyla yan yana verir; manuel ve otonom
    girişler DYL'nin hangi sırasından geldi (sıra kovası) ayrıca ölçülür.
  * Hüküm: sembol-gün kümeli t, n>=30 küme ve >=3 gün; deneme barajı trial_bar. Az örnekte 'YETERSİZ' (uydurma kesinlik yok).
Bu modül hiçbir işlemi değiştirmez; yalnız kayıt ve ölçüm.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

LOG_PATH = os.path.join("data", "live_trade_closes.jsonl")
ARENA_PATH = os.path.join("data", "darwin_arena_closed.jsonl")
MIN_CLUSTERS = 30
MIN_DAYS = 3
RANK_BUCKETS = ((1, 3), (4, 10), (11, 30), (31, 10 ** 6))
# Gerçek dolum olmayan kapanışlar (emir dolmadı / ağ geri alımı / senkron kapanış): işlem değildir; Kelly'ye, karneye girmez.
NON_TRADE_REASONS = frozenset({"NETWORK_ERROR_ROLLBACK", "CANCELED_TIMEOUT", "CLOSED_OFFLINE_SYNC", "OFFLINE_SYNC", "MANUAL_SYNC",
                               "SYNC_CLOSE", "SIMULATION_CLOSE", "SHADOW_CLOSED"})
# borsadan senkronla bulunan pozisyonlar (admin'in borsada elle aldıkları dahil): live_stream sync_/binance_tr_, position_router alpaca_
SYNC_PREFIXES = ("sync_", "binance_tr_", "alpaca_")
_lock = threading.Lock()
_cache: Dict[str, Any] = {}


def log_path() -> str:
    """Testler gerçek defteri kirletmesin: SOURCE_LEDGER_PATH ile yönlendirilebilir (deploy de data/*.jsonl'i dışlar)."""
    return os.environ.get("SOURCE_LEDGER_PATH") or LOG_PATH


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def entry_context(symbol: str) -> Dict[str, Any]:
    """Giriş anı bağlamı: konsey rejimi/duruşu + köprü satırı (DYL sırası, rütbe, faz, tape, podyum, flash). Yoksa None alanlar."""
    ctx: Dict[str, Any] = {"regime": None, "stance": None, "tape": None, "tier": None, "rank": None, "phase": None,
                           "podium": None, "flash": None}
    try:
        from services.engine.autonomous_council import autonomous_council
        s = autonomous_council.current_state or {}
        ctx["regime"] = str(s.get("active_regime") or "").upper() or None
        ctx["stance"] = str(s.get("active_stance") or "").upper() or None
    except Exception:
        pass
    try:
        from services.engine.rank_bridge import get_row
        r = get_row(symbol, max_age=300.0) or {}
        if r:
            ctx.update({"tape": r.get("tape"), "tier": r.get("tier"), "rank": r.get("rank_index"), "phase": r.get("momentum_phase"),
                        "podium": bool(r.get("podium_eligible")), "flash": bool(r.get("is_flash"))})
    except Exception:
        pass
    return ctx


def source_of(pos: Any) -> str:
    pid = str(getattr(pos, "id", ""))
    if pid.startswith(SYNC_PREFIXES) or getattr(pos, "source", "") == "BINANCE_TR_SYNC":
        return "BORSA_SENK"                       # botun kararı değil (ve binance_tr_ satırları TRY cinsinden)
    if getattr(pos, "tr_live", False):
        return "OTONOM_TR"
    if str(getattr(pos, "id", "")).startswith("SHADOW"):
        return "GÖLGE_POZ"
    return "MANUEL" if (getattr(pos, "source", "") == "MANUEL" or getattr(pos, "is_manual", False)) else "OTONOM"


def build_record(pos: Any, trade_log: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """SAF: kapanış satırı. Bağlam pozisyona girişte yazılan entry_ctx'ten okunur (yoksa None; sonradan uydurulmaz)."""
    e, q, net = _f(trade_log.get("entry_price")), _f(trade_log.get("quantity")), _f(trade_log.get("net_pnl")) or 0.0
    notional = (e or 0.0) * (q or 0.0)
    return {
        "ts": time.time() if now is None else now, "pos_id": trade_log.get("pos_id"), "symbol": trade_log.get("symbol"),
        "market": trade_log.get("market") or getattr(pos, "market", None), "source": source_of(pos),
        "is_paper": bool(getattr(pos, "is_paper", False)), "reason": trade_log.get("reason"),
        "partial": str(trade_log.get("reason") or "").startswith("PARTIAL"), "opened_at": trade_log.get("opened_at"),
        "entry_price": e, "exit_price": _f(trade_log.get("exit_price")), "quantity": q, "notional": round(notional, 6),
        "net_pnl": net, "net_pct": round(net / notional * 100.0, 4) if notional > 0 else None,
        "entry": dict(getattr(pos, "entry_ctx", None) or {}),
    }


def record_close(pos: Any, trade_log: Dict[str, Any], path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Kapanışı salt-ekleme günlüğe yazar ve trade_log'a 'source' ekler. Hata yutulur (ticaret hattını etkilemez)."""
    try:
        rec = build_record(pos, trade_log)
        trade_log["source"] = rec["source"]
        path = path or log_path()
        with _lock:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    except Exception:
        return None


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("{"):
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
    except FileNotFoundError:
        pass
    return out


def _by_pos_id(path: str) -> Dict[str, Dict[str, Any]]:
    """pos_id -> son kayıt; dosya değişmedikçe (mtime+boyut) yeniden okunmaz."""
    try:
        st = os.stat(path)
        sig = (path, st.st_mtime, st.st_size)
    except OSError:
        return {}
    if _cache.get("sig") != sig:
        by_id: Dict[str, Dict[str, Any]] = {}
        for r in _read_jsonl(path):
            if r.get("pos_id"):
                by_id[str(r["pos_id"])] = r
        _cache.update(sig=sig, by_id=by_id)
    return _cache["by_id"]


def enrich_history(history: List[Dict[str, Any]], path: Optional[str] = None) -> List[Dict[str, Any]]:
    """trade_history DB'den yüklenince 'source'/'market' yoktur (tabloda sütun yok); kaynak defterinden pos_id ile geri doldurulur.
    Defterde olmayan eski satırlar dokunulmadan kalır (kaynak uydurulmaz)."""
    by_id = _by_pos_id(path or log_path())
    for t in history or []:
        r = by_id.get(str(t.get("pos_id")))
        if r:
            t.setdefault("source", r.get("source"))
            if not t.get("market") and r.get("market"):
                t["market"] = r["market"]
    return history


def is_autonomous(t: Dict[str, Any]) -> bool:
    """Kelly/boyutlandırma girdisi: botun kendi GERÇEK dolumlu işlemleri. Dışarıda: admin MANUEL alımları, gölge pozisyonlar,
    borsa senkronu pozisyonları (sync_/binance_tr_; kaynağı defterde olmasa da pos_id'den tanınır) ve dolum olmayan kapanışlar
    (emir dolmadı / ağ geri alımı / senkron). Kaynağı bilinmeyen eski satırlar dahil kalır: ayırt edilemez, önceki davranış korunur."""
    if t.get("is_shadow") or t.get("source") in ("MANUEL", "GÖLGE_POZ", "BORSA_SENK"):
        return False
    if str(t.get("pos_id") or "").startswith(SYNC_PREFIXES + ("SHADOW",)):
        return False
    return t.get("reason") not in NON_TRADE_REASONS


def _day(ts: Any) -> Optional[str]:
    t = _f(ts)
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d") if t else None


def merge_positions(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """SAF: kısmi kapanışlar pozisyon başına birleşir (net = toplam net_pnl / toplam nominal). Son satırın zamanı/gerekçesi."""
    by: Dict[str, Dict[str, Any]] = {}
    for r in sorted(rows, key=lambda x: _f(x.get("ts")) or 0.0):
        k = str(r.get("pos_id") or f"{r.get('symbol')}|{r.get('ts')}")
        m = by.setdefault(k, {**r, "net_pnl": 0.0, "notional": 0.0, "legs": 0})
        m["net_pnl"] += _f(r.get("net_pnl")) or 0.0
        m["notional"] += _f(r.get("notional")) or 0.0
        m["legs"] += 1
        m["ts"], m["reason"] = r.get("ts"), r.get("reason")
        if r.get("entry"):
            m["entry"] = r["entry"]
    out = []
    for m in by.values():
        m["net_pct"] = round(m["net_pnl"] / m["notional"] * 100.0, 4) if m["notional"] > 0 else None
        out.append(m)
    return out


def arena_rows(path: str = ARENA_PATH) -> List[Dict[str, Any]]:
    """Gölge arena kapanışları aynı biçime çevrilir. GÖLGE_PODYUM (router/arena seçimi) ile GÖLGE_DOLGU (fill/explore: kota
    doldurma, keşif) ayrı: dolgu satırları podyum değildir, admin seçimiyle kıyas podyumla yapılmalı."""
    out = []
    for r in _read_jsonl(path):
        c = r.get("council") or {}
        src = "GÖLGE_DOLGU" if (r.get("fill") or r.get("explore")) else "GÖLGE_PODYUM"
        out.append({"ts": r.get("closed_ts"), "symbol": r.get("symbol"), "market": r.get("group"), "source": src,
                    "net_pct": _f(r.get("net_pct")), "reason": r.get("outcome"),
                    "entry": {"regime": c.get("regime") or None, "stance": c.get("stance") or None, "tier": r.get("tier"),
                              "rank": r.get("rank"), "phase": (r.get("feat") or {}).get("phase"),
                              "tape": (r.get("feat") or {}).get("tape"), "flash": bool(r.get("flash"))}})
    return out


def stats(rows: List[Dict[str, Any]], trials: int = 1) -> Dict[str, Any]:
    """SAF: n, sembol-gün kümeli ort. net ve t, gün sayısı, isabet; hüküm n>=30 küme + >=3 gün + deneme barajı."""
    rows = [r for r in rows if _f(r.get("net_pct")) is not None]
    cl: Dict[Any, List[float]] = {}
    for r in rows:
        cl.setdefault((r.get("symbol"), _day(r.get("ts"))), []).append(float(r["net_pct"]))
    means = [sum(v) / len(v) for v in cl.values()]
    days = len({_day(r.get("ts")) for r in rows})
    out: Dict[str, Any] = {"n": len(rows), "clusters": len(means), "days": days,
                           "mean_net": round(sum(r["net_pct"] for r in rows) / len(rows), 3) if rows else None,
                           "mean_cluster": round(sum(means) / len(means), 3) if means else None,   # t bu ortalamaya aittir
                           "win_pct": round(100.0 * sum(1 for r in rows if r["net_pct"] > 0) / len(rows), 1) if rows else None,
                           "t": None}
    if len(means) >= 2:
        mu = sum(means) / len(means)
        sd = math.sqrt(sum((x - mu) ** 2 for x in means) / (len(means) - 1))
        out["t"] = round(mu / (sd / math.sqrt(len(means))), 2) if sd > 0 else None
    from services.engine.trial_bar import required_t
    out["required_t"] = required_t(trials)
    if len(means) < MIN_CLUSTERS or days < MIN_DAYS or out["t"] is None:
        out["verdict"] = "YETERSİZ"
    elif out["t"] >= out["required_t"]:
        out["verdict"] = "KANIT+"
    elif out["t"] <= -out["required_t"]:
        out["verdict"] = "KANIT-"
    else:
        out["verdict"] = "BELİRSİZ"
    return out


def _rank_bucket(v: Any) -> str:
    x = _f(v)
    if x is None:
        return "sırasız"
    for lo, hi in RANK_BUCKETS:
        if lo <= x <= hi:
            return f"{lo}-{hi}" if hi < 10 ** 6 else f"{lo}+"
    return "sırasız"


def scorecard(live: List[Dict[str, Any]], shadow: List[Dict[str, Any]]) -> Dict[str, Any]:
    """SAF: kaynak grubu başına toplam, rejim, pazar, rejim x pazar ve giriş sırası kovası kırılımı (gruplar karışmaz)."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    real = [m for m in merge_positions(live) if m.get("reason") not in NON_TRADE_REASONS]   # dolmamış emir / geri alım işlem değil
    for r in real + list(shadow):
        groups.setdefault(r.get("source") or "?", []).append(r)
    cells = {"rejim": lambda r: (r.get("entry") or {}).get("regime") or "?",
             "pazar": lambda r: r.get("market") or "?",
             "rejim_x_pazar": lambda r: f"{(r.get('entry') or {}).get('regime') or '?'}|{r.get('market') or '?'}",
             "giriş_sırası": lambda r: _rank_bucket((r.get("entry") or {}).get("rank"))}
    n_cells = sum(len({fn(r) for r in rs}) for rs in groups.values() for fn in cells.values())
    out: Dict[str, Any] = {}
    for g, rs in sorted(groups.items()):
        block: Dict[str, Any] = {"toplam": stats(rs, trials=max(1, n_cells))}
        for name, fn in cells.items():
            keys = sorted({fn(r) for r in rs})
            block[name] = {k: stats([r for r in rs if fn(r) == k], trials=max(1, n_cells)) for k in keys}
        out[g] = block
    return {"gruplar": out, "deneme_sayısı": n_cells,
            "kural": f"hüküm: sembol-gün kümeli t >= deneme barajı, n>={MIN_CLUSTERS} küme, >={MIN_DAYS} gün; gruplar birbirine karışmaz"}


def report(path: Optional[str] = None, arena_path: str = ARENA_PATH) -> Dict[str, Any]:
    live = _read_jsonl(path or log_path())
    rep = scorecard(live, arena_rows(arena_path))
    rep["mode"] = "ÖLÇÜM (hiçbir işlemi değiştirmez)"
    rep["canlı_kayıt"] = len(live)
    return rep
