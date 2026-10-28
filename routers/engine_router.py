from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from typing import List
from services.engine.auto_runner import tv_auto_runner
from services.engine.autonomous_lab import autonomous_lab
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from core.security import verify_ip
from core.logger import logger    # backtest uç noktasının hata yolu tanımsız 'logger' ile NameError veriyordu

router = APIRouter(dependencies=[Depends(verify_ip)])

class AutoRunnerToggleRequest(BaseModel):
    enabled: bool = Field(True, description="Otonom strateji motorunu aç/kapat")
    capital_per_trade: float = Field(100.0, description="İşlem başına kullanılacak bakiye")

class TradingModeRequest(BaseModel):
    mode: str = Field(..., description="PAPER veya LIVE")

@router.post("/trading-mode")
def toggle_trading_mode(req: TradingModeRequest):
    from core.config import settings
    if req.mode.upper() not in ["PAPER", "LIVE"]:
        return {"status": "error", "message": "Geçersiz mod. PAPER veya LIVE olmalı."}
    settings.apply_trading_mode(req.mode)
    
    # KULLANICI GÜVENLİK BARIYERİ: Gölge ve Gerçek pozisyonlar asla karıştırılmamalı!
    # Mod değiştiği an (Paper -> Live veya tam tersi) eski hafızayı ve pozisyonları tamamen yok et.
    from services.market_feed.live_stream import live_trade_manager
    live_trade_manager.reset_account()
    
    return {"status": "success", "mode": settings.trading_mode, "message": f"Trading Mode {settings.trading_mode} olarak ayarlandı ve hafıza sıfırlandı."}


@router.post("/auto-runner/toggle")
@router.post("/engine/auto-runner/toggle")
async def toggle_auto_runner(req: AutoRunnerToggleRequest):
    """
    TradingView ücretli alarmına gerek kalmadan otonom 12-indikatör tarayıcısını başlatır/durdurur.
    """
    tv_auto_runner.is_running = req.enabled
    tv_auto_runner.trade_capital = req.capital_per_trade
    triggers = await tv_auto_runner.evaluate_live_market_and_trigger() if req.enabled else []
    return {
        "status": "success",
        "is_running": tv_auto_runner.is_running,
        "capital_per_trade": tv_auto_runner.trade_capital,
        "immediate_triggers": triggers,
        "message": "Otonom TradingView Canlı Strateji Motoru AKTİF!" if req.enabled else "Otonom Motor Durduruldu."
    }

@router.get("/auto-runner/status")
@router.get("/engine/auto-runner/status")
def get_auto_runner_status():
    """
    7/24 Kesintisiz Otonom Motorun Çalışma Durumu
    """
    try:
        from services.engine.ha_manager import ha_manager
        leader_status = ha_manager.is_leader
    except:
        leader_status = False

    return {
        "status": "success",
        "is_running": tv_auto_runner.is_running,
        "scan_interval_seconds": getattr(tv_auto_runner, "scan_interval_seconds", 3.0),
        "capital_per_trade": tv_auto_runner.trade_capital if hasattr(tv_auto_runner, 'trade_capital') else 100.0,
        "recent_triggers": [],
        "is_leader": leader_status
    }

class AutonomousLabRequest(BaseModel):
    base_capital: float = Field(100.0, description="İşlem başı mikro sermaye ($ / ₺)")
    trial_count: int = Field(50, description="Otonom deneme sayısı")

@router.post("/autonomous-lab/run")
def run_autonomous_lab_experiment(req: AutonomousLabRequest):
    """
    10-Skill, 12-İndikatör ve Makro Verilerle Otonom $100 Algoritma Havuzu Denemeleri Yığını Çalıştırır
    """
    return autonomous_lab.run_autonomous_experiment_pool(
        base_capital=req.base_capital,
        trial_count=req.trial_count
    )

@router.get("/autonomous-lab/latest")
def get_latest_autonomous_lab_experiment():
    """
    En son çalıştırılan otonom algoritma havuzu sonuçlarını döndürür
    """
    if not autonomous_lab.last_run_result:
        return autonomous_lab.run_autonomous_experiment_pool(100.0, 50)
    return autonomous_lab.last_run_result

class RiskModeRequest(BaseModel):
    mode: str = Field(..., description="Strateji Modu (AGGRESSIVE, NORMAL, TIGHT, CONSERVATIVE)")

@router.get("/engine/risk-mode")
def get_risk_mode():
    from core.config import settings
    return {
        "status": "success",
        "current_mode": settings.current_risk_mode
    }

@router.post("/engine/risk-mode")
async def set_risk_mode(req: RiskModeRequest):
    from core.config import settings
    from services.market_feed.live_stream import live_trade_manager
    try:
        settings.apply_risk_mode(req.mode)

        # Bir Risk & Frekans Modu secmek, kullanicinin acikca "otonom devral" niyetidir.
        # Her iki otonom yurutme kapisini da acip ani bir degerlendirme dongusu tetikliyoruz.
        tv_auto_runner.is_running = True
        live_trade_manager.auto_trade_enabled = True
        live_trade_manager.save_auto_trade_flag()
        immediate_triggers = await tv_auto_runner.evaluate_live_market_and_trigger()   # async: await edilmeden coroutine dönüp 500 veriyordu, tarama hiç çalışmıyordu

        return {
            "status": "success",
            "message": f"Risk Modu '{settings.current_risk_mode}' olarak güncellendi. Otonom motor AKTİF, anlık tarama yapıldı.",
            "current_mode": settings.current_risk_mode,
            "max_risk_allowed": settings.max_risk_score_allowed,
            "high_risk_threshold": settings.high_risk_threshold,
            "volume_anomaly_ratio_threshold": settings.volume_anomaly_ratio_threshold,
            "max_capital_per_trade_pct": settings.max_capital_per_trade_pct,
            "auto_trade_enabled": live_trade_manager.auto_trade_enabled,
            "immediate_triggers": immediate_triggers,
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}

class CapitalAllocationRequest(BaseModel):
    allocation_pct: float = Field(..., description="Kasa üzerinden işlem başına kullanılacak bakiye yüzdesi (örn: 10.0)")

@router.post("/engine/capital-allocation")
def set_capital_allocation(req: CapitalAllocationRequest):
    from core.config import settings
    import dotenv
    from pathlib import Path
    try:
        # Bellekte güncelle
        settings.dynamic_capital_allocation_pct = req.allocation_pct
        
        # Kalıcı olması için .env dosyasına yaz
        env_path = Path(".env")
        if not env_path.exists():
            env_path.touch()
        dotenv.set_key(str(env_path), "DYNAMIC_CAPITAL_ALLOCATION_PCT", str(req.allocation_pct))
        
        return {
            "status": "success",
            "message": f"Sermaye yönetimi %{req.allocation_pct} olarak güncellendi ve kaydedildi.",
            "dynamic_capital_allocation_pct": settings.dynamic_capital_allocation_pct
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}

class BacktestRequest(BaseModel):
    symbols: List[str] = Field(..., description="Sembol listesi (Örn: AAPL, TSLA)")
    timeframe: str = Field("15Min", description="Zaman dilimi: 1Min, 5Min, 15Min, 1Hour, 1Day")
    days_back: int = Field(30, description="Kaç günlük geçmiş veri çekilecek?")

@router.post("/engine/run-backtest")
def run_backtest_endpoint(req: BacktestRequest):
    try:
        from services.agents.backtest_engine import BacktestEngine
        engine = BacktestEngine(symbols=req.symbols, timeframe=req.timeframe, days_back=req.days_back)
        results = engine.run_sweep()
        return {"status": "success", "data": [r.model_dump() for r in results]}
    except Exception as e:
        import traceback
        logger.error(f"Backtest failed: {e}\n{traceback.format_exc()}")
        return {"status": "error", "message": str(e)}


@router.get("/shadow-trades")
def get_shadow_trades():
    from services.engine.trade_journal_learning import trade_journal_engine
    return {"status": "success", "shadow_trades": trade_journal_engine.shadow_journal_entries}

@router.get("/shadow-cache")
def get_shadow_cache():
    from services.analyzer.agent import analyzer_agent
    return {"status": "success", "shadow_cache": analyzer_agent.shadow_analysis_cache}

@router.get("/engine/thesis-ledger")
def get_thesis_ledger():
    """Tez defteri: giriş geçersizlik koşulları, bozulma sıklığı ve 'bozulunca çıksaydık' farkı (yalnız ölçüm; hüküm n>=30 + deneme barajı)."""
    from services.engine.thesis_ledger import thesis_ledger
    return thesis_ledger.report()


@router.get("/engine/cj-ledger")
def get_cj_ledger():
    """Baş Yargıç (konsey LLM oyu) defteri: sağlayıcı (Claude / yedek Gemini) başına oy dağılımı ve kararı çevirme oranı."""
    from services.engine import cj_ledger
    return cj_ledger.report()


@router.get("/engine/darwin-journal")
def get_darwin_journal(limit: int = 4):
    """Darwin Ar-Ge günlüğü: her 2 saatlik dalgada arenanın bulguları, teşhisleri ve bota yapılandırdıkları (en yeni önce).
    'Son 4 raporda ne buldu / ne yapılandırdı?' sorusunun cevabı. Kanıt düzeyi (ölçüldü/ipucu/yetersiz) her bulguda yazılıdır."""
    import os
    from services.engine import darwin_journal as DJ
    rows = DJ.read_journal(os.path.join(os.getcwd(), "data", "darwin_journal.json"), max(1, min(int(limit), 60)))
    return {"count": len(rows), "entries": list(reversed(rows))}


@router.get("/engine/behavior-atlas")
def get_behavior_atlas(symbol: str = ""):
    """Davranış Atlası (Darwin SS): rejim, tür x rejim davranışı, 'çöken' varlıklar. symbol verilirse o varlığın menzili
    (SL/TP %, ADR) ve olasılık alanı (TP önce / SL önce / zaman aşımı, başabaş, 'yapmıyor' hükmü)."""
    from services.engine.behavior_atlas import behavior_atlas
    if symbol:
        return {"symbol": symbol.upper(), "ranges": behavior_atlas.ranges(symbol), "field": behavior_atlas.field(symbol),
                "record": behavior_atlas.record(symbol)}
    return behavior_atlas.summary()


@router.get("/engine/feed-health")
def get_feed_health():
    """Veri akışı sağlığı: kaynak başına son başarılı veri yaşı ve durum (OK/BAYAT/VERI_YOK/BEKLEMEDE/ISINMA). Bayatlıkta Telegram uyarısı ayrıca gider."""
    from services.engine.feed_health import feed_health
    return feed_health.status()


@router.get("/engine/source-scorecard")
def get_source_scorecard():
    """Haber/sosyal kaynak karnesi: kaynak (ve takip edilen kişi) başına 2 sa sonraki fiyatla doğrulanmış isabet/alfa, kanıt düzeyi ve ağırlık çarpanı."""
    from services.engine.source_scorecard import source_scorecard
    return source_scorecard.summary(5)


class AiModelRequest(BaseModel):
    provider: str = Field(..., description="LLM sağlayıcı: 'claude' (birincil) veya 'gemini' (yedek)")
    model_name: str = Field("gemini-pro-latest", description="Model ismi (örn: gemini-pro-latest, claude-sonnet-5)")

@router.post("/engine/ai-model")
def set_ai_model(req: AiModelRequest):
    """Sağlayıcı modelini .env'e yazar (yeniden başlatmada geçerli). Astra/OpenAI kaldırıldı; model adı kabul listesi dışındaysa reddedilir."""
    import os
    import re
    import dotenv
    from pathlib import Path
    prov = req.provider.strip().lower()
    key = {"claude": "CLAUDE_MODEL_NAME", "gemini": "GEMINI_MODEL_NAME"}.get(prov)
    if not key:
        return {"status": "error", "message": "Desteklenen sağlayıcılar: claude, gemini (Astra/OpenAI kaldırıldı)."}
    if not re.fullmatch(r"[A-Za-z0-9._\-]{3,64}", req.model_name or ""):
        return {"status": "error", "message": "Geçersiz model adı."}
    try:
        os.environ[key] = req.model_name
        env_path = Path(".env")
        if not env_path.exists():
            env_path.touch()
        dotenv.set_key(str(env_path), key, req.model_name)
        return {
            "status": "success",
            "message": f"{prov.upper()} modeli güncellendi: {req.model_name} (yeniden başlatmada geçerli)",
            "provider": prov,
            "model_name": req.model_name
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/market/regime")
def get_market_regime():
    """
    Canli Piyasa Rejimi (MEGA_BULL / BULL / SIDEWAYS / BEAR / CRASH)
    Risk Modu x Rejim kombinasyonuyla olusan ticaret profili ve trailing parametrelerini dondurur.
    Dashboard icin her 30s'de cagirilir.
    """
    try:
        from services.engine.market_regime_engine import regime_engine
        from services.market_feed.live_stream import live_trade_manager
        from core.config import settings
        import time

        # 15 saniyeden eskiyse yeniden hesapla (panel 5 sn'de bir sorgular; eski 60 sn'lik önbellek rejimi 'donuk' gösteriyordu)
        if time.time() - regime_engine._last_update > 15:
            regime_engine.compute_regime(live_trade_manager.market_prices)

        display = regime_engine.get_regime_display()
        current_mode = settings.current_risk_mode

        from services.risk_engine.market_hours import market_hours_validator
        market_overview = market_hours_validator.get_market_overview()
        
        # Her piyasa icin aktif ticaret profilini de ekle
        profiles = {}
        market_status = {}
        for market in ["CRYPTO", "NASDAQ", "BIST"]:
            try:
                profiles[market] = regime_engine.get_trade_profile(current_mode, market)
                market_status[market] = market_overview.get(market, {}).get("is_open", True)
            except Exception:
                pass

        return {
            "status": "success",
            "current_risk_mode": current_mode,
            "regimes": display,
            "trade_profiles": profiles,
            "market_is_open": market_status,
            "last_updated": regime_engine._last_update,
            "stats": getattr(regime_engine, "last_stats", {}),
        }
    except Exception as e:
        import traceback
        return {"status": "error", "message": str(e), "trace": traceback.format_exc()}


# ---------------------------------------------------------------------------
# DARWIN ARENA ROTASYONU (2s Canlı Podyum + 30dk ekstra dalga) — telemetri
# ---------------------------------------------------------------------------
@router.get("/engine/rank-audit")
def rank_audit():
    """Canlı adalet denetimi: podyum-uygun/bloklu/geç kalınmış sayıları, 95 tavan eşitliği, ilk-4 oynaklığı (churn),
    router podyumu ile arena açık seçimlerinin örtüşmesi."""
    from services.engine import rank_bridge
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    snap = rank_bridge.snapshot()
    open_syms = {p["symbol"] for p in arena.open_picks}
    snap["arena_open_overlap"] = {m: sorted(set(v) & open_syms) for m, v in snap.get("top4", {}).items()}
    return snap


@router.get("/engine/market-sniffer")
def market_sniffer_snapshot():
    """Piyasa Koklama Laboratuvarı: seans/saat döngüleri (ölçülmüş), tehdit radarı, olay-tepki profilleri, bağlam bazlı beklenti."""
    from services.engine.market_sniffer import market_sniffer
    return market_sniffer.snapshot()


@router.get("/engine/weekly-research")
def weekly_research_status():
    """Haftalık MTF doğrulama zamanlayıcısı: sonraki çalışma (Salı 13:30 TSİ), son sonuç ve uyarılar."""
    from services.engine.weekly_research import weekly_research
    return weekly_research.status()


@router.post("/engine/weekly-research/run")
async def weekly_research_run_now():
    """Haftalık hattı ŞİMDİ başlat (arka planda; durum için GET /engine/weekly-research). Bu haftanın hakkını tüketir."""
    import asyncio
    from services.engine.weekly_research import weekly_research
    if weekly_research.running:
        return {"started": False, "reason": "zaten çalışıyor"}
    asyncio.create_task(weekly_research.run_once())
    return {"started": True, "note": "Yaklaşık 20-40 dk sürer; bitince Telegram'a özet gider."}


@router.get("/engine/mtf-lab")
def mtf_lab_state():
    """Çok zaman dilimli kanıt laboratuvarı: canlı panel durumu, özellik IC'leri (+4sa), uyarlanmış ağırlıklar, geri test sabitleri."""
    from services.engine.feature_lab import feature_lab
    from services.engine import mtf_evidence as ev
    out = {"status": feature_lab.status(), "layer_share": ev.LAYER_SHARE, "trigger": {"vol_q": ev.TRIGGER_VOL_Q, "cmf_q": ev.TRIGGER_CMF_Q,
           "boost": ev.TRIGGER_BOOST, "measured": ev.MEASURED}, "markets": {}}
    for m in ("CRYPTO", "NASDAQ", "BIST"):
        out["markets"][m] = {"ic_4h": feature_lab.stats(m), "weights": feature_lab.weights(m)}
    return out


@router.get("/engine/threat-radar")
def threat_radar_state():
    """Küresel tehdit radarı (savaş/salgın/terör/yaptırım/afet/siber/bankacılık) — gerçek haber kanıtlarıyla."""
    from services.engine.threat_radar import current
    return current()


@router.get("/engine/news/{symbol}")
def symbol_news_get(symbol: str, refresh: bool = False):
    """Etkileşimli haber paneli: bir varlığın GERÇEK haberleri (kaynak, bağlantı, yaş, yön) ve skora payı.
    refresh=true: bu varlık için haber taramasını hemen yenile."""
    from services.engine.symbol_news import symbol_news
    sym = symbol.upper()
    if refresh:
        mk = "CRYPTO" if sym.endswith("USDT") else None
        try:
            from services.engine import rank_bridge
            row = rank_bridge.get_row(sym, max_age=3600)
            mk = (row or {}).get("market") or mk
        except Exception:
            pass
        if mk:
            symbol_news.fetch_symbol(sym, mk)
    return symbol_news.get(sym)


@router.get("/engine/news-health")
def news_health():
    """Haber köprülerinin durumu: hangi kaynak canlı, kaç hata, sembol haber kapsamı."""
    from services.engine.symbol_news import symbol_news
    from services.engine.news_pulse import news_pulse
    st = news_pulse.status()
    return {"general": {"sources": st["source_health"], "sources_total": st["sources_total"], "recent": st["recent"]},
            "symbol_news": symbol_news.coverage(),
            "not_connected": ["KAP resmi API (yok)", "Bloomberg uluslararası (lisanslı)"]}


@router.get("/engine/council-report/preview")
def council_report_preview():
    """2 saatlik Telegram konsey raporunun şu anki metni (göndermeden)."""
    from services.engine.council_telegram_report import council_reporter
    return {"text": council_reporter.build()}


@router.post("/engine/council-report/send")
def council_report_send():
    """Raporu şimdi Telegram'a gönder (zamanlayıcıyı etkilemez)."""
    from services.engine.council_telegram_report import council_reporter
    res = council_reporter.send_report()
    council_reporter._save()
    return {"sent": res["sent"], "chars": res["chars"]}


@router.get("/engine/signal-ledger")
def get_signal_ledger():
    """Sinyal defteri: MUAZZAM uyarısı / FLASH önerisi / GİRİŞE HAZIR olayları; o anda diğer sinyallerin durumu ve 3 sa sonra gerçek mumla sonuç
    (önce +%4 net mi, -%2 stop mu), sinyal kümesine göre. Kanıt kuralı: n>=30, >=3 gün, deneme barajı."""
    from services.engine.signal_ledger import signal_ledger
    return signal_ledger.report()


@router.get("/engine/darwin-control")
def get_darwin_control():
    """DARWİN KONTROL KOLU: öğrenilmiş (genler + sağlayıcı ağırlıkları + router Darwin bonusu) seçim, dondurulmuş seçimle eşleşmiş kıyas.
    Hüküm: n>=30 farklı dalga, >=3 gün, deneme barajı, gün işaretleri tutarlı. Hiçbir şeyi otomatik değiştirmez."""
    from services.engine import darwin_control as dc
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    return dc.report(arena.data_dir)


@router.get("/engine/initiative")
def get_initiative():
    """OTONOM İNİSİYATİF şeridi: podyum dışı bot sinyalli kâğıt girişler; hakem hükmü (DENEME/GENİŞ/DAR) ve podyum girişleriyle kıyas."""
    from services.engine import initiative_ledger as il
    from services.market_feed.live_stream import live_trade_manager as ltm
    il._cache.update({"ts": 0.0, "st": None})
    return il.status(list(ltm.trade_history or []))


@router.get("/engine/token-economy")
def get_token_economy():
    """JETON EKONOMİSİ: çağıran modül başına tahmini LLM girdi/çıktı jetonu, önbellek isabeti, bağlam budamasının kazandırdığı jeton."""
    from services.ai import token_economy as te
    return te.report()


@router.get("/engine/horizon-book")
def get_horizon_book():
    """UFUKLU OTONOM DEFTER (yalnız kâğıt; Binance global + NASDAQ): açık pozisyonlar, günlük/haftalık/aylık planlar, ufuk bazında karne."""
    from services.engine.horizon_book import horizon_book
    return horizon_book.status()


@router.get("/engine/mem-diag")
def get_mem_diag():
    """BELLEK TEŞHİSİ (salt okuma): RSS, en büyük kaplar, nesne türleri; ardışık çağrılar arası fark büyüyeni gösterir."""
    from services.engine import mem_diag
    return mem_diag.report()


@router.get("/engine/flow-recorder")
def get_flow_recorder_status():
    """AKIŞ KAYDI (salt okuma): tasfiye + çeyrek saat açılış dengesizliği kaydının durumu. Hiçbir karara bağlı değil."""
    from services.engine.flow_recorder import flow_recorder
    return flow_recorder.status()


@router.get("/engine/exposure-shadow")
def get_exposure_shadow():
    """MARUZİYET GÖLGE ÖLÇÜMÜ (salt okuma): trend+oynaklık kuralının BTC/ETH maruziyeti ve kâğıt defter (gölge) ile al-tut kıyası.
    Gerçek emir ya da karar kullanmaz; services/engine/exposure_shadow.py başında kaynak kural ve sınır yazılı."""
    from services.engine.exposure_shadow import exposure_shadow
    return exposure_shadow.state()


@router.get("/engine/btc-trend")
def get_btc_daily_trend():
    """BTC GÜNLÜK TREND (salt okuma defans göstergesi): MA120/MA60/30g getiri oyları + oynaklık. Kararlara bağlı DEĞİL; kanıt ve sınırları
    services/engine/btc_daily_trend.py başında (düşüşü kısar, getiriyi artırmaz)."""
    from services.engine.btc_daily_trend import btc_daily_trend
    return btc_daily_trend.state()


@router.get("/engine/entry-source")
def get_entry_source_scorecard():
    """GİRİŞ KAYNAĞI KARNESİ (haber kaynağı karnesi /engine/source-scorecard ile karıştırma): canlı MANUEL alımlar, OTONOM girişler ve GÖLGE arena birikimi ayrı gruplar; rejim x pazar ve DYL giriş sırası
    kırılımı. Hüküm sembol-gün kümeli t + deneme barajı; hiçbir işlemi değiştirmez."""
    from services.engine import source_ledger
    return source_ledger.report()


@router.get("/engine/flash-lane")
def get_flash_lane():
    """FLASH YARIŞI: ani hacimli yükselen adayların ayrı şeridi (sıra, neden ana podyumda değil) + gölge arenanın flash karnesi.
    Hüküm kuralı: n>=30, >=3 gün, deneme barajı; kanıt yokken ana podyum sıralaması değişmez."""
    from services.engine.flash_lane import flash_lane, summary_text
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    snap = flash_lane.get()
    rep = arena.accuracy_report().get("flash_report")
    return {"lane": snap, "summary": summary_text(snap), "arena": rep}


@router.get("/engine/darwin-arena/status")
def darwin_arena_status():
    """Doğruluk karnesi: grup / sıra kutusu / dalga türü / alfa; açık seçimler; aktif genler."""
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    return {
        "accuracy": arena.accuracy_report(),
        "open_picks": [
            {k: p[k] for k in ("symbol", "group", "rank", "kind", "entry", "tp_pct", "sl_pct", "stop_pct", "muazzam", "opened_ts")}
            for p in arena.open_picks
        ],
        "recent_closed": [
            {k: p.get(k) for k in ("symbol", "group", "rank", "kind", "outcome", "net_pct", "alpha_pct", "win")}
            for p in arena.closed_picks[-20:]
        ],
        "last_error": arena.state.get("last_error", ""),
    }


@router.get("/engine/explain/{symbol}")
def explain_symbol(symbol: str):
    """KARAR İZİ: varlığın sırası, puan dökümü, kapıları ve elenme nedenleri — canlı matris satırından (LLM değil)."""
    from routers.market_router import _matrix_cache
    from services.engine.decision_trace import explain_from_cache
    tr = explain_from_cache(_matrix_cache.get("data"), symbol)
    return tr or {"symbol": symbol, "error": "canlı matriste bulunamadı (yarış listesinde değil ya da matris henüz hesaplanmadı)"}


@router.get("/engine/system-truth")
def system_truth():
    """Panel 'Otonom Ajan İstihbaratı' şeridinin GERÇEK durum kaynağı: her alan canlı bir değişkenden okunur; okunamayan alan
    None döner (panel o satırı yazmaz). Sabit/pazarlama metni yoktur."""
    import json, os, time
    out = {"ts": int(time.time())}
    try:
        from services.engine import opportunity_pipeline as _opm
        _snap = _opm.opportunity_pipeline.get()
        out["pipeline"] = ({"summary": _opm.summary_text(_snap), "counts": _snap.get("counts"), "age_s": int(time.time() - _snap["ts"])}
                           if _snap.get("ts") else None)
    except Exception:
        out["pipeline"] = None
    try:
        from services.engine.flash_lane import flash_lane as _fll, summary_text as _fst
        _fs = _fll.get()
        _ft = _fst(_fs) if _fs.get("items") else ""
        out["flash"] = ({"summary": _ft, "age_s": int(time.time() - _fs["ts"])} if _ft else None)
    except Exception:
        out["flash"] = None
    try:
        from services.engine import fair_rank as _fr
        p = os.path.join(os.getcwd(), "data", "darwin_learned_weights.json")
        w = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
        out["darwin"] = {"winners": len(w.get("proven_winners") or {}), "penalized": len(w.get("penalized_symbols") or {}),
                         "boost_min": _fr.DARWIN_BOOST_MIN, "boost_max": _fr.DARWIN_BOOST_MAX}
    except Exception:
        out["darwin"] = None
    try:
        from services.market_feed.live_stream import live_trade_manager as _ltm
        real = [t for t in (_ltm.trade_history or []) if not t.get("is_shadow")]
        last3 = real[:3]
        cold = len(real) >= 5 and len(last3) == 3 and all(float(t.get("net_pnl", 0.0)) < 0 for t in last3)
        opened = [p_ for p_ in _ltm.positions.values() if p_.status == "OPEN"]
        try:
            from services.market_feed import live_stream as _ls_
            n_real = sum(1 for p_ in opened if _ls_._is_real_pos(p_))
        except Exception:
            n_real = None
        # 'open_real' eskiden kâğıt dahil TÜM açık pozisyonlardı (panel 'Açık gerçek pozisyon: 2' diyordu, gerçek TR pozisyonu yokken)
        out["risk"] = {"lot_mult_cooldown": 0.25 if cold else None, "last3_real_losses": bool(cold), "open_real": n_real,
                       "open_paper": (len(opened) - n_real) if n_real is not None else None,
                       "trailing_active": sum(1 for p_ in opened if p_.trailing_stop_activated),
                       "break_even": sum(1 for p_ in opened if p_.break_even_activated)}
    except Exception:
        out["risk"] = None
    try:
        from routers.market_router import SHADOW_QUOTA, SHADOW_TOTAL_MAX, _matrix_cache
        out["quota"] = {"per_market": SHADOW_QUOTA, "total_max": SHADOW_TOTAL_MAX}
        rows = ((_matrix_cache.get("data") or {}).get("matrix")) or []
        tape = {}
        for r in rows:
            mk = r.get("market")
            if mk and r.get("tape") and mk not in tape:
                tape[mk] = r.get("tape")
        out["tape"] = tape or None
    except Exception:
        out["quota"], out["tape"] = None, None
    try:
        from services.engine import loss_guard as _lg
        from services.engine.shadow_archive_engine import shadow_archive_engine as _sa
        pol = _lg.policy_now(_sa.archive_history)
        out["loss_guard"] = {"mode": pol.get("mode"), "regime": pol.get("regime"), "why": pol.get("why")}
    except Exception:
        out["loss_guard"] = None
    try:
        from services.engine.macro_event_radar import macro_event_radar as _mer
        d = _mer.get_defense()
        out["macro"] = {"level": int(d.get("level", 0)), "block_new_entries": bool(d.get("block_new_entries")), "reasons": list(d.get("reasons") or [])[:2]}
    except Exception:
        out["macro"] = None
    try:
        from services.engine import regime_consensus as _rc
        out["regime"] = _rc.current()
    except Exception:
        out["regime"] = None
    try:
        from services.engine.scenario_playbook import scenario_playbook as _spb
        out["scenario"] = _spb.snapshot()
    except Exception:
        out["scenario"] = None
    try:
        from services.engine import strategy_tournament as _st
        out["strategy_tournament"] = _st.current()
    except Exception:
        out["strategy_tournament"] = None
    try:
        from services.engine.rank_variant_tournament import rank_variant_tournament as _rvt
        out["rank_variant_tournament"] = _rvt.report()
    except Exception:
        out["rank_variant_tournament"] = None
    try:
        from services.broker import global_health as _gh
        out["global_binance"] = _gh.check()
    except Exception:
        out["global_binance"] = None
    out["final_check"] = "3 kural (RSI>75, hacim<0.8x, RSI<30+zayıf skor) — kural tabanlı, LLM değil"
    return out


@router.get("/engine/missed-risers")
def missed_risers_status():
    """Kaçırılan yükselenler defteri: kapı bazlı kanıt (tek engel girişler), son kayıtlar, fiyat-geçmişi kapsamı. Öneri yalnız n>=30'da."""
    from services.engine.missed_risers import missed_risers
    from services.engine.rise_tracker import rise_tracker
    return {"gates": missed_risers.gate_stats(), "recent": missed_risers.entries[-40:], "price_history": rise_tracker.stats()}


@router.get("/engine/early-signal/status")
def early_signal_status():
    """Erken-teşhis panosu: piyasa yönü (tape) ve kapı sayıları, sıkışma geçmişi kapsamı, kaçırılan patlamalar, probe-ana karnesi,
    kayıp otopsisi ve 'ders' özeti. Eşik değişikliği önerileri yalnız yeterli kanıt (n>=20) varsa üretilir."""
    from services.engine import early_signal, rank_bridge
    from services.engine.learning_governor import learning_governor as gov
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    acc = arena.accuracy_report()
    snap = rank_bridge.snapshot()
    lessons = []
    lc = acc.get("loss_causes", {})
    for tag, n in list(lc.get("tags", {}).items())[:3]:
        if lc.get("losers"):
            lessons.append(f"{tag}: kayıpların %{round(100 * n / lc['losers'])}'inde ({n}/{lc['losers']})")
    pm = acc.get("probe_vs_main", {})
    if pm.get("probe", {}).get("n", 0) >= 10 and pm.get("main", {}).get("n", 0) >= 10:
        lessons.append(f"tier-1 probe isabeti %{pm['probe'].get('hit_rate_pct')} vs ana seçim %{pm['main'].get('hit_rate_pct')}")
    return {"tape": {m: {"state": v.get("tape"), "blocked": v.get("tape_blocked")} for m, v in snap.get("markets", {}).items()},
            "squeeze_history": early_signal.squeeze_tracker.coverage(), "accel_blocked": acc.get("accel_blocked", {}),
            "early_detection": acc.get("early_detection"), "probe_vs_main": pm, "loss_causes": lc,
            "by_entry_chg_4h": acc.get("by_entry_chg_4h"), "exit_rules": acc.get("exit_rules"),
            "policy_tournament": acc.get("policy_tournament"), "ranker_race": acc.get("ranker_race"),
            "governor": {k: gov.state.get(k) for k in ("params", "verdicts", "health", "history", "updated", "runs")}, "lessons": lessons}


@router.post("/engine/darwin-arena/cycle")
def darwin_arena_force_cycle(kind: str = "EXTRA"):
    """Elle dalga tetikle (ROTATION veya EXTRA)."""
    from services.engine.darwin_arena_rotation import darwin_arena_rotation as arena
    from services.market_feed.live_stream import live_trade_manager
    kind = kind.upper() if kind.upper() in ("ROTATION", "EXTRA") else "EXTRA"
    res = arena.run_cycle(dict(getattr(live_trade_manager, "market_ticks", {}) or {}), kind)
    return {"cycle_id": res["cycle_id"], "kind": kind, "count": len(res["picks"]),
            "symbols": [p["symbol"] for p in res["picks"]]}


# ---------------------------------------------------------------------------
# MAKRO OLAY RADARI + HABER NABZI — telemetri ve elle giriş
# ---------------------------------------------------------------------------
class MacroActualRequest(BaseModel):
    event_id: str
    actual: float


class MacroEventRequest(BaseModel):
    title: str
    ts_utc: float = Field(..., description="Olay zamanı (unix, UTC)")
    importance: int = Field(3, ge=1, le=3)
    forecast: float | None = None
    previous: float | None = None


@router.get("/engine/macro-radar/status")
def macro_radar_status():
    """Savunma seviyesi, yaklaşan olaylar, son haber/sosyal akış, öncü göstergeler, kaynak sağlığı."""
    from services.engine.news_pulse import news_pulse
    return news_pulse.status()


@router.post("/engine/macro-radar/actual")
def macro_radar_actual(req: MacroActualRequest):
    """Gerçekleşen değeri elle gir (ör. TÜFE açıklandı): sürpriz skoru ve savunma seviyesi anında hesaplanır."""
    from services.engine.macro_event_radar import macro_event_radar
    ev = macro_event_radar.set_actual(req.event_id, req.actual)
    return {"ok": ev is not None, "event": ev, "defense": macro_event_radar.get_defense()}


@router.post("/engine/macro-radar/event")
def macro_radar_event(req: MacroEventRequest):
    """Takvime elle olay ekle (ücretsiz takvim kaynağı çalışmazsa)."""
    from services.engine.macro_event_radar import macro_event_radar
    return macro_event_radar.add_event(req.title, req.ts_utc, req.importance, req.forecast, req.previous)
