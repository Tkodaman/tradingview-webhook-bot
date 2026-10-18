/*
 * VARLIK DANIŞMANI — "⚡ 1-Tıkla Canlı Pozisyon Aç" penceresine (newPosModal) bağlanır.
 * Sembol yazıldığında GET /api/analytics/asset-advice: varlığın kendi geçmişinden (menzil, günlük/haftalık balina iğneleri, 90 g taban oran)
 * hesaplanmış SL/TP alanlara otomatik yazılır (admin girmez; isterse "elle değiştir"), altında AL / BEKLE / ALMA notu, gerekçeler ve
 * seçilen sermayeyle olası kâr/zarar. Ölçülemeyen parça "veri yok" der. Emir yine mevcut "Pozisyonu Aç" düğmesi ve onayıyla gider;
 * hüküm ALMA/BEKLE ise gönderimden önce gerekçeler ayrıca sorulur.
 * Bağımsız dosya: dashboard.html'ye yalnız bir <script> satırı eklenir. Renkler Kâr Teşhisi paletiyle aynı (durum + ikon + etiket).
 */
(function () {
    'use strict';
    const API = '/api/analytics/asset-advice';
    const C = { card: '#0b1220', border: '#1f2a3d', text: '#e5e7eb', text2: '#a3adbd', muted: '#6b7685',
        good: '#0ca30c', warning: '#fab219', critical: '#d03b3b', neutral: '#6b7685', series: '#3987e5' };
    const VERD = {
        'AL': { icon: '✅', color: C.good, label: 'AL — ölçülmüş veri destekliyor' },
        'TEMKİNLİ AL': { icon: '🟡', color: C.series, label: 'TEMKİNLİ AL — taban oran pozitif, itirazlar var: yarım sermaye' },
        'BEKLE': { icon: '⚠️', color: C.warning, label: 'BEKLE — kanıt zayıf ya da koşullar karışık' },
        'ALMA': { icon: '⛔', color: C.critical, label: 'ALMA — güçlü olumsuz kanıt' },
        'VERİ YOK': { icon: '⏳', color: C.neutral, label: 'VERİ YOK — bot ölçemedi' },
    };
    const KIND = { pro: { icon: '▲', color: C.good }, con: { icon: '▼', color: C.critical }, info: { icon: '•', color: C.text2 } };
    let last = null, seq = 0, timer = null, manual = false;

    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const num = (v, d = 2) => (typeof v === 'number' && isFinite(v)) ? v.toFixed(d) : '—';
    const px = (v) => (typeof v === 'number' && isFinite(v)) ? Number(v.toPrecision(6)).toString() : '—';
    const $ = (id) => document.getElementById(id);

    function css() {
        if ($('aaStyle')) return;
        const st = document.createElement('style');
        st.id = 'aaStyle';
        st.textContent = `
#aaBox{margin-top:14px;background:${C.card};border:1px solid ${C.border};border-radius:10px;padding:10px 12px;color:${C.text};font-size:12.5px;line-height:1.45}
#aaBox .aa-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
#aaBox .aa-pill{display:inline-flex;align-items:center;gap:6px;font-weight:700;font-size:13px;padding:3px 10px;border-radius:999px;border:1px solid ${C.border}}
#aaBox .aa-pill b{display:inline-block;width:9px;height:9px;border-radius:2px}
#aaBox .aa-sub{color:${C.text2};font-size:11.5px}
#aaBox .aa-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px 10px;margin:8px 0}
@media (max-width:640px){#aaBox .aa-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
#aaBox .aa-k{color:${C.text2};font-size:11px} #aaBox .aa-v{font-weight:600;font-family:'JetBrains Mono',monospace}
#aaBox ul{margin:6px 0 0;padding:0;list-style:none} #aaBox li{display:grid;grid-template-columns:14px 1fr;gap:4px;margin:3px 0}
#aaBox details summary{cursor:pointer;color:${C.text2};font-size:11.5px;margin-top:6px}
#aaBox .aa-warn{margin-top:8px;padding:6px 8px;border-left:3px solid ${C.warning};background:rgba(250,178,25,.06);color:${C.text}}
.aa-auto{font-size:10.5px;color:#93c5fd;margin-left:6px;cursor:pointer;text-decoration:underline dotted}
`;
        document.head.appendChild(st);
    }

    function mount() {
        const modal = $('newPosModal');
        if (!modal || $('aaBox')) return !!modal;
        css();
        const box = modal.querySelector('.modal-box');
        if (box) box.style.maxWidth = '760px';
        const body = modal.querySelector('.modal-body');
        const div = document.createElement('div');
        div.id = 'aaBox';
        div.innerHTML = '<div class="aa-sub">Sembol yazın: bot SL/TP\'yi varlığın kendi geçmişinden hesaplar.</div>';
        body.appendChild(div);
        ['newPosTp', 'newPosSl'].forEach((id) => {
            const lab = $(id) && $(id).parentElement.querySelector('label');
            if (lab && !lab.querySelector('.aa-auto')) {
                const a = document.createElement('span');
                a.className = 'aa-auto'; a.textContent = '🤖 bot hesaplar · elle değiştir';
                a.title = 'Alanı elle düzenlemeye aç (bot önerisi üzerine yazılmaz)';
                a.addEventListener('click', () => { manual = true; setReadonly(false); a.textContent = '✏️ elle'; });
                lab.appendChild(a);
            }
        });
        $('newPosSymbol').addEventListener('input', () => schedule(700));
        $('newPosCapital').addEventListener('input', () => schedule(500));
        return true;
    }

    function setReadonly(on) {
        ['newPosTp', 'newPosSl'].forEach((id) => { const el = $(id); if (el) { el.readOnly = on; el.style.opacity = on ? '0.85' : '1'; } });
    }

    function schedule(ms) { clearTimeout(timer); timer = setTimeout(refresh, ms); }

    async function refresh() {
        const sym = ($('newPosSymbol').value || '').trim().toUpperCase();
        const box = $('aaBox');
        if (!sym) { box.innerHTML = '<div class="aa-sub">Sembol yazın.</div>'; return; }
        const cap = parseFloat($('newPosCapital').value) || 0;
        const my = ++seq;
        box.innerHTML = `<div class="aa-sub">⏳ ${esc(sym)} için varlığın 90 günlük saatlik, günlük ve haftalık mumları ölçülüyor…</div>`;
        try {
            const r = await fetch(`${API}?symbol=${encodeURIComponent(sym)}&capital=${encodeURIComponent(cap)}`, { credentials: 'same-origin' });
            if (!r.ok) throw new Error('HTTP ' + r.status);
            const a = await r.json();
            if (my !== seq) return;                    // daha yeni bir istek var
            last = a;
            render(a);
        } catch (e) {
            if (my === seq) { last = null; box.innerHTML = `<div class="aa-sub">Danışman yanıt vermedi: ${esc(e.message)}. SL/TP elle girilmeli.</div>`; setReadonly(false); }
        }
    }

    function render(a) {
        const box = $('aaBox');
        if (!a.ok) {
            box.innerHTML = `<div class="aa-head"><span class="aa-pill"><b style="background:${C.neutral}"></b>⏳ VERİ YOK</span>
              <span class="aa-sub">${esc(a.symbol || '')}: ${esc(a.error)}</span></div><div class="aa-sub">Bot bu varlığı ölçemedi; SL/TP elle girilmeli.</div>`;
            setReadonly(false);
            return;
        }
        const lv = a.levels || {}, d = a.decision || {}, v = VERD[d.verdict] || VERD['VERİ YOK'];
        if (!manual && lv.tp_pct && lv.sl_pct) {
            $('newPosTp').value = lv.tp_pct; $('newPosSl').value = lv.sl_pct; setReadonly(true);
        }
        // Sermaye penceredeki gibi $ (Tahsis Sermaye $); fiyat seviyeleri sembolün kendi biriminde (TRY çifti Binance TR tahtasından)
        const br = a.base_rate || {}, bs = d.basis || {}, m = a.money, cur = '$';
        const pc = ({ TRY: ' ₺', USDT: ' USDT', USD: ' $' })[a.price_ccy] || '';
        const dw = a.daily_wick || {}, ww = a.weekly_wick || {}, t = a.today || {}, rs = a.range || {};
        const sign = (x) => (x > 0 ? '+' : '') + num(x);
        const reasons = (d.reasons || []).map((r) => { const k = KIND[r.k] || KIND.info; return `<li><span style="color:${k.color}">${k.icon}</span><span>${esc(r.t)}</span></li>`; }).join('');
        const age = a.age_s != null ? (a.age_s < 90 ? 'şimdi' : Math.round(a.age_s / 60) + ' dk önce') : '';
        box.innerHTML = `<div class="aa-head"><span class="aa-pill" style="border-color:${v.color}"><b style="background:${v.color}"></b>${v.icon} ${esc(d.verdict)}</span>
            <span class="aa-sub">${esc(v.label)} · ${esc(a.symbol)} · fiyat ${px(a.price)}${a.price != null ? pc : ''} (${esc(a.price_src)}) · hesap ${esc(age)}</span></div>
          <div class="aa-grid">
            <div><div class="aa-k">Önerilen SL</div><div class="aa-v" style="color:#f87171">%${num(lv.sl_pct)} → ${px(a.prices && a.prices.sl)}${a.prices ? pc : ''}</div></div>
            <div><div class="aa-k">Önerilen TP</div><div class="aa-v" style="color:#4ade80">%${num(lv.tp_pct)} → ${px(a.prices && a.prices.tp)}${a.prices ? pc : ''}</div></div>
            <div><div class="aa-k">Ödül/risk · başabaş isabet</div><div class="aa-v">${num(lv.rr)} · %${num((lv.breakeven_p || 0) * 100, 0)}</div></div>
            <div><div class="aa-k">Taban oran (${esc(d.basis_label || '—')})</div><div class="aa-v">${bs && bs.n ? 'TP önce %' + bs.tp_pct + ' · n=' + bs.n : '—'}</div></div>
            <div><div class="aa-k">Beklenen net / işlem</div><div class="aa-v">${bs && bs.n ? sign(bs.net_mean) + '% (t=' + (bs.t ?? '—') + ')' : '—'}</div></div>
            <div><div class="aa-k">Olası kâr (TP)</div><div class="aa-v" style="color:#4ade80">${m ? cur + num(m.win) : '—'}</div></div>
            <div><div class="aa-k">Olası zarar (SL)</div><div class="aa-v" style="color:#f87171">${m ? cur + num(m.loss) : '—'}</div></div>
            <div><div class="aa-k">Beklenen (taban orana göre)</div><div class="aa-v">${m && m.expected != null ? cur + num(m.expected) : '—'}</div></div>
          </div>
          ${a.comment && a.comment.summary ? `<div style="margin:8px 0;padding:8px 10px;border-left:3px solid ${v.color};background:rgba(255,255,255,0.04);border-radius:4px;font-size:12.5px;line-height:1.55;color:${C.text}">
            <b>🧭 Bot yorumu</b><div style="margin-top:3px">${esc(a.comment.summary)}</div>
            ${(a.comment.unlock || []).length ? `<div style="margin-top:5px;color:${C.text2}"><b>Hükmü ne değiştirir:</b> ${(a.comment.unlock || []).map((u) => '• ' + esc(u)).join(' &nbsp; ')}</div>` : ''}</div>` : ''}
          <ul>${reasons}</ul>
          ${d.verdict === 'ALMA' || d.verdict === 'BEKLE' ? `<div class="aa-warn">⚠️ Not: Bu hüküm öngörü değil; varlığın kendi geçmişi, balina iğneleri, botun canlı görüşü ve arena sonuçlarından çıkar. ${d.verdict === 'ALMA' ? 'Güçlü olumsuz kanıt var; alınırsa sermaye küçültülmeli.' : 'Koşullar karışık; acele edilmemeli.'} Kâr/zarar maliyet (%${num(lv.cost)}) dahildir.</div>` : ''}
          <details><summary>Nasıl hesaplandı? (menzil, balina iğneleri, kaynak)</summary>
            <div class="aa-sub" style="margin-top:4px">${(lv.steps || []).map(esc).join('<br>')}</div>
            <div class="aa-sub" style="margin-top:4px">ADR14 %${num(rs.adr)} · 6 sa MAE p80 %${num(rs.mae6_p80)} ·
              Günlük alt fitil p50/p80/p90 %${num(dw.low_p50)}/%${num(dw.low_p80)}/%${num(dw.low_p90)} (son 7 günde ${dw.recent_whales ?? '—'} balina iğnesi; en derin %${num(dw.low_max)}) ·
              Haftalık alt fitil p80 %${num(ww.low_p80)} · Bugün açılıştan %${num(t.chg_pct)}</div>
            <div class="aa-sub" style="margin-top:4px">Taban oran: 90 günde 6 saatte bir giriş varsayılıp 24 sa izlendi (aynı mumda ikisi = stop). Tüm dönem
              ${br.all && br.all.n ? `n=${br.all.n}, TP önce %${br.all.tp_pct}, SL önce %${br.all.sl_pct}, net %${sign(br.all.net_mean)}` : '—'};
              şimdiki rejim ${br.regime && br.regime.n ? `n=${br.regime.n}, net %${sign(br.regime.net_mean)}` : '—'}. Kaynak: ${esc(a.source)}.</div>
          </details>`;
    }

    function wrap() {
        if (typeof window.openNewPositionModal !== 'function' || window.openNewPositionModal.__aa) return false;
        const origOpen = window.openNewPositionModal;
        window.openNewPositionModal = function () { const r = origOpen.apply(this, arguments); manual = false; if (mount()) refresh(); return r; };
        window.openNewPositionModal.__aa = true;
        const origSubmit = window.submitOpenPosition;
        if (typeof origSubmit === 'function') {
            window.submitOpenPosition = function () {
                const sym = ($('newPosSymbol').value || '').trim().toUpperCase();
                const d = last && last.ok && last.symbol === sym ? last.decision : null;
                if (d && d.verdict === 'ALMA') {      // yalnız sert olumsuz kanıtta onay sorulur; BEKLE/TEMKİNLİ bloklamaz (pencerede gerekçe zaten görünüyor)
                    const why = (d.reasons || []).filter((r) => r.k === 'con').map((r) => '• ' + r.t).join('\n');
                    if (!window.confirm(`🤖 Bot hükmü: ${d.verdict} (${sym})\n\n${why}\n\nYine de devam etmek istiyor musunuz?`)) return;
                }
                return origSubmit.apply(this, arguments);
            };
        }
        return true;
    }

    function init() { if (!wrap()) setTimeout(init, 800); else mount(); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
