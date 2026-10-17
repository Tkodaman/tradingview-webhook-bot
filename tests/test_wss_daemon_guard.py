"""WSS X-Ray daemon takılma koruması testleri (düz assert): python tests/test_wss_daemon_guard.py"""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.data_ingestion import wss_xray_daemon as D


def _top_level_imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for node in tree.body:                      # yalnız modül DÜZEYİ (fonksiyon içi değil)
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_stall_detection_is_pure_and_bounded():
    assert D.stalled(1000.0, 1000.0 + D.STALL_LIMIT_S) is False, "tam eşikte takılma sayılmaz"
    assert D.stalled(1000.0, 1000.0 + D.STALL_LIMIT_S + 0.1) is True
    assert D.stalled(1000.0, 1010.0) is False
    assert D.STALL_LIMIT_S >= 120.0, "geçmiş doldurma (65 sembol ~15 sn) ve 15 dk'lık tünel yenilemesi yanlış alarm vermemeli"
    t0 = D._last_progress
    D._touch()
    assert D._last_progress >= t0


def test_shared_modules_are_imported_before_threads_start():
    """Regresyon (17 Eki): evren eşitleme iş parçacığı `urllib.request`, geçmiş doldurma işçileri `requests` içe aktarırken kilitlendi.
    İkisi de iş parçacığı başlamadan, modül düzeyinde yüklenmiş olmalı."""
    d = _top_level_imports(os.path.join(ROOT, "services", "data_ingestion", "wss_xray_daemon.py"))
    a = _top_level_imports(os.path.join(ROOT, "services", "data_ingestion", "asset_universe_manager.py"))
    assert {"urllib.request", "requests", "websockets"} <= d, d
    assert "urllib.request" in a and "json" in a, a


if __name__ == "__main__":
    test_stall_detection_is_pure_and_bounded()
    print("OK stall")
    test_shared_modules_are_imported_before_threads_start()
    print("OK imports")
