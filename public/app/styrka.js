// Styrka-fliken i mobilappen: fyra rutor överst (samma st-* som startsidan),
// nästa styrkepass och fyra rum:
//   Veckan  → page-stprogram   veckans program (pass A/B med vikter och skäl)
//   Senast  → page-stlog       de loggade passen
//   Volym   → page-stprogress  volym per vecka och utvecklingen per övning
//   Rekord  → page-strecords   rekord och bästa lyft per övning
//
// Data: /api/strength/overview (loggade pass, e1RM, rekord), /api/strength/program
// (veckans pass från planmotorn) och /api/season-plan (antal styrkepass i veckan).
// Allt är regelbaserat. Loggningen sker på den gamla styrkesidan (goto('strength')).
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value);
  const num = (value, digits = 0) => ok(value) ? Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits }) : '–';
  const shortDate = iso => new Date(iso + 'T12:00').toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });
  const weekday = iso => new Date(iso + 'T12:00').toLocaleDateString(appLocale, { weekday: 'short' });
  const daysBetween = (a, b) => Math.round((new Date(b + 'T12:00') - new Date(a + 'T12:00')) / 86400000);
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

  // ─── Rutorna ──────────────────────────────────────────────────

  function ring(share) {
    const r = 26, c = 2 * Math.PI * r, f = Math.max(0, Math.min(1, share || 0));
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true"><circle class="st-track" cx="32" cy="32" r="${r}"/>
      <circle class="st-prog" cx="32" cy="32" r="${r}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${(c * (1 - f)).toFixed(1)}"
        transform="rotate(-90 32 32)"/></svg>`;
  }
  const icon = path => `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
  const TROPHY = '<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4"/><path d="M12 13v4M8 20h8"/>';

  function tile({ key, label, tone, page, aria, visual, cap }) {
    return `<button type="button" class="st-tile" data-tile="${key}" data-tone="${tone}" data-action="goto" data-page="${page}" aria-label="${esc(aria)}">
        <span class="st-label">${esc(label)}</span><span class="st-visual">${visual}</span><span class="st-cap">${esc(cap)}</span></button>`;
  }

  function renderTiles(d) {
    const done = d.thisWeek.length;
    const lastDate = d.overview.summary?.lastDate;
    const since = lastDate ? daysBetween(lastDate, d.today) : null;
    const weeks = d.overview.weeks || [];
    const vol4 = weeks.slice(-4).reduce((s, w) => s + (w.volume || 0), 0);
    const volPrev = weeks.slice(-8, -4).reduce((s, w) => s + (w.volume || 0), 0);
    const records = d.overview.records || [];
    const latestRecord = records.slice().sort((a, b) => b.date.localeCompare(a.date))[0];

    $('sy-tiles').innerHTML = [
      tile({ key: 'week', label: appText('Veckan'), page: 'stprogram', tone: done >= d.target ? 'good' : done ? 'calm' : 'none',
        aria: appText`Styrka i veckan: ${done} av ${d.target} pass. Öppna programmet`,
        visual: ring(d.target ? done / d.target : 0) + `<span class="st-num">${done}<small class="sy-of">/${d.target}</small></span>`,
        cap: done >= d.target ? appText('Klart') : appText('pass') }),
      tile({ key: 'last', label: appText('Senast'), page: 'stlog',
        // Styrka 2 gånger i veckan: upp till 4 dagar emellan är i fas, över 8 är ett glapp.
        tone: since == null ? 'none' : since <= 4 ? 'good' : since <= 8 ? 'watch' : 'bad',
        aria: since == null ? appText('Inga loggade styrkepass') : appText`Senaste styrkepasset för ${since} dagar sedan. Öppna passen`,
        visual: `<span class="st-dot-ring"><span class="st-dot">${since ?? '–'}</span></span>`,
        cap: since == null ? appText('Inget pass') : since === 0 ? appText('i dag') : since === 1 ? appText('dag sedan') : appText('dagar sedan') }),
      tile({ key: 'volume', label: appText('Volym'), page: 'stprogress',
        tone: !vol4 ? 'none' : vol4 >= volPrev ? 'good' : 'watch',
        aria: appText`Volym fyra veckor: ${num(vol4 / 1000, 1)} ton. Öppna utvecklingen`,
        visual: `<span class="st-status-ring sy-vol">${num(vol4 / 1000, 1)}<small>${appText('ton')}</small></span>`,
        cap: volPrev ? `4 v · ${vol4 >= volPrev ? '↑' : '↓'} ${num(Math.abs(vol4 - volPrev) / 1000, 1)} t` : appText('4 veckor') }),
      tile({ key: 'records', label: appText('Rekord'), page: 'strecords', tone: records.length ? 'good' : 'none',
        aria: appText`${records.length} rekord senaste 90 dagarna. Öppna rekorden`,
        visual: `<span class="st-status-ring sy-trophy">${icon(TROPHY)}<b>${records.length}</b></span>`,
        cap: latestRecord ? appText(latestRecord.exercise) : appText('90 dagar') }),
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
          <strong>${esc(doneWeek ? appText`${d.thisWeek.length} av ${d.target} pass gjorda` : s?.title || appText('Inget program än'))}</strong>
          <small>${esc(doneWeek ? appText('Nästa vecka fortsätter programmet') : [s ? appText`${s.exercises.length} övningar` : '', load, s?.focus].filter(Boolean).join(' · '))}</small>
        </span>
        <span class="st-chev" aria-hidden="true">›</span>
      </span>`;
  }

  window.invalidateStrengthTab = () => { cache = null; cacheAt = 0; };

  window.loadStrengthTab = async () => {
    if (!$('sy-tiles')) return;
    try {
      const d = await data();
      renderTiles(d);
      renderNext(d);
    } catch {
      $('sy-tiles').innerHTML = appMarkup('<p class="sy-muted">Styrkedatan kunde inte hämtas.</p>');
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
      </div><p class="sy-note">${esc(p.note || '')}</p>
      ${p.niggleAreas?.length ? appMarkup`<p class="sy-note" data-tone="watch">Hänsyn till: ${esc(p.niggleAreas.join(', '))}</p>` : ''}`, 'sy-hero-card');
    const sessions = p.sessions.map(s => card('', `
        <header class="sy-session-head"><span class="sy-key">${esc(s.key)}</span>
          <span><strong>${esc(s.title.replace(/^(?:Styrka|Strength) [A-Z] · /, ''))}</strong><small>${esc(s.focus)}</small></span>
          ${s === d.next && d.thisWeek.length < d.target ? appMarkup('<em class="sy-chip" data-tone="good">Nästa</em>') : ''}</header>
        <ul class="sy-ex">${s.exercises.map(e => `<li>
            <span class="sy-ex-name"><b>${esc(appText(e.exercise))}</b><small>${esc(e.reason)}</small></span>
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

  const ROOMS = { stprogram: ['sy-program', renderProgram], stlog: ['sy-log', renderLog],
    stprogress: ['sy-progress', renderProgress], strecords: ['sy-records', renderRecords] };

  window.loadStrengthRoom = async id => {
    const [rootId, render] = ROOMS[id] || [];
    if (!$(rootId)) return;
    try { render(await data()); }
    catch { $(rootId).innerHTML = appMarkup('<p class="sy-muted">Styrkedatan kunde inte hämtas.</p>'); }
  };
})();
