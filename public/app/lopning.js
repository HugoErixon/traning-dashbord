// Löpning-fliken i mobilappen: överst en stapelgraf med löpta km per vecka de
// senaste tio veckorna (innevarande vecka sist, ofärdig). Veckorna kommer från
// /api/intensity (runKm), samma veckoindelning som sidan Intensitet; ett tryck
// på grafen öppnar den. Snittet räknas på de nio hela veckorna. Under grafen
// ligger bara veckoremsan (kalender.js).
//
// Allt är regelbaserat, inga AI-anrop. Laddas via window.loadRunning() från goto().
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const num = (value, digits = 1) => Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits });
  const km = value => value >= 10 ? String(Math.round(value)) : num(value);
  const WEEKS = 10;

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }

  async function weeklyKm() {
    const data = await getJson(`/api/intensity?weeks=${WEEKS}`);
    return (data.weeks || []).slice(-WEEKS).map(w => ({ label: w.isoWeek, km: Number(w.runKm) || 0 }));
  }

  function renderChart(weeks) {
    const root = $('lp-km');
    if (!root) return;
    const done = weeks.slice(0, -1);
    const current = weeks.at(-1) || { km: 0 };
    const avg = done.length ? done.reduce((s, w) => s + w.km, 0) / done.length : 0;
    const top = Math.max(1, avg, ...weeks.map(w => w.km));
    const pct = value => (100 * value / top).toFixed(1);
    const bars = weeks.map((w, i) => {
      const now = i === weeks.length - 1;
      return `<div class="lp-col"${now ? ' data-now' : ''}>
          <span class="lp-bar-wrap"><span class="lp-val">${w.km > 0 ? km(w.km) : ''}</span><span class="lp-bar" style="height:calc((100% - var(--val)) * ${(w.km / top).toFixed(3)})"></span></span>
          <span class="lp-wk">${now ? appText('Nu') : esc(w.label)}</span>
        </div>`;
    }).join('');
    root.innerHTML = `<div class="lp-km-head">
        <div class="lp-km-title">
          <span class="st-pass-kicker">${appText('Löpta km')}</span>
          <small>${appText`${WEEKS} veckor · snitt ${km(avg)} km/v`}</small>
        </div>
        <div class="lp-km-now"><strong>${km(current.km)}</strong><small>${appText('km i veckan')}</small></div>
      </div>
      <div class="lp-chart" role="img" aria-label="${esc(appText`Löpta km per vecka: ${weeks.map(w => km(w.km)).join(', ')}. Snitt ${km(avg)} km`)}">
        ${avg > 0 ? `<span class="lp-avg-area" aria-hidden="true"><span class="lp-avg" style="bottom:${pct(avg)}%"></span></span>` : ''}
        ${bars}
      </div>`;
    root.setAttribute('aria-label', appText`Löpta km, snitt ${km(avg)} km per vecka. Öppna intensiteten`);
  }

  function renderError() {
    const root = $('lp-km');
    if (root) root.innerHTML = `<span class="st-pass-kicker">${appText('Löpta km')}</span>
      <p class="lp-km-empty">${appText('Kunde inte hämtas')}</p>`;
  }

  let loading = null;
  window.loadRunning = () => {
    const root = $('lp-km');
    window.loadWeekCard?.();
    if (!root || loading) return loading;
    if (!root.children.length) {
      root.innerHTML = `<span class="st-pass-kicker">${appText('Löpta km')}</span><p class="lp-km-empty">${appText('Laddar…')}</p>`;
    }
    loading = weeklyKm().then(renderChart, renderError).finally(() => { loading = null; });
    return loading;
  };
})();
