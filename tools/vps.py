"""VPS'te komut çalıştır:  python tools/vps.py "pm2 status"

2026-12-04: gcloud IAP yolu bu PC'de bozuk kimlik yüzünden 'yetki yok' veriyordu. Artık doğrudan SSH anahtarı
(~/.ssh/config içindeki 'tv-vps-asus' = ASUS@34.34.50.3, botun pm2 kullanıcısı) kullanılır; o başarısız olursa gcloud denenir.
Ortam değişkeni VPS_SSH_HOST ile host değiştirilebilir (ör. tv-vps = tolga_kodaman_67).
"""
import os
import subprocess
import sys

SSH_HOST = os.getenv("VPS_SSH_HOST", "tv-vps-asus")
GCLOUD = ["gcloud.cmd" if os.name == "nt" else "gcloud", "compute", "ssh", "instance-20261003-182635",
          "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap"]


def _out(p):
    for stream, text in ((sys.stdout, p.stdout), (sys.stderr, p.stderr)):
        if text:
            try:
                print(text, file=stream, end="" if text.endswith("\n") else "\n")
            except Exception:
                print(text.encode("ascii", errors="replace").decode("ascii"), file=stream)


def run_vps(cmd_str: str) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", SSH_HOST, cmd_str]
    try:
        p = subprocess.run(ssh, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if p.returncode != 255:          # 255 = ssh bağlantı hatası; diğer kodlar komutun kendi çıkış kodu
            _out(p)
            return p.returncode
        print(f"[vps.py] SSH ({SSH_HOST}) basarisiz, gcloud deneniyor: {p.stderr.strip()[:200]}", file=sys.stderr)
    except FileNotFoundError:
        print("[vps.py] ssh bulunamadi, gcloud deneniyor", file=sys.stderr)
    p = subprocess.run(GCLOUD + [f"--command={cmd_str}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    _out(p)
    return p.returncode


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('Kullanim: python tools/vps.py "<komut>"   (ornek: python tools/vps.py "pm2 status")')
        sys.exit(1)
    sys.exit(run_vps(" ".join(sys.argv[1:])))
