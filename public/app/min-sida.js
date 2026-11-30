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

  function render({ rp, phys, season, intensity, prs }) {
    const name = ($('settings-account-title')?.textContent || '').replace(/^Inloggad som\s*/, '').trim() || appText('Du');
    const race = season?.race || {};
    const target = rp?.target || {};
    const health = typeof currentHealthData !== 'undefined' ? currentHealthData : null;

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
        ${stat(esc((phys?.zones?.T?.pace || '–').replace('/km', '')), appText('tröskelfart /km'))}
        ${stat(num(phys?.lthr?.value), appText('tröskelpuls'))}
        ${stat(num(health?.restingHR?.value), appText('vilopuls'))}
        ${stat(esc((phys?.zones?.E?.text || '–').replace('/km', '')), appText('lugn fart /km'))}
        ${stat(num(rp?.model?.paceSec ? 1000 / rp.model.paceSec * 3.6 : null, 1), appText('km/h vid tröskel'))}
      </div>`);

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

    $('me-content').innerHTML = hero + numbers + recordsCard(prs, rp) + form + half;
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
    if (!rp && !phys && !season && !intensity) { root.innerHTML = appMarkup('<p class="me-muted">Kunde inte hämtas.</p>'); return; }
    render({ rp, phys, season, intensity, prs });
  };
})();
