"""Darwin Ar-Ge günlüğü testleri (düz assert): python tests/test_darwin_journal.py"""
import json, logging, os, sys, tempfile, time, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.engine import darwin_journal as DJ

NOW = 1_800_000_000.0


def pick(i, net, cycle, group="CRYPTO", outcome="TIMEOUT", fill=False, regime="TRENDING_BULL", mfe=0.3, tp=5.0, alpha=None, t=None):
    return {"id": f"p{i}", "cycle_id": cycle, "group": group, "net_pct": net, "pnl_pct": net + 0.4, "outcome": outcome, "fill": fill, "learn": True,
            "council": {"regime": regime}, "mfe_pct": mfe, "tp_pct": tp, "alpha_pct": alpha, "closed_ts": NOW - 600 - i, "win": net > 0}


def test_cluster_t_does_not_treat_same_wave_picks_as_independent():
    rows = [pick(i, -0.5, f"C{i // 10}") for i in range(30)]           # 30 satır ama yalnız 3 dalga
    ct = DJ.cluster_t(rows)
    assert ct["n"] == 30 and ct["cycles"] == 3
    assert DJ.level(30, None) == "ipucu", "t hesaplanamazsa (az dalga) 'ölçüldü' denmez"
    assert DJ.level(40, -3.0) == "ölçüldü" and DJ.level(5, -3.0) == "yetersiz"


def test_unreachable_target_finding_and_levels():
    rows = [pick(i, -0.5, f"C{i // 3}", outcome="TIMEOUT", mfe=0.3, tp=5.0) for i in range(60)]
    f = {x["id"]: x for x in DJ.diagnose(rows, rows, {})}
    assert "hedef_ulasilamaz" in f and f["hedef_ulasilamaz"]["metrics"]["timeout_share"] == 1.0, f.keys()
    assert f["hedef_ulasilamaz"]["level"] in ("ipucu", "ölçüldü")
    ok_rows = [pick(i, 1.0, f"C{i // 3}", outcome="TP", mfe=5.0, tp=5.0) for i in range(30)]
    assert "hedef_ulasilamaz" not in {x["id"] for x in DJ.diagnose(ok_rows, ok_rows, {})}, "hedefler ulaşılıyorsa teşhis yok"


def test_fill_vs_elite_and_crash_findings_need_both_groups():
    rows = ([pick(i, -0.9, f"A{i // 2}", fill=True, regime="PANIC_CRASH") for i in range(20)]
            + [pick(100 + i, -0.1, f"B{i // 2}", fill=False, regime="TRENDING_BULL") for i in range(20)])
    ids = {x["id"]: x for x in DJ.diagnose(rows, rows, {})}
    assert "kota_sinifi" in ids and "kötü" in ids["kota_sinifi"]["text"] and "rejim_kriz" in ids
    only_fill = [r for r in rows if r["fill"]]
    assert "kota_sinifi" not in {x["id"] for x in DJ.diagnose(only_fill, only_fill, {})}, "karşılaştırma grubu yoksa bulgu üretilmez"


def test_wick_and_ranker_findings_from_report():
    rep = {"sl_wick": {"groups": {"CRYPTO": {"n": 40, "up_d_pct": 60.0, "down_d_pct": 20.0, "recovered_entry_pct": 35.0}}},
           "ranker_race": {"ROUTER": {"n": 3}, "RS": {"n": 3, "vs_ROUTER_mean": 0.1, "vs_ROUTER_t": 0.9}}}
    f = {x["id"]: x for x in DJ.diagnose([], [], rep)}
    assert f["stop_fitil_crypto"]["level"] == "ölçüldü" and "yukarı gidenler %60.0" in f["stop_fitil_crypto"]["text"]
    assert f["siralayici_yetersiz"]["level"] == "yetersiz" and "3/30" in f["siralayici_yetersiz"]["text"]


def test_applied_changes_list_what_was_actually_configured():
    prev = {"ts": NOW - 7200, "genes": {"cmf_weight_mult": 0.6679, "vol_weight_mult": 1.4347, "flag": True}, "provider_weights": {"macro_regime": 0.92}}
    rep = {"genes": {"cmf_weight_mult": 0.6279, "vol_weight_mult": 1.4347, "flag": False}, "provider_weights": {"macro_regime": 0.88}, "overall": {"n": 5}}
    gov = [{"ts": NOW - 100, "param": "exit_tp_scale", "old": 1.5, "new": 1.4, "evidence": {"why": "kanıtsız ölçekler 1.0'a dönüyor"}},
           {"ts": NOW - 90, "param": "cell_adj", "old": 14, "new": 12, "evidence": {"why": "x", "changed": {"phase=PANIC_DUMP": [2.0, 0.0]}}},
           {"ts": NOW - 99999, "param": "eski", "old": 1, "new": 2, "evidence": {}}]
    e = DJ.build_entry(NOW, {"cycle_id": "ARENA-ROT-1", "kind": "ROTATION"}, rep, [pick(1, -0.2, "C1")], prev, gov, {"regime": "X", "stance": "GUARD"}, "özet")
    ch = " | ".join(e["applied_changes"])
    assert "gen cmf_weight_mult: 0.6679 -> 0.6279" in ch and "vol_weight_mult" not in ch and "flag" not in ch
    assert "exit_tp_scale: 1.5 -> 1.4" in ch and "phase=PANIC_DUMP +2->+0" in ch and "eski" not in ch
    assert "sağlayıcı ağırlığı macro_regime: 0.92 -> 0.88" in ch
    assert e["window"]["n"] == 1 and e["window"]["since_trt"] and e["council"]["stance"] == "GUARD"


def test_source_scorecard_enters_journal_only_when_measured():
    summ = {"best": [{"source": "tg_wublockchainenglish", "level": "ölçüldü", "n": 55, "t": 2.6, "mean_alpha_pct": 0.31, "hit_pct": 61.0, "hours": 22, "mult": 1.1},
                     {"source": "reddit_wsb", "level": "ipucu", "n": 15, "t": 1.0, "mean_alpha_pct": 0.5, "hit_pct": 70.0, "hours": 6, "mult": 1.0}],
            "worst": []}
    e = DJ.build_entry(NOW, {"cycle_id": "C", "kind": "ROTATION"}, {"genes": {}}, [], None, [], {}, "", ["kaynak ağırlığı x: x1 -> x1.1"], summ)
    ids = {f["id"] for f in e["findings"]}
    assert "kaynak_tg_wublockchainenglish" in ids and "kaynak_reddit_wsb" not in ids, "ipucu düzeyindeki kaynak bulgu sayılmaz"
    assert "kaynak ağırlığı x: x1 -> x1.1" in e["applied_changes"] and e["source_scorecard"]["best"][0]["n"] == 55


def test_journal_persistence_and_cap():
    d = tempfile.mkdtemp(); p = os.path.join(d, "j.json")
    assert DJ.read_journal(p) == []
    for i in range(DJ.KEEP + 5):
        DJ.append_entry(p, {"ts": i})
    rows = DJ.read_journal(p, 1000)
    assert len(rows) == DJ.KEEP and rows[-1]["ts"] == DJ.KEEP + 4 and DJ.read_journal(p, 2) == rows[-2:]
    open(p, "w").write("bozuk")
    assert DJ.read_journal(p) == [], "bozuk dosya çökertmez"


def test_arena_writes_journal_entries():
    from services.engine import darwin_arena_rotation as R
    d = tempfile.mkdtemp()
    a = R.DarwinArenaRotation(data_dir=d)
    a.open_shadow_fn = lambda symbol, **kw: object()
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.market_open_fn = lambda s, g: True
    u = {f"C{i}USDT": {"symbol": f"C{i}USDT", "market": "CRYPTO", "price": 10 + i, "change_pct": 1.0, "is_open": True, "confidence": 90 - i,
                       "volume_ratio": 1.0, "xray_ratio": 1.0, "cmf": 0.0, "rsi_mtf": 55.0, "high": 12 + i, "low": 9 + i} for i in range(8)}
    res = a.run_cycle(u, "ROTATION", NOW)
    a._write_journal(res)
    rows = DJ.read_journal(os.path.join(d, "darwin_journal.json"))
    assert len(rows) == 1 and rows[0]["cycle_id"] == res["cycle_id"] and "findings" in rows[0] and "applied_changes" in rows[0]
    a._write_journal({"cycle_id": "X", "kind": "ROTATION"})
    assert len(DJ.read_journal(os.path.join(d, "darwin_journal.json"))) == 2


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
