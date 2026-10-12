import urllib.request
import json
import time

url = "http://127.0.0.1:8000/api/market/live-matrix"
try:
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = json.loads(resp.read().decode('utf-8'))
except Exception as e:
    print(f"Error fetching live matrix: {e}")
    raw = {}

# Use raw['matrix']
matrix = raw.get("matrix", [])
if not matrix and "grouped" in raw:
    matrix = raw["grouped"].get("CRYPTO", [])

crypto_items = [x for x in matrix if isinstance(x, dict) and (x.get("market") == "CRYPTO" or "USDT" in x.get("symbol", ""))]

print("================================================================================")
print(f"🌏 ASYA SEANSI (TOKYO / HONG KONG) CANLI ROTASYON SÜZGECİ")
print(f"📊 Toplam Canlı Kripto: {len(crypto_items)} Varlık | Saat: {time.strftime('%H:%M:%S UTC')}")
print("================================================================================")

candidates = []
for item in crypto_items:
    sym = item.get("symbol", "")
    price = float(item.get("price", 0) or 0)
    if price <= 0:
        continue
    chg = float(item.get("change_pct", item.get("change_24h", 0)) or 0)
    vol = float(item.get("volume_ratio", 1.0) or 1.0)
    xr = item.get("xray_ratio")
    xr_val = float(xr) if xr is not None else 1.0
    rsi = float(item.get("rsi", 50.0) or 50.0)
    adx = float(item.get("adx", 20.0) or 20.0)
    cmf = float(item.get("cmf", 0.0) or 0.0)
    score = float(item.get("confidence_score", item.get("ranking_score", item.get("score", 0))) or 0)
    decision = item.get("decision", "WAIT")
    reason = item.get("reason", "")
    badge = item.get("badge", "")

    # Rotasyon Puanı (Asya Açılışı İçin):
    # Kriter 1: Aşırı şişmemiş (%18+ pompalanmamış, tepe alımı riski olmayan)
    # Kriter 2: Hacim uyanışı (Vol >= 1.2x)
    # Kriter 3: RSI dinlenmiş (35 - 65 arası)
    # Kriter 4: Dip dönüşü veya VCP pusu
    if chg > 18.0:
        continue # Aşırı geç kalınmış patlama (FOMO tuzağı)
    if chg < -8.0 and xr_val < 1.1:
        continue # Düşen bıçak serbest düşüş
    
    rot_score = 0.0
    # Hacim katkısı
    if vol >= 2.0: rot_score += min(30.0, vol * 5.0)
    elif vol >= 1.2: rot_score += 15.0
    # XR / Taker Alıcı katkısı
    if xr_val >= 1.10: rot_score += min(25.0, (xr_val - 1.0) * 100.0)
    # CMF Kurumsal Para Akışı
    if cmf > 0.05: rot_score += 15.0
    elif cmf > 0.0: rot_score += 8.0
    # RSI katkısı
    if 40.0 <= rsi <= 62.0: rot_score += 25.0
    elif 30.0 <= rsi < 40.0: rot_score += 20.0 # Oversold dip dönüşü
    # 24h Değişim (0 - 5% arası en ideal akümülasyon)
    if -1.5 <= chg <= 4.0: rot_score += 20.0
    elif 4.0 < chg <= 9.0: rot_score += 10.0

    is_missile = (vol >= 1.8 and xr_val >= 1.20 and rsi <= 68.0)
    
    # Dinamik Kar Hedefleri (%4 - %6.5 aralığı)
    tp1 = round(price * 1.04, 4) if price > 1 else round(price * 1.04, 6)
    tp2 = round(price * 1.065, 4) if price > 1 else round(price * 1.065, 6)
    sl = round(price * 0.975, 4) if price > 1 else round(price * 0.975, 6)

    candidates.append({
        "symbol": sym,
        "price": price,
        "change_pct": chg,
        "volume_ratio": vol,
        "xray_ratio": xr_val,
        "rsi": rsi,
        "adx": adx,
        "cmf": cmf,
        "score": score,
        "rot_score": round(rot_score, 1),
        "is_missile": is_missile,
        "reason": reason,
        "badge": badge,
        "tp1": tp1,
        "tp2": tp2,
        "sl": sl
    })

candidates.sort(key=lambda x: x["rot_score"], reverse=True)

print(f"{'VARLIK':<12} | {'FİYAT':<10} | {'24h DEĞ':<8} | {'HACİM':<6} | {'XR':<5} | {'RSI':<5} | {'CMF':<6} | {'PUAN':<5} | {'ROZET/DURUM'}")
print("-" * 88)
for c in candidates[:15]:
    tag = "🚀 FÜZE" if c["is_missile"] else (c["badge"] or "⚡ TAKİP")
    print(f"{c['symbol']:<12} | {c['price']:<10} | %{c['change_pct']:<7.2f} | {c['volume_ratio']:<4.1f}x | {c['xray_ratio']:<4.2f} | {c['rsi']:<4.1f} | {c['cmf']:<6.3f} | {c['rot_score']:<5.1f} | {tag}")

print("\n================================================================================")
print("🎯 ASYA ROTASYONU EN İYİ ADAYLAR (DETAYLI SEANS ANALİZİ)")
print("================================================================================")
for i, c in enumerate(candidates[:5], 1):
    print(f"\n[{i}] {c['symbol']}")
    print(f"  • Mevcut Fiyat: {c['price']} | 24s Değişim: %{c['change_pct']}")
    print(f"  • Hacim Katı: {c['volume_ratio']}x | X-Ray: {c['xray_ratio']} | CMF: {c['cmf']} | RSI: {c['rsi']}")
    print(f"  • Rotasyon Gücü: {c['rot_score']}/100 | Sinyal: {c['badge']} ({c['reason']})")
    print(f"  • Hedef 1 (%4 Kâr Al + %50 Sat): {c['tp1']}")
    print(f"  • Hedef 2 (%6.5 Koşma İzni / Trailing): {c['tp2']}")
    print(f"  • WickShield Stop (-%2.5 İğne Korumalı): {c['sl']}")
