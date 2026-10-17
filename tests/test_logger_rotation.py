"""trade.log döndürme testi (düz assert): python tests/test_logger_rotation.py"""
import os, sys, tempfile, logging
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from logging.handlers import RotatingFileHandler

def test_rotating_handler_caps_size():
    d = tempfile.mkdtemp()
    h = RotatingFileHandler(os.path.join(d, "t.log"), maxBytes=2000, backupCount=2, encoding="utf-8")
    lg = logging.getLogger("rot_test"); lg.setLevel(logging.INFO); lg.addHandler(h); lg.propagate = False
    for i in range(300):
        lg.info("satır %d %s", i, "x" * 40)
    h.close()
    files = sorted(os.listdir(d))
    assert len(files) == 3, files                       # t.log + t.log.1 + t.log.2 (backupCount=2)
    assert all(os.path.getsize(os.path.join(d, f)) <= 2000 + 200 for f in files)

if __name__ == "__main__":
    test_rotating_handler_caps_size(); print("ok")
