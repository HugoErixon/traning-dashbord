// Varvdetalj: tryck på ett varv i passdetaljens varvtabell så öppnas en ruta
// med varvets siffror och graferna för just det varvet (tempo, puls, höjd,
// effekt och kadens), med föregående/nästa varv längst ner.
//
// Varvets del av mätserien klipps ut med `startElapsed` från servern
// (activity_detail._laps, väggklocka som seriens `elapsed`). Äldre sparade
// pass saknar den; då klipps varvet på distans (se bounds).
// Graferna ritas med app.js egna activityChartSvg, så de ser ut som passets.
// Passet hämtas igen när rutan öppnas, vilket snabbdata.js svarar på direkt.
(() => {
  const esc = value => escapeHtml(String(value ?? ''));
  const CHARTS = [
    { key: 'pace', label: 'Tempo', unit: '/km', color: 'var(--accent)', format: v => formatActivityPace(v), invert: true },
    { key: 'heartRate', label: 'Puls', unit: 'bpm', color: 'var(--red)', format: v => String(Math.round(v)) },
    { key: 'elevation', label: 'Höjd', unit: 'm', color: 'var(--stage-rem)', format: v => String(Math.round(v)) },
    { key: 'power', label: 'Effekt', unit: 'W', color: 'var(--amber)', format: v => String(Math.round(v)) },
    { key: 'cadence', label: 'Kadens', unit: 'spm', color: 'var(--green)', format: v => String(Math.round(v)) },
  ];

  let activity = null;

  // Varvets tidsintervall i mätserien. Med `startElapsed` från servern är det
  // exakt. Äldre sparade pass saknar den, och pauser gör summan av varvtiderna
  // fel. Då klipps varvet på distans (pauser lägger inte till meter), och ett
  // stående varv (vila utan distans) räknas från förra varvets slut.
  function bounds(laps, index) {
    const lap = laps[index];
    const length = Number(lap.elapsedDuration ?? lap.duration) || 0;
    if (lap.startElapsed != null) return [lap.startElapsed, lap.startElapsed + length];
    const series = (activity.series || []).filter(p => p.distance != null);
    const timeAt = meters => (series.find(p => p.distance >= meters) || series.at(-1))?.elapsed;
    let end = 0, before = 0;
    for (let i = 0; i <= index; i++) {
      const l = laps[i];
      const meters = Number(l.distance) || 0;
      const start = end;
      if (series.length && meters >= 30) end = Math.max(start, timeAt(before + meters) ?? start);
      else end = start + (Number(l.elapsedDuration ?? l.duration) || 0);
      before += meters;
      if (i === index) return [start, end];
    }
    return [0, length];
  }

  function lapSeries(index) {
    const [start, end] = bounds(activity.laps, index);
    return (activity.series || []).filter(p => p.elapsed >= start && p.elapsed <= end);
  }

  function seriesStat(series, key, pick) {
    let values = series.map(p => Number(p[key])).filter(Number.isFinite);
    if (key === 'pace') values = values.filter(v => v >= 120 && v <= 1200);
    return values.length ? pick(values) : null;
  }

  function stats(lap, series) {
    const fastest = seriesStat(series, 'pace', v => Math.min(...v));
    const items = [
      [appText('Tid'), formatActivityDuration(lap.duration)],
      [appText('Distans'), lap.distance != null ? `${(lap.distance / 1000).toFixed(2).replace('.', ',')} km` : null],
      [appText('Tempo'), lap.pace ? `${formatActivityPace(lap.pace)} /km` : null],
      [appText('Snabbast'), fastest ? `${formatActivityPace(fastest)} /km` : null],
      [appText('Snittpuls'), lap.averageHR ? `${lap.averageHR} bpm` : null],
      [appText('Maxpuls'), lap.maxHR ? `${lap.maxHR} bpm` : null],
      [appText('Kadens'), lap.averageCadence ? `${lap.averageCadence} spm` : null],
      [appText('Effekt'), lap.averagePower ? `${lap.averagePower} W` : null],
      [appText('Höjd'), lap.elevationGain != null || lap.elevationLoss != null
        ? `+${Math.round(lap.elevationGain || 0)} / −${Math.round(lap.elevationLoss || 0)} m` : null],
    ];
    return items.filter(([, v]) => v).map(([label, value]) =>
      `<div><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`).join('');
  }

  // Passets grafer jämnas ut över 30–60 s, vilket gör ett kort varv till en
  // rak linje. För varvet krymps fönstret till en tiondel av varvet (minst 4 s).
  function lapSvg(c, series, seconds) {
    const saved = ACTIVITY_SMOOTH_SECONDS[c.key];
    ACTIVITY_SMOOTH_SECONDS[c.key] = Math.min(saved || 30, Math.max(4, seconds / 10));
    try {
      return activityChartSvg(series, c.key, c.color, c.format, c.invert);
    } finally {
      if (saved === undefined) delete ACTIVITY_SMOOTH_SECONDS[c.key];
      else ACTIVITY_SMOOTH_SECONDS[c.key] = saved;
    }
  }

  function charts(series, seconds) {
    const cards = CHARTS.map(c => ({ ...c, svg: lapSvg(c, series, seconds) }))
      .filter(c => !c.svg.includes('ad-chart-empty'));
    if (!cards.length) return appMarkup('<p class="lv-empty">Klockan sparade ingen mätserie för det här varvet.</p>');
    return cards.map(c => `<section class="lv-chart">
        <h3>${esc(appText(c.label))} <small>${esc(c.unit)}</small></h3>
        <div class="ad-chart">${c.svg}</div>
      </section>`).join('');
  }

  function render(dialog, index) {
    const laps = activity.laps;
    const lap = laps[index];
    const series = lapSeries(index);
    const type = lap.type ? ` · ${lap.type.toLowerCase().replace(/_/g, ' ')}` : '';
    dialog.dataset.lap = index;
    dialog.innerHTML = appMarkup`
      <header class="plan-session-header">
        <div><div class="plan-session-kicker">${esc(activity.name || appText('Passet'))}</div>
          <h2 id="lv-title">Varv ${esc(lap.index)}<small>${esc(type)}</small></h2></div>
        <button type="button" class="plan-session-close" data-lv-close aria-label="Stäng varvet">×</button>
      </header>
      <div class="lv-stats">${stats(lap, series)}</div>
      ${charts(series, Number(lap.elapsedDuration ?? lap.duration) || 60)}
      <nav class="lv-nav">
        <button type="button" class="lv-step" data-lv-step="-1"${index === 0 ? ' disabled' : ''}>‹ Varv ${esc(laps[index - 1]?.index ?? '')}</button>
        <span>${index + 1} av ${laps.length}</span>
        <button type="button" class="lv-step" data-lv-step="1"${index === laps.length - 1 ? ' disabled' : ''}>Varv ${esc(laps[index + 1]?.index ?? '')} ›</button>
      </nav>`;
    dialog.scrollTop = 0;
  }

  async function load(content) {
    const id = Number(content.dataset.activityId);
    const strava = content.dataset.source === 'strava';
    const res = await fetch(strava ? `/api/strava/activities/${id}` : `/api/activities/${id}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || appText('Passet kunde inte laddas.'));
    return data.activity || {};
  }

  async function open(content, index) {
    if (document.getElementById('lap-dialog')) return;
    const dialog = document.createElement('dialog');
    dialog.id = 'lap-dialog';
    dialog.className = 'plan-session-dialog lv-dialog';
    dialog.setAttribute('aria-labelledby', 'lv-title');
    dialog.innerHTML = appMarkup('<p class="lv-empty">Laddar varvet…</p>');
    dialog.addEventListener('close', () => dialog.remove(), { once: true });
    dialog.addEventListener('click', event => {
      if (event.target === dialog || event.target.closest('[data-lv-close]')) return dialog.close();
      const step = event.target.closest('[data-lv-step]');
      if (step && !step.disabled) render(dialog, Number(dialog.dataset.lap) + Number(step.dataset.lvStep));
    });
    document.body.appendChild(dialog);
    dialog.showModal();
    try {
      activity = await load(content);
      if (!activity.laps?.[index]) throw new Error(appText('Varvet finns inte.'));
      render(dialog, index);
    } catch (err) {
      dialog.innerHTML = `<p class="lv-empty">${esc(err.message)}</p>`;
    }
  }

  // Gör varvraderna tryckbara när passdetaljen har ritats.
  function enhance(content) {
    const rows = content.querySelectorAll('.ad-laps tbody tr:not([data-lv])');
    rows.forEach((row, i) => {
      row.dataset.lv = i;
      row.tabIndex = 0;
      row.setAttribute('role', 'button');
      row.setAttribute('aria-label', appText('Visa varv {0}', row.cells[0]?.textContent.trim().split(/\s/)[0] || i + 1));
    });
  }

  const content = document.getElementById('activity-detail-content');
  if (!content) return;
  new MutationObserver(() => enhance(content)).observe(content, { childList: true, subtree: true });
  content.addEventListener('click', event => {
    const row = event.target.closest('.ad-laps tr[data-lv]');
    if (row) open(content, Number(row.dataset.lv));
  });
  content.addEventListener('keydown', event => {
    const row = event.target.closest?.('.ad-laps tr[data-lv]');
    if (row && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      open(content, Number(row.dataset.lv));
    }
  });
})();
