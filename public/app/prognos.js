// Sidan Mot målet i mobilappen (page-prognosis), öppnas från prognoskortet
// på startsidan. Visar Trainyzes egen loppprognos (race_predictor.py via
// /api/race-predictor) med så lite text som möjligt: siffror, en mätare mot
// målet och en graf man drar fingret över. Klockans jämförelseprognos visas
// inte. Laddas efter app.js och anropas med window.loadPrognosis().
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 0) => Number(value).toLocaleString(appLocale, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const fmt = sec => {
    if (sec == null || !Number.isFinite(sec)) return '–';
    const s = Math.round(Math.abs(sec));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
  };
  const signed = sec => (sec < 0 ? '−' : '+') + fmt(sec);
  const day = iso => new Date(iso + 'T12:00:00');
  const short = iso => day(iso).toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });
  const SHORT_LABEL = { '5k': '5 km', '10k': '10 km', half: appText('Halvmara'), marathon: appText('Maraton') };

  let data = null;
  let dist = null;
  let windowDays = 90;

  // ─── Topp: prognosen ────────────────────────────────────────

  function renderHero() {
    const main = data.predictions.find(p => p.key === dist);
    const change = data.change28?.[dist];
    const range = dist === 'half' && data.range?.half ? `${fmt(data.range.half[0])}–${fmt(data.range.half[1])}` : '';
    $('pg-title').textContent = main.label;
    $('pg-hero').innerHTML = `
      <span class="pg-time">${esc(main.time)}</span>
      <span class="pg-sub">${esc(main.pace)}${range ? ` <span class="pg-dot">·</span> ${esc(range)}` : ''}</span>
      ${change ? `<span class="pg-chip" data-tone="${change < 0 ? 'good' : 'watch'}">${signed(change)} <small>4 v</small></span>` : ''}`;
  }

  // ─── Målet: hur stor del av glappet som är stängt ───────────

  function renderGoal() {
    const el = $('pg-goal');
    const t = data.target;
    if (!t || t.distance !== dist) {
      el.innerHTML = t ? appMarkup`<button type="button" class="pg-goal-link" data-pg-dist="${t.distance}">Mål: ${esc(t.label)} ${esc(t.time)} <b>›</b></button>`
        : appMarkup('<p class="pg-muted">Inget mål satt.</p>');
      return;
    }
    const since = day(data.today).getTime() - 90 * 864e5;
    const first = (data.history || []).find(p => Number.isFinite(p[dist]) && day(p.t).getTime() >= since);
    const now = data.predictions.find(p => p.key === dist).seconds;
    const start = first ? first[dist] : now;
    const span = start - t.seconds;
    const pct = t.reached ? 100 : span > 0 ? Math.max(0, Math.min(100, (start - now) / span * 100)) : 0;
    const weeks = t.weeksLeft != null ? Math.round(t.weeksLeft) : null;

    let pace = '';
    if (t.recentPerWeekSec != null && t.neededPerWeekSec != null && !t.reached) {
      const have = Math.max(0, t.recentPerWeekSec), need = t.neededPerWeekSec;
      const max = Math.max(have, need, 1);
      pace = appMarkup`<div class="pg-pace" data-tone="${have >= need ? 'good' : 'watch'}">
        <div class="pg-pace-row"><span>Din takt</span><i style="--w:${(have / max * 100).toFixed(1)}%"></i><b>${num(-t.recentPerWeekSec, 0)} s/v</b></div>
        <div class="pg-pace-row" data-need><span>Behövs</span><i style="--w:${(need / max * 100).toFixed(1)}%"></i><b>−${num(need, 0)} s/v</b></div>
      </div>`;
    }

    el.innerHTML = appMarkup`
      <div class="pg-goal-top">
        <div><small>Mål</small><strong>${esc(t.time)}</strong></div>
        <div><small>${t.reached ? appText('Före') : appText('Kvar')}</small><strong data-tone="${t.reached ? 'good' : 'watch'}">${fmt(t.gapSec)}</strong></div>
        <div><small>Per km</small><strong>${num(Math.abs(t.paceGapSec), 1)} s</strong></div>
        ${weeks != null ? appMarkup`<div><small>Veckor</small><strong>${weeks}</strong></div>` : ''}
      </div>
      <div class="pg-meter" role="img" aria-label="${Math.round(pct)} procent av glappet till målet stängt sedan ${first ? short(first.t) : 'start'}">
        <div class="pg-meter-track"><i style="width:${pct.toFixed(1)}%"></i></div>
        <div class="pg-meter-ends"><span>${first ? fmt(start) : ''}<small>${first ? short(first.t) : ''}</small></span>
          <b>${Math.round(pct)} %</b><span>${esc(t.time)}<small>mål</small></span></div>
      </div>
      ${pace}`;
  }

  // ─── Grafen ─────────────────────────────────────────────────

  let chartPoints = [];
  function renderChart() {
    const wrap = $('pg-chart');
    const from = day(data.today).getTime() - windowDays * 864e5;
    chartPoints = (data.history || []).filter(p => Number.isFinite(p[dist]) && day(p.t).getTime() >= from)
      .map(p => ({ t: day(p.t).getTime(), iso: p.t, v: p[dist] }));
    document.querySelectorAll('[data-pg-window]').forEach(b => b.setAttribute('aria-pressed', String(Number(b.dataset.pgWindow) === windowDays)));
    document.querySelectorAll('[data-pg-dist]').forEach(b => b.matches('.pg-seg button') && b.setAttribute('aria-pressed', String(b.dataset.pgDist === dist)));
    if (chartPoints.length < 2) {
      wrap.innerHTML = appMarkup('<p class="pg-muted">För kort historik för en graf.</p>');
      $('pg-readout').innerHTML = '';
      return;
    }
    const target = data.target?.distance === dist ? data.target.seconds : null;
    const values = chartPoints.map(p => p.v).concat(target ? [target] : []);
    let lo = Math.min(...values), hi = Math.max(...values);
    const pad = Math.max((hi - lo) * 0.12, 5); lo -= pad; hi += pad;
    const W = 340, H = 180, L = 4, R = 4, T = 8, B = 8;
    // Grafen börjar vid första punkten, så att linjen fyller bredden även när historiken är kortare än perioden.
    const t0 = chartPoints[0].t, t1 = Math.max(day(data.today).getTime(), chartPoints.at(-1).t);
    const x = t => L + (t - t0) / (t1 - t0 || 1) * (W - L - R);
    const y = v => T + (v - lo) / (hi - lo) * (H - T - B);  // snabbare = högre upp
    const line = chartPoints.map(p => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');
    const area = `${x(chartPoints[0].t).toFixed(1)},${H} ${line} ${x(chartPoints.at(-1).t).toFixed(1)},${H}`;
    const ticks = [lo + pad, (lo + hi) / 2, hi - pad].map(v =>
      `<line class="pg-grid" x1="0" x2="${W}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/>`).join('');
    const goal = target ? `<line class="pg-goal-line" x1="0" x2="${W}" y1="${y(target).toFixed(1)}" y2="${y(target).toFixed(1)}"/>` : '';
    const last = chartPoints.at(-1);
    wrap.innerHTML = appMarkup`
      <div class="pg-yaxis"><span>${fmt(lo + pad)}</span><span>${fmt(hi - pad)}</span></div>
      <svg class="pg-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="Prognosen över tid">
        <defs><linearGradient id="pg-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity=".28"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
        ${ticks}${goal}
        <polygon class="pg-area" points="${area}"/>
        <polyline class="pg-line" points="${line}"/>
        <line class="pg-cursor" id="pg-cursor" x1="0" x2="0" y1="0" y2="${H}" hidden/>
        <circle class="pg-pt" id="pg-pt" cx="${x(last.t).toFixed(1)}" cy="${y(last.v).toFixed(1)}" r="4.5"/>
      </svg>
      <div class="pg-xaxis"><span>${esc(short(chartPoints[0].iso))}</span>${target ? appMarkup('<span class="pg-legend-goal">mål</span>') : ''}<span>i dag</span></div>`;
    wrap.dataset.geom = JSON.stringify({ W, H, t0, t1, lo, hi, L, R, T, B });
    showPoint(chartPoints.length - 1);
  }

  function showPoint(index) {
    const p = chartPoints[index];
    if (!p) return;
    const g = JSON.parse($('pg-chart').dataset.geom || '{}');
    const cx = g.L + (p.t - g.t0) / (g.t1 - g.t0 || 1) * (g.W - g.L - g.R);
    const cy = g.T + (p.v - g.lo) / (g.hi - g.lo) * (g.H - g.T - g.B);
    const pt = $('pg-pt'), cur = $('pg-cursor');
    if (pt) { pt.setAttribute('cx', cx.toFixed(1)); pt.setAttribute('cy', cy.toFixed(1)); }
    if (cur) { cur.setAttribute('x1', cx.toFixed(1)); cur.setAttribute('x2', cx.toFixed(1)); cur.hidden = index === chartPoints.length - 1; }
    const diff = p.v - chartPoints.at(-1).v;
    const isLast = index === chartPoints.length - 1;
    $('pg-readout').innerHTML = `<span>${isLast ? appText('I dag') : esc(short(p.iso))}</span><strong>${fmt(p.v)}</strong>
      ${isLast ? '' : `<em data-tone="${diff > 0 ? 'good' : 'watch'}">${diff > 0 ? '−' : '+'}${fmt(diff)} till i dag</em>`}`;
  }

  function scrub(event) {
    const svg = event.target.closest('.pg-svg');
    if (!svg || chartPoints.length < 2) return;
    const rect = svg.getBoundingClientRect();
    const g = JSON.parse($('pg-chart').dataset.geom || '{}');
    const frac = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    const t = g.t0 + frac * (g.t1 - g.t0);
    let best = 0;
    chartPoints.forEach((p, i) => { if (Math.abs(p.t - t) < Math.abs(chartPoints[best].t - t)) best = i; });
    showPoint(best);
  }

  // ─── Distanserna och underlaget ─────────────────────────────

  function renderDistances() {
    $('pg-dists').innerHTML = data.predictions.map(p => {
      const c = data.change28?.[p.key];
      return `<button type="button" class="pg-dist" data-pg-dist="${p.key}" aria-pressed="${p.key === dist}">
        <small>${esc(SHORT_LABEL[p.key] || p.label)}</small><strong>${esc(p.time)}</strong>
        <span>${esc(p.pace)}</span>${c ? `<em data-tone="${c < 0 ? 'good' : 'watch'}">${signed(c)}</em>` : ''}</button>`;
    }).join('');
  }

  function renderBasis() {
    const m = data.model || {};
    const chips = [
      m.laps != null ? `<span><b>${m.laps}</b> varv</span>` : '',
      m.reps ? `<span><b>${m.reps}</b> drag</span>` : '',
      m.targetHr ? appMarkup`<span><b>${Math.round(m.targetHr)}</b> slag/min</span>` : '',
      m.lthr ? appMarkup`<span><b>${m.lthr}</b> tröskelpuls</span>` : '',
      appMarkup`<span><b>6</b> veckor</span>`,
    ].join('');
    const races = (data.checks || []).slice(-4).reverse().map(c => {
      const name = c.name.split(' - ').pop().split('(')[0].trim();
      return `<li><span>${esc(short(c.date))}</span><b>${esc(name)}</b><strong>${esc(c.gapTime || c.time)}</strong>
        <small>${c.predicted ? 'prognos ' + esc(c.predicted) : ''}</small></li>`;
    }).join('');
    $('pg-basis').innerHTML = appMarkup`<h3 class="sd-title">Underlag</h3><div class="pg-chips">${chips}</div>
      ${races ? appMarkup`<h3 class="sd-title pg-races-title">Lopp</h3><ul class="pg-races">${races}</ul>` : ''}`;
  }

  function renderAll() {
    if (!data) return;
    if (!data.available) {
      $('pg-title').textContent = appText('Prognos');
      $('pg-hero').innerHTML = `<p class="pg-muted">${esc(data.reason || appText('Ingen prognos ännu.'))}</p>`;
      ['pg-goal', 'pg-dists', 'pg-basis'].forEach(id => { $(id).innerHTML = ''; });
      $('pg-chart').innerHTML = ''; $('pg-readout').innerHTML = '';
      return;
    }
    dist = dist || data.target?.distance || 'half';
    renderHero(); renderGoal(); renderChart(); renderDistances(); renderBasis();
    const t = data.target;
    if (t) {
      $('pg-f-dist').value = t.distance; $('pg-f-time').value = t.time; $('pg-f-date').value = t.deadline || '';
    }
  }

  let polls = 0, pollTimer = null;
  async function load() {
    try {
      const res = await fetch('/api/race-predictor');
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.message || appText('Prognosen kunde inte hämtas.'));
      data = body;
      renderAll();
      clearTimeout(pollTimer);
      if (body.refreshing && polls < 10) { polls += 1; pollTimer = setTimeout(load, 5000); } else polls = 0;
    } catch (error) {
      $('pg-hero').innerHTML = `<p class="pg-muted">${esc(error.message)}</p>`;
    }
  }

  // ─── Händelser ──────────────────────────────────────────────

  document.addEventListener('click', event => {
    const d = event.target.closest('#page-prognosis [data-pg-dist]');
    if (d) { dist = d.dataset.pgDist; return renderAll(); }
    const w = event.target.closest('#page-prognosis [data-pg-window]');
    if (w) { windowDays = Number(w.dataset.pgWindow); return renderChart(); }
  });
  document.addEventListener('pointerdown', event => {
    if (!event.target.closest('#page-prognosis .pg-svg')) return;
    scrub(event);
    const move = e => scrub(e);
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
  });

  $('pg-form')?.addEventListener('submit', async event => {
    event.preventDefault();
    const msg = $('pg-f-msg');
    const seconds = rpParseTime($('pg-f-time').value);
    if (!seconds) { msg.textContent = appText('Skriv tiden som 1:22:00.'); return; }
    msg.textContent = appText('Sparar…');
    try {
      const res = await fetch('/api/race-target', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ distance: $('pg-f-dist').value, seconds, deadline: $('pg-f-date').value || null }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.message || appText('Målet kunde inte sparas.'));
      data = body; dist = body.target?.distance || dist;
      renderAll();
      msg.textContent = 'Sparat.';
    } catch (error) {
      msg.textContent = error.message;
    }
  });

  window.loadPrognosis = load;
})();
