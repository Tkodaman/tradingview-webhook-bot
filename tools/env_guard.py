"""
VPS .env KORUMASI — kritik anahtarlar ezilirse otomatik geri koyar, botları yeniden başlatır
============================================================================================
Neden: yerel .env'yi de paketleyen bir dağıtım VPS'in .env dosyasını defalarca ezdi (17 Eki: 10:16, 10:27, 10:56, 11:19, 11:36, 11:56, 13:35 UTC).
Belirti: DATABASE_URL yanlış adrese döner (STATE LOAD 'near "%"' hatası, durum yazımı durur), CLAUDE_API_KEYS/PANEL_USER/PANEL_PASSWORD silinir.
Kaynak ne olursa olsun (başka oturum, eski betik, elle kopya) bu bekçi sorunu ≤ 30 sn + yeniden başlatma süresinde kapatır.

KURAL (yalnız bu anahtarlar, diğerlerine dokunulmaz):
  * CLAUDE_API_KEYS, PANEL_USER, PANEL_PASSWORD: altın dosyada var, .env'de YOKSA/BOŞSA geri konur (kasıtlı yenileme değeri değiştirir, silmez).
  * DATABASE_URL: altın dosyadan FARKLIYSA geri konur.
Altın dosya: /home/ASUS/env_golden_protected.txt (sadece bu 4 satır, 600). Anahtarı bilerek değiştireceksen önce altın dosyayı güncelle:
    python3 tools/env_guard.py --init     # .env'deki mevcut değerlerden altın dosyayı yeniden kurar (yalnız .env doğruyken!)
Çalıştırma: pm2 start tools/env_guard.py --name env-guard --interpreter python3   (30 sn döngü)
Günlük: /home/ASUS/env_guard.log (yalnız anahtar ADLARI; değerler asla yazılmaz).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List

ENV_PATH = os.environ.get("ENV_GUARD_ENV", "/home/ASUS/tradingview-webhook-bot/.env")
GOLD_PATH = os.environ.get("ENV_GUARD_GOLD", "/home/ASUS/env_golden_protected.txt")
LOG_PATH = os.environ.get("ENV_GUARD_LOG", "/home/ASUS/env_guard.log")
RESTORE_IF_MISSING = ("CLAUDE_API_KEYS", "PANEL_USER", "PANEL_PASSWORD")
RESTORE_IF_DIFFERENT = ("DATABASE_URL",)
PROTECTED = RESTORE_IF_MISSING + RESTORE_IF_DIFFERENT
COOLDOWN_S = 120.0


def parse(path: str) -> Dict[str, str]:
    d: Dict[str, str] = {}
    if not os.path.exists(path):
        return d
    for line in open(path, encoding="utf-8", errors="replace"):
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def needed_fixes(env: Dict[str, str], gold: Dict[str, str]) -> List[str]:
    """Geri konacak anahtar adları. Altın dosyada olmayan anahtar için bir şey yapılmaz (olmayanı uyduramayız)."""
    out = []
    for k in RESTORE_IF_MISSING:
        if gold.get(k) and not env.get(k):
            out.append(k)
    for k in RESTORE_IF_DIFFERENT:
        if gold.get(k) and env.get(k) != gold[k]:
            out.append(k)
    return out


def repair(env_path: str, gold_path: str, now: float | None = None) -> List[str]:
    """Gerekirse .env'yi yerinde onarır (önce yedeği alır). Dönen: onarılan anahtar adları (boş = sorun yok)."""
    gold, env = parse(gold_path), parse(env_path)
    fixes = needed_fixes(env, gold)
    if not fixes:
        return []
    ts = datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y%m%d%H%M%S")
    if os.path.exists(env_path):
        bak = os.path.join(os.path.dirname(gold_path) or ".", f"env_ezilmis_{ts}.txt")
        shutil.copy2(env_path, bak)
        os.chmod(bak, 0o600)
        lines = open(env_path, encoding="utf-8", errors="replace").read().splitlines()
    else:
        lines = []
    done = set()
    new_lines = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in fixes:
            if key not in done:
                new_lines.append(f"{key}={gold[key]}")
                done.add(key)
            continue                                   # tekrarlı/bozuk satırı at
        new_lines.append(line)
    for k in fixes:
        if k not in done:
            new_lines.append(f"{k}={gold[k]}")
    tmp = env_path + ".guard_tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(new_lines) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_path)
    return fixes


def init_gold(env_path: str, gold_path: str) -> List[str]:
    env = parse(env_path)
    got = [k for k in PROTECTED if env.get(k)]
    with open(gold_path, "w", encoding="utf-8", newline="\n") as f:
        for k in got:
            f.write(f"{k}={env[k]}\n")
    os.chmod(gold_path, 0o600)
    return got


def forensics(env_path: str, window_s: float = 120.0) -> str:
    """Ezilme anının izi (kaynağı bulmak için; DEĞER YAZILMAZ): .env değişme zamanı, Windows satır sonu (CRLF = yerel kopyadan gelmiş),
    anahtar sayısı, aynı ±window_s içinde değişen depo dosyaları (paket açılımı mı tek dosya mı), bağlı oturumlar, son tar/scp süreçleri."""
    parts = []
    try:
        st = os.stat(env_path)
        crlf = b"\r\n" in open(env_path, "rb").read()
        parts.append(f"mtime={datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime('%H:%M:%S')} crlf={crlf} "
                     f"anahtar={len(parse(env_path))}")
        root = os.path.dirname(env_path)
        near = []
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in (".venv", ".git", "__pycache__", "logs", "node_modules")]
            for fn in fns:
                p = os.path.join(dp, fn)
                try:
                    if abs(os.path.getmtime(p) - st.st_mtime) <= window_s and p != env_path:
                        near.append(os.path.relpath(p, root))
                except OSError:
                    pass
        parts.append(f"yakın_değişen={len(near)} örnek={sorted(near)[:6]}")
    except Exception as e:
        parts.append(f"stat hata {type(e).__name__}")
    for cmd in (["who"], ["pgrep", "-af", "tar |scp|sftp-server"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip().replace("\n", " | ")
            parts.append(f"{cmd[0]}: {out[:300] or '-'}")
        except Exception:
            pass
    return " ; ".join(parts)


def _log(msg: str) -> None:
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC {msg}\n")


def main() -> None:
    if "--init" in sys.argv:
        print("altın dosya anahtarları:", ", ".join(init_gold(ENV_PATH, GOLD_PATH)) or "-")
        return
    last_act = 0.0
    _log("env-guard başladı")
    while True:
        try:
            now = time.time()
            if now - last_act >= COOLDOWN_S:
                trace = forensics(ENV_PATH) if needed_fixes(parse(ENV_PATH), parse(GOLD_PATH)) else ""
                if trace:
                    _log(f"İZ {trace}")
                fixed = repair(ENV_PATH, GOLD_PATH, now)
                if fixed:
                    last_act = now
                    _log(f"UYARI .env ezilmiş: geri konan anahtarlar {fixed}; botlar yeniden başlatılıyor")
                    subprocess.run(["pm2", "restart", "tv-bot", "telegram-bot", "--update-env"], capture_output=True, timeout=90)
        except Exception as e:
            _log(f"hata {type(e).__name__}: {str(e)[:120]}")
        time.sleep(30)


if __name__ == "__main__":
    main()
