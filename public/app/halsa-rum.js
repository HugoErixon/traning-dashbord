// Hälsans rum i mobilappen: Hjärta (page-heart), Kost (page-food),
// Återhämtning (page-recovery) och Andning (page-breath). Öppnas från korten
// på Hälsa (halsa.js) och laddas via window.loadHealthRoom(id) från goto().
//
// Dagens värden kommer från /api/health. Historiken för vilopuls, HRV och
// Body Battery kommer från nätterna i /api/sleep, och stressen per dag från
// /api/health/stress-history. Kalorier, andning och SpO₂ finns bara för i dag.
// Allt är regelbaserat; gränserna står i koden där de används.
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

  let cache = null, cacheAt = 0;
  async function data() {
    if (cache && Date.now() - cacheAt < 60_000) return cache;
    const [health, sleep, stress, phys] = await Promise.all([
      currentHealthData ? Promise.resolve(currentHealthData) : getJson('/api/health'),
      settle(getJson('/api/sleep?days=30')),
      settle(getJson('/api/health/stress-history?days=30')),
      settle(getJson('/api/physiology')),
    ]);
    const nights = (sleep?.nights || []).slice().sort((a, b) => a.date.localeCompare(b.date));
    cache = { health, nights, stress: stress?.values || [], phys };
    cacheAt = Date.now();
    return cache;
  }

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

  function renderHeart({ health: h, nights, phys }) {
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
        ${stats([stat(num(rhr.sevenDayAvg), appText('7 dagars snitt')), stat(num(rhr.min), appText('lägsta i natt')), stat(num(rhrBase), appText('30 dagars snitt'), rhrTone)])}`, 'hr-hero-card'),
      card(appText('Vilopuls 30 dagar'), trend(nights.map(n => ({ d: n.date, v: n.resting_hr })), { unit: '', higherIsBetter: false })),
      card(appText('HRV i natt'), `${stats([
          stat(`${num(hrv.lastNightAvg)} <small>ms</small>`, appText('nattens snitt')),
          stat(`${num(hrv.weeklyAvg)} <small>ms</small>`, appText('7 dagars snitt')),
          stat(esc(HRV_TEXT[hrv.status] || '–'), 'status', hrv.status === 'BALANCED' ? 'good' : hrv.status ? 'watch' : ''),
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

  async function renderFood({ health: h }) {
    const d = h.daily || {};
    const total = d.caloriesTotal, active = d.caloriesActive, bmr = d.caloriesBmr;
    // Träningens kalorier i dag ur klockans pass.
    let training = null, sessions = [];
    try {
      const acts = (await getJson('/api/activities?days=1&refresh=0&calendar=1')).activities || [];
      const today = localDateKey(new Date());
      sessions = acts.filter(a => String(a.startTimeLocal || '').slice(0, 10) === today && ok(a.calories));
      training = sessions.reduce((s, a) => s + a.calories, 0);
    } catch { /* visas som saknad */ }
    const activeShare = ok(total) && total > 0 && ok(active) ? active / total : 0;
    const now = new Date();
    $('hr-food').innerHTML = [
      card('', appMarkup`<div class="hr-hero">
          <span class="hr-hero-num">${num(total)}<small>kcal</small></span>
          <span class="hr-hero-text"><b>Förbrukat hittills i dag</b><small>Enligt klockan, kl. ${now.toLocaleTimeString(appLocale, { hour: '2-digit', minute: '2-digit' })}</small></span>
        </div>
        <div class="hr-split" aria-hidden="true"><i class="hr-split-bmr" style="flex:${1 - activeShare}"></i><i class="hr-split-act" style="flex:${activeShare}"></i></div>
        ${stats([stat(num(bmr), appText('vila (BMR)')), stat(num(active), appText('aktivt')), stat(num(training), appText('varav träning'))])}`, 'hr-hero-card'),
      card(appText('Rörelse i dag'), stats([
        stat(num(d.steps), appText`steg av ${num(d.stepGoal)}`, ok(d.stepPct) && d.stepPct >= 100 ? 'good' : ''),
        stat(ok(d.distanceM) ? num(d.distanceM / 1000, 1) + ' <small>km</small>' : '–', appText('totalt')),
        stat(num(d.intensityMinutes), appText`intensitetsmin · mål ${num(d.intensityGoal)}/v`),
      ])),
      sessions.length ? card(appText('Dagens pass'), `<ul class="hr-list">${sessions.map(a => `<li><span>${esc(a.activityName || appText('Pass'))}</span><b>${num(a.calories)} kcal</b></li>`).join('')}</ul>`) : '',
      card(appText('Matloggen'), appMarkup`<div class="hr-soon"><span class="hr-soon-icon" aria-hidden="true">🍽</span>
          <span><b>Kommer snart</b><small>Här loggar du vad du äter och ser intaget mot det du förbrukar.</small></span></div>`),
    ].join('');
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

  function renderBreath({ health: h }) {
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
          <span class="hr-hero-text"><b>${ok(resp.sleepAvg) ? appText('Andning under sömn') : appText('Andning i dag')}</b><small>Normalt i vila är 12–20 andetag per minut, under sömn ofta lite lägre.</small></span>
        </div>
        ${stats([stat(num(resp.sleepAvg), appText('under sömn'), respTone), stat(num(resp.avg), 'dagens snitt')])}`, 'hr-hero-card'),
      card(appText('Syremättnad (SpO₂)'), appMarkup`${stats([stat(`${num(spo2.avg)} <small>%</small>`, 'snitt', spoTone), stat(`${num(spo2.min)} <small>%</small>`, appText('lägsta'), minTone)])}
        ${scale(spo2.avg, 85, 100, [
          { from: 85, to: 90, tone: 'bad', label: '85' }, { from: 90, to: 95, tone: 'watch', label: '90' }, { from: 95, to: 100, tone: 'good', label: '95' },
        ], appText('Syremättnad mot normalt spann'))}
        <p class="hr-note">95–100 % är normalt. Enstaka dippar under natten, som ${num(spo2.min)} %, är vanliga och oftast ofarliga. Är snittet lågt flera nätter i rad är det värt att kolla.</p>`),
    ].join('');
  }

  // ─── Laddning ─────────────────────────────────────────────────

  const ROOMS = { heart: ['hr-heart', renderHeart], food: ['hr-food', renderFood], recovery: ['hr-recovery', renderRecovery], breath: ['hr-breath', renderBreath] };

  window.loadHealthRoom = async id => {
    const [rootId, render] = ROOMS[id] || [];
    const root = $(rootId);
    if (!root) return;
    try { await render(await data()); }
    catch { root.innerHTML = appMarkup('<p class="hr-muted">Hälsodatan kunde inte hämtas.</p>'); }
  };
})();
