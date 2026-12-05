import json
import time

import pytest

from services.engine import bist_full_race as bfr
from services.engine.bist_full_race import (COLUMNS, BistFullRace, combine, evaluate_log, liquid, parse_llm_adjust,
                                            parse_rows, tech_score)


def _row(code, **kw):
    base = {"name": code, "description": f"{code} Holding", "close": 50.0, "change": 1.0, "volume": 1e6,
            "Value.Traded": 1e8, "relative_volume_10d_calc": 1.5, "market_cap_basic": 1e10, "RSI": 58, "RSI[1]": 55,
            "MACD.macd": 0.5, "MACD.signal": 0.3, "ADX": 25, "Stoch.K": 60, "Recommend.All": 0.4, "Recommend.MA": 0.5,
            "Recommend.Other": 0.1, "EMA20": 48, "EMA50": 46, "SMA200": 40, "ATR": 1.2, "BB.upper": 52, "BB.lower": 44,
            "Perf.W": 3.0, "Perf.1M": 6.0, "Perf.3M": 10.0, "price_52_week_high": 51.0, "sector": "Finance"}
    base.update(kw)
    return {"s": f"BIST:{code}", "d": [base[c] for c in COLUMNS]}


def test_parse_and_liquidity_filter():
    rows = parse_rows([_row("AAAA"), _row("BBBB", **{"Value.Traded": 1e6}), _row("CCCC", close=0.5), {"s": "x", "d": [1]}])
    assert [r["code"] for r in rows] == ["AAAA", "BBBB", "CCCC"]
    assert [liquid(r) for r in rows] == [True, False, False]


def test_overheated_scores_below_candidate():
    good = parse_rows([_row("GOOD")])[0]
    hot = parse_rows([_row("HOT", RSI=84, change=9.6, **{"Perf.W": 40})])[0]
    tg, th = tech_score(good), tech_score(hot)
    assert tg["score"] > th["score"]
    assert "tavana yakın" in th["why"] and th["parts"]["penalty"] < 0
    assert 0 <= th["score"] <= 100 and 0 <= tg["score"] <= 100


def test_missing_indicators_do_not_crash():
    r = parse_rows([_row("NONE", RSI=None, **{"MACD.macd": None, "EMA20": None, "price_52_week_high": None,
                                              "relative_volume_10d_calc": None, "Recommend.All": None})])[0]
    out = tech_score(r)
    assert 0 <= out["score"] <= 100


def test_news_moves_rank_and_macro_label():
    rows = parse_rows([_row("AAAA"), _row("BBBB")])
    now = time.time()
    items = [{"ts": now - 60, "title": "BBBB yeni ihale kazandı rekor kâr", "text": "", "weight": 1.0,
              "direction": 1.0, "strength": 0.9}]
    res = combine(rows, items, macro_dir=0.0, radar_level=0, now=now)
    assert res["list"][0]["code"] == "BBBB" and res["list"][0]["news_n"] == 1
    assert res["list"][0]["rank"] == 1
    neg = combine(rows, [], macro_dir=-1.0, radar_level=2, now=now)
    assert neg["macro"]["label"] == "TEMKİNLİ"


def test_llm_adjust_parsing_is_strict():
    txt = 'Tamam: {"AAAA": {"adj": 9, "why": "aşırı"}, "ZZZZ": {"adj": 2}, "BBBB": {"adj": "x"}, "CCCC": -1}'
    out = parse_llm_adjust(txt, ["AAAA", "BBBB", "CCCC"])
    assert out == {"AAAA": {"adj": 5.0, "why": "aşırı"}, "CCCC": {"adj": -1.0, "why": ""}}
    assert parse_llm_adjust("json yok", ["AAAA"]) == {}
    assert parse_llm_adjust("{bozuk", ["AAAA"]) == {}


def test_evaluate_log_edge():
    now = 1_000_000.0
    snap = {"ts": now - 86400, "top": [{"code": "AAAA", "close": 10.0}],
            "univ": {"AAAA": 10.0, "BBBB": 10.0, "CCCC": 10.0}}
    ev = evaluate_log([snap], {"AAAA": 11.0, "BBBB": 10.0, "CCCC": 9.5}, now)
    assert ev["n"] == 1 and ev["avg_edge"] == pytest.approx(10.0) and ev["avg_hit"] == 1.0
    assert evaluate_log([], {}, now)["n"] == 0


def test_run_once_end_to_end(tmp_path, monkeypatch):
    race = BistFullRace(data_dir=str(tmp_path))
    data = {"data": [_row("AAAA"), _row("BBBB", RSI=80, change=9.0), _row("THIN", **{"Value.Traded": 1e5})]}
    race.post = lambda url, body: data
    race.get = lambda url: "<rss><channel></channel></rss>"
    race.llm = lambda msgs, mt: '{"AAAA": {"adj": 2, "why": "haber temiz"}}'
    monkeypatch.setattr(race, "_news_inputs", lambda: ([], 0.0, 0))
    now = time.time()
    res = race.run_once(now=now)
    assert res["universe"] == 3 and res["liquid"] == 2 and res["llm_used"]
    assert res["list"][0]["code"] == "AAAA" and res["list"][0]["llm_adj"] == 2.0
    saved = json.load(open(tmp_path / "bist_race.json", encoding="utf-8"))
    assert saved["list"][0]["code"] == "AAAA"
    assert (tmp_path / "bist_race_log.jsonl").exists() and (tmp_path / "bist_race_eval.json").exists()
    assert race.top_tickers(n=5, now=now) == ["BIST:AAAA", "BIST:BBBB"]
    assert race.top_tickers(n=5, now=now + bfr.FRESH_S + 10) == []          # bayat liste beslenmez
    # LLM hata verirse tur bozulmaz
    race2 = BistFullRace(data_dir=str(tmp_path / "b"))
    race2.post = lambda url, body: data
    race2.get = lambda url: ""

    def boom(msgs, mt):
        raise RuntimeError("kota")
    race2.llm = boom
    monkeypatch.setattr(race2, "_news_inputs", lambda: ([], 0.0, 0))
    res2 = race2.run_once(now=now)
    assert res2["list"] and not res2["llm_used"]


def test_llm_rate_limit(tmp_path):
    race = BistFullRace(data_dir=str(tmp_path))
    calls = []
    race.llm = lambda msgs, mt: calls.append(1) or '{"AAAA": {"adj": 1}}'
    top = [{"code": "AAAA", "name": "A", "sector": "s", "score": 1, "tech": 1, "change": 1, "perf_w": 1, "rsi": 50,
            "rel_vol": 1, "turnover_m": 1, "news": 0, "news_n": 0, "news_heads": []}]
    mac = {"label": "NÖTR", "score": 0}
    race._llm_review(top, mac, 1000.0)
    race._llm_review(top, mac, 1000.0 + 60)          # 1 saat dolmadan yeni çağrı yok, önbellek döner
    assert len(calls) == 1


def test_session_state():
    # 2026-12-07 Pazartesi 11:00 TRT = 08:00 UTC ; Cumartesi kapalı
    from datetime import datetime, timezone
    mon = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc).timestamp()
    sat = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc).timestamp()
    night = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc).timestamp()
    assert BistFullRace.session_state(mon) == "OPEN"
    assert BistFullRace.session_state(sat) == "CLOSED"
    assert BistFullRace.session_state(night) == "CLOSED"
