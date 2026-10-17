"""
KONSEY 2 SAATLİK TELEGRAM RAPORU (sonsuz döngü, TSİ çift saat başı)
====================================================================
Amaç (admin): kusursuzluğa giden yolu, kâr sağlama ve yükselme ÖNCESİ erken tespit için yapılan işleri her 2 saatte
bir özetleyip Telegram'a göndermek.

İlke: rapordaki HER SAYI canlı sistemden gelir (arena sonuçları, router sıralama köprüsü, makro radar, Darwin
ağırlıkları, canlı tick). Veri yoksa "veri yok" yazılır; uydurma haber/sayı/başlık yoktur.
`CHANGELOG` yalnız yapılan düzeltmelerin kısa özetidir (docs/REVIZYON_RAPORU.md ile aynı); yeni tur eklenince buraya eklenir.
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger

TRT = timezone(timedelta(hours=3))
PERIOD_S = 7200
TG_LIMIT = 3800                      # Telegram 4096; HTML etiket payı bırakılır

# (tur, kısa açıklama) — en yeni sonda; raporda son N tanesi gösterilir.
CHANGELOG: List[tuple] = [
    ("T5", "Veri-bloklu varlık podyum 1.si olamaz (tier -1); skor 95 tavanında eşitlik yerine kırpılmamış rank_key"),
    ("T5", "Eksik RSI artık 'ideal bölge' puanı almaz; yay-gerilmiş dip adayı (yükselmemiş) cezasız"),
    ("T5", "Podyuma yalnız uygun aday girer (geç kalınmış/izlemede doldurma yok); Darwin bonusu FOMO tavanından ÖNCE ve sınırlı"),
    ("T5", "Arena ile canlı matris TEK KAYNAK (rank_bridge): iki yerde farklı seçim yok"),
    ("T6", "Kutucuklarda sahte varsayılan (RSI 50, ADX 25, ATR 1.5) kaldırıldı: yoksa '-' ; bayat veri rozeti"),
    ("T6", "Madalya yalnız podyum-uygun adaya; deterministik eşitlik bozma (girdi sırasından bağımsız)"),
    ("T7", "X-Ray yalnız GERÇEK Binance taker verisi (sahte 1.0 / -1.0 'ölümcül tuzak' hatası giderildi); daemon alfabetik ilk 100 yerine evren sırası"),
    ("T8", "Arena'da 'defier' (düşüş rejimi change>0) bonusu da kapatıldı: yükselmiş varlık router köprüsü varken ödüllenmiyor"),
    ("T8", "Stable/sentetik USD tabanlı varlıklar (ör. RWUSD) toksik filtreye alındı: sabit fiyatlı varlık 'yükselme adayı' olamaz"),
    ("T8", "TradingView istemcisi: eksik RSI/CMF/ATR/hacim ortalaması artık 50/0/1.5/'hacmin kendisi' uydurmasıyla doldurulmuyor (None -> veri kapısı)"),
    ("T8", "Sahte 'bid/ask' vekili (hacimden türetilmişti, 'derinlikte balina alımı' sanılıyordu) kaldırıldı; kripto çekimini çökerten tanımsız değişken (chg_pct) düzeltildi"),
    ("T8", "KAP/Bloomberg/FinTwit/bilanço sabit sahte verisi, sahte yedek haber ve FinBERT'in 'hep pozitif' varsayımı (lot x1.5) kaldırıldı; yalnız gerçek RSS/Reddit/Fed/BLS akışı"),
    ("T8", "X-Ray: kopuk eski mumlar toplanmaz, pencere gerçek (30-45 dk), simetrik dengesizlik alanı; +15 çifte sayım kaldırıldı; 'balina/spoofing' etiketleri dürüstleştirildi"),
    ("T9", "Gerçek haber köprüsü: Yahoo/Google Haber (KAP haberleri dahil)/Bloomberg HT/AA/CNBC/MarketWatch; sıralamaya sınırlı [-4,+3] puan payı, ≥2 haber ve ≥2 yayıncı kanıt şartı"),
    ("T9", "Panelde tıklanabilir haber rozeti ve etkileşimli haber paneli (bağlantı, kaynak, yaş, yenile)"),
    ("T9", "XR koruma: taker satış baskınsa açık pozisyonun stop'u sıkılaşır, pozisyon KAPATILMAZ"),
    ("T10", "Zarar araştırması: maliyet düşülünce gölge arena isabeti %40->%21, net -%52.8 (aşırı alım-satım + kriz rejimi girişi); Darwinist giriş kapısı, art arda kayıp karantinası, kazananı koştur"),
    ("T10", "Defter hataları: NEAR için sabit 249.40 sahte giriş, 38 hayalet kopya, çifte kapanış kaydı, TRY zararı USD'ye çıplak ekleniyordu -> düzeltildi"),
    ("T10", "Rastgele (simülasyon) 'Hata Sınıflandırması' grafiği kaldırıldı: gerçek kayıp-neden analizi"),
    ("T11", "Piyasa Koklama Laboratuvarı: seans takvimi (Tokyo/HK/Londra/BIST/NYSE, yaz saati), ölçülmüş saatlik davranış, küresel tehdit radarı, olay-tepki defteri"),
    ("T11", "Gölge işlemler bağlam (seans/rejim/tehdit) etiketli; bağlam bazlı maliyet-düşülmüş beklenti öğrenilir; kötü bağlamda PROBE (laboratuvar durmaz)"),
    ("T11", "Folklor 'Kanlı Pazartesi/Salı trend günü' puanları kaldırıldı: yalnız ölçülmüş bağlam beklentisi (n>=8 puan, n>=30 lot [0.6,1.15])"),
    ("T12", "Çok zaman dilimli kanıt: RSI/CMF/hacim/EMA200 her zaman diliminde AYRI (5m-15m mikro, 1h ara, 4h-1G makro), kesit yüzdeliği, canlı ölçümle uyarlanan pay oranları; geri test: sıralama IC≈0 -> +0.03..0.05"),
    ("T12", "Muazzam tetik (hacim>=%90 & CMF>=%70): geri testte büyük hareketi 1.7-1.9x daha sık yakaladı; XR aşırı ucu faydasız bulundu (tükeniş uyarısı)"),
    ("T13", "Haftalık otomatik MTF doğrulama: her Salı 13:30 (TSİ) gerçek Binance mumlarıyla geri test yenilenir; tetik/katmanlı skor üstünlüğü kaybolursa Telegram'da uyarı"),
    ("T8", "2 saatlik otomatik Telegram konsey raporu (bu mesaj) devreye alındı"),
]
CHANGELOG_SHOW = 6


def _esc(x: Any) -> str:
    return html.escape(str(x), quote=False)


def _f(v: Any, d: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else d
    except (TypeError, ValueError):
        return d


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _find_tick(ticks: Dict[str, Any], symbol: str) -> Optional[Dict[str, Any]]:
    t = ticks.get(symbol)
    if isinstance(t, dict):
        return t
    for k, v in ticks.items():
        if isinstance(v, dict) and str(v.get("symbol") or k).upper() == symbol.upper():
            return v
    return None


class CouncilTelegramReporter:
    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.state_file = os.path.join(self.data_dir, "council_report_state.json")
        self.state: Dict[str, Any] = {"last_sent_slot": "", "count": 0, "prev": {}}
        self.state.update(_read_json(self.state_file, {}))
        # Enjeksiyon noktaları (test + canlı bağlama)
        self.send_fn: Optional[Callable[[str], bool]] = None
        self.arena: Any = None
        self.ticks_fn: Optional[Callable[[], Dict[str, Any]]] = None

    # ------------------------------------------------------------------ veri toplama
    def _arena(self):
        if self.arena is not None:
            return self.arena
        from services.engine.darwin_arena_rotation import darwin_arena_rotation
        return darwin_arena_rotation

    def _ticks(self) -> Dict[str, Any]:
        try:
            if self.ticks_fn:
                return self.ticks_fn() or {}
            from services.market_feed.live_stream import live_trade_manager
            return dict(getattr(live_trade_manager, "market_ticks", {}) or {})
        except Exception:
            return {}

    def collect(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        ticks = self._ticks()
        arena = self._arena()
        d: Dict[str, Any] = {"now": now}

        try:
            acc = arena.accuracy_report()
            with arena._lock:
                recent = [p for p in arena.closed_picks
                          if p.get("learn", True) and now - _f(p.get("closed_ts")) <= PERIOD_S]
                open_rows = list(arena.open_picks)
                regime = arena._regime()
            wins = [p for p in recent if p.get("win")]
            d["arena"] = {
                "overall": acc.get("overall", {}), "by_group": acc.get("by_group", {}),
                "by_rank": acc.get("by_rank", {}), "muazzam": acc.get("muazzam_only", {}),
                "evolutions": acc.get("evolutions", 0), "genes": acc.get("genes", {}),
                "recent_n": len(recent), "recent_wins": len(wins),
                "recent_net_avg": (sum(_f(p.get("net_pct")) for p in recent) / len(recent)) if recent else None,
                "recent_alpha_avg": (lambda a: sum(a) / len(a) if a else None)(
                    [_f(p.get("alpha_pct")) for p in recent if p.get("alpha_pct") is not None]),
                "best": sorted(recent, key=lambda p: _f(p.get("net_pct")), reverse=True)[:3],
                "worst": sorted(recent, key=lambda p: _f(p.get("net_pct")))[:2],
                "regime": regime,
            }
            live = []
            for p in open_rows:
                t = _find_tick(ticks, p["symbol"])
                px = _f(t.get("price")) if t else 0.0
                if px > 0 and _f(p.get("entry")) > 0:
                    live.append({"symbol": p["symbol"], "group": p.get("group"),
                                 "pnl": (px / p["entry"] - 1.0) * 100.0, "rank": p.get("rank")})
            d["open_live"] = {"n_open": len(open_rows), "n_priced": len(live), "rows": live}
        except Exception as e:
            d["arena_error"] = f"{type(e).__name__}: {e}"

        try:
            from services.engine import rank_bridge
            d["rank"] = rank_bridge.snapshot(now)
            with rank_bridge._lock:
                rows = list(rank_bridge._state["rows"].values())
            early = []
            for r in rows:
                if r.get("podium_eligible") and int(r.get("tier") or 0) >= 3:
                    t = _find_tick(ticks, str(r.get("symbol")))
                    early.append({"symbol": r["symbol"], "market": r.get("market"), "tier": r.get("tier"),
                                  "phase": r.get("momentum_phase"), "runway": r.get("runway_pct"),
                                  "chg": _f(t.get("change_pct")) if t and t.get("change_pct") is not None else None,
                                  "ri": r.get("rank_index") or 9999})
            early.sort(key=lambda x: x["ri"])
            d["early"] = early[:6]
        except Exception as e:
            d["rank_error"] = f"{type(e).__name__}: {e}"

        try:
            from services.engine.macro_event_radar import macro_event_radar
            d["macro"] = macro_event_radar.get_defense(now)
        except Exception:
            d["macro"] = None

        try:
            from services.engine.symbol_news import symbol_news
            cov = symbol_news.coverage(now)
            with symbol_news._lock:
                syms = list(symbol_news.cache)
            movers = []
            for sy in syms:
                g = symbol_news.get(sy, now)
                if g["evidence_ok"] and g["pts"]:
                    movers.append({"symbol": sy, "pts": g["pts"], "n": g["n"], "top": (g["items"][0]["title"][:70] if g["items"] else "")})
            movers.sort(key=lambda x: -abs(x["pts"]))
            from services.engine.news_pulse import news_pulse
            live = sum(1 for v in news_pulse.health.values() if isinstance(v, dict) and v.get("ok") and not v.get("backoff"))
            d["news"] = {"universe": cov["universe"], "scanned": cov["scanned_recent"], "movers": movers[:3],
                         "sources_live": live, "sources_total": len(news_pulse.sources)}
        except Exception:
            d["news"] = None

        try:
            from services.engine.loss_analyzer import analyze_archive
            from services.engine import loss_guard as _lg
            la = analyze_archive()
            if la.get("n"):
                pol = _lg.policy_now(list(__import__("services.engine.shadow_archive_engine", fromlist=["x"]).shadow_archive_engine.archive_history))
                d["loss"] = {"n": la["n"], "gross": la["gross_total_pct"], "net": la["net_total_pct"], "hit_net": la["hit_net_pct"],
                             "top": la["loss_causes_primary"][:2], "tip": (la["insights"] or [""])[0][:160],
                             "mode": pol.get("mode"), "regime": pol.get("regime")}
        except Exception:
            d["loss"] = None

        try:
            from services.engine import rank_bridge as _rb
            from services.engine.feature_lab import feature_lab as _fl
            with _rb._lock:
                _rows = list(_rb._state["rows"].values())
            trig = [r["symbol"] for r in sorted(_rows, key=lambda x: x.get("rank_index") or 9999)
                    if isinstance(r.get("mtf"), dict) and (r["mtf"].get("trigger") or {}).get("muazzam")]
            n_mtf = sum(1 for r in _rows if isinstance(r.get("mtf"), dict))
            d["mtf"] = {"trigger": trig[:6], "n_trigger": len(trig), "n_mtf": n_mtf, "lab": _fl.status(now)}
        except Exception:
            d["mtf"] = None

        try:
            from services.engine.market_sniffer import market_sniffer
            sn = market_sniffer.snapshot(now)
            d["sniff"] = {"ctx": sn["context"], "next": sn["next_session_open"], "threat": sn["threat"]["level"],
                          "threat_cats": {k: v["level"] for k, v in (sn["threat"].get("categories") or {}).items() if v["level"] >= 1},
                          "crypto_clock": sn["clock"]["CRYPTO"], "worst": sn["edge_worst"][:1], "best": sn["edge_best"][:1],
                          "reactions": {t: v.get("1h", {}).get("CRYPTO") for t, v in sn["event_reactions"].items() if t.startswith("SESSION_OPEN")},
                          "learning": sn["learning"], "advice": {m: (a["size_mult"], a["probe_only"]) for m, a in sn["advice"].items()}}
        except Exception:
            d["sniff"] = None

        w = _read_json(os.path.join(self.data_dir, "darwin_learned_weights.json"), {})
        act = lambda m: [s for s, v in (m or {}).items() if _f((v or {}).get("expires_at")) > now]
        d["darwin"] = {"winners": act(w.get("proven_winners")), "penalized": act(w.get("penalized_symbols"))}

        crypto = [t for t in ticks.values() if isinstance(t, dict) and str(t.get("market", "")).upper() == "CRYPTO"]
        d["xr"] = {"crypto": len(crypto),
                   "with_xr": sum(1 for t in crypto if t.get("xray_ratio") not in (None, 0, 0.0))} if crypto else None
        return d

    # ------------------------------------------------------------------ metin
    @staticmethod
    def _pct(v: Optional[float], plus: bool = True) -> str:
        return "—" if v is None else (f"{v:+.2f}%" if plus else f"{v:.1f}%")

    def render(self, d: Dict[str, Any]) -> str:
        now = d["now"]
        stamp = datetime.fromtimestamp(now, TRT).strftime("%Y-%m-%d %H:%M")
        prev = self.state.get("prev", {})
        L: List[str] = [f"🏛️ <b>KONSEY 2 SAATLİK RAPOR</b> — {stamp} TSİ  (#{int(self.state.get('count', 0)) + 1})"]

        a = d.get("arena")
        if a:
            ov = a["overall"]
            reg = a.get("regime", {})
            L.append(f"Rejim: <b>{_esc(reg.get('regime', '?'))}</b> / duruş {_esc(reg.get('stance', '?'))}")
            L.append("")
            L.append("<b>1) Son 2 saat sonuçları (kapanan arena seçimleri)</b>")
            if a["recent_n"]:
                L.append(f"• {a['recent_n']} sonuç, {a['recent_wins']} kazanç (%{100 * a['recent_wins'] / a['recent_n']:.0f}), "
                         f"ort. net {self._pct(a['recent_net_avg'])}, ort. alfa {self._pct(a['recent_alpha_avg'])}")
                for p in a["best"]:
                    L.append(f"  ▲ {_esc(p['symbol'])} {self._pct(_f(p.get('net_pct')))} ({_esc(p.get('outcome'))})")
                for p in a["worst"]:
                    if _f(p.get("net_pct")) < 0:
                        L.append(f"  ▼ {_esc(p['symbol'])} {self._pct(_f(p.get('net_pct')))} ({_esc(p.get('outcome'))})")
            else:
                L.append("• Bu pencerede kapanan seçim yok.")
            if ov.get("n"):
                dh = ""
                if prev.get("hit") is not None:
                    dh = f" (önceki rapora göre {ov['hit_rate_pct'] - prev['hit']:+.1f} puan)"
                L.append(f"• Kümülatif: n={ov['n']}, isabet %{ov['hit_rate_pct']}{dh}, ort. net {self._pct(ov.get('avg_net_pct'))}, "
                         f"ort. alfa {self._pct(ov.get('avg_alpha_pct'))}")
                g = [f"{k[:3]} %{v['hit_rate_pct']:.0f} (n={v['n']})" for k, v in a["by_group"].items() if v.get("n")]
                if g:
                    L.append("• Piyasa isabeti: " + ", ".join(g))
            else:
                L.append("• Kümülatif örnek henüz yok (adil karne için ≥1 sonuç gerekir).")
            ol = d.get("open_live", {})
            if ol.get("n_open"):
                rows = ol["rows"]
                up = sum(1 for r in rows if r["pnl"] > 0)
                L.append(f"• Açık izlenen: {ol['n_open']} (fiyatı olan {len(rows)}; {up} artıda)")
            L.append(f"• Evrim sayısı: {a['evolutions']} | Darwin: {len(d['darwin']['winners'])} bonuslu, "
                     f"{len(d['darwin']['penalized'])} cezalı sembol")
        else:
            L.append(f"⚠️ Arena verisi alınamadı: {_esc(d.get('arena_error', '?'))}")

        L.append("")
        L.append("<b>2) Erken tespit (yükselme ÖNCESİ adaylar — router=arena tek kaynak)</b>")
        r = d.get("rank")
        if r and r.get("fresh"):
            for m, v in r.get("markets", {}).items():
                L.append(f"• {_esc(m)}: {v['total']} varlık, {v['eligible']} podyum-uygun, {v['blocked']} veri-bloklu, "
                         f"{v['late']} geç kalınmış")
            if d.get("early"):
                for e in d["early"]:
                    chg = "—" if e["chg"] is None else f"{e['chg']:+.2f}%"
                    rw = "—" if e["runway"] is None else f"%{_f(e['runway']):.1f}"
                    L.append(f"  🎯 {_esc(e['symbol'])} [{_esc(e['market'])}] {_esc(e['phase'])} • değişim {chg} • yol {rw}")
            else:
                L.append("  Şu an VCP/füze (tier≥3) uygun aday yok — kapı sıkı, zayıf adayla doldurulmaz.")
            ch = r.get("churn_avg", {})
            if ch:
                L.append("• Sıra kararlılığı (ilk-4 değişimi, düşük=iyi): " +
                         ", ".join(f"{_esc(m)} {v:.2f}" for m, v in ch.items()))
        else:
            L.append("• Canlı matris yayını taze değil / veri yok (köprü 120 sn'den eski).")
        if d.get("xr"):
            L.append(f"• X-Ray kapsamı (kripto): {d['xr']['with_xr']}/{d['xr']['crypto']} varlıkta gerçek taker verisi")

        mt = d.get("mtf")
        if mt and mt["n_mtf"]:
            L.append(f"• Çok zaman dilimli kanıt (mikro/ara/makro) {mt['n_mtf']} varlıkta; 🎯 muazzam tetik (hacim>=%90 & CMF>=%70): "
                     + (", ".join(_esc(x) for x in mt["trigger"]) if mt["trigger"] else "yok") + (f" (+{mt['n_trigger'] - len(mt['trigger'])})" if mt["n_trigger"] > len(mt["trigger"]) else ""))
            ad = mt["lab"]["adaptive"]
            L.append("• Pay oranları: " + ", ".join(f"{k} {'canlı ölçümle uyarlanmış' if v else 'ön bilgi'}" for k, v in ad.items()) +
                     f" (panel {mt['lab']['snapshots']} kesit, {mt['lab']['resolved_4h']} çözülmüş)")
        m = d.get("macro")
        L.append("")
        L.append("<b>3) Makro savunma</b>")
        if m is None:
            L.append("• Radar verisi yok.")
        elif m.get("level", 0) >= 1:
            L.append(f"• L{m['level']} aktif (giriş büyüklüğü x{m.get('size_mult')}): " + _esc("; ".join(m.get("reasons", [])[:2])))
        else:
            L.append("• Savunma kapalı (L0): yakın yüksek-önemli olay/sürpriz yok.")

        nw = d.get("news")
        L.append("")
        L.append("<b>4) Gerçek haber köprüsü</b>")
        if nw:
            L.append(f"• Genel akış: {nw['sources_live']}/{nw['sources_total']} kaynak canlı • Sembol taraması: {nw['scanned']}/{nw['universe']} varlık")
            for mv in nw["movers"]:
                L.append(f"  📰 {_esc(mv['symbol'])} {mv['pts']:+.1f} puan ({mv['n']} haber): {_esc(mv['top'])}")
            if not nw["movers"]:
                L.append("  Kanıtlı (≥2 haber, ≥2 yayıncı) puan etkisi olan varlık yok.")
        else:
            L.append("• Haber köprüsü verisi yok.")

        ls = d.get("loss")
        L.append("")
        L.append("<b>5) Kayıp analizi (gölge arena, maliyet düşülmüş)</b>")
        if ls:
            L.append(f"• {ls['n']} işlem: brüt %{ls['gross']:+.1f} -> NET %{ls['net']:+.1f} • net isabet %{ls['hit_net']:.0f}")
            for t in ls["top"]:
                L.append(f"  ⚠ {_esc(t['label'])}: {t['n']} işlem (net %{t['net_pct']:+.1f})")
            L.append(f"• Giriş kapısı: <b>{_esc(ls['mode'])}</b> ({_esc(ls['regime'])})")
        else:
            L.append("• Arşivde yeterli kapanmış gölge işlem yok.")

        sf = d.get("sniff")
        L.append("")
        L.append("<b>6) Piyasa koklama (seans / tehdit / olay-tepki)</b>")
        if sf:
            c = sf["ctx"]
            nx = sf["next"] or {}
            L.append(f"• Şimdi: <b>{_esc(c['session'])}</b> ({_esc(c['phase'])}) • rejim {_esc(c['regime'])} • tehdit seviyesi {sf['threat']}"
                     + (f" ({_esc(', '.join(sf['threat_cats']))})" if sf["threat_cats"] else ""))
            if nx:
                L.append(f"• Sonraki seans açılışı: {_esc(nx.get('session'))} ~{nx.get('in_min')} dk sonra")
            ck = sf["crypto_clock"]["slot"]
            if ck["n"]:
                L.append(f"• Bu saat dilimi (kripto, ölçülmüş n={ck['n']}): ort 5dk getiri %{ck['mean_pct']:+.3f}, oynaklık %{ck['vol_pct']:.3f}, yükselen %{ck['up_pct']:.0f}")
            else:
                L.append("• Bu saat dilimi için henüz ölçüm yok (örnek birikiyor).")
            for t, v in sf["reactions"].items():
                if v:
                    L.append(f"• {_esc(t)} sonrası +1sa kripto: ort %{v['mean_pct']:+.2f} (n={v['n']}, yükselen %{v['up_pct']:.0f})")
            for tag, lst in (("⚠ En kötü bağlam", sf["worst"]), ("✅ En iyi bağlam", sf["best"])):
                for e in lst:
                    L.append(f"• {tag}: {_esc(' / '.join(map(str, e['key'])))} — n={e['n']}, net ort %{e['avg_net']:+.2f}, isabet %{e['hit']:.0f}")
            L.append(f"• Öğrenme: {sf['learning']['rows_used']} işlem, {sf['learning']['contexts']} bağlam, {sf['learning']['clock_samples']} saat örneği")
        else:
            L.append("• Koklama verisi yok.")

        L.append("")
        L.append("<b>7) Yapılan düzeltmeler / geliştirmeler (son turlar)</b>")
        for tur, txt in CHANGELOG[-CHANGELOG_SHOW:]:
            L.append(f"• [{tur}] {_esc(txt)}")
        L.append("")
        L.append("<i>Tüm sayılar canlı sistemden; veri yoksa — yazılır. Bu rapor yatırım tavsiyesi değildir.</i>")
        return "\n".join(L)

    def build(self, now: Optional[float] = None) -> str:
        return self.render(self.collect(now))

    # ------------------------------------------------------------------ gönderim
    @staticmethod
    def split(text: str, limit: int = TG_LIMIT) -> List[str]:
        if len(text) <= limit:
            return [text]
        parts, cur = [], ""
        for line in text.split("\n"):
            if len(cur) + len(line) + 1 > limit and cur:
                parts.append(cur)
                cur = ""
            cur += line + "\n"
        if cur.strip():
            parts.append(cur)
        return parts

    def _send(self, text: str) -> bool:
        fn = self.send_fn
        if fn is None:
            from services.engine.telegram_notifier import send_telegram_alert
            fn = send_telegram_alert
        ok = True
        for part in self.split(text):
            ok = bool(fn(part)) and ok
        return ok

    def send_report(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        d = self.collect(now)
        text = self.render(d)
        ok = self._send(text)
        if ok:
            ov = (d.get("arena") or {}).get("overall", {})
            self.state["count"] = int(self.state.get("count", 0)) + 1
            self.state["prev"] = {"hit": ov.get("hit_rate_pct"), "n": ov.get("n"), "ts": now}
        return {"sent": ok, "chars": len(text), "text": text}

    # ------------------------------------------------------------------ zamanlama
    @staticmethod
    def slot_for(now: float) -> str:
        """TSİ çift saat başı slotu (00,02,...,22)."""
        dt = datetime.fromtimestamp(now, TRT)
        return dt.strftime("%Y%m%d-") + f"{dt.hour - dt.hour % 2:02d}"

    def due(self, now: Optional[float] = None) -> bool:
        now = now or time.time()
        return self.state.get("last_sent_slot") != self.slot_for(now)

    def _save(self) -> None:
        try:
            _atomic_write(self.state_file, self.state)
        except Exception as e:
            logger.warning(f"[KONSEY TG] durum yazılamadı: {e}")

    async def run_loop(self, poll_seconds: int = 60, warmup_seconds: int = 90) -> None:
        """Sonsuz döngü: her TSİ çift saat diliminde BİR rapor. Yeniden başlatmada aynı slot ikinci kez gönderilmez.
        Gönderim başarısızsa (token yok / ağ) slot mühürlenmez -> bir sonraki turda yeniden denenir."""
        logger.info("📨 [KONSEY TG] 2 saatlik Telegram konsey raporu döngüsü başladı.")
        await asyncio.sleep(warmup_seconds)          # canlı tick/matris dolsun
        while True:
            try:
                if self.due():
                    res = await asyncio.get_running_loop().run_in_executor(None, self.send_report)
                    if res["sent"]:
                        self.state["last_sent_slot"] = self.slot_for(time.time())
                        self._save()
                        logger.info(f"📨 [KONSEY TG] rapor gönderildi ({res['chars']} karakter).")
            except Exception as e:
                logger.error(f"[KONSEY TG] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)


council_reporter = CouncilTelegramReporter()
