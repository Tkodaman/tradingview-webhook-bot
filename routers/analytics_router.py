"""
Uzman Analitik Uc Noktalari (Expert Analytics Endpoints)
Expectancy/Kelly, Korelasyon Isi Haritasi ve Strateji Router paneli icin veri sağlar.
"""
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from core.security import verify_ip
from services.market_feed.live_stream import live_trade_manager
from services.intelligence.market_regime_detector import market_regime_detector
from services.risk_engine.expert_analytics import expert_analytics_engine
from services.engine.bot_thought_stream import bot_thought_stream

router = APIRouter(dependencies=[Depends(verify_ip)])


@router.get("/expectancy")
def get_expectancy():
    """
    Gerçek işlem geçmişinden Expectancy (Beklenen Değer) ve Kelly Fraction hesaplar.
    """
    return expert_analytics_engine.get_expectancy_kelly(live_trade_manager.trade_history)


@router.get("/correlation")
def get_correlation():
    """
    Açık pozisyonların anlık fiyatlarından biriken zaman serisiyle korelasyon ısı haritası üretir.
    """
    return expert_analytics_engine.get_correlation_heatmap(live_trade_manager.positions)


@router.get("/strategy-map")
def get_strategy_map():
    """
    Piyasa Rejimi Tespit Motoru'nun son ürettiği sonuçlardan strateji haritası.
    Aktif Risk & Frekans Modu'nun her sembole otonom uyguladığı canlı TP/SL dahildir.
    """
    from core.config import settings
    return {
        "current_risk_mode": settings.current_risk_mode,
        "strategies": expert_analytics_engine.get_strategy_map(),
    }


def _sync_autonomous_internal_monologue():
    """
    Botun iç sesi — YALNIZ ÖLÇÜLEN DURUMDAN (dosya/pozisyon/kayıp serisi/seans). Kural: her cümle bir veri alanına dayanır;
    ölçülmeyen şey (emir defteri, karanlık havuz, vadeli endeks, 'milisaniyelik denetim') İDDİA EDİLMEZ, eksik alan varsayılan
    sayıyla doldurulmaz (o satır yazılmaz). Aynı içerik tekrar yazılmaz (bot_thought_stream.add_throttled + içerik değişim şartı).
    """
    try:
        import json
        from pathlib import Path
        BASE_DIR = Path(__file__).resolve().parent.parent

        # 1. Darwin podyumu / karantina — yalnız dosyada gerçekten bulunan sayılarla
        weights_file = BASE_DIR / "data" / "darwin_learned_weights.json"
        if weights_file.exists():
            try:
                with open(weights_file, "r", encoding="utf-8") as f:
                    wdata = json.load(f)
                for sym, info in list((wdata.get("proven_winners") or {}).items())[:2]:
                    ret, bonus = info.get("recent_pnl_pct"), info.get("score_bonus")
                    if ret is None or bonus is None:
                        continue
                    bot_thought_stream.add_throttled(
                        category="🧬 Darwin Podyumu", symbol=sym,
                        message=f"{sym}: arena kaydında %{float(ret):+.2f}; sıralama puanına {float(bonus):+.1f} (sınır -8/+5) uygulanıyor.",
                        level="SUCCESS", cooldown_sec=1800)
                for sym, info in list((wdata.get("penalized_symbols") or {}).items())[:2]:
                    pen = info.get("score_penalty")
                    if pen is None:
                        continue
                    bot_thought_stream.add_throttled(
                        category="🧪 Darwin Karantina", symbol=sym,
                        message=f"{sym}: arena kaydındaki kayıp nedeniyle sıralama puanına {float(pen):+.1f} ceza (süreli).",
                        level="WARNING", cooldown_sec=1800)
            except Exception:
                pass

        # 2. Kayıp serisi ve GERÇEK lot çarpanı (kelly_criterion kuralının aynısı: son 3 gerçek işlem zararsa 0.25x)
        try:
            real = [t for t in (live_trade_manager.trade_history or []) if not t.get("is_shadow")]
            last3 = real[:3]
            if len(real) >= 5 and len(last3) == 3 and all(float(t.get("net_pnl", 0.0)) < 0 for t in last3):
                bot_thought_stream.add_throttled(
                    category="🛡️ Kasa Kalkanı", symbol="RISK_ENGINE",
                    message=f"Son 3 gerçek işlem zararla kapandı ({', '.join(str(t.get('symbol')) for t in last3)}): yeni pozisyon lot çarpanı 0.25x.",
                    level="WARNING", cooldown_sec=1800)
        except Exception:
            pass

        # 3. Açık pozisyonlar — pozisyon nesnesindeki GERÇEK stop/kâr-kilidi durumu
        open_positions = [p for p in live_trade_manager.positions.values() if p.status == "OPEN"]
        for p in open_positions[:3]:
            pnl = float(p.unrealized_pnl_pct or 0.0)
            sl, tp = float(p.stop_loss_price or 0.0), float(p.target_profit_price or 0.0)
            state = "kâr kilidi (trailing) aktif" if p.trailing_stop_activated else ("stop başabaşa çekildi" if p.break_even_activated else "ilk stop yerinde")
            bot_thought_stream.add_throttled(
                category="💼 Pozisyon Nöbetçisi", symbol=p.symbol,
                message=f"{p.symbol} %{pnl:+.2f} | stop {sl:g} | hedef {tp:g} | {state}.",
                level="SUCCESS" if pnl >= 1.0 else ("WARNING" if pnl < -1.5 else "INFO"), cooldown_sec=600)
        if open_positions:
            try:
                from routers.market_router import SHADOW_QUOTA, SHADOW_TOTAL_MAX
                cnt = {"CRYPTO": 0, "NASDAQ": 0, "BIST": 0}
                for p in open_positions:
                    mk = "CRYPTO" if ("USDT" in p.symbol or p.market == "CRYPTO") else ("BIST" if p.market == "BIST" else "NASDAQ")
                    cnt[mk] += 1
                bot_thought_stream.add_throttled(
                    category="🛑 Pozisyon Kotası", symbol="GLOBAL",
                    message=f"Açık gerçek pozisyon: kripto {cnt['CRYPTO']}, NASDAQ {cnt['NASDAQ']}, BIST {cnt['BIST']} "
                            f"(gölge arena kotası {SHADOW_QUOTA['CRYPTO']}/{SHADOW_QUOTA['NASDAQ']}/{SHADOW_QUOTA['BIST']}, toplam {SHADOW_TOTAL_MAX}).",
                    level="INFO", cooldown_sec=1800)
            except Exception:
                pass

        # 4. Seans — market_hours'un kendi mesajı (uydurma 'NQ vadeli izleniyor' yok)
        try:
            from services.risk_engine.market_hours import market_hours_validator
            ok_, msg_, det_ = market_hours_validator.is_market_open("NASDAQ")
            # Veri tazeliği DÜRÜST: fiyat Alpaca IEX'ten canlı; ana seansta 15/60 dk RSI/MACD/EMA da taze (nasdaq_fresh) — o an kaç sembolde
            # katman varsa söylenir; kalan göstergeler (hacim, EMA200, ADX, 120 dk) TradingView'den 15 dk gecikmeli.
            try:
                from services.data_ingestion import nasdaq_fresh as _nf
                _n_fresh = len(_nf._instance.layers) if _nf._instance is not None else 0
            except Exception:
                _n_fresh = 0
            if str(det_.get("session", "")).upper() in ("CLOSED", "", "?"):
                _fresh_txt = "veriler son kapanıştan; seans açılınca fiyat canlı, 15/60 dk göstergeler taze"
            elif _n_fresh:
                _fresh_txt = f"fiyat canlı, {_n_fresh} sembolde 15/60 dk RSI/MACD/EMA taze; hacim ve diğer göstergeler 15 dk gecikmeli"
            else:
                _fresh_txt = "fiyat canlı (Alpaca); göstergeler 15 dk gecikmeli"
            bot_thought_stream.add_throttled(
                category="🦅 NASDAQ Seansı", symbol="WALL_STREET",
                message=f"{msg_} (oturum: {det_.get('session', '?')}; {_fresh_txt}).",
                level="INFO", cooldown_sec=1800)
        except Exception:
            pass

        # 5. Kâr teşhisi: Kanıt Sayacı / Maliyet Bekçisi / Maliyet Gerçeği (services/engine/profit_insights; yalnız ölçülmüş sayılar)
        try:
            from services.engine import profit_insights as _pi
            for _t in _pi.thoughts(_pi.cached_snapshot()):
                bot_thought_stream.add_throttled(category=_t["category"], symbol="GLOBAL", message=_t["message"],
                                                 level=_t["level"], cooldown_sec=1800)
        except Exception:
            pass
    except Exception:
        pass

_thought_stream_cache = {"ts": 0.0, "data": None}

@router.get("/thought-stream")
def get_thought_stream():
    """
    Fakeout Guard, Stop-Hunt Evader ve Korelasyon Filtresi'nin canlı "neden bekliyorum/koruyorum" akışı.
    (Hafif 3sn önbellek ile sunucuyu ve disk I/O'sunu korur)
    """
    import time
    now = time.time()
    if _thought_stream_cache["data"] is not None and (now - _thought_stream_cache["ts"]) < 3.0:
        return _thought_stream_cache["data"]

    _sync_autonomous_internal_monologue()
    res = {
        "thoughts": bot_thought_stream.get_recent(80),
        "crypto_thoughts": bot_thought_stream.get_crypto_recent(40),
        "stock_thoughts": bot_thought_stream.get_stock_recent(40),
    }
    _thought_stream_cache["ts"] = now
    _thought_stream_cache["data"] = res
    return res

@router.get("/profit-insights")
def get_profit_insights():
    """Kâr teşhisi: kâr şelalesi (arena/gerçek/kâğıt), karar hunisi, kanıt sayacı, maliyet bekçisi, maliyet kaynağı, veri sağlığı."""
    from services.engine import profit_insights as _pi
    s = _pi.cached_snapshot()
    return {**s, "thoughts": _pi.thoughts(s)}


@router.get("/knowledge")
async def get_knowledge():
    """Bilgi Merkezi: canlı özet + önemli ayarlar (canlı değer ve config açıklaması) + kavramlar (modüllerin kendi açıklamaları)."""
    import asyncio
    from services.engine import knowledge_hub as _kh
    return await asyncio.to_thread(_kh.snapshot)


@router.get("/asset-advice")
async def get_asset_advice(symbol: str, capital: float = 0.0):
    """Hızlı Pozisyon Aç penceresi: varlığın kendi geçmişinden (menzil, günlük/haftalık balina iğneleri, 90 g taban oran) hesaplanmış SL/TP,
    botun canlı görüşü ve AL/BEKLE/ALMA notu (services/engine/asset_advisor). Emir VERMEZ; ölçülemeyen parça 'veri yok' döner."""
    import asyncio
    from services.engine import asset_advisor as _aa
    sym = (symbol or "").strip().upper()
    if not sym or len(sym) > 24:
        return {"ok": False, "error": "geçersiz sembol"}
    ctx = await asyncio.to_thread(_aa.live_context, sym)
    try:
        return await asyncio.wait_for(asyncio.to_thread(_aa.asset_advisor.advise, sym, capital or None, ctx.get("price"), ctx), timeout=45)
    except asyncio.TimeoutError:
        return {"ok": False, "symbol": sym, "error": "veri kaynağı 45 sn içinde yanıt vermedi"}


class DecisionRequest(BaseModel):
    action: str = Field(..., description="approve | reject | defer | reopen")
    note: str = Field("", max_length=300)


@router.get("/decisions")
def get_decisions():
    """Onay bekleyen kararlar (services/engine/pending_decisions). Onay yalnız KAYDEDİLİR; hiçbir ayar/emir kendiliğinden değişmez."""
    from services.engine import pending_decisions as _pd
    return {"items": _pd.list_items(), "rule": "Onay yalnız kaydedilir; uygulama ayrı ve bilinçli bir adımdır (gerçek para güvenliği)."}


@router.post("/decisions/{item_id}")
def post_decision(item_id: str, req: DecisionRequest):
    from fastapi import HTTPException
    from services.engine import pending_decisions as _pd
    from services.engine import profit_insights as _pi
    try:
        it = _pd.decide(item_id, req.action, req.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _pi._cache["data"] = None                      # panel ve Co-Pilot yeni durumu hemen görsün
    try:
        bot_thought_stream.add_throttled(category="🗳️ Admin Kararı", symbol="GLOBAL",
                                         message=f"{it['title']}: {it['status']}{(' — ' + _pd.scrub(req.note)) if req.note else ''} (kayıt; otomatik uygulama yok).",
                                         level="INFO", cooldown_sec=1)
    except Exception:
        pass
    return {"item": it}


@router.get("/ai-opportunities")
async def get_ai_opportunities():
    try:
        from services.data_ingestion.tradingview_live_client import tradingview_live_client
        indicators = tradingview_live_client.get_all_indicators() or {}
        missiles = []
        for sym, d in indicators.items():
            if not isinstance(d, dict):
                continue
            vol = float(d.get("volume_ratio") or 1.0)
            xr = float(d.get("xray_ratio") or 1.0)
            rsi = float(d.get("rsi") or 50.0)
            if vol >= 1.8 and xr >= 1.20 and 45.0 <= rsi <= 68.0:
                clean_sym = sym.replace("BINANCE:", "").replace("CRYPTO:", "")
                missiles.append(f"🚀 {clean_sym} (Hacim {vol:.1f}x | XR {xr:.2f} | RSI {rsi:.0f})")
        if missiles:
            return {"ai_analysis": " | ".join(missiles[:4]) + " — Önünde %4-%6 Temiz Koşu Alanı Açık!"}
        return {"ai_analysis": "🔭 Piyasada yakıtı dolmuş gerçek füze adayı taranıyor. Hacmi <1.5x olan ölü tahtalar elendi."}
    except Exception:
        return {"ai_analysis": "🔭 Füze avcısı devrede, fırsatlar canlı taranıyor..."}

@router.get("/ai-psychology")
async def get_ai_psychology():
    return {"ai_analysis": "⏳ YZ Psikoloji Analizi (Hız İçin Geçici Devre Dışı)"}

@router.get("/ai-correlation")
async def get_ai_correlation():
    return {"ai_analysis": "⏳ YZ Korelasyon Analizi (Hız İçin Geçici Devre Dışı)"}

def _close_epoch(t: dict):
    """Kapanış anı (UTC epoch). Arşiv 'YYYY-MM-DD HH:MM:SS UTC', hafıza 'YYYY-MM-DD HH:MM:SS' (VPS yerel saati = UTC)."""
    from datetime import datetime, timezone
    raw = str(t.get("closed_at") or t.get("timestamp") or "").replace("T", " ").replace(" UTC", "").strip()[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw[:len(fmt) + 2], fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return None


def merge_shadow_trades(arch_data: list, mem_data: list) -> list:
    """Arşiv + deneyim hafızası; aynı kapanış (sembol + kapanış anı ±60 sn) bir kez sayılır, kronolojik.
    Eskiden anahtar trade_id|sembol_timestamp idi: arşivde ikisi de yok -> 'SEMBOL_None' (621 kayıt 187'ye düştü) ve hafızadaki
    aynı işlemler farklı kimlikle ikinci kez sayılıyordu (2026-10-17 VPS)."""
    seen = {}                                   # sembol -> [kapanış epoch]
    out = []
    for src, rows in ((True, arch_data or []), (False, mem_data or [])):
        for t in rows:
            if not isinstance(t, dict):
                continue
            sym = str(t.get("symbol", "")).upper()
            ep = _close_epoch(t)
            if ep is not None:
                prev = seen.setdefault(sym, [])
                if any(abs(ep - p) <= 60 for p in prev):
                    continue
                prev.append(ep)
            c = dict(t)
            c["_ep"] = ep or 0.0
            if src:
                c["is_shadow"] = True
                c.setdefault("timestamp", str(t.get("closed_at") or "").replace(" UTC", ""))
            out.append(c)
    out.sort(key=lambda x: x.pop("_ep"))
    return out


def _market_of(t: dict) -> str:
    m = str(t.get("market_group") or t.get("market") or "").upper()
    if m in ("CRYPTO", "NASDAQ", "BIST"):
        return m
    s = str(t.get("symbol", "")).upper()
    return "CRYPTO" if s.endswith(("USDT", "TRY")) else "BIST" if s.endswith(".IS") else "NASDAQ"


def _net_pct_row(t: dict) -> float:
    """Maliyet düşülmüş getiri. Kayıtlardaki is_win TUTARSIZ (arşivde zararla kapanmış 22 işlem 'kazanç' işaretli, brüt>=0 tanımı)
    ve pnl_pct her iki kaynakta da BRÜT; bu yüzden kazanç/ortalama tek tip buradan hesaplanır."""
    from services.engine.loss_guard import round_trip_cost_pct
    return float(t.get("pnl_pct", 0) or 0) - round_trip_cost_pct(_market_of(t))


def _is_net_win_row(t: dict) -> bool:
    return _net_pct_row(t) > 0.0


@router.get("/shadow-summary")
def get_shadow_summary():
    """
    Hem data/shadow_history_archive.json hem de experience_memory.json dosyalarındaki
    tüm kapanan işlemleri kümülatif ve kesintisiz olarak birleştirir (Merge & Deduplicate).
    Özet istatistikleri (Win Rate, PnL, Başarı Endeksi) eksiksiz hesaplayarak Seyir Defteri'ne gönderir.
    """
    import json
    import os
    from pathlib import Path
    BASE_DIR = Path(__file__).resolve().parent.parent
    mem_path = BASE_DIR / "experience_memory.json"
    archive_path = BASE_DIR / "data" / "shadow_history_archive.json"
    
    arch_data, mem_data = [], []
    # 1. Kalıcı Gölge Arşivi (Mühürlü Tarihsel Bellek)  2. Genel Deneyim Hafızası
    if archive_path.exists():
        try:
            with open(archive_path, "r", encoding="utf-8") as f:
                arch_data = json.load(f) or []
        except Exception:
            pass
    if mem_path.exists():
        try:
            with open(mem_path, "r", encoding="utf-8") as f:
                mem_data = (json.load(f) or {}).get("trade_history", [])
        except Exception:
            pass
    trades = merge_shadow_trades(arch_data, mem_data)

    # TRY kotalı kayıtlar (NEAR_TRY, OP_TRY...) TL cinsinden: eskiden dolar olarak toplanıyordu (tek NEAR_TRY -1939 TL kaydı
    # özeti -$1873'e çekti; gerçek karşılığı ~-$39). Güncel USDT/TRY (<1 saat) ile çevrilir; yoksa USD'ye 0 yazılır, TL ayrı kalır.
    try:
        import time as _t
        from services.market_feed.live_stream import live_trade_manager as _ltm
        _rate = _ltm.usdtry_rate if (_ltm.usdtry_rate > 0 and _t.time() - _ltm.usdtry_ts <= 3600) else 0.0
    except Exception:
        _rate = 0.0
    for _i, _t_item in enumerate(trades):
        _sym = str(_t_item.get("symbol", "")).upper()
        if _sym.endswith("TRY"):
            _c = dict(_t_item)
            _orig = float(_c.get("pnl_amount", 0) or 0)
            _c["pnl_amount_try"] = _orig
            _c["pnl_amount"] = round(_orig / _rate, 2) if _rate > 0 else 0.0
            _c["currency"] = "TRY->USD" if _rate > 0 else "TRY (kur yok, USD'ye eklenmedi)"
            trades[_i] = _c

    return {"trades": list(reversed(trades))[:30], "stats": summarize_shadow(trades)}


def summarize_shadow(trades: list) -> dict:
    """Seyir Defteri özet istatistikleri (saf; test edilebilir)."""
    total_count = len(trades)
    # Kazanç = maliyet düşülmüş getiri > 0. Eskiden 'is_win OR brüt>0' sayılıyordu: brüt artı / net zararlı işlemler kazanç görünüyor,
    # panel %43.8 derken gerçek net isabet ~%11-23 idi (2026-10-17 VPS ölçümü).
    win_count = len([t for t in trades if _is_net_win_row(t)])
    loss_count = total_count - win_count
    win_rate = round((win_count / total_count * 100.0), 1) if total_count > 0 else 0.0
    total_pnl = round(sum(float(t.get("pnl_amount", 0) or 0) for t in trades), 2)
    total_pnl_pct = round(sum(float(t.get("pnl_pct", 0) or 0) for t in trades), 2)
    # yüzdelerin toplamı anlamsız (%-174 gibi): işlem başı ortalama NET %
    avg_pnl_pct = round(sum(_net_pct_row(t) for t in trades) / total_count, 3) if total_count else 0.0

    total_gain = sum(float(t.get("pnl_amount", 0) or 0) for t in trades if float(t.get("pnl_amount", 0) or 0) > 0)
    total_loss = abs(sum(float(t.get("pnl_amount", 0) or 0) for t in trades if float(t.get("pnl_amount", 0) or 0) < 0))
    profit_factor = round(total_gain / total_loss, 2) if total_loss > 0 else (round(total_gain, 2) if total_gain > 0 else 1.0)

    # Başarı Endeksi (0 - 100 Skoru)
    if total_count == 0:
        success_index = 50.0  # Nötr / Kalibrasyon
    else:
        success_index = round(min(100.0, max(0.0, (win_rate * 0.7) + min(profit_factor * 15.0, 30.0))), 1)

    return {
        "total_trades": total_count,
        "win_count": win_count,
        "loss_count": loss_count,
        "win_rate": win_rate,
        "total_pnl": total_pnl,
        "total_pnl_pct": total_pnl_pct,
        "avg_pnl_pct": avg_pnl_pct,
        "profit_factor": profit_factor,
        "success_index": success_index
    }

@router.get("/shadow-active")
def get_shadow_active():
    """
    Canlı (Açık) Gölge Arena pozisyonlarını döndürür.
    Endeksler ve kapatılmışlar filtrelenir.
    """
    from services.market_feed.live_stream import live_trade_manager
    NON_TRADABLE = {"VIX", "SPY", "QQQ", "DIA", "IWM", "DXY", "USDOLLAR", "XU100", "BIST100", "BTC.D", "ETH.D", "USDT.D"}
    active_shadows = []
    for pos in live_trade_manager.shadow_positions.values():
        clean_sym = pos.symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
        if clean_sym in NON_TRADABLE:
            continue
        if "CLOSED" not in pos.status:
            active_shadows.append(pos.model_dump())
    return {"active_shadows": active_shadows}



@router.get("/offfeed-scorecard")
def get_offfeed_scorecard():
    """Akış-dışı çiftlerin (tokenleştirilmiş hisseler vb.) akıştakilerden AYRI kâr/zarar karnesi. Yalnız ölçüm; n>=30 olmadan hüküm yok."""
    from services.engine.offfeed_scorecard import offfeed_scorecard
    return offfeed_scorecard.summary()


@router.post("/shadow-flush-stale")
@router.get("/shadow-flush-stale")
def flush_stale_shadow_positions(min_hours: float = 24.0, max_pnl_abs: float = 0.5):
    """
    Geçmiş Zombi Pozisyonların Toplu Arşivlenmesi (One-Time / On-Demand Flush):
    24 saatten eski ve %0.5'ten az kımıldamış / testerede donmuş gölge pozisyonları
    temizler, kalıcı arşive gönderir ve yarışma arenasını tazeler.
    """
    from services.market_feed.live_stream import live_trade_manager
    from services.engine.shadow_archive_engine import shadow_archive_engine
    from datetime import datetime, timezone
    
    now = datetime.now(timezone.utc)
    flushed = []
    
    for pid, pos in list(live_trade_manager.shadow_positions.items()):
        if "CLOSED" in pos.status:
            continue
        opened_str = getattr(pos, 'opened_at', '')
        try:
            if 'UTC' in opened_str:
                opened_dt = datetime.strptime(opened_str.replace(' UTC', ''), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            else:
                opened_dt = datetime.fromisoformat(opened_str)
            age_hours = (now - opened_dt).total_seconds() / 3600.0
        except Exception:
            age_hours = 999.0
            
        pnl = float(pos.unrealized_pnl_pct or 0.0)
        if age_hours >= min_hours and abs(pnl) <= max_pnl_abs:
            pos.status = "SHADOW_CLOSED"
            shadow_archive_engine.record_shadow_closed(
                pos=pos, exit_price=pos.current_price, exit_reason="ONE_TIME_STALE_FLUSH",
                is_success=(pnl >= 0), duration_mins=int(age_hours * 60)
            )
            del live_trade_manager.shadow_positions[pid]
            flushed.append({"symbol": pos.symbol, "age_hours": round(age_hours, 1), "pnl_pct": pnl})
            
    if flushed:
        shadow_archive_engine.save_active_positions(live_trade_manager.shadow_positions)
        
    return {
        "status": "SUCCESS",
        "flushed_count": len(flushed),
        "remaining_active": len(live_trade_manager.shadow_positions),
        "flushed_positions": flushed
    }


@router.get("/darwin-stance")
def get_darwin_stance():
    """
    Darwinian Otonom Evrim ve Duruş Motoru Durumu (DEFANS / GUARD vs ATAK).
    2 saatlik döngü, 2 MB birikim eşiği ve öğrenilen kural mutasyonlarını döner.
    """
    from services.engine.darwin_evolution_engine import darwin_evolution_engine
    return darwin_evolution_engine.get_evolution_summary()


@router.post("/darwin-trigger-now")
def trigger_darwin_evolution_now():
    """
    Kullanıcı veya sistem talebiyle anında Darwinian Evrim döngüsünü tetikler.
    """
    from services.engine.darwin_evolution_engine import darwin_evolution_engine
    darwin_evolution_engine.execute_darwinian_synthesis(reason="KULLANICI MANUEL SENTEZ TALEBİ")
    return darwin_evolution_engine.get_evolution_summary()


@router.get("/darwin-podium-audit")
def get_darwin_podium_audit():
    """
    İlk 4 Yarış Adayı (Podium) Birikim, Canlı Doğrulama ve Geri Çekilme Analitik Raporu.
    Kullanıcı Direktifi: 'ilk 4 varlık kutucugunu biriktirerek dogrumu başarılı analiz etmişmiyim
    yarıştırmışmıyım darwinz yarıştırarak oluşan geçmiş bilgilerde esneterek yapılandırmalıyız'
    """
    from services.engine.darwin_podium_tracker import darwin_podium_tracker
    return darwin_podium_tracker.get_podium_analytics()


@router.get("/whale-wick-radar")
def get_whale_wick_radar():
    """
    Balina Panik İğnesi & Likidasyon Avı Radarı (Canlı İğne Mesafeleri ve Çöküş Anatomisi).
    Kullanıcı Direktifi: 'çöküş panik esnasında balinalar ne kadar iğne atıyor seviyelerini ve mesafelerini davranışları ölçmek için harika fırsat!'
    """
    from services.engine.whale_wick_detector import whale_wick_detector
    from services.data_ingestion.tradingview_live_client import tradingview_live_client
    
    live_data = tradingview_live_client.fetch_live_market_data()
    return whale_wick_detector.analyze_universe_wicks(live_data)


@router.get("/regime-council")
def get_regime_council():
    """
    Tier-2: 5 Ajanlı Otonom Rejim ve Senaryo Konseyi (Karar ve Eylem Planı Raporu).
    Kullanıcı Direktifi: 'tüm rejimleri kokla, sahaya ajanlar sal, konsey masaya yatırsın...'
    """
    from services.engine.autonomous_council import autonomous_council
    from services.engine.whale_wick_detector import whale_wick_detector
    from services.data_ingestion.tradingview_live_client import tradingview_live_client
    
    live_data = tradingview_live_client.fetch_live_market_data()
    wick_stats = whale_wick_detector.analyze_universe_wicks(live_data)
    return autonomous_council.convene_regime_council(market_data=live_data, wick_stats=wick_stats)


@router.get("/shadow-archive")
def get_shadow_archive():
    """
    Gölge Arena Kalıcı İşlem Arşivi, Rejim Koşulları ve Darwinist Performans Defteri.
    Kullanıcı Direktifi: 'gölge otonom açılan ve kapatılan işlemler geçmişte kayıtlı kalsın...'
    """
    from services.engine.shadow_archive_engine import shadow_archive_engine
    return shadow_archive_engine.get_archive_analytics()


@router.get("/darwin-arena")
def get_darwin_arena():
    """
    DARWIN GLADYATÖR ARENASI: Saatlik Top-4 Önerilerin Kendi Kendisiyle Yarışı,
    Retrospektif PnL/Hedef Başarı Skoru ve Dinamik Sıralama Genetik Evrimi.
    Kullanıcı Direktifi: 'önerdigin muazzam fırsatları kendi kendinle yarışarak denetleyecek bi saha arena yarat...'
    """
    from services.engine.darwin_tournament_engine import darwin_tournament_engine
    current_ticks = getattr(live_trade_manager, "market_ticks", {})
    return darwin_tournament_engine.get_arena_telemetry(current_ticks=current_ticks)


@router.post("/darwin-enroll-podium")
async def enroll_darwin_podium_candidates(request: Request):
    """
    Darwin Arena 2 Saatlik / 30 Dakikalık Döngüsünden gelen Elit Adayları
    Gölge Arenaya (Shadow Arena) Otonom Alır.
    Kullanıcı Kuralı: Slotların boşalmasına gerek olmadan, açık olanların üzerine
    AYNILARI HARİÇ her gruptan (4 Kripto, 4 NASDAQ, 2 BIST) yeni elit adayları
    yeni 2 saatliğine otonom olarak test ve rapor için dahil eder.
    Dinamik SL, Dinamik TP ve İz Sürücü Kâr Koruma kalkanıyla çalışır.
    """
    from services.market_feed.live_stream import live_trade_manager
    from services.engine.shadow_archive_engine import shadow_archive_engine
    from services.engine.bot_thought_stream import bot_thought_stream
    from core.logger import logger
    
    enrolled = []
    skipped = []
    
    try:
        body = await request.json()
    except Exception:
        body = {}
        
    candidates = body.get("candidates", []) if isinstance(body, dict) else []
    
    # Şu an gölgede aktif olan sembolleri set olarak al ("aynıları hariç")
    active_symbols = set()
    for p in getattr(live_trade_manager, "shadow_positions", {}).values():
        if "SHADOW_OPEN" in getattr(p, "status", ""):
            clean_s = getattr(p, "symbol", "").upper().replace("BINANCE:", "").replace("CRYPTO:", "")
            if clean_s:
                active_symbols.add(clean_s)

    # Matristen yedek aday havuzunu da hazırla (ilk 4'ten bazıları zaten açıksa sıradaki yeni adayları takviye etmek için)
    grouped_matrix = {}
    try:
        from routers.market_router import get_live_market_matrix
        matrix_data = await get_live_market_matrix()
        grouped_matrix = matrix_data.get("grouped", {})
    except Exception as me:
        logger.error(f"[DARWIN ENROLL MATRIX ERROR] {me}")

    # Her döngüde eklenecek taze aday kotaları
    target_quotas = {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}
    enrolled_by_market = {"CRYPTO": 0, "NASDAQ": 0, "BIST": 0}

    # 1. Aşama: Gelen adaylar üzerinden aynıları hariç ekleme
    for c in candidates:
        if not isinstance(c, dict):
            continue
        sym = c.get("symbol")
        if not sym:
            continue
        clean_sym = sym.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
        market = c.get("market", "CRYPTO")
        
        if clean_sym in active_symbols:
            skipped.append(f"{sym} (Zaten Açık)")
            continue

        if enrolled_by_market.get(market, 0) >= target_quotas.get(market, 4):
            continue

        try:
            price = float(c.get("price") or 0.0)
            target_pct = float(c.get("target_pct") or 5.0)
            atr_pct = float(c.get("atr_pct") or 2.0)
            reason = c.get("reason") or "DARWIN_ARENA_ELITE"
            
            # Dinamik SL & TP (Volatilite ve Runway Uyumlu)
            if market == "CRYPTO":
                dyn_sl = min(2.50, max(1.80, atr_pct * 1.1))
                dyn_tp = max(3.50, min(8.0, target_pct if target_pct > 3.0 else dyn_sl * 1.8))
            else:
                dyn_sl = min(2.80, max(2.00, atr_pct * 1.1))
                dyn_tp = max(4.00, min(9.0, target_pct if target_pct > 3.5 else dyn_sl * 1.8))
                
            pos = live_trade_manager.open_shadow_position(
                symbol=sym,
                side="BUY",
                tp_pct=dyn_tp,
                sl_pct=dyn_sl,
                entry_price_override=price,
                reason=f"DARWIN_ARENA ({reason[:30]})",
                market=market,
                bypass_quota=True
            )
            if pos:
                pos_id = getattr(pos, "id", str(pos))
                enrolled.append({
                    "symbol": sym, "market": market, "price": price,
                    "tp_pct": dyn_tp, "sl_pct": dyn_sl, "pos_id": pos_id
                })
                active_symbols.add(clean_sym)
                enrolled_by_market[market] = enrolled_by_market.get(market, 0) + 1
                bot_thought_stream.add_throttled(
                    category="🧬 DARWIN ARENA",
                    symbol=sym,
                    message=f"Podyum Lideri {sym} ({market}) Gölge Arenaya Alındı! [Giriş: ${price:.4f} | TP: +%{dyn_tp:.1f} | SL: -%{dyn_sl:.1f} | 2 Saatlik Test & Kâr Koruma]",
                    level="SUCCESS",
                    cooldown_sec=180
                )
            else:
                skipped.append(sym)
        except Exception as item_err:
            logger.error(f"[DARWIN ENROLL ITEM ERROR] {sym}: {item_err}")
            skipped.append(sym)

    # 2. Aşama: Eğer ilk adaylardan bazıları zaten açıksa ve o grupta kota dolmadıysa, matristeki sıradaki yeni adayları dahil et!
    for m_key, quota in target_quotas.items():
        needed = quota - enrolled_by_market.get(m_key, 0)
        if needed <= 0:
            continue
        for it in grouped_matrix.get(m_key, []):
            if needed <= 0:
                break
            it_sym = it.get("symbol")
            if not it_sym:
                continue
            clean_it_sym = it_sym.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
            if clean_it_sym in active_symbols:
                continue
            
            try:
                it_price = float(it.get("price") or it.get("current_price") or 0.0)
                it_target = float(it.get("runway_pct") or 5.0)
                it_atr = float(it.get("atr_pct") or 2.0)
                it_reason = it.get("reason", "DARWIN_NEXT_IN_LINE")
                
                if m_key == "CRYPTO":
                    dyn_sl = min(2.50, max(1.80, it_atr * 1.1))
                    dyn_tp = max(3.50, min(8.0, it_target if it_target > 3.0 else dyn_sl * 1.8))
                else:
                    dyn_sl = min(2.80, max(2.00, it_atr * 1.1))
                    dyn_tp = max(4.00, min(9.0, it_target if it_target > 3.5 else dyn_sl * 1.8))

                pos = live_trade_manager.open_shadow_position(
                    symbol=it_sym,
                    side="BUY",
                    tp_pct=dyn_tp,
                    sl_pct=dyn_sl,
                    entry_price_override=it_price,
                    reason=f"DARWIN_ARENA ({it_reason[:30]})",
                    market=m_key,
                    bypass_quota=True
                )
                if pos:
                    pos_id = getattr(pos, "id", str(pos))
                    enrolled.append({
                        "symbol": it_sym, "market": m_key, "price": it_price,
                        "tp_pct": dyn_tp, "sl_pct": dyn_sl, "pos_id": pos_id
                    })
                    active_symbols.add(clean_it_sym)
                    enrolled_by_market[m_key] = enrolled_by_market.get(m_key, 0) + 1
                    needed -= 1
                    bot_thought_stream.add_throttled(
                        category="🧬 DARWIN ARENA",
                        symbol=it_sym,
                        message=f"Sıradaki Elit Aday {it_sym} ({m_key}) Gölge Arenaya Eklendi! [Giriş: ${it_price:.4f} | TP: +%{dyn_tp:.1f} | SL: -%{dyn_sl:.1f} | 2 Saatlik Test & Kâr Koruma]",
                        level="SUCCESS",
                        cooldown_sec=180
                    )
            except Exception as backup_err:
                logger.error(f"[DARWIN BACKUP ENROLL ERROR] {it_sym}: {backup_err}")

    return {
        "status": "success",
        "enrolled_count": len(enrolled),
        "enrolled": enrolled,
        "skipped": skipped,
        "active_total": len(getattr(live_trade_manager, "shadow_positions", {}))
    }






@router.get("/loss-analysis")
def loss_analysis():
    """Gölge arena KAYIP NEDEN ANALİZİ (gerçek arşiv, maliyet düşülmüş): birincil nedenler, rejim/piyasa/saat kırılımı,
    en kötü semboller, getiri/risk ve içgörüler. Rastgele/simülasyon veri üretmez."""
    from services.engine.loss_analyzer import analyze_archive
    return analyze_archive()
