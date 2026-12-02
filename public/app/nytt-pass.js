// Lägg till pass: en ruta där atleten själv skriver in ett pass i kalendern,
// t.ex. "i morgon 8k easy". Texten tolkas direkt (regler, ingen AI) och fyller
// i dag, sort och km, som också går att välja med knappar. Spara skickar
// POST /api/plan/sessions (plan_add.py), som sätter rubrik och tempo ur
// VDOT-zonerna. Rutan öppnas av knappar med data-np-open (Löpning och
// kalendern); data-np-date förväljer en dag.
(() => {
  const DAYS_SHOWN = 14;
  const KINDS = [
    ['easy', 'Lugnt'], ['long', 'Långpass'], ['threshold', 'Tröskel'], ['interval', 'Intervaller'],
    ['recovery', 'Återhämtning'], ['run', 'Löpning'], ['race', 'Lopp'], ['lift', 'Styrka'],
  ];
  const DEFAULT_KM = { easy: 8, long: 18, threshold: 10, interval: 8, recovery: 5, run: 8, race: 10 };

  // ─── Tolka texten ─────────────────────────────────────────────

  const KIND_WORDS = [
    ['long', /långpass|long ?run|\blong\b|\blångt?\b/],
    ['threshold', /tröskel|threshold|\btempo\b/],
    ['interval', /intervall|interval|fartlek|\d+\s*[x×]\s*\d/],
    ['recovery', /återhämtning|recovery|\brecov/],
    ['race', /\blopp\b|\brace\b|tävling/],
    ['lift', /styrka|\bgym\b|strength|\blift/],
    ['easy', /\beasy\b|lugn|\blätt|jogg|\bz2\b|zon 2/],
    ['run', /löpning|\brun\b|\bspring|\blöp/],
  ];
  // \b räknar å, ä och ö som skiljetecken ("lör" skulle aldrig träffa), därför
  // egna gränser på bokstäver.
  const word = words => new RegExp(`(?<!\\p{L})(${words})(?!\\p{L})`, 'u');
  const WEEKDAYS = [
    'måndag|mån|monday|mon', 'tisdag|tis|tuesday|tue', 'onsdag|ons|wednesday|wed',
    'torsdag|tors|tor|thursday|thu', 'fredag|fre|friday|fri', 'lördag|lör|saturday|sat',
    'söndag|sön|sunday|sun',
  ].map(word);

  function addDays(base, n) {
    const d = new Date(base);
    d.setDate(d.getDate() + n);
    return d;
  }

  // Dagen som en förskjutning från i dag, eller null om texten inte säger någon.
  function parseDay(text) {
    if (/övermorgon|day after tomorrow/.test(text)) return 2;
    if (/i ?morgon|imorrn|tomorrow|tmrw/.test(text)) return 1;
    if (/i ?dag|\btoday\b|ikväll|i kväll|tonight/.test(text)) return 0;
    const today = (new Date().getDay() + 6) % 7;  // måndag = 0
    for (let dow = 0; dow < 7; dow++) {
      if (WEEKDAYS[dow].test(text)) return (dow - today + 7) % 7;
    }
    return null;
  }

  function parse(raw) {
    const text = ` ${String(raw || '').toLowerCase()} `;
    const km = text.match(/(\d+(?:[.,]\d+)?)\s*(?:k|km|kilometer)\b/);
    return {
      day: parseDay(text),
      kind: (KIND_WORDS.find(([, re]) => re.test(text)) || [])[0] || null,
      km: km ? Number(km[1].replace(',', '.')) : null,
    };
  }

  // ─── Rutan ────────────────────────────────────────────────────

  let dialog = null;
  const state = { day: 1, kind: 'easy', km: 8 };

  function dayLabel(offset) {
    if (offset === 0) return appText('I dag');
    if (offset === 1) return appText('I morgon');
    const d = addDays(new Date(), offset);
    return d.toLocaleDateString(appLocale, { weekday: 'short', day: 'numeric' });
  }

  function longDate(offset) {
    return addDays(new Date(), offset).toLocaleDateString(appLocale, { weekday: 'long', day: 'numeric', month: 'long' });
  }

  function build() {
    dialog = document.createElement('dialog');
    dialog.className = 'np-dialog';
    dialog.setAttribute('aria-labelledby', 'np-title');
    const days = Array.from({ length: DAYS_SHOWN }, (_, i) =>
      `<button type="button" class="np-chip" data-day="${i}">${escapeHtml(dayLabel(i))}</button>`).join('');
    const kinds = KINDS.map(([key, label]) =>
      `<button type="button" class="np-chip" data-kind="${key}">${escapeHtml(appText(label))}</button>`).join('');
    dialog.innerHTML = `
      <form class="np-form" method="dialog">
        <header class="np-head">
          <h2 id="np-title">${escapeHtml(appText('Lägg till pass'))}</h2>
          <button type="button" class="np-close" data-np-close aria-label="${escapeHtml(appText('Stäng'))}">×</button>
        </header>
        <input class="np-text" type="text" autocomplete="off" enterkeyhint="done"
          placeholder="${escapeHtml(appText('Skriv t.ex. i morgon 8 km lugnt'))}" aria-label="${escapeHtml(appText('Beskriv passet'))}">
        <div class="np-label">${escapeHtml(appText('Dag'))}</div>
        <div class="np-chips np-days">${days}</div>
        <div class="np-label">${escapeHtml(appText('Pass'))}</div>
        <div class="np-chips np-kinds">${kinds}</div>
        <div class="np-km-row">
          <div class="np-label">${escapeHtml(appText('Distans'))}</div>
          <div class="np-km">
            <button type="button" class="np-step" data-step="-1" aria-label="${escapeHtml(appText('En km kortare'))}">−</button>
            <label><input class="np-km-input" type="text" inputmode="decimal" autocomplete="off" aria-label="km"><span>km</span></label>
            <button type="button" class="np-step" data-step="1" aria-label="${escapeHtml(appText('En km längre'))}">+</button>
          </div>
        </div>
        <details class="np-more">
          <summary>${escapeHtml(appText('Egen rubrik och anteckning'))}</summary>
          <input class="np-title-input" type="text" maxlength="80" autocomplete="off" placeholder="${escapeHtml(appText('Rubrik (valfri)'))}">
          <input class="np-note-input" type="text" maxlength="300" autocomplete="off" placeholder="${escapeHtml(appText('Anteckning, t.ex. på band'))}">
        </details>
        <p class="np-summary" aria-live="polite"></p>
        <p class="np-error" role="alert" hidden></p>
        <button type="submit" class="np-save">${escapeHtml(appText('Lägg till i kalendern'))}</button>
      </form>`;
    document.body.append(dialog);

    const $ = sel => dialog.querySelector(sel);
    $('.np-text').addEventListener('input', e => {
      const p = parse(e.target.value);
      if (p.day != null && p.day < DAYS_SHOWN) state.day = p.day;
      if (p.kind) setKind(p.kind, p.km == null);
      if (p.km != null) state.km = p.km;
      render();
    });
    $('.np-days').addEventListener('click', e => {
      const b = e.target.closest('[data-day]');
      if (b) { state.day = Number(b.dataset.day); render(); }
    });
    $('.np-kinds').addEventListener('click', e => {
      const b = e.target.closest('[data-kind]');
      if (b) { setKind(b.dataset.kind, true); render(); }
    });
    dialog.querySelectorAll('.np-step').forEach(b => b.addEventListener('click', () => {
      state.km = Math.max(1, Math.round((Number(state.km) || 0) + Number(b.dataset.step)));
      render();
    }));
    $('.np-km-input').addEventListener('input', e => {
      state.km = Number(e.target.value.replace(',', '.')) || null;
      render(false);
    });
    $('[data-np-close]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
    $('.np-form').addEventListener('submit', save);
  }

  // Byter man sort följer distansen med till en rimlig längd för passet,
  // om man inte själv har skrivit en.
  function setKind(kind, withDefaultKm) {
    const kmUntouched = state.km == null || state.km === DEFAULT_KM[state.kind];
    state.kind = kind;
    if (withDefaultKm && kmUntouched && DEFAULT_KM[kind]) state.km = DEFAULT_KM[kind];
  }

  function render(updateKm = true) {
    const $ = sel => dialog.querySelector(sel);
    dialog.querySelectorAll('[data-day]').forEach(b => b.setAttribute('aria-pressed', String(Number(b.dataset.day) === state.day)));
    dialog.querySelectorAll('[data-kind]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.kind === state.kind)));
    dialog.querySelector(`[data-day="${state.day}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const lift = state.kind === 'lift';
    $('.np-km-row').hidden = lift;
    if (updateKm) $('.np-km-input').value = state.km == null ? '' : String(state.km).replace('.', ',');
    const kindLabel = appText((KINDS.find(k => k[0] === state.kind) || [])[1] || '');
    const what = lift ? kindLabel : `${kindLabel} ${state.km ? String(state.km).replace('.', ',') + ' km' : ''}`.trim();
    const date = longDate(state.day);
    $('.np-summary').textContent = `${date.charAt(0).toUpperCase()}${date.slice(1)} · ${what}`;
  }

  function isoDate(offset) {
    return localDateKey(addDays(new Date(), offset));
  }

  async function save(e) {
    e.preventDefault();
    const $ = sel => dialog.querySelector(sel);
    const button = $('.np-save');
    const error = $('.np-error');
    error.hidden = true;
    button.disabled = true;
    try {
      const res = await fetch('/api/plan/sessions', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: isoDate(state.day), kind: state.kind, km: state.kind === 'lift' ? null : state.km,
          title: $('.np-title-input').value, note: $('.np-note-input').value,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || data.message || appText('Passet kunde inte läggas till.'));
      dialog.close();
      refresh();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  // Allt som visar planen hämtas om, så att passet syns direkt.
  function refresh() {
    window.invalidateCalendar?.();
    window.loadWeekCard?.();
    if (document.getElementById('page-calendar')?.classList.contains('active')) window.loadCalendar?.();
    if (document.getElementById('page-running')?.classList.contains('active')) window.loadRunning?.();
    if (typeof loadPlan === 'function') loadPlan();
  }

  function open(dateKey) {
    if (!dialog) build();
    const offset = dateKey
      ? Math.round((new Date(dateKey + 'T12:00:00') - new Date(localDateKey(new Date()) + 'T12:00:00')) / 864e5) : 1;
    Object.assign(state, { day: offset >= 0 && offset < DAYS_SHOWN ? offset : 1, kind: 'easy', km: DEFAULT_KM.easy });
    dialog.querySelectorAll('input').forEach(i => { i.value = ''; });
    dialog.querySelector('.np-more').open = false;
    dialog.querySelector('.np-error').hidden = true;
    render();
    dialog.showModal();
    dialog.querySelector('.np-text').focus();
  }

  window.openAddSession = open;
  document.addEventListener('click', e => {
    const trigger = e.target.closest('[data-np-open]');
    if (trigger) open(trigger.dataset.npDate);
  });
})();
