"""Canlı matris geri testi MEGA_BULL rejiminde: rejim kovalama kapısı satırları podyumdan çıkarınca da 'uygunlar hep başta' kalmalı.
(5 Ara: VPS'te canlı rejim MEGA_BULL iken bu değişmez 150 kesitin 35'inde bozuluyordu; testler rejimden bağımsız olmalı.)"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = (
    "import runpy\n"
    "import services.engine.regime_chase_gate as g\n"
    "g.current_regime = lambda: 'MEGA_BULL'\n"
    f"runpy.run_path({os.path.join(ROOT, 'tests', 'test_router_live_matrix.py')!r}, run_name='__main__')\n"
)


def test_live_matrix_invariants_hold_in_mega_bull():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([p for p in [env.get("PYTHONPATH", ""), ROOT] if p])
    env.setdefault("PASSPHRASE", "x")
    env.setdefault("USE_POSTGRES", "false")
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=d, env=env, capture_output=True, text=True, timeout=300)
    tail = "\n".join((r.stdout + r.stderr).splitlines()[-6:])
    assert r.returncode == 0 and "TAMAM" in r.stdout, tail
