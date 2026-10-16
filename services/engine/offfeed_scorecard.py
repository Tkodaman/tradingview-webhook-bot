"""Akış-dışı çift karnesi (YALNIZ ÖLÇÜM).

Darwin arenası, canlı fiyat akışında (TradingView tarayıcısı) bulunmayan çiftleri de seçer (tokenleştirilmiş hisseler
KORUBUSDT/NVDABUSDT/SNDKBUSDT, yeni listelemeler vb.). Bu çiftlerin gerçekten edge verip vermediği, akıştaki çiftlere göre
ayrı ölçülür. Kural: bu modül ana sisteme (Darwin, karantina, ML, turnuva, kayıp sigortası) HİÇBİR ŞEY yazmaz, onlardan
HİÇBİR ŞEY okumaz; yalnız kendi dosyasına (data/shadow_offfeed_scorecard.json) yazar. Karar kuralı: bir grupta n>=30
olmadan 'edge var/yok' denmez.
"""
import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional

STATE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "shadow_offfeed_scorecard.json"
MAX_TRADES = 1500
MIN_N = 30
FLAT_BAND_PCT = 0.05  # |getiri| bu bandın içindeyse 'yatay' (fiyat fiilen kıpırdamadı)


def _bucket() -> Dict[str, Any]:
    return {"n": 0, "wins": 0, "flat": 0, "pnl_usd": 0.0, "pnl_pct_sum": 0.0}


class OffFeedScorecard:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else STATE_FILE
        self._lock = threading.Lock()
        self.state = self._load()

    def _load(self) -> Dict[str, Any]:
        empty = {"offfeed": _bucket(), "infeed": _bucket(), "by_symbol": {}, "trades": []}
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for k, v in empty.items():
                    data.setdefault(k, v)
                return data
        except Exception:
            pass
        return empty

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    @staticmethod
    def _add(b: Dict[str, Any], pnl_pct: float, pnl_usd: float) -> None:
        b["n"] += 1
        b["wins"] += 1 if pnl_pct > 0 else 0
        b["flat"] += 1 if abs(pnl_pct) < FLAT_BAND_PCT else 0
        b["pnl_usd"] = round(b["pnl_usd"] + pnl_usd, 4)
        b["pnl_pct_sum"] = round(b["pnl_pct_sum"] + pnl_pct, 4)

    def record(self, symbol: str, off_feed: bool, pnl_pct: float, pnl_usd: float, duration_min: int = 0,
               exit_reason: str = "", market: str = "", mfe_pct: Optional[float] = None, closed_at: str = "") -> None:
        pnl_pct = float(pnl_pct or 0.0)
        pnl_usd = float(pnl_usd or 0.0)
        with self._lock:
            self._add(self.state["offfeed" if off_feed else "infeed"], pnl_pct, pnl_usd)
            if off_feed:
                s = self.state["by_symbol"].setdefault(symbol, {"n": 0, "wins": 0, "pnl_usd": 0.0})
                s["n"] += 1
                s["wins"] += 1 if pnl_pct > 0 else 0
                s["pnl_usd"] = round(s["pnl_usd"] + pnl_usd, 4)
                self.state["trades"].append({
                    "symbol": symbol, "market": market, "pnl_pct": round(pnl_pct, 3), "pnl_usd": round(pnl_usd, 3),
                    "duration_min": int(duration_min or 0), "exit_reason": exit_reason,
                    "mfe_pct": None if mfe_pct is None else round(float(mfe_pct), 3), "closed_at": closed_at,
                })
                del self.state["trades"][:-MAX_TRADES]
            self._save()

    @staticmethod
    def _stats(b: Dict[str, Any]) -> Dict[str, Any]:
        n = b["n"]
        decided = n - b["flat"]
        return {
            "n": n,
            "win_rate_pct": round(100.0 * b["wins"] / n, 1) if n else None,
            "win_rate_decided_pct": round(100.0 * b["wins"] / decided, 1) if decided > 0 else None,
            "flat_pct": round(100.0 * b["flat"] / n, 1) if n else None,
            "avg_pnl_pct": round(b["pnl_pct_sum"] / n, 3) if n else None,
            "total_pnl_usd": round(b["pnl_usd"], 2),
        }

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            off, inn = self._stats(self.state["offfeed"]), self._stats(self.state["infeed"])
            top = sorted(self.state["by_symbol"].items(), key=lambda kv: -kv[1]["n"])[:10]
            last = list(reversed(self.state["trades"][-10:]))
        if off["n"] < MIN_N or inn["n"] < MIN_N:
            verdict = f"VERİ YETERSİZ (her grupta n>={MIN_N} gerekir: akış-dışı {off['n']}, akışta {inn['n']})"
        else:
            d = off["avg_pnl_pct"] - inn["avg_pnl_pct"]
            verdict = ("akış-dışı çiftler akıştakilerden BETER" if d < 0 else "akış-dışı çiftler akıştakilerden İYİ") + f" (ort getiri farkı {d:+.3f} puan)"
        return {
            "offfeed": off, "infeed": inn, "verdict": verdict, "min_n": MIN_N,
            "by_symbol": [{"symbol": s, "n": v["n"], "wins": v["wins"], "pnl_usd": round(v["pnl_usd"], 2)} for s, v in top],
            "last_trades": last,
        }


offfeed_scorecard = OffFeedScorecard()
