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
        good: '#0ca30c', warning: '#fab219', serious: '#ec835a', critical: '#d03b3b', neutral: '#6b7685',
        // iki kategorili saçılımlar (kazanan/kaybeden, veto değil/veto): kategorik slot 1-2 (koyu), --pairs all doğrulandı (CVD ΔE 26.8)
        cat1: '#3987e5', cat2: '#d95926', vetoShade: 'rgba(230,103,103,0.10)', ref: 'rgba(163,173,189,0.55)',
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
        'MAE/MFE dağılımına göre sorun giriş zamanlamasında mı, çıkış kuralında mı? Yüzdelerle ve n ile açıkla.',
        'Olasılık alanında başabaşın üstünde kaç aday var, veto doğru mu çalışıyor?',
        'Onay bekleyen kararları önem sırasına koy; her biri için gerekçe ve risk söyle. Gerçek parayı etkileyenleri ayrıca belirt.',
        'Ölçek ve giriş kolları ne söylüyor? Hangi kol umut veriyor, hangisi elendi, dış örnek ve gün sayısı yeterli mi? n ve t ile açıkla.',
        'Fırsat hattında alıma en yakın varlıklar hangileri, her birinde tek eksik ne ve hangi sayı değişirse hazır olur? Sayılarla söyle.',
        'Yol radarı ve laboratuvarı ne diyor? ≥%4 yükselişten önce hangi öncüller testte de tuttu, radar kontrolden iyi mi? n, t ve gün ile söyle.',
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
.pi-scatter{position:relative;height:300px}
.pi-stat{display:grid;grid-template-columns:1fr auto;gap:4px 12px;font-size:12.5px;color:${C.text2};align-content:start}
.pi-stat b{color:${C.text};font-weight:600;text-align:right}
.pi-dec{display:grid;grid-template-columns:1fr auto;gap:6px 12px;padding:8px 0;border-top:1px solid ${C.border}}
.pi-dec:first-child{border-top:none}
.pi-dec .t{font-size:13px;color:${C.text};font-weight:600} .pi-dec .w{font-size:12px;color:${C.text2};margin-top:2px;line-height:1.45}
.pi-dec .acts{display:flex;gap:6px;align-items:flex-start;flex-wrap:wrap;justify-content:flex-end}
.pi-dec .acts button{background:#1e293b;color:${C.text};border:1px solid #334155;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer}
.pi-dec .acts button:hover{border-color:${C.series}}
.pi-money{font-size:11px;color:${C.text};border:1px solid ${C.critical};border-radius:4px;padding:0 5px;margin-left:6px}
.pi-card{padding:8px 0;border-top:1px solid ${C.border}} .pi-card:first-child{border-top:none}
.pi-track{position:relative;height:34px;margin:22px 8px 18px}
.pi-track .line{position:absolute;left:0;right:0;top:15px;height:4px;background:#1f2a3d;border-radius:2px}
.pi-track .mk{position:absolute;top:6px;width:2px;height:22px;transform:translateX(-1px)}
.pi-track .mk span{position:absolute;white-space:nowrap;font-size:11px;color:${C.text2};transform:translateX(-50%);left:1px}
.pi-track .mk.up span{top:-16px} .pi-track .mk.dn span{top:24px}
.pi-track .now{position:absolute;top:9px;width:14px;height:14px;border-radius:50%;transform:translateX(-7px);border:2px solid ${C.surface}}
#piBalloon{position:fixed;right:14px;bottom:70px;z-index:1000000;min-width:22px;height:22px;padding:0 6px;border-radius:11px;
  background:${C.critical};color:#fff;font:700 12px/22px system-ui,sans-serif;text-align:center;cursor:pointer;display:none;
  box-shadow:0 0 0 2px ${C.surface}}
#piBalloonTip{position:fixed;right:84px;bottom:66px;z-index:1000000;max-width:360px;background:${C.card};color:${C.text};
  border:1px solid ${C.border};border-radius:8px;padding:8px 10px;font-size:12px;display:none;line-height:1.45}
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
    <section class="pi-sec"><div class="pi-sechead"><h3>🧭 Fırsat hattı — alıma ne kadar yakın, ne eksik? (DYL ile aynı kaynak)</h3>
      <button class="pi-ask" type="button" data-q="9">🤖 Co-Pilot'a sor</button></div>
      <div id="piPipeline"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>🗳️ Onay bekleyen kararlar — onay yalnız kaydedilir, otomatik uygulanmaz</h3>
      <button class="pi-ask" type="button" data-q="7">🤖 Co-Pilot'a sor</button></div>
      <div id="piDecisions"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Gerçek Binance TR pozisyonları</h3></div>
      <div id="piReal"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Kâr şelalesi — brüt getiri, maliyet, net</h3>
      <button class="pi-ask" type="button" data-q="1">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row3" id="piWaterfall"></div><div class="pi-note" id="piCostSrc"></div><div id="piWfTable"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Karar hunisi — adaylar hangi aşamada eleniyor?</h3>
      <button class="pi-ask" type="button" data-q="2">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row2" id="piFunnel"></div><div id="piFnTable"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Giriş/çıkış teşhisi (MAE/MFE) — hedefe yaklaşıyor mu, önce ters mi gidiyor?</h3>
      <button class="pi-ask" type="button" data-q="5">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row2"><div class="pi-scatter"><canvas id="piMaeCanvas" aria-label="MAE/MFE saçılımı"></canvas></div><div id="piMaeStats"></div></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>📐 Ölçek &amp; giriş kolları — arena seçimleri gerçek 5 dk mumlarla yeniden oynatıldı</h3>
      <button class="pi-ask" type="button" data-q="8">🤖 Co-Pilot'a sor</button></div>
      <div id="piArms"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>🚀 Yol (≥%4) Ar-Ge — yükselişten ÖNCE ne görünüyor? Laboratuvar (zamanda ayrık) + radar (ileriye dönük kâğıt)</h3>
      <button class="pi-ask" type="button" data-q="9">🤖 Co-Pilot'a sor</button></div>
      <div id="piRunway"></div></section>
    <section class="pi-sec"><div class="pi-sechead"><h3>Olasılık alanı — P(TP önce) ile başabaş için gereken olasılık</h3>
      <button class="pi-ask" type="button" data-q="6">🤖 Co-Pilot'a sor</button></div>
      <div class="pi-row2"><div class="pi-scatter"><canvas id="piPfCanvas" aria-label="Olasılık alanı saçılımı"></canvas></div><div id="piPfStats"></div></div></section>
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
            balloon(last);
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

    // ── Onay bekleyen kararlar ──
    const DEC_STATUS = {
        'BEKLİYOR': { icon: '⏳', color: C.warning }, 'ERTELENDİ': { icon: '⏸️', color: C.neutral },
        'ONAYLANDI': { icon: '✅', color: C.good }, 'REDDEDİLDİ': { icon: '⛔', color: C.critical },
        'UYGULANDI': { icon: '🛠️', color: C.good },
    };

    async function decide(id, action) {
        let note = '';
        if (action === 'approve' || action === 'reject') {
            note = window.prompt((action === 'approve' ? 'Onay notu (isteğe bağlı)' : 'Ret gerekçesi (isteğe bağlı)') +
                ' — buraya ŞİFRE YAZMAYIN, not kayda ve düşünce akışına düşer:', '') ?? null;
            if (note === null) return;                     // vazgeçti
        }
        try {
            const r = await fetch(`/api/analytics/decisions/${encodeURIComponent(id)}`, {
                method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action, note: note || '' }),
            });
            if (!r.ok) throw new Error('HTTP ' + r.status);
            load();
        } catch (e) { window.alert('Karar kaydedilemedi: ' + e.message); }
    }

    function renderDecisions(items) {
        const el = document.getElementById('piDecisions');
        if (!items.length) { el.innerHTML = '<div class="pi-note">Bekleyen karar yok.</div>'; return; }
        const order = { 'BEKLİYOR': 0, 'ERTELENDİ': 1, 'ONAYLANDI': 2, 'UYGULANDI': 3, 'REDDEDİLDİ': 4 };
        el.innerHTML = items.slice().sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9)).map((it) => {
            const st = DEC_STATUS[it.status] || DEC_STATUS['BEKLİYOR'];
            const h = (it.history || []).slice(-1)[0];
            const last = h ? ` · son işlem ${new Date(h.ts * 1000).toLocaleString('tr-TR')}${h.note ? ': ' + esc(h.note) : ''}` : '';
            const open = it.status === 'BEKLİYOR' || it.status === 'ERTELENDİ';
            return `<div class="pi-dec"><div><div class="t">${esc(it.title)}${it.real_money ? '<span class="pi-money">GERÇEK PARA</span>' : ''}</div>
                <div class="w">${esc(it.why)}<br>Risk: ${esc(it.risk)}</div>
                <div class="w"><span class="pi-badge"><b style="background:${st.color}"></b>${st.icon} ${esc(it.status)}</span>${last}</div>
                ${it.applied ? `<div class="w">🛠️ Yapılan: ${esc(it.applied.what)}</div>` : ''}</div>
              <div class="acts"><button type="button" data-a="why" data-id="${esc(it.id)}">🤖 Gerekçe</button>${open
                ? `<button type="button" data-a="approve" data-id="${esc(it.id)}">✅ Onayla</button><button type="button" data-a="reject" data-id="${esc(it.id)}">⛔ Reddet</button><button type="button" data-a="defer" data-id="${esc(it.id)}">⏸️ Ertele</button>`
                : `<button type="button" data-a="reopen" data-id="${esc(it.id)}">↩︎ Yeniden aç</button>`}</div></div>`;
        }).join('');
        el.querySelectorAll('button[data-a]').forEach((b) => b.addEventListener('click', () => {
            const it = items.find((x) => x.id === b.dataset.id);
            if (b.dataset.a === 'why') {
                ask(`Onay bekleyen karar: "${it.title}". Gerekçe: ${it.why} Risk: ${it.risk}. Bunu onaylamalı mıyım? Kanıta dayalı, artı/eksi ve önerini kısa söyle.` +
                    (it.real_money ? ' Bu karar GERÇEK PARAYI etkiler; buna göre temkinli değerlendir.' : ''));
            } else decide(it.id, b.dataset.a);
        }));
    }

    // ── Gerçek TR pozisyon kartı: aralık çubuğu (yedek stop, stop, giriş, anlık fiyat, hedef) ──
    function renderReal(cards) {
        const el = document.getElementById('piReal');
        if (!cards.length) { el.innerHTML = '<div class="pi-note">Açık gerçek pozisyon yok.</div>'; return; }
        const f = (v) => (typeof v === 'number' && isFinite(v)) ? Number(v.toPrecision(6)).toString() : '—';
        el.innerHTML = cards.map((c) => {
            const vals = [c.backup_stop, c.sl, c.entry, c.price, c.tp].filter((v) => typeof v === 'number' && v > 0);
            const lo = Math.min(...vals) * 0.997, hi = Math.max(...vals) * 1.003;
            const at = (v) => `${((v - lo) / (hi - lo) * 100).toFixed(2)}%`;
            const mk = (v, col, lab, cls) => (typeof v === 'number' && v > 0)
                ? `<div class="mk ${cls}" style="left:${at(v)};background:${col}"><span>${lab} ${c.currency}${f(v)}</span></div>` : '';
            const nowCol = c.price != null && c.price >= c.entry ? C.pos : C.neg;
            const ts = !c.time_stop_applies ? 'zaman stopu uygulanmaz (kâr kilidi / iz sürücü)'
                : (c.time_stop_due ? '⏳ zaman stopu tetiklendi' : (c.time_stop_left_h != null ? `zaman stopuna ${c.time_stop_left_h} sa` : 'zaman stopu ölçülemedi'));
            return `<div class="pi-card"><div class="pi-sechead"><b>${esc(c.symbol)}</b>
                <span class="pi-sub">fiyat ${c.currency}${f(c.price)} · ${pct(c.pnl_pct)} · ${c.age_h != null ? c.age_h + ' sa açık' : 'yaş ölçülemedi'} · ${ts}</span></div>
              <div class="pi-track" role="img" aria-label="${esc(c.symbol)} aralık: yedek stop ${f(c.backup_stop)}, stop ${f(c.sl)}, giriş ${f(c.entry)}, fiyat ${f(c.price)}, hedef ${f(c.tp)}">
                <div class="line"></div>
                ${mk(c.backup_stop, C.critical, '🛡️ borsa stopu', 'dn')}${mk(c.sl, C.serious, '■ stop', 'up')}
                ${mk(c.entry, C.text2, 'giriş', 'dn')}${mk(c.tp, C.good, '● hedef', 'up')}
                ${c.price ? `<div class="now" style="left:${at(c.price)};background:${nowCol}" title="anlık ${f(c.price)}"></div>` : ''}
              </div></div>`;
        }).join('');
    }

    // Referans çizgileri (stop=1, hedef=1, köşegen, veto gölgesi) — veri işaretlerinin ALTINDA çizilir
    const refLines = {
        id: 'piRef',
        beforeDatasetsDraw(chart, _a, o) {
            const { ctx, chartArea: a, scales: { x, y } } = chart;
            ctx.save();
            if (o.diagonal) {                              // olasılık alanı: köşegenin altı = beklenen değer negatif (veto bölgesi)
                ctx.fillStyle = C.vetoShade;
                ctx.beginPath(); ctx.moveTo(x.getPixelForValue(0), y.getPixelForValue(0));
                ctx.lineTo(x.getPixelForValue(1), y.getPixelForValue(1)); ctx.lineTo(x.getPixelForValue(1), y.getPixelForValue(0)); ctx.closePath(); ctx.fill();
                ctx.strokeStyle = C.ref; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
                ctx.beginPath(); ctx.moveTo(x.getPixelForValue(0), y.getPixelForValue(0)); ctx.lineTo(x.getPixelForValue(1), y.getPixelForValue(1)); ctx.stroke();
                ctx.setLineDash([]); ctx.fillStyle = C.text2; ctx.font = '11px system-ui, sans-serif';
                ctx.fillText('başabaş çizgisi', x.getPixelForValue(0.62) + 4, y.getPixelForValue(0.62) - 6);
                ctx.fillText('veto bölgesi (beklenen değer < 0)', x.getPixelForValue(0.55), y.getPixelForValue(0.08));
            }
            (o.vlines || []).forEach(([v, lab]) => {
                const px = x.getPixelForValue(v);
                ctx.strokeStyle = C.ref; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
                ctx.setLineDash([]); ctx.fillStyle = C.text2; ctx.font = '11px system-ui, sans-serif'; ctx.fillText(lab, px + 4, a.top + 12);
            });
            (o.hlines || []).forEach(([v, lab]) => {
                const py = y.getPixelForValue(v);
                ctx.strokeStyle = C.ref; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(a.left, py); ctx.lineTo(a.right, py); ctx.stroke();
                ctx.setLineDash([]); ctx.fillStyle = C.text2; ctx.font = '11px system-ui, sans-serif'; ctx.fillText(lab, a.right - ctx.measureText(lab).width - 4, py - 4);
            });
            ctx.restore();
        },
    };

    const dot = (color) => ({ backgroundColor: color, borderColor: C.card, borderWidth: 1.5, pointRadius: 4, pointHoverRadius: 6, pointHitRadius: 8 });

    function maeChart(m) {
        const st = document.getElementById('piMaeStats'), cv = document.getElementById('piMaeCanvas');
        if (!m || !m.n) { st.innerHTML = '<div class="pi-empty">Veri yok</div>'; cv.parentElement.style.display = 'none'; return; }
        cv.parentElement.style.display = '';
        const win = m.points.filter((p) => p.win), loss = m.points.filter((p) => !p.win);
        charts.push(new Chart(cv, {
            type: 'scatter',
            data: { datasets: [
                { label: `Kazanan (${win.length})`, data: win, ...dot(C.cat1) },
                { label: `Kaybeden (${loss.length})`, data: loss, ...dot(C.cat2) },
            ] },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                plugins: {
                    legend: { labels: { color: C.text2, usePointStyle: true, boxWidth: 8 } },
                    piRef: { vlines: [[1, 'stop seviyesi']], hlines: [[1, 'hedef'], [0.25, 'hedefin çeyreği']] },
                    tooltip: { callbacks: { label: (ctx) => {
                        const p = ctx.raw;
                        return [`${p.sym || ''} ${p.out || ''}`, `en kötü an (MAE) %${p.mae} → stopun %${Math.round(p.x * 100)}'i`,
                                `en iyi an (MFE) %${p.mfe} → hedefin %${Math.round(p.y * 100)}'i`, `net ${pct(p.net)}`];
                    } } },
                },
                scales: {
                    x: { min: 0, max: 1.6, title: { display: true, text: 'Stop yönünde gidilen yol (|MAE| / stop mesafesi)', color: C.text2 },
                         grid: { color: C.grid }, ticks: { color: C.muted, callback: (v) => Math.round(v * 100) + '%' } },
                    y: { min: 0, max: 1.6, title: { display: true, text: 'Hedefe gidilen yol (MFE / hedef mesafesi)', color: C.text2 },
                         grid: { color: C.grid }, ticks: { color: C.muted, callback: (v) => Math.round(v * 100) + '%' } },
                },
            },
            plugins: [refLines],
        }));
        st.innerHTML = `<div class="pi-stat">
          <span>İşlem sayısı (gölge arena)</span><b>${m.n}</b>
          <span>Hedefin çeyreğine bile varmayan</span><b>%${m.never_close_pct}</b>
          <span>Önce stop yönüne yarı yol gidip hedefe gitmeyen</span><b>%${m.adverse_first_pct}</b>
          <span>Hedefin yarısına varan</span><b>%${m.reached_half_pct}</b>
          <span>Yarı yola varıp yine kaybeden (çıkış sorunu)</span><b>%${m.gave_back_pct}</b>
          <span>Medyan MFE / MAE</span><b>%${m.median_mfe_pct} / %${m.median_mae_pct}</b></div>
          <div class="pi-note">Noktalar hedef ve stop mesafesine oranlanmıştır; 100% çizgisi stop/hedef seviyesidir. Sol altta yoğunlaşma = hareket yok; sağda = önce ters;
          üstte ama turuncu = hedefe yaklaşıp kaybetti (çıkış kuralı). Ölçek %160'ta kesilir.</div>`;
    }

    function pfChart(pf) {
        const st = document.getElementById('piPfStats'), cv = document.getElementById('piPfCanvas');
        if (!pf || !pf.n) { st.innerHTML = '<div class="pi-empty">Canlı adaylarda olasılık alanı verisi yok</div>'; cv.parentElement.style.display = 'none'; return; }
        cv.parentElement.style.display = '';
        const ok = pf.points.filter((p) => !p.veto), vt = pf.points.filter((p) => p.veto);
        charts.push(new Chart(cv, {
            type: 'scatter',
            data: { datasets: [
                { label: `Veto değil (${ok.length})`, data: ok, ...dot(C.cat1) },
                { label: `Veto (${vt.length})`, data: vt, ...dot(C.cat2), pointStyle: 'rectRot' },
            ] },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                plugins: {
                    legend: { labels: { color: C.text2, usePointStyle: true, boxWidth: 8 } },
                    piRef: { diagonal: true },
                    tooltip: { callbacks: { label: (ctx) => {
                        const p = ctx.raw;
                        return [`${p.sym} (${p.market})${p.podium ? ' · podyumda' : ''}`, `P(TP önce) %${Math.round(p.y * 100)}`,
                                `başabaş için gereken %${Math.round(p.x * 100)}`, `örnek sayısı n=${p.n ?? '?'}`];
                    } } },
                },
                scales: {
                    x: { min: 0, max: 1, title: { display: true, text: 'Başabaş için gereken olasılık', color: C.text2 },
                         grid: { color: C.grid }, ticks: { color: C.muted, callback: (v) => Math.round(v * 100) + '%' } },
                    y: { min: 0, max: 1, title: { display: true, text: 'Ölçülen P(TP önce)', color: C.text2 },
                         grid: { color: C.grid }, ticks: { color: C.muted, callback: (v) => Math.round(v * 100) + '%' } },
                },
            },
            plugins: [refLines],
        }));
        st.innerHTML = `<div class="pi-stat">
          <span>Ölçülen aday</span><b>${pf.n}</b>
          <span>Başabaşın üstünde (beklenen değer > 0)</span><b>${pf.above_breakeven}</b>
          <span>Veto edilen</span><b>${pf.vetoed}</b></div>
          <div class="pi-note">Köşegenin üstü: varlığın kendi rejiminde hedefe stoptan önce ulaşma olasılığı, maliyet dahil başabaş için gerekenden yüksek.
          Gölgeli alan veto bölgesidir. Veto yalnız AŞAĞI rejimde zorlanır (ileriye yürüyen testte orada ayırıyordu).</div>`;
    }

    // ── Ölçek & giriş kolları: tablo (hüküm = durum paleti + ikon + etiket; renk tek başına anlam taşımaz) ──
    const ARM_V = { 'POZİTİF': 'pozitif', 'NEGATİF': 'negatif', 'belirsiz': 'belirsiz', 'kanıt yok': 'kanıt yok' };
    function renderArms(rep) {
        const el = document.getElementById('piArms');
        if (!rep || !(rep.arms || []).length) { el.innerHTML = '<div class="pi-note">Rapor henüz yok (6 saatte bir yenilenir; ilk koşu kurulumdan sonra).</div>'; return; }
        const vb = (st) => {
            if (!st || !st.n) return '<span class="pi-sub">—</span>';
            const v = VERDICT[ARM_V[st.verdict] || 'kanıt yok'];
            return `${pct(st.net_mean)} <span class="pi-sub">n=${st.n}, t=${st.t ?? '—'}</span> <span class="pi-badge"><b style="background:${v.color}"></b>${v.icon} ${v.label}</span>`;
        };
        const rg = (r) => r && r.n ? `${pct(r.net_mean)} <span class="pi-sub">n=${r.n}</span>` : '<span class="pi-sub">—</span>';
        const act = rep.actual_arena || {};
        const fwd = rep.forward_from ? new Date(rep.forward_from * 1000).toLocaleString('tr-TR') : '—';
        el.innerHTML = `<div class="pi-note">${rep.n_picks} kripto seçimi · gerçek arena sonucu ${act.n ? pct(act.net_mean) + ' (n=' + act.n + ', t=' + act.t + ')' : '—'} ·
            maliyet %${rep.cost} · dış örnek başlangıcı ${esc(fwd)} · ${esc(rep.rule)}. Aynı saatteki seçimler birbirine bağlıdır; kabul için dış örnek en az 3 farklı gün ister.</div>
          <table class="pi-tbl"><tr><th>Kol</th><th>Tümü (net ort)</th><th>Hedef / stop / süre doldu</th><th>BTC yukarı</th><th>BTC aşağı</th><th>Dış örnek</th><th>Gün</th><th>Hüküm</th></tr>` +
            rep.arms.map((a) => `<tr><td><b style="color:${C.text}">${esc(a.id)}</b> ${esc(a.label)}${a.skipped ? ` <span class="pi-sub">(${a.skipped} girişsiz/süzgeçte)</span>` : ''}</td>
              <td>${vb(a.all)}</td><td>${a.all && a.all.n ? `%${a.outcomes_pct.TP} / %${a.outcomes_pct.SL} / %${a.outcomes_pct.TO}` : '—'}</td>
              <td>${rg(a.by_regime && a.by_regime['YUKARI'])}</td><td>${rg(a.by_regime && a.by_regime['AŞAĞI'])}</td>
              <td>${vb(a.forward)}</td><td>${a.days ?? '—'}${a.forward_days ? ' / dış ' + a.forward_days : ''}</td><td>${esc(a.candidate)}</td></tr>`).join('') + '</table>';
    }

    // ── Fırsat hattı: aşama = durum paleti + ikon + etiket; eksik koşul metinle (renk tek başına anlam taşımaz) ──
    const STAGE = {
        'GİRİŞE HAZIR': { icon: '✅', color: C.good }, 'RAMAK KALA': { icon: '⏳', color: C.warning },
        'OLGUNLAŞIYOR': { icon: '🌱', color: C.series }, 'İZLEMEDE': { icon: '👁️', color: C.neutral },
    };
    function renderPipeline(p) {
        const el = document.getElementById('piPipeline');
        if (!p || !p.ts || !(p.items || []).length) { el.innerHTML = '<div class="pi-note">Canlı matris yok ya da bayat (hat yalnız açık piyasada ve ölçülmüş veriyle çalışır).</div>'; return; }
        const c = p.counts || {};
        const age = Math.round(Date.now() / 1000 - p.ts);
        const rows = p.items.filter((a) => a.stage !== 'İZLEMEDE').slice(0, 12);
        el.innerHTML = `<div class="pi-note">Hazır ${c['GİRİŞE HAZIR'] || 0} · ramak kala ${c['RAMAK KALA'] || 0} · olgunlaşan ${c['OLGUNLAŞIYOR'] || 0} · izlemede ${c['İZLEMEDE'] || 0}
            · ${age < 90 ? 'şimdi' : Math.round(age / 60) + ' dk önce'} · yol hedefi ≥%${p.min_runway}. Gerçek TR alımı kanıt kapısıyla kapalı; "hazır" kâğıt girişidir.</div>` +
            (rows.length ? `<table class="pi-tbl"><tr><th>Varlık</th><th>Aşama</th><th>Yakınlık</th><th>Yol</th><th>Eksik</th></tr>` + rows.map((a) => {
                const s = STAGE[a.stage] || STAGE['İZLEMEDE'];
                return `<tr><td><b style="color:${C.text}">${esc(a.symbol)}</b>${a.radar_score != null ? ' <span class="pi-sub">radar</span>' : ''}</td>
                  <td><span class="pi-badge"><b style="background:${s.color}"></b>${s.icon} ${esc(a.stage)}</span></td>
                  <td>%${a.proximity ?? '—'}</td><td>${a.runway != null ? '%' + a.runway : '<span class="pi-sub">ölçülemedi</span>'}</td>
                  <td>${esc((a.missing || []).join('; ')) || '—'}</td></tr>`;
            }).join('') + '</table>' : '<div class="pi-note">Alıma yakın (ramak kala / olgunlaşan) varlık yok.</div>');
    }

    // ── Yol (≥%4) Ar-Ge ──
    function renderRunway(rw) {
        const el = document.getElementById('piRunway');
        if (!rw) { el.innerHTML = '<div class="pi-note">Rapor yok.</div>'; return; }
        const L = rw.lab || {}, r = rw.radar || {}, k = rw.control || {};
        const hp = (x) => (typeof x === 'number') ? '%' + (x * 100).toFixed(1) : '—';
        const st = (o) => o && o.n ? `isabet ${hp(o.hit)} · net ${pct(o.net_mean)} · n=${o.n} · t=${o.t ?? '—'}${o.days ? ' · ' + o.days + ' gün' : ''}` : '—';
        let lab = '<div class="pi-note">Laboratuvar henüz koşmadı (günde bir; ilk koşu kurulumdan birkaç dakika sonra).</div>';
        if (L.ok) {
            const rg = L.by_regime || {};
            const feats = (L.features || []).map((f) => `<tr><td>${esc(f.label)}</td><td>${f.best_bucket + 1}/${(f.keys || []).length}</td>
                <td>×${f.best_train_lift ?? '—'}</td><td>×${f.best_test_lift ?? '—'}</td><td>${f.consistent ? '✅ tutuyor' : '— tutmuyor'}</td></tr>`).join('');
            const pr = L.top_profile || {};
            lab = `<div class="pi-stat">
                <span>Kural</span><b>${esc(L.rule || '')}</b>
                <span>Evren / dönem / örnek</span><b>${L.symbols} varlık · ${L.days} gün · ${L.n} örnek (test ${L.n_test})</b>
                <span>Test tabanı (tüm örnekler)</span><b>${st(L.test_all)}</b>
                <span>Test, puanın en üst %10'u</span><b>${st(L.test_top)}</b>
                <span>Üst %10 — BTC yukarı / aşağı</span><b>${st((rg['YUKARI'] || {}).top)} / ${st((rg['AŞAĞI'] || {}).top)}</b>
                <span>Başabaş isabet (kaba)</span><b>${hp(L.breakeven_hit)}</b>
                <span>Üst %10'un tipik profili</span><b>24 sa getiri %${pr.ret24h ?? '—'} · zirveden %${pr.off_hi24 ?? '—'} aşağıda · hacim ×${pr.vol_ratio ?? '—'} · sıkışma ${pr.squeeze ?? '—'}</b>
                <span>Hüküm</span><b>${esc(L.verdict || '—')}</b>
                <span>Yön öncülleri kapsamı</span><b>${(() => { const c = L.coverage_fut_window || {}; const pc = (x) => (typeof x === 'number') ? '%' + Math.round(x * 100) : '—';
                    return `son 29 g: fonlama ${pc(c.fund)} · açık pozisyon ${pc(c.oi24)} · long/short ${pc(c.lsr)} · duyuru (olumlu/olumsuz örnek) ${(L.coverage || {}).cat_pos ?? 0}/${(L.coverage || {}).cat_neg ?? 0} · ${L.events ?? 0} duyuru`; })()}</b></div>
              ${(L.variants || []).length ? `<table class="pi-tbl"><tr><th>Etiket (hedef / stop, 24 sa)</th><th>Pencere</th><th>Test tabanı</th><th>Puan üst %10</th><th>Başabaş isabet</th><th>Hüküm</th></tr>` +
                L.variants.map((v) => `<tr><td>+%${esc(String(v.level).replace('/', ' / −%'))}${v.level === L.level && v.window === L.window ? ' <span class="pi-sub">(radar)</span>' : ''}</td><td>${esc(v.window || '')}</td><td>${st(v.test_all)}</td><td>${st(v.test_top)}</td><td>${hp(v.breakeven_hit)}</td><td>${esc(v.verdict)}</td></tr>`).join('') + '</table>' : ''}
              <details><summary>Öncül özellikler — en iyi dilimin kaldıracı (eğitim → test)</summary><table class="pi-tbl"><tr><th>Özellik</th><th>Dilim</th><th>Eğitim</th><th>Test</th><th>Tutarlılık</th></tr>${feats}</table></details>`;
        }
        const cands = (rw.candidates || []).map((c) => `<tr><td>${esc(c.sym)}</td><td>${c.score}</td><td>${pct(c.f && c.f.ret24h)}</td><td>${pct(c.f && c.f.off_hi24, false)}</td><td>×${c.f ? Number(c.f.vol_ratio).toFixed(2) : '—'}</td><td>${esc(c.f && c.f.regime)}</td></tr>`).join('');
        el.innerHTML = lab + `<div class="pi-stat" style="margin-top:10px">
            <span>Radar (en iyi 5/saat)</span><b>${st(r)}</b>
            <span>Rastgele kontrol (5/saat)</span><b>${st(k)}</b>
            <span>Sonuç bekleyen kayıt</span><b>${rw.pending ?? 0}</b>
            <span>Tasfiye kuralı (kâğıt, sabit eşik: zirveden ≥%3 aşağı, prim ve açık pozisyon düşüyor)</span><b>${st(rw.rule)}${rw.rule && rw.rule.verdict ? ' · ' + esc(rw.rule.verdict) : ''}</b>
            <span>Radar hükmü</span><b>${esc(rw.verdict || '—')}</b></div>
          <div class="pi-note">Radar bir öneri değil, ölçüm: her saat modelin en iyi adaylarını ve aynı saatten rastgele varlıkları kâğıda yazar, 24 sa sonra gerçek mumla sonuçlar.
            Kâğıda bağlama için n≥30, |t|≥2, en az 3 gün ve kontrolden iyi olmak gerekir.</div>
          ${cands ? `<details><summary>Son taramanın ilk 10 adayı (puan sırası)</summary><table class="pi-tbl"><tr><th>Varlık</th><th>Puan</th><th>24 sa</th><th>Zirveden</th><th>Hacim</th><th>Rejim</th></tr>${cands}</table></details>` : ''}`;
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

        renderDecisions(s.decisions || []);
        renderReal(s.real_positions || []);
        renderArms(s.scale_arms);
        renderPipeline(s.pipeline);
        renderRunway(s.runway);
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

        maeChart(s.mae_mfe);
        pfChart(s.pfield);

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

    // ── Proaktif Co-Pilot balonu: uyarı (düşünce sesi WARNING / bayat veri kaynağı) varsa Co-Pilot simgesinde sayı; tıklayınca açıklatır ──
    const SEEN_KEY = 'piSeenWarnings', SEEN_TTL_MS = 12 * 3600 * 1000;
    const norm = (t) => String(t).replace(/[-+]?\d+([.,]\d+)?/g, '#');          // rakamlar her dakika değişir: aynı tür uyarı bir kez
    const hash = (t) => { let h = 0; for (const ch of t) h = (h * 31 + ch.charCodeAt(0)) | 0; return String(h); };
    function seenMap() {
        try {
            const m = JSON.parse(localStorage.getItem(SEEN_KEY) || '{}'), now = Date.now();
            Object.keys(m).forEach((k) => { if (now - m[k] > SEEN_TTL_MS) delete m[k]; });
            return m;
        } catch (_) { return {}; }
    }
    function warningsOf(s) {
        const w = (s.thoughts || []).filter((t) => t.level === 'WARNING').map((t) => ({ key: hash(t.category + '|' + norm(t.message)), title: t.category, text: t.message }));
        ((s.feed_health || {}).bad || []).forEach((b) => w.push({ key: hash('feed|' + b), title: '🩺 Veri akışı', text: `${b} kaynağı bayat; bu kaynaktan yeni sinyal üretilmiyor.` }));
        return w;
    }
    let pending = [];
    function balloon(s) {
        const decOpen = (s.decisions || []).filter((d) => d.status === 'BEKLİYOR').length;
        const btn = document.getElementById('piButton');
        if (btn) btn.textContent = '💰 Kâr Teşhisi' + (decOpen ? ` · 🗳️ ${decOpen}` : '');
        const seen = seenMap();
        pending = warningsOf(s).filter((w) => !seen[w.key]);
        let b = document.getElementById('piBalloon'), tip = document.getElementById('piBalloonTip');
        if (!b) {
            b = document.createElement('div'); b.id = 'piBalloon'; b.setAttribute('role', 'button'); b.tabIndex = 0;
            tip = document.createElement('div'); tip.id = 'piBalloonTip';
            document.body.appendChild(b); document.body.appendChild(tip);
            const show = () => { if (pending.length) { tip.innerHTML = pending.slice(0, 3).map((w) => `<div><b>${esc(w.title)}</b> ${esc(w.text)}</div>`).join('<hr style="border:0;border-top:1px solid #1f2a3d;margin:6px 0">') + '<div class="pi-sub" style="margin-top:6px">Tıklayınca Co-Pilot açıklar.</div>'; tip.style.display = 'block'; } };
            const hide = () => { tip.style.display = 'none'; };
            b.addEventListener('mouseenter', show); b.addEventListener('mouseleave', hide); b.addEventListener('focus', show); b.addEventListener('blur', hide);
            const go = () => {
                if (!pending.length) return;
                const m = seenMap(), w = pending[0];
                pending.forEach((x) => { m[x.key] = Date.now(); });
                try { localStorage.setItem(SEEN_KEY, JSON.stringify(m)); } catch (_) {}
                hide(); b.style.display = 'none';
                ask(`Botun iç sesi şu uyarıyı verdi: "${w.title}: ${w.text}"` + (pending.length > 1 ? ` (ayrıca ${pending.length - 1} uyarı daha var: ${pending.slice(1).map((x) => x.title).join(', ')})` : '') +
                    ' Bu ne anlama geliyor, kâra etkisi ne ve ne yapmalıyız? Kanıta dayalı, n ile, kısa açıkla.');
                pending = [];
            };
            b.addEventListener('click', go); b.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
        }
        b.textContent = String(pending.length);
        b.title = pending.length ? `${pending.length} yeni uyarı` : '';
        b.setAttribute('aria-label', `${pending.length} yeni uyarı, Co-Pilot'a açıklat`);
        b.style.display = pending.length ? 'block' : 'none';
    }
    async function poll() {
        try {
            const r = await fetch(API, { credentials: 'same-origin' });
            if (r.ok) balloon(await r.json());
        } catch (_) {}
    }

    function init() { build(); setTimeout(poll, 15000); setInterval(poll, 60000); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
    window.openProfitInsights = open;
})();
