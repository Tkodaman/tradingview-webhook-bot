"""Karar izi (deterministik 'neden bu sırada?') + iç ses/istihbarat dürüstlük kontrolleri (saf birim testleri)."""
import asyncio
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from services.engine import decision_trace as DT  # noqa: E402

N = 0


def ok(name, cond, extra=""):
    global N
    assert cond, f"FAIL: {name} {extra}"
    N += 1


# ── Karar izi ───────────────────────────────────────────────────────────────────
late = {"symbol": "ZAMAUSDT", "market": "CRYPTO", "tier": 1, "momentum_phase": "LATE_MOMENTUM", "confidence_score": 47.9,
        "decision_gate": "ALLOW_ENTRY", "tape": "NEUTRAL", "tape_block": False, "accel": [], "is_late_fomo": True,
        "cont_fail": [{"code": "RSI", "text": "RSI 68.7 > 66"}, {"code": "CHG", "text": "Değişim %+9.3 (sınır %0-8.0)"}],
        "runway_real": 3.15, "change_pct": 9.3, "rsi": 68.7, "volume_ratio": 2.49,
        "score_breakdown": {"mtf_evidence": 29.0, "technical": 11.2, "state_bonus": -15.0, "darwin": 0.0, "news_pts": 0.0}}
tr = DT.explain(late, 10, 22)
ok("başlık sıra/rütbe/faz/güven taşır", "#10/22" in tr["headline"] and "LATE_MOMENTUM" in tr["headline"] and "47.9" in tr["headline"], tr["headline"])
ok("puan dökümü büyükten küçüğe, sıfırlar yok", [p["key"] for p in tr["parts"]] == ["mtf_evidence", "state_bonus", "technical"], str(tr["parts"]))
ok("DEVAM şartları engel olarak listelenir", any("RSI 68.7" in b for b in tr["blockers"]) and any("Değişim" in b for b in tr["blockers"]))
ok("geç kalma kapısı kapalı görünür", any(g["name"] == "Geç kalma kapısı" and not g["ok"] for g in tr["gates"]))

good = {"symbol": "AVAUSDT", "tier": 4, "momentum_phase": "COILED_SPRING", "confidence_score": 85.6, "decision_gate": "ALLOW_ENTRY",
        "tape": "NEUTRAL", "tape_block": False, "accel": [], "is_late_fomo": False, "runway_real": 5.2, "cont_fail": [],
        "score_breakdown": {"state_bonus": 25.0}}
tg = DT.explain(good, 1, 22)
ok("podyum adayı + engel yok -> 'şartların hepsi geçti'", not tg["blockers"] and any("hepsi geçti" in l for l in tg["lines"]), str(tg["lines"]))

blk = {"symbol": "KRDMD", "tier": -1, "momentum_phase": "NEUTRAL", "confidence_score": 0.0, "decision_gate": "DATA_BLOCKED",
       "missing_fields": ["volume_ratio"], "volume_ratio": None, "data_delay_s": 900}
tb = DT.explain(blk)
ok("veri bloğu nedenini söyler", any("volume_ratio" in b for b in tb["blockers"]) and "veri bloklu" in tb["headline"])
ok("ölçülemeyen hacim uydurulmaz + gecikme yazılır", any("hacim ölçülemedi" in l and "15 dk gecikmeli" in l for l in tb["lines"]), str(tb["lines"]))
ok("olmayan alan cümleye girmez (tape yoksa piyasa yönü kapısı yok)", not any(g["name"] == "Piyasa yönü" for g in tb["gates"]))

data = {"matrix": [late, good], "grouped": {"CRYPTO": [good, late]}}
late["market"] = good["market"] = "CRYPTO"
ex = DT.explain_from_cache(data, "zama")
ok("sembol kısaltmasıyla bulunur ve piyasadaki sırası hesaplanır", ex and "#2/2" in ex["headline"], str(ex and ex["headline"]))
ok("bulunamayan sembol None", DT.explain_from_cache(data, "YOKUSDT") is None and DT.explain_from_cache(None, "X") is None)

# ── Son kural kontrolü (Yüce Divan): ölçülmeyen iddia yok ───────────────────────
from services.intelligence.yuce_divan_oracle import YuceDivanOracle  # noqa: E402
yd = YuceDivanOracle()
r1 = asyncio.run(yd.get_council_decision("AAA", 60.0, 50.0, 0.62))
ok("hacim vetosu ölçülen değeri söyler, 'karanlık havuz' iddiası yok", not r1["approved"] and "0.62x" in r1["admin_msg"] and "Karanlık" not in r1["admin_msg"], r1["admin_msg"])
r2 = asyncio.run(yd.get_council_decision("BBB", 60.0, 50.0, 1.4))
ok("onay mesajı sahnelemesiz ('füze/keskin nişancı' yok)", r2["approved"] and "füze" not in r2["admin_msg"].lower() and "RSI 50.0" in r2["admin_msg"], r2["admin_msg"])

# ── Kaynak taraması: düşünce/istihbarat metinlerinde ölçülmeyen iddia kalmadı ───
dash = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
for bad in ("24 kantitatif indikatör", "Bayes kazanma olasılığı", "milisaniyelik denetleniyor", "emir defteri derinliğini canlı izliyor",
            "Yerli/Yabancı takas desteği", "kurumsal alım dalgası", "'ASTRA-6', 'Gemini-1.5'", "kanıtlanmış kazananlara +3.5 puan"):
    ok(f"panelde sabit/uydurma metin yok: {bad}", bad not in dash)
ar = open(os.path.join(ROOT, "routers", "analytics_router.py"), encoding="utf-8").read()
for bad in ("Vadeli endeksler (NQ)", "Order-book derinliği", "%50 korumalı", 'info.get("score_bonus", 3.5)', 'info.get("recent_pnl_pct", 2.0)'):
    ok(f"iç seste uydurma/varsayılan sayı yok: {bad}", bad not in ar)
run = open(os.path.join(ROOT, "services", "engine", "auto_runner.py"), encoding="utf-8").read()
ok("hacim anomalisine kanıtsız +30 'kesin onay' puanı yok", not re.search(r"is_dark_pool = True\s*\n\s*score \+= 30", run))
ok("emir defteri verisi yokken 'gizli balina' dalı kapalı", 'data.get("bid_ask_ratio") is not None and 0.0 <= chg_pct' in run)

ok("zeka motoru rastgele kalıp + 'balina tespit ettim' iddiası yok", "kurumsal hacim (balina) girişi tespit ettim" not in run and "random.choice(intros_high_score" not in run and "/8). Bu varlıkta" not in run)
dev = open(os.path.join(ROOT, "services", "engine", "darwin_evolution_engine.py"), encoding="utf-8").read()
ok("Darwin defans mesajı rejim kaynağını söyler ('piyasa çöküşte' diye genelleme yok)", "Piyasa çöküş rejiminde. Skor" not in dev)

# ── Darwin defans: yalnız gerçekten eksik şart yazılır ──
from datetime import datetime as _dt, timezone as _tz, timedelta as _td  # noqa: E402
from services.engine.darwin_evolution_engine import darwin_evolution_engine as _DE  # noqa: E402
if not (2 <= (_dt.now(_tz.utc) + _td(hours=3)).hour < 5):          # gece kilidi penceresinde bu yol çalışmaz
    _orig = _DE.get_active_stance
    _DE.get_active_stance = lambda: "GUARD"
    try:
        _ok, _msg, _ = _DE.evaluate_opportunity_safeguard("TEAMUSDT", 127.8, 1.98, 1.00, 0.5)
        ok("defans mesajı geçen şartı 'yetersiz' saymaz (skor 127.8 yazılmaz), eksik olanları yazar", (not _ok) and "127.8" not in _msg and "hacim 1.98x" in _msg and "XR 1.00" in _msg, _msg)
    finally:
        _DE.get_active_stance = _orig


# ── Rejim konsensüsü ──
from services.engine import regime_consensus as RC  # noqa: E402
_r = RC.decide({"konsey": "TRENDING_BULL", "darwin": "GUARD", "rejim_motoru": "BULL"}, 4 * 3600)
ok("bir kaynak savunma derse DEFANS + çelişki + eski Darwin işareti", _r["stance"] == "DEFANS" and _r["conflict"] and _r["darwin_stale"] and "darwin=GUARD" in _r["why"], str(_r))
ok("hepsi yükseliş -> ATAK", RC.decide({"konsey": "TRENDING_BULL", "rejim_motoru": "BULL"})["stance"] == "ATAK")
ok("karışık -> NÖTR, çelişki yok", (lambda r: r["stance"] == "NÖTR" and not r["conflict"])(RC.decide({"konsey": "SIDEWAYS_TESTERE", "rejim_motoru": "BULL"})))
ok("kaynak yoksa BİLİNMİYOR (uydurma yok)", RC.decide({})["stance"] == "BİLİNMİYOR")
_c = RC.current()
ok("canlı okuma piyasa başına; Darwin yalnız kriptoya girer", set(_c["by_market"]) == {"CRYPTO", "NASDAQ", "BIST"} and "darwin" not in _c["by_market"]["BIST"]["sources"], str(_c)[:300])

# ── Tek LLM geçidi (Claude -> Gemini Pro/Flash; Astra/OpenAI kaldırıldı) ──
from services.ai import llm_gateway as LG  # noqa: E402
_save = {k: os.environ.get(k) for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEYS", "GEMINI_MODEL_NAME", "GEMINI_FALLBACK_MODEL")}
_orig_post = LG._post
try:
    os.environ["GEMINI_API_KEY"], os.environ["GEMINI_API_KEY_1"], os.environ["GEMINI_API_KEYS"] = "G-KEY-0", "G-KEY-1", "G-KEY-1, G-KEY-2"
    os.environ.pop("GEMINI_MODEL_NAME", None); os.environ.pop("GEMINI_FALLBACK_MODEL", None)
    ok("geçit: anahtar havuzu tekilleştirilir (env + _1 + liste)", LG.gemini_keys() == ["G-KEY-0", "G-KEY-1", "G-KEY-2"])
    ok("geçit: model sırası Pro -> Flash", LG.gemini_models() == ["gemini-pro-latest", "gemini-flash-latest"])
    ok("kanıt kartı kuralı bir kez eklenir", LG.with_evidence_rule(LG.with_evidence_rule("X")).count("KANIT KARTI") == 1 and LG.with_evidence_rule("X").startswith("X"))
    calls = []
    def _post_pro_quota(model, key, body, timeout):
        calls.append((model, key, body))
        if "pro" in model:
            return 429, '{"error":{"code":429,"message":"quota"}}'
        return 200, '{"candidates":[{"content":{"parts":[{"text":"düşünce","thought":true},{"text":"tamam"}]}}]}'
    LG._post = _post_pro_quota
    LG._cool.clear()
    out = LG.gemini_chat([{"role": "user", "content": "SOL neden elendi?"}], max_tokens=100)
    ok("Pro kotada -> Flash yanıtlar, düşünme parçası metne karışmaz", out == "tamam" and calls[-1][0] == "gemini-flash-latest")
    ok("kanıt kuralı systemInstruction'da, çıktı sınırına düşünme payı eklenir", "KANIT KARTI" in calls[-1][2]["systemInstruction"]["parts"][0]["text"]
       and calls[-1][2]["generationConfig"]["maxOutputTokens"] == 100 + LG.THINKING_HEADROOM)
    n_pro = sum(1 for c in calls if "pro" in c[0])
    LG.gemini_chat([{"role": "user", "content": "tekrar"}])
    ok("kota alan (model, anahtar) bir saat denenmez", sum(1 for c in calls if "pro" in c[0]) == n_pro, str([c[:2] for c in calls]))
    ok("durum çıktısında anahtar metni YOK", "G-KEY" not in str(LG.gemini_status()))
    LG._cool.clear()
    LG._post = lambda m, k, b, t: (401, "bad key") if k != "G-KEY-2" else (200, '{"candidates":[{"content":{"parts":[{"text":"son anahtar"}]}}]}')
    ok("geçersiz anahtarlar atlanır, çalışan anahtar yanıtlar", LG.gemini_chat([{"role": "user", "content": "x"}]) == "son anahtar")
    LG._cool.clear()
    LG._post = lambda m, k, b, t: (500, "hata")
    try:
        LG.gemini_chat([{"role": "user", "content": "x"}]); _raised = False
    except RuntimeError:
        _raised = True
    ok("hepsi başarısızsa anlaşılır hata (sessiz sahte cevap yok)", _raised)
    for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_1", "GEMINI_API_KEYS"):
        os.environ.pop(k, None)
    try:
        LG.gemini_chat([{"role": "user", "content": "x"}]); _raised = False
    except RuntimeError:
        _raised = True
    ok("anahtar yoksa anlaşılır hata", _raised)
finally:
    LG._post = _orig_post
    LG._cool.clear()
    for k, v in _save.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

# ── Anahtar sızıntısı: kaynakta düz API anahtarı kalmadı ──
_leak = []
for _dp, _dn, _fn in os.walk(ROOT):
    if any(x in _dp for x in (".venv", "_yedek_orijinal", ".git", "__pycache__", "node_modules")):
        continue
    for _f in _fn:
        if _f.endswith((".py", ".html", ".js", ".bat")) and _f != "test_decision_trace.py":
            try:
                if "tc_live_" in open(os.path.join(_dp, _f), encoding="utf-8", errors="ignore").read():
                    _leak.append(_f)
            except Exception:
                pass
ok("kaynak kodda düz 'tc_live_' anahtarı yok", not _leak, str(_leak))

# ── Sosyal nabız karar izinde gözlem olarak ──
_ts = DT.explain({"symbol": "SOLUSDT", "tier": 1, "momentum_phase": "NEUTRAL", "decision_gate": "ALLOW_ENTRY", "social_pulse": 0.32, "news_pulse": -0.1, "volume_ratio": 1.2})
ok("karar izi sosyal/haber nabzını 'puana etkisiz' diye gösterir", any("sosyal +0.32" in l and "haber -0.10" in l and "puana etkisiz" in l for l in _ts["lines"]), str(_ts["lines"]))

# ── Kelly: aynı ADL satırı tekrar tekrar loglanmaz ──
from services.engine.kelly_criterion import KellyCriterionEngine  # noqa: E402
import core.logger as _cl  # noqa: E402
_logs = []
_orig_err = _cl.logger.error
_cl.logger.error = lambda m, *a, **k: _logs.append(m)
try:
    _k = KellyCriterionEngine()
    _hist = [{"symbol": f"S{i}", "net_pnl": -1.0 - i} for i in range(6)]
    for _ in range(5):
        _m = _k.calculate_multiplier(_hist)
finally:
    _cl.logger.error = _orig_err
ok("ADL çarpanı 0.25 ve log yalnız bir kez", _m == 0.25 and sum("ADL" in x for x in _logs) == 1, str(_logs))

print(f"TAMAM: {N} kontrol geçti")
