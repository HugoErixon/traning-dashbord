// Hälsans rum i mobilappen: Hjärta (page-heart), Kost (page-food),
// Återhämtning (page-recovery) och Andning (page-breath). Öppnas från korten
// på Hälsa (halsa.js) och laddas via window.loadHealthRoom(id) från goto().
//
// Dagens värden kommer från /api/health. Historiska dagar använder sparade
// nätter och Trainyzes stressmodell samt dagsspecifika sensormätningar.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value) && value >= 0;
  const num = (value, digits = 0) => ok(value) ? Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits }) : '–';

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }
  const settle = promise => promise.catch(() => null);

  // ─── Byggstenar ───────────────────────────────────────────────

  const card = (title, body, cls = '') => `<section class="sd-card hr-card ${cls}">${title ? `<h3 class="sd-title">${esc(title)}</h3>` : ''}${body}</section>`;
  const stat = (value, label, tone) => `<span class="hr-stat"${tone ? ` data-tone="${tone}"` : ''}><b>${value}</b><small>${esc(label)}</small></span>`;
  const stats = list => `<div class="hr-stats">${list.join('')}</div>`;
  const mean = values => values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;

  // Liten linjegraf över dagar med ett band för det normala (medel ± 1 sd).
  function trend(points, { unit = '', higherIsBetter = true } = {}) {
    const pts = points.filter(p => ok(p.v));
    if (pts.length < 3) return appMarkup('<p class="hr-muted">För lite historik än.</p>');
    const vals = pts.map(p => p.v);
    const avg = mean(vals);
    const sd = Math.sqrt(mean(vals.map(v => (v - avg) ** 2)));
    let lo = Math.min(...vals, avg - sd), hi = Math.max(...vals, avg + sd);
    const pad = Math.max((hi - lo) * 0.15, 1); lo -= pad; hi += pad;
    const W = 320, H = 90;
    const x = i => i / (pts.length - 1) * W;
    const y = v => H - (v - lo) / (hi - lo) * H;
    const line = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');
    const last = pts.at(-1);
    const diff = last.v - avg;
    const better = higherIsBetter ? diff >= 0 : diff <= 0;
    return appMarkup`<div class="hr-trend">
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
          <rect class="hr-band" x="0" width="${W}" y="${y(avg + sd).toFixed(1)}" height="${(y(avg - sd) - y(avg + sd)).toFixed(1)}"/>
          <line class="hr-avg" x1="0" x2="${W}" y1="${y(avg).toFixed(1)}" y2="${y(avg).toFixed(1)}"/>
          <polyline class="hr-line" points="${line}"/>
          <circle class="hr-pt" cx="${x(pts.length - 1).toFixed(1)}" cy="${y(last.v).toFixed(1)}" r="4"/>
        </svg>
        <div class="hr-trend-foot"><span>${esc(shortDate(pts[0].d))}</span>
          <span>Snitt ${num(avg)}${unit} · senaste <b data-tone="${Math.abs(diff) < sd * 0.5 ? 'calm' : better ? 'good' : 'watch'}">${diff >= 0 ? '+' : '−'}${num(Math.abs(diff))}${unit}</b> mot snittet</span>
          <span>${esc(shortDate(last.d))}</span></div>
      </div>`;
  }

  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  function shortDate(iso) { const [, m, d] = String(iso).split('-').map(Number); return `${d} ${MONTHS[m - 1]}`; }

  // Skala med zoner och en markör, t.ex. HRV mot Garmins balanserade spann.
  function scale(value, min, max, zones, label) {
    const pos = v => Math.max(0, Math.min(100, (v - min) / (max - min) * 100));
    return `<div class="hr-scale" aria-label="${esc(label)}">
        <div class="hr-scale-bar">${zones.map(z => `<i data-tone="${z.tone}" style="left:${pos(z.from)}%;width:${pos(z.to) - pos(z.from)}%"></i>`).join('')}
          ${ok(value) ? `<b style="left:${pos(value)}%"></b>` : ''}</div>
        <div class="hr-scale-labels">${zones.map(z => `<span style="left:${pos(z.from)}%">${esc(z.label ?? z.from)}</span>`).join('')}</div>
      </div>`;
  }

  // ─── Hjärta ───────────────────────────────────────────────────

  const HRV_TEXT = { BALANCED: appText('Balanserad'), UNBALANCED: appText('Obalanserad'), LOW: appText('Låg'), POOR: appText('Mycket låg') };

  function renderHeart({ health: h, nights, phys, isToday }) {
    const rhr = h.restingHR || {}, hrv = h.hrv || {};
    const rhrHist = nights.map(n => n.resting_hr).filter(ok);
    const rhrBase = mean(rhrHist);
    const rhrDiff = ok(rhr.value) && rhrBase ? rhr.value - rhrBase : null;
    // Vilopuls: 5+ slag över ditt snitt brukar betyda trötthet, sjukdom eller stress.
    const rhrTone = rhrDiff == null ? '' : rhrDiff >= 5 ? 'bad' : rhrDiff >= 3 ? 'watch' : 'good';

    const zones = phys?.zones || {};
    const zoneRows = ['E', 'M', 'T', 'I'].filter(k => zones[k]?.hr).map(k => {
      const z = zones[k], hr = z.hr;
      const range = ok(hr.low) && ok(hr.high) ? `${hr.low}–${hr.high}` : ok(hr.high) ? `under ${hr.high}` : ok(hr.low) ? appText`över ${hr.low}` : '–';
      return `<li><span>${esc(z.label)}</span><b>${range}</b><small>${esc(z.pace)}</small></li>`;
    }).join('');

    $('hr-heart').innerHTML = [
      card('', appMarkup`<div class="hr-hero">
          <span class="hr-hero-num">${num(rhr.value)}<small>slag/min</small></span>
          <span class="hr-hero-text"><b>Vilopuls</b><small>${rhrDiff == null ? appText('Mäts under natten') :
            Math.abs(rhrDiff) < 1 ? appText('Som ditt normala') : appText`${num(Math.abs(rhrDiff), 1)} slag ${rhrDiff > 0 ? appText('över') : 'under'} ditt 30-dagarssnitt`}</small></span>
        </div>
        ${stats([stat(num(rhr.sevenDayAvg), appText('7 dagars snitt')), isToday ? stat(num(rhr.min), appText('lägsta i natt')) : '', stat(num(rhrBase), appText('30 dagars snitt'), rhrTone)])}`, 'hr-hero-card'),
      card(appText('Vilopuls 30 dagar'), trend(nights.map(n => ({ d: n.date, v: n.resting_hr })), { unit: '', higherIsBetter: false })),
      card(appText('HRV i natt'), `${stats([
          stat(`${num(hrv.lastNightAvg)} <small>ms</small>`, appText('nattens snitt')),
          stat(`${num(hrv.weeklyAvg)} <small>ms</small>`, appText('7 dagars snitt')),
          isToday ? stat(esc(HRV_TEXT[hrv.status] || '–'), 'status', hrv.status === 'BALANCED' ? 'good' : hrv.status ? 'watch' : '') : '',
        ])}
        ${ok(hrv.balancedLow) && ok(hrv.balancedUpper) ? scale(hrv.weeklyAvg, Math.min(hrv.lowUpper || hrv.balancedLow, hrv.weeklyAvg || 99) - 8,
          Math.max(hrv.balancedUpper, hrv.weeklyAvg || 0) + 8, [
            { from: Math.min(hrv.lowUpper || hrv.balancedLow, hrv.weeklyAvg || 99) - 8, to: hrv.balancedLow, tone: 'watch', label: '' },
            { from: hrv.balancedLow, to: hrv.balancedUpper, tone: 'good', label: `${hrv.balancedLow}` },
            { from: hrv.balancedUpper, to: Math.max(hrv.balancedUpper, hrv.weeklyAvg || 0) + 8, tone: 'watch', label: `${hrv.balancedUpper}` },
          ], appText('HRV 7 dagar mot ditt balanserade spann')) + appMarkup('<p class="hr-note">Markören är ditt 7-dagarssnitt. Det gröna är ditt balanserade spann enligt klockan.</p>') : ''}`),
      card(appText('HRV 30 dagar'), trend(nights.map(n => ({ d: n.date, v: n.hrv_avg })), { unit: ' ms', higherIsBetter: true })),
      zoneRows ? card(appText('Pulszoner för löpning'), appMarkup`<ul class="hr-zones">${zoneRows}</ul>
        <p class="hr-note">Tröskelpuls ${num(phys.lthr?.value)} slag/min (${phys.lthr?.source === 'garmin' ? appText('från klockan') : appText('egen')}). Zonerna följer din VDOT och tröskelpuls.</p>`) : '',
    ].join('');
  }

  // ─── Kost ─────────────────────────────────────────────────────

  let foodRange = 7, foodOffset = 0, foodView = null, foodData = null, chartRequest = 0;

  function addDaysIso(iso, delta) {
    const d = new Date(iso + 'T12:00:00');
    d.setDate(d.getDate() + delta);
    return localDateKey(d);
  }

  function shortCalDate(iso) {
    return new Date(iso + 'T12:00:00').toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });
  }

  function weekdayShort(iso) {
    return new Date(iso + 'T12:00:00').toLocaleDateString(appLocale, { weekday: 'short' }).replace(/\.$/, '');
  }

  async function loadFoodHistory(health, range, endIso, sessions) {
    const todayIso = localDateKey(new Date());
    try {
      return await getJson(`/api/calories/history?days=${range}&end=${encodeURIComponent(endIso)}`);
    } catch {
      const startIso = addDaysIso(endIso, -(range - 1));
      const acts = await sessions || [];
      const trainByDate = {};
      for (const a of acts) {
        const dStr = String(a.startTimeLocal || '').slice(0, 10);
        if (dStr >= startIso && dStr <= endIso && ok(a.calories)) {
          trainByDate[dStr] = (trainByDate[dStr] || 0) + Math.round(a.calories);
        }
      }
      const daily = health?.daily || {};
      const knownBmr = ok(daily.caloriesBmr) ? Math.round(daily.caloriesBmr) : null;
      const series = [], totals = [], actives = [], trainings = [];
      for (let i = 0; i < range; i++) {
        const dStr = addDaysIso(startIso, i);
        const training = trainByDate[dStr] || 0;
        let tot = null, bmr = null, act = null, estimated = false;
        if (dStr === todayIso && health?.date === todayIso && !health.fallback && ok(daily.caloriesTotal)) {
          tot = Math.round(daily.caloriesTotal);
          bmr = ok(daily.caloriesBmr) ? Math.round(daily.caloriesBmr) : knownBmr;
          act = ok(daily.caloriesActive) ? Math.round(daily.caloriesActive) : (bmr != null ? Math.max(0, tot - bmr) : null);
        } else if (training > 0 && knownBmr != null) {
          bmr = knownBmr;
          act = training;
          tot = bmr + act;
          estimated = true;
        }
        if (tot != null) totals.push(tot);
        if (act != null) actives.push(act);
        if (tot != null || training > 0) trainings.push(training);
        series.push({ date: dStr, total: tot, bmr, active: act, training, estimated });
      }
      const avg = arr => arr.length ? Math.round(arr.reduce((s, v) => s + v, 0) / arr.length) : null;
      return {
        start: startIso, end: endIso, days: range, series,
        summary: {
          avgTotal: avg(totals),
          totalKcal: totals.length ? totals.reduce((s, v) => s + v, 0) : null,
          avgActive: avg(actives),
          avgTraining: avg(trainings),
        },
      };
    }
  }

  function formatDayReadout(d) {
    if (d.total == null) {
      return appText`${shortCalDate(d.date)} · ingen data registrerad`;
    }
    const parts = [appText`BMR ${num(d.bmr)}`, appText`aktivt ${num(d.active)}`];
    if (d.training > 0) parts.push(appText`träning ${num(d.training)}`);
    const est = d.estimated ? appText(' · uppskattat') : '';
    return `${shortCalDate(d.date)} · ${num(d.total)} kcal (${parts.join(' · ')})${est}`;
  }

  function foodChartCardHtml(hist) {
    const series = hist?.series || [];
    const summary = hist?.summary || {};
    const selected = foodView?.date;
    const w = 320, h = 114, top = 8, bottom = 6, plotH = h - top - bottom;
    const maxVal = Math.max(2200, ...series.map(d => d.total || 0));
    const bw = series.length ? w / series.length : w;
    const gap = series.length > 10 ? 1.8 : 6;
    const y = v => top + (1 - Math.max(0, v || 0) / maxVal) * plotH;
    const grid = [0.33, 0.66].map(frac => {
      const yy = y(maxVal * frac).toFixed(1);
      return `<line class="hr-avg" x1="0" x2="${w}" y1="${yy}" y2="${yy}"/>`;
    }).join('');
    const avgLine = ok(summary.avgTotal)
      ? `<line class="hr-cal-avg" x1="0" x2="${w}" y1="${y(summary.avgTotal).toFixed(1)}" y2="${y(summary.avgTotal).toFixed(1)}"/>`
      : '';
    const bars = series.map((d, i) => {
      const bx = (i * bw + gap / 2).toFixed(1);
      const rectW = Math.max(2, bw - gap).toFixed(1);
      const baseBottom = h - bottom;
      if (d.total == null) {
        return `<g class="hr-cal-col" data-i="${i}" data-empty="true" tabindex="0" role="button" aria-label="${esc(shortCalDate(d.date))}">
          <rect class="hr-cal-hit" x="${(i * bw).toFixed(1)}" y="0" width="${bw.toFixed(1)}" height="${h}"/>
          <rect class="hr-cal-miss" x="${bx}" y="${(baseBottom - 3).toFixed(1)}" width="${rectW}" height="3" rx="1"/>
        </g>`;
      }
      const bmr = Math.max(0, d.bmr || 0);
      const act = Math.max(0, d.active != null ? d.active : Math.max(0, d.total - bmr));
      const yTot = y(bmr + act);
      const yBmr = y(bmr);
      const hBmr = Math.max(0, baseBottom - yBmr);
      const hAct = Math.max(0, yBmr - yTot);
      return `<g class="hr-cal-col" data-i="${i}" data-today="${d.date === selected}" data-est="${Boolean(d.estimated)}" tabindex="0" role="button" aria-label="${esc(formatDayReadout(d))}">
        <rect class="hr-cal-hit" x="${(i * bw).toFixed(1)}" y="0" width="${bw.toFixed(1)}" height="${h}"/>
        ${hBmr > 0 ? `<rect class="hr-cal-bmr" x="${bx}" y="${yBmr.toFixed(1)}" width="${rectW}" height="${hBmr.toFixed(1)}" rx="1.5"/>` : ''}
        ${hAct > 0 ? `<rect class="hr-cal-act" x="${bx}" y="${yTot.toFixed(1)}" width="${rectW}" height="${hAct.toFixed(1)}" rx="1.5"/>` : ''}
      </g>`;
    }).join('');
    const labels = series.length <= 10
      ? `<div class="hr-cal-days">${series.map(d => `<span>${esc(weekdayShort(d.date))}</span>`).join('')}</div>`
      : `<div class="hr-trend-foot"><span>${esc(shortCalDate(series[0].date))}</span><span>${esc(shortCalDate(series[Math.floor(series.length / 2)].date))}</span><span>${esc(shortCalDate(series.at(-1).date))}</span></div>`;
    const periodLabel = series.length ? `${shortCalDate(series[0].date)} – ${shortCalDate(series.at(-1).date)}` : '';

    const picked = series.find(day => day.date === selected);
    return appMarkup`<div class="hr-cal-head">
        <h3 class="sd-title">Förbrukning per dag</h3>
        <div class="hr-cal-seg" role="group" aria-label="Tidsperiod">
          <button type="button" data-food-range="7" aria-pressed="${foodRange === 7}">7 d</button>
          <button type="button" data-food-range="30" aria-pressed="${foodRange === 30}">1 mån</button>
        </div>
      </div>
      <div class="hr-cal-nav">
        <button type="button" class="hr-cal-step" data-food-nav="-1" aria-label="Föregående period">‹</button>
        <span>${esc(periodLabel)}</span>
        <button type="button" class="hr-cal-step" data-food-nav="1" aria-label="Nästa period" ${foodOffset >= 0 ? 'disabled' : ''}>›</button>
      </div>
      ${stats([
        stat(ok(summary.avgTotal) ? `${num(summary.avgTotal)} <small>kcal</small>` : '–', appText('snitt / dag')),
        stat(ok(summary.totalKcal) ? `${num(summary.totalKcal)} <small>kcal</small>` : '–', appText('totalt')),
        stat(ok(summary.avgActive) ? `${num(summary.avgActive)} <small>kcal</small>` : '–', appText('aktivt / dag')),
      ])}
      <svg class="hr-cal-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Kalorier per dag">${grid}${avgLine}${bars}</svg>
      ${labels}
      <div class="hr-cal-legend">
        <span><i class="hr-cal-swatch" data-kind="bmr"></i>Vila (BMR)</span>
        <span><i class="hr-cal-swatch" data-kind="act"></i>Aktivt</span>
        <span><i class="hr-cal-swatch" data-kind="avg"></i>Streckat = snitt</span>
      </div>
      <p class="hr-cal-info" id="hr-cal-info">${picked ? esc(formatDayReadout(picked)) : appText('Tryck på en stapel för att se dagens detaljer.')}</p>`;
  }

  async function refreshFoodChart() {
    const cardEl = $('hr-food-chart');
    if (!cardEl) return;
    const token = ++chartRequest;
    const { health, date, sessions } = foodView;
    cardEl.classList.add('is-loading');
    try {
      const history = await loadFoodHistory(health, foodRange, addDaysIso(date, foodOffset * foodRange), sessions);
      if (token !== chartRequest || !cardEl.isConnected) return;
      foodData = history;
      cardEl.innerHTML = foodChartCardHtml(foodData);
    } catch {
      if (token !== chartRequest || !cardEl.isConnected) return;
      cardEl.innerHTML = appMarkup`<h3 class="sd-title">Förbrukning per dag</h3><p class="hr-muted">Kunde inte hämtas.</p>`;
    } finally {
      cardEl.classList.remove('is-loading');
    }
  }

  function wireFoodEvents(root) {
    if (root.dataset.foodWired) return;
    root.dataset.foodWired = '1';
    root.addEventListener('click', event => {
      const rangeBtn = event.target.closest('[data-food-range]');
      if (rangeBtn) {
        const next = Number(rangeBtn.dataset.foodRange);
        if (next && next !== foodRange) {
          foodRange = next;
          foodOffset = 0;
          refreshFoodChart();
        }
        return;
      }
      const navBtn = event.target.closest('[data-food-nav]');
      if (navBtn && !navBtn.disabled) {
        foodOffset = Math.min(0, foodOffset + Number(navBtn.dataset.foodNav));
        refreshFoodChart();
        return;
      }
      const col = event.target.closest('.hr-cal-col');
      if (col && foodData?.series) {
        const d = foodData.series[Number(col.dataset.i)];
        root.querySelectorAll('.hr-cal-col[data-picked]').forEach(el => el.removeAttribute('data-picked'));
        col.setAttribute('data-picked', 'true');
        const info = $('hr-cal-info');
        if (info && d) info.textContent = formatDayReadout(d);
      }
    });
  }

  async function renderFood(health, date, isToday, signal, activities) {
    const [day, hist, acts] = await Promise.all([
      isToday ? health : settle(window.fetchHealthDay(date, 'food', signal)),
      loadFoodHistory(health, foodRange, date, activities),
      activities,
    ]);
    if (signal.aborted) return;

    const root = $('hr-food');
    foodView = { health, date, sessions: activities };
    foodOffset = 0;
    foodData = hist;
    ++chartRequest;
    wireFoodEvents(root);

    const daily = day?.fallback || (isToday && day?.date !== date) ? {} : (day?.daily || {});
    const calories = hist.series?.find(d => d.date === date);
    const total = daily.caloriesTotal ?? calories?.total;
    const active = daily.caloriesActive ?? calories?.active;
    const bmr = daily.caloriesBmr ?? calories?.bmr;
    const sessions = (acts || []).filter(a => String(a.startTimeLocal || '').slice(0, 10) === date && ok(a.calories));
    const training = sessions.length ? sessions.reduce((sum, a) => sum + a.calories, 0)
      : calories?.training > 0 ? calories.training : null;
    const activeShare = ok(total) && total > 0 && ok(active) ? Math.min(1, active / total) : 0;
    const now = new Date();
    const hasData = [total, active, bmr, training, daily.steps, daily.distanceM, daily.intensityMinutes].some(ok);
    $('hr-food-summary').innerHTML = card('', appMarkup`<div class="hr-hero">
          <span class="hr-hero-num">${num(total)}<small>kcal</small></span>
          <span class="hr-hero-text"><b>${isToday ? appText('Förbrukat hittills i dag') : appText('Förbrukat under dagen')}</b>
          <small>${calories?.estimated && !ok(daily.caloriesTotal) ? appText('Uppskattad förbrukning')
            : isToday && ok(daily.caloriesTotal) ? appText`Enligt klockan, kl. ${now.toLocaleTimeString(appLocale, { hour: '2-digit', minute: '2-digit' })}` : ''}</small></span>
        </div>
        ${ok(total) ? `<div class="hr-split" aria-hidden="true"><i class="hr-split-bmr" style="flex:${1 - activeShare}"></i><i class="hr-split-act" style="flex:${activeShare}"></i></div>` : ''}
        ${stats([stat(num(bmr), appText('vila (BMR)')), stat(num(active), appText('aktivt')), stat(num(training), appText('varav träning'))])}`, 'hr-hero-card');
    root.innerHTML = [
      `<section class="sd-card hr-card" id="hr-food-chart">${foodChartCardHtml(hist)}</section>`,
      isToday || [daily.steps, daily.distanceM, daily.intensityMinutes].some(ok) ? card(isToday ? appText('Rörelse i dag') : appText('Rörelse under dagen'), stats([
        stat(num(daily.steps), ok(daily.stepGoal) ? appText`steg av ${num(daily.stepGoal)}` : appText('steg'), ok(daily.stepPct) && daily.stepPct >= 100 ? 'good' : ''),
        stat(ok(daily.distanceM) ? num(daily.distanceM / 1000, 1) + ' <small>km</small>' : '–', appText('totalt')),
        stat(num(daily.intensityMinutes), appText`intensitetsmin · mål ${num(daily.intensityGoal)}/v`),
      ])) : '',
      sessions.length ? card(isToday ? appText('Dagens pass') : appText('Pass under dagen'), `<ul class="hr-list">${sessions.map(a => `<li><span>${esc(a.activityName || appText('Pass'))}</span><b>${num(a.calories)} kcal</b></li>`).join('')}</ul>`) : '',
      window.renderNutritionLog ? '' : card(appText('Matloggen'), appMarkup`<div class="hr-soon"><span class="hr-soon-icon" aria-hidden="true">🍽</span>
          <span><b>Kommer snart</b><small>Här loggar du vad du äter och ser intaget mot det du förbrukar.</small></span></div>`),
    ].join('');
    return hasData;
  }

  // ─── Återhämtning ─────────────────────────────────────────────

  const STRESS_LEVELS = [
    { key: 'rest', label: appText('Vila'), to: 25 }, { key: 'low', label: appText('Låg'), to: 50 },
    { key: 'medium', label: appText('Medel'), to: 75 }, { key: 'high', label: appText('Hög'), to: 100 },
  ];
  const stressLabel = v => (STRESS_LEVELS.find(l => v <= l.to) || STRESS_LEVELS[3]).label;
  const READY = { HIGH: appText('Hög'), MODERATE: appText('Måttlig'), LOW: appText('Låg'), PRIME: appText('Topp'), POOR: appText('Mycket låg') };

  function bbRing(value) {
    const r = 42, c = 2 * Math.PI * r, f = ok(value) ? Math.min(100, value) / 100 : 0;
    const tone = !ok(value) ? '' : value >= 60 ? 'good' : value >= 30 ? 'watch' : 'bad';
    return `<span class="hr-ring" data-tone="${tone}"><svg viewBox="0 0 100 100" aria-hidden="true">
        <circle class="hr-ring-track" cx="50" cy="50" r="${r}"/>
        <circle class="hr-ring-prog" cx="50" cy="50" r="${r}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${(c * (1 - f)).toFixed(1)}" transform="rotate(-90 50 50)"/>
      </svg><b>${num(value)}</b></span>`;
  }

  function renderRecovery({ health: h, nights, stress }) {
    const bb = h.bodyBattery || {}, st = h.stress || {}, ready = h.readiness || {};
    const minutes = st.day?.minutes || {};
    const totalMin = STRESS_LEVELS.reduce((s, l) => s + (minutes[l.key] || 0), 0);
    const hm = m => m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
    const debt = h.restOrTrain?.sleepDebtMinutes;

    $('hr-recovery').innerHTML = [
      card('', appMarkup`<div class="hr-hero">
          ${bbRing(bb.current)}
          <span class="hr-hero-text"><b>Body Battery just nu</b><small>Klockans mått på hur mycket energi du har kvar, 0–100.</small></span>
        </div>
        ${stats([stat(num(bb.max), appText('högst i dag')), stat(ok(bb.charged) ? '+' + num(bb.charged) : '–', appText('laddat'), 'good'), stat(ok(bb.drained) ? '−' + num(bb.drained) : '–', appText('förbrukat'), 'watch')])}`, 'hr-hero-card'),
      card(appText('Stress i dag'), `${stats([stat(num(st.avg), appText`snitt · ${ok(st.avg) ? stressLabel(st.avg) : '–'}`), stat(num(st.max), appText('högst')), stat(num(st.day?.activityMin), appText('min träning, ej mätt'))])}
        ${totalMin ? `<div class="hr-levels">${STRESS_LEVELS.map(l => `<i data-level="${l.key}" style="flex:${minutes[l.key] || 0}"></i>`).join('')}</div>
          <ul class="hr-legend">${STRESS_LEVELS.map(l => `<li data-level="${l.key}">${l.label} <b>${hm(minutes[l.key] || 0)}</b></li>`).join('')}</ul>` : ''}`),
      card(appText('Stress 30 dagar'), trend(stress.map(s => ({ d: s.date, v: s.value })), { higherIsBetter: false })),
      card(appText('Body Battery på morgonen'), trend(nights.map(n => ({ d: n.date, v: n.body_battery })), { higherIsBetter: true })),
      card(appText('Redo för träning'), stats([
        stat(num(ready.score), appText`beredskap · ${READY[ready.level] || '–'}`, ready.level === 'HIGH' || ready.level === 'PRIME' ? 'good' : ready.level ? 'watch' : ''),
        stat(num(h.cns?.score), 'CNS'),
        stat(ok(Math.abs(debt)) ? `${debt <= 0 ? '+' : '−'}${hm(Math.abs(Math.round(debt)))}` : '–', debt <= 0 ? appText('sömn över målet') : appText('sömnskuld'), debt <= 0 ? 'good' : 'watch'),
      ])),
    ].join('');
  }

  // ─── Andning ──────────────────────────────────────────────────

  function renderBreath({ health: h, isToday }) {
    const resp = h.respiration || {}, spo2 = h.spo2 || {};
    // SpO₂: 95–100 % är normalt vid havsnivå. Korta dippar under sömnen är
    // vanliga; ett snitt under 94 % eller många värden under 90 % är värt att kolla.
    const spoTone = !ok(spo2.avg) ? '' : spo2.avg >= 95 ? 'good' : spo2.avg >= 92 ? 'watch' : 'bad';
    const minTone = !ok(spo2.min) ? '' : spo2.min >= 90 ? 'good' : spo2.min >= 85 ? 'watch' : 'bad';
    // Andning i vila: 12–20 andetag/min är normalt, under sömn ofta 10–16.
    const respTone = !ok(resp.sleepAvg) ? '' : resp.sleepAvg >= 10 && resp.sleepAvg <= 18 ? 'good' : 'watch';

    $('hr-breath').innerHTML = [
      card('', appMarkup`<div class="hr-hero">
          <span class="hr-hero-num">${num(resp.sleepAvg ?? resp.avg)}<small>andetag/min</small></span>
          <span class="hr-hero-text"><b>${ok(resp.sleepAvg) ? appText('Andning under sömn') : isToday ? appText('Andning i dag') : appText('Andning under dagen')}</b><small>Normalt i vila är 12–20 andetag per minut, under sömn ofta lite lägre.</small></span>
        </div>
        ${stats([stat(num(resp.sleepAvg), appText('under sömn'), respTone), stat(num(resp.avg), isToday ? appText('dagens snitt') : appText('snitt'))])}`, 'hr-hero-card'),
      card(appText('Syremättnad (SpO₂)'), appMarkup`${stats([stat(`${num(spo2.avg)} <small>%</small>`, 'snitt', spoTone), stat(`${num(spo2.min)} <small>%</small>`, appText('lägsta'), minTone)])}
        ${scale(spo2.avg, 85, 100, [
          { from: 85, to: 90, tone: 'bad', label: '85' }, { from: 90, to: 95, tone: 'watch', label: '90' }, { from: 95, to: 100, tone: 'good', label: '95' },
        ], appText('Syremättnad mot normalt spann'))}
        ${isToday && ok(spo2.min) ? appMarkup`<p class="hr-note">95–100 % är normalt. Enstaka dippar under natten, som ${num(spo2.min)} %, är vanliga och oftast ofarliga. Är snittet lågt flera nätter i rad är det värt att kolla.</p>` : ''}`),
    ].join('');
  }

  // ─── Laddning ─────────────────────────────────────────────────

  function renderPastRecovery(nights, stress, date) {
    const night = nights.find(n => n.date === date);
    const dayStress = stress.find(d => d.date === date)?.value;
    $('hr-recovery').innerHTML = [
      card(appText('Nattens återhämtning'), stats([
        stat(num(night?.sleep_hours, 1), appText('timmar sömn')),
        stat(num(night?.hrv_avg), 'HRV (ms)'),
        stat(num(night?.resting_hr), appText('Vilopuls')),
      ])),
      card(appText('Stress'), stats([
        stat(num(dayStress), appText`snitt · ${ok(dayStress) ? stressLabel(dayStress) : '–'}`),
      ])),
      card(appText('Stress 30 dagar'), trend(stress.map(s => ({ d: s.date, v: s.value })), { higherIsBetter: false })),
    ].join('');
    return [dayStress, night?.sleep_hours, night?.hrv_avg, night?.resting_hr].some(ok);
  }

  window.loadHealthRoom = id => {
    let history, stress, activities, phys;
    return window.healthDayPicker($('page-' + id), async (date, isToday, signal) => {
      if (id === 'food') {
        window.renderNutritionLog?.(date);
        activities ??= settle(getJson('/api/activities?days=365&refresh=0&calendar=1').then(res => res.activities || []));
        const health = currentHealthData || await (isToday ? getJson('/api/health') : settle(getJson('/api/health')));
        if (signal.aborted) return;
        return renderFood(health, date, isToday, signal, activities);
      }
      if (id === 'breath') {
        const health = isToday ? currentHealthData || await getJson('/api/health')
          : await window.fetchHealthDay(date, id, signal);
        if (signal.aborted) return;
        renderBreath({ health, isToday });
        return [health.respiration?.avg, health.respiration?.sleepAvg, health.spo2?.avg, health.spo2?.min].some(ok);
      }

      history ??= settle(getJson('/api/sleep?days=60'));
      if (id === 'heart' && isToday) phys ??= settle(getJson('/api/physiology'));
      if (id === 'recovery') stress ??= settle(getJson('/api/health/stress-history?days=60'));
      const [health, sleep, stressData, physiology] = await Promise.all([
        isToday ? currentHealthData || getJson('/api/health') : null, history, stress, phys,
      ]);
      if (signal.aborted) return;
      const first = addDaysIso(date, -29);
      const nights = (sleep?.nights || [])
        .filter(n => n.date >= first && n.date <= date)
        .sort((a, b) => a.date.localeCompare(b.date));
      const stressDays = (stressData?.values || []).filter(s => s.date >= first && s.date <= date);
      if (id === 'recovery') {
        if (isToday) return renderRecovery({ health, nights, stress: stressDays });
        if (!sleep && !stressData) throw new Error('Recovery history unavailable');
        return renderPastRecovery(nights, stressDays, date);
      }
      if (isToday) return renderHeart({ health, nights, phys: physiology, isToday });
      if (!sleep) throw new Error('Heart history unavailable');

      const night = nights.find(n => n.date === date);
      const lastWeek = nights.filter(n => n.date >= addDaysIso(date, -6));
      renderHeart({
        health: {
          restingHR: { value: night?.resting_hr, sevenDayAvg: mean(lastWeek.map(n => n.resting_hr).filter(ok)) },
          hrv: { lastNightAvg: night?.hrv_avg, weeklyAvg: mean(lastWeek.map(n => n.hrv_avg).filter(ok)) },
        },
        nights, isToday,
      });
      return [night?.resting_hr, night?.hrv_avg].some(ok);
    });
  };
})();
