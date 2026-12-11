// Rutornas egna sidor i mobilappen: Träningsstatus, Stress och Sömn i natt.
//
// En ruta på startsidan (start.js) öppnar en kort sida om just det måttet i
// stället för en lång översiktssida. Laddas efter app.js och start.js och
// anropas av goto() via window.loadStartDetail(id). Allt är regelbaserat:
// stressnivåerna är Garmins egna gränser, normalnivån är medel ± en
// standardavvikelse av dina tidigare dagar och sömnmålet är 7,5 timmar
// (samma som sleep_analysis.py).
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 0) => value == null || !Number.isFinite(Number(value)) ? '–'
    : Number(value).toLocaleString(appLocale, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const hm = minutes => {
    if (minutes == null) return '–';
    const m = Math.round(minutes), h = Math.floor(m / 60);
    return h ? `${h} h ${String(m % 60).padStart(2, '0')} min` : `${m} min`;
  };
  const clock = date => date.toLocaleTimeString(appLocale, { hour: '2-digit', minute: '2-digit' });
  const shortDate = iso => new Date(iso + 'T12:00:00').toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }
  const settle = async promise => { try { return await promise; } catch { return null; } };
  // Datum från databasen ska vara 'YYYY-MM-DD'; skulle de komma som en
  // HTTP-datumsträng räknas de om till lokal dag.
  const isoOf = value => /^\d{4}-\d{2}-\d{2}/.test(String(value)) ? String(value).slice(0, 10) : localDateKey(new Date(value));

  // Normalnivå = medel ± en standardavvikelse, minst sju tidigare dagar.
  function baseline(values) {
    const list = values.filter(v => Number.isFinite(v));
    if (list.length < 7) return null;
    const mean = list.reduce((a, b) => a + b, 0) / list.length;
    const sd = Math.sqrt(list.reduce((a, b) => a + (b - mean) ** 2, 0) / list.length);
    return { mean, lo: mean - sd, hi: mean + sd };
  }

  // ─── Stress ─────────────────────────────────────────────────

  const STRESS = [
    { key: 'rest', label: appText('Vila'), upper: 25, tone: 'calm', text: appText('Kroppen återhämtar sig, oftast i sömn eller lugn vila.') },
    { key: 'low', label: appText('Låg'), upper: 50, tone: 'good', text: appText('Vardaglig belastning utan större påfrestning.') },
    { key: 'medium', label: appText('Medel'), upper: 75, tone: 'watch', text: appText('Tydlig påfrestning, till exempel möten, värme eller trötthet.') },
    { key: 'high', label: appText('Hög'), upper: 100, tone: 'bad', text: appText('Kraftig påfrestning. Många timmar här tär på återhämtningen.') },
  ];
  const stressLevel = value => value == null || value < 0 ? null : STRESS.find(s => value <= s.upper);

  function stressCurve(day) {
    const points = day.curve || [];
    if (!points.length) return '';
    const w = 320, h = 110, top = 6, bottom = 18;
    const start = new Date(points[0][0]);
    start.setHours(0, 0, 0, 0);
    const t0 = start.getTime(), t1 = t0 + 864e5;
    const bw = (w / 96);
    const x = t => (t - t0) / (t1 - t0) * w;
    const y = v => top + (1 - v / 100) * (h - top - bottom);
    const bars = points.map(([t, v]) => {
      if (v == null) return `<rect class="sd-bar" data-tone="activity" x="${x(t).toFixed(1)}" y="${(h - bottom - 4).toFixed(1)}" width="${(bw - 0.6).toFixed(1)}" height="4"/>`;
      const level = stressLevel(v);
      return `<rect class="sd-bar" data-tone="${level.tone}" x="${x(t).toFixed(1)}" y="${y(v).toFixed(1)}" width="${(bw - 0.6).toFixed(1)}" height="${(h - bottom - y(v)).toFixed(1)}"/>`;
    }).join('');
    const ticks = [0, 6, 12, 18, 24].map(hh => `<text class="sd-axis" x="${(hh / 24 * w).toFixed(1)}" y="${h - 4}" text-anchor="${hh === 0 ? 'start' : hh === 24 ? 'end' : 'middle'}">${String(hh).padStart(2, '0')}</text>`).join('');
    const grid = [25, 50, 75].map(v => `<line class="sd-grid" x1="0" x2="${w}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/>`).join('');
    return appMarkup`<svg class="sd-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Stress under dygnet">${grid}${bars}${ticks}</svg>`;
  }

  // Stressidan visar en vald dag (dagväljaren i halsa.js, upp till 30 dagar
  // bakåt). Kortet "Över tid" har samma två lägen som CNS: 24 h är den dagens
  // kurva och tid per nivå, 7 d är dagssnitten fram till och med dagen.
  let stressMode = '24h';
  const STRESS_ZONES = STRESS.map((l, i) => ({ from: i ? STRESS[i - 1].upper : 0, to: l.upper, tone: l.tone }));

  function stressDayView(day) {
    if (!day?.curve?.length) return `<p class="sd-empty">${esc(appText('Ingen dygnskurva för den här dagen.'))}</p>`;
    const total = STRESS.reduce((s, l) => s + (day.minutes?.[l.key] || 0), 0) || 1;
    return appMarkup`${stressCurve(day)}
      <div class="sd-stack" aria-hidden="true">${STRESS.map(l => `<i data-tone="${l.tone}" style="flex:${day.minutes?.[l.key] || 0}"></i>`).join('')}</div>
      <ul class="sd-legend">${STRESS.map(l => `<li><span class="sd-swatch" data-tone="${l.tone}"></span>${l.label}
        <b>${hm(day.minutes?.[l.key] || 0)}</b><small>${Math.round((day.minutes?.[l.key] || 0) / total * 100)} %</small></li>`).join('')}
        ${day.activityMin ? appMarkup`<li><span class="sd-swatch" data-tone="activity"></span>Aktivitet<b>${hm(day.activityMin)}</b><small>mäts inte</small></li>` : ''}</ul>`;
  }

  function stressWeekView(el, values, date, base) {
    const days = Array.from({ length: 7 }, (_, i) => {
      const d = new Date(date + 'T12:00:00');
      d.setDate(d.getDate() - 6 + i);
      const iso = localDateKey(d);
      const hit = values.find(v => v.date === iso);
      return { date: iso, value: hit && hit.value != null && hit.value >= 0 ? Number(hit.value) : null };
    });
    const known = days.filter(d => d.value != null);
    if (known.length < 2) {
      el.innerHTML += `<p class="sd-empty">${esc(appText('För få dagar med stressmätning än.'))}</p>`;
      return;
    }
    const { y, svg, base: floor } = cnsFrame([0], { zones: STRESS_ZONES, ticks: [25, 50, 75], lo: 0, label: appText('Dagssnitt för stress') });
    const step = plotW / 6;
    const x = i => CHART.left + i * step;
    const pts = days.map((d, i) => d.value == null ? null : [x(i), y(d.value)]).filter(Boolean);
    const line = smoothPath(pts);
    const band = base ? `<rect class="sd-band" x="${CHART.left}" width="${plotW + CHART.right}" y="${y(Math.min(100, base.hi)).toFixed(1)}" height="${(y(Math.max(0, base.lo)) - y(Math.min(100, base.hi))).toFixed(1)}"/>` : '';
    const dots = days.map((d, i) => d.value == null ? '' : `<circle class="sd-cns-dot" data-tone="${stressLevel(d.value).tone}"
      ${i === 6 ? 'data-today="true"' : ''} cx="${x(i).toFixed(1)}" cy="${y(d.value).toFixed(1)}" r="${i === 6 ? 5 : 4}"/>`).join('');
    const weekday = iso => new Date(iso + 'T12:00:00').toLocaleDateString(appLocale, { weekday: 'short' }).replace('.', '');
    const labels = days.map((d, i) => `<span style="left:${(i / 6 * 100).toFixed(2)}%">${esc(weekday(d.date))}</span>`).join('');
    const mean = known.reduce((a, d) => a + d.value, 0) / known.length;
    const calmest = known.reduce((a, d) => d.value < a.value ? d : a);
    const hardest = known.reduce((a, d) => d.value > a.value ? d : a);
    el.innerHTML += `${trio([
        [appText('Snitt 7 dagar'), num(mean), stressLevel(mean).tone],
        [appText('Lugnast'), num(calmest.value), stressLevel(calmest.value).tone, weekday(calmest.date)],
        [appText('Mest stress'), num(hardest.value), stressLevel(hardest.value).tone, weekday(hardest.date)],
      ])}
      ${svg(`${band}<path class="sd-cns-area" d="${areaUnder(line, pts[0][0], pts.at(-1)[0], floor)}"/><path class="sd-cns-line" d="${line}"/>${dots}`)}
      <div class="sd-cns-ticks">${labels}</div>
      <p class="sd-hyp-info" id="sd-stress-info">${esc(appText('Tryck i grafen för att se en dag.'))}</p>
      ${base ? `<ul class="sd-cns-key"><li><i class="sd-stress-key-band"></i>${esc(appText('Skuggat = ditt normala'))}</li></ul>` : ''}`;
    bindPick(el, vx => {
      const i = Math.round((vx - CHART.left) / step);
      return { i, x: x(i) };
    }, ({ i }) => {
      const d = days[i];
      const day = `<b>${esc(new Date(d.date + 'T12:00:00').toLocaleDateString(appLocale, { weekday: 'long', day: 'numeric', month: 'short' }))}</b>`;
      if (d.value == null) return `${day} ${esc(appText('ingen mätning'))}`;
      const level = stressLevel(d.value);
      return `<span class="sd-swatch" data-tone="${level.tone}"></span>${day} ${esc(appText`snitt ${num(d.value)}`)} · ${esc(level.label)}`;
    }, 'sd-stress-info');
  }

  function renderStress(health, history, date, isToday) {
    const stress = health?.stress || {};
    const values = history?.values || [];
    const stored = values.find(v => v.date === date)?.value;
    const avg = stress.avg != null && stress.avg >= 0 ? stress.avg : stored != null && stored >= 0 ? Number(stored) : null;
    const level = stressLevel(avg);
    const base = baseline(values.filter(v => v.date < date).map(v => Number(v.value)));
    $('sd-stress-date').textContent = isToday ? appText('I dag') : appText('Tidigare dag');
    let compare = '';
    if (avg != null && base) {
      const where = avg < base.lo ? appText('Lägre än du brukar') : avg > base.hi ? appText('Högre än du brukar') : appText('Som du brukar');
      compare = appMarkup`<p class="sd-note">${where}. Ditt normala dagssnitt är ${num(base.lo)}–${num(base.hi)}.</p>`;
    }
    $('sd-stress-hero').innerHTML = avg == null
      ? appMarkup(isToday ? '<p class="sd-empty">Ingen stressmätning från klockan i dag ännu.</p>' : '<p class="sd-empty">Ingen stressmätning från klockan den här dagen.</p>')
      : appMarkup`<div class="sd-hero-row">
          <span class="sd-big-dot" data-tone="${level.tone}">${num(avg)}</span>
          <span class="sd-hero-text"><strong>${esc(level.label)} stress</strong>
            <small>Dagssnitt${stress.max != null ? appText` · högsta ${num(stress.max)}` : ''}</small></span>
        </div>${compare}`;

    const el = $('sd-stress-day');
    const toggle = `<div class="sd-seg" role="group">${CNS_MODES.map(([key, label]) =>
      `<button type="button" data-mode="${key}" aria-pressed="${key === stressMode}">${label}</button>`).join('')}</div>`;
    el.innerHTML = `<div class="sd-title-row"><h3 class="sd-title">${esc(stressMode === '24h' ? appText('Under dygnet') : appText('Över tid'))}</h3>${toggle}</div>`;
    if (stressMode === '24h') el.innerHTML += stressDayView(stress.day);
    else stressWeekView(el, values, date, base);
    el.querySelectorAll('.sd-seg button').forEach(btn => btn.addEventListener('click', () => {
      if (btn.dataset.mode === stressMode) return;
      stressMode = btn.dataset.mode;
      renderStress(health, history, date, isToday);
    }));

    const bb = health?.bodyBattery || {};
    const bbEl = $('sd-stress-battery');
    bbEl.hidden = !isToday || (bb.current == null && bb.charged == null);
    if (!bbEl.hidden) {
      bbEl.innerHTML = appMarkup`<h3 class="sd-title">Body Battery</h3>
        <div class="sd-trio">
          <div><small>Nu</small><strong>${num(bb.current)}</strong></div>
          <div><small>Laddat</small><strong data-tone="good">+${num(bb.charged)}</strong></div>
          <div><small>Förbrukat</small><strong data-tone="watch">−${num(bb.drained)}</strong></div>
        </div>
        <p class="sd-note">Stress tömmer batteriet och vila laddar det. Mycket tid i medel eller hög stress syns som ett snabbare fall.</p>`;
    }

    $('sd-stress-scale').innerHTML = appMarkup`<h3 class="sd-title">Så läser du skalan</h3>
      <ul class="sd-scale-list">${STRESS.map((l, i) => `<li data-current="${level?.key === l.key}">
        <span class="sd-swatch" data-tone="${l.tone}"></span><b>${l.label}</b><small>${i ? STRESS[i - 1].upper + 1 : 0}–${l.upper}</small><p>${l.text}</p></li>`).join('')}</ul>`;
    return avg != null || Boolean(stress.day?.curve?.length);
  }

  function loadStress() {
    let history;
    return window.healthDayPicker($('page-stress'), async (date, isToday, signal) => {
      const [health, hist] = await Promise.all([
        isToday ? settle(getJson('/api/health')) : settle(window.fetchHealthDay(date, 'stress', signal)),
        history ??= settle(getJson('/api/health/stress-history?days=45')).then(h => h && ({
          ...h, values: (h.values || []).map(v => ({ ...v, date: isoOf(v.date) })) })),
      ]);
      if (signal.aborted) return;
      return renderStress(health, hist, date, isToday);
    });
  }

  // ─── Sömn i natt ────────────────────────────────────────────

  const SLEEP_TARGET_H = 7.5;
  const STAGES = [
    { key: 'deep', label: appText('Djup'), target: [15, 25] },
    { key: 'rem', label: 'REM', target: [20, 25] },
    { key: 'light', label: appText('Lätt'), target: null },
    { key: 'awake', label: appText('Vaken'), target: null },
  ];

  function ring(score) {
    const r = 46, c = 2 * Math.PI * r;
    const fill = score == null ? 0 : Math.max(0, Math.min(100, score)) / 100;
    return `<svg class="sd-ring" viewBox="0 0 108 108" aria-hidden="true"><circle class="sd-ring-track" cx="54" cy="54" r="${r}"/>
      <circle class="sd-ring-prog" cx="54" cy="54" r="${r}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${(c * (1 - fill)).toFixed(1)}" transform="rotate(-90 54 54)"/></svg>`;
  }

  const parseGMT = value => {
    if (!value) return null;
    if (typeof value === 'number') return new Date(value);
    return new Date(String(value).replace(' ', 'T') + 'Z');
  };

  // ─── Tidslinje (hypnogram) ──────────────────────────────────
  // Garmins sleepLevels: activityLevel 0 djup, 1 lätt, 2 REM, 3 vaken.
  // Fyra banor (vaken överst, djup nederst), ett block per period; tryck på
  // ett block visar stadiet, klockslagen och längden.
  const LEVEL_STAGE = { 0: 'deep', 1: 'light', 2: 'rem', 3: 'awake' };
  const LANES = ['awake', 'rem', 'light', 'deep'];
  const LANE_LABEL = { awake: appText('Vaken'), rem: 'REM', light: appText('Lätt'), deep: appText('Djup') };

  function renderTimeline(levels, showEmpty) {
    const el = $('sd-night-timeline');
    if (!el) return;
    const segs = (levels || []).map(l => ({
      stage: LEVEL_STAGE[Math.round(Number(l.activityLevel ?? l.level))],
      start: parseGMT(l.startGMT), end: parseGMT(l.endGMT),
    })).filter(s => s.stage && s.start && s.end && s.end > s.start).sort((a, b) => a.start - b.start);
    if (!segs.length) {
      el.hidden = !showEmpty;
      el.innerHTML = showEmpty
        ? appMarkup('<h3 class="sd-title">Tidslinje</h3><p class="sd-empty">Ingen tidslinje tillgänglig för den här natten.</p>') : '';
      return;
    }
    const t0 = segs[0].start.getTime(), t1 = segs.at(-1).end.getTime(), span = t1 - t0;
    const W = 320, left = 40, laneH = 22, gap = 6, H = LANES.length * (laneH + gap);
    const x = t => left + (t - t0) / span * (W - left);
    const minutes = s => Math.round((s.end - s.start) / 60000);
    const blocks = segs.map((s, i) => {
      const lane = LANES.indexOf(s.stage);
      const x0 = x(s.start.getTime()), w = Math.max(1.5, x(s.end.getTime()) - x0);
      return `<rect class="sd-hyp-seg" data-stage="${s.stage}" data-i="${i}" x="${x0.toFixed(1)}" y="${lane * (laneH + gap)}"
        width="${w.toFixed(1)}" height="${laneH}" rx="${Math.min(4, w / 2).toFixed(1)}"/>`;
    }).join('');
    // Tunna lodräta streck där stadiet byter, så att förloppet går att följa.
    const joins = segs.slice(1).map((s, i) => {
      const a = LANES.indexOf(segs[i].stage), b = LANES.indexOf(s.stage);
      const xx = x(s.start.getTime()).toFixed(1);
      const y1 = Math.min(a, b) * (laneH + gap) + laneH / 2, y2 = Math.max(a, b) * (laneH + gap) + laneH / 2;
      return `<line class="sd-hyp-join" x1="${xx}" x2="${xx}" y1="${y1}" y2="${y2}"/>`;
    }).join('');
    const labels = LANES.map((k, i) => `<text class="sd-hyp-lane" x="0" y="${i * (laneH + gap) + laneH / 2 + 4}">${LANE_LABEL[k]}</text>`).join('');
    // Hela timmar på tidsaxeln; varannan timme om natten är lång.
    const hours = [];
    const step = span > 8 * 3600000 ? 2 : 1;
    const first = new Date(t0); first.setMinutes(0, 0, 0); first.setHours(first.getHours() + 1);
    for (let t = first.getTime(); t < t1; t += 3600000) if (new Date(t).getHours() % step === 0) hours.push(t);
    const grid = hours.map(t => `<line class="sd-hyp-grid" x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="0" y2="${H - gap}"/>`).join('');
    const tickPct = t => ((x(t) - left) / (W - left) * 100).toFixed(2);
    const ticks = hours.map(t => `<span style="left:${tickPct(t)}%">${String(new Date(t).getHours()).padStart(2, '0')}</span>`).join('');
    el.hidden = false;
    el.innerHTML = appMarkup`<h3 class="sd-title">Tidslinje</h3>
      <svg class="sd-hyp" viewBox="0 0 ${W} ${H - gap}" role="img" aria-label="Sömnstadier under natten">${grid}${labels}${joins}${blocks}</svg>
      <div class="sd-hyp-axis" style="margin-left:${(left / W * 100).toFixed(2)}%">${ticks}</div>
      <p class="sd-hyp-info" id="sd-hyp-info">Tryck på ett block för att se tiden.</p>`;
    const svg = el.querySelector('.sd-hyp');
    svg.addEventListener('click', event => {
      const rect = event.target.closest('.sd-hyp-seg');
      if (!rect) return;
      const s = segs[Number(rect.dataset.i)];
      svg.querySelectorAll('.sd-hyp-seg[data-on]').forEach(r => r.removeAttribute('data-on'));
      rect.setAttribute('data-on', '');
      svg.classList.add('has-pick');
      $('sd-hyp-info').innerHTML = `<span class="sd-swatch" data-stage="${s.stage}"></span><b>${LANE_LABEL[s.stage]}</b> ${clock(s.start)}–${clock(s.end)} · ${minutes(s)} min`;
    });
  }

  function renderNight(health, sleepData, isToday) {
    const sleep = health?.sleep || {};
    const nights = sleepData?.nights || [];
    const score = sleep.score ?? null;
    const total = sleep.totalSec || 0;
    const tone = score == null ? 'none' : score >= 80 ? 'good' : score >= 60 ? 'watch' : 'bad';
    const verdict = !total ? appText('Ingen sömn registrerad')
      : score == null ? appText('Registrerad sömn') : score >= 80 ? appText('God återhämtning') : score >= 60 ? appText('Godkänt, men det finns mer att hämta') : appText('Prioritera sömnen i natt');
    const night = nights.find(n => n.date === sleep.sourceDate) || null;
    const start = parseGMT(sleep.startGMT), end = parseGMT(sleep.endGMT);
    const startLocal = sleep.startLocal || night?.sleep_start;
    const endLocal = sleep.endLocal || night?.sleep_end;
    const times = start && end ? `${clock(start)} → ${clock(end)}`
      : startLocal && endLocal ? `${startLocal.slice(-5)} → ${endLocal.slice(-5)}` : '';
    $('sd-night-date').textContent = sleep.fallback && sleep.sourceDate
      ? appText`Natten till ${shortDate(sleep.sourceDate)} · klockan har inte synkat i natt än` : appText('Hälsa');

    $('sd-night-hero').innerHTML = `<div class="sd-hero-row">
        ${isToday || score != null ? `<span class="sd-ring-wrap" data-tone="${tone}">${ring(score)}<strong>${score ?? '–'}</strong></span>` : ''}
        <span class="sd-hero-text"><strong>${esc(verdict)}</strong>
          <small>${total ? hm(total / 60) + appText(' sömn') : ''}${times ? ' · ' + esc(times) : ''}</small></span>
      </div>`;

    renderTimeline(sleep.levels, !isToday && total > 0);

    const pct = { deep: sleep.deepPct, rem: sleep.remPct, light: sleep.lightPct, awake: sleep.awakePct };
    $('sd-night-stages').innerHTML = !total || !Object.values(pct).some(p => p > 0)
      ? appMarkup('<h3 class="sd-title">Sömnstadier</h3><p class="sd-empty">Inga sömnstadier registrerade.</p>')
      : appMarkup`<h3 class="sd-title">Sömnstadier</h3>
        <div class="sd-stack sd-stack-tall" aria-hidden="true">${STAGES.map(s => `<i data-stage="${s.key}" style="flex:${pct[s.key] || 0}"></i>`).join('')}</div>
        <ul class="sd-legend">${STAGES.map(s => {
          const p = pct[s.key] || 0;
          const ok = s.target ? (p >= s.target[0] && p <= s.target[1] ? 'ok' : p < s.target[0] ? 'low' : 'high') : '';
          return `<li><span class="sd-swatch" data-stage="${s.key}"></span>${s.label}<b>${hm(p / 100 * total / 60)}</b>
            <small>${p} %${s.target ? appText` · mål ${s.target[0]}–${s.target[1]} %` : ''}</small>${ok && ok !== 'ok' ? `<em data-state="${ok}">${ok === 'low' ? 'Under' : appText('Över')}</em>` : ''}</li>`;
        }).join('')}</ul>`;

    const hrv = health?.hrv || {}, rhr = health?.restingHR || {}, bb = health?.bodyBattery || {};
    const delta = (now, ref, better) => {
      if (now == null || ref == null) return '';
      const d = Math.round(now - ref);
      if (!d) return appMarkup('<em data-state="ok">som snittet</em>');
      const good = better === 'high' ? d > 0 : d < 0;
      return `<em data-state="${good ? 'ok' : 'low'}">${d > 0 ? '+' : '−'}${Math.abs(d)} mot 7 d</em>`;
    };
    $('sd-night-recovery').innerHTML = appMarkup`<h3 class="sd-title">Nattens återhämtning</h3>
      <div class="sd-trio" data-historical="${!isToday}">
        <div><small>HRV</small><strong>${num(hrv.lastNightAvg)}<span> ms</span></strong>${delta(hrv.lastNightAvg, hrv.weeklyAvg, 'high')}</div>
        <div><small>Vilopuls</small><strong>${num(rhr.value)}<span> bpm</span></strong>${delta(rhr.value, rhr.sevenDayAvg, 'low')}</div>
        ${isToday ? appMarkup`<div><small>Body Battery</small><strong>${bb.charged != null ? '+' + num(bb.charged) : '–'}</strong><em data-state="ok">laddat</em></div>` : ''}
      </div>`;

    const recent = nights.filter(n => n.sleep_hours != null).slice(0, 14).reverse();
    const debt = sleepData?.summary?.debt;
    if (recent.length >= 2) {
      const w = 320, h = 96, gap = 3, maxH = Math.max(10, ...recent.map(n => n.sleep_hours));
      const bw = w / recent.length;
      const y = v => h - v / maxH * (h - 4);
      const bars = recent.map((n, i) => `<rect class="sd-bar" data-tone="${n.sleep_hours >= SLEEP_TARGET_H ? 'good' : n.sleep_hours >= 6.5 ? 'watch' : 'bad'}"
        data-today="${n.date === sleep.sourceDate}" x="${(i * bw + gap / 2).toFixed(1)}" y="${y(n.sleep_hours).toFixed(1)}"
        width="${(bw - gap).toFixed(1)}" height="${(h - y(n.sleep_hours)).toFixed(1)}"/>`).join('');
      const target = `<line class="sd-target" x1="0" x2="${w}" y1="${y(SLEEP_TARGET_H).toFixed(1)}" y2="${y(SLEEP_TARGET_H).toFixed(1)}"/>`;
      $('sd-night-trend').innerHTML = appMarkup`<h3 class="sd-title">Senaste ${recent.length} nätterna</h3>
        <svg class="sd-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Sömntimmar per natt">${bars}${target}</svg>
        <div class="sd-axis-row"><span>${esc(shortDate(recent[0].date))}</span><span>Streckat = ${num(SLEEP_TARGET_H, 1)} h</span><span>${esc(shortDate(recent.at(-1).date))}</span></div>
        ${debt ? appMarkup`<p class="sd-note">Senaste ${debt.nights} nätterna: snitt ${num(debt.averageH, 1)} h${debt.debtH > 0
          ? appText` · ${num(debt.debtH, 1)} h under målet` : appText(' · målet nått')}.</p>` : ''}`;
    } else {
      $('sd-night-trend').innerHTML = appMarkup('<h3 class="sd-title">Över tid</h3><p class="sd-empty">För få nätter registrerade än.</p>');
    }
  }

  function loadNight() {
    let sleepHistory;
    return window.healthDayPicker($('page-night'), async (date, isToday, signal) => {
      const [health, history] = await Promise.all([
        isToday ? getJson('/api/health') : settle(window.fetchHealthDay(date, 'night', signal)),
        sleepHistory ??= settle(getJson('/api/sleep?days=60')),
      ]);
      if (signal.aborted) return;
      const nights = (history?.nights || [])
        .map(n => ({ ...n, date: isoOf(n.date) }))
        .filter(n => n.date <= date)
        .sort((a, b) => b.date.localeCompare(a.date));
      if (isToday) {
        renderNight(health, { ...history, nights }, true);
        return;
      }

      const night = nights.find(n => n.date === date);
      const sleep = health?.sleep || {
        sourceDate: date,
        totalSec: night?.sleep_hours != null ? Math.round(night.sleep_hours * 3600) : null,
        deepPct: night?.deep_pct, remPct: night?.rem_pct,
        lightPct: night?.light_pct, awakePct: night?.awake_pct,
      };
      renderNight({
        sleep,
        hrv: { lastNightAvg: health?.hrv?.lastNightAvg ?? night?.hrv_avg },
        restingHR: { value: health?.restingHR?.value ?? night?.resting_hr },
      }, { nights }, false);
      if (!history && !health) throw new Error('Sleep history unavailable');
      return Boolean(sleep.totalSec || night?.hrv_avg || night?.resting_hr);
    });
  }

  // ─── Träningsstatus ─────────────────────────────────────────
  // Kortet med läget och signalerna kommer från training-status.js (Codex)
  // och läggs i #ts-slot. Här ritas förklaringen av alla lägen.

  const TS_STATES = [
    ['productive', appText('Produktiv'), appText('Formen stiger vid en belastning nära din vanliga.')],
    ['maintaining', appText('Bibehåller'), appText('Formen står still vid din vanliga belastning.')],
    ['building', appText('Ökad belastning'), appText('Mer träning än vanligt. Bra i lagom doser.')],
    ['recovery', appText('Återhämtning'), appText('Lättare vecka än vanligt.')],
    ['peaking', appText('Formtopp på gång'), appText('Nedtrappning inför lopp med bibehållen form.')],
    ['strained', appText('Ansträngd'), appText('HRV eller vilopuls avviker från din baslinje.')],
    ['unproductive', appText('Oproduktiv'), appText('Formen sjunker trots vanlig belastning.')],
    ['detraining', appText('Tappad träningsform'), appText('Flera lätta veckor och sjunkande form.')],
    ['overreaching', appText('Mycket hög belastning'), appText('Långt över vanligt och sämre återhämtning.')],
    ['insufficient', appText('Samlar underlag'), appText('Fler pass eller mätningar behövs.')],
  ];

  function renderStatusLoad(data) {
    const el = $('sd-ts-load');
    if (!el) return;
    const series = data?.load?.series || [];
    const summary = data?.load?.summary || {};
    if (series.length < 2) {
      el.innerHTML = appMarkup`<h3 class="sd-title">Training Load</h3><p class="sd-empty">För få pass för belastningsgraf ännu.</p>`;
      return;
    }
    const todayIso = localDateKey(new Date());
    const w = 320, h = 116, top = 8, bottom = 6;
    const plotH = h - top - bottom;
    const maxVal = Math.max(40, ...series.map(d => Math.max(d.load || 0, d.atl || 0, d.ctl || 0)));
    const bw = w / series.length, gap = 1.4;
    const xCenter = i => (i + 0.5) * bw;
    const y = v => top + (1 - Math.max(0, v || 0) / maxVal) * plotH;
    const grid = [0.33, 0.66].map(frac => {
      const yy = y(maxVal * frac).toFixed(1);
      return `<line class="sd-grid" x1="0" x2="${w}" y1="${yy}" y2="${yy}"/>`;
    }).join('');
    const bars = series.map((d, i) => {
      const val = Number(d.load || 0);
      if (val <= 0) return '';
      const yy = y(val);
      return `<rect class="sd-tl-bar" data-today="${d.date === todayIso}" x="${(i * bw + gap / 2).toFixed(1)}" y="${yy.toFixed(1)}" width="${Math.max(1, bw - gap).toFixed(1)}" height="${(h - bottom - yy).toFixed(1)}" rx="1"/>`;
    }).join('');
    const pts = key => series.map((d, i) => `${xCenter(i).toFixed(1)},${y(d[key]).toFixed(1)}`).join(' ');
    const tsbRaw = summary.tsb;
    const tsbNum = tsbRaw == null ? null : Math.round(tsbRaw);
    const tsbText = tsbNum == null ? '–' : tsbNum > 0 ? `+${tsbNum}` : tsbNum < 0 ? `−${Math.abs(tsbNum)}` : '0';
    const tsbTone = tsbNum == null ? '' : tsbNum < -30 ? 'bad' : tsbNum < -10 ? 'watch' : tsbNum <= 15 ? 'good' : 'calm';

    el.innerHTML = appMarkup`<h3 class="sd-title">Training Load</h3>
      <div class="sd-trio sd-tl-trio">
        <div><small>Akut (7 d)</small><strong>${num(summary.atl, 0)}</strong></div>
        <div><small>Kronisk (42 d)</small><strong>${num(summary.ctl, 0)}</strong></div>
        <div><small>Form (TSB)</small><strong${tsbTone ? ` data-tone="${tsbTone}"` : ''}>${tsbText}</strong></div>
      </div>
      <svg class="sd-chart sd-tl-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Training Load senaste 42 dagarna">
        ${grid}${bars}
        <polyline class="sd-tl-ctl" points="${pts('ctl')}"/>
        <polyline class="sd-tl-atl" points="${pts('atl')}"/>
      </svg>
      <div class="sd-axis-row">
        <span>${esc(shortDate(series[0].date))}</span>
        <span class="sd-tl-legend">
          <i><b class="sd-tl-dot" data-series="day"></b>Daglig TL</i>
          <i><b class="sd-tl-dot" data-series="atl"></b>Akut</i>
          <i><b class="sd-tl-dot" data-series="ctl"></b>Kronisk</i>
        </span>
        <span>${esc(shortDate(series.at(-1).date))}</span>
      </div>
      ${summary.interpretation ? `<p class="sd-note">${esc(summary.interpretation)}</p>` : ''}`;
  }

  async function loadStatusLoad() {
    renderStatusLoad(await settle(getJson('/api/intensity?weeks=6')));
  }

  function renderStatusLegend() {
    const el = $('sd-ts-legend');
    if (!el) return;
    const current = window.trainingStatus?.state;
    el.innerHTML = appMarkup`<h3 class="sd-title">Lägena</h3>
      <ul class="sd-states">${TS_STATES.map(([key, label, text]) =>
        `<li data-current="${key === current}"><b>${esc(label)}</b><p>${esc(text)}</p></li>`).join('')}</ul>
      <p class="sd-note">Allt räknas med fasta regler ur dina egna pass, din prognos och dina morgonmätningar.</p>`;
  }
  window.addEventListener('trainyze:training-status', renderStatusLegend);

  // ─── CNS ────────────────────────────────────────────────────
  // Samma formel som servern (_cns_score_from_health): 40 % HRV, 30 % sömnpoäng,
  // 20 % klockans beredskap och 10 % (100 − stress). En del som saknas viktas
  // bort. Talet överst är /api/today.readiness, samma som rutan och beskedet.

  const CNS_ZONES = [
    { from: 0, to: 45, tone: 'bad', label: appText('Vila eller zon 2') },
    { from: 45, to: 70, tone: 'watch', label: appText('Normalt eller lugnt') },
    { from: 70, to: 100, tone: 'good', label: appText('Redo för kvalitet') },
  ];
  const DECISION = { keep: appText('Kör enligt plan'), reduce: appText('Lätta passet'), reschedule: appText('Flytta passet'), rest: appText('Vila'), no_session: appText('Vilodag') };

  function polar(c, r, deg) {
    const rad = (deg - 90) * Math.PI / 180;
    return [c + r * Math.cos(rad), c + r * Math.sin(rad)];
  }
  function arc(c, r, a, b) {
    const [x1, y1] = polar(c, r, a), [x2, y2] = polar(c, r, b);
    return `M${x1.toFixed(2)} ${y1.toFixed(2)} A${r} ${r} 0 ${b - a > 180 ? 1 : 0} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  }
  function cnsGauge(score) {
    const deg = v => -135 + 270 * v / 100;
    const zones = CNS_ZONES.map((z, i) => `<path class="sd-zone" data-tone="${z.tone}"
      d="${arc(60, 50, deg(z.from) + (i ? 2.5 : 0), deg(z.to) - (i < 2 ? 2.5 : 0))}"/>`).join('');
    let marker = '';
    if (score != null) {
      const [x, y] = polar(60, 50, deg(Math.max(0, Math.min(100, score))));
      marker = `<circle class="sd-marker" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="7"/>`;
    }
    return `<svg class="sd-gauge" viewBox="0 0 120 120" aria-hidden="true">${zones}${marker}</svg>`;
  }

  function renderCns(health, today) {
    const score = today?.readiness ?? health?.cns?.score ?? null;
    const zone = score == null ? null : CNS_ZONES.find(z => score < z.to) || CNS_ZONES[2];
    const decision = DECISION[today?.action];
    $('sd-cns-hero').innerHTML = `<div class="sd-cns-hero">
        <span class="sd-gauge-wrap">${cnsGauge(score)}<strong>${score ?? '–'}</strong><small>av 100</small></span>
        ${zone ? `<span class="sd-cns-zone" data-tone="${zone.tone}">${esc(zone.label)}</span>` : ''}
        ${decision ? `<span class="sd-cns-decision">${appText('Dagens besked:')} <b>${esc(decision)}</b></span>` : ''}
      </div>`;

    const h = health || {};
    const hrv = h.hrv || {};
    const hrvPart = hrv.component ?? hrv.pct;
    const isTrainyze = Array.isArray(h.cns?.parts);
    const parts = isTrainyze ? h.cns.parts : [
      { label: 'HRV', weight: 40, value: hrvPart == null ? null : Math.min(Number(hrvPart), 100),
        raw: hrv.lastNightAvg != null ? `${num(hrv.lastNightAvg)} ms` : '' },
      { label: appText('Sömnpoäng'), weight: 30, value: h.sleep?.score ?? null, raw: '' },
      { label: appText('Klockans beredskap'), weight: 20, value: h.readiness?.score ?? null, raw: '' },
      { label: appText('Låg stress'), weight: 10, value: h.stress?.avg != null && h.stress.avg >= 0 ? 100 - Math.min(h.stress.avg, 100) : null,
        raw: h.stress?.avg != null && h.stress.avg >= 0 ? `stress ${num(h.stress.avg)}` : '' },
    ];
    const used = parts.filter(p => p.value != null).reduce((s, p) => s + p.weight, 0) || 1;
    const penalty = isTrainyze ? Number(h.cns?.workoutPenalty || 0) : 0;
    const todayLoad = isTrainyze ? Number(h.cns?.todayLoad || 0) : 0;
    const workoutItem = isTrainyze ? appMarkup`<li data-tone="${penalty >= 25 ? 'bad' : penalty > 0 ? 'watch' : 'good'}">
        <div class="sd-part-head"><b>Dagens träning</b><small>${todayLoad > 0 ? `TL ${num(todayLoad)}` : appText('inget pass idag')}</small>
          <strong>${penalty > 0 ? `−${num(penalty)}` : '0'}</strong></div>
        <div class="sd-part-bar"><i style="width:${penalty > 0 ? Math.min(100, Math.round(penalty / 45 * 100)) : 0}%"></i></div>
        <em>${penalty > 0 ? appText`−${num(penalty)} poäng från dagens pass` : appText('inget avdrag i dag')}</em></li>` : '';
    $('sd-cns-parts').innerHTML = appMarkup`<h3 class="sd-title">Så räknas talet</h3>
      <ul class="sd-parts">${parts.map(p => {
        const tone = p.value == null ? 'none' : p.value >= 70 ? 'good' : p.value >= 45 ? 'watch' : 'bad';
        const share = p.value == null ? null : Math.round(p.value * p.weight / used);
        return `<li data-tone="${tone}">
          <div class="sd-part-head"><b>${esc(p.label)}</b><small>${p.weight} %${p.raw ? ' · ' + esc(p.raw) : ''}</small>
            <strong>${p.value == null ? '–' : num(p.value)}</strong></div>
          <div class="sd-part-bar"><i style="width:${p.value == null ? 0 : Math.max(2, p.value)}%"></i></div>
          ${share != null ? appMarkup`<em>+${share} poäng</em>` : appMarkup('<em>saknas i dag</em>')}</li>`;
      }).join('')}${workoutItem}</ul>`;

    $('sd-cns-zones').innerHTML = appMarkup`<h3 class="sd-title">Gränserna</h3>
      <ul class="sd-scale-list">${CNS_ZONES.slice().reverse().map(z => `<li data-current="${zone === z}">
        <span class="sd-swatch" data-tone="${z.tone}"></span><b>${esc(z.label)}</b><small>${z.from}${z.to === 100 ? '+' : '–' + (z.to - 1)}</small></li>`).join('')}</ul>`;
  }

  // ─── CNS över tid ───────────────────────────────────────────
  // Två lägen. 7 d: morgonens CNS dag för dag, och en passdag får ett streck ned
  // till dagens slutliga tal. 24 h: dagens förlopp, morgonens tal från
  // uppvaknandet och ett steg ned när varje pass är klart. Talen räknas av
  // servern (/api/health/cns-history); här ritas de bara.

  const zoneOf = v => CNS_ZONES.find(z => v < z.to) || CNS_ZONES[2];
  const CNS_MODES = [['24h', '24 h'], ['7d', '7 d']];
  let cnsMode = '7d';
  let cnsHistory = null;

  // Mjuk kurva genom punkterna (Catmull-Rom som Bézier).
  function smoothPath(run) {
    if (!run.length) return '';
    let d = `M${run[0][0].toFixed(1)} ${run[0][1].toFixed(1)}`;
    for (let i = 1; i < run.length; i++) {
      const p0 = run[i - 2] || run[i - 1], p1 = run[i - 1], p2 = run[i], p3 = run[i + 1] || p2;
      const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
      const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
      d += `C${c1[0].toFixed(1)} ${c1[1].toFixed(1)} ${c2[0].toFixed(1)} ${c2[1].toFixed(1)} ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
    }
    return d;
  }

  const CHART = { W: 320, H: 150, left: 22, right: 10, top: 8, bottom: 6 };
  const plotW = CHART.W - CHART.left - CHART.right;

  // Skala, zonband och rutnät, gemensamt för båda lägena.
  function cnsFrame(nums, { zones = CNS_ZONES, ticks: lines = [45, 70], lo: floor, label = appText('CNS över tid') } = {}) {
    const { W, H, left, top, bottom } = CHART;
    const lo = floor ?? Math.max(0, Math.min(30, Math.floor((Math.min(...nums) - 5) / 10) * 10));
    const y = v => top + (1 - (v - lo) / (100 - lo)) * (H - top - bottom);
    const bands = zones.filter(z => z.to > lo).map(z => {
      const y1 = y(Math.min(100, z.to)), y2 = y(Math.max(lo, z.from));
      return `<rect class="sd-cns-band" data-tone="${z.tone}" x="${left}" y="${y1.toFixed(1)}" width="${W - left}" height="${(y2 - y1).toFixed(1)}"/>`;
    }).join('');
    const ticks = lines.filter(t => t > lo).map(t => `<line class="sd-grid" x1="${left}" x2="${W}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>
      <text class="sd-axis" x="${left - 5}" y="${(y(t) + 3.5).toFixed(1)}" text-anchor="end">${t}</text>`).join('');
    const svg = body => `<svg class="sd-cns-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">
      <defs><linearGradient id="sd-cns-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0"/><stop offset="1"/></linearGradient></defs>
      ${bands}${ticks}${body}<line class="sd-cns-cursor" x1="0" x2="0" y1="${top}" y2="${H - bottom}" hidden/></svg>`;
    return { y, svg, base: H - bottom };
  }

  const areaUnder = (path, first, last, base) => path ? `${path}L${last.toFixed(1)} ${base}L${first.toFixed(1)} ${base}Z` : '';

  // Den lodräta markören och raden under grafen när man trycker eller drar.
  function bindPick(el, toIndex, describe, infoId = 'sd-cns-info') {
    const svg = el.querySelector('.sd-cns-chart');
    const cursor = svg.querySelector('.sd-cns-cursor');
    const pick = event => {
      const box = svg.getBoundingClientRect();
      const vx = (event.clientX - box.left) / box.width * CHART.W;
      const hit = toIndex(Math.max(CHART.left, Math.min(CHART.W - CHART.right, vx)));
      if (!hit) return;
      cursor.setAttribute('x1', hit.x.toFixed(1));
      cursor.setAttribute('x2', hit.x.toFixed(1));
      cursor.hidden = false;
      $(infoId).innerHTML = describe(hit);
    };
    svg.addEventListener('pointerdown', pick);
    svg.addEventListener('pointermove', event => { if (event.buttons || event.pointerType === 'touch') pick(event); });
  }

  const trio = cells => `<div class="sd-trio sd-cns-trio">${cells.map(([label, value, tone, note]) =>
    `<div><small>${esc(label)}</small><strong${tone ? ` data-tone="${tone}"` : ''}>${value}</strong>${note ? `<em>${esc(note)}</em>` : ''}</div>`).join('')}</div>`;
  const signed = n => n == null ? '–' : (n > 0 ? '+' : n < 0 ? '−' : '±') + num(Math.abs(n));

  // ── 7 d ──
  function renderCnsWeek(el, all) {
    const values = all.slice(-7);
    const known = values.filter(v => v.morning != null);
    if (known.length < 2) return `<p class="sd-empty">${esc(appText('För få nätter med HRV och sömn än för att rita en kurva.'))}</p>`;
    const mean = list => list.length ? list.reduce((a, b) => a + b, 0) / list.length : null;
    const avg = mean(known.map(v => v.morning));
    const prev = mean(all.slice(-14, -7).filter(v => v.morning != null).map(v => v.morning));
    const diff = prev == null ? null : Math.round(avg - prev);
    const ready = known.filter(v => v.morning >= 70).length;

    const { y, svg, base } = cnsFrame(values.flatMap(v => [v.morning, v.score]).filter(v => v != null));
    const step = plotW / (values.length - 1);
    const x = i => CHART.left + i * step;
    const pts = values.map((v, i) => v.morning == null ? null : [x(i), y(v.morning)]).filter(Boolean);
    const line = smoothPath(pts);
    const stems = values.map((v, i) => v.morning != null && v.score != null && v.penalty > 0
      ? `<line class="sd-cns-stem" x1="${x(i).toFixed(1)}" x2="${x(i).toFixed(1)}" y1="${y(v.morning).toFixed(1)}" y2="${y(v.score).toFixed(1)}"/>
         <circle class="sd-cns-after" data-tone="${zoneOf(v.score).tone}" cx="${x(i).toFixed(1)}" cy="${y(v.score).toFixed(1)}" r="3"/>` : '').join('');
    const dots = values.map((v, i) => v.morning == null ? '' : `<circle class="sd-cns-dot" data-tone="${zoneOf(v.morning).tone}"
      ${i === values.length - 1 ? 'data-today="true"' : ''} cx="${x(i).toFixed(1)}" cy="${y(v.morning).toFixed(1)}" r="${i === values.length - 1 ? 5 : 4}"/>`).join('');
    const weekday = iso => new Date(iso + 'T12:00:00').toLocaleDateString(appLocale, { weekday: 'short' }).replace('.', '');
    const labels = values.map((v, i) => `<span style="left:${((x(i) - CHART.left) / plotW * 100).toFixed(2)}%">${esc(weekday(v.date))}</span>`).join('');

    el.innerHTML += `${trio([
        [appText('Snitt på morgonen'), num(avg), zoneOf(avg).tone],
        [appText('Mot veckan innan'), signed(diff), diff == null ? 'none' : diff >= 2 ? 'good' : diff <= -2 ? 'bad' : 'watch'],
        [appText('Redo för kvalitet'), `${ready}<span> / ${known.length}</span>`, '', appText('morgnar')],
      ])}
      ${svg(`<path class="sd-cns-area" d="${areaUnder(line, pts[0][0], pts.at(-1)[0], base)}"/><path class="sd-cns-line" d="${line}"/>${stems}${dots}`)}
      <div class="sd-cns-ticks">${labels}</div>
      <p class="sd-hyp-info" id="sd-cns-info">${esc(appText('Tryck i grafen för att se en dag.'))}</p>
      <ul class="sd-cns-key"><li><i class="sd-cns-key-line"></i>${esc(appText('CNS på morgonen'))}</li>
        <li><i class="sd-cns-key-stem"></i>${esc(appText('Efter dagens pass'))}</li></ul>`;

    bindPick(el, vx => {
      const i = Math.round((vx - CHART.left) / step);
      return { i, x: x(i) };
    }, ({ i }) => {
      const v = values[i];
      const day = `<b>${esc(new Date(v.date + 'T12:00:00').toLocaleDateString(appLocale, { weekday: 'long', day: 'numeric', month: 'short' }))}</b>`;
      if (v.morning == null) return `${day} ${esc(appText('ingen mätning'))}`;
      const swatch = `<span class="sd-swatch" data-tone="${zoneOf(v.morning).tone}"></span>`;
      return v.penalty > 0
        ? `${swatch}${day} ${esc(appText`morgon ${num(v.morning)} → ${num(v.score)} efter pass`)}`
        : `${swatch}${day} CNS ${num(v.morning)} · ${esc(zoneOf(v.morning).label)}`;
    });
  }

  // ── 24 h ──
  function renderCnsDay(el, today) {
    if (today?.morning == null) return `<p class="sd-empty">${esc(appText('Ingen CNS i dag ännu. Den räknas när nattens sömn och HRV har synkats.'))}</p>`;
    const midnight = new Date(today.date + 'T00:00:00').getTime();
    const end = midnight + 864e5;
    const now = Math.min(end, Math.max(midnight, today.now || Date.now()));
    const wake = today.wake && today.wake > midnight && today.wake < now ? today.wake : null;
    const steps = (today.steps || []).filter(s => s.time <= now);
    const scoreAt = t => steps.filter(s => s.time <= t).reduce((_, s) => s.score, today.morning);
    const current = scoreAt(now);
    const penalty = today.morning - current;

    const { y, svg, base } = cnsFrame([today.morning, current, ...steps.map(s => s.score)]);
    const x = t => CHART.left + (t - midnight) / 864e5 * plotW;
    const from = wake || midnight;
    // Trappa: vågrätt mellan passen, och under passet sluttar den ned till nästa nivå.
    let line = `M${x(from).toFixed(1)} ${y(today.morning).toFixed(1)}`;
    let level = today.morning;
    for (const s of steps) {
      const start = Math.max(from, Math.min(s.time, s.start || s.time));
      line += `H${x(start).toFixed(1)}L${x(s.time).toFixed(1)} ${y(s.score).toFixed(1)}`;
      level = s.score;
    }
    line += `H${x(now).toFixed(1)}`;
    const area = `${line}V${base}H${x(from).toFixed(1)}Z`;
    const ahead = now < end ? `<path class="sd-cns-ahead" d="M${x(now).toFixed(1)} ${y(level).toFixed(1)}H${x(end).toFixed(1)}"/>` : '';
    const sessions = (today.steps || []).map(s => {
      const x0 = x(Math.max(midnight, s.start || s.time)), x1 = x(Math.min(end, s.time));
      return `<rect class="sd-cns-session" x="${x0.toFixed(1)}" y="${CHART.top}" width="${Math.max(2, x1 - x0).toFixed(1)}" height="${(base - CHART.top).toFixed(1)}" rx="2"/>`;
    }).join('');
    const marks = steps.map(s => `<circle class="sd-cns-after" data-tone="${zoneOf(s.score).tone}" cx="${x(s.time).toFixed(1)}" cy="${y(s.score).toFixed(1)}" r="3"/>`).join('');
    const wakeDot = wake ? `<circle class="sd-cns-dot" data-tone="${zoneOf(today.morning).tone}" cx="${x(wake).toFixed(1)}" cy="${y(today.morning).toFixed(1)}" r="4"/>` : '';
    const nowDot = `<circle class="sd-cns-dot" data-today="true" data-tone="${zoneOf(current).tone}" cx="${x(now).toFixed(1)}" cy="${y(current).toFixed(1)}" r="5"/>`;
    const hours = [0, 6, 12, 18, 24].map(h => `<span style="left:${(h / 24 * 100).toFixed(2)}%">${String(h).padStart(2, '0')}</span>`).join('');

    el.innerHTML += `${trio([
        [appText('I morse'), num(today.morning), zoneOf(today.morning).tone, wake ? appText`vaknade ${clock(new Date(wake))}` : ''],
        [appText('Nu'), num(current), zoneOf(current).tone, clock(new Date(now))],
        [appText('Passens avdrag'), penalty > 0 ? `−${num(penalty)}` : '0', penalty >= 25 ? 'bad' : penalty > 0 ? 'watch' : 'good',
          steps.length === 1 ? appText('1 pass') : steps.length ? appText`${steps.length} pass` : appText('inga pass än')],
      ])}
      ${svg(`${sessions}<path class="sd-cns-area" d="${area}"/>${ahead}<path class="sd-cns-line sd-cns-steps" d="${line}"/>${marks}${wakeDot}${nowDot}`)}
      <div class="sd-cns-ticks">${hours}</div>
      <p class="sd-hyp-info" id="sd-cns-info">${esc(appText('Tryck i grafen för att se ett klockslag.'))}</p>
      <ul class="sd-cns-key"><li><i class="sd-cns-key-line"></i>CNS</li>
        <li><i class="sd-cns-key-session"></i>${esc(appText('Pass'))}</li>
        <li><i class="sd-cns-key-ahead"></i>${esc(appText('Utan fler pass'))}</li></ul>`;

    bindPick(el, vx => {
      const t = midnight + (vx - CHART.left) / plotW * 864e5;
      return { t, x: vx };
    }, ({ t }) => {
      const when = `<b>${clock(new Date(t))}</b>`;
      const session = (today.steps || []).find(s => t >= (s.start || s.time) && t <= s.time);
      if (session) return `${when} ${esc(session.name || appText('Pass'))} · ${esc(appText`TL ${num(session.load)}`)} · CNS ${num(session.score)} ${esc(appText('efter'))}`;
      if (t > now) return `${when} ${esc(appText`${num(level)} om du inte tränar mer`)}`;
      if (wake && t < wake) return `${when} ${esc(appText('sömn'))}`;
      const v = scoreAt(t);
      return `<span class="sd-swatch" data-tone="${zoneOf(v).tone}"></span>${when} CNS ${num(v)} · ${esc(zoneOf(v).label)}`;
    });
  }

  function renderCnsTrend() {
    const el = $('sd-cns-trend');
    if (!el) return;
    const toggle = `<div class="sd-seg" role="group">${CNS_MODES.map(([key, label]) =>
      `<button type="button" data-mode="${key}" aria-pressed="${key === cnsMode}">${label}</button>`).join('')}</div>`;
    el.innerHTML = `<div class="sd-title-row"><h3 class="sd-title">${esc(appText('Över tid'))}</h3>${toggle}</div>`;
    const values = (cnsHistory?.values || []).map(v => ({ ...v, date: isoOf(v.date) }));
    const empty = cnsMode === '24h' ? renderCnsDay(el, cnsHistory?.today) : renderCnsWeek(el, values);
    if (empty) el.innerHTML += empty;
    el.querySelectorAll('.sd-seg button').forEach(btn => btn.addEventListener('click', () => {
      if (btn.dataset.mode === cnsMode) return;
      cnsMode = btn.dataset.mode;
      renderCnsTrend();
    }));
  }

  async function loadCnsTrend() {
    cnsHistory = await settle(getJson('/api/health/cns-history?days=14'));
    renderCnsTrend();
  }

  async function loadCns() {
    const [health, today] = await Promise.all([settle(getJson('/api/health')), settle(getJson('/api/today'))]);
    renderCns(health, today);
    loadCnsTrend();
  }

  // ─── Ingång ─────────────────────────────────────────────────

  window.loadStartDetail = id => {
    if (id === 'cns') return loadCns();
    if (id === 'stress') return loadStress();
    if (id === 'night') return loadNight();
    if (id === 'trainingstatus') {
      renderStatusLegend();
      loadStatusLoad();
      return window.loadTrainingStatus?.();
    }
  };
})();
