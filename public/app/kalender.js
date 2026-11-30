// Kalendern i mobilappen: veckokortet under säsongsplanen på Löpning och
// rummet page-calendar med hela kalendern bakåt och framåt.
//
// Varje dag visar planens pass (/api/plan) med utfallet (execution), och
// aktiviteter från klockan som inte hör till något planerat pass. Veckor
// som inte är planerade än visar säsongsplanens mål och nyckelpass
// (/api/season-plan). Ett tryck på ett pass öppnar samma detaljer som i
// resten av appen: openPlanSessionDetails() för planerade pass och
// openActivityDetails() för aktiviteter. Allt är regelbaserat.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 1) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });

  const DAYS = [appText('Mån'), appText('Tis'), appText('Ons'), appText('Tor'), appText('Fre'), appText('Lör'), appText('Sön')];
  const MONTHS = Array.from({ length: 12 }, (_, month) =>
    new Date(2020, month, 1).toLocaleDateString(appLocale, { month: 'short' }).replace('.', ''));
  const KIND = { easy: appText('Lugnt'), run: appText('Löpning'), long: appText('Långpass'), threshold: appText('Tröskel'), interval: appText('Intervaller'),
    race: appText('Lopp'), recovery: appText('Återhämtning'), lift: appText('Styrka'), bike: appText('Cykel'), rest: appText('Vila') };
  const WEEKS_BACK = 12;

  // ─── Datum ────────────────────────────────────────────────────

  const keyOf = d => localDateKey(d);
  function parseKey(key) { const [y, m, d] = key.split('-').map(Number); return new Date(y, m - 1, d); }
  function addDays(key, n) { const d = parseKey(key); d.setDate(d.getDate() + n); return keyOf(d); }
  function mondayOf(key) { const d = parseKey(key); d.setDate(d.getDate() - (d.getDay() + 6) % 7); return keyOf(d); }
  function isoWeekOf(key) { return isoWeekNumber(parseKey(key)); }
  function dayMonth(key) { const d = parseKey(key); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; }
  function range(monday) {
    const a = parseKey(monday), b = parseKey(addDays(monday, 6));
    return a.getMonth() === b.getMonth() ? `${a.getDate()}–${b.getDate()} ${MONTHS[b.getMonth()]}`
      : `${dayMonth(monday)}–${dayMonth(addDays(monday, 6))}`;
  }

  // ─── Data ─────────────────────────────────────────────────────

  let cache = null, cacheAt = 0, pending = null;
  // planflytt.js tömmer cachen när ett pass har flyttats.
  window.invalidateCalendar = () => { cache = null; cacheAt = 0; };
  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }

  async function loadData() {
    if (cache && Date.now() - cacheAt < 60_000) return cache;
    if (pending) return pending;
    pending = Promise.all([
      getJson('/api/plan'),
      getJson(`/api/activities?days=${WEEKS_BACK * 7 + 7}&refresh=0&calendar=1`),
      getJson('/api/season-plan').catch(() => null),
    ]).then(([plan, acts, season]) => {
      cache = build(plan.sessions || [], acts.activities || [], season);
      cacheAt = Date.now();
      return cache;
    }).finally(() => { pending = null; });
    return pending;
  }

  // Bygger en karta dag → { sessions, extras } och vecka → säsongsplanens vecka.
  function build(rawSessions, activities, season) {
    const days = new Map();
    const day = key => days.get(key) || days.set(key, { sessions: [], extras: [] }).get(key);
    const usedActivities = new Set();

    for (const raw of rawSessions) {
      const s = typeof normalizePlanSession === 'function' ? normalizePlanSession(raw) : raw;
      const monday = keyOf(getMondayOfISOWeek(s.week));
      const key = addDays(monday, s.dow || 0);
      if (s.execution?.activityId) usedActivities.add(String(s.execution.activityId));
      day(key).sessions.push(s);
    }
    for (const a of activities) {
      const id = String(a.activityId || a.id || '');
      if (usedActivities.has(id)) continue;
      const type = calendarActivityType(a);
      if (type === 'walk') continue;
      const key = String(a.startTimeLocal || '').slice(0, 10);
      if (key) day(key).extras.push(a);
    }
    for (const entry of days.values()) {
      entry.sessions.sort((a, b) => (a.id || 0) - (b.id || 0));
      // Ett genomfört styrkepass i planen saknar aktivitets-id. Klockans
      // styrkepass samma dag är då samma pass och visas inte en gång till.
      if (entry.sessions.some(s => s.type === 'lift' && (s.status === 'completed' || s.execution))) {
        entry.extras = entry.extras.filter(a => calendarActivityType(a) !== 'lift');
      }
    }

    const seasonWeeks = new Map((season?.weeks || []).map(w => [w.monday, w]));
    return { days, seasonWeeks, season };
  }

  // ─── Rader ────────────────────────────────────────────────────

  const ICON = {
    done: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    missed: '<path d="M7 7l10 10M17 7L7 17"/>',
    planned: '<circle cx="12" cy="12" r="5"/>',
    extra: '<path d="M12 6v12M6 12h12"/>',
  };
  const icon = state => `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.6"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[state] || ICON.planned}</svg>`;

  function sessionState(s, key, todayKey) {
    if (s.status === 'completed' || s.execution) return 'done';
    if (s.status === 'missed' || (key < todayKey && s.status !== 'skipped')) return 'missed';
    if (s.status === 'skipped') return 'missed';
    return 'planned';
  }

  function sessionMeta(s, state) {
    const ex = s.execution || {};
    if (state === 'done') {
      if (ex.discipline === 'strength' || s.type === 'lift') return appText('Styrka · klart');
      return [ex.distanceKm ? num(ex.distanceKm) + ' km' : '', ex.avgPace || '', ex.avgHr ? ex.avgHr + ' bpm' : '']
        .filter(Boolean).join(' · ') || appText('Klart');
    }
    const kind = KIND[s.kind] || KIND[s.type] || appText('Pass');
    const km = s.km ? num(s.km) + ' km' : '';
    if (state === 'missed') return [appText('Missat'), km ? appText`${km} planerat` : kind].join(' · ');
    return [km, kind].filter(Boolean).join(' · ');
  }

  function activityMeta(a) {
    const km = (a.distance || 0) / 1000;
    const min = Math.round((a.duration || a.elapsedDuration || 0) / 60);
    return [km >= 0.5 ? num(km) + ' km' : '', min ? min + ' min' : '', a.averageHR ? Math.round(a.averageHR) + ' bpm' : '']
      .filter(Boolean).join(' · ');
  }

  function item({ state, title, meta, attrs, tone }) {
    return `<button type="button" class="kl-item" data-state="${state}"${tone ? ` data-tone="${tone}"` : ''} ${attrs}>
        <span class="kl-dot">${icon(state)}</span>
        <span class="kl-text"><strong>${esc(title)}</strong><small>${esc(meta)}</small></span>
        <span class="kl-chev" aria-hidden="true">›</span>
      </button>`;
  }

  function dayRow(key, entry, todayKey) {
    const d = parseKey(key);
    const items = [];
    for (const s of entry?.sessions || []) {
      if (s.type === 'rest') continue;
      const state = sessionState(s, key, todayKey);
      items.push(item({
        state, title: s.displayTitle || s.title || KIND[s.type] || appText('Pass'), meta: sessionMeta(s, state),
        tone: s.type === 'lift' ? 'lift' : (s.type === 'run' || s.type === 'race') ? 'quality' : 'easy',
        attrs: `data-kl-session="${esc(s.id)}"`,
      }));
    }
    for (const a of entry?.extras || []) {
      items.push(item({
        state: 'extra', title: a.activityName || appText('Aktivitet'), meta: activityMeta(a),
        attrs: `data-kl-activity="${esc(a.activityId || a.id)}" data-kl-source="${a.source === 'strava' ? 'strava' : 'garmin'}"`,
      }));
    }
    const when = key === todayKey ? ' data-today' : key < todayKey ? ' data-past' : '';
    return `<li class="kl-day"${when}>
        <span class="kl-date"><b>${DAYS[(d.getDay() + 6) % 7]}</b><small>${d.getDate()}</small></span>
        <div class="kl-items">${items.join('') || appMarkup('<span class="kl-rest">Vila</span>')}</div>
      </li>`;
  }

  function weekKm(data, monday) {
    let done = 0, planned = 0;
    for (let i = 0; i < 7; i++) {
      const entry = data.days.get(addDays(monday, i));
      for (const s of entry?.sessions || []) {
        if (s.type !== 'lift' && s.type !== 'rest' && s.type !== 'bike') planned += Number(s.km) || 0;
        if (s.execution?.distanceKm && s.execution.discipline !== 'strength') done += Number(s.execution.distanceKm) || 0;
      }
      for (const a of entry?.extras || []) if (calendarActivityType(a) === 'run') done += (a.distance || 0) / 1000;
    }
    return { done, planned };
  }

  function hasPlan(data, monday) {
    for (let i = 0; i < 7; i++) if (data.days.get(addDays(monday, i))?.sessions.length) return true;
    return false;
  }

  // En vecka som inte är planerad än: säsongsplanens mål och nyckelpass.
  function seasonWeek(sw) {
    const keys = (sw.keySessions || []).map(s => `<li><b>${esc(s.title)}</b><small>${esc(s.detail)}</small></li>`).join('');
    return appMarkup`<div class="kl-season">
        <p>Inte planerad i detalj än. Målet för veckan:</p>
        <div class="kl-season-stats"><span><b>${num(sw.targetKm, 0)} km</b>volym</span><span><b>${num(sw.longRunKm, 0)} km</b>långpass</span>
          ${sw.recovery ? appMarkup('<span><b>Avlastning</b>lättare vecka</span>') : ''}</div>
        ${keys ? `<ul>${keys}</ul>` : ''}
      </div>`;
  }

  function weekBlock(data, monday, todayKey, { head = true } = {}) {
    const sw = data.seasonWeeks.get(monday);
    const { done, planned } = weekKm(data, monday);
    const current = monday === mondayOf(todayKey);
    const planned_ = hasPlan(data, monday);
    const kmText = planned > 0 ? appText`${num(done, 0)} av ${num(planned, 0)} km` : done > 0 ? `${num(done, 0)} km` : '';
    const days = Array.from({ length: 7 }, (_, i) => addDays(monday, i));
    const body = !planned_ && sw && monday > mondayOf(todayKey)
      ? seasonWeek(sw)
      : `<ul class="kl-days">${days.map(key => dayRow(key, data.days.get(key), todayKey)).join('')}</ul>`;
    return `<section class="kl-week"${current ? ' data-current' : ''} data-monday="${monday}">
        ${head ? `<header class="kl-week-head">
          <span class="kl-week-name"><strong>${appText`v. ${isoWeekOf(monday)}`}</strong><small>${esc(range(monday))}</small></span>
          ${sw ? `<span class="kl-phase" data-phase="${esc(sw.phase)}">${esc(sw.phaseLabel)}</span>` : ''}
          ${current ? '<span class="kl-now">Nu</span>' : ''}
          <span class="kl-km">${esc(kmText)}</span>
        </header>` : ''}
        ${body}
      </section>`;
  }

  // ─── Veckokortet på Löpning ───────────────────────────────────
  // Sju rutor på bredden, en per dag. Rutan visar dagens läge (klart, missat,
  // planerat, extra eller vila) och km. Ett tryck på en dag visar dagens pass
  // under remsan, och därifrån öppnas detaljerna.

  let weekData = null;
  let selectedDay = null;

  function dayItems(entry) {
    return [...(entry?.sessions || []).filter(s => s.type !== 'rest'), ...(entry?.extras || [])];
  }

  function daySummary(key, entry, todayKey) {
    const sessions = (entry?.sessions || []).filter(s => s.type !== 'rest');
    const extras = entry?.extras || [];
    const states = sessions.map(s => sessionState(s, key, todayKey));
    let km = 0;
    for (const s of sessions) {
      const st = sessionState(s, key, todayKey);
      if (st === 'done' && s.execution?.distanceKm && s.execution.discipline !== 'strength') km += Number(s.execution.distanceKm) || 0;
      else if (st === 'planned' && s.type !== 'lift') km += Number(s.km) || 0;
    }
    for (const a of extras) if (calendarActivityType(a) === 'run') km += (a.distance || 0) / 1000;
    const state = states.includes('done') ? 'done' : states.includes('planned') ? 'planned'
      : states.includes('missed') ? 'missed' : extras.length ? 'done' : 'rest';
    const main = sessions[0];
    const tone = !main ? (extras.length ? 'extra' : '') : main.type === 'lift' ? 'lift'
      : (main.type === 'run' || main.type === 'race') ? 'quality' : 'easy';
    const onlyLift = sessions.length && sessions.every(s => s.type === 'lift') && !extras.some(a => calendarActivityType(a) === 'run');
    const label = state === 'rest' ? appText('Vila') : onlyLift ? appText('Styrka') : km > 0 ? num(km, km >= 10 ? 0 : 1) : state === 'missed' ? '–' : '';
    return { state, tone, label, unit: !onlyLift && km > 0 ? 'km' : '', count: sessions.length + extras.length };
  }

  function dayCell(key, entry, todayKey) {
    const d = parseKey(key);
    const sum = daySummary(key, entry, todayKey);
    const when = key === todayKey ? ' data-today' : key < todayKey ? ' data-past' : '';
    const sel = key === selectedDay ? ' aria-pressed="true"' : ' aria-pressed="false"';
    return `<button type="button" class="kl-cell" data-kl-day="${key}" data-state="${sum.state}"${sum.tone ? ` data-tone="${sum.tone}"` : ''}${when}${sel}
        aria-label="${DAYS[(d.getDay() + 6) % 7]} ${d.getDate()}: ${sum.state === 'rest' ? appText('Vila') : sum.label + ' ' + sum.unit}">
        <span class="kl-cell-day">${DAYS[(d.getDay() + 6) % 7]}</span>
        <span class="kl-cell-date">${d.getDate()}</span>
        <span class="kl-dot">${sum.state === 'rest' ? '' : icon(sum.state === 'done' && !sum.tone ? 'extra' : sum.state)}</span>
        <span class="kl-cell-km">${esc(sum.label)}${sum.unit ? `<small>${sum.unit}</small>` : ''}</span>
        ${sum.count > 1 ? `<i class="kl-cell-more" aria-hidden="true">${sum.count}</i>` : ''}
      </button>`;
  }

  function renderSelectedDay() {
    const box = $('kl-selected');
    if (!box || !weekData) return;
    const todayKey = keyOf(new Date());
    const entry = weekData.days.get(selectedDay);
    const d = parseKey(selectedDay);
    const name = [appText('Söndag'), appText('Måndag'), appText('Tisdag'), appText('Onsdag'), appText('Torsdag'), appText('Fredag'), appText('Lördag')][d.getDay()];
    box.innerHTML = `<span class="kl-selected-name">${selectedDay === todayKey ? appText('I dag') : name} ${d.getDate()} ${MONTHS[d.getMonth()]}</span>
      ${dayItems(entry).length ? `<div class="kl-items">${dayRow(selectedDay, entry, todayKey).match(/<div class="kl-items">([\s\S]*)<\/div>\s*<\/li>/)[1]}</div>`
        : appMarkup('<span class="kl-rest">Vila. Inget pass planerat.</span>')}`;
  }

  document.addEventListener('click', event => {
    const cell = event.target.closest('[data-kl-day]');
    if (!cell) return;
    selectedDay = cell.dataset.klDay;
    document.querySelectorAll('#lp-week [data-kl-day]').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.klDay === selectedDay)));
    renderSelectedDay();
  });

  window.loadWeekCard = async () => {
    const root = $('lp-week');
    if (!root) return;
    const todayKey = keyOf(new Date());
    const monday = mondayOf(todayKey);
    const head = (km = '') => appMarkup`<header class="kl-card-head">
        <span class="kl-card-title"><span class="st-pass-kicker">Den här veckan</span>
          <small>v. ${isoWeekOf(monday)} · ${esc(range(monday))}${km ? ' · ' + esc(km) : ''}</small></span>
        <button type="button" class="kl-open" data-action="goto" data-page="calendar" aria-label="Öppna hela kalendern">
          <span>Kalender</span><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4"
            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg></button>
      </header>`;
    if (!root.innerHTML.trim()) root.innerHTML = head() + appMarkup('<p class="kl-muted">Laddar veckan…</p>');
    try {
      const data = await loadData();
      const { done, planned } = weekKm(data, monday);
      const km = planned > 0 ? appText`${num(done, 0)} av ${num(planned, 0)} km` : '';
      weekData = data;
      if (!selectedDay || mondayOf(selectedDay) !== monday) selectedDay = todayKey;
      const days = Array.from({ length: 7 }, (_, i) => addDays(monday, i));
      root.innerHTML = head(km)
        + `<div class="kl-strip">${days.map(key => dayCell(key, data.days.get(key), todayKey)).join('')}</div>`
        + '<div class="kl-selected" id="kl-selected" aria-live="polite"></div>';
      renderSelectedDay();
    } catch {
      root.innerHTML = head() + appMarkup('<p class="kl-muted">Veckan kunde inte hämtas.</p>');
    }
  };

  // ─── Rummet: hela kalendern ───────────────────────────────────

  window.loadCalendar = async () => {
    const root = $('kl-weeks');
    if (!root) return;
    if (!root.innerHTML.trim()) root.innerHTML = appMarkup('<p class="kl-muted">Laddar kalendern…</p>');
    try {
      const data = await loadData();
      const todayKey = keyOf(new Date());
      const thisMonday = mondayOf(todayKey);
      const planMondays = [...data.days.keys()].map(mondayOf);
      const seasonMondays = [...data.seasonWeeks.keys()];
      const first = [addDays(thisMonday, -7 * WEEKS_BACK), ...planMondays].sort()[0];
      const last = [thisMonday, ...planMondays, ...seasonMondays].sort().at(-1);
      const firstShown = first < addDays(thisMonday, -7 * WEEKS_BACK) ? addDays(thisMonday, -7 * WEEKS_BACK) : first;
      const mondays = [];
      for (let m = firstShown; m <= last; m = addDays(m, 7)) mondays.push(m);
      const race = data.season?.race;
      $('kl-sub').textContent = race?.date
        ? appText`${WEEKS_BACK} veckor bakåt och fram till ${race.label || appText('loppet')} ${dayMonth(race.date)}`
        : appText`${WEEKS_BACK} veckor bakåt och planen framåt`;
      root.innerHTML = mondays.map(m => weekBlock(data, m, todayKey)).join('');
      const current = root.querySelector('.kl-week[data-current]');
      if (current) {
        const top = current.getBoundingClientRect().top + window.scrollY - 70;
        window.scrollTo(0, Math.max(0, top));
      }
    } catch {
      root.innerHTML = appMarkup('<p class="kl-muted">Kalendern kunde inte hämtas.</p>');
    }
  };

  // ─── Tryck på ett pass ────────────────────────────────────────

  document.addEventListener('click', async event => {
    const el = event.target.closest('[data-kl-session], [data-kl-activity]');
    if (!el) return;
    if (el.dataset.klActivity) {
      openActivityDetails(Number(el.dataset.klActivity), el.dataset.klSource);
      return;
    }
    const id = Number(el.dataset.klSession);
    let index = PLAN_SESSIONS.findIndex(s => s.id === id);
    if (index < 0) { await loadPlan(); index = PLAN_SESSIONS.findIndex(s => s.id === id); }
    if (index >= 0) openPlanSessionDetails(index);
  });
})();
