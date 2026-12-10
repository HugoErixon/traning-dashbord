// Planbyggaren i mobilappen: kortet "Din plan" överst på Löpning och sidan
// page-planbuilder där löparen väljer mål, löpdagar och kvalitetsdagar.
//
//   GET    /api/plan-builder        valen, målet, läget och om det finns en plan
//   POST   /api/plan-builder/check  vad målet kräver (toppvolym, kvalitet, långpass)
//   POST   /api/plan-builder/build  sparar valen och bygger planen (fyra veckor)
//   DELETE /api/plan-builder        tar bort planerade pass från i dag och framåt
//
// Kraven kommer som siffror från servern (plan_builder.py) och texten skrivs här.
// Allt är regelbaserat. Kortet ritas av window.loadPlanCard() (från lopning.js)
// och sidan av window.loadPlanBuilder() (från goto()).
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 0) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });

  const DIST = { '5k': '5 km', '10k': '10 km', half: 'Halvmaraton', marathon: 'Maraton' };
  const DIST_ORDER = ['5k', '10k', 'half', 'marathon'];
  const DEFAULT_TIME = { '5k': 1500, '10k': 3000, half: 6300, marathon: 13500 };
  const DAYS = () => [appText('Mån'), appText('Tis'), appText('Ons'), appText('Tor'), appText('Fre'), appText('Lör'), appText('Sön')];
  const DAY_LONG = () => [appText('måndag'), appText('tisdag'), appText('onsdag'), appText('torsdag'), appText('fredag'), appText('lördag'), appText('söndag')];

  async function api(url, options) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Något gick fel.'));
    return data;
  }
  const post = (url, body, method = 'POST') => api(url, {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
  });

  function clock(sec) {
    if (!(sec > 0)) return '';
    sec = Math.round(sec);
    const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }

  // "1:22", "1:22:00", "82:00" eller "45" (minuter) → sekunder.
  function parseClock(text, distance) {
    const parts = String(text || '').trim().replace(/[.,]/g, ':').split(':').filter(Boolean).map(Number);
    if (!parts.length || parts.some(n => !Number.isFinite(n) || n < 0)) return null;
    let sec;
    if (parts.length === 3) sec = parts[0] * 3600 + parts[1] * 60 + parts[2];
    else if (parts.length === 2) {
      // "1:22" på halvmara/mara är timmar:minuter, "19:30" på 5 km minuter:sekunder.
      const hours = (distance === 'half' || distance === 'marathon') && parts[0] < 10;
      sec = hours ? parts[0] * 3600 + parts[1] * 60 : parts[0] * 60 + parts[1];
    } else sec = parts[0] * 60;
    return sec >= 600 && sec <= 43200 ? Math.round(sec) : null;
  }

  function isoDate(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  function addDays(days) { const d = new Date(); d.setDate(d.getDate() + days); return isoDate(d); }
  function prettyDate(iso) {
    const [y, m, d] = String(iso).split('-').map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(appLocale, { day: 'numeric', month: 'long', year: 'numeric' });
  }

  let builderData = null;
  async function loadBuilderData(force = false) {
    if (builderData && !force) return builderData;
    builderData = await api('/api/plan-builder');
    return builderData;
  }

  function refreshEverything() {
    builderData = null;
    window.invalidatePlanRoom?.();
    window.invalidateCalendar?.();
    try { if (typeof loadPlan === 'function') loadPlan(); } catch { /* planlistan laddas igen när den behövs */ }
  }


  // ─── Kortet på Löpning ────────────────────────────────────────

  const ICON_PLAN = `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="5" width="17" height="15" rx="3"/>
    <path d="M3.5 10h17M8 3v4M16 3v4"/><path d="M8.5 14.5l2 2 4-4"/></svg>`;

  function emptyCard() {
    return appMarkup`<div class="pb-card pb-empty">
        <span class="pb-empty-icon">${ICON_PLAN}</span>
        <span class="st-pass-kicker">Träningsplan</span>
        <h3>Ingen plan än</h3>
        <p>Berätta vad du siktar på och när du kan springa. Trainyze bygger en plan utifrån din egen träning.</p>
        <button type="button" class="pb-primary" data-action="goto" data-page="planbuilder">Skapa min plan</button>
      </div>`;
  }

  function phaseStrip(weeks) {
    return `<div class="pb-strip" aria-hidden="true">${weeks.map(w =>
      `<i data-phase="${esc(w.phase)}"${w.current ? ' data-now' : ''}${w.past ? ' data-past' : ''}${w.recovery ? ' data-rec' : ''}></i>`).join('')}</div>`;
  }

  function planCard(data, season) {
    const target = data.target || {};
    const weeks = season?.available ? season.weeks || [] : [];
    const race = season?.race || {};
    const current = weeks.find(w => w.current);
    const phaseWeeks = current ? weeks.filter(w => w.phase === current.phase) : [];
    const name = race.label || DIST[target.distance] || appText('Din plan');
    const goal = target.goalSeconds ? clock(target.goalSeconds) : '';
    const facts = [DIST[target.distance] ? appText(DIST[target.distance]) : '', goal ? appText`mål ${goal}` : '',
      target.raceDate ? prettyDate(target.raceDate) : ''].filter(Boolean).join(' · ');
    const weeksLeft = race.weeksLeft ?? null;
    const phase = current ? appText`${current.phaseLabel} · vecka ${phaseWeeks.indexOf(current) + 1} av ${phaseWeeks.length}` : '';
    return appMarkup`<div class="pb-card pb-has">
        <div class="pb-has-top">
          <span class="pb-has-name"><span class="st-pass-kicker">Din plan</span><strong>${esc(name)}</strong><small>${esc(facts)}</small></span>
          ${weeksLeft != null ? appMarkup`<span class="pb-count"><b>${weeksLeft}</b><small>veckor kvar</small></span>` : ''}
        </div>
        ${weeks.length ? phaseStrip(weeks) : ''}
        ${current ? `<div class="pb-phase" data-phase="${esc(current.phase)}"><i></i><span>${esc(phase)}</span>
          <b>${num(current.targetKm)} km${current.recovery ? appText(' · lätt vecka') : ''}</b></div>` : ''}
        <div class="pb-actions">
          <button type="button" class="pb-btn" data-action="goto" data-page="planroom">Hela säsongen</button>
          <button type="button" class="pb-btn" data-action="goto" data-page="planbuilder">Ändra planen</button>
          <button type="button" class="pb-btn pb-icon-btn" data-pb-remove aria-label="Ta bort planen">
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
              stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13"/></svg></button>
        </div>
        <div class="pb-confirm" hidden>
          <p>Ta bort planen? Alla planerade pass från i dag och framåt försvinner. Genomförda pass och ditt mål ligger kvar.</p>
          <div class="pb-confirm-actions">
            <button type="button" class="pb-btn" data-pb-cancel>Avbryt</button>
            <button type="button" class="pb-btn pb-danger" data-pb-confirm>Ta bort planen</button>
          </div>
        </div>
      </div>`;
  }

  window.loadPlanCard = async () => {
    const root = $('lp-plan');
    if (!root) return;
    if (!root.innerHTML.trim()) root.innerHTML = appMarkup('<div class="pb-card"><span class="st-pass-kicker">Din plan</span><p class="pb-muted">Laddar…</p></div>');
    try {
      const data = await loadBuilderData(true);
      if (!data.hasPlan) { root.innerHTML = emptyCard(); return; }
      const season = await api('/api/season-plan').catch(() => null);
      root.innerHTML = planCard(data, season);
    } catch {
      root.innerHTML = appMarkup('<div class="pb-card"><span class="st-pass-kicker">Din plan</span><p class="pb-muted">Planen kunde inte hämtas.</p></div>');
    }
  };

  document.addEventListener('click', async event => {
    const card = event.target.closest('#lp-plan .pb-has');
    if (!card) return;
    const confirmBox = card.querySelector('.pb-confirm');
    if (event.target.closest('[data-pb-remove]')) { confirmBox.hidden = false; return; }
    if (event.target.closest('[data-pb-cancel]')) { confirmBox.hidden = true; return; }
    const button = event.target.closest('[data-pb-confirm]');
    if (!button) return;
    button.disabled = true;
    button.textContent = appText('Tar bort…');
    try {
      await api('/api/plan-builder', { method: 'DELETE' });
      refreshEverything();
      window.loadRunning?.();
    } catch (error) {
      confirmBox.querySelector('p').textContent = error.message;
      button.disabled = false;
      button.textContent = appText('Försök igen');
    }
  });


  // ─── Planbyggaren ─────────────────────────────────────────────

  const STEPS = ['Mål', 'Dagar', 'Kvalitet', 'Planen'];
  let st = null;     // valen
  let step = 0;
  let req = null;    // kraven för valen
  let reqKey = '';

  function initialState(data) {
    const s = data.setup;
    const t = data.target || {};
    const future = t.raceDate && t.raceDate > addDays(21) ? t.raceDate : '';
    const distance = s?.distance || (DIST[t.distance] ? t.distance : 'half');
    let days = s?.days || data.profile?.days || [];
    if (days.length < 2) days = [1, 2, 3, 5, 6];
    let longDay = s?.longRunDay ?? data.profile?.longRunDay;
    if (!days.includes(longDay)) longDay = days.includes(6) ? 6 : days.at(-1);
    return {
      distance,
      goalSeconds: s?.goalSeconds || t.goalSeconds || DEFAULT_TIME[distance],
      raceDate: s?.raceDate || future || addDays(16 * 7),
      raceName: s?.raceName || '',
      days: [...days], longRunDay: longDay,
      qualityDays: s?.qualityDays?.length ? [...s.qualityDays] : defaultQualityDays(days, longDay, s?.quality || data.requirements?.quality || 2),
      quality: s?.quality || data.requirements?.quality || 2,
      kind: s?.kind || 'classic',
      peakKm: s?.peakKm || null,
      peakTouched: Boolean(s?.peakKm),
    };
  }

  // Kvalitetsdagar som förslag: bort från långpasset och från varandra.
  function defaultQualityDays(days, longDay, count) {
    const pool = days.filter(d => d !== longDay);
    const gap = (a, b) => Math.min(Math.abs(a - b), 7 - Math.abs(a - b));
    let best = [], bestScore = -1;
    const combos = (arr, k, start = 0, acc = []) => {
      if (acc.length === k) {
        const pts = [...acc, longDay];
        const minGap = Math.min(...pts.flatMap((a, i) => pts.slice(i + 1).map(b => gap(a, b))));
        const prefer = acc.filter(d => d === 1 || d === 3).length;
        const score = minGap * 10 + prefer;
        if (score > bestScore) { bestScore = score; best = [...acc]; }
        return;
      }
      for (let i = start; i < arr.length; i++) combos(arr, k, i + 1, [...acc, arr[i]]);
    };
    combos(pool, Math.min(count, pool.length));
    return best.sort((a, b) => a - b);
  }

  function chip(label, attrs, pressed, extra = '') {
    return `<button type="button" class="pb-chip" aria-pressed="${pressed}" ${attrs}>${esc(label)}${extra}</button>`;
  }

  function stepGoal() {
    const dist = DIST_ORDER.map(k => chip(appText(DIST[k]), `data-pb-dist="${k}"`, st.distance === k)).join('');
    return appMarkup`<section class="pb-step">
        <h3>Vad siktar du på?</h3>
        <label class="pb-label">Distans</label>
        <div class="pb-chips pb-chips-4">${dist}</div>
        <div class="pb-row2">
          <label class="pb-field"><span class="pb-label">Måltid</span>
            <input id="pb-time" inputmode="numeric" autocomplete="off" value="${esc(clock(st.goalSeconds))}" placeholder="${esc(clock(DEFAULT_TIME[st.distance]))}"></label>
          <label class="pb-field"><span class="pb-label">Loppdag</span>
            <input id="pb-date" type="date" value="${esc(st.raceDate)}" min="${addDays(21)}" max="${addDays(550)}"></label>
        </div>
        <label class="pb-field"><span class="pb-label">Loppets namn (valfritt)</span>
          <input id="pb-name" maxlength="40" autocomplete="off" value="${esc(st.raceName)}" placeholder="Till exempel Göteborgsvarvet"></label>
        <p class="pb-hint" id="pb-goal-hint"></p>
      </section>`;
  }

  function stepDays() {
    const days = DAYS().map((label, d) => chip(label, `data-pb-day="${d}"`, st.days.includes(d))).join('');
    const longs = st.days.map(d => chip(DAYS()[d], `data-pb-long="${d}"`, st.longRunDay === d)).join('');
    return appMarkup`<section class="pb-step">
        <h3>När kan du springa?</h3>
        <label class="pb-label">Dagar du kan springa</label>
        <div class="pb-chips pb-chips-7">${days}</div>
        <p class="pb-hint">${appText`${st.days.length} dagar valda. Trainyze använder så många som veckans volym behöver, inte alltid alla.`} ${st.days.length < 3 ? appText('Tre dagar eller fler ger en jämnare uppbyggnad.') : ''}</p>
        <label class="pb-label">Långpassdag</label>
        <div class="pb-chips pb-chips-wrap">${longs}</div>
        <p class="pb-hint">Långpasset är veckans längsta lugna pass. Lägg det där du har mest tid.</p>
      </section>`;
  }

  function stepQuality() {
    const recommended = req?.quality ?? builderData?.requirements?.quality ?? 2;
    const counts = [1, 2, 3].map(n => chip(String(n), `data-pb-q="${n}"`, st.quality === n,
      n === recommended ? appMarkup`<small>Förslag</small>` : '')).join('');
    const pool = st.days.filter(d => d !== st.longRunDay);
    const qdays = pool.map(d => chip(DAYS()[d], `data-pb-qday="${d}"`, st.qualityDays.includes(d))).join('');
    const chosen = st.qualityDays.length;
    const note = chosen < st.quality
      ? appText`Du har valt ${chosen} ${chosen === 1 ? appText('dag') : appText('dagar')}, så det blir högst ${chosen} kvalitetspass i veckan.`
      : appText('Trainyze lägger kvalitetspassen på de här dagarna, med lugna dagar emellan när det går.');
    const kind = (key, title, text) => `<button type="button" class="pb-kind" data-pb-kind="${key}" aria-pressed="${st.kind === key}">
        <b>${esc(title)}</b><small>${esc(text)}</small></button>`;
    return appMarkup`<section class="pb-step">
        <h3>Kvalitetspassen</h3>
        <label class="pb-label">Kvalitetspass i veckan</label>
        <div class="pb-chips pb-chips-3">${counts}</div>
        <p class="pb-hint">Kvalitetspass är de hårdare passen: tröskel, intervaller och loppfart. Resten springer du lugnt.</p>
        <label class="pb-label">Dagar som passar för kvalitet</label>
        <div class="pb-chips pb-chips-wrap">${qdays}</div>
        <p class="pb-hint">${esc(note)}</p>
        <label class="pb-label">Typ av kvalitet</label>
        <div class="pb-kinds">
          ${kind('classic', appText('Tröskel och intervaller'), appText('Ett tröskelpass och ett snabbare intervallpass. Det vanliga upplägget för ett tidsmål.'))}
          ${kind('threshold', appText('Norsk tröskel'), appText('Flera kontrollerade tröskelpass i korta drag i stället för hårda intervaller. Kräver vana.'))}
        </div>
      </section>`;
  }

  // Vad målet kräver, i klartext.
  function requirementLines(r) {
    const goal = clock(r.goalSeconds);
    const dist = appText(DIST[r.distance]);
    const lines = [
      goal ? appText`${dist} på ${goal} kräver runt <b>${r.recommendedPeakKm} km i veckan</b> när volymen är som högst.`
        : appText`${dist} kräver runt <b>${r.recommendedPeakKm} km i veckan</b> när volymen är som högst.`,
      r.quality >= 2 ? appText`Minst <b>${r.quality} kvalitetspass i veckan</b> som blir längre och snabbare mot loppet.`
        : appText('<b>Ett kvalitetspass i veckan</b> som blir längre och snabbare mot loppet.'),
      appText`Volymen byggs sakta: <b>högst ${r.weeklyGrowthPct} % mer i veckan</b>, och var ${r.recoveryEvery}:e vecka är lättare.`,
      appText`Långpasset växer till <b>${r.longRunKm} km</b>.`,
      appText('Ungefär <b>80 % av tiden springer du lugnt</b>. Det är där grunden byggs.'),
    ];
    return lines;
  }

  function situationLines(r) {
    const out = [];
    out.push(appText`Du springer i snitt <b>${r.baseKm} km i veckan</b> nu, och det är ${r.weeksLeft} veckor kvar till loppet.`);
    const now = clock(r.currentSeconds), realistic = clock(r.realisticSeconds);
    if (r.verdict === 'reached') out.push({ tone: 'good', text: appText`Din form räcker redan för målet (${now} i dag). Planen handlar om att hålla och vässa den.` });
    else if (r.verdict === 'realistic') out.push({ tone: 'good', text: appText`Målet är inom räckhåll med jämn träning. Din form i dag motsvarar ${now}.` });
    else if (r.verdict === 'ambitious') out.push({ tone: 'watch', text: appText`Målet är ambitiöst. Din form i dag motsvarar ${now}, så träningen behöver gå bra hela vägen.` });
    else if (r.verdict === 'hard') out.push({ tone: 'bad', text: appText`Målet ligger långt från din form i dag (${now}). Runt ${realistic} är mer realistiskt på den här tiden.` });
    if (r.volumeLimited) out.push({ tone: 'watch', text: appText`Med säker ökning hinner du bygga till ungefär ${r.reachablePeakKm} km i veckan före loppet, så planen toppar där.` });
    if (r.shortTime) out.push({ tone: 'watch', text: appText`Det är kort tid till loppet. ${r.minWeeks} veckor eller mer ger bättre förutsättningar.` });
    return out;
  }

  function peakRange(r) {
    const lo = Math.max(10, Math.round(r.baseKm));
    const hi = Math.max(lo + 4, Math.min(Math.round(r.baseKm * 1.6), r.recommendedPeakKm + 10));
    return [lo, hi];
  }

  function stepSummary() {
    if (!req) return appMarkup`<section class="pb-step"><h3>Din plan</h3><p class="pb-muted" id="pb-req-status">Räknar…</p></section>`;
    const r = req;
    const [lo, hi] = peakRange(r);
    if (!st.peakTouched || !st.peakKm) st.peakKm = r.suggestedPeakKm;
    st.peakKm = Math.min(hi, Math.max(lo, st.peakKm));
    const over = st.peakKm > r.reachablePeakKm;
    const sit = situationLines(r).map(line => typeof line === 'string'
      ? `<li>${line}</li>` : `<li data-tone="${line.tone}">${line.text}</li>`).join('');
    const days = st.days.map(d => DAYS()[d]).join(', ');
    const qdays = st.qualityDays.length ? st.qualityDays.map(d => DAYS()[d]).join(', ') : appText('Trainyze väljer');
    const replace = builderData?.hasPlan
      ? appMarkup`<p class="pb-hint pb-center">Din nuvarande plan från i dag och framåt ersätts. Genomförda pass ligger kvar.</p>` : '';
    return appMarkup`<section class="pb-step">
        <h3>Det här krävs</h3>
        <ul class="pb-req">${requirementLines(r).map(l => `<li>${l}</li>`).join('')}</ul>
        <h4 class="pb-sub">Ditt läge</h4>
        <ul class="pb-req pb-sit">${sit}</ul>
        <h4 class="pb-sub">Toppvolym</h4>
        <div class="pb-peak">
          <button type="button" class="pb-step-btn" data-pb-peak="-2" aria-label="Minska toppvolymen">−</button>
          <span class="pb-peak-val"><b>${st.peakKm}</b><small>km/vecka på toppen</small></span>
          <button type="button" class="pb-step-btn" data-pb-peak="2" aria-label="Öka toppvolymen">+</button>
        </div>
        <p class="pb-hint pb-center${over ? ' pb-warn' : ''}">${over
          ? appText`Över vad som hinns byggas säkert (${r.reachablePeakKm} km). Planen ökar då snabbare än 10 % i veckan.`
          : st.peakKm === r.suggestedPeakKm ? appText('Trainyzes förslag.') : appText`Trainyzes förslag är ${r.suggestedPeakKm} km.`}</p>
        <dl class="pb-recap">
          <div><dt>Mål</dt><dd>${esc(appText(DIST[st.distance]))} ${esc(clock(st.goalSeconds))} · ${esc(prettyDate(st.raceDate))}</dd></div>
          <div><dt>Löpdagar</dt><dd>${esc(days)}</dd></div>
          <div><dt>Långpass</dt><dd>${esc(DAY_LONG()[st.longRunDay])}</dd></div>
          <div><dt>Kvalitet</dt><dd>${esc(appText`${st.quality} i veckan`)} · ${esc(qdays)}</dd></div>
        </dl>
        ${replace}
      </section>`;
  }

  function stepDone(result) {
    return appMarkup`<section class="pb-step pb-done">
        <span class="pb-done-icon"><svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="2.6"
          stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>
        <h3>Planen är klar</h3>
        <p>${appText`${result.applied} pass ligger i kalendern de närmaste fyra veckorna. Säsongen fram till loppet är lagd, och nya veckor fylls på med tempon efter hur passen går.`}</p>
        <button type="button" class="pb-primary" data-action="goto" data-page="running">Visa planen</button>
      </section>`;
  }

  function render() {
    const root = $('pb-body');
    if (!root || !st) return;
    const progress = STEPS.map((label, i) =>
      `<li${i === step ? ' data-now' : i < step ? ' data-done' : ''}><i></i><span>${esc(appText(label))}</span></li>`).join('');
    const body = [stepGoal, stepDays, stepQuality, stepSummary][step]();
    const last = step === STEPS.length - 1;
    root.innerHTML = `<ol class="pb-progress">${progress}</ol>${body}
      <p class="pb-error" id="pb-error" role="alert" hidden></p>
      <div class="pb-nav">
        ${step > 0 ? appMarkup`<button type="button" class="pb-btn pb-back" data-pb-prev>Tillbaka</button>` : ''}
        <button type="button" class="pb-primary" data-pb-next${last && !req ? ' disabled' : ''}>${last ? appText('Bygg planen') : appText('Nästa')}</button>
      </div>`;
    if (step === 0) goalHint();
    if (last && !req) fetchRequirements();
  }

  function showError(text) {
    const el = $('pb-error');
    if (!el) return;
    el.textContent = text || '';
    el.hidden = !text;
  }

  function readGoal() {
    const time = parseClock($('pb-time')?.value, st.distance);
    const dateValue = $('pb-date')?.value || '';
    st.raceName = ($('pb-name')?.value || '').trim();
    if (time) st.goalSeconds = time;
    if (dateValue) st.raceDate = dateValue;
    if (!time) return appText('Skriv måltiden som t.ex. 1:45:00 eller 24:30.');
    if (!dateValue || dateValue < addDays(21)) return appText('Loppet behöver ligga minst tre veckor fram.');
    if (dateValue > addDays(550)) return appText('Loppet kan ligga högst ett och ett halvt år fram.');
    return '';
  }

  function goalHint() {
    const el = $('pb-goal-hint');
    const vdot = builderData?.vdot;
    if (!el) return;
    const weeks = Math.floor((new Date(st.raceDate + 'T12:00:00') - new Date()) / (7 * 864e5));
    el.textContent = [weeks > 0 ? appText`${weeks} veckor till loppet.` : '',
      vdot ? appText`Din form i dag: VDOT ${num(vdot, 1)}.` : ''].filter(Boolean).join(' ');
  }

  async function fetchRequirements() {
    const key = [st.distance, st.goalSeconds, st.raceDate].join('|');
    if (req && reqKey === key) return req;
    try {
      req = await post('/api/plan-builder/check', { distance: st.distance, goalSeconds: st.goalSeconds, raceDate: st.raceDate });
      reqKey = key;
      if (step === STEPS.length - 1) render();
    } catch (error) {
      const status = $('pb-req-status');
      if (status) status.textContent = error.message;
    }
    return req;
  }

  async function build(button) {
    button.disabled = true;
    button.textContent = appText('Bygger planen…');
    showError('');
    try {
      const result = await post('/api/plan-builder/build', {
        distance: st.distance, goalSeconds: st.goalSeconds, raceDate: st.raceDate, raceName: st.raceName,
        days: st.days, longRunDay: st.longRunDay, qualityDays: st.qualityDays, quality: st.quality,
        kind: st.kind, peakKm: st.peakKm,
      });
      refreshEverything();
      const root = $('pb-body');
      if (root) root.innerHTML = stepDone(result);
      window.scrollTo(0, 0);
    } catch (error) {
      showError(error.message);
      button.disabled = false;
      button.textContent = appText('Bygg planen');
    }
  }

  document.addEventListener('click', event => {
    if (!event.target.closest('#pb-body') || !st) return;
    const t = event.target;
    const dist = t.closest('[data-pb-dist]');
    if (dist) {
      readGoal();
      const before = st.distance;
      st.distance = dist.dataset.pbDist;
      if (before !== st.distance) st.goalSeconds = DEFAULT_TIME[st.distance];
      req = null; render(); return;
    }
    const day = t.closest('[data-pb-day]');
    if (day) {
      const d = Number(day.dataset.pbDay);
      if (st.days.includes(d)) {
        if (st.days.length <= 2) return;
        st.days = st.days.filter(x => x !== d);
      } else st.days = [...st.days, d].sort((a, b) => a - b);
      if (!st.days.includes(st.longRunDay)) st.longRunDay = st.days.includes(6) ? 6 : st.days.at(-1);
      st.qualityDays = st.qualityDays.filter(x => st.days.includes(x) && x !== st.longRunDay);
      render(); return;
    }
    const long = t.closest('[data-pb-long]');
    if (long) {
      st.longRunDay = Number(long.dataset.pbLong);
      st.qualityDays = st.qualityDays.filter(x => x !== st.longRunDay);
      render(); return;
    }
    const q = t.closest('[data-pb-q]');
    if (q) {
      st.quality = Number(q.dataset.pbQ);
      if (st.qualityDays.length < st.quality) {
        const extra = defaultQualityDays(st.days, st.longRunDay, st.quality).filter(d => !st.qualityDays.includes(d));
        st.qualityDays = [...st.qualityDays, ...extra.slice(0, st.quality - st.qualityDays.length)].sort((a, b) => a - b);
      }
      render(); return;
    }
    const qd = t.closest('[data-pb-qday]');
    if (qd) {
      const d = Number(qd.dataset.pbQday);
      st.qualityDays = st.qualityDays.includes(d) ? st.qualityDays.filter(x => x !== d) : [...st.qualityDays, d].sort((a, b) => a - b);
      render(); return;
    }
    const kind = t.closest('[data-pb-kind]');
    if (kind) { st.kind = kind.dataset.pbKind; render(); return; }
    const peak = t.closest('[data-pb-peak]');
    if (peak && req) {
      const [lo, hi] = peakRange(req);
      st.peakKm = Math.min(hi, Math.max(lo, st.peakKm + Number(peak.dataset.pbPeak)));
      st.peakTouched = true;
      render(); return;
    }
    if (t.closest('[data-pb-prev]')) {
      if (step === 0) return;
      step -= 1; render(); window.scrollTo(0, 0); return;
    }
    const next = t.closest('[data-pb-next]');
    if (next) {
      if (step === 0) {
        const problem = readGoal();
        if (problem) { showError(problem); return; }
        fetchRequirements();
      }
      if (step === STEPS.length - 1) { build(next); return; }
      step += 1; render(); window.scrollTo(0, 0);
    }
  });

  document.addEventListener('change', event => {
    if (!st || !event.target.closest('#pb-body')) return;
    if (event.target.id === 'pb-date' || event.target.id === 'pb-time') {
      readGoal(); req = null; goalHint();
    }
  });

  window.loadPlanBuilder = async () => {
    const root = $('pb-body');
    if (!root) return;
    root.innerHTML = appMarkup('<p class="pb-muted">Laddar…</p>');
    step = 0; req = null; reqKey = '';
    try {
      const data = await loadBuilderData(true);
      st = initialState(data);
      $('pb-title').textContent = data.hasPlan ? appText('Ändra din plan') : appText('Skapa din plan');
      render();
    } catch (error) {
      root.innerHTML = `<p class="pb-muted">${esc(error.message)}</p>`;
    }
  };
})();
