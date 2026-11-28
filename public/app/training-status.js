(() => {
  const card = document.createElement('details');
  card.id = 'training-status-card';
  card.className = 'training-status';
  card.innerHTML = `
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
  // På startsidan visar rutan Status läget, och kortet med signalerna ligger
  // dolt under de fyra rutorna tills man trycker på rutan (start.js).
  const tiles = document.getElementById('st-tiles');
  const subnav = document.querySelector('#page-home > .subnav');
  if (tiles) {
    card.hidden = true;
    card.open = true;
    card.classList.add('training-status-sheet');
    tiles.after(card);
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
  const percent = new Intl.NumberFormat('sv-SE', {
    style: 'percent', maximumFractionDigits: 1, signDisplay: 'exceptZero',
  });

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
        value.textContent = signal.change === null ? 'Saknas' : percent.format(signal.change / 100);
        row.append(name, value);
        return row;
      }));
      periods.hidden = false;
      retry.hidden = true;
      announce(data);
    }).catch(() => {
      announce(null);
      delete card.dataset.state;
      label.textContent = 'Tillfälligt otillgänglig';
      description.textContent = 'Träningsstatusen kunde inte hämtas.';
      signals.replaceChildren();
      periods.hidden = true;
      retry.hidden = false;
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
