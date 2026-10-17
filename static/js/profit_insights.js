/*
 * KÂR TEŞHİSİ PANELİ — "neden kâr etmiyoruz?" sorusunu ölçülmüş veriyle gösterir ve Co-Pilot ile konuşturur.
 * Veri: GET /api/analytics/profit-insights (services/engine/profit_insights.py). Co-Pilot bağlamı ve iç düşünce sesi AYNI sayıları kullanır.
 * Bağımsız dosya: dashboard.html'ye yalnız bir <script> satırı eklenir (başka oturumların düzenlemeleriyle çakışmasın).
 * Renk: işaret (kâr/zarar) ıraksak mavi↔kırmızı çifti; huni tek seri (tek renk); hükümler durum paleti + ikon + etiket (renk tek başına anlam taşımaz).
 * Palet koyu zemine (#111827) karşı doğrulandı (dataviz validate_palette: CVD ΔE 19.2, kontrast >= 3:1).
 */
(function () {
    'use strict';
    const API = '/api/analytics/profit-insights';
    const C = {
        surface: '#111827', card: '#0b1220', border: '#1f2a3d',
        text: '#e5e7eb', text2: '#a3adbd', muted: '#6b7685',
        pos: '#3987e5', neg: '#e66767', series: '#3987e5', grid: 'rgba(148,163,184,0.12)',
        good: '#0ca30c', warning: '#fab219', critical: '#d03b3b', neutral: '#6b7685',
    };
    const VERDICT = {
        'pozitif': { icon: '✅', color: C.good, label: 'pozitif' },
        'negatif': { icon: '⛔', color: C.critical, label: 'negatif' },
        'belirsiz': { icon: '⚠️', color: C.warning, label: 'belirsiz' },
        'kanıt yok': { icon: '⏳', color: C.neutral, label: 'kanıt yok' },
    };
    const FEED = {
        'OK': { icon: '●', color: C.good, label: 'sağlıklı' },
        'BAYAT': { icon: '▲', color: C.critical, label: 'bayat' },
        'VERI_YOK': { icon: '▲', color: C.critical, label: 'veri yok' },
        'BEKLEMEDE': { icon: '○', color: C.neutral, label: 'beklemede' },
        'ISINMA': { icon: '◌', color: C.neutral, label: 'ısınıyor' },
    };
    const QUICK = [
        'Neden kâr etmiyoruz? Önce kâr şelalesi ve karar hunisiyle, n değerleriyle açıkla.',
        'Kayıplarımız brüt seçimden mi, maliyetten mi geliyor? Sayılarla ayır.',
        'Karar hunisinde en çok hangi aşama eliyor ve bu eleme doğru mu?',
        'Hangi hipotez kanıtlandı, hangisi için kaç işlem daha gerekiyor?',
        'Maliyeti düşürmek için ne yapabiliriz? Ölçülen ile varsayılanı ayır.',
    ];
    let charts = [], timer = null, last = null;

    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pct = (v, sign = true) => (typeof v === 'number' && isFinite(v)) ? `${sign && v > 0 ? '+' : ''}${v.toFixed(2)}%` : '—';

    function css() {
        if (document.getElementById('piStyle')) return;
        const st = document.createElement('style');
        st.id = 'piStyle';
        st.textContent = `
#piButton{position:fixed;right:26px;bottom:92px;z-index:999990;height:44px;padding:0 14px;border-radius:22px;border:1px solid ${C.border};
  background:${C.card};color:${C.text};font:600 13px/44px inherit;cursor:pointer;box-shadow:0 4px 16px rgba(0,0,0,.45)}
#piButton:hover{border-color:${C.series}}
#piModal{position:fixed;inset:0;z-index:999980;display:none;background:rgba(2,6,23,.72);overflow:auto}
#piModal.open{display:block}
#piPanel{max-width:1180px;margin:28px auto;background:${C.surface};border:1px solid ${C.border};border-radius:12px;color:${C.text};padding:18px 20px 24px}
#piPanel h2{margin:0;font-size:18px} #piPanel h3{margin:0 0 6px;font-size:14px;color:${C.text}}
.pi-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.pi-sub{color:${C.text2};font-size:12px}
.pi-x{margin-left:auto;background:none;border:1px solid ${C.border};color:${C.text2};border-radius:8px;padding:4px 10px;cursor:pointer}
.pi-chips{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 12px}
.pi-chip{border:1px solid ${C.border};border-radius:999px;padding:3px 10px;font-size:12px;color:${C.text};background:${C.card};cursor:pointer}
.pi-chip:hover{border-color:${C.series}}
.pi-feed{font-size:12px;color:${C.text2};display:flex;gap:10px;flex-wrap:wrap}
.pi-grid{display:grid;gap:14px}
.pi-sec{background:${C.card};border:1px solid ${C.border};border-radius:10px;padding:12px 14px}
.pi-row3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.pi-row2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media (max-width:900px){.pi-row3,.pi-row2{grid-template-columns:1fr}}
.pi-mini h4{margin:0;font-size:12.5px;color:${C.text}} .pi-mini .pi-sub{margin:2px 0 6px}
.pi-canvas{position:relative;height:190px}
.pi-funnel{position:relative;height:250px}
.pi-empty{color:${C.muted};font-size:12px;padding:30px 0;text-align:center}
.pi-ask{margin-left:auto;background:#1e293b;color:#93c5fd;border:1px solid #334155;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer}
.pi-sechead{display:flex;align-items:center;gap:8px;margin-bottom:6px}
.pi-note{font-size:12px;color:${C.text2};margin-top:6px;line-height:1.45}
.pi-ev{display:grid;grid-template-columns:190px 1fr 190px 170px;gap:8px;align-items:center;font-size:12.5px;padding:5px 0;border-top:1px solid ${C.border}}
.pi-ev:first-of-type{border-top:none}
.pi-bar{height:8px;background:#1f2a3d;border-radius:4px;overflow:hidden}
.pi-bar>i{display:block;height:100%;background:${C.series};border-radius:4px}
.pi-badge{display:inline-flex;gap:4px;align-items:center;font-size:12px;color:${C.text}}
.pi-badge b{display:inline-block;width:8px;height:8px;border-radius:2px}
.pi-tbl{width:100%;border-collapse:collapse;font-size:12px;margin-top:6px}
.pi-tbl th,.pi-tbl td{border-top:1px solid ${C.border};padding:4px 6px;text-align:left;color:${C.text2}}
.pi-tbl th{color:${C.text}} details summary{cursor:pointer;color:${C.text2};font-size:12px;margin-top:8px}
`;
        document.head.appendChild(st);
    }

    function ask(q) {
        const win = document.getElementById('copilotWindow');
        if (win && win.style.display !== 'flex' && typeof window.toggleCopilot === 'function') window.toggleCopilot();
        if (typeof window.sendQuickPrompt === 'function') window.sendQuickPrompt(q);
    }

    function build() {
        css();
        if (document.getElementById('piButton')) return;
        const btn = document.createElement('button');
        btn.id = 'piButton'; btn.type = 'button'; btn.textContent = '💰 Kâr Teşhisi';
        btn.title = 'Neden kâr etmiyoruz? Kâr şelalesi, karar hunisi, kanıt sayacı';
        btn.addEventListener('click', open);
        const modal = document.createElement('div');
        modal.id = 'piModal';
        modal.innerHTML = `<div id="piPanel" role="dialog" aria-modal="true" aria-labelledby="piTitle">
  <div class="pi-head"><h2 id="piTitle">💰 Kâr Teşhisi</h2><span class="pi-sub" id="piStamp"></span>
    <button class="pi-x" type="button" id="piClose" aria-label="Kapat">Kapat ✕</button></div>
  <div class="pi-feed" id="piFeed"></div>
  <div class="pi-chips" id="piQuick"></div>
  <div class="pi-grid">
    <section class="pi-sec"><div class="pi-sechead"><h3>Kâr şelalesi — brüt getiri, maliyet, net</h3>
      <button class="pi-ask" type="button" data-q="1">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row3" id="piWaterfall"></div><div class="pi-note" id="piCostSrc"></div><div id="piWfTable"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Karar hunisi — adaylar hangi aşamada eleniyor?</h3>
      <button class="pi-ask" type="button" data-q="2">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row2" id="piFunnel"></div><div id="piFnTable"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Kanıt sayacı — hüküm için n ≥ 30 ve |t| ≥ 2</h3>
      <button class="pi-ask" type="button" data-q="3">🤖 Co-Pilot'a sor</button></div>
      <div id="piEvidence"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Maliyet bekçisi — hedefi maliyetin 3 katından küçük adaylar</h3>
      <button class="pi-ask" type="button" data-q="4">🤖 Co-Pilot'a sor</button></div>
      <div id="piGuard"></div></section>
  </div></div>`;
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.body.appendChild(btn);
        document.body.appendChild(modal);
        document.getElementById('piClose').addEventListener('click', close);
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.classList.contains('open')) close(); });
        const quick = document.getElementById('piQuick');
        QUICK.forEach((q) => {
            const b = document.createElement('button');
            b.type = 'button'; b.className = 'pi-chip'; b.textContent = '💬 ' + q.split('?')[0].split('.')[0] + '?';
            b.title = q; b.addEventListener('click', () => ask(q));
            quick.appendChild(b);
        });
        modal.querySelectorAll('.pi-ask').forEach((b) => b.addEventListener('click', () => ask(QUICK[Number(b.dataset.q)])));
    }

    function open() {
        document.getElementById('piModal').classList.add('open');
        load();
        clearInterval(timer);
        timer = setInterval(load, 60000);
    }

    function close() {
        document.getElementById('piModal').classList.remove('open');
        clearInterval(timer); timer = null;
    }

    async function load() {
        try {
            const r = await fetch(API, { credentials: 'same-origin' });
            if (!r.ok) throw new Error('HTTP ' + r.status);
            last = await r.json();
            render(last);
        } catch (e) {
            document.getElementById('piStamp').textContent = 'Veri alınamadı: ' + e.message;
        }
    }

    function destroyCharts() { charts.forEach((c) => { try { c.destroy(); } catch (_) {} }); charts = []; }

    // Değer etiketi: metin rengiyle (seri rengiyle değil), çubuğun ucunda
    const valueLabels = {
        id: 'piValueLabels',
        afterDatasetsDraw(chart, _a, opts) {
            const { ctx } = chart;
            ctx.save();
            ctx.fillStyle = C.text; ctx.font = '600 11px system-ui, sans-serif';
            chart.getDatasetMeta(0).data.forEach((bar, i) => {
                const lab = (opts.labels || [])[i];
                if (!lab) return;
                const horiz = chart.options.indexAxis === 'y';
                if (horiz) { ctx.textAlign = 'left'; ctx.textBaseline = 'middle'; ctx.fillText(lab, Math.max(bar.x, bar.base) + 6, bar.y); }
                else { ctx.textAlign = 'center'; ctx.textBaseline = 'bottom'; ctx.fillText(lab, bar.x, Math.min(bar.y, bar.base) - 4); }
            });
            ctx.restore();
        },
    };

    function waterfall(el, title, w) {
        const box = document.createElement('div');
        box.className = 'pi-mini';
        if (!w || !w.n) {
            box.innerHTML = `<h4>${esc(title)}</h4><div class="pi-empty">Veri yok</div>`;
            el.appendChild(box); return;
        }
        const v = VERDICT[w.verdict] || VERDICT['kanıt yok'];
        box.innerHTML = `<h4>${esc(title)}</h4><div class="pi-sub">n=${w.n} · net kazanan %${w.net_win_pct} (brütte %${w.gross_win_pct}) ·
          <span class="pi-badge"><b style="background:${v.color}"></b>${v.icon} ${v.label}${w.t_net != null ? ` (t=${w.t_net})` : ''}</span></div>
          <div class="pi-canvas"><canvas aria-label="${esc(title)} kâr şelalesi"></canvas></div>
          <div class="pi-note">${w.eaten_by_cost} işlem brütte kârlıyken maliyetle zarara döndü.</div>`;
        el.appendChild(box);
        const g = w.gross_avg_pct, c = w.cost_avg_pct, n = w.net_avg_pct;
        const data = [[0, g], [g, g - c], [0, n]];
        const colors = [g >= 0 ? C.pos : C.neg, C.neg, n >= 0 ? C.pos : C.neg];
        charts.push(new Chart(box.querySelector('canvas'), {
            type: 'bar',
            data: { labels: ['Brüt', 'Maliyet', 'Net'], datasets: [{ data, backgroundColor: colors, borderRadius: 4, borderSkipped: false, maxBarThickness: 46 }] },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                layout: { padding: { top: 18 } },
                plugins: {
                    legend: { display: false },
                    piValueLabels: { labels: [pct(g), '−' + c.toFixed(2) + '%', pct(n)] },
                    tooltip: { callbacks: { label: (ctx) => ['Brüt ortalama getiri ' + pct(g), 'Gidiş-dönüş maliyet ortalaması −' + c.toFixed(2) + '%', 'Net ortalama ' + pct(n)][ctx.dataIndex] } },
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color: C.text2 } },
                    y: { grid: { color: C.grid }, ticks: { color: C.muted, maxTicksLimit: 6, callback: (v) => (Math.round(Number(v) * 100) / 100) + '%' } },
                },
            },
            plugins: [valueLabels],
        }));
    }

    function funnel(el, f) {
        const box = document.createElement('div');
        box.className = 'pi-mini';
        const st = f.stages || [];
        const worst = st.slice(1).reduce((a, s) => (Object.values(s.drops || {}).reduce((x, y) => x + y, 0) > Object.values((a || {}).drops || {}).reduce((x, y) => x + y, 0) ? s : a), null);
        const top = worst ? Object.entries(worst.drops || {}).slice(0, 3).map(([k, v]) => `${esc(k)} ${v}`).join(', ') : '';
        box.innerHTML = `<h4>${esc(f.market)}</h4><div class="pi-sub">${worst && top ? `En çok eleyen: <b style="color:${C.text}">${esc(worst.stage)}</b> — ${top}` : 'Eleme yok'}</div>
          <div class="pi-funnel"><canvas aria-label="${esc(f.market)} karar hunisi"></canvas></div>`;
        el.appendChild(box);
        charts.push(new Chart(box.querySelector('canvas'), {
            type: 'bar',
            data: { labels: st.map((s) => s.stage), datasets: [{ data: st.map((s) => s.n), backgroundColor: C.series, borderRadius: 4, borderSkipped: false, maxBarThickness: 22 }] },
            options: {
                indexAxis: 'y', responsive: true, maintainAspectRatio: false, animation: false,
                layout: { padding: { right: 34 } },
                plugins: {
                    legend: { display: false },
                    piValueLabels: { labels: st.map((s) => String(s.n)) },
                    tooltip: { callbacks: {
                        label: (ctx) => `${st[ctx.dataIndex].n} aday kaldı`,
                        afterLabel: (ctx) => {
                            const d = Object.entries(st[ctx.dataIndex].drops || {});
                            return d.length ? ['Bu aşamada elenen:'].concat(d.slice(0, 5).map(([k, v]) => `  ${k}: ${v}`)) : [];
                        },
                    } },
                },
                scales: {
                    x: { grid: { color: C.grid }, ticks: { color: C.muted, precision: 0 }, beginAtZero: true },
                    y: { grid: { display: false }, ticks: { color: C.text2 } },
                },
            },
            plugins: [valueLabels],
        }));
    }

    function render(s) {
        destroyCharts();
        const ts = s.ts ? new Date(s.ts * 1000).toLocaleTimeString('tr-TR') : '';
        document.getElementById('piStamp').textContent = `${ts} · ${s.evidence_rule || ''}${s.matrix_fresh ? '' : ' · canlı matris bayat'}`;
        const fh = s.feed_health;
        document.getElementById('piFeed').innerHTML = 'Veri akışı: ' + (fh && fh.states ? Object.entries(fh.states).map(([k, v]) => {
            const f = FEED[v] || FEED.ISINMA;
            return `<span><span style="color:${f.color}">${f.icon}</span> ${esc(k)} ${f.label}</span>`;
        }).join('') : '<span>bilinmiyor</span>');

        const wf = document.getElementById('piWaterfall'); wf.innerHTML = '';
        if (typeof window.Chart !== 'function') { wf.innerHTML = '<div class="pi-empty">Grafik kütüphanesi yüklenemedi</div>'; return; }
        waterfall(wf, 'Gölge arena (son 100)', s.waterfall_arena);
        waterfall(wf, 'Gerçek Binance TR (son 50)', s.waterfall_real);
        waterfall(wf, 'Kâğıt (son 50)', s.waterfall_paper);
        document.getElementById('piCostSrc').textContent = 'Maliyet kaynağı: ' + ((s.cost_source || {}).kind || 'bilinmiyor') +
            '. Para birimleri karışmasın diye her işlem yüzde getirisiyle sayılır.';
        const rows = [['Gölge arena', s.waterfall_arena], ['Gerçek TR', s.waterfall_real], ['Kâğıt', s.waterfall_paper]];
        document.getElementById('piWfTable').innerHTML = `<details><summary>Tablo görünümü</summary><table class="pi-tbl"><tr><th>Kaynak</th><th>n</th><th>Brüt</th><th>Maliyet</th><th>Net</th><th>Net kazanan</th><th>Maliyetin yediği</th><th>Hüküm</th></tr>` +
            rows.map(([k, w]) => w && w.n ? `<tr><td>${k}</td><td>${w.n}</td><td>${pct(w.gross_avg_pct)}</td><td>−${w.cost_avg_pct.toFixed(2)}%</td><td>${pct(w.net_avg_pct)}</td><td>%${w.net_win_pct}</td><td>${w.eaten_by_cost}</td><td>${esc(w.verdict)}</td></tr>` : `<tr><td>${k}</td><td colspan="7">veri yok</td></tr>`).join('') + '</table></details>';

        const fn = document.getElementById('piFunnel'); fn.innerHTML = '';
        if (!(s.funnel || []).length) fn.innerHTML = '<div class="pi-empty">Canlı matris bayat ya da yok</div>';
        (s.funnel || []).forEach((f) => funnel(fn, f));
        document.getElementById('piFnTable').innerHTML = (s.funnel || []).length ? `<details><summary>Tablo görünümü</summary><table class="pi-tbl"><tr><th>Piyasa</th><th>Aşama</th><th>Kalan</th><th>Elenme nedenleri</th></tr>` +
            s.funnel.map((f) => f.stages.map((st) => `<tr><td>${esc(f.market)}</td><td>${esc(st.stage)}</td><td>${st.n}</td><td>${Object.entries(st.drops || {}).map(([k, v]) => esc(k) + ' ' + v).join(', ') || '—'}</td></tr>`).join('')).join('') + '</table></details>' : '';

        document.getElementById('piEvidence').innerHTML = (s.evidence || []).map((e) => {
            const v = VERDICT[e.verdict] || VERDICT['kanıt yok'];
            return `<div class="pi-ev"><span>${esc(e.label)}</span>
              <span class="pi-bar" role="img" aria-label="${e.n} / ${e.need}"><i style="width:${Math.min(100, e.progress_pct)}%"></i></span>
              <span>n=${e.n}/${e.need} · net ${pct(e.net_avg_pct)}</span>
              <span class="pi-badge"><b style="background:${v.color}"></b>${v.icon} ${v.label}${e.t != null ? ` (t=${e.t})` : ''}</span></div>`;
        }).join('') || '<div class="pi-empty">Veri yok</div>';

        const g = s.cost_guard || [];
        document.getElementById('piGuard').innerHTML = g.length
            ? `<table class="pi-tbl"><tr><th>Sembol</th><th>Piyasa</th><th>Hedef</th><th>Maliyet</th><th>Hedef / maliyet</th><th>Hedef vurulursa net</th></tr>` +
              g.map((c) => `<tr><td>${esc(c.symbol)}</td><td>${esc(c.market)}</td><td>%${c.tp_pct}</td><td>%${c.cost_pct}</td><td>${c.ratio}×</td><td>${pct(c.net_if_tp_pct)}</td></tr>`).join('') + '</table>'
            : `<div class="pi-note">Şu an uyarı yok: podyumdaki ya da girişe hazır adayların planlı hedefleri maliyetin en az 3 katı (ya da aday yok).</div>`;
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', build); else build();
    window.openProfitInsights = open;
})();
