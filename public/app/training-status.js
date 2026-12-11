(() => {
  const card = document.createElement('details');
  card.id = 'training-status-card';
  card.className = 'training-status';
  card.innerHTML = appMarkup`
    <summary>
      <span class="training-status-heading">Träningsstatus</span>
      <strong data-status aria-live="polite">Laddar…</strong>
    </summary>
    <div class="training-status-details">
      <p data-description></p>
      <dl></dl>
      <p class="training-status-periods" hidden>Senaste veckans belastning jämförs med veckosnittet från vecka 3–6 bakåt. HRV och vilopuls jämförs över 7 dagar och kondition över 14 dagar, mot respektive föregående 28 dagar.</p>
      <button type="button" hidden>Försök igen</button>
    </div>`;
  // Rutan Status på startsidan visar läget (start.js). Kortet med signalerna
  // ligger på sidan Träningsstatus, som rutan öppnar (start-detalj.js).
  const slot = document.getElementById('ts-slot');
  const response = document.createElement('section');
  response.className = 'sd-card ts-response';
  const subnav = document.querySelector('#page-home > .subnav');
  if (slot) {
    card.open = true;
    card.classList.add('training-status-page');
    slot.append(card);
    slot.after(response);
    response.innerHTML = appMarkup`<h3 class="sd-title">Så svarar kroppen</h3><p class="sd-empty">Laddar…</p>`;
  } else if (subnav) {
    subnav.after(card);
  } else {
    return;
  }
  const announce = data => {
    window.trainingStatus = data;
    window.dispatchEvent(new CustomEvent('trainyze:training-status', { detail: data }));
  };

  const label = card.querySelector('[data-status]');
  const description = card.querySelector('[data-description]');
  const signals = card.querySelector('dl');
  const periods = card.querySelector('.training-status-periods');
  const retry = card.querySelector('button');
  const percent = new Intl.NumberFormat(appLocale, {
    style: 'percent', maximumFractionDigits: 1, signDisplay: 'exceptZero',
  });

  const signed = new Intl.NumberFormat(appLocale, { maximumFractionDigits: 1, signDisplay: 'exceptZero' });
  const dateLabel = new Intl.DateTimeFormat(appLocale, { day: 'numeric', month: 'short' });
  const shortDate = day => dateLabel.format(new Date(day + 'T12:00:00'));
  const esc = escapeHtml;
  const missing = appText('Saknas');
  let selectedWeek;

  function durationLabel(minutes) {
    if (minutes == null) return missing;
    const hours = Math.floor(minutes / 60);
    return hours ? `${hours} h ${minutes % 60} min` : `${minutes} min`;
  }

  function renderResponse(weeks, error = false) {
    if (!slot) return;
    if (!weeks?.some(week => week.hrvChange != null || week.restingHrChange != null)) {
      response.innerHTML = appMarkup`<h3 class="sd-title">Så svarar kroppen</h3>
        <p class="sd-empty">${esc(appText(error || !Array.isArray(weeks) ? 'Din återhämtningstrend kunde inte hämtas.' :
          'Det behövs fler HRV- eller vilopulsmätningar för att jämföra veckorna med din baslinje.'))}</p>`;
      return;
    }

    const hrvRange = Math.max(10, ...weeks.map(week => Math.abs(week.hrvChange ?? 0)));
    const maxMinutes = Math.max(1, ...weeks.map(week => week.trainingMinutes ?? 0));
    response.innerHTML = appMarkup`<h3 class="sd-title">Så svarar kroppen</h3>
      <p class="ts-response-copy">HRV och vilopuls jämförs med de 28 dagarna före varje vecka. Sömn, stress och sjukdom påverkar också.</p>
      <p class="ts-chart-label">HRV mot din baslinje (%)</p>
      <p class="ts-chart-label ts-time-label">Loggad träningstid</p>
      <div class="ts-weeks" role="group" aria-label="Välj vecka">
        ${weeks.map(week => {
          const hrv = week.hrvChange;
          const minutes = week.trainingMinutes;
          return appMarkup`<button type="button" class="ts-week" aria-pressed="false"
              aria-label="${esc(shortDate(week.start) + ' – ' + shortDate(week.end))}">
              <span class="ts-week-hrv" aria-hidden="true">${hrv == null ? '<i class="ts-missing">–</i>' :
                `<i class="ts-hrv-bar" data-below="${hrv < 0}" style="height:${47 * Math.abs(hrv) / hrvRange}%"></i>`}</span>
              <span class="ts-week-time" aria-hidden="true">${minutes == null ? '<i class="ts-missing">–</i>' :
                `<i class="ts-time-bar" style="height:${Math.max(3, 100 * minutes / maxMinutes)}%"></i>`}</span>
              <span class="ts-week-date" aria-hidden="true">${esc(shortDate(week.end))}</span>
            </button>`;
        }).join('')}
      </div>
      <div class="ts-week-reading" aria-live="polite"></div>`;

    const buttons = [...response.querySelectorAll('.ts-week')];
    const reading = response.querySelector('.ts-week-reading');
    function showWeek(index) {
      const week = weeks[index];
      selectedWeek = week.end;
      buttons.forEach((button, i) => button.setAttribute('aria-pressed', String(i === index)));
      const hrv = week.hrvChange == null ? missing : percent.format(week.hrvChange / 100);
      const pulse = week.restingHrChange == null ? missing : `${signed.format(week.restingHrChange)} ${appText('slag/min')}`;
      reading.innerHTML = appMarkup`<p>${esc(shortDate(week.start))} – ${esc(shortDate(week.end))}</p>
        <dl>
          <div><dt>HRV</dt><dd>${esc(hrv)}</dd></div>
          <div><dt>Vilopuls</dt><dd>${esc(pulse)}</dd></div>
          <div><dt>Träningstid</dt><dd>${esc(durationLabel(week.trainingMinutes))}</dd></div>
        </dl>`;
    }
    const selected = weeks.findIndex(week => week.end === selectedWeek);
    showWeek(selected === -1 ? weeks.length - 1 : selected);
    buttons.forEach((button, i) => button.addEventListener('click', () => showWeek(i)));
  }

  let pending;
  function load() {
    if (pending) return pending;
    retry.disabled = true;
    pending = fetch('/api/training-status').then(async response => {
      if (!response.ok) throw new Error('training status');
      const data = await response.json();
      if (!Array.isArray(data.signals)) throw new Error('training status payload');
      card.dataset.state = data.state;
      label.textContent = data.label;
      description.textContent = data.description;
      signals.replaceChildren(...data.signals.map(signal => {
        const row = document.createElement('div');
        const name = document.createElement('dt');
        const value = document.createElement('dd');
        name.textContent = signal.label;
        value.textContent = signal.change === null ? appText('Saknas') : percent.format(signal.change / 100);
        row.append(name, value);
        return row;
      }));
      periods.hidden = false;
      retry.hidden = true;
      renderResponse(data.responseWeeks);
      announce(data);
    }).catch(() => {
      announce(null);
      delete card.dataset.state;
      label.textContent = appText('Tillfälligt otillgänglig');
      description.textContent = appText('Träningsstatusen kunde inte hämtas.');
      signals.replaceChildren();
      periods.hidden = true;
      retry.hidden = false;
      renderResponse(null, true);
    }).finally(() => {
      retry.disabled = false;
      pending = null;
    });
    return pending;
  }

  window.loadTrainingStatus = load;
  retry.addEventListener('click', load);
  authReady.then(load);
})();
