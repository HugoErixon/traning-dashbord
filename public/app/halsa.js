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
  const number = new Intl.NumberFormat('sv-SE', { maximumFractionDigits: 1 });
  const date = new Intl.DateTimeFormat('sv-SE', { day: 'numeric', month: 'long' });
  let lastHealth = null;

  const ok = value => Number.isFinite(value) && value >= 0;
  const fmt = value => ok(value) ? number.format(value) : '';
  const esc = value => escapeHtml(String(value ?? ''));

  function day(value) {
    const parsed = new Date(value + 'T12:00:00');
    return Number.isFinite(parsed.getTime()) ? date.format(parsed) : '';
  }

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
    return `<button type="button" class="health-card health-big" data-area="${key}"
        data-action="goto" data-page="${target}" aria-label="${esc(label)}: ${esc(has ? value + ' ' + (unit || '') : 'ingen mätning')}. Öppna ${esc(label.toLowerCase())}">
        <span class="hb-icon"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"
          stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[key]}</svg></span>
        <span class="hb-body">
          <span class="health-label">${esc(label)}</span>
          <strong>${has ? esc(value) : '–'}${has && unit ? `<small class="hb-unit"> ${esc(unit)}</small>` : ''}</strong>
          <small>${esc(has ? note : 'Ingen mätning')}</small>
          ${shown.length ? `<span class="hb-chips">${shown.map(c => `<em>${esc(c)}</em>`).join('')}</span>` : ''}
        </span>
        <span class="health-card-arrow" aria-hidden="true">›</span>
      </button>`;
  }

  const STRESS = avg => avg <= 25 ? 'Vila' : avg <= 50 ? 'Låg' : avg <= 75 ? 'Medel' : 'Hög';
  const HRV = { BALANCED: 'Balanserad', UNBALANCED: 'Obalanserad', LOW: 'Låg', POOR: 'Mycket låg' };

  function render(h, failed = false) {
    const sleep = h.sleep || {};
    const minutes = Math.round((sleep.totalSec || 0) / 60);
    const sleepDate = day(sleep.sourceDate || h.sourceDate);
    const daily = h.daily || {};
    const rhr = h.restingHR || {}, hrv = h.hrv || {}, bb = h.bodyBattery || {}, stress = h.stress || {};
    const resp = h.respiration || {}, spo2 = h.spo2 || {};

    const list = [
      { key: 'sleep', page: 'night', label: 'Sömn',
        value: minutes > 0 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : '', unit: '',
        note: sleepDate ? `Natten till ${sleepDate}` : 'Senaste natten',
        chips: [ok(sleep.score) && `${fmt(sleep.score)}/100 poäng`, ok(sleep.deepPct) && `Djup ${sleep.deepPct} %`, ok(sleep.remPct) && `REM ${sleep.remPct} %`] },
      { key: 'heart', page: 'heart', label: 'Hjärta', value: fmt(rhr.value), unit: 'slag/min',
        note: ok(rhr.sevenDayAvg) ? `Vilopuls · 7 dagar ${fmt(rhr.sevenDayAvg)}` : 'Vilopuls',
        chips: [ok(hrv.lastNightAvg) && `HRV ${fmt(hrv.lastNightAvg)} ms`, HRV[hrv.status]] },
      { key: 'food', page: 'food', label: 'Kost', value: fmt(daily.caloriesTotal), unit: 'kcal',
        note: 'Förbrukat hittills i dag',
        chips: [ok(daily.caloriesActive) && `Aktivt ${fmt(daily.caloriesActive)}`, ok(daily.caloriesBmr) && `Vila ${fmt(daily.caloriesBmr)}`] },
      { key: 'recovery', page: 'recovery', label: 'Återhämtning', value: fmt(bb.current), unit: 'Body Battery',
        note: ok(bb.max) ? `Högst ${fmt(bb.max)} i dag` : 'Energinivå just nu',
        chips: [ok(stress.avg) && `Stress ${fmt(stress.avg)} · ${STRESS(stress.avg)}`, ok(h.readiness?.score) && `Beredskap ${h.readiness.score}`] },
      { key: 'breath', page: 'breath', label: 'Andning', value: fmt(resp.sleepAvg ?? resp.avg), unit: 'andetag/min',
        note: ok(resp.sleepAvg) ? 'Under sömn' : 'Dagens snitt',
        chips: [ok(spo2.avg) && `SpO₂ ${fmt(spo2.avg)} %`, ok(spo2.min) && `Lägst ${fmt(spo2.min)} %`] },
    ];
    cards.innerHTML = list.map(card).join('');
    const hasData = list.some(c => c.value);

    const savedDate = day(h.sourceDate);
    const dataDate = day(h.date);
    connect.hidden = !h.notConnected;
    retry.hidden = !failed;
    if (failed) {
      source.textContent = hasData ? 'Kunde inte uppdatera. Visar senast hämtade värden.' : 'Hälsodatan kunde inte hämtas.';
    } else if (h.notConnected) {
      source.textContent = savedDate ? `Garmin är frånkopplat. Visar sparade data från ${savedDate}.` : 'Anslut Garmin för att se dina hälsomätningar.';
    } else if (h.fallback && savedDate) {
      source.textContent = `Senast sparade Garmin-data · ${savedDate}`;
    } else if (!hasData) {
      source.textContent = 'Garmin har ännu inga hälsomätningar att visa.';
    } else {
      source.textContent = dataDate ? `Garmin · ${dataDate}` : 'Data från Garmin';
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
