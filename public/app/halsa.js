(() => {
  const page = document.getElementById('page-health-tab');
  const source = document.getElementById('health-source');
  const connect = document.getElementById('health-connect');
  const retry = document.getElementById('health-retry');
  const number = new Intl.NumberFormat('sv-SE', { maximumFractionDigits: 1 });
  const date = new Intl.DateTimeFormat('sv-SE', { day: 'numeric', month: 'long' });
  let lastHealth = null;

  function format(value, unit = '') {
    return Number.isFinite(value) && value >= 0 ? number.format(value) + unit : '';
  }

  function day(value) {
    const parsed = new Date(value + 'T12:00:00');
    return Number.isFinite(parsed.getTime()) ? date.format(parsed) : '';
  }

  function metric(key, value, note) {
    page.querySelector(`[data-health-value="${key}"]`).textContent = value || '–';
    page.querySelector(`[data-health-note="${key}"]`).textContent = value ? note : 'Ingen mätning';
    return Boolean(value);
  }

  function render(h, failed = false) {
    const sleep = h.sleep || {};
    const minutes = Math.round((sleep.totalSec || 0) / 60);
    const duration = minutes > 0 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : '';
    const sleepDate = day(sleep.sourceDate || h.sourceDate);
    const score = format(sleep.score);
    const sleepNote = [
      sleepDate ? `Natten till ${sleepDate}` : 'Senaste registrerade natten',
      score && `${score}/100 sömnpoäng`,
    ].filter(Boolean).join(' · ');
    const pulseAvg = format(h.restingHR?.sevenDayAvg, ' slag/min');
    const hrvAvg = format(h.hrv?.weeklyAvg, ' ms');
    const nightBreaths = format(h.respiration?.sleepAvg, ' andetag/min');
    const averageBreaths = format(h.respiration?.avg, ' andetag/min');
    const lowestOxygen = format(h.spo2?.min, ' %');

    const hasData = [
      metric('sleep', duration || format(sleep.score, ' av 100'), sleepNote),
      metric('pulse', format(h.restingHR?.value, ' slag/min'), pulseAvg ? `7 dagars snitt ${pulseAvg}` : 'Senaste vilopuls'),
      metric('hrv', format(h.hrv?.lastNightAvg, ' ms'), hrvAvg ? `7 dagars snitt ${hrvAvg}` : 'Senaste nattvärde'),
      metric('stress', format(h.stress?.avg, ' av 100'), 'Dagens genomsnitt'),
      metric('battery', format(h.bodyBattery?.current, ' av 100'), 'Senaste energinivå'),
      metric('respiration', nightBreaths || averageBreaths, nightBreaths ? 'Under sömn' : 'Dagens genomsnitt'),
      metric('oxygen', format(h.spo2?.avg, ' %'), lowestOxygen ? `Lägsta registrerade ${lowestOxygen}` : 'Registrerat genomsnitt'),
    ].some(Boolean);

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
  if (currentHealthData) window.renderHealthTab(currentHealthData);
})();
