// Löpning-fliken i mobilappen: fyra rutor överst, i samma stil som startsidan
// (klasserna st-* i start.css).
//
//   Veckan  löpta km den här veckan mot planens km. Ringen fylls och är hel
//           när veckans planerade km är avklarade.
//   80/20   andelen lugn tid (Z1–3) de senaste två veckorna, från /api/intensity.
//   Form    formen (TSB = fitness minus trötthet) från samma belastningsmodell.
//   VDOT    nuvarande VDOT och tröskelfart från /api/physiology.
//
// Allt är regelbaserat, inga AI-anrop. Laddas via window.loadRunning() från goto().
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 1) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }

  // ─── Ringar och bågar (samma geometri som start.js) ───────────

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

  // Hel ring som fylls till andelen (0–1).
  function ring(share) {
    const r = 26, c = 2 * Math.PI * r;
    const fill = Math.max(0, Math.min(1, share || 0));
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true">
      <circle class="st-track" cx="32" cy="32" r="${r}"/>
      <circle class="st-prog" cx="32" cy="32" r="${r}" stroke-dasharray="${c.toFixed(1)}"
        stroke-dashoffset="${(c * (1 - fill)).toFixed(1)}" transform="rotate(-90 32 32)"/>
    </svg>`;
  }

  // 80/20: lugn andel i tonens färg, resten (tröskel och hårt) i orange,
  // och ett streck vid målet 80 %.
  function splitRing(lowShare) {
    const r = 26, c = 2 * Math.PI * r;
    const low = Math.max(0, Math.min(1, lowShare || 0));
    const [mx1, my1] = polar(32, 32, 21, 360 * 0.8);
    const [mx2, my2] = polar(32, 32, 31, 360 * 0.8);
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true">
      <circle class="lp-hard" cx="32" cy="32" r="${r}"/>
      <circle class="st-prog" cx="32" cy="32" r="${r}" stroke-dasharray="${(c * low).toFixed(1)} ${c.toFixed(1)}"
        transform="rotate(-90 32 32)" style="stroke-linecap:butt"/>
      <line class="lp-mark" x1="${mx1.toFixed(2)}" y1="${my1.toFixed(2)}" x2="${mx2.toFixed(2)}" y2="${my2.toFixed(2)}"/>
    </svg>`;
  }

  // Form (TSB) på en båge från −40 till +25, med samma zoner som texten.
  const FORM_MIN = -40, FORM_MAX = 25;
  const FORM_ZONES = [
    { from: -40, to: -30, tone: 'bad', text: appText('Mycket trött') },
    { from: -30, to: -10, tone: 'good', text: appText('Bygger form') },
    { from: -10, to: 5, tone: 'calm', text: 'I balans' },
    { from: 5, to: 25, tone: 'watch', text: appText('Utvilad') },
  ];
  function formZone(tsb) {
    if (tsb == null) return { tone: 'none', text: appText('Ingen data') };
    return FORM_ZONES.find(z => tsb < z.to) || FORM_ZONES.at(-1);
  }
  function formGauge(tsb) {
    const start = -135, sweep = 270, gap = 5;
    const deg = v => start + sweep * (v - FORM_MIN) / (FORM_MAX - FORM_MIN);
    const zones = FORM_ZONES.map((z, i) => {
      const a = deg(z.from) + (i ? gap / 2 : 0);
      const b = deg(z.to) - (i < FORM_ZONES.length - 1 ? gap / 2 : 0);
      return `<path class="st-zone lp-zone" data-tone="${z.tone}" d="${arcPath(32, 32, 26, a, b)}"/>`;
    }).join('');
    let marker = '';
    if (tsb != null) {
      const [x, y] = polar(32, 32, 26, deg(Math.max(FORM_MIN, Math.min(FORM_MAX, tsb))));
      marker = `<circle class="st-marker" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="4.6"/>`;
    }
    return `<svg class="st-ring" viewBox="0 0 64 64" aria-hidden="true">${zones}${marker}</svg>`;
  }

  // ─── Talen ────────────────────────────────────────────────────

  const RUN_PLAN_TYPES = new Set(['run', 'easy', 'long', 'race', 'recovery', 'threshold', 'interval']);

  // Veckans km: löpaktiviteter sedan måndag mot planens löppass samma vecka.
  async function weekKm() {
    const now = new Date();
    const week = getISOWeek(now);
    const mondayKey = localDateKey(getMondayOfISOWeek(week));
    const [plan, acts] = await Promise.all([
      getJson('/api/plan').catch(() => ({ sessions: [] })),
      getJson('/api/activities?days=8&refresh=0&calendar=1'),
    ]);
    const planned = (plan.sessions || [])
      .filter(s => s.week === week && RUN_PLAN_TYPES.has(s.type))
      .reduce((sum, s) => sum + (Number(s.km) || 0), 0);
    const done = (acts.activities || [])
      .filter(a => /running/.test(a.activityType?.typeKey || '')
        && String(a.startTimeLocal || '').slice(0, 10) >= mondayKey)
      .reduce((sum, a) => sum + (a.distance || 0) / 1000, 0);
    return { done, planned };
  }

  // 80/20 och form ur samma svar som sidan Intensitet (12 veckor, så att formen
  // blir exakt samma tal). Andelen räknas på minuterna för de två senaste
  // ISO-veckorna, så att en ny vecka inte ger ett tal på ett enda pass.
  async function intensity() {
    const data = await getJson('/api/intensity?weeks=12');
    const weeks = (data.weeks || []).slice(-2).filter(w => w.hasZones);
    const total = weeks.reduce((s, w) => s + (w.totalMin || 0), 0);
    const low = weeks.reduce((s, w) => s + (w.lowMin || 0), 0);
    return {
      lowShare: total > 0 ? low / total : null,
      target: data.target?.low ?? 0.8,
      tsb: data.load?.summary?.tsb ?? null,
    };
  }

  async function physiology() {
    const data = await getJson('/api/physiology');
    return { vdot: data.vdot?.value ?? null, tPace: data.zones?.T?.pace || null };
  }

  // ─── Rutorna ──────────────────────────────────────────────────

  function tile({ key, label, tone, page, aria, visual, cap }) {
    return `<button type="button" class="st-tile" data-tile="${key}" data-tone="${tone}" data-action="goto" data-page="${page}"
        aria-label="${esc(aria)}">
        <span class="st-label">${esc(label)}</span>
        <span class="st-visual">${visual}</span>
        <span class="st-cap">${esc(cap)}</span>
      </button>`;
  }

  function loadingTile(key, label) {
    return appMarkup`<div class="st-tile" data-tile="${key}" data-tone="none"><span class="st-label">${label}</span>
      <span class="st-visual">${ring(0)}</span><span class="st-cap">Laddar…</span></div>`;
  }

  function setTile(key, html) {
    const el = document.querySelector(`#lp-tiles [data-tile="${key}"]`);
    if (el) el.outerHTML = html;
  }

  function errorTile(key, label, page) {
    return tile({ key, label, tone: 'none', page, aria: appText`${label}: kunde inte hämtas`,
      visual: ring(0) + '<span class="st-num">–</span>', cap: appText('Kunde inte hämtas') });
  }

  function renderWeek({ done, planned }) {
    const share = planned > 0 ? done / planned : 0;
    const shown = done >= 10 ? Math.round(done) : num(done);
    const complete = planned > 0 && done >= planned - 0.05;
    const plannedText = planned >= 10 ? Math.round(planned) : num(planned);
    setTile('week', tile({
      key: 'week', label: appText('Veckan'), page: 'upcoming',
      tone: planned > 0 ? 'good' : 'none',
      aria: planned > 0
        ? appText`Veckan: ${num(done)} av ${num(planned)} km${complete ? ', klart' : ''}. Öppna planen`
        : appText`Veckan: ${num(done)} km, ingen plan. Öppna planen`,
      visual: ring(share) + `<span class="st-num">${shown}</span>`,
      cap: planned > 0 ? (complete ? appText`Klart · ${plannedText} km` : appText`av ${plannedText} km`) : appText('km · ingen plan'),
    }));
  }

  function renderIntensity({ lowShare, target, tsb }) {
    const pct = lowShare == null ? null : Math.round(lowShare * 100);
    const tone = lowShare == null ? 'none'
      : lowShare >= target - 0.05 ? 'good' : lowShare >= target - 0.15 ? 'watch' : 'bad';
    setTile('split', tile({
      key: 'split', label: '80/20', page: 'intensity', tone,
      aria: pct == null ? appText('80/20: ingen data') : appText`80/20: ${pct} procent lugnt de senaste två veckorna. Öppna intensiteten`,
      visual: splitRing(lowShare) + `<span class="st-num lp-pct">${pct ?? '–'}<small>${pct == null ? '' : '%'}</small></span>`,
      cap: pct == null ? appText('Ingen data') : 'lugnt · 2 v',
    }));

    const zone = formZone(tsb);
    const shownTsb = tsb == null ? '–' : (tsb > 0 ? '+' : '') + Math.round(tsb);
    setTile('form', tile({
      key: 'form', label: appText('Form'), page: 'intensity', tone: zone.tone,
      aria: appText`Form ${shownTsb}, ${zone.text}. Öppna belastningen`,
      visual: formGauge(tsb) + `<span class="st-num">${shownTsb}</span>`,
      cap: zone.text,
    }));
  }

  function renderPhysiology({ vdot, tPace }) {
    setTile('vdot', tile({
      key: 'vdot', label: 'VDOT', page: 'physiology', tone: vdot == null ? 'none' : 'calm',
      aria: vdot == null ? 'VDOT saknas' : appText`VDOT ${num(vdot)}, tröskelfart ${tPace || 'saknas'}. Öppna fysiologin`,
      visual: `<span class="st-status-ring lp-vdot">${vdot == null ? '–' : num(vdot)}</span>`,
      cap: tPace ? `T ${tPace.replace('/km', '')}` : appText('Ingen data'),
    }));
  }

  let loading = null;
  window.loadRunning = () => {
    const root = $('lp-tiles');
    window.loadPlanCard?.();
    window.loadWeekCard?.();
    if (!root || loading) return loading;
    if (!root.children.length) {
      root.innerHTML = loadingTile('week', appText('Veckan')) + loadingTile('split', '80/20')
        + loadingTile('form', appText('Form')) + loadingTile('vdot', 'VDOT');
    }
    loading = Promise.all([
      weekKm().then(renderWeek, () => setTile('week', errorTile('week', appText('Veckan'), 'upcoming'))),
      intensity().then(renderIntensity, () => {
        setTile('split', errorTile('split', '80/20', 'intensity'));
        setTile('form', errorTile('form', appText('Form'), 'intensity'));
      }),
      physiology().then(renderPhysiology, () => setTile('vdot', errorTile('vdot', 'VDOT', 'physiology'))),
    ]).finally(() => { loading = null; });
    return loading;
  };
})();
