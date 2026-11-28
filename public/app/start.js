// Startsidan (Start → Idag) i mobilappen: fyra rutor och dagens pass.
//
// Laddas efter app.js och använder dess globala delar (escapeHtml, goto,
// PLAN_SESSIONS, recentActivities, openPlanSessionDetails, openTodayActivity).
// Allt är regelbaserat. Sömnpoängen och stressen kommer från klockan via
// /api/health. CNS-poängen och dagens pass kommer från /api/today, alltså
// samma tal och samma beslut som Kropp → Läget visar.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = value => Number(value).toLocaleString('sv-SE', { maximumFractionDigits: 1 });

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || 'Kunde inte hämtas.');
    return data;
  }

  let todayData = null;

  // ─── Ringar och bågar ───────────────────────────────────────

  // Punkt på en cirkel. Vinkeln räknas medurs från klockan tolv.
  function polar(cx, cy, r, deg) {
    const rad = (deg - 90) * Math.PI / 180;
    return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
  }

  function arcPath(cx, cy, r, from, to) {
    const [x1, y1] = polar(cx, cy, r, from);
    const [x2, y2] = polar(cx, cy, r, to);
    const large = to - from > 180 ? 1 : 0;
    return `M${x1.toFixed(2)} ${y1.toFixed(2)} A${r} ${r} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  }

  // Sömn: hel ring som fylls efter poängen.
  function sleepRing(score) {
    const r = 26, c = 2 * Math.PI * r;
    const fill = score == null ? 0 : Math.max(0, Math.min(100, score)) / 100;
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true">
      <circle class="st-track" cx="32" cy="32" r="${r}"/>
      <circle class="st-prog" cx="32" cy="32" r="${r}" stroke-dasharray="${c.toFixed(1)}"
        stroke-dashoffset="${(c * (1 - fill)).toFixed(1)}" transform="rotate(-90 32 32)"/>
    </svg>`;
  }

  // CNS: en båge på 270° i tre zoner, samma gränser som motorn använder
  // (under 45 vila eller zon 2, 45–69 normalt eller lugnt, 70+ kvalitet).
  const CNS_ZONES = [
    { from: 0, to: 45, tone: 'bad' },
    { from: 45, to: 70, tone: 'watch' },
    { from: 70, to: 100, tone: 'good' },
  ];
  function cnsGauge(score) {
    const start = -135, sweep = 270, gap = 5;
    const deg = v => start + sweep * v / 100;
    const zones = CNS_ZONES.map((z, i) => {
      const a = deg(z.from) + (i ? gap / 2 : 0);
      const b = deg(z.to) - (i < CNS_ZONES.length - 1 ? gap / 2 : 0);
      return `<path class="st-zone" data-tone="${z.tone}" d="${arcPath(32, 32, 26, a, b)}"/>`;
    }).join('');
    let marker = '';
    if (score != null) {
      const [x, y] = polar(32, 32, 26, deg(Math.max(0, Math.min(100, score))));
      marker = `<circle class="st-marker" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4.6"/>`;
    }
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true">${zones}${marker}</svg>`;
  }

  // ─── Tolkning av talen ──────────────────────────────────────

  function sleepTone(score) {
    if (score == null) return 'none';
    return score >= 80 ? 'good' : score >= 60 ? 'watch' : 'bad';
  }

  function sleepCaption(sleep) {
    const sec = sleep?.totalSec;
    if (!sec) return 'Ingen data';
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    return `${h} h ${String(m).padStart(2, '0')} min`;
  }

  function cnsInfo(score) {
    if (score == null) return { tone: 'none', text: 'Ingen data' };
    if (score >= 70) return { tone: 'good', text: 'Redo för kvalitet' };
    if (score >= 45) return { tone: 'watch', text: 'Normalt eller lugnt' };
    return { tone: 'bad', text: 'Vila eller zon 2' };
  }

  // Garmins egna stressnivåer (0–100, dagssnitt).
  function stressInfo(avg) {
    if (avg == null || avg < 0) return { tone: 'none', text: 'Ingen data' };
    if (avg <= 25) return { tone: 'calm', text: 'Vila' };
    if (avg <= 50) return { tone: 'good', text: 'Låg' };
    if (avg <= 75) return { tone: 'watch', text: 'Medel' };
    return { tone: 'bad', text: 'Hög' };
  }

  // ─── Rutorna ────────────────────────────────────────────────

  function renderTiles(health, today) {
    const root = $('st-tiles');
    if (!root) return;
    const sleep = health?.sleep || {};
    const sleepScore = sleep.score ?? null;
    const cns = today?.readiness ?? null;
    const cnsI = cnsInfo(cns);
    const stressAvg = health?.stress?.avg ?? null;
    const stressI = stressInfo(stressAvg);
    const oldNight = sleep.fallback && sleep.sourceDate;

    root.innerHTML = `
      <button type="button" class="st-tile" data-tone="${sleepTone(sleepScore)}" data-action="goto" data-page="sleep"
        aria-label="Sömn ${sleepScore ?? 'saknas'}. Öppna sömnen">
        <span class="st-label">Sömn</span>
        <span class="st-visual">${sleepRing(sleepScore)}<span class="st-num">${sleepScore ?? '–'}</span></span>
        <span class="st-cap">${esc(oldNight ? 'Äldre natt' : sleepCaption(sleep))}</span>
      </button>
      <button type="button" class="st-tile" data-tone="${cnsI.tone}" data-action="goto" data-page="health"
        aria-label="CNS ${cns ?? 'saknas'}, ${esc(cnsI.text)}. Öppna Läget">
        <span class="st-label">CNS</span>
        <span class="st-visual">${cnsGauge(cns)}<span class="st-num">${cns ?? '–'}</span></span>
        <span class="st-cap">${esc(cnsI.text)}</span>
      </button>
      <div class="st-tile st-tile-soon" aria-label="Träningsstatus, kommer snart">
        <span class="st-label">Status</span>
        <span class="st-visual"><span class="st-soon-ring" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l5-5 4 4 8-8"/><path d="M15 8h5v5"/></svg>
        </span></span>
        <span class="st-cap">Kommer snart</span>
      </div>
      <button type="button" class="st-tile" data-tone="${stressI.tone}" data-action="goto" data-page="health"
        aria-label="Stress i dag ${stressAvg ?? 'saknas'}, ${esc(stressI.text)}. Öppna Läget">
        <span class="st-label">Stress</span>
        <span class="st-visual"><span class="st-dot-ring"><span class="st-dot">${stressAvg != null && stressAvg >= 0 ? Math.round(stressAvg) : '–'}</span></span></span>
        <span class="st-cap">${esc(stressI.text)}</span>
      </button>`;
  }

  // ─── Dagens pass ────────────────────────────────────────────

  const DECISION = {
    keep: { text: 'Kör', tone: 'good' },
    reduce: { text: 'Lätta', tone: 'watch' },
    reschedule: { text: 'Flytta', tone: 'watch' },
    rest: { text: 'Vila', tone: 'bad' },
  };
  const KIND = {
    easy: 'Lugnt', long: 'Långpass', threshold: 'Tröskel', interval: 'Intervaller',
    race: 'Lopp', recovery: 'Återhämtning', strength: 'Styrka',
  };
  const TYPE = { run: 'Löpning', easy: 'Lugn löpning', bike: 'Cykel', lift: 'Styrka', race: 'Lopp' };

  const ICONS = {
    run: '<path d="M13 4.5a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0"/><path d="M7 21l3-5 3 2 1-6 3 3h3"/><path d="M9 11l2-3 3 1 2 2"/>',
    lift: '<path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/>',
    bike: '<circle cx="6" cy="16" r="3.5"/><circle cx="18" cy="16" r="3.5"/><path d="M6 16l4-7h5l3 7M10 9l3 7"/>',
    rest: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>',
    done: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  };
  const icon = key => `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[key] || ICONS.run}</svg>`;

  function todayKey() { return localDateKey(new Date()); }

  function todayActivities() {
    if (typeof recentActivities === 'undefined') return [];
    const key = todayKey();
    return recentActivities.filter(a => String(a.startTimeLocal || a.beginTimestamp || '').slice(0, 10) === key
      && ['run', 'bike', 'lift', 'race'].includes(calendarActivityType(a)));
  }

  function planIndex(session) {
    if (typeof PLAN_SESSIONS === 'undefined' || !PLAN_SESSIONS.length) return -1;
    if (session?.id != null) {
      const byId = PLAN_SESSIONS.findIndex(s => s.id === session.id);
      if (byId >= 0) return byId;
    }
    const planned = findPlanSessionForDate(todayKey());
    return planned ? PLAN_SESSIONS.indexOf(planned) : -1;
  }

  function renderPass() {
    const root = $('st-pass');
    if (!root) return;
    const session = todayData?.session || null;
    const acts = todayActivities();
    let html;

    if (acts.length) {
      // Genomfört i dag: visa det, och öppna aktiviteten vid tryck.
      const longest = acts.reduce((a, b) => (a.distance || 0) >= (b.distance || 0) ? a : b);
      const km = acts.reduce((s, a) => s + (a.distance || 0) / 1000, 0);
      const min = Math.round(acts.reduce((s, a) => s + (a.duration || a.elapsedDuration || 0), 0) / 60);
      const execution = findPlanSessionForDate(todayKey())?.execution;
      const meta = [km > 0 ? num(km.toFixed(1)) + ' km' : '', min ? min + ' min' : ''].filter(Boolean).join(' · ');
      root.dataset.mode = 'done';
      root.dataset.open = 'activity';
      html = `
        <span class="st-pass-kicker">Klart i dag</span>
        <span class="st-pass-row">
          <span class="st-pass-icon" data-tone="good">${icon('done')}</span>
          <span class="st-pass-text">
            <strong>${esc(longest.activityName || longest.name || 'Dagens aktivitet')}</strong>
            <small>${esc(execution?.headline || meta)}</small>
          </span>
          <span class="st-chev" aria-hidden="true">›</span>
        </span>`;
    } else if (session) {
      const decision = DECISION[todayData.action] || null;
      const kind = KIND[session.kind] || TYPE[session.type] || 'Pass';
      const meta = [
        session.km ? num(session.km) + ' km' : '',
        session.estimated_minutes ? 'ca ' + session.estimated_minutes + ' min' : '',
        kind,
      ].filter(Boolean).join(' · ');
      const iconKey = session.type === 'lift' ? 'lift' : session.type === 'bike' ? 'bike' : 'run';
      root.dataset.mode = 'planned';
      root.dataset.open = 'session';
      html = `
        <span class="st-pass-kicker">Planerat pass</span>
        <span class="st-pass-row">
          <span class="st-pass-icon" data-tone="${session.is_quality ? 'quality' : 'easy'}">${icon(iconKey)}</span>
          <span class="st-pass-text">
            <strong>${esc(session.title || 'Dagens pass')}</strong>
            <small>${esc(meta)}</small>
          </span>
          ${decision ? `<span class="st-badge" data-tone="${decision.tone}">${decision.text}</span>` : ''}
          <span class="st-chev" aria-hidden="true">›</span>
        </span>
        ${todayData.action && todayData.action !== 'keep' && todayData.headline
          ? `<span class="st-pass-note">${esc(todayData.headline)}</span>` : ''}`;
    } else {
      root.dataset.mode = 'rest';
      root.dataset.open = 'plan';
      html = `
        <span class="st-pass-kicker">${todayData ? 'Vilodag' : 'Laddar…'}</span>
        <span class="st-pass-row">
          <span class="st-pass-icon" data-tone="rest">${icon('rest')}</span>
          <span class="st-pass-text">
            <strong>${todayData ? 'Inget pass i dag' : 'Hämtar dagens pass'}</strong>
            <small>${todayData ? 'Återhämtning är också träning. Tryck för veckans plan.' : ''}</small>
          </span>
          <span class="st-chev" aria-hidden="true">›</span>
        </span>`;
    }
    root.innerHTML = html;
  }

  function openPass() {
    const mode = $('st-pass')?.dataset.open;
    if (mode === 'activity') return openTodayActivity();
    if (mode === 'session') {
      const index = planIndex(todayData?.session);
      if (index >= 0) return openPlanSessionDetails(index);
    }
    goto('upcoming');
  }

  // ─── Laddning ───────────────────────────────────────────────

  function renderHeader() {
    const el = $('st-date');
    if (el) el.textContent = new Date().toLocaleDateString('sv-SE', { weekday: 'long', day: 'numeric', month: 'long' });
  }

  let loading = null;
  async function loadStart() {
    if (loading) return loading;
    renderHeader();
    loading = (async () => {
      const [health, today] = await Promise.allSettled([getJson('/api/health'), getJson('/api/today')]);
      todayData = today.status === 'fulfilled' ? today.value : todayData;
      renderTiles(health.status === 'fulfilled' ? health.value : null, todayData);
      renderPass();
    })().finally(() => { loading = null; });
    return loading;
  }

  document.addEventListener('click', event => {
    if (event.target.closest('#st-pass')) openPass();
  });
  document.addEventListener('keydown', event => {
    if ((event.key === 'Enter' || event.key === ' ') && event.target.id === 'st-pass') {
      event.preventDefault();
      openPass();
    }
  });

  window.loadStart = loadStart;
  // Anropas av renderTodaySession() i app.js när planen eller passen har laddats.
  window.renderStartPass = renderPass;

  if ($('page-home')?.classList.contains('active')) loadStart();
})();
