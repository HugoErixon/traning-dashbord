// Min sida (page-me) i mobilappen: en personlig översikt som öppnas från
// menyn under gubben uppe till höger. Visar vem du är som löpare: målet och
// loppet, nyckeltalen (VDOT, tröskelfart, tröskelpuls, vilopuls), personbästa
// från Garmin (/api/personal-records), formen
// just nu (Trainyzes prognos per distans) och löpningen det senaste halvåret.
// Data: /api/race-predictor, /api/physiology, /api/season-plan och
// /api/intensity?weeks=26 (veckornas km räknas på alla pass). Regelbaserat.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value);
  const num = (value, digits = 0) => ok(value) ? Number(value).toLocaleString(appLocale, { maximumFractionDigits: digits }) : '–';
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  const longDate = iso => { const [y, m, d] = String(iso).split('-').map(Number); return `${d} ${MONTHS[m - 1]} ${y}`; };
  const shortDate = iso => { const [, m, d] = String(iso).split('-').map(Number); return `${d} ${MONTHS[m - 1]}`; };
  const fmtDiff = sec => { const s = Math.abs(Math.round(sec)); return `${sec < 0 ? '−' : '+'}${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

  async function getJson(url) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.error || appText('Kunde inte hämtas.'));
    return data;
  }
  const settle = p => p.catch(() => null);

  const card = (title, body, cls = '') => `<section class="sd-card me-card ${cls}">${title ? `<h3 class="sd-title">${esc(title)}</h3>` : ''}${body}</section>`;
  const stat = (value, label) => `<span class="me-stat"><b>${value}</b><small>${esc(label)}</small></span>`;

  const clock = sec => {
    if (!ok(sec)) return '–';
    const s = Math.round(sec), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
  };
  const pace = sec => ok(sec) ? `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, '0')}/km` : '';
  const monthYear = iso => { if (!iso) return ''; const [y, m] = iso.split('-').map(Number); return `${MONTHS[m - 1]} ${y}`; };

  // Personbästa från Garmin, jämförda med dagens prognos på samma distans.
  function recordsCard(prs, rp) {
    const records = prs?.records || [];
    if (!records.length) return '';
    const predicted = Object.fromEntries((rp?.predictions || []).map(p => [p.key, p.seconds]));
    const rows = records.map(r => {
      const pred = predicted[r.key];
      const diff = ok(pred) ? pred - r.seconds : null;
      // Prognosen under personbästat betyder att formen nu räcker till ett nytt rekord.
      const hint = diff == null ? '' : diff < 0 ? appMarkup`<em data-tone="good">prognos ${clock(pred)} · snabbare än PB</em>`
        : appMarkup`<em>prognos ${clock(pred)}</em>`;
      return `<li><span class="me-dist">${esc(r.label)}<small>${esc(monthYear(r.date))}${r.activityName ? ' · ' + esc(r.activityName.replace(/ Running$/, '')) : ''}</small>${hint}</span>
          <b>${esc(clock(r.seconds))}</b><small>${esc(pace(r.paceSec))}</small></li>`;
    }).join('');
    const longest = prs.longestRun ? appMarkup`<p class="me-note">Längsta löppasset: <b>${num(prs.longestRun.km, 1)} km</b> (${esc(monthYear(prs.longestRun.date))}).</p>` : '';
    return card(appText('Personbästa'), appMarkup`<ul class="me-preds me-prs">${rows}</ul>${longest}
      <p class="me-note">Från Garmin, alla tider. Snabbaste sträckan inom ett pass räknas, inte bara lopp.</p>`);
  }

  const fmtSec = sec => `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, '0')}/km`;

  function vdotFromHalf(sec) {
    if (!ok(sec) || sec <= 0) return null;
    const min = sec / 60, v = 21097.5 / min;
    const vo2 = -4.60 + 0.182258 * v + 0.000104 * v * v;
    const frac = 0.8 + 0.1894393 * Math.exp(-0.012778 * min) + 0.2989558 * Math.exp(-0.1932605 * min);
    const val = vo2 / frac;
    return val >= 25 && val <= 85 ? Math.round(val * 10) / 10 : null;
  }

  function tPaceFromVdot(vdot) {
    if (!ok(vdot)) return null;
    const a = 0.000104, b = 0.182258, c = -4.60 - vdot * 0.88;
    const speed = (-b + Math.sqrt(b * b - 4 * a * c)) / (2 * a);
    return Math.round(60000 / speed);
  }

  function fallbackFitness(phys, rp, health) {
    const history = (rp?.history || [])
      .filter(p => p.t && ok(p.half))
      .map(p => {
        const v = vdotFromHalf(p.half);
        return v == null ? null : { date: p.t, vo2max: v, thresholdPaceSec: tPaceFromVdot(v) };
      })
      .filter(Boolean);
    const halfPred = (rp?.predictions || []).find(p => p.key === 'half')?.seconds;
    const vo2 = (ok(halfPred) ? vdotFromHalf(halfPred) : null)
      ?? history.at(-1)?.vo2max
      ?? (ok(phys?.vdot?.value) ? phys.vdot.value : null);
    const tSec = tPaceFromVdot(vo2) ?? (ok(phys?.zones?.T?.paceSec) ? phys.zones.T.paceSec : null);
    if (vo2 == null || tSec == null) return null;
    const todayIso = localDateKey(new Date());
    const targetMs = Date.now() - 28 * 86400000;
    let ref = null, bestDiff = Infinity;
    for (const pt of history) {
      if (pt.date >= todayIso) continue;
      const diff = Math.abs(new Date(`${pt.date}T12:00:00`).getTime() - targetMs);
      if (diff <= 7 * 86400000 && diff < bestDiff) { ref = pt; bestDiff = diff; }
    }
    const label = appText('Trainyzes fart–puls-modell');
    return {
      available: true,
      vo2max: {
        value: vo2,
        change28: ref ? Math.round((vo2 - ref.vo2max) * 10) / 10 : null,
        source: 'lap_model',
        sourceLabel: label,
      },
      thresholdPace: {
        paceSec: tSec,
        pace: fmtSec(tSec),
        kmh: Math.round((3600 / tSec) * 10) / 10,
        change28Sec: ref ? Math.round(tSec - ref.thresholdPaceSec) : null,
        source: 'lap_model',
        sourceLabel: label,
      },
      inputs: {
        lthr: phys?.lthr?.value ?? rp?.model?.lthr ?? null,
        maxHr: rp?.model?.maxHr ?? null,
        rhr: health?.restingHR?.value ?? null,
      },
      history,
    };
  }

  function fitnessSparkline(history) {
    const pts = (history || []).filter(p => ok(p.vo2max));
    if (pts.length < 3) return '';
    const w = 300, h = 64, pad = 6;
    const vals = pts.map(p => p.vo2max);
    const minV = Math.min(...vals), maxV = Math.max(...vals);
    const span = Math.max(0.8, maxV - minV);
    const lo = minV - span * 0.15, hi = maxV + span * 0.15;
    const x = i => (i / (pts.length - 1)) * w;
    const y = v => h - pad - ((v - lo) / (hi - lo)) * (h - pad * 2);
    const coords = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.vo2max).toFixed(1)}`);
    const area = `0,${h} ${coords.join(' ')} ${w},${h}`;
    const last = pts.at(-1);
    return `<svg class="me-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${esc(appText('VO₂max över tid'))}">
        <polygon class="me-spark-fill" points="${area}"/>
        <polyline class="me-spark-line" points="${coords.join(' ')}"/>
        <circle class="me-spark-dot" cx="${x(pts.length - 1).toFixed(1)}" cy="${y(last.vo2max).toFixed(1)}" r="3.2"/>
      </svg>
      <div class="me-bars-foot"><span>${esc(shortDate(pts[0].date))}</span><span>${esc(appText('VO₂max-trend'))}</span><span>${esc(shortDate(last.date))}</span></div>`;
  }

  function fitnessCard(fit) {
    if (!fit) return '';
    if (!fit.available) {
      return card(
        appText('VO₂max & tröskelfart'),
        fit.reason ? `<p class="me-note">${esc(fit.reason)}</p>` : appMarkup('<p class="me-note">För få jämna utomhuspass med pulsdata ännu.</p>'),
        'me-fitness',
      );
    }
    const vo2 = fit.vo2max || {};
    const tp = fit.thresholdPace || {};
    const inp = fit.inputs || {};
    const vo2Delta = ok(vo2.change28) && Math.abs(vo2.change28) >= 0.1
      ? `<span class="me-delta" data-tone="${vo2.change28 > 0 ? 'good' : 'watch'}">${vo2.change28 > 0 ? '+' : '−'}${num(Math.abs(vo2.change28), 1)} · ${esc(appText('4 v'))}</span>`
      : '';
    const tpDelta = ok(tp.change28Sec) && Math.round(tp.change28Sec) !== 0
      ? `<span class="me-delta" data-tone="${tp.change28Sec < 0 ? 'good' : 'watch'}">${tp.change28Sec < 0 ? '−' : '+'}${Math.abs(Math.round(tp.change28Sec))} ${esc(appText('s/km'))} · ${esc(appText('4 v'))}</span>`
      : '';
    const paceMain = esc((tp.pace || '–').replace('/km', ''));
    const paceSub = ok(tp.kmh) ? `/km · ${num(tp.kmh, 1)} km/h` : '/km';
    const meta = [
      vo2.sourceLabel ? esc(vo2.sourceLabel) : '',
      inp.lthr ? `${esc(appText('Tröskelpuls'))} ${num(inp.lthr)}` : '',
      inp.maxHr ? `${esc(appText('maxpuls'))} ${num(inp.maxHr)}` : '',
      inp.rhr ? `${esc(appText('vilopuls'))} ${num(inp.rhr)}` : '',
    ].filter(Boolean).join(' · ');

    return card(appText('VO₂max & tröskelfart'), `
      <div class="me-fit-grid">
        <div class="me-fit-box">
          <small>${esc(appText('VO₂max'))}</small>
          <div class="me-fit-val"><b>${num(vo2.value, 1)}</b>${vo2Delta}</div>
        </div>
        <div class="me-fit-box">
          <small>${esc(appText('Tröskelfart'))}</small>
          <div class="me-fit-val"><b>${paceMain}</b><span class="me-fit-unit">${esc(paceSub)}</span>${tpDelta}</div>
        </div>
      </div>
      ${fitnessSparkline(fit.history)}
      ${meta ? `<p class="me-note">${meta}</p>` : ''}`, 'me-fitness');
  }

  function render({ rp, phys, season, intensity, prs, fitness }) {
    const name = ($('settings-account-title')?.textContent || '').replace(/^Inloggad som\s*/, '').trim() || appText('Du');
    const race = season?.race || {};
    const target = rp?.target || {};
    const health = typeof currentHealthData !== 'undefined' ? currentHealthData : null;
    const fit = fitness || phys?.trainyzeFitness;
    const tPace = fit?.thresholdPace?.pace || phys?.zones?.T?.pace || '–';
    const tKmh = fit?.thresholdPace?.kmh ?? (rp?.model?.paceSec ? 1000 / rp.model.paceSec * 3.6 : null);

    const hero = card('', `
      <div class="me-who">
        <span class="me-avatar" aria-hidden="true">${esc(name.slice(0, 1).toUpperCase())}</span>
        <span class="me-who-text"><b>${esc(name)}</b><small>${esc(target.label ? appText`Löpare · ${target.label.toLowerCase()} mot ${target.time}` : appText('Löpare'))}</small></span>
      </div>
      ${race.label ? appMarkup`<div class="me-race">
          <span class="me-race-text"><small>Nästa lopp</small><b>${esc(race.label)}</b><small>${esc(longDate(race.date))}</small></span>
          <span class="me-race-left"><b>${num(race.weeksLeft)}</b><small>veckor kvar</small></span>
        </div>` : ''}`, 'me-hero');

    const numbers = card(appText('Du i siffror'), `<div class="me-stats">
        ${stat(num(phys?.vdot?.value, 1), 'VDOT')}
        ${stat(esc(tPace.replace('/km', '')), appText('tröskelfart /km'))}
        ${stat(num(phys?.lthr?.value), appText('tröskelpuls'))}
        ${stat(num(health?.restingHR?.value), appText('vilopuls'))}
        ${stat(esc((phys?.zones?.E?.text || '–').replace('/km', '')), appText('lugn fart /km'))}
        ${stat(num(tKmh, 1), appText('km/h vid tröskel'))}
      </div>`);

    const fitCard = fitnessCard(fit);

    const preds = (rp?.predictions || []).map(p => {
      const change = rp.change28?.[p.key];
      const isGoal = target.distance === p.key;
      return `<li${isGoal ? ' data-goal' : ''}><span class="me-dist">${esc(p.label)}${isGoal ? appMarkup(' <em>mål</em>') : ''}</span>
          <b>${esc(p.time)}</b><small>${esc(p.pace)}</small>
          <span class="me-change" data-tone="${!ok(change) || !change ? '' : change < 0 ? 'good' : 'watch'}">${ok(change) && change ? fmtDiff(change) : ''}</span></li>`;
    }).join('');
    const form = preds ? card(appText('Formen just nu'), appMarkup`<ul class="me-preds">${preds}</ul>
        <p class="me-note">Trainyzes prognos för ett lopp i dag, med förändringen de senaste 4 veckorna.</p>`) : '';

    const weeks = (intensity?.weeks || []).filter(w => ok(w.runKm));
    const totalKm = weeks.reduce((s, w) => s + w.runKm, 0);
    const totalH = weeks.reduce((s, w) => s + (w.totalMin || 0), 0) / 60;
    const best = weeks.reduce((a, w) => (w.runKm > (a?.runKm || 0) ? w : a), null);
    const max = Math.max(1, ...weeks.map(w => w.runKm));
    const half = weeks.length ? card(appText('Senaste halvåret'), appMarkup`<div class="me-stats">
        ${stat(num(totalKm), appText('km löpning'))}
        ${stat(num(totalH), appText('timmar träning'))}
        ${stat(num(totalKm / weeks.length, 1), appText('km per vecka'))}
      </div>
      <div class="me-bars">${weeks.map(w => `<i style="height:${Math.max(3, w.runKm / max * 100)}%"${w === best ? ' data-best' : ''} title="v. ${esc(w.isoWeek)}: ${num(w.runKm)} km"></i>`).join('')}</div>
      <div class="me-bars-foot"><span>v. ${esc(weeks[0].isoWeek)}</span><span>Bästa veckan ${num(best?.runKm)} km (v. ${esc(best?.isoWeek)})</span><span>nu</span></div>`) : '';

    $('me-content').innerHTML = hero + numbers + fitCard + recordsCard(prs, rp) + form + half;
  }

  window.loadMe = async () => {
    const root = $('me-content');
    if (!root) return;
    if (!root.innerHTML.trim()) root.innerHTML = appMarkup('<p class="me-muted">Hämtar…</p>');
    const [rp, phys, season, intensity, prs] = await Promise.all([
      settle(getJson('/api/race-predictor')), settle(getJson('/api/physiology')),
      settle(getJson('/api/season-plan')), settle(getJson('/api/intensity?weeks=26')),
      settle(getJson('/api/personal-records')),
    ]);
    let fitness = phys?.trainyzeFitness;
    if (!fitness) fitness = await settle(getJson('/api/fitness-metrics'));
    if (!fitness) fitness = fallbackFitness(phys, rp, typeof currentHealthData !== 'undefined' ? currentHealthData : null);
    if (!rp && !phys && !season && !intensity && !fitness) { root.innerHTML = appMarkup('<p class="me-muted">Kunde inte hämtas.</p>'); return; }
    render({ rp, phys, season, intensity, prs, fitness });
  };
})();
