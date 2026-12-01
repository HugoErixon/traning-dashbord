// Säsongsplanen i mobilappen: kortet under rutorna på Löpning och "rummet"
// (page-planroom) med faserna fram till loppet.
//
// Data från /api/season-plan (säsongsplanen som planmotorn räknar fram:
// fas, km-mål, långpass, nyckelpass och avlastning per vecka). Allt är
// regelbaserat. Kortet ritas av window.loadPlanCard() (anropas från
// lopning.js) och rummet av window.loadPlanRoom() (anropas från goto()).
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 0) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });

  const PHASE_ORDER = ['base', 'build', 'specific', 'sharpen', 'taper', 'race'];
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  const DIST = { '5k': '5 km', '10k': '10 km', half: appText('Halvmaraton'), marathon: appText('Maraton') };

  function shortDate(iso, withYear = false) {
    const [y, m, d] = String(iso).split('-').map(Number);
    return `${d} ${MONTHS[m - 1]}${withYear ? ' ' + y : ''}`;
  }

  function clock(sec) {
    if (!sec) return '';
    const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = Math.round(sec % 60);
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }

  let cache = null;
  let cacheAt = 0;
  async function seasonPlan() {
    if (cache && Date.now() - cacheAt < 60_000) return cache;
    const res = await fetch('/api/season-plan');
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    cache = data; cacheAt = Date.now();
    return data;
  }

  // Skalet från planmotorn: varje vecka till loppet med sina pass, tempon bara
  // för veckan man är i. Saknas det (äldre server) ritas rummet som förut.
  let skelCache = null;
  let skelAt = 0;
  async function skeletonPlan() {
    if (skelCache && Date.now() - skelAt < 60_000) return skelCache;
    try {
      const res = await fetch('/api/training-plan/skeleton');
      const data = await res.json().catch(() => ({}));
      skelCache = res.ok && data.available ? data : null;
    } catch { skelCache = null; }
    skelAt = Date.now();
    return skelCache;
  }
  window.invalidatePlanRoom = () => { cache = null; skelCache = null; };

  const DAY_SHORT = dow => [appText('Mån'), appText('Tis'), appText('Ons'), appText('Tor'), appText('Fre'), appText('Lör'), appText('Sön')][dow] || '';
  const QUALITY_KINDS = new Set(['subt_short', 'subt_long', 'threshold', 'vo2', 'speed', 'hills', 'race_pace', 'long_mp', 'race']);
  const runsOf = w => (w?.sessions || []).filter(s => s.type !== 'lift');

  // En kommande vecka: dag och pass, inga tempon (de sätts när veckan börjar).
  function weekPasses(sk) {
    const runs = runsOf(sk);
    if (!runs.length) return '';
    const lifts = (sk.sessions || []).filter(s => s.type === 'lift').length;
    return `<span class="pr-week-pass">${runs.map(s =>
      `<span${QUALITY_KINDS.has(s.kind) ? ' data-q' : s.kind?.startsWith('long') ? ' data-long' : ''}><b>${esc(DAY_SHORT(s.dow))}</b> ${esc(s.title)}</span>`).join('')}${
      lifts ? appMarkup`<span class="pr-week-lift">+ ${lifts} styrka</span>` : ''}</span>`;
  }

  // Veckan man är i: passen med tempon, och varför tempona är som de är.
  function currentWeek(sk, skel) {
    const runs = runsOf(sk);
    if (!runs.length) return '';
    const a = skel?.adapt;
    const step = a?.step ? ` (${a.step > 0 ? '+' : '−'}${num(Math.abs(a.step), 1)})` : '';
    const adapt = a ? appMarkup`<p class="pr-adapt"><b>Tempona: VDOT ${num(a.vdot, 1)}</b>${step} · ${esc(a.reason)}</p>` : '';
    return appMarkup`<div class="pr-keys pr-now"><h4>Veckans pass</h4>${adapt}<ul>${runs.map(s =>
      `<li data-kind="${esc(s.kind?.startsWith('long') ? 'long' : QUALITY_KINDS.has(s.kind) ? 'q' : 'easy')}"><b>${esc(DAY_SHORT(s.dow))} · ${esc(s.title)}</b>${
        s.detail ? `<small>${esc(s.detail)}</small>` : ''}</li>`).join('')}</ul></div>`;
  }

  // Veckor i följd med samma fas blir en fas.
  function phasesOf(weeks) {
    const out = [];
    for (const w of weeks) {
      const last = out.at(-1);
      if (last && last.key === w.phase) last.weeks.push(w);
      else out.push({ key: w.phase, label: w.phaseLabel || w.phase, weeks: [w] });
    }
    const currentIdx = out.findIndex(p => p.weeks.some(w => w.current));
    out.forEach((p, i) => {
      p.state = currentIdx < 0 ? (p.weeks.every(w => w.past) ? 'done' : 'next')
        : i < currentIdx ? 'done' : i === currentIdx ? 'now' : 'next';
      p.weekNo = p.weeks.findIndex(w => w.current) + 1;
      const km = p.weeks.map(w => w.targetKm || 0);
      p.kmMin = Math.min(...km); p.kmMax = Math.max(...km);
      p.longMax = Math.max(...p.weeks.map(w => w.longRunKm || 0));
      p.recovery = p.weeks.filter(w => w.recovery).length;
    });
    return out;
  }

  // Remsan: en bit per vecka i fasens färg. Avlastningsveckor är ljusare,
  // passerade veckor dämpade och veckan nu har en markering.
  function strip(weeks, big = false) {
    return `<div class="pr-strip${big ? ' pr-strip-big' : ''}" aria-hidden="true">${weeks.map(w =>
      `<i data-phase="${esc(w.phase)}"${w.current ? ' data-now' : ''}${w.past ? ' data-past' : ''}${w.recovery ? ' data-rec' : ''}></i>`).join('')}</div>`;
  }

  const FLAG = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/></svg>';

  // ─── Kortet på Löpning ────────────────────────────────────────

  function renderCard(data) {
    const root = $('lp-plan');
    if (!root) return;
    const weeks = data?.weeks || [];
    if (!data?.available || !weeks.length) {
      root.innerHTML = appMarkup`<span class="st-pass-kicker">Säsongsplanen</span>
        <span class="st-pass-row"><span class="st-pass-icon" data-tone="rest">${FLAG}</span>
          <span class="st-pass-text"><strong>Ingen plan än</strong><small>Sätt ett mål för att få en plan med faser</small></span>
          <span class="st-chev" aria-hidden="true">›</span></span>`;
      return;
    }
    const phases = phasesOf(weeks);
    const now = phases.find(p => p.state === 'now') || phases[0];
    const race = data.race || {};
    const left = race.weeksLeft != null ? appText`${race.weeksLeft} v kvar till loppet` : '';
    root.innerHTML = appMarkup`
      <span class="st-pass-kicker">Säsongsplanen</span>
      <span class="st-pass-row">
        <span class="st-pass-icon pr-icon" data-phase="${esc(now.key)}">${FLAG}</span>
        <span class="st-pass-text">
          <strong>${esc(now.label)}</strong>
          <small>${esc([now.weekNo ? appText`Vecka ${now.weekNo} av ${now.weeks.length}` : '', left].filter(Boolean).join(' · '))}</small>
        </span>
        <span class="st-chev" aria-hidden="true">›</span>
      </span>
      ${strip(weeks)}
      <span class="pr-legend">${phases.map(p =>
        `<span data-phase="${esc(p.key)}"${p.state === 'now' ? ' data-now' : ''}>${esc(p.label)}</span>`).join('')}</span>`;
  }

  window.loadPlanCard = async () => {
    const root = $('lp-plan');
    if (!root) return;
    if (!root.innerHTML.trim()) root.innerHTML = appMarkup('<span class="st-pass-kicker">Säsongsplanen</span><small class="pr-muted">Laddar…</small>');
    try { renderCard(await seasonPlan()); }
    catch { root.innerHTML = appMarkup('<span class="st-pass-kicker">Säsongsplanen</span><small class="pr-muted">Kunde inte hämtas.</small>'); }
  };

  // ─── Rummet ───────────────────────────────────────────────────

  function weekRow(w, sk) {
    const tags = [
      w.current ? '<em data-tone="now">Nu</em>' : '',
      w.recovery ? appMarkup('<em>Avlastning</em>') : '',
      w.holiday ? appMarkup('<em>Helgdagar</em>') : '',
    ].join('');
    const done = (w.past || w.current) && w.actualKm
      ? `<span class="pr-week-done">${num(w.actualKm)} av ${num(w.targetKm)} km</span>` : `<span>${num(w.targetKm)} km</span>`;
    return appMarkup`<li class="pr-week"${w.current ? ' data-now' : ''}${w.past ? ' data-past' : ''}>
        <span class="pr-week-name"><b>v. ${esc(w.isoWeek)}</b><small>${esc(shortDate(w.monday))}</small></span>
        <span class="pr-week-tags">${tags}</span>
        <span class="pr-week-km">${done}<small>långpass ${num(w.longRunKm)} km</small></span>
        ${w.recoveryNote ? `<small class="pr-week-why">${esc(appText('Avlastning: ') + w.recoveryNote)}</small>` : ''}
        ${sk && !w.past && !w.current ? weekPasses(sk) : ''}
      </li>`;
  }

  function keySessions(w) {
    if (!w?.keySessions?.length) return '';
    return appMarkup`<div class="pr-keys"><h4>Veckans nyckelpass</h4><ul>${w.keySessions.map(s =>
      `<li data-kind="${esc(s.kind)}"><b>${esc(s.title)}</b><small>${esc(s.detail)}</small></li>`).join('')}</ul>
      ${w.strength?.text ? `<p class="pr-strength"><b>Styrka:</b> ${esc(w.strength.text)}</p>` : ''}</div>`;
  }

  function phaseCard(p, skel) {
    const byWeek = new Map((skel?.weeks || []).map(w => [w.week, w]));
    const first = p.weeks[0], last = p.weeks.at(-1);
    const chip = p.state === 'now' ? appText`Nu · vecka ${p.weekNo} av ${p.weeks.length}` : p.state === 'done' ? appText('Klar') : appText`Från ${shortDate(first.monday)}`;
    const km = p.kmMin === p.kmMax ? `${num(p.kmMax)} km/v` : `${num(p.kmMin)}–${num(p.kmMax)} km/v`;
    const stats = [
      `<span><b>${km}</b>volym</span>`,
      appMarkup`<span><b>${num(p.longMax)} km</b>längsta långpass</span>`,
      `<span><b>${p.weeks.length}</b>${p.weeks.length === 1 ? appText('vecka') : appText('veckor')}</span>`,
    ].join('');
    const current = p.weeks.find(w => w.current);
    return `<details class="sd-card pr-phase" data-phase="${esc(p.key)}" data-state="${p.state}"${p.state === 'now' ? ' open' : ''}>
        <summary>
          <span class="pr-phase-head">
            <i class="pr-dot"></i>
            <span class="pr-phase-name"><strong>${esc(p.label)}</strong>
              <small>v. ${esc(first.isoWeek)}${p.weeks.length > 1 ? '–' + esc(last.isoWeek) : ''} · ${esc(shortDate(first.monday))}–${esc(shortDate(addDays(last.monday, 6)))}</small></span>
            <span class="pr-chip">${esc(chip)}</span>
          </span>
          <span class="pr-aim">${esc(first.aim || '')}</span>
          <span class="pr-stats">${stats}</span>
        </summary>
        ${current && byWeek.has(current.week) ? currentWeek(byWeek.get(current.week), skel) : keySessions(current)}
        <ul class="pr-weeks">${p.weeks.map(w => weekRow(w, byWeek.get(w.week))).join('')}</ul>
      </details>`;
  }

  function addDays(iso, n) {
    const [y, m, d] = String(iso).split('-').map(Number);
    const dt = new Date(y, m - 1, d + n);
    return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
  }

  function renderRoom(data, skel) {
    const head = $('pr-head'), map = $('pr-map'), list = $('pr-phases');
    if (!head || !map || !list) return;
    const weeks = data?.weeks || [];
    if (!data?.available || !weeks.length) {
      head.innerHTML = appMarkup('<span class="sd-kicker">Säsongsplanen</span><h2>Ingen plan än</h2><p>Sätt ett mål under Mot målet så bygger Trainyze en plan med faser fram till loppet.</p>');
      map.hidden = true; list.innerHTML = '';
      return;
    }
    const race = data.race || {};
    const phases = phasesOf(weeks);
    const facts = [
      race.date ? shortDate(race.date, true) : '',
      DIST[race.distance] || race.distance || '',
      race.goalSeconds ? appText`mål ${clock(race.goalSeconds)}` : '',
    ].filter(Boolean).join(' · ');
    const style = skel?.style;
    const chosen = style?.styles?.find(s => s.key === style.selected);
    head.innerHTML = appMarkup`<span class="sd-kicker">Säsongsplanen</span>
      <h2>${esc(race.label || appText('Loppet'))}</h2>
      <p>${esc(facts)}</p>
      ${style ? appMarkup`<button type="button" class="pr-style" data-action="goto" data-page="upcoming">
        <span>Upplägg</span><b>${esc(chosen ? chosen.label : appText('Efter din profil'))}</b><i aria-hidden="true">›</i></button>` : ''}`;

    map.hidden = false;
    map.innerHTML = appMarkup`
      <div class="pr-map-top">
        <span class="pr-big">${race.weeksLeft ?? '–'}<small>veckor kvar</small></span>
        <span class="pr-big">${num(data.peakKm)}<small>km/v på toppen</small></span>
        <span class="pr-big">${data.vdot ? num(data.vdot, 1) : '–'}<small>VDOT nu</small></span>
      </div>
      ${strip(weeks, true)}
      <span class="pr-legend">${phases.map(p =>
        `<span data-phase="${esc(p.key)}"${p.state === 'now' ? ' data-now' : ''}>${esc(p.label)} · ${p.weeks.length} v</span>`).join('')}</span>`;

    list.innerHTML = phases.map(p => phaseCard(p, skel)).join('');
  }

  window.loadPlanRoom = async () => {
    const list = $('pr-phases');
    if (list && !list.innerHTML.trim()) list.innerHTML = appMarkup('<p class="pr-muted">Laddar planen…</p>');
    try {
      const [data, skel] = await Promise.all([seasonPlan(), skeletonPlan()]);
      renderRoom(data, skel);
    }
    catch { if (list) list.innerHTML = appMarkup('<p class="pr-muted">Planen kunde inte hämtas.</p>'); }
  };

  // Planens fasordning används inte för att sortera (servern skickar veckorna i
  // ordning), men exporteras för den som vill färga något efter fas.
  window.PLAN_PHASE_ORDER = PHASE_ORDER;
})();
