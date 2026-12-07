(() => {
  const card = document.getElementById('st-endurance');
  const score = document.getElementById('st-endurance-score');
  const level = document.getElementById('st-endurance-level');
  const change = document.getElementById('st-endurance-change');
  const viz = document.getElementById('st-endurance-viz');
  if (!card || !score || !level || !change || !viz) return;

  const esc = value => escapeHtml(String(value ?? ''));
  const ok = value => Number.isFinite(value);
  const number = new Intl.NumberFormat(appLocale);
  const signedNumber = new Intl.NumberFormat(appLocale, { signDisplay: 'exceptZero' });
  const shortDate = iso => {
    const d = new Date(`${String(iso).slice(0, 10)}T12:00:00`);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleDateString(appLocale, { day: 'numeric', month: 'short' });
  };

  const ES_TIERS = [
    { key: 'recreational', label: 'Motionär', span: 21 },
    { key: 'intermediate', label: 'Mellannivå', span: 10 },
    { key: 'trained', label: 'Tränad', span: 10 },
    { key: 'well_trained', label: 'Vältränad', span: 11 },
    { key: 'expert', label: 'Expert', span: 14 },
    { key: 'superior', label: 'Överlägsen', span: 15 },
    { key: 'elite', label: 'Elit', span: 19 },
  ];

  function sparkline(history) {
    const pts = (history || []).filter(p => ok(p?.score) && p?.date);
    if (pts.length < 3) return '';
    const w = 300, h = 64, pad = 6;
    const vals = pts.map(p => p.score);
    const minV = Math.min(...vals), maxV = Math.max(...vals);
    const span = Math.max(250, maxV - minV);
    const lo = minV - span * 0.15, hi = maxV + span * 0.15;
    const x = i => (i / (pts.length - 1)) * w;
    const y = v => h - pad - ((v - lo) / (hi - lo)) * (h - pad * 2);
    const coords = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.score).toFixed(1)}`);
    const area = `0,${h} ${coords.join(' ')} ${w},${h}`;
    const last = pts.at(-1);
    return `<svg class="me-spark st-es-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${esc(appText('Uthållighetspoäng över tid'))}">
        <polygon class="me-spark-fill" points="${area}"/>
        <polyline class="me-spark-line" points="${coords.join(' ')}"/>
        <circle class="me-spark-dot" cx="${x(pts.length - 1).toFixed(1)}" cy="${y(last.score).toFixed(1)}" r="3.2"/>
      </svg>
      <div class="me-bars-foot"><span>${esc(shortDate(pts[0].date))}</span><span>${esc(appText('90-dagarstrend'))}</span><span>${esc(shortDate(last.date))}</span></div>`;
  }

  function tierBar(val) {
    const pinPct = Math.max(2, Math.min(98, ((val - 3000) / 8000) * 100));
    return `<div class="me-es-bar-wrap">
        <div class="me-es-bar">${ES_TIERS.map(t => `<i data-tier="${t.key}" style="flex:${t.span}" title="${esc(appText(t.label))}"></i>`).join('')}</div>
        <span class="me-es-pin" style="left:${pinPct.toFixed(1)}%"></span>
      </div>
      <div class="me-bars-foot"><span>${esc(appText('Motionär'))}</span><span>${esc(appText('Vältränad'))}</span><span>${esc(appText('Elit'))}</span></div>`;
  }

  function fallbackFromActivities(actsRes, phys) {
    const rawList = actsRes?.activities || [];
    if (!rawList.length) return null;
    const health = typeof currentHealthData !== 'undefined' ? currentHealthData : null;
    const rhr = ok(health?.restingHR?.value) && health.restingHR.value >= 30 && health.restingHR.value <= 110 ? health.restingHR.value : 50;
    const maxHrCandidates = rawList.map(a => Number(a.maxHR)).filter(h => ok(h) && h >= 120 && h <= 220).sort((a, b) => a - b);
    const maxHr = maxHrCandidates.length ? maxHrCandidates[Math.min(maxHrCandidates.length - 1, Math.round((maxHrCandidates.length - 1) * 0.98))] : 195;
    const denom = Math.max(maxHr - rhr, 30);
    const fallbackRate = tk => /run/.test(tk) ? 1.5 : /cycl|bik|ride/.test(tk) ? 1.0 : /strength|weight/.test(tk) ? 0.7 : /walk|hik/.test(tk) ? 0.3 : 0.8;
    const tiers = [
      [5100, 'recreational', 'Motionär'], [5800, 'intermediate', 'Mellannivå'],
      [6600, 'trained', 'Tränad'], [7500, 'well_trained', 'Vältränad'],
      [8600, 'expert', 'Expert'], [9800, 'superior', 'Överlägsen'],
      [Infinity, 'elite', 'Elit'],
    ];
    const entries = [];
    for (const a of rawList) {
      const dateStr = String(a.startTimeLocal || a.date || '').slice(0, 10);
      const dur = Number(a.duration);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr) || !ok(dur) || dur < 600) continue;
      const tk = String(a.activityType?.typeKey || a.type || '').toLowerCase();
      const durMin = dur / 60;
      let tl = 0;
      if (ok(a.averageHR) && a.averageHR > 0) {
        const hrr = Math.max(0.05, Math.min(1, (a.averageHR - rhr) / denom));
        const spread = ok(a.maxHR) && a.maxHR > a.averageHR ? Math.max(0, Math.min(0.35, (a.maxHR - a.averageHR) / denom)) : 0;
        const hrrEff = Math.max(0.05, Math.min(1, hrr + 0.25 * Math.max(0, spread - 0.1)));
        tl = Math.round(durMin * hrrEff * 0.64 * Math.exp(1.92 * hrrEff) * 1.15);
      } else {
        tl = Math.round(durMin * fallbackRate(tk));
      }
      const factor = durMin < 45 ? 1 : durMin <= 90 ? 1 + 0.25 * (durMin - 45) / 45 : 1.25 + 0.3 * Math.min(1, (durMin - 90) / 90);
      entries.push({ ms: new Date(`${dateStr}T12:00:00`).getTime(), date: dateStr, durMin, credit: tl * factor });
    }
    if (entries.length < 3) return { available: false };
    let dayWeightSum = 0;
    for (let age = 0; age < 90; age++) dayWeightSum += Math.exp(-age / 35);
    const vo2Val = ok(phys?.vdot?.value) ? phys.vdot.value : 45;
    const scoreOn = endMs => {
      const startMs = endMs - 89 * 86400000;
      const daily = new Map(), wkCount = Array(12).fill(0), wkMin = Array(12).fill(0);
      let longHours = 0, recentCount = 0;
      for (const e of entries) {
        if (e.ms < startMs || e.ms > endMs) continue;
        recentCount++;
        const age = Math.round((endMs - e.ms) / 86400000);
        daily.set(e.date, (daily.get(e.date) || 0) + e.credit);
        if (e.durMin >= 60) longHours += (Math.min(e.durMin, 240) / 60) * Math.exp(-age / 45);
        if (age >= 0 && age < 84) { const w = Math.floor(age / 7); wkCount[w]++; wkMin[w] += e.durMin; }
      }
      let wCredit = 0;
      for (const [dStr, cr] of daily) {
        const age = Math.round((endMs - new Date(`${dStr}T12:00:00`).getTime()) / 86400000);
        wCredit += cr * Math.exp(-age / 35);
      }
      const activeWeeks = wkCount.filter((c, i) => c >= 2 || wkMin[i] >= 90).length;
      const total = Math.max(2000, Math.min(12000, Math.round(
        2500 + 4200 * (1 - Math.exp(-(wCredit / dayWeightSum) / 75))
        + 3200 * Math.max(0, Math.min(1, (vo2Val - 25) / 55))
        + 1600 * (1 - Math.exp(-longHours / 10))
        + 800 * (activeWeeks / 12))));
      return { score: total, recentCount };
    };
    const todayIso = localDateKey(new Date());
    const todayMs = new Date(`${todayIso}T12:00:00`).getTime();
    const cur = scoreOn(todayMs);
    if (cur.recentCount < 3) return { available: false };
    const [, lv, levelLabel] = tiers.find(([upper]) => cur.score < upper);
    const history = [];
    for (let off = 90; off >= 0; off -= 3) {
      const dMs = todayMs - off * 86400000;
      const pt = scoreOn(dMs);
      if (pt.recentCount >= 3) history.push({ date: localDateKey(new Date(dMs)), score: pt.score });
    }
    const ref = history.find(h => h.date < todayIso && Math.abs(new Date(`${h.date}T12:00:00`).getTime() - (todayMs - 28 * 86400000)) <= 7 * 86400000);
    return { available: true, score: cur.score, level: lv, levelLabel, change28: ref ? Math.round(cur.score - ref.score) : null, history };
  }

  function render(data) {
    const available = data?.available === true && ok(data.score);
    const roundedChange = available && ok(data.change28) ? Math.round(data.change28) : 0;
    const hasChange = available && ok(data.change28) && roundedChange !== 0;
    score.hidden = !available;
    score.textContent = available ? number.format(Math.round(data.score)) : '';
    let status = appText('Tillfälligt otillgänglig');
    if (available) status = appText(data.levelLabel || '');
    else if (data?.available === false) status = appText('För lite data');
    level.textContent = status;
    if (available && data.level) level.dataset.tier = data.level;
    else delete level.dataset.tier;
    change.hidden = !hasChange;
    if (hasChange) {
      change.dataset.tone = roundedChange > 0 ? 'good' : 'watch';
      change.textContent = `${signedNumber.format(roundedChange)} · ${appText('4 v')}`;
    } else {
      delete change.dataset.tone;
      change.textContent = '';
    }
    if (available) {
      viz.innerHTML = tierBar(data.score) + sparkline(data.history);
      viz.hidden = false;
    } else {
      viz.innerHTML = '';
      viz.hidden = true;
    }
  }

  const openMe = () => { if (typeof goto === 'function') goto('me'); };
  card.addEventListener('click', openMe);
  card.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      openMe();
    }
  });

  let pending;
  window.loadStartEndurance = () => {
    if (pending) return pending;
    pending = (async () => {
      const response = await fetch('/api/endurance-score');
      if (response.ok) {
        render(await response.json());
        return;
      }
      if (response.status === 404) {
        const [acts, phys] = await Promise.all([
          fetch('/api/activities?days=90&refresh=0').then(r => r.ok ? r.json() : null).catch(() => null),
          fetch('/api/physiology').then(r => r.ok ? r.json() : null).catch(() => null),
        ]);
        render(fallbackFromActivities(acts, phys));
        return;
      }
      throw new Error('endurance score');
    })().catch(() => render(null)).finally(() => { pending = null; });
    return pending;
  };
})();
