/*
 * BİLGİ MERKEZİ — admin'in "bu ne, neden böyle, şu an ne durumda?" penceresi.
 * Veri: GET /api/analytics/knowledge (services/engine/knowledge_hub.py): canlı özet, önemli ayarlar (canlı değer + config açıklaması),
 * kavramlar (modüllerin KENDİ açıklama metinleri; kod değişince metin de değişir). Her kavramın yanında "Co-Pilot'a sor".
 * Bağımsız dosya: dashboard.html'ye yalnız bir <script> satırı eklenir. Renkler Kâr Teşhisi paletiyle aynı.
 */
(function () {
    'use strict';
    const API = '/api/analytics/knowledge';
    const C = { surface: '#111827', card: '#0b1220', border: '#1f2a3d', text: '#e5e7eb', text2: '#a3adbd', muted: '#6b7685',
        series: '#3987e5', good: '#0ca30c', warning: '#fab219', critical: '#d03b3b', neutral: '#6b7685' };
    const QUICK = [
        'Botun şu anki durumunu özetle: işlem modu, piyasa rejimi, veri akışı, açık gerçek pozisyon, bekleyen kararlar. Sayılarla.',
        'Bot neden kâr etmiyor? Kâr teşhisi ve ölçek kollarına dayanarak en önemli 3 nedeni n ve t ile söyle.',
        'Gerçek para tarafında (Binance TR) hangi korumalar açık? Bütçe, stop, yedek stop, zaman stopu, maker emir.',
        'Bugün admin olarak hangi kararı vermem gerekiyor? Önem sırasıyla ve gerekçesiyle.',
    ];
    let data = null, tab = 'live';
    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pct = (v) => (typeof v === 'number' && isFinite(v)) ? `${v > 0 ? '+' : ''}${v.toFixed(2)}%` : '—';
    const $ = (id) => document.getElementById(id);

    function css() {
        if ($('khStyle')) return;
        const st = document.createElement('style');
        st.id = 'khStyle';
        st.textContent = `
#khButton{position:fixed;right:26px;bottom:144px;z-index:999990;height:44px;padding:0 14px;border-radius:22px;border:1px solid ${C.border};
  background:${C.card};color:${C.text};font:600 13px/44px inherit;cursor:pointer;box-shadow:0 4px 16px rgba(0,0,0,.45)}
#khButton:hover{border-color:${C.series}}
#khModal{position:fixed;inset:0;z-index:999980;display:none;background:rgba(2,6,23,.72);overflow:auto}
#khModal.open{display:block}
#khPanel{max-width:1100px;margin:28px auto;background:${C.surface};border:1px solid ${C.border};border-radius:12px;color:${C.text};padding:18px 20px 24px}
#khPanel h2{margin:0;font-size:18px}
.kh-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px}
.kh-sub{color:${C.text2};font-size:12px}
.kh-x{margin-left:auto;background:none;border:1px solid ${C.border};color:${C.text2};border-radius:8px;padding:4px 10px;cursor:pointer}
.kh-tabs{display:flex;gap:6px;margin:4px 0 12px;flex-wrap:wrap}
.kh-tab{border:1px solid ${C.border};background:${C.card};color:${C.text2};border-radius:8px;padding:5px 12px;font-size:12.5px;cursor:pointer}
.kh-tab.on{color:${C.text};border-color:${C.series}}
.kh-search{flex:1;min-width:220px;background:${C.card};border:1px solid ${C.border};color:${C.text};border-radius:8px;padding:6px 10px;font-size:12.5px}
.kh-sec{background:${C.card};border:1px solid ${C.border};border-radius:10px;padding:12px 14px;margin-bottom:12px}
.kh-sec h3{margin:0 0 6px;font-size:14px}
.kh-kv{display:grid;grid-template-columns:220px 1fr;gap:4px 12px;font-size:12.5px;color:${C.text2}}
.kh-kv b{color:${C.text};font-weight:600}
.kh-tbl{width:100%;border-collapse:collapse;font-size:12px}
.kh-tbl th,.kh-tbl td{border-top:1px solid ${C.border};padding:5px 6px;text-align:left;color:${C.text2};vertical-align:top}
.kh-tbl th{color:${C.text}} .kh-tbl td.v{color:${C.text};font-family:'JetBrains Mono',monospace;white-space:nowrap}
.kh-card{border-top:1px solid ${C.border};padding:8px 0} .kh-card:first-child{border-top:none}
.kh-card summary{cursor:pointer;font-size:13px;color:${C.text};font-weight:600;display:flex;gap:8px;align-items:center}
.kh-card pre{white-space:pre-wrap;font:12px/1.5 'JetBrains Mono',monospace;color:${C.text2};margin:8px 0 0;background:#0a0f1a;border-radius:8px;padding:10px;border:1px solid ${C.border}}
.kh-tag{font-size:10.5px;color:${C.text2};border:1px solid ${C.border};border-radius:999px;padding:0 7px;font-weight:400}
.kh-ask{background:#1e293b;color:#93c5fd;border:1px solid #334155;border-radius:6px;padding:2px 8px;font-size:11px;cursor:pointer;margin-left:auto}
.kh-chip{border:1px solid ${C.border};border-radius:999px;padding:4px 10px;font-size:12px;color:${C.text};background:${C.card};cursor:pointer;margin:0 6px 6px 0}
.kh-chip:hover{border-color:${C.series}}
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
        if ($('khButton')) return;
        const btn = document.createElement('button');
        btn.id = 'khButton'; btn.type = 'button'; btn.textContent = '📚 Bilgi Merkezi';
        btn.title = 'Botun kavramları, canlı durumu, önemli ayarları; Co-Pilot ile konuş';
        btn.addEventListener('click', open);
        const modal = document.createElement('div');
        modal.id = 'khModal';
        modal.innerHTML = `<div id="khPanel" role="dialog" aria-modal="true" aria-labelledby="khTitle">
  <div class="kh-head"><h2 id="khTitle">📚 Bilgi Merkezi</h2><span class="kh-sub" id="khStamp"></span>
    <button class="kh-x" type="button" id="khClose" aria-label="Kapat">Kapat ✕</button></div>
  <div class="kh-tabs" id="khTabs">
    <button class="kh-tab" data-t="live" type="button">🟢 Canlı özet</button>
    <button class="kh-tab" data-t="concepts" type="button">🧠 Kavramlar</button>
    <button class="kh-tab" data-t="settings" type="button">⚙️ Ayarlar</button>
    <button class="kh-tab" data-t="ask" type="button">💬 Co-Pilot'a sor</button>
    <input class="kh-search" id="khSearch" type="search" placeholder="Ara: stop, maliyet, iğne, rejim, arena…" aria-label="Bilgi Merkezi'nde ara">
  </div>
  <div id="khBody"></div></div>`;
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.body.appendChild(btn);
        document.body.appendChild(modal);
        $('khClose').addEventListener('click', close);
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.classList.contains('open')) close(); });
        modal.querySelectorAll('.kh-tab').forEach((b) => b.addEventListener('click', () => { tab = b.dataset.t; render(); }));
        $('khSearch').addEventListener('input', () => { if ($('khSearch').value) tab = 'concepts'; render(); });
    }

    async function open() {
        $('khModal').classList.add('open');
        $('khBody').innerHTML = '<div class="kh-sub">Yükleniyor…</div>';
        try {
            const r = await fetch(API, { credentials: 'same-origin' });
            if (!r.ok) throw new Error('HTTP ' + r.status);
            data = await r.json();
            $('khStamp').textContent = new Date().toLocaleTimeString('tr-TR') + ' · kaynak: kodun kendi açıklamaları ve canlı ayarlar';
            render();
        } catch (e) { $('khBody').innerHTML = `<div class="kh-sub">Veri alınamadı: ${esc(e.message)}</div>`; }
    }

    function close() { $('khModal').classList.remove('open'); }

    function render() {
        document.querySelectorAll('#khTabs .kh-tab').forEach((b) => b.classList.toggle('on', b.dataset.t === tab));
        if (!data) return;
        const body = $('khBody');
        if (tab === 'live') body.innerHTML = live(data.live || {});
        else if (tab === 'settings') body.innerHTML = settings(data.settings || []);
        else if (tab === 'ask') body.innerHTML = `<div class="kh-sec"><h3>Hazır sorular</h3>${QUICK.map((q, i) => `<button class="kh-chip" data-qi="${i}" type="button">💬 ${esc(q)}</button>`).join('')}
            <div class="kh-sub">Co-Pilot bu sorulara kâr teşhisi, ölçek kolları ve bekleyen kararların canlı sayılarıyla cevap verir.</div></div>`;
        else body.innerHTML = concepts(data.concepts || []);
        body.querySelectorAll('[data-qi]').forEach((b) => b.addEventListener('click', () => ask(QUICK[Number(b.dataset.qi)])));
        body.querySelectorAll('[data-ask]').forEach((b) => b.addEventListener('click', () => {
            const c = (data.concepts || []).find((x) => x.id === b.dataset.ask);
            if (c) ask(`"${c.title}" (${c.source}) nedir, botta şu an nasıl çalışıyor ve kâra etkisi ne? Kısa, sayılarla ve kanıta dayalı anlat.`);
        }));
    }

    function live(L) {
        const rg = L.regime || {};
        const kv = [
            ['İşlem modu', L.trading_mode || '—'],
            ['BTC rejimi (7 g getiri)', rg.now ? `${rg.now} · atlas ${rg.symbols ?? '—'} varlık · ${rg.collapsed ?? 0} varlık 'yapmıyor' (veto ${rg.veto_enforced ? 'zorlamada' : 'gözlemde'})` : '—'],
            ['Veri akışı', L.feed || '—'],
            ['Gölge arena (son 100)', L.arena ? `brüt ${pct(L.arena.gross_avg_pct)} · maliyet −${(L.arena.cost_avg_pct || 0).toFixed(2)}% · net ${pct(L.arena.net_avg_pct)} (n=${L.arena.n}, ${L.arena.verdict})` : '—'],
            ['Maliyet kaynağı', L.cost_source || '—'],
            ['Açık gerçek TR pozisyonu', (L.real_positions || []).length ? L.real_positions.map((p) => `${p.symbol} ${pct(p.pnl_pct)}`).join(', ') : 'yok'],
        ];
        const arms = (L.arms || []).filter((a) => a.n);
        return `<div class="kh-sec"><h3>Şu an</h3><div class="kh-kv">${kv.map(([k, v]) => `<span>${esc(k)}</span><b>${esc(v)}</b>`).join('')}</div></div>
          <div class="kh-sec"><h3>Bekleyen kararlar</h3>${(L.decisions_open || []).length ? '<ul style="margin:0;padding-left:18px;font-size:12.5px">' +
            L.decisions_open.map((d) => `<li>${esc(d.title)} — ${esc(d.status)}${d.real_money ? ' · <b style="color:#fda4af">GERÇEK PARA</b>' : ''}</li>`).join('') + '</ul>' : '<div class="kh-sub">Bekleyen karar yok.</div>'}
            ${(L.decisions_applied || []).length ? '<div class="kh-sub" style="margin-top:6px">Uygulananlar: ' + L.decisions_applied.map((d) => esc(d.title)).join(' · ') + '</div>' : ''}</div>
          <div class="kh-sec"><h3>Ölçek & giriş kolları (arena yeniden oynatma)</h3>${arms.length ? `<table class="kh-tbl"><tr><th>Kol</th><th>n</th><th>Net ort.</th><th>t</th><th>Hüküm</th></tr>` +
            arms.map((a) => `<tr><td>${esc(a.id)} ${esc(a.label)}</td><td>${a.n}</td><td class="v">${pct(a.net)}</td><td class="v">${a.t ?? '—'}</td><td>${esc(a.candidate)}</td></tr>`).join('') + '</table>'
            : '<div class="kh-sub">Rapor henüz yok.</div>'}</div>`;
    }

    function settings(rows) {
        return `<div class="kh-sec"><h3>Önemli ayarlar — canlı değer ve açıklama (core/config.py)</h3><table class="kh-tbl"><tr><th>Ayar</th><th>Değer</th><th>Açıklama</th></tr>` +
            rows.map((r) => `<tr><td>${esc(r.name)}</td><td class="v">${esc(String(r.value))}</td><td>${esc(r.note) || '<span class="kh-sub">—</span>'}</td></tr>`).join('') +
            '</table><div class="kh-sub" style="margin-top:6px">Ayarlar buradan değiştirilmez; gerçek parayı etkileyen değişiklik admin onayıyla ve .env üzerinden yapılır.</div></div>';
    }

    function concepts(list) {
        const q = ($('khSearch').value || '').trim().toLocaleLowerCase('tr-TR');
        const hit = list.filter((c) => !q || (c.title + ' ' + c.body + ' ' + c.category).toLocaleLowerCase('tr-TR').includes(q));
        if (!hit.length) return `<div class="kh-sub">"${esc(q)}" için kavram bulunamadı.</div>`;
        const cats = [...new Set(hit.map((c) => c.category))];
        return cats.map((cat) => `<div class="kh-sec"><h3>${esc(cat)}</h3>` + hit.filter((c) => c.category === cat).map((c) =>
            `<details class="kh-card"${q ? ' open' : ''}><summary>${esc(c.title)} <span class="kh-tag">${esc(c.source)}</span>
              <button class="kh-ask" type="button" data-ask="${esc(c.id)}">🤖 Co-Pilot'a sor</button></summary><pre>${esc(c.body)}</pre></details>`).join('') + '</div>').join('');
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', build); else build();
})();
