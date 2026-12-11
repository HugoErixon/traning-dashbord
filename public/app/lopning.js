// Löpning-fliken i mobilappen, i samma upplägg som Styrka:
//   1. Stapelgraf med löpta km per vecka de senaste tio veckorna (innevarande
//      vecka sist, ofärdig). runKm ur /api/intensity, samma veckoindelning som
//      sidan Intensitet; ett tryck öppnar den. Snittet räknas på de nio hela.
//   2. Veckoremsan (kalender.js).
//   3. "Hur det går": rader som var och en öppnar sin sida.
//        Senaste passet  senaste löprundan (/api/activities) → passet
//        80/20           lugn andel de två senaste veckorna (/api/intensity) → intensity
//        Form            TSB ur samma belastningsmodell → intensity
//        Tempon          VDOT och tröskelfart (/api/physiology) → physiology
//        Säsongsplan     fas och vecka (plan-rum.js) → planroom
//        Prognos         Trainyzes loppprognos mot målet (/api/race-predictor) → prognosis
//
// Allt är regelbaserat, inga AI-anrop. Laddas via window.loadRunning() från goto().
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 1) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });
  const km = value => value >= 10 ? String(Math.round(value)) : num(value);
  const WEEKS = 10;

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }

  // 12 veckor, så att formen blir exakt samma tal som på sidan Intensitet.
  const intensity = () => getJson('/api/intensity?weeks=12');
  const weeklyKm = data => (data.weeks || []).slice(-WEEKS).map(w => ({ label: w.isoWeek, km: Number(w.runKm) || 0 }));

  function renderChart(weeks) {
    const root = $('lp-km');
    if (!root) return;
    const done = weeks.slice(0, -1);
    const current = weeks.at(-1) || { km: 0 };
    const avg = done.length ? done.reduce((s, w) => s + w.km, 0) / done.length : 0;
    const top = Math.max(1, avg, ...weeks.map(w => w.km));
    const pct = value => (100 * value / top).toFixed(1);
    const bars = weeks.map((w, i) => {
      const now = i === weeks.length - 1;
      return `<div class="lp-col"${now ? ' data-now' : ''}>
          <span class="lp-bar-wrap"><span class="lp-val">${w.km > 0 ? km(w.km) : ''}</span><span class="lp-bar" style="height:calc((100% - var(--val)) * ${(w.km / top).toFixed(3)})"></span></span>
          <span class="lp-wk">${now ? appText('Nu') : esc(w.label)}</span>
        </div>`;
    }).join('');
    root.innerHTML = `<div class="lp-km-head">
        <div class="lp-km-title">
          <span class="st-pass-kicker">${appText('Löpta km')}</span>
          <small>${appText`${WEEKS} veckor · snitt ${km(avg)} km/v`}</small>
        </div>
        <div class="lp-km-now"><strong>${km(current.km)}</strong><small>${appText('km i veckan')}</small></div>
      </div>
      <div class="lp-chart" role="img" aria-label="${esc(appText`Löpta km per vecka: ${weeks.map(w => km(w.km)).join(', ')}. Snitt ${km(avg)} km`)}">
        ${avg > 0 ? `<span class="lp-avg-area" aria-hidden="true"><span class="lp-avg" style="bottom:${pct(avg)}%"></span></span>` : ''}
        ${bars}
      </div>`;
    root.setAttribute('aria-label', appText`Löpta km, snitt ${km(avg)} km per vecka. Öppna intensiteten`);
  }

  function renderError() {
    const root = $('lp-km');
    if (root) root.innerHTML = `<span class="st-pass-kicker">${appText('Löpta km')}</span>
      <p class="lp-km-empty">${appText('Kunde inte hämtas')}</p>`;
  }

  // ─── Hur det går ──────────────────────────────────────────────

  const icon = path => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  const ICONS = {
    last: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    split: '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5V12l6 6"/>',
    form: '<path d="M3 17l5-5 4 3 8-8"/><path d="M15 7h5v5"/>',
    pace: '<path d="M12 13l4-4"/><path d="M4.5 18a8.5 8.5 0 1 1 15 0"/>',
    season: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
    goal: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1"/>',
  };

  // Samma rader som "Hur det går" på Styrka (klasserna sy-how-* i styrka.css).
  function row({ key, label, value, note, tone, page, attrs }) {
    const open = attrs || `data-action="goto" data-page="${page}"`;
    return `<button type="button" class="sy-how-row" data-row="${key}" ${open} data-tone="${tone || 'none'}">
      <span class="sy-how-icon">${icon(ICONS[key])}</span>
      <span class="sy-how-text"><small>${esc(label)}</small><b>${esc(value)}</b></span>
      <span class="sy-how-note">${esc(note || '')}</span><span class="st-chev" aria-hidden="true">›</span></button>`;
  }

  function setRow(key, html) {
    const el = document.querySelector(`#lp-how [data-row="${key}"]`);
    if (el) el.outerHTML = html;
  }

  const ROWS = [
    ['last', 'Senaste passet', 'upcoming'], ['split', '80/20', 'intensity'], ['form', 'Form', 'intensity'],
    ['pace', 'Tempon', 'physiology'], ['season', 'Säsongsplan', 'planroom'], ['goal', 'Prognos', 'prognosis'],
  ];
  const rowLabel = key => appText(ROWS.find(r => r[0] === key)[1]);
  const rowPage = key => ROWS.find(r => r[0] === key)[2];
  const failRow = key => setRow(key, row({ key, label: rowLabel(key), page: rowPage(key), value: appText('Kunde inte hämtas') }));

  function paceText(sec) {
    if (!(sec > 0)) return '';
    const s = Math.round(sec);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}/km`;
  }

  function dayText(iso) {
    const days = Math.round((new Date(localDateKey(new Date()) + 'T12:00:00') - new Date(iso + 'T12:00:00')) / 864e5);
    return days <= 0 ? appText('I dag') : days === 1 ? appText('I går') : appText`${days} dagar sedan`;
  }

  async function renderLast() {
    const data = await getJson('/api/activities?days=30&refresh=0');
    const run = (data.activities || [])
      .filter(a => /running/.test(a.activityType?.typeKey || ''))
      .sort((a, b) => String(b.startTimeLocal).localeCompare(String(a.startTimeLocal)))[0];
    if (!run) {
      setRow('last', row({ key: 'last', label: rowLabel('last'), page: 'upcoming', value: appText('Inget pass senaste månaden') }));
      return;
    }
    const kmRun = (run.distance || 0) / 1000;
    const id = Number(run.activityId || run.id);
    const source = run.source === 'strava' ? 'strava' : 'garmin';
    setRow('last', row({
      key: 'last', label: rowLabel('last'), tone: 'calm',
      attrs: Number.isSafeInteger(id) && id > 0
        ? `data-action="open-activity" data-activity-id="${id}" data-activity-source="${source}"`
        : 'data-action="goto" data-page="upcoming"',
      // Tempo på tid i rörelse, som Garmins snittempo; pauser räknas inte.
      value: [`${num(kmRun)} km`, paceText(kmRun > 0 ? (run.movingDuration || run.duration) / kmRun : 0)].filter(Boolean).join(' · '),
      note: dayText(String(run.startTimeLocal).slice(0, 10)),
    }));
  }

  // 80/20 på minuterna för de två senaste ISO-veckorna, så att en ny vecka inte
  // ger ett tal på ett enda pass. Form (TSB) med samma zoner som sidan Intensitet.
  const FORM_ZONES = [
    { to: -30, tone: 'bad', text: 'Mycket trött' }, { to: -10, tone: 'good', text: 'Bygger form' },
    { to: 5, tone: 'calm', text: 'I balans' }, { to: Infinity, tone: 'watch', text: 'Utvilad' },
  ];
  function renderIntensityRows(data) {
    const weeks = (data.weeks || []).slice(-2).filter(w => w.hasZones);
    const total = weeks.reduce((s, w) => s + (w.totalMin || 0), 0);
    const low = total > 0 ? weeks.reduce((s, w) => s + (w.lowMin || 0), 0) / total : null;
    const target = data.target?.low ?? 0.8;
    setRow('split', row({
      key: 'split', label: rowLabel('split'), page: 'intensity',
      tone: low == null ? 'none' : low >= target - 0.05 ? 'good' : low >= target - 0.15 ? 'watch' : 'bad',
      value: low == null ? appText('Ingen data') : appText`${Math.round(low * 100)} % lugnt`,
      note: low == null ? '' : appText('2 veckor'),
    }));
    const tsb = data.load?.summary?.tsb ?? null;
    const zone = tsb == null ? null : FORM_ZONES.find(z => tsb < z.to);
    setRow('form', row({
      key: 'form', label: rowLabel('form'), page: 'intensity', tone: zone?.tone,
      value: tsb == null ? appText('Ingen data') : (tsb > 0 ? '+' : '') + Math.round(tsb),
      note: zone ? appText(zone.text) : '',
    }));
  }

  async function renderPace() {
    const data = await getJson('/api/physiology');
    const vdot = data.vdot?.value ?? null;
    const t = data.zones?.T?.pace || null;
    setRow('pace', row({
      key: 'pace', label: rowLabel('pace'), page: 'physiology', tone: vdot == null ? 'none' : 'calm',
      value: vdot == null ? appText('VDOT saknas') : `VDOT ${num(vdot)}`,
      note: t ? appText`Tröskel ${t.replace('/km', '')}` : '',
    }));
  }

  async function renderSeason() {
    const now = await window.seasonPlanNow?.();
    setRow('season', row({
      key: 'season', label: rowLabel('season'), page: 'planroom', tone: now ? 'calm' : 'none',
      value: now ? now.label : appText('Ingen plan än'),
      note: now ? (now.weekNo ? appText`v ${now.weekNo} av ${now.weeks}` : '') : appText('Sätt ett mål'),
    }));
  }

  async function renderGoal() {
    const data = await getJson('/api/race-predictor');
    if (!data.available) {
      setRow('goal', row({ key: 'goal', label: rowLabel('goal'), page: 'prognosis', value: appText('Ingen prognos ännu') }));
      return;
    }
    const t = data.target;
    const main = data.predictions.find(p => p.key === (t?.distance || 'half')) || data.predictions.find(p => p.key === 'half');
    setRow('goal', row({
      key: 'goal', label: main ? `${rowLabel('goal')} · ${main.label}` : rowLabel('goal'), page: 'prognosis',
      tone: !t ? 'calm' : t.reached ? 'good' : 'watch',
      value: main?.time || '–',
      note: t?.time ? appText`Mål ${t.time}` : '',
    }));
  }

  let loading = null;
  window.loadRunning = () => {
    const root = $('lp-km');
    const how = $('lp-how');
    window.loadPlanCard?.();
    window.loadWeekCard?.();
    if (!root || loading) return loading;
    if (!root.children.length) {
      root.innerHTML = `<span class="st-pass-kicker">${appText('Löpta km')}</span><p class="lp-km-empty">${appText('Laddar…')}</p>`;
    }
    if (how && !how.children.length) {
      how.innerHTML = ROWS.map(([key, , page]) => row({ key, label: rowLabel(key), page, value: appText('Laddar…') })).join('');
    }
    const inten = intensity();
    loading = Promise.all([
      inten.then(data => renderChart(weeklyKm(data)), renderError),
      inten.then(renderIntensityRows, () => { failRow('split'); failRow('form'); }),
      renderLast().catch(() => failRow('last')),
      renderPace().catch(() => failRow('pace')),
      renderSeason().catch(() => failRow('season')),
      renderGoal().catch(() => failRow('goal')),
    ]).finally(() => { loading = null; });
    return loading;
  };
})();
