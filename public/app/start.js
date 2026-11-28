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

  // Träningsstatus: räknas av training_status.py (/api/training-status) och
  // hämtas av training-status.js, som meddelar resultatet med en händelse.
  // Rutan visar läget och fäller ut kortet med signalerna under rutorna.
  const STATUS_LOOK = {
    productive: { tone: 'good', icon: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>' },
    peaking: { tone: 'good', icon: '<path d="M3 20l6-9 4 5 3-4 5 8"/><path d="M16 4l.9 1.8 2 .3-1.4 1.4.3 2-1.8-.9-1.8.9.3-2L13.1 6l2-.3z"/>' },
    maintaining: { tone: 'calm', icon: '<path d="M4 12h14"/><path d="M14 8l4 4-4 4"/>' },
    recovery: { tone: 'calm', icon: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>' },
    building: { tone: 'calm', icon: '<path d="M6 20V14M12 20V9M18 20V4"/>' },
    strained: { tone: 'watch', icon: '<path d="M12 8v5"/><path d="M12 16.5v.5"/><circle cx="12" cy="12" r="9"/>' },
    unproductive: { tone: 'watch', icon: '<path d="M3 7l6 6 4-4 8 8"/><path d="M15 17h6v-6"/>' },
    detraining: { tone: 'watch', icon: '<path d="M3 7l6 6 4-4 8 8"/><path d="M15 17h6v-6"/>' },
    overreaching: { tone: 'bad', icon: '<path d="M12 3l10 18H2z"/><path d="M12 10v5"/><path d="M12 18v.5"/>' },
    insufficient: { tone: 'none', icon: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>' },
  };

  function statusTile() {
    const data = window.trainingStatus;
    if (data === undefined) {
      return `<div class="st-tile" data-tile="status" data-tone="none"><span class="st-label">Status</span>
        <span class="st-visual"><span class="st-status-ring"></span></span><span class="st-cap">Laddar…</span></div>`;
    }
    const look = STATUS_LOOK[data?.state] || STATUS_LOOK.insufficient;
    const text = data ? data.label : 'Otillgänglig';
    const open = !document.getElementById('training-status-card')?.hidden;
    return `<button type="button" class="st-tile" data-tile="status" data-tone="${data ? look.tone : 'none'}"
        aria-expanded="${open}" aria-controls="training-status-card" aria-label="Träningsstatus: ${esc(text)}. Visa detaljer">
        <span class="st-label">Status</span>
        <span class="st-visual"><span class="st-status-ring"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${look.icon}</svg></span></span>
        <span class="st-cap">${esc(text)}</span>
      </button>`;
  }

  function renderStatusTile() {
    const tile = document.querySelector('#st-tiles [data-tile="status"]');
    if (tile) tile.outerHTML = statusTile();
  }
  window.addEventListener('trainyze:training-status', renderStatusTile);
  // Kortets egen pil stänger hela kortet; rutan öppnar det igen.
  document.getElementById('training-status-card')?.addEventListener('toggle', event => {
    const card = event.currentTarget;
    if (card.open || card.hidden) return;
    card.hidden = true;
    card.open = true;
    document.querySelector('#st-tiles [data-tile="status"]')?.setAttribute('aria-expanded', 'false');
  });

  function toggleStatus() {
    const card = document.getElementById('training-status-card');
    if (!card) return;
    card.hidden = !card.hidden;
    card.open = true;
    document.querySelector('#st-tiles [data-tile="status"]')?.setAttribute('aria-expanded', String(!card.hidden));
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
      ${statusTile()}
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

  // ─── Mot målet: prognosen för måldistansen ──────────────────
  // Trainyzes egen prognos (race_predictor.py). Kortet visar bara den egna
  // modellen; jämförelser med klockans prognos hör inte hemma här.

  const fmtTime = sec => {
    if (sec == null || !Number.isFinite(sec)) return '–';
    const s = Math.round(Math.abs(sec));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
  };

  function goalSpark(points, target) {
    if (points.length < 2) return '';
    const w = 300, h = 54, pad = 4;
    const values = points.map(p => p.v).concat(target ? [target] : []);
    const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
    const t0 = points[0].t, t1 = points.at(-1).t, tspan = t1 - t0 || 1;
    const x = t => pad + (t - t0) / tspan * (w - 2 * pad);
    // Snabbare tid = lägre värde = högre upp i grafen.
    const y = v => pad + (v - lo) / span * (h - 2 * pad);
    const line = points.map(p => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');
    const last = points.at(-1);
    const goal = target ? `<line class="st-goal-target" x1="0" x2="${w}" y1="${y(target).toFixed(1)}" y2="${y(target).toFixed(1)}"/>` : '';
    return `<svg class="st-goal-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${goal}
      <polyline points="${line}"/><circle cx="${x(last.t).toFixed(1)}" cy="${y(last.v).toFixed(1)}" r="3"/></svg>`;
  }

  let goalPolls = 0, goalTimer = null;
  function renderGoal(data) {
    const root = $('st-goal');
    if (!root) return;
    if (!data) {
      root.innerHTML = `<span class="st-pass-kicker">Prognos</span><p class="st-goal-empty">Prognosen kunde inte hämtas just nu.</p>`;
      return;
    }
    if (!data.available) {
      root.innerHTML = `<span class="st-pass-kicker">Prognos</span><p class="st-goal-empty">${esc(data.reason || 'Ingen prognos ännu.')}</p>`;
    } else {
      const t = data.target;
      const key = t?.distance || 'half';
      const main = data.predictions.find(p => p.key === key) || data.predictions.find(p => p.key === 'half');
      const change = data.change28?.[main.key];
      const trend = change == null || change === 0 ? ''
        : `<span class="st-goal-trend" data-tone="${change < 0 ? 'good' : 'watch'}">${change < 0 ? '−' : '+'}${fmtTime(change)} på 4 v</span>`;
      const day = iso => new Date(iso + 'T12:00:00').getTime();
      const since = day(data.today) - 90 * 864e5;
      const points = (data.history || [])
        .filter(p => Number.isFinite(p[main.key]) && day(p.t) >= since)
        .map(p => ({ t: day(p.t), v: p[main.key] }));
      const target = t && t.distance === main.key ? t.seconds : null;
      let goal = '';
      if (t) {
        const gap = t.reached ? `Före målet med ${fmtTime(t.gapSec)}` : `${fmtTime(t.gapSec)} kvar · ${num(Math.abs(t.paceGapSec))} s/km`;
        const weeks = t.weeksLeft != null ? Math.round(t.weeksLeft) : null;
        goal = `<span class="st-goal-target-box" data-tone="${t.reached ? 'good' : 'watch'}">
          <small>Mål</small><strong>${esc(t.time)}</strong><small>${esc(gap)}</small>
          ${weeks != null ? `<small>${weeks} ${weeks === 1 ? 'vecka' : 'veckor'} kvar</small>` : ''}</span>`;
      }
      root.innerHTML = `
        <span class="st-pass-kicker">${esc(main.label)} just nu</span>
        <span class="st-goal-row">
          <span class="st-goal-now">
            <strong>${esc(main.time)}</strong>
            <small>${esc(main.pace)}</small>
            ${trend}
          </span>
          ${goal}
        </span>
        ${goalSpark(points, target)}`;
    }
    clearTimeout(goalTimer);
    if (data.refreshing && goalPolls < 10) { goalPolls += 1; goalTimer = setTimeout(loadGoal, 5000); }
    else if (!data.refreshing) goalPolls = 0;
  }

  async function loadGoal() {
    try { renderGoal(await getJson('/api/race-predictor')); }
    catch { renderGoal(null); }
  }

  // ─── Topbaren: tillbaka, ladda om och profil ────────────────
  // Appen byter sida med goto() utan webbläsarhistorik, så stegen bakåt
  // sparas här: varje sidbyte lägger den förra sidan på stacken.
  const PAGE_NAMES = {
    home: 'Idag', morning: 'Morgon', overview: 'Översikt', upcoming: 'Plan', physiology: 'Fysiologi',
    intensity: 'Intensitet', strength: 'Styrka', analysis: 'Utveckling', health: 'Läget', sleep: 'Sömn',
    niggles: 'Känningar', habits: 'Vanor', settings: 'Profil', climate: 'Klimat',
  };
  const trail = [];
  let current = document.querySelector('.page.active')?.id.replace('page-', '') || 'home';
  let goingBack = false;

  function renderTopbar() {
    const back = $('topbar-back');
    const onHome = current === 'home';
    document.querySelector('.topbar')?.classList.toggle('is-sub', !onHome);
    if (back) {
      back.hidden = onHome;
      const label = $('topbar-back-label');
      if (label) label.textContent = PAGE_NAMES[trail.at(-1) || 'home'] || 'Tillbaka';
    }
  }

  new MutationObserver(() => {
    const active = document.querySelector('.page.active')?.id.replace('page-', '');
    if (!active || active === current) return;
    if (goingBack) goingBack = false;
    else trail.push(current);
    if (trail.length > 30) trail.shift();
    current = active;
    renderTopbar();
  }).observe(document.querySelector('.content') || document.body, { subtree: true, attributes: true, attributeFilter: ['class'] });

  function goBack() {
    goingBack = true;
    goto(trail.pop() || 'home');
  }

  async function refreshAll() {
    const btn = $('topbar-refresh');
    if (!btn || btn.classList.contains('is-busy')) return;
    btn.classList.add('is-busy');
    btn.disabled = true;
    try {
      await refreshData();
      await loadStart();
    } finally {
      btn.classList.remove('is-busy');
      btn.disabled = false;
    }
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
      loadGoal();
      const [health, today] = await Promise.allSettled([getJson('/api/health'), getJson('/api/today')]);
      todayData = today.status === 'fulfilled' ? today.value : todayData;
      renderTiles(health.status === 'fulfilled' ? health.value : null, todayData);
      renderPass();
    })().finally(() => { loading = null; });
    return loading;
  }

  const CLICKS = {
    'st-pass': openPass,
    'st-goal': () => goto('overview'),
    'topbar-back': goBack,
    'topbar-refresh': refreshAll,
  };
  document.addEventListener('click', event => {
    if (event.target.closest('#st-tiles [data-tile="status"]')) return toggleStatus();
    const el = event.target.closest('#st-pass, #st-goal, #topbar-back, #topbar-refresh');
    if (el) CLICKS[el.id]();
  });
  document.addEventListener('keydown', event => {
    if ((event.key === 'Enter' || event.key === ' ') && (event.target.id === 'st-pass' || event.target.id === 'st-goal')) {
      event.preventDefault();
      CLICKS[event.target.id]();
    }
  });
  renderTopbar();

  window.loadStart = loadStart;
  // Anropas av renderTodaySession() i app.js när planen eller passen har laddats.
  window.renderStartPass = renderPass;

  if ($('page-home')?.classList.contains('active')) loadStart();
})();
