(() => {
  const score = document.getElementById('st-endurance-score');
  const level = document.getElementById('st-endurance-level');
  const change = document.getElementById('st-endurance-change');
  const number = new Intl.NumberFormat(appLocale);
  const signedNumber = new Intl.NumberFormat(appLocale, { signDisplay: 'exceptZero' });

  function render(data) {
    const available = data?.available === true && Number.isFinite(data.score);
    const hasChange = available && Number.isFinite(data.change28);
    score.hidden = !available;
    score.textContent = available ? number.format(data.score) : '';
    let status = appText('Tillfälligt otillgänglig');
    if (available) status = appText(data.levelLabel || '');
    else if (data?.available === false) status = appText('För lite data');
    level.textContent = status;
    change.hidden = !hasChange;
    change.textContent = hasChange ? `${signedNumber.format(data.change28)} · ${appText('4 v')}` : '';
  }

  let pending;
  window.loadStartEndurance = () => {
    if (pending) return pending;
    pending = fetch('/api/endurance-score').then(async response => {
      if (!response.ok) throw new Error('endurance score');
      render(await response.json());
    }).catch(() => render(null)).finally(() => { pending = null; });
    return pending;
  };
})();
