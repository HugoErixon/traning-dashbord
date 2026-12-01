// Mål och profil i mobilappen: ett nav (page-profile) med ett rum per del.
//   Mål                → page-pfgoal   loppet, måltiden, datumet och delmål
//   Träningsönskemål   → page-pfprefs  dagar, antal pass, långpassdag, volym, önskemål
//   Pulszoner          → page-pfhr     egna fem pulszoner (annars tröskelpulsen)
//   Fartzoner          → page-pfpace   egna tempozoner (annars VDOT)
//   Fysiologi och tester → profilsidans flik Fysiologi (labbtest, VDOT, kalkylator)
//
// Egna zoner sparas i löparprofilen (PUT /api/runner-profile, hela profilen) och
// används av planmotorn: passens tempon och puls bygger på dem (runner_profile.py).
// Målet sparas i /api/race-target (distans, tid, datum) och /api/goals (text).
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value);
  const num = (value, digits = 1) => ok(value) ? Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits }) : '–';
  const vdotFromHalf = sec => {
    if (!ok(sec) || sec <= 0) return null;
    const min = sec / 60, v = 21097.5 / min;
    const vo2 = -4.60 + 0.182258 * v + 0.000104 * v * v;
    const frac = 0.8 + 0.1894393 * Math.exp(-0.012778 * min) + 0.2989558 * Math.exp(-0.1932605 * min);
    const val = vo2 / frac;
    return val >= 25 && val <= 85 ? Math.round(val * 10) / 10 : null;
  };
  const tPaceFromVdot = vdot => {
    if (!ok(vdot)) return null;
    const a = 0.000104, b = 0.182258, c = -4.60 - vdot * 0.88;
    return Math.round(60000 / ((-b + Math.sqrt(b * b - 4 * a * c)) / (2 * a)));
  };
  function fallbackFitness(phys, rp) {
    const history = (rp?.history || []).filter(p => p.t && ok(p.half))
      .map(p => { const v = vdotFromHalf(p.half); return v == null ? null : { date: p.t, vo2max: v, thresholdPaceSec: tPaceFromVdot(v) }; })
      .filter(Boolean);
    const halfPred = (rp?.predictions || []).find(p => p.key === 'half')?.seconds;
    const vo2 = (ok(halfPred) ? vdotFromHalf(halfPred) : null) ?? history.at(-1)?.vo2max ?? (ok(phys?.vdot?.value) ? phys.vdot.value : null);
    const tSec = tPaceFromVdot(vo2) ?? (ok(phys?.zones?.T?.paceSec) ? phys.zones.T.paceSec : null);
    if (vo2 == null || tSec == null) return null;
    const todayIso = localDateKey(new Date()), targetMs = Date.now() - 28 * 86400000;
    let ref = null, bestDiff = Infinity;
    for (const pt of history) {
      if (pt.date >= todayIso) continue;
      const diff = Math.abs(new Date(`${pt.date}T12:00:00`).getTime() - targetMs);
      if (diff <= 7 * 86400000 && diff < bestDiff) { ref = pt; bestDiff = diff; }
    }
    return {
      available: true,
      vo2max: { value: vo2, change28: ref ? Math.round((vo2 - ref.vo2max) * 10) / 10 : null, sourceLabel: appText('Trainyzes fart–puls-modell') },
      thresholdPace: { paceSec: tSec, pace: `${Math.floor(tSec / 60)}:${String(tSec % 60).padStart(2, '0')}/km`, change28Sec: ref ? Math.round(tSec - ref.thresholdPaceSec) : null },
    };
  }
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  const DAYS = [appText('Mån'), appText('Tis'), appText('Ons'), appText('Tor'), appText('Fre'), appText('Lör'), appText('Sön')];
  const DAY_LONG = Array.from({ length: 7 }, (_, i) =>
    new Date(2020, 5, i + 1).toLocaleDateString(appLocale, { weekday: 'long' }));
  const DIST = { '5k': '5 km', '10k': '10 km', half: appText('Halvmaraton'), marathon: appText('Maraton') };
  const EXPERIENCE = { '': appText('Inte angivet'), new: appText('Ny löpare'), recreational: appText('Motionär'), experienced: appText('Erfaren'), competitive: appText('Tävlingslöpare') };
  // Profilens tempozoner i den ordning de visas, med planmotorns zon (physiology.zones).
  const PACES = [
    { key: 'easy', zone: 'E', label: appText('Lugnt'), sub: appText('Lugna pass och långpass') },
    { key: 'marathon', zone: 'M', label: appText('Maratonfart'), sub: appText('Långpass med fart') },
    { key: 'half', zone: 'HM', label: appText('Halvmaratonfart'), sub: appText('Loppfart på halvmaran') },
    { key: 'threshold', zone: 'T', label: appText('Tröskel'), sub: appText('Tröskeldrag, styr även sub-tröskel') },
    { key: 'interval', zone: 'I', label: appText('Intervall'), sub: 'VO₂max-intervaller' },
    { key: 'repetition', zone: 'R', label: 'Repetition', sub: appText('Korta snabba drag') },
  ];
  const HR_USE = [appText('Återhämtning, lugnt'), appText('Lugnt och långpass'), appText('Maratonfart'), appText('Tröskel'), appText('Intervaller')];

  async function request(url, options) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Det gick inte att spara.'));
    return data;
  }
  const put = (url, body) => request(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  let state = null;
  async function load(force = false) {
    if (state && !force) return state;
    const [profile, goals, rp, phys] = await Promise.all([
      request('/api/runner-profile'), request('/api/goals').catch(() => ({})),
      request('/api/race-predictor').catch(() => ({})), request('/api/physiology').catch(() => ({})),
    ]);
    const fitness = phys?.trainyzeFitness || await request('/api/fitness-metrics').catch(() => null) || fallbackFitness(phys, rp);
    state = { profile: profile.profile, goal: goals.goal || {}, target: rp.target || {}, phys, fitness };
    return state;
  }

  async function saveProfile(changes) {
    const saved = await put('/api/runner-profile', { ...state.profile, ...changes });
    state.profile = saved.profile;
    state.phys = await request('/api/physiology').catch(() => state.phys);
    state.fitness = state.phys?.trainyzeFitness || await request('/api/fitness-metrics').catch(() => state.fitness) || fallbackFitness(state.phys, { target: state.target });
    return saved;
  }

  const clock = sec => {
    if (!sec) return '';
    const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  };
  const parseClock = text => {
    const parts = String(text || '').trim().split(':').map(Number);
    if (!parts.length || parts.some(n => !Number.isInteger(n) || n < 0)) return 0;
    return parts.length === 3 ? parts[0] * 3600 + parts[1] * 60 + parts[2] : parts.length === 2 ? parts[0] * 60 + parts[1] : 0;
  };
  const longDate = iso => { if (!iso) return ''; const [y, m, d] = iso.split('-').map(Number); return `${d} ${MONTHS[m - 1]} ${y}`; };
  const fmtSec = sec => `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, '0')}`;

  function status(id, text, tone = '') {
    const el = $(id);
    if (el) { el.textContent = text; el.dataset.tone = tone; }
  }

  // ─── Navet ────────────────────────────────────────────────────

  const ICONS = {
    goal: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
    prefs: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    hr: '<path d="M12 20s-7-4.4-9.2-9A5 5 0 0 1 12 6a5 5 0 0 1 9.2 5c-2.2 4.6-9.2 9-9.2 9z"/>',
    pace: '<circle cx="12" cy="13" r="8"/><path d="M12 13l4-3M12 2v3M9 2h6"/>',
    phys: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  };
  const row = (key, page, title, value, tone, attrs = '') => `<button type="button" class="ps-row" data-action="goto" data-page="${page}" ${attrs}>
      <span class="ps-icon" data-ps-tone="${tone}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[key]}</svg></span>
      <span class="ps-row-text"><b>${esc(title)}</b><small>${esc(value)}</small></span><span class="ps-chev" aria-hidden="true">›</span></button>`;

  function renderHub() {
    const { profile: p, target: t, phys, fitness } = state;
    const fit = fitness || phys?.trainyzeFitness;
    let fitCard = '';
    if (fit?.available) {
      const vo2 = fit.vo2max || {};
      const tp = fit.thresholdPace || {};
      const vDelta = ok(vo2.change28) && Math.abs(vo2.change28) >= 0.1
        ? `<span class="pf-delta" data-tone="${vo2.change28 > 0 ? 'good' : 'watch'}">${vo2.change28 > 0 ? '+' : '−'}${num(Math.abs(vo2.change28), 1)}</span>` : '';
      const pDelta = ok(tp.change28Sec) && Math.round(tp.change28Sec) !== 0
        ? `<span class="pf-delta" data-tone="${tp.change28Sec < 0 ? 'good' : 'watch'}">${tp.change28Sec < 0 ? '−' : '+'}${Math.abs(Math.round(tp.change28Sec))} ${esc(appText('s/km'))}</span>` : '';
      fitCard = `<section class="sd-card pf-fitness" aria-label="${esc(appText('VO₂max & tröskelfart'))}">
          <div class="pf-fitness-head">
            <span class="pf-fitness-kicker">${esc(appText('VO₂max & tröskelfart'))}</span>
            <span class="pf-fitness-source">${esc(vo2.sourceLabel || '')}</span>
          </div>
          <div class="pf-fitness-grid">
            <div class="pf-fitness-stat">
              <small>${esc(appText('VO₂max'))}</small>
              <div class="pf-fitness-val"><b>${num(vo2.value, 1)}</b>${vDelta}</div>
            </div>
            <div class="pf-fitness-stat">
              <small>${esc(appText('Tröskelfart'))}</small>
              <div class="pf-fitness-val"><b>${esc(tp.pace || '–')}</b>${pDelta}</div>
            </div>
          </div>
        </section>`;
    }
    const custom = Object.keys(p.paceZones || {}).filter(k => k !== 'steady');
    const goal = t.distance ? `${DIST[t.distance] || t.label} ${t.time || ''}${t.deadline ? ' · ' + longDate(t.deadline) : ''}` : appText('Inget mål satt');
    const prefs = [p.sessionsPerWeek ? appText`${p.sessionsPerWeek} pass/vecka` : '', p.longRunDay != null ? appText`långpass ${DAY_LONG[p.longRunDay]}` : '',
      p.weeklyKm ? appText`${p.weeklyKm} km/v` : ''].filter(Boolean).join(' · ') || appText('Inte angivet');
    const hr = p.hrZones?.length ? appText('Egna zoner') : phys?.lthr?.value ? appText`Från tröskelpulsen ${phys.lthr.value}` : appText('Inte angivet');
    const pace = custom.length ? `Egna: ${custom.map(k => PACES.find(x => x.key === k)?.label.toLowerCase()).filter(Boolean).join(', ')}`
      : phys?.vdot?.value ? appText`Från VDOT ${phys.vdot.value.toLocaleString(appLocale)}` : appText('Inte angivet');
    $('pf-hub').innerHTML = appMarkup`
      ${fitCard}
      <div class="ps-group">
        ${row('goal', 'pfgoal', appText('Mål'), goal, 'amber')}
        ${row('prefs', 'pfprefs', appText('Träningsönskemål'), prefs, 'green')}
      </div>
      <div class="ps-group">
        ${row('hr', 'pfhr', appText('Pulszoner'), hr, 'red')}
        ${row('pace', 'pfpace', appText('Fartzoner'), pace, 'blue')}
        ${row('phys', 'settings', appText('Fysiologi och tester'), appText('Labbtest, VDOT och tempokalkylator'), 'muted', 'data-pf-physiology')}
      </div>
      <p class="ps-note pf-hub-note">Planen och passen bygger på dina egna zoner när du har angett dem, annars på VDOT och tröskelpulsen.</p>`;
  }

  // ─── Mål ──────────────────────────────────────────────────────

  function renderGoal() {
    const { goal: g, target: t } = state;
    $('pf-goal').innerHTML = appMarkup`<form class="sd-card pf-form" id="pf-goal-form">
        <h3 class="sd-title">Huvudmålet</h3>
        <label class="pf-field"><span>Loppet</span><input name="title" maxlength="120" value="${esc(g.goal_title || '')}" placeholder="Málaga halvmaraton"></label>
        <div class="pf-row2">
          <label class="pf-field"><span>Distans</span><select name="distance">${Object.entries(DIST).map(([k, v]) =>
            `<option value="${k}"${t.distance === k ? ' selected' : ''}>${v}</option>`).join('')}</select></label>
          <label class="pf-field"><span>Måltid</span><input name="time" inputmode="numeric" value="${esc(t.time || '')}" placeholder="1:22:00"></label>
        </div>
        <label class="pf-field"><span>Datum</span><input name="date" type="date" value="${esc(t.deadline || g.goal_deadline || '')}"></label>
        <h3 class="sd-title pf-sub">Mer om målet</h3>
        <label class="pf-field"><span>Nuvarande bästa</span><input name="best" maxlength="200" value="${esc(g.current_best || '')}" placeholder="1:26:19 (Göteborgsvarvet 2026)"></label>
        <label class="pf-field"><span>Delmål</span><textarea name="secondary" maxlength="300" rows="3" placeholder="Till exempel ett testlopp på vägen">${esc(g.secondary_goal || '')}</textarea></label>
        <div class="pf-save"><span id="pf-goal-msg" role="status"></span><button type="submit" class="pf-btn">Spara målet</button></div>
      </form>
      <p class="ps-note">Distans, tid och datum styr prognosen och säsongsplanen. Ändrar du datumet byggs faserna om.</p>`;
    $('pf-goal-form').addEventListener('submit', async event => {
      event.preventDefault();
      const f = event.target.elements;
      const seconds = parseClock(f.time.value);
      if (!seconds) return status('pf-goal-msg', appText('Skriv måltiden som 1:22:00.'), 'bad');
      status('pf-goal-msg', appText('Sparar…'));
      try {
        await put('/api/race-target', { distance: f.distance.value, seconds, deadline: f.date.value || null });
        await put('/api/goals', { goalTitle: f.title.value || `${DIST[f.distance.value]} ${clock(seconds)}`, goalDeadline: f.date.value,
          currentBest: f.best.value, secondaryGoal: f.secondary.value });
        await load(true);
        status('pf-goal-msg', appText('Sparat.'), 'good');
      } catch (error) { status('pf-goal-msg', error.message, 'bad'); }
    });
  }

  // ─── Träningsönskemål ─────────────────────────────────────────

  function renderPrefs() {
    const p = state.profile;
    const days = new Set(p.preferredDays || []);
    $('pf-prefs').innerHTML = appMarkup`<form class="sd-card pf-form" id="pf-prefs-form">
        <h3 class="sd-title">Du som löpare</h3>
        <label class="pf-field"><span>Namn</span><input name="displayName" maxlength="80" value="${esc(p.displayName)}"></label>
        <label class="pf-field"><span>Bakgrund</span><select name="experience">${Object.entries(EXPERIENCE).map(([k, v]) =>
          `<option value="${k}"${p.experience === k ? ' selected' : ''}>${v}</option>`).join('')}</select></label>
        <h3 class="sd-title pf-sub">Veckan</h3>
        <div class="pf-field"><span>Dagar du kan träna</span>
          <div class="pf-days">${DAYS.map((d, i) => `<label class="pf-day"><input type="checkbox" name="day" value="${i}"${days.has(i) ? ' checked' : ''}><span>${d}</span></label>`).join('')}</div></div>
        <div class="pf-row2">
          <label class="pf-field"><span>Löppass per vecka</span><input name="sessionsPerWeek" type="number" min="1" max="14" inputmode="numeric" value="${p.sessionsPerWeek ?? ''}"></label>
          <label class="pf-field"><span>Km per vecka nu</span><input name="weeklyKm" type="number" min="0" max="350" step="1" inputmode="numeric" value="${p.weeklyKm ?? ''}"></label>
        </div>
        <label class="pf-field"><span>Långpassdag</span><select name="longRunDay"><option value="">Ingen särskild</option>${DAY_LONG.map((d, i) =>
          `<option value="${i}"${p.longRunDay === i ? ' selected' : ''}>${d[0].toUpperCase() + d.slice(1)}</option>`).join('')}</select></label>
        <label class="pf-field"><span>Önskemål om träningen</span><textarea name="trainingNotes" maxlength="1000" rows="3" placeholder="Till exempel: löpargrupp på måndagar, helst morgonpass">${esc(p.trainingNotes)}</textarea></label>
        <label class="pf-field"><span>Om dig</span><textarea name="about" maxlength="1000" rows="2">${esc(p.about)}</textarea></label>
        <div class="pf-save"><span id="pf-prefs-msg" role="status"></span><button type="submit" class="pf-btn">Spara</button></div>
      </form>
      <p class="ps-note">Dagarna, antalet pass och långpassdagen styr var planmotorn lägger passen.</p>`;
    $('pf-prefs-form').addEventListener('submit', async event => {
      event.preventDefault();
      const f = event.target.elements;
      const preferredDays = [...event.target.querySelectorAll('input[name="day"]:checked')].map(el => Number(el.value));
      const longRunDay = f.longRunDay.value === '' ? null : Number(f.longRunDay.value);
      if (longRunDay != null && !preferredDays.includes(longRunDay)) return status('pf-prefs-msg', appText('Långpassdagen behöver vara en av dina dagar.'), 'bad');
      status('pf-prefs-msg', appText('Sparar…'));
      try {
        await saveProfile({ displayName: f.displayName.value, experience: f.experience.value, preferredDays, longRunDay,
          sessionsPerWeek: f.sessionsPerWeek.value === '' ? null : Number(f.sessionsPerWeek.value),
          weeklyKm: f.weeklyKm.value === '' ? null : Number(f.weeklyKm.value),
          trainingNotes: f.trainingNotes.value, about: f.about.value });
        status('pf-prefs-msg', appText('Sparat.'), 'good');
      } catch (error) { status('pf-prefs-msg', error.message, 'bad'); }
    });
  }

  // ─── Pulszoner ────────────────────────────────────────────────

  // Friels löpzoner från tröskelpulsen: Z1 under 85 %, Z2 85–89, Z3 90–94, Z4 95–99, Z5 100+.
  function friel(lthr, maxHr) {
    const r = share => Math.round(lthr * share);
    const top = Math.min(maxHr || r(1.06), 250);
    return [[r(0.65), r(0.85) - 1], [r(0.85), r(0.90) - 1], [r(0.90), r(0.95) - 1], [r(0.95), lthr - 1], [lthr, Math.max(top, lthr + 1)]]
      .map(([min, max]) => ({ min, max }));
  }

  function hrInputs(zones) {
    return zones.map((z, i) => appMarkup`<div class="pf-zone" data-z="${i + 1}">
        <span class="pf-zone-name"><b>Z${i + 1}</b><small>${HR_USE[i]}</small></span>
        <input name="min${i}" type="number" min="25" max="250" inputmode="numeric" value="${z?.min ?? ''}" aria-label="Z${i + 1} från">
        <span class="pf-dash">–</span>
        <input name="max${i}" type="number" min="25" max="250" inputmode="numeric" value="${z?.max ?? ''}" aria-label="Z${i + 1} till">
      </div>`).join('');
  }

  function renderHr() {
    const p = state.profile, lthr = state.phys?.lthr;
    const own = p.hrZones?.length === 5;
    const zones = own ? p.hrZones : lthr?.value ? friel(lthr.value, p.maxHr) : Array(5).fill(null);
    $('pf-hr').innerHTML = appMarkup`
      <section class="sd-card pf-state" data-own="${own}">
        <b>${own ? appText('Planen använder dina egna pulszoner') : appText('Planen använder tröskelpulsen')}</b>
        <small>${own ? appText('Passens pulsintervall räknas från zonerna nedan.') : lthr?.value
          ? appText`${lthr.value} slag/min ${lthr.source === 'garmin' ? appText('från klockan') : lthr.source === 'estimated' ? appText('(uppskattad)') : appText('(din egen)')}. Fälten nedan visar vad det motsvarar.` : appText('Ingen tröskelpuls än.')}</small>
      </section>
      <form class="sd-card pf-form" id="pf-hr-form">
        <div class="pf-row2">
          <label class="pf-field"><span>Maxpuls</span><input name="maxHr" type="number" min="80" max="250" inputmode="numeric" value="${p.maxHr ?? ''}"></label>
          <label class="pf-field"><span>Vilopuls</span><input name="restingHr" type="number" min="25" max="150" inputmode="numeric" value="${p.restingHr ?? ''}"></label>
        </div>
        <h3 class="sd-title pf-sub">Zonerna (slag/min)</h3>
        <div class="pf-zones">${hrInputs(zones)}</div>
        <p class="ps-note">Varje zon börjar direkt efter den förra. Z1–Z2 blir lugna pass, Z3 maratonfart, Z4 tröskel och Z5 intervaller.</p>
        <div class="pf-actions">
          ${lthr?.value ? appMarkup`<button type="button" class="pf-btn quiet" id="pf-hr-fill">Fyll i från tröskelpulsen</button>` : ''}
          ${own ? appMarkup('<button type="button" class="pf-btn quiet" id="pf-hr-reset">Använd tröskelpulsen igen</button>') : ''}
        </div>
        <div class="pf-save"><span id="pf-hr-msg" role="status"></span><button type="submit" class="pf-btn">Spara pulszonerna</button></div>
      </form>`;
    const form = $('pf-hr-form');
    // Ändras en övre gräns flyttas nästa zons nedre gräns med, så att zonerna hänger ihop.
    form.addEventListener('input', event => {
      const m = event.target.name.match(/^max(\d)$/);
      if (m && Number(m[1]) < 4 && event.target.value) form.elements[`min${Number(m[1]) + 1}`].value = Number(event.target.value) + 1;
    });
    $('pf-hr-fill')?.addEventListener('click', () => {
      friel(lthr.value, Number(form.elements.maxHr.value) || null).forEach((z, i) => {
        form.elements[`min${i}`].value = z.min; form.elements[`max${i}`].value = z.max;
      });
      status('pf-hr-msg', appText('Ifyllt från tröskelpulsen. Spara för att använda zonerna.'));
    });
    $('pf-hr-reset')?.addEventListener('click', async () => {
      status('pf-hr-msg', appText('Sparar…'));
      try { await saveProfile({ hrZones: [] }); renderHr(); status('pf-hr-msg', appText('Planen använder tröskelpulsen igen.'), 'good'); }
      catch (error) { status('pf-hr-msg', error.message, 'bad'); }
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const f = form.elements;
      const hrZones = [0, 1, 2, 3, 4].map(i => ({ min: f[`min${i}`].value, max: f[`max${i}`].value }));
      const empty = hrZones.every(z => !z.min && !z.max);
      status('pf-hr-msg', appText('Sparar…'));
      try {
        await saveProfile({ maxHr: f.maxHr.value || null, restingHr: f.restingHr.value || null,
          hrZones: empty ? [] : hrZones.map(z => ({ min: Number(z.min), max: Number(z.max) })) });
        renderHr();
        status('pf-hr-msg', appText('Sparat. Nya pass får pulsen från dina zoner.'), 'good');
      } catch (error) { status('pf-hr-msg', error.message, 'bad'); }
    });
  }

  // ─── Fartzoner ────────────────────────────────────────────────

  function renderPace() {
    const p = state.profile, zones = state.phys?.zones || {};
    const own = p.paceZones || {};
    const ownCount = Object.keys(own).filter(k => k !== 'steady').length;
    const rows = PACES.map(z => {
      const auto = zones[z.zone];
      const mine = own[z.key];
      // Platshållaren visar VDOT-tempot när zonen inte är egen.
      const ph = (sec, fallback) => mine ? '' : auto && auto.source !== 'manual' ? fmtSec(sec) : fallback;
      return appMarkup`<div class="pf-zone pf-pace" data-own="${Boolean(mine)}">
          <span class="pf-zone-name"><b>${esc(z.label)}</b><small>${esc(z.sub)}</small></span>
          <input name="${z.key}-fast" inputmode="numeric" placeholder="${esc(ph(auto?.lowSec, appText('snabb')))}" value="${esc(mine?.fast || '')}" aria-label="${esc(z.label)} ${esc(appText('snabbast'))}">
          <span class="pf-dash">–</span>
          <input name="${z.key}-slow" inputmode="numeric" placeholder="${esc(ph(auto?.highSec, appText('lugn')))}" value="${esc(mine?.slow || '')}" aria-label="${esc(z.label)} ${esc(appText('långsammast'))}">
        </div>`;
    }).join('');
    $('pf-pace').innerHTML = appMarkup`
      <section class="sd-card pf-state" data-own="${ownCount > 0}">
        <b>${ownCount ? appText`Planen använder ${ownCount === PACES.length ? appText('dina egna fartzoner') : appText('dina egna zoner där du har fyllt i')}` : appText('Planen använder VDOT-tempona')}</b>
        <small>${ownCount ? appText('Tomma rader följer VDOT.') : appText`VDOT ${String(state.phys?.vdot?.value ?? '–').replace('.', ',')}. Fyll i en rad för att ersätta just den zonen.`}</small>
      </section>
      <form class="sd-card pf-form" id="pf-pace-form">
        <div class="pf-pace-head"><span></span><small>snabbast</small><span></span><small>långsammast</small></div>
        <div class="pf-zones">${rows}</div>
        <p class="ps-note">Skriv tempo som min:sek per km, till exempel 3:55. Grå siffror är VDOT-tempot som gäller om raden är tom.</p>
        <div class="pf-actions">${ownCount ? appMarkup('<button type="button" class="pf-btn quiet" id="pf-pace-reset">Använd VDOT för alla</button>') : ''}</div>
        <div class="pf-save"><span id="pf-pace-msg" role="status"></span><button type="submit" class="pf-btn">Spara fartzonerna</button></div>
      </form>`;
    const form = $('pf-pace-form');
    $('pf-pace-reset')?.addEventListener('click', async () => {
      status('pf-pace-msg', appText('Sparar…'));
      try {
        const keep = own.steady ? { steady: own.steady } : {};
        await saveProfile({ paceZones: keep }); renderPace(); status('pf-pace-msg', appText('Planen använder VDOT igen.'), 'good');
      } catch (error) { status('pf-pace-msg', error.message, 'bad'); }
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const paceZones = own.steady ? { steady: own.steady } : {};
      for (const z of PACES) {
        const fast = form.elements[`${z.key}-fast`].value.trim(), slow = form.elements[`${z.key}-slow`].value.trim();
        if (fast || slow) paceZones[z.key] = { fast, slow };
      }
      status('pf-pace-msg', appText('Sparar…'));
      try { await saveProfile({ paceZones }); renderPace(); status('pf-pace-msg', appText('Sparat. Nya pass får tempot från dina zoner.'), 'good'); }
      catch (error) { status('pf-pace-msg', error.message, 'bad'); }
    });
  }

  // ─── Laddning ─────────────────────────────────────────────────

  const ROOMS = { profile: ['pf-hub', renderHub], pfgoal: ['pf-goal', renderGoal], pfprefs: ['pf-prefs', renderPrefs],
    pfhr: ['pf-hr', renderHr], pfpace: ['pf-pace', renderPace] };

  window.loadProfileRoom = async id => {
    const [rootId, render] = ROOMS[id] || [];
    const root = $(rootId);
    if (!root) return;
    if (!root.innerHTML.trim()) root.innerHTML = appMarkup('<p class="pf-muted">Hämtar…</p>');
    try { await load(id === 'profile'); render(); }
    catch (error) { root.innerHTML = `<p class="pf-muted">${esc(error.message || appText('Kunde inte hämtas.'))}</p>`; }
  };

  // Fysiologi och tester ligger kvar på profilsidan, under fliken Fysiologi.
  document.addEventListener('click', event => {
    if (event.target.closest('[data-pf-physiology]')) setTimeout(() => setProfileTab('physiology'), 0);
  });
})();
