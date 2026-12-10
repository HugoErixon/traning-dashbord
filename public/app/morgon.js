// Morgonvyn delar incheckning och träningsbesked med den adaptiva planen.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));
  const dayKey = () => localDateKey(new Date());
  const shownKey = () => `trainyze:morning-shown:${currentUsername}`;
  const page = $('page-morning');
  let shownDay;
  let day;
  let health;
  let today;
  let sessions;
  let areas = [];
  let checkin = {};
  let step = 'loading';
  let saving = false;
  let loadFailed = false;
  let opening = false;
  let loading = null;
  let completedDay = null;
  let dailyRequest = null;
  let openingDaily = null;

  const QUESTIONS = {
    energy: ['Hur är energin?', [[2, 'Slut'], [4, 'Låg'], [6, 'Okej'], [8, 'Bra'], [10, 'Topp']]],
    soreness: ['Träningsvärk eller stelhet', [[0, 'Ingen'], [3, 'Lite'], [6, 'Märkbar'], [9, 'Mycket']]],
    stress: ['Hur mycket stress känner du?', [[2, 'Låg'], [5, 'Normal'], [8, 'Hög']]],
    pain: ['Smärta eller skada', [[0, 'Ingen'], [3, 'Lätt'], [6, 'Tydlig'], [8, 'Stark']]],
    illness: ['Sjuk?', [[false, 'Nej'], [true, 'Ja']]],
    available_minutes: ['Tid för träning i dag', [[null, 'Planerat'], [30, '30 min'], [45, '45 min'], [60, '60 min'], [90, '90 min']]],
  };

  async function getJson(url, options = {}) {
    const response = await fetch(url, { cache: 'no-store', ...options });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.code === 'dev_readonly' ? appText('Betan är skrivskyddad i den här simulatorn.') :
        appText('Incheckningen kunde inte sparas. Försök igen.'));
    }
    return response.json();
  }

  function placeEntry(date) {
    const complete = completedDay === date;
    const slot = $(complete ? 'mo-entry-health' : 'mo-entry-home');
    const card = $('mo-entry-card');
    if (card.parentElement === slot) return;
    card.querySelector('.mo-entry-icon').textContent = complete ? '✓' : '☀';
    $('mo-entry-detail').textContent = appText(complete ? 'Dagens svar sparade' : 'Hur känns kroppen idag?');
    $('mo-entry-status').textContent = '';
    slot.append(card);
  }

  function loadDaily(date) {
    if (dailyRequest?.date === date) return dailyRequest.promise;
    const promise = getJson('/api/today').then(payload => {
      if (payload?.date !== date) return null;
      if (date === dayKey() && Object.keys(payload.checkin || {}).length) {
        completedDay = date;
        placeEntry(date);
      }
      return payload;
    }).finally(() => {
      if (dailyRequest?.promise === promise) dailyRequest = null;
    });
    dailyRequest = { date, promise };
    return promise;
  }

  function syncedSleep(data, date) {
    const sleep = data?.sleep;
    const sourceDate = sleep?.sourceDate || data?.sourceDate || data?.date;
    return !data?.fallback && !sleep?.fallback && sourceDate === date && Number(sleep?.totalSec) > 0;
  }

  function renderHeader() {
    const now = new Date();
    const date = $('mo-date');
    date.dateTime = day;
    date.textContent = now.toLocaleDateString(appLocale, { weekday: 'long', day: 'numeric', month: 'long' });
    $('mo-greeting').textContent = appText(now.getHours() < 12 ? 'God morgon' : 'Din dag');
    const synced = syncedSleep(health, day);
    page.querySelector('.mo-hero').classList.toggle('is-synced', synced);
    if (!synced) {
      $('mo-sleep').textContent = appText('Väntar på nattens sömn');
      return;
    }
    const minutes = Math.round(health.sleep.totalSec / 60);
    $('mo-sleep').textContent = appText`${Math.floor(minutes / 60)} h ${minutes % 60} min sömn i natt`;
  }

  function renderPlan() {
    const root = $('mo-plan-body');
    if (!today && sessions == null) {
      root.textContent = appText(loadFailed ? 'Dagens plan kunde inte hämtas.' : 'Laddar…');
      return;
    }
    const plan = sessions ?? (today?.session ? [today.session] : []);
    root.innerHTML = plan.length ? plan.map(session => {
      const meta = [
        session.km > 0 ? `${Number(session.km).toLocaleString(appLocale)} km` : '',
        session.estimated_minutes ? `≈ ${session.estimated_minutes} min` : '',
      ].filter(Boolean).join(' · ');
      return `<div class="mo-session"><strong>${esc(session.displayTitle || session.title || appText('Dagens pass'))}</strong>${meta ? `<small>${esc(meta)}</small>` : ''}</div>`;
    }).join('') : appMarkup('<strong class="mo-rest">Ingen träning planerad</strong>');
    if (step === 'done' && today?.headline && plan.length) {
      root.insertAdjacentHTML('beforeend', `<p class="mo-verdict">${esc(today.headline)}</p>`);
    }
  }

  function question(key) {
    const [label, options] = QUESTIONS[key];
    return `<fieldset class="mo-question"><legend>${esc(appText(label))}</legend>
      <div class="mo-options">${options.map(([value, name]) =>
        `<label class="mo-option"><input type="radio" name="${key}" value="${JSON.stringify(value)}"${(checkin[key] === value || (value === null && checkin[key] == null)) ? ' checked' : ''}>
          <span>${esc(appText(name))}</span></label>`
      ).join('')}</div></fieldset>`;
  }

  function details() {
    const areaOptions = areas.map(area => {
      const value = area.sourceLabel || area.label;
      return `<option value="${esc(value)}"${value === checkin.pain_area ? ' selected' : ''}>${esc(area.label)}</option>`;
    }).join('');
    const painField = areas.length
      ? appMarkup`<select name="pain_area"><option value="">Välj område</option>${areaOptions}</select>`
      : `<input name="pain_area" maxlength="100" value="${esc(checkin.pain_area)}">`;
    return appMarkup`<details class="mo-details">
      <summary>Smärta, sjukdom eller anteckning</summary>
      ${question('pain')}
      <label class="mo-field" id="mo-pain-area"${checkin.pain > 0 ? '' : ' hidden'}>Var känns det?${painField}</label>
      ${question('illness')}
      <label class="mo-field" id="mo-symptoms"${checkin.illness ? '' : ' hidden'}>Symtom
        <input name="illness_symptoms" maxlength="300" value="${esc(checkin.illness_symptoms)}">
      </label>
      ${question('available_minutes')}
      <label class="mo-field">Anteckning<textarea name="note" rows="2" maxlength="1000">${esc(checkin.note)}</textarea></label>
    </details>`;
  }

  function renderStep(focus = false) {
    $('mo-progress').hidden = !['body', 'mind'].includes(step);
    $('mo-progress').dataset.step = step;
    $('mo-status').textContent = '';
    const root = $('mo-step');
    root.dataset.stage = step;
    if (step === 'loading') {
      root.innerHTML = appMarkup('<h3 id="mo-step-title">Morgoncheckning</h3><p>Laddar…</p>');
    } else if (step === 'error') {
      root.innerHTML = appMarkup`<h3 id="mo-step-title" tabindex="-1">Incheckningen kunde inte hämtas.</h3>
        <button class="mo-primary" type="button" data-mo="retry">Försök igen</button>`;
    } else if (step === 'body') {
      root.innerHTML = appMarkup`<h3 id="mo-step-title" tabindex="-1">Hur känns kroppen?</h3>
        ${question('energy')}${question('soreness')}
        <div class="mo-actions"><button class="mo-primary" type="button" data-mo="next">Fortsätt <span aria-hidden="true">→</span></button></div>`;
    } else if (step === 'mind') {
      root.innerHTML = appMarkup`<h3 id="mo-step-title" tabindex="-1">Hur mår du idag?</h3>
        ${question('stress')}${details()}
        <div class="mo-actions">
          <button class="mo-secondary" type="button" data-mo="back">Tillbaka</button>
          <button class="mo-primary" type="button" data-mo="save">Spara incheckningen</button>
        </div>`;
    } else if (window.morningVerdict && today?.action) {
      // Beskedet efter incheckningen: träna som vanligt eller inte (morgon-besked.js).
      root.innerHTML = window.morningVerdict.html(today);
      window.morningVerdict.bind(root, today, refreshPlan);
    } else {
      root.innerHTML = appMarkup`<div class="mo-check" aria-hidden="true">✓</div>
        <h3 id="mo-step-title" tabindex="-1">Du har checkat in</h3>
        <p>Dina svar är sparade för idag.</p>
        <button class="mo-secondary" type="button" data-mo="edit">Ändra mina svar</button>`;
    }
    if (focus) $('mo-step-title').focus({ preventScroll: true });
  }

  // Efter en flytt från beskedet: dagens pass i kortet ovanför ska stämma.
  async function refreshPlan() {
    const { week, dow } = getISOWeekInfo();
    try {
      const plan = await getJson('/api/plan');
      sessions = plan?.sessions?.filter(s => s.week === week && s.dow === dow &&
        s.status === 'planned' && s.type !== 'rest') ?? sessions;
    } catch { /* kortet behåller det det visade */ }
    renderPlan();
  }

  const weatherButton = $('mo-weather-enable');
  const weatherStatus = $('mo-weather-status');
  const hero = page.querySelector('.mo-hero');
  let weatherLoading = false;
  let weatherLoadedAt = 0;
  let locationAllowed = false;

  function weatherScene({ weather_code: code, is_day: daylight }) {
    if (code === 0 || code === 1) return daylight === 0 ? ['night', 'Klart'] : ['sun', 'Soligt'];
    if (code === 2) return daylight === 0 ? ['cloud', 'Växlande molnighet'] : ['partly', 'Växlande molnighet'];
    if (code === 3) return ['cloud', 'Mulet'];
    if (code === 45 || code === 48) return ['fog', 'Dimma'];
    if ((code >= 71 && code <= 77) || code === 85 || code === 86) return ['snow', 'Snö'];
    if (code >= 95 && code <= 99) return ['rain', 'Åska'];
    if ((code >= 51 && code <= 67) || (code >= 80 && code <= 82)) return ['rain', 'Regn'];
    return null;
  }

  async function loadWeather(requestLocation = false) {
    if (weatherLoading || Date.now() - weatherLoadedAt < 10 * 60_000 || !navigator.geolocation) return;
    weatherLoading = true;
    try {
      if (!requestLocation && !locationAllowed) {
        const permission = await navigator.permissions?.query({ name: 'geolocation' }).catch(() => null);
        if (permission?.state !== 'granted') return;
      }
      weatherButton.disabled = true;
      weatherStatus.textContent = appText('Hämtar väder…');
      const position = await new Promise((resolve, reject) => {
        navigator.geolocation.getCurrentPosition(resolve, reject, { timeout: 6000, maximumAge: 5 * 60_000 });
      });
      locationAllowed = true;
      const params = new URLSearchParams({
        latitude: position.coords.latitude.toFixed(2),
        longitude: position.coords.longitude.toFixed(2),
        current: 'weather_code,is_day,temperature_2m',
        forecast_days: '1',
      });
      const response = await fetch(`https://api.open-meteo.com/v1/forecast?${params}`, {
        cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(6000),
      });
      if (!response.ok) throw new Error();
      const { current } = await response.json();
      const scene = current && weatherScene(current);
      if (!scene) throw new Error();
      const [style, label] = scene;
      hero.dataset.weather = style;
      const temp = current.temperature_2m;
      weatherStatus.textContent = Number.isFinite(temp) ?
        `${appText(label)} · ${Math.round(temp).toLocaleString(appLocale)} °C` : appText(label);
      weatherButton.hidden = true;
      weatherLoadedAt = Date.now();
    } catch (error) {
      delete hero.dataset.weather;
      weatherButton.hidden = false;
      weatherStatus.textContent = appText([1, 2, 3].includes(error.code) ?
        'Platsen kunde inte hämtas.' : 'Vädret kunde inte hämtas.');
    } finally {
      weatherButton.disabled = false;
      weatherLoading = false;
    }
  }

  weatherButton.hidden = !navigator.geolocation;
  weatherButton.addEventListener('click', () => loadWeather(true));

  function loadMorning() {
    loadWeather();
    const date = dayKey();
    if (loading) return loading;
    if (day === date && !loadFailed && step !== 'loading') {
      renderHeader();
      return;
    }
    if (day !== date) {
      day = date;
      today = null;
      sessions = null;
      areas = [];
      checkin = {};
    }
    const layout = page.querySelector('.mo-layout');
    layout.classList.add('is-loading');
    step = 'loading';
    loadFailed = false;
    renderHeader();
    renderPlan();
    renderStep();
    const { week, dow } = getISOWeekInfo();
    loading = Promise.allSettled([
      openingDaily ?? loadDaily(date), fetch('/api/plan').then(res => res.ok ? res.json() : null),
      syncedSleep(health, date) ? health : getJson('/api/health'), getJson('/api/niggles'),
    ]).then(([daily, plan, sleep, niggles]) => {
      if (sleep.value) health = sleep.value;
      today = daily.value || null;
      sessions = plan.value?.sessions?.filter(s => s.week === week && s.dow === dow &&
        s.status === 'planned' && s.type !== 'rest') ?? null;
      areas = niggles.value?.areas || [];
      checkin = { ...today?.checkin };
      loadFailed = !today;
      step = loadFailed ? 'error' : Object.keys(checkin).length ? 'done' : 'body';
      renderHeader();
      renderPlan();
      renderStep();
    }).finally(() => {
      layout.classList.remove('is-loading');
      loading = null;
    });
    return loading;
  }

  async function save(button) {
    if (saving || day !== dayKey()) {
      if (!saving) loadMorning();
      return;
    }
    if (!['energy', 'soreness', 'stress', 'pain', 'illness', 'available_minutes', 'note'].some(key =>
      checkin[key] != null && checkin[key] !== '')) {
      $('mo-status').textContent = appText('Välj minst ett svar för att spara.');
      return;
    }
    saving = true;
    const controls = [...page.querySelectorAll('#mo-step input, #mo-step select, #mo-step textarea, #mo-step button')];
    controls.forEach(control => { control.disabled = true; });
    $('mo-status').textContent = appText('Sparar…');
    try {
      const payload = {
        ...checkin,
        pain_area: checkin.pain > 0 ? checkin.pain_area || '' : '',
        illness_symptoms: checkin.illness ? checkin.illness_symptoms || '' : '',
      };
      const result = await getJson('/api/adaptive-plan/checkin', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
      });
      if (result.ok !== true) throw new Error(appText('Incheckningen kunde inte sparas. Försök igen.'));
      checkin = result.checkin || payload;
      completedDay = day;
      placeEntry(dayKey());
      const area = areas.find(item => (item.sourceLabel || item.label) === payload.pain_area);
      let niggleFailed = false;
      if (payload.pain > 0 && area) {
        try {
          await getJson('/api/niggles', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ area: area.key, severity: payload.pain, note: appText('Från morgonincheckningen') }),
          });
        } catch {
          niggleFailed = true;
        }
      }
      if (result.decision) today = { ...today, ...result.decision };
      step = 'done';
      renderPlan();
      renderStep(page.classList.contains('active'));
      if (niggleFailed) $('mo-status').textContent = appText('Incheckningen sparades. Känningen kunde inte loggas.');
    } catch (error) {
      $('mo-status').textContent = error instanceof TypeError ?
        appText('Incheckningen kunde inte sparas. Försök igen.') : error.message;
      controls.forEach(control => { control.disabled = false; });
      if (page.classList.contains('active')) button.focus({ preventScroll: true });
    } finally {
      saving = false;
    }
  }

  page.addEventListener('click', event => {
    const button = event.target.closest('[data-mo]');
    if (!button) return;
    switch (button.dataset.mo) {
      case 'next': step = 'mind'; break;
      case 'back':
      case 'edit': step = 'body'; break;
      case 'retry': loadMorning(); return;
      case 'save': save(button); return;
      default: return;
    }
    renderStep(true);
  });

  page.addEventListener('input', ({ target }) => {
    if (!target.name) return;
    checkin[target.name] = target.type === 'radio' ? JSON.parse(target.value) : target.value;
    if (target.name === 'pain') $('mo-pain-area').hidden = !(checkin.pain > 0);
    if (target.name === 'illness') $('mo-symptoms').hidden = !checkin.illness;
  });

  function alreadyShown(date) {
    try { return shownDay === date || localStorage.getItem(shownKey()) === date; }
    catch { return shownDay === date; }
  }

  function markShown(date) {
    shownDay = date;
    try { localStorage.setItem(shownKey(), date); } catch { /* private browsing */ }
  }

  function canOpen(date, explicit) {
    if (sessionExpired || document.hidden || !currentUsername || date !== dayKey()) return false;
    if (explicit) return true;
    return completedDay !== date && !alreadyShown(date) && $('page-home').classList.contains('active') &&
      !document.querySelector('dialog[open], #goal-modal, .activity-overlay.is-open');
  }

  function onOpen(explicit = false) {
    const date = dayKey();
    placeEntry(date);
    const daily = authReady.then(() => loadDaily(date)).catch(() => null);
    openAfterSync(explicit, null, daily);
  }

  async function openAfterSync(explicit = false, status = null, daily = null) {
    const date = dayKey();
    if (opening || !canOpen(date, explicit)) return;
    opening = true;
    try {
      const fresh = await getJson('/api/health');
      if (!syncedSleep(fresh, date)) {
        if (status) status.textContent = appText('Väntar på nattens sömn');
        return;
      }
      const dailyPayload = daily ? await daily : null;
      if (!canOpen(date, explicit)) return;
      if (status) status.textContent = '';
      openingDaily = dailyPayload;
      health = fresh;
      markShown(date);
      goto('morning');
      $('mo-greeting').focus({ preventScroll: true });
    } catch {
      if (status) status.textContent = appText('Sömndata kunde inte hämtas. Försök igen.');
      // Nästa öppning gör ett nytt försök. Ett fel får aldrig täcka Start.
    } finally {
      openingDaily = null;
      opening = false;
    }
  }

  function isMorningLink(href) {
    return new URL(href, location.origin).searchParams.get('vy') === 'morgon';
  }

  navigator.serviceWorker?.addEventListener('message', event => {
    if (event.data?.type !== 'open-url') return;
    if (isMorningLink(event.data.url)) authReady.then(() => openAfterSync(true));
    else location.href = event.data.url;
  });

  $('mo-entry').addEventListener('click', () => openAfterSync(true, $('mo-entry-status')));
  window.loadMorning = loadMorning;
  authReady.then(() => {
    const url = new URL(location.href);
    const explicit = isMorningLink(url.href);
    if (explicit) {
      url.searchParams.delete('vy');
      history.replaceState(null, '', url);
    }
    onOpen(explicit);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) onOpen(); });
    window.addEventListener('pageshow', event => { if (event.persisted) onOpen(); });
  });
})();
