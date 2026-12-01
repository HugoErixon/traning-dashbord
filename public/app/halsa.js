// Hälsa-fliken i mobilappen: ett kort per område, och varje kort öppnar ett
// eget rum. Sömn → night (start-detalj.js), Hjärta → heart, Kost → food,
// Återhämtning → recovery och Andning → breath (halsa-rum.js).
// Datan är klockans mätningar från /api/health (laddas av loadHealth() i app.js).
(() => {
  const page = document.getElementById('page-health-tab');
  const cards = document.getElementById('health-cards');
  const source = document.getElementById('health-source');
  const connect = document.getElementById('health-connect');
  const retry = document.getElementById('health-retry');
  const number = new Intl.NumberFormat(appLocale, { maximumFractionDigits: 1 });
  const date = new Intl.DateTimeFormat(appLocale, { day: 'numeric', month: 'long' });
  let lastHealth = null;

  const ok = value => Number.isFinite(value) && value >= 0;
  const fmt = value => ok(value) ? number.format(value) : '';
  const esc = value => escapeHtml(String(value ?? ''));

  function day(value) {
    const parsed = new Date(value + 'T12:00:00');
    return Number.isFinite(parsed.getTime()) ? date.format(parsed) : '';
  }

  const dayFormat = new Intl.DateTimeFormat(appLocale, {
    weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
  });

  function shiftDay(iso, offset) {
    const date = new Date(iso + 'T12:00:00');
    date.setDate(date.getDate() + offset);
    return localDateKey(date);
  }

  const selectedDays = new Map();

  window.healthDayPicker = (page, load) => {
    let nav = page.querySelector('.health-day-nav');
    if (!nav) {
      nav = document.createElement('div');
      nav.className = 'health-day-nav';
      nav.innerHTML = appMarkup`<button type="button" aria-label="Föregående dag">‹</button>
        <span aria-live="polite"></span>
        <button type="button" aria-label="Nästa dag">›</button>`;
      page.querySelector('.sd-head').after(nav);
      const status = document.createElement('p');
      status.className = 'health-day-status';
      status.setAttribute('role', 'status');
      nav.after(status);
    }

    const [prev, label, next] = nav.children;
    const status = nav.nextElementSibling;
    const today = localDateKey(new Date());
    const first = shiftDay(today, -30);
    const key = `${currentUsername}:${page.id}`;
    const saved = selectedDays.get(key);
    let selected = saved >= first && saved <= today ? saved : today;
    let request;

    async function show(date) {
      request?.abort();
      const { signal } = request = new AbortController();
      selected = date;
      selectedDays.set(key, date);
      const isToday = date === today;
      page.dataset.historicalDay = String(!isToday);
      label.innerHTML = `${isToday ? '<b>' + esc(appText('I dag')) + '</b>' : ''}
        <time datetime="${date}">${esc(dayFormat.format(new Date(date + 'T12:00:00')))}</time>`;
      prev.disabled = date <= first;
      next.disabled = isToday;
      page.classList.add('health-day-pending');
      status.hidden = false;
      status.textContent = appText('Hämtar…');
      try {
        const hasData = await load(date, isToday, signal);
        if (signal.aborted) return;
        page.classList.remove('health-day-pending');
        status.hidden = hasData !== false;
        status.textContent = hasData === false ? appText('Inga mätningar för den här dagen.') : '';
      } catch {
        if (signal.aborted) return;
        status.textContent = appText('Hälsodatan kunde inte hämtas.');
      }
    }

    // Avbryt även när goto() öppnar om sidan under en pågående hämtning.
    nav.cancelLoad?.();
    nav.cancelLoad = () => request?.abort();
    prev.onclick = () => show(shiftDay(selected, -1));
    next.onclick = () => show(shiftDay(selected, 1));
    return show(selected);
  };

  window.fetchHealthDay = async (date, area, signal) => {
    const response = await fetch(`/api/health/day/${date}/${area}`, { signal });
    if (!response.ok) throw new Error(appText('Hälsodatan kunde inte hämtas.'));
    return response.json();
  };

  const ICONS = {
    sleep: '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/>',
    heart: '<path d="M12 20s-7-4.4-9.2-9A5 5 0 0 1 12 6a5 5 0 0 1 9.2 5c-2.2 4.6-9.2 9-9.2 9z"/><path d="M3.5 12h4l1.5-3 3 6 1.5-3h7"/>',
    food: '<path d="M12 3c-1 3 2 4 2 7a2 2 0 0 1-4 0c0-1 .4-1.6.4-1.6S7 10 7 14a5 5 0 0 0 10 0c0-5-3-8-5-11z"/>',
    recovery: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/><path d="M7 10v4M10.5 10v4"/>',
    breath: '<path d="M12 4v7"/><path d="M12 11c-2 0-3 2-5 2-2.5 0-3 3-3 5 0 1.5 1 2 2 2 3 0 6-3 6-9z"/><path d="M12 11c2 0 3 2 5 2 2.5 0 3 3 3 5 0 1.5-1 2-2 2-3 0-6-3-6-9z"/>',
  };

  function card({ key, page: target, label, value, unit, note, chips = [] }) {
    const has = Boolean(value);
    const shown = chips.filter(Boolean);
    return appMarkup`<button type="button" class="health-card health-big" data-area="${key}"
        data-action="goto" data-page="${target}" aria-label="${esc(label)}: ${esc(has ? value + ' ' + (unit || '') : appText('ingen mätning'))}. Öppna ${esc(label.toLowerCase())}">
        <span class="hb-icon"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"
          stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[key]}</svg></span>
        <span class="hb-body">
          <span class="health-label">${esc(label)}</span>
          <strong>${has ? esc(value) : '–'}${has && unit ? `<small class="hb-unit"> ${esc(unit)}</small>` : ''}</strong>
          <small>${esc(has ? note : appText('Ingen mätning'))}</small>
          ${shown.length ? `<span class="hb-chips">${shown.map(c => `<em>${esc(c)}</em>`).join('')}</span>` : ''}
        </span>
        <span class="health-card-arrow" aria-hidden="true">›</span>
      </button>`;
  }

  const STRESS = avg => avg <= 25 ? appText('Vila') : avg <= 50 ? appText('Låg') : avg <= 75 ? appText('Medel') : appText('Hög');
  const HRV = { BALANCED: appText('Balanserad'), UNBALANCED: appText('Obalanserad'), LOW: appText('Låg'), POOR: appText('Mycket låg') };

  function render(h, failed = false) {
    const sleep = h.sleep || {};
    const minutes = Math.round((sleep.totalSec || 0) / 60);
    const sleepDate = day(sleep.sourceDate || h.sourceDate);
    const daily = h.daily || {};
    const rhr = h.restingHR || {}, hrv = h.hrv || {}, bb = h.bodyBattery || {}, stress = h.stress || {};
    const resp = h.respiration || {}, spo2 = h.spo2 || {};

    const list = [
      { key: 'sleep', page: 'night', label: appText('Sömn'),
        value: minutes > 0 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : '', unit: '',
        note: sleepDate ? appText`Natten till ${sleepDate}` : appText('Senaste natten'),
        chips: [ok(sleep.score) && appText`${fmt(sleep.score)}/100 poäng`, ok(sleep.deepPct) && appText`Djup ${sleep.deepPct} %`, ok(sleep.remPct) && `REM ${sleep.remPct} %`] },
      { key: 'heart', page: 'heart', label: appText('Hjärta'), value: fmt(rhr.value), unit: appText('slag/min'),
        note: ok(rhr.sevenDayAvg) ? appText`Vilopuls · 7 dagar ${fmt(rhr.sevenDayAvg)}` : appText('Vilopuls'),
        chips: [ok(hrv.lastNightAvg) && `HRV ${fmt(hrv.lastNightAvg)} ms`, HRV[hrv.status]] },
      { key: 'food', page: 'food', label: appText('Kost'), value: fmt(daily.caloriesTotal), unit: 'kcal',
        note: appText('Förbrukat hittills i dag'),
        chips: [ok(daily.caloriesActive) && appText`Aktivt ${fmt(daily.caloriesActive)}`, ok(daily.caloriesBmr) && appText`Vila ${fmt(daily.caloriesBmr)}`] },
      { key: 'recovery', page: 'recovery', label: appText('Återhämtning'), value: fmt(bb.current), unit: 'Body Battery',
        note: ok(bb.max) ? appText`Högst ${fmt(bb.max)} i dag` : appText('Energinivå just nu'),
        chips: [ok(stress.avg) && `Stress ${fmt(stress.avg)} · ${STRESS(stress.avg)}`, ok(h.readiness?.score) && appText`Beredskap ${h.readiness.score}`] },
      { key: 'breath', page: 'breath', label: appText('Andning'), value: fmt(resp.sleepAvg ?? resp.avg), unit: appText('andetag/min'),
        note: ok(resp.sleepAvg) ? appText('Under sömn') : appText('Dagens snitt'),
        chips: [ok(spo2.avg) && `SpO₂ ${fmt(spo2.avg)} %`, ok(spo2.min) && appText`Lägst ${fmt(spo2.min)} %`] },
    ];
    cards.innerHTML = list.map(card).join('');
    const hasData = list.some(c => c.value);

    const savedDate = day(h.sourceDate);
    const dataDate = day(h.date);
    connect.hidden = !h.notConnected;
    retry.hidden = !failed;
    if (failed) {
      source.textContent = hasData ? appText('Kunde inte uppdatera. Visar senast hämtade värden.') : appText('Hälsodatan kunde inte hämtas.');
    } else if (h.notConnected) {
      source.textContent = savedDate ? appText`Garmin är frånkopplat. Visar sparade data från ${savedDate}.` : appText('Anslut Garmin för att se dina hälsomätningar.');
    } else if (h.fallback && savedDate) {
      source.textContent = `Senast sparade Garmin-data · ${savedDate}`;
    } else if (!hasData) {
      source.textContent = appText('Garmin har ännu inga hälsomätningar att visa.');
    } else {
      source.textContent = dataDate ? `Garmin · ${dataDate}` : appText('Data från Garmin');
    }
  }

  window.renderHealthTab = health => {
    lastHealth = health;
    render(health);
  };
  window.showHealthTabError = () => render(lastHealth || {}, true);
  retry.addEventListener('click', async () => {
    retry.disabled = true;
    try {
      await loadHealth();
    } finally {
      retry.disabled = false;
    }
  });
  if (!page || !cards) return;
  if (currentHealthData) window.renderHealthTab(currentHealthData);
})();
