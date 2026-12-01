// Styrka-fliken i mobilappen: styrkeutvecklingen överst, nästa styrkepass,
// "Hur det går" och rummen:
//   Nästa pass → page-stpass       passet med övningarna och loggningen set för set
//   Veckan     → page-stprogram    veckans program (pass A/B med vikter)
//   Senast     → page-stlog        de loggade passen
//   Volym      → page-stprogress   volym per vecka och utvecklingen per övning
//   Rekord     → page-strecords    rekord och bästa lyft per övning
//
// Data: /api/strength/overview (loggade pass, e1RM, rekord, styrkeindex), /api/strength/program
// (veckans pass från planmotorn) och /api/season-plan (antal styrkepass i veckan).
// Allt är regelbaserat. Själva loggningen (#st-log) ritas av app.js, på passidan.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value);
  const num = (value, digits = 0) => ok(value) ? Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits }) : '–';
  const shortDate = iso => new Date(iso + 'T12:00').toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });
  const weekday = iso => new Date(iso + 'T12:00').toLocaleDateString(appLocale, { weekday: 'short' });
  const daysBetween = (a, b) => Math.round((new Date(b + 'T12:00') - new Date(a + 'T12:00')) / 86400000);
  const shortTitle = title => String(title || '').replace(/^(?:Styrka|Strength) [A-Z] · /, '');
  const LOAD = { heavy: appText('Tungt'), moderate: appText('Måttligt'), light: appText('Lätt'), maintenance: appText('Underhåll'), none: appText('Vila') };

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }

  let cache = null, cacheAt = 0, pending = null;
  async function data() {
    if (cache && Date.now() - cacheAt < 60_000) return cache;
    if (pending) return pending;
    pending = Promise.all([
      getJson('/api/strength/overview?days=90'),
      getJson('/api/strength/program').catch(() => null),
      getJson('/api/season-plan').catch(() => null),
    ]).then(([overview, program, season]) => {
      const today = overview.today || localDateKey(new Date());
      const d = new Date(today + 'T12:00');
      d.setDate(d.getDate() - (d.getDay() + 6) % 7);
      const monday = localDateKey(d);
      const thisWeek = (overview.sessions || []).filter(s => s.date >= monday);
      const seasonWeek = (season?.weeks || []).find(w => w.current);
      const target = seasonWeek?.strength?.sessions ?? program?.sessions?.length ?? 2;
      cache = { overview, program, seasonWeek, today, monday, thisWeek, target, next: nextSession(program, overview, thisWeek) };
      cacheAt = Date.now();
      return cache;
    }).finally(() => { pending = null; });
    return pending;
  }

  // Nästa pass i programmet: identifiera vilket programpass som gjordes senast
  // (inklusive dagens loggade pass) och välj nästa i turordningen, annars det som gjordes längst sedan.
  function nextSession(program, overview, thisWeek) {
    const sessions = program?.sessions || [];
    if (sessions.length <= 1) return sessions[0] || null;

    const norm = name => String(name || '').trim().toLowerCase();
    const exSets = sessions.map(s => new Set((s.exercises || []).map(e => norm(e.exercise)).filter(Boolean)));
    const exCount = new Map();
    for (const set of exSets) {
      for (const name of set) exCount.set(name, (exCount.get(name) || 0) + 1);
    }

    const logged = overview?.sessions || [];
    const latestDate = logged.reduce((max, s) => (s.date && s.date > max ? s.date : max), '');
    if (latestDate) {
      const latestEx = new Set();
      for (const s of logged) {
        if (s.date !== latestDate) continue;
        for (const r of s.rows || []) {
          const n = norm(r.exercise);
          if (n) latestEx.add(n);
        }
      }
      if (latestEx.size) {
        let bestIdx = -1, bestScore = 0, tied = false;
        exSets.forEach((set, idx) => {
          let score = 0;
          for (const n of latestEx) {
            if (set.has(n)) score += (exCount.get(n) || 1) === 1 ? 2 : 1;
          }
          if (score > bestScore) { bestScore = score; bestIdx = idx; tied = false; }
          else if (score > 0 && score === bestScore) { tied = true; }
        });
        if (bestIdx >= 0 && !tied) {
          return sessions[(bestIdx + 1) % sessions.length];
        }
      }
    }

    const lastByEx = new Map();
    for (const s of logged) {
      if (!s.date) continue;
      for (const r of s.rows || []) {
        const n = norm(r.exercise);
        if (n && s.date > (lastByEx.get(n) || '')) lastByEx.set(n, s.date);
      }
    }
    const latestForSession = (s, idx) => {
      let best = '';
      for (const e of s.exercises || []) {
        const n = norm(e.exercise);
        const loggedDate = (n && lastByEx.get(n)) || '';
        const cand = e.lastDate && e.lastDate > loggedDate ? e.lastDate : loggedDate;
        if (cand > best && ((exCount.get(n) || 1) === 1 || !best)) best = cand;
      }
      return best;
    };
    const dates = sessions.map((s, idx) => latestForSession(s, idx));
    if (dates.every(d => d === dates[0]) && (thisWeek?.length || 0) > 0) {
      return sessions[thisWeek.length % sessions.length];
    }
    let oldestIdx = 0;
    for (let i = 1; i < sessions.length; i++) {
      if (dates[i].localeCompare(dates[oldestIdx]) < 0) oldestIdx = i;
    }
    return sessions[oldestIdx];
  }

  // ─── Styrkeutvecklingen ───────────────────────────────────────
  // Indexet räknas i servern (strength_overview.strength_index): medianen av
  // hur mycket starkare varje lyft är än i periodens början.

  const DEV_PERIODS = [[90, appText('3 mån')], [180, appText('6 mån')]];
  let devDays = 180;
  const devCache = new Map();
  const signed = (n, digits = 0) => !ok(n) ? '–' : (n > 0 ? '+' : n < 0 ? '−' : '±') + num(Math.abs(n), digits);
  const changeTone = n => !ok(n) ? 'none' : n >= 2 ? 'good' : n <= -2 ? 'watch' : 'none';

  function devChart(weeks) {
    if (weeks.length < 2) return '';
    const W = 320, H = 70, pad = 4;
    const vals = weeks.map(w => w.change);
    const lo = Math.min(-5, ...vals), hi = Math.max(5, ...vals);
    const x = i => i / (weeks.length - 1) * W;
    const y = v => pad + (1 - (v - lo) / (hi - lo)) * (H - 2 * pad);
    const pts = weeks.map((w, i) => `${x(i).toFixed(1)},${y(w.change).toFixed(1)}`);
    const last = weeks.length - 1;
    return `<svg class="sy-dev-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="sy-dev-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0"/><stop offset="1"/></linearGradient></defs>
      <line class="sy-dev-zero" x1="0" x2="${W}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}"/>
      <path class="sy-dev-area" d="M${pts.join('L')}L${W} ${H}L0 ${H}Z"/>
      <polyline class="sy-dev-line" points="${pts.join(' ')}"/>
      <circle class="sy-dev-dot" cx="${x(last).toFixed(1)}" cy="${y(weeks[last].change).toFixed(1)}" r="3.5"/></svg>`;
  }

  function renderDev(index, today) {
    const root = $('sy-dev');
    if (!root) return;
    const toggle = `<span class="sd-seg sy-dev-seg" role="group">${DEV_PERIODS.map(([days, label]) =>
      `<button type="button" data-days="${days}" aria-pressed="${days === devDays}">${esc(label)}</button>`).join('')}</span>`;
    const head = `<span class="sy-dev-head"><span class="st-pass-kicker">${esc(appText('Styrkeutveckling'))}</span>${toggle}</span>`;
    if (!index) {
      root.innerHTML = head + `<p class="st-goal-empty">${esc(appText('Logga samma övning med vikt minst två gånger, så syns utvecklingen här.'))}</p>`;
    } else {
      const period = DEV_PERIODS.find(([d]) => d === devDays)[1];
      const change = Math.round(index.change);
      const verdict = change >= 2 ? appText`starkare än för ${period} sedan` : change <= -2 ? appText`svagare än för ${period} sedan` : appText`som för ${period} sedan`;
      const peak = index.peak && index.peak.change - index.change >= 3
        ? `<span class="st-goal-trend" data-tone="watch">${esc(appText`Topp ${signed(Math.round(index.peak.change))} % v.${isoWeekNumber(new Date(index.peak.weekStart + 'T12:00'))}`)}</span>` : '';
      const lifts = (index.keyLifts || []).map(l => {
        const stale = daysBetween(l.date, today) > 30;
        const trend = stale ? `<small>${esc(shortDate(l.date))}</small>`
          : `<small data-tone="${changeTone(l.change)}">${ok(l.change) && Math.abs(l.change) >= 1 ? (l.change > 0 ? '↑ ' : '↓ ') + num(Math.abs(l.change)) + ' %' : '→'}</small>`;
        return `<span class="sy-lift"><small>${esc(appText(l.exercise))}</small><b>${num(l.current)} <i>kg</i></b>${trend}</span>`;
      }).join('');
      root.innerHTML = `${head}
        <span class="st-goal-row"><span class="st-goal-now">
          <strong data-tone="${changeTone(change)}">${signed(change)} %</strong>
          <small>${esc(verdict)} · ${esc(appText`${index.lifts} lyft`)}</small>${peak}
        </span></span>
        ${devChart(index.weeks || [])}
        ${lifts ? `<span class="sy-lifts">${lifts}</span>` : ''}`;
    }
    root.querySelectorAll('.sy-dev-seg button').forEach(btn => btn.addEventListener('click', event => {
      event.stopPropagation();
      if (Number(btn.dataset.days) === devDays) return;
      devDays = Number(btn.dataset.days);
      loadDev(today);
    }));
  }

  async function loadDev(today) {
    try {
      if (!devCache.has(devDays)) devCache.set(devDays, getJson(`/api/strength/overview?days=${devDays}`));
      const data = await devCache.get(devDays);
      renderDev(data.index, today || data.today);
    } catch {
      devCache.delete(devDays);
      $('sy-dev').innerHTML = `<span class="st-pass-kicker">${esc(appText('Styrkeutveckling'))}</span><p class="st-goal-empty">${esc(appText('Styrkedatan kunde inte hämtas.'))}</p>`;
    }
  }

  // ─── Hur det går ──────────────────────────────────────────────

  const icon = path => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  const ICONS = {
    week: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    last: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    volume: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    records: '<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4"/><path d="M12 13v4M8 20h8"/>',
  };

  function howRow({ key, page, label, value, note, tone }) {
    return `<button type="button" class="sy-how-row" data-action="goto" data-page="${page}" data-tone="${tone || 'none'}">
      <span class="sy-how-icon">${icon(ICONS[key])}</span>
      <span class="sy-how-text"><small>${esc(label)}</small><b>${value}</b></span>
      <span class="sy-how-note">${esc(note || '')}</span><span class="st-chev" aria-hidden="true">›</span></button>`;
  }

  function renderHow(d) {
    const done = d.thisWeek.length;
    const lastDate = d.overview.summary?.lastDate;
    const since = lastDate ? daysBetween(lastDate, d.today) : null;
    const weeks = d.overview.weeks || [];
    const vol4 = weeks.slice(-4).reduce((s, w) => s + (w.volume || 0), 0);
    const volPrev = weeks.slice(-8, -4).reduce((s, w) => s + (w.volume || 0), 0);
    const records = (d.overview.records || []).slice().sort((a, b) => b.date.localeCompare(a.date));
    const dots = Array.from({ length: Math.max(d.target, done) }, (_, i) => `<i data-on="${i < done}"></i>`).join('');
    $('sy-how').innerHTML = [
      howRow({ key: 'week', page: 'stprogram', label: appText('Veckan'),
        value: `${esc(appText`${done} av ${d.target} pass`)} <span class="sy-dots">${dots}</span>`,
        tone: done >= d.target ? 'good' : done ? 'calm' : 'none', note: done >= d.target ? appText('Klart') : '' }),
      howRow({ key: 'last', page: 'stlog', label: appText('Senaste passet'),
        // Styrka två gånger i veckan: upp till 4 dagar emellan är i fas, över 8 är ett glapp.
        tone: since == null ? 'none' : since <= 4 ? 'good' : since <= 8 ? 'watch' : 'bad',
        value: esc(since == null ? appText('Inget pass än') : since === 0 ? appText('I dag') : since === 1 ? appText('I går') : appText`${since} dagar sedan`) }),
      howRow({ key: 'volume', page: 'stprogress', label: appText('Volym 4 veckor'),
        tone: !vol4 ? 'none' : vol4 >= volPrev ? 'good' : 'watch',
        value: esc(appText`${num(vol4 / 1000, 1)} ton`),
        note: volPrev ? `${vol4 >= volPrev ? '↑' : '↓'} ${num(Math.abs(vol4 - volPrev) / 1000, 1)} t` : '' }),
      howRow({ key: 'records', page: 'strecords', label: appText('Rekord 90 dagar'), tone: records.length ? 'good' : 'none',
        value: esc(String(records.length)), note: records[0] ? appText(records[0].exercise) : '' }),
    ].join('');
  }

  function renderNext(d) {
    const root = $('sy-next');
    const s = d.next;
    const doneWeek = d.thisWeek.length >= d.target;
    const load = LOAD[d.program?.load] || '';
    root.innerHTML = `
      <span class="st-pass-kicker">${doneWeek ? appText('Veckans styrka är klar') : appText('Nästa styrkepass')}</span>
      <span class="st-pass-row">
        <span class="st-pass-icon" data-tone="${doneWeek ? 'good' : 'quality'}">${icon(doneWeek ? '<path d="M5 12.5l4.5 4.5L19 7.5"/>'
          : '<path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/>')}</span>
        <span class="st-pass-text">
          <strong>${esc(doneWeek ? appText`${d.thisWeek.length} av ${d.target} pass gjorda` : shortTitle(s?.title) || appText('Inget program än'))}</strong>
          <small>${esc(doneWeek ? appText('Vill du köra ett extra pass? Tryck här.') : [s ? appText`${s.exercises.length} övningar` : '', load].filter(Boolean).join(' · '))}</small>
        </span>
        <span class="st-chev" aria-hidden="true">›</span>
      </span>`;
  }

  window.invalidateStrengthTab = () => { cache = null; cacheAt = 0; devCache.clear(); };

  window.loadStrengthTab = async () => {
    if (!$('sy-how')) return;
    loadDev();
    try {
      const d = await data();
      renderHow(d);
      renderNext(d);
    } catch {
      $('sy-how').innerHTML = appMarkup('<p class="sy-muted">Styrkedatan kunde inte hämtas.</p>');
    }
  };

  // ─── Rummen ───────────────────────────────────────────────────

  const card = (title, body, cls = '') => `<section class="sd-card sy-card ${cls}">${title ? `<h3 class="sd-title">${esc(title)}</h3>` : ''}${body}</section>`;
  const stat = (value, label, tone) => `<span class="sy-stat"${tone ? ` data-tone="${tone}"` : ''}><b>${value}</b><small>${esc(label)}</small></span>`;

  const CONF = { high: appText('Säker'), medium: appText('Ungefärlig'), caution: appText('Försiktigt'), none: appText('Ny vikt'), planned: appText('Enligt plan') };

  function renderProgram(d) {
    const p = d.program;
    if (!p?.sessions?.length) { $('sy-program').innerHTML = card('', appMarkup('<p class="sy-muted">Inget styrkeprogram den här veckan.</p>')); return; }
    const hero = card('', appMarkup`<div class="sy-hero">
        <span class="sy-hero-big">${d.thisWeek.length}<small>/${d.target}</small></span>
        <span class="sy-hero-text"><b>pass gjorda i veckan</b><small>${esc([p.phase, LOAD[p.load]].filter(Boolean).join(' · '))}</small></span>
      </div>
      ${p.niggleAreas?.length ? appMarkup`<p class="sy-note" data-tone="watch">Hänsyn till: ${esc(p.niggleAreas.join(', '))}</p>` : ''}`, 'sy-hero-card');
    const sessions = p.sessions.map(s => card('', `
        <header class="sy-session-head"><span class="sy-key">${esc(s.key)}</span>
          <span><strong>${esc(shortTitle(s.title))}</strong></span>
          ${s === d.next && d.thisWeek.length < d.target ? appMarkup('<em class="sy-chip" data-tone="good">Nästa</em>') : ''}</header>
        <ul class="sy-ex">${s.exercises.map(e => `<li>
            <span class="sy-ex-name"><b>${esc(appText(e.exercise))}</b></span>
            <span class="sy-ex-dose"><b>${e.sets}×${e.reps}</b><small>${ok(e.weight) ? num(e.weight, 1) + ' kg' : esc(CONF[e.confidence] || '')}</small></span>
          </li>`).join('')}</ul>`)).join('');
    $('sy-program').innerHTML = hero + sessions;
  }

  // Rader för samma övning i ett pass slås ihop till en rad.
  function grouped(rows) {
    const map = new Map();
    for (const r of rows || []) {
      const key = r.exercise;
      const part = `${r.sets}×${r.reps}${ok(r.weight) && r.weight > 0 ? ' @ ' + num(r.weight, 1) : ''}`;
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(part);
    }
    return [...map].map(([ex, parts]) => `<li><span>${esc(ex)}</span><b>${esc(parts.join(', '))}</b></li>`).join('');
  }

  function renderLog(d) {
    const sessions = d.overview.sessions || [];
    const s = d.overview.summary || {};
    $('sy-log').innerHTML = card('', `<div class="sy-stats">
        ${stat(num(s.sessions), appText('pass, 90 dagar'))}${stat(num(s.sets), appText('set'))}${stat(`${num((s.volume || 0) / 1000, 1)} <small>${appText('ton')}</small>`, appText('volym'))}
      </div>`, 'sy-hero-card')
      + (sessions.length ? sessions.map(x => card('', appMarkup`
          <header class="sy-log-head"><span><strong>${esc(weekday(x.date))} ${esc(shortDate(x.date))}</strong>
            <small>${daysBetween(x.date, d.today)} dagar sedan</small></span>
            <span class="sy-log-sum">${num(x.sets)} set · ${num(x.volume / 1000, 1)} ton</span></header>
          <ul class="sy-rows">${grouped(x.rows)}</ul>`)).join('')
        : card('', appMarkup('<p class="sy-muted">Inga loggade styrkepass de senaste 90 dagarna.</p>')));
  }

  function spark(series) {
    const pts = (series || []).filter(p => ok(p.e1rm));
    if (pts.length < 2) return '';
    const vals = pts.map(p => p.e1rm), lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const line = pts.map((p, i) => `${(i / (pts.length - 1) * 60).toFixed(1)},${(18 - (p.e1rm - lo) / span * 16).toFixed(1)}`).join(' ');
    return `<svg class="sy-spark" viewBox="0 0 60 20" preserveAspectRatio="none" aria-hidden="true"><polyline points="${line}"/></svg>`;
  }

  function renderProgress(d) {
    const weeks = d.overview.weeks || [];
    const max = Math.max(1, ...weeks.map(w => w.volume || 0));
    const s = d.overview.summary || {};
    const trend = (now, before) => !before ? '' : now >= before ? 'good' : 'watch';
    const bars = appMarkup`<div class="sy-bars">${weeks.map(w => `<span class="sy-bar" title="${esc(shortDate(w.weekStart))}">
        <i style="height:${Math.max(w.volume ? 6 : 2, w.volume / max * 100)}%"${w.volume ? '' : ' data-empty'}></i></span>`).join('')}</div>
      <div class="sy-bars-foot"><span>${esc(shortDate(weeks[0]?.weekStart || d.today))}</span><span>denna vecka</span></div>`;
    const exercises = (d.overview.exercises || []).filter(e => e.weighted).sort((a, b) => (b.best || 0) - (a.best || 0));
    $('sy-progress').innerHTML = [
      card(appText('Volym per vecka'), appMarkup`${bars}<div class="sy-stats" style="margin-top:12px">
        ${stat(num(s.sessions), appText`pass · förra perioden ${num(s.previousSessions)}`, trend(s.sessions, s.previousSessions))}
        ${stat(num(s.sets), appText`set · förra ${num(s.previousSets)}`, trend(s.sets, s.previousSets))}
        ${stat(num((s.volume || 0) / 1000, 1) + ' <small>t</small>', appText`volym · förra ${num((s.previousVolume || 0) / 1000, 1)} t`, trend(s.volume, s.previousVolume))}
      </div><p class="sy-note">Perioden är de senaste 90 dagarna mot de 90 dagarna före. Volym = set × reps × vikt.</p>`),
      card(appText('Styrka per övning'), exercises.length ? appMarkup`<ul class="sy-prog">${exercises.map(e => appMarkup`<li>
          <span class="sy-ex-name"><b>${esc(appText(e.exercise))}</b><small>Senast ${esc(e.last?.label || '')}</small></span>
          ${spark(e.series)}
          <span class="sy-ex-dose"><b>${num(e.current, 1)} kg</b><small>bäst ${num(e.best, 1)}${ok(e.change) && e.change ? ` · ${e.change > 0 ? '+' : ''}${num(e.change, 1)} %` : ''}</small></span>
        </li>`).join('')}</ul><p class="sy-note">Talen är uppskattat max för en repetition (e1RM, Epleys formel) ur ditt tyngsta set.</p>`
        : appMarkup('<p class="sy-muted">Inga övningar med vikt loggade än.</p>')),
    ].join('');
  }

  function renderRecords(d) {
    const records = (d.overview.records || []).slice().sort((a, b) => b.date.localeCompare(a.date));
    const best = Object.values(d.overview.last || {}).length ? (d.overview.exercises || []).filter(e => e.weighted) : [];
    $('sy-records').innerHTML = [
      card('', appMarkup`<div class="sy-hero"><span class="sy-hero-big sy-gold">${records.length}</span>
          <span class="sy-hero-text"><b>${appText('rekord senaste 90 dagarna')}</b><small>Ett rekord är ett nytt högsta e1RM i en övning.</small></span></div>`, 'sy-hero-card'),
      records.length ? card(appText('Nya rekord'), `<ul class="sy-prog">${records.map(r => `<li>
          <span class="sy-ex-name"><b>${esc(appText(r.exercise))}</b><small>${esc(shortDate(r.date))} · ${esc(r.label)}</small></span>
          <span class="sy-ex-dose"><b>${num(r.e1rm, 1)} kg</b><small data-tone="good">${ok(r.previous) ? '+' + num(r.e1rm - r.previous, 1) + ' kg' : appText('första')}</small></span>
        </li>`).join('')}</ul>`) : '',
      best.length ? card(appText('Bästa lyft'), `<ul class="sy-prog">${best.sort((a, b) => b.best - a.best).map(e => {
          const pct = e.best ? Math.round(e.current / e.best * 100) : null;
          return `<li><span class="sy-ex-name"><b>${esc(appText(e.exercise))}</b><small>nu ${num(e.current, 1)} kg${pct != null ? appText` · ${pct} % av bästa` : ''}</small></span>
            <span class="sy-ex-dose"><b>${num(e.best, 1)} kg</b><small>e1RM</small></span></li>`;
        }).join('')}</ul>`) : '',
    ].join('');
  }

  // ─── Passidan ─────────────────────────────────────────────────
  // Övningarna i det valda passet och en knapp som lägger in dem i loggningen
  // (#st-log nedanför, ritad av app.js: data-action="st-start-program").
  // När passet är igång fälls listan ihop, så att loggningskorten syns först.

  let passKey = null;

  function renderPass(d) {
    const sessions = d.program?.sessions || [];
    const root = $('sy-pass');
    if (!sessions.length) {
      $('sy-pass-kicker').textContent = appText('Styrka');
      $('sy-pass-title').textContent = appText('Dagens pass');
      root.innerHTML = '';
      return;
    }
    const index = Math.max(0, sessions.findIndex(s => s.key === (passKey || d.next?.key)));
    const s = sessions[index];
    $('sy-pass-kicker').textContent = s === d.next ? appText('Nästa styrkepass') : appText('Styrkepass');
    $('sy-pass-title').textContent = shortTitle(s.title);
    const pick = sessions.length > 1 ? `<div class="sd-seg sy-pass-seg" role="group">${sessions.map(x =>
      `<button type="button" data-key="${esc(x.key)}" aria-pressed="${x === s}">${esc(x.key === 'M' ? appText('Underhåll') : appText`Pass ${x.key}`)}</button>`).join('')}</div>` : '';
    root.innerHTML = `${pick}
      <section class="sd-card sy-card sy-pass-plan">
        <ul class="sy-ex">${s.exercises.map(e => `<li>
          <span class="sy-ex-name"><b>${esc(appText(e.exercise))}</b></span>
          <span class="sy-ex-dose"><b>${e.sets}×${esc(e.reps)}</b><small>${ok(e.weight) ? num(e.weight, 1) + ' kg' : esc(CONF[e.confidence] || '')}</small></span>
        </li>`).join('')}</ul>
        <button type="button" class="sy-start" data-action="st-start-program" data-index="${index}">${esc(appText('Logga passet'))}</button>
      </section>
      <p class="sy-pass-live">${esc(appText('Passet är igång. Logga set för set nedan.'))}</p>`;
    root.querySelectorAll('.sy-pass-seg button').forEach(btn => btn.addEventListener('click', () => {
      passKey = btn.dataset.key;
      renderPass(d);
    }));
    watchStarted();
  }

  // Passet räknas som igång när loggningen har minst en övning.
  let observer = null;
  function watchStarted() {
    const list = $('st-exercises');
    const root = $('sy-pass');
    if (!list || !root) return;
    const update = () => { root.dataset.started = String(Boolean(list.querySelector('.st-ex'))); };
    update();
    observer?.disconnect();
    observer = new MutationObserver(update);
    observer.observe(list, { childList: true });
  }

  // Den gamla styrkesidans "Kör pass A idag" lägger in passet; loggningen finns på passidan.
  document.addEventListener('click', event => {
    if (event.target.closest('#page-strength [data-action="st-start-program"]')) setTimeout(() => goto('stpass'), 0);
  });

  const ROOMS = { stpass: ['sy-pass', renderPass], stprogram: ['sy-program', renderProgram], stlog: ['sy-log', renderLog],
    stprogress: ['sy-progress', renderProgress], strecords: ['sy-records', renderRecords] };

  window.loadStrengthRoom = async id => {
    const [rootId, render] = ROOMS[id] || [];
    if (!$(rootId)) return;
    try { render(await data()); }
    catch { $(rootId).innerHTML = appMarkup('<p class="sy-muted">Styrkedatan kunde inte hämtas.</p>'); }
  };
})();
