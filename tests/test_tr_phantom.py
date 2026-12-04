"""TR hayalet sahiplenme: az önce satılan varlık yeniden sahiplenilmez; borsada olmayan sahiplenilmiş kayıt hayalet sayılır (python tests/test_tr_phantom.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"
from services.market_feed.live_stream import recent_close_blocks_adoption as blk, is_phantom_tr_record as ph, closed_guard_active as cg

n = 0
def ok(name, cond):
    global n
    assert cond, "FAIL: " + name
    n += 1
    print("  ✓", name)

T = 1_000_000.0
ok("7 sn önce satıldı -> yeniden sahiplenme ENGEL (XRP_TRY olayı)", blk(T + 7, T) is True)
ok("9 dk 59 sn -> hâlâ engel", blk(T + 599, T) is True)
ok("10 dk sonra serbest (kullanıcı gerçekten yeniden aldıysa sahiplenilir)", blk(T + 601, T) is False)
ok("hiç satılmamış varlık engellenmez", blk(T, 0.0) is False)

ok("XRP olayı: yerel 163,3365, borsada 0,0365, kayıt 3 dk eski -> hayalet", ph(163.3365, 0.0365, 180, True) is True)
ok("borsada yeterli miktar var -> hayalet DEĞİL", ph(163.3365, 163.3365, 600, True) is False)
ok("API hatası (bakiyeler boş, account_ok=False) -> asla hayalet sayılmaz", ph(163.3365, 0.0, 600, False) is False)
ok("kayıt yeni (30 sn) -> beklenir", ph(163.3365, 0.0, 30, True) is False)
ok("kısmi satış (borsada %50) -> hayalet DEĞİL", ph(100, 50, 600, True) is False)
ok("yerel miktar 0 -> hayalet sayılmaz (bölme/anlamsız durum)", ph(0, 0, 600, True) is False)

# DYDX_TRY: 25 Eki 13:48 CLOSED_SL_BORSA, borsada 27 Eki'de 1.221 adet -> süresiz engel yönetimsiz bırakıyordu
H = 3600.0
ok("kapanış 2 saat önce -> yeniden sahiplenme ENGEL (stop döngüsü korunur)", cg(T, T - 2 * H) is True)
ok("kapanış 44 saat önce (DYDX olayı) -> engel YOK, bakiye yönetime alınır", cg(T, T - 44 * H) is False)
ok("kapanış zamanı bilinmiyor (0) -> engel YOK (kanıtsız yönetimsiz bırakılmaz)", cg(T, 0.0) is False)
ok("tam 24 saat sınırı -> engel YOK", cg(T, T - 24 * H) is False)
print(f"\n{n} test geçti")
