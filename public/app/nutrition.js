/* Kostloggens lokala förhandsvisning. Aktiveras av tools/dev_shell.py på loopback. */
(() => {
  const root = document.getElementById('nutrition-log');
  if (!root || !document.querySelector('meta[name="trainyze-nutrition-preview"]')) return;

  root.closest('.page').querySelector('.sd-head p').textContent = appText('Logga måltider och följ dagens intag.');

  const dayMeals = {
    breakfast: appText('Frukost'), lunch: appText('Lunch'),
    dinner: appText('Middag'), snack: appText('Mellanmål'),
  };
  const labels = {
    kcal: 'kcal', protein: appText('Protein'), carbs: appText('Kolhydrater'), fat: appText('Fett'),
  };
  const nutrients = Object.keys(labels);
  // Typvärden per 100 g för prototypens snabbval. Gram justeras alltid av användaren.
  const foods = [
    ['Havregryn', 370, 13, 60, 7, 45],
    ['Banan', 89, 1.1, 23, .3, 120],
    ['Äpple', 52, .3, 14, .2, 150],
    ['Blåbär', 57, .7, 14, .3, 75],
    ['Ägg', 143, 13, .7, 10, 55],
    ['Naturell kvarg', 65, 11, 4, .2, 150],
    ['Grekisk yoghurt', 97, 9, 4, 5, 150],
    ['Mellanmjölk', 47, 3.5, 4.8, 1.5, 200],
    ['Fullkornsbröd', 247, 12, 41, 4, 45],
    ['Jordnötssmör', 588, 25, 20, 50, 20],
    ['Kycklingfilé, tillagad', 165, 31, 0, 3.6, 150],
    ['Lax, tillagad', 208, 22, 0, 13, 140],
    ['Ris, kokt', 130, 2.7, 28, .3, 160],
    ['Pasta, kokt', 158, 5.8, 31, .9, 175],
    ['Potatis, kokt', 87, 2, 20, .1, 180],
    ['Broccoli', 34, 2.8, 6.6, .4, 90],
    ['Olivolja', 884, 0, 0, 100, 10],
    ['Pizza', 265, 11, 33, 10, 250, 'pizza'],
    ['Pannkakor', 227, 6, 28, 10, 180, 'pancakes'],
    ['Våfflor', 291, 8, 33, 14, 120, 'waffles'],
    ['Caesarsallad', 153, 7, 10, 9, 250, 'caesar_salad'],
    ['Hamburgare', 250, 13, 25, 11, 190, 'hamburger'],
    ['Pommes frites', 312, 3.4, 41, 15, 125, 'french_fries'],
    ['Spaghetti med köttbullar', 164, 8, 20, 6, 300, 'spaghetti_and_meatballs'],
    ['Spaghetti carbonara', 194, 9, 22, 8, 280, 'spaghetti_carbonara'],
    ['Sushi', 145, 6, 26, 2, 200, 'sushi'],
    ['Lasagne', 157, 8, 15, 7, 250, 'lasagna'],
    ['Äppelpaj', 237, 2, 34, 11, 120, 'apple_pie'],
    ['Omelett', 154, 11, 1, 12, 145, 'omelette'],
  ].map(([label, kcal, protein, carbs, fat, grams, dish]) =>
    ({ name: appText(label), original: label, kcal, protein, carbs, fat, grams, dish, source: 'catalog' }));

  const esc = value => escapeHtml(String(value ?? ''));
  const rounded = value => value == null ? '–' : Math.round(value).toLocaleString(appLocale);
  const known = Number.isFinite;
  const amount = (line, key) => known(line.food[key]) ? line.food[key] * line.grams / 100 : null;
  const unique = () => crypto.randomUUID();

  const icons = {
    add: '<path d="M12 5v14M5 12h14"/>',
    scan: '<path d="M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m8 0h3a2 2 0 0 0 2-2v-3M8 8v8m4-8v8m4-8v8"/>',
    photo: '<path d="M4 6h4l2-3h4l2 3h4a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="3.5"/>',
    saved: '<path d="M6 4h12v17l-6-4-6 4Z"/>',
  };
  const icon = key => `<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[key]}</svg>`;

  let date, key, storage, targetMeal, currentItem, currentView, activeRequest, previewUrl;
  let choices = [];
  let note = '';
  const dialog = document.createElement('dialog');
  dialog.className = 'nt-dialog';
  dialog.setAttribute('aria-labelledby', 'nt-dialog-title');
  document.body.append(dialog);

  function read() {
    try {
      return JSON.parse(localStorage.getItem(key)) || { days: {}, favorites: [] };
    } catch {
      return { days: {}, favorites: [] };
    }
  }

  function commit(change) {
    const next = read();
    change(next);
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {
      message(appText('Kunde inte spara matloggen på den här enheten.'));
      return;
    }
    storage = next;
    dialog.close();
    render();
  }

  function render() {
    const lines = storage.days[date] || [];
    const totals = Object.fromEntries(nutrients.map(k => {
      const values = lines.map(line => amount(line, k)).filter(known);
      return [k, values.length || !lines.length ? values.reduce((a, b) => a + b, 0) : null];
    }));
    const incomplete = nutrients.some(k => totals[k] != null && lines.some(row => amount(row, k) == null));
    const actions = [
      ['add', appText('Lägg till')], ['scan', appText('Streckkod')],
      ['photo', appText('Matfoto')], ['saved', appText('Sparade')],
    ];
    root.innerHTML = appMarkup`<section class="nt-intake" aria-labelledby="nt-title">
      <div class="nt-summary-head"><h3 id="nt-title">Matlogg</h3><span>På den här enheten</span></div>
      <div class="nt-energy"><strong>${rounded(totals.kcal)}</strong><span>kcal loggat</span></div>
      <dl class="nt-macros">${nutrients.slice(1).map(k => `<div data-nutrient="${k}"><dt>${esc(labels[k])}</dt>
        <dd>${rounded(totals[k])}${totals[k] == null ? '' : ' g'}</dd></div>`).join('')}</dl>
      ${incomplete ? appMarkup('<p class="nt-muted">Vissa näringsvärden saknas.</p>') : ''}
    </section>
    <div class="nt-actions">${actions.map(([action, label]) => `<button type="button" class="nt-shortcut" data-n-open="${action}">
      <span>${icon(action)}</span>${esc(label)}</button>`).join('')}</div>
    <div class="nt-meals">${Object.entries(dayMeals).map(([meal, label]) => renderMeal(meal, label, lines)).join('')}</div>`;
  }

  function renderMeal(meal, label, lines) {
    const entries = lines.filter(line => line.meal === meal);
    const cals = entries.map(line => amount(line, 'kcal')).filter(known);
    return appMarkup`<section class="nt-meal">
      <header><h4>${esc(label)}</h4><span>${cals.length ? rounded(cals.reduce((a, b) => a + b, 0)) + ' kcal' : ''}</span>
        <button type="button" class="nt-circle" data-n-open="add" data-meal="${meal}"
          aria-label="${esc(appText`Lägg till i ${label}`)}">${icon('add')}</button></header>
      ${entries.map(line => `<button type="button" class="nt-line" data-n-edit="${esc(line.id)}">
        <span><b>${esc(line.food.name)}</b><small>${rounded(line.grams)} g</small></span>
        <span>${rounded(amount(line, 'kcal'))} kcal ›</span></button>`).join('')}
      ${entries.length ? appMarkup`<button class="nt-text-btn" type="button" data-n-save="${meal}">${icon('saved')} Spara måltid</button>` : ''}
    </section>`;
  }

  function stopUpload() {
    activeRequest?.abort();
    activeRequest = null;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
  }
  dialog.addEventListener('close', () => {
    if (!dialog.open) stopUpload();
  });

  function message(text) {
    const status = dialog.querySelector('.nt-message');
    if (status) status.textContent = text;
  }

  function selectMeal(selected) {
    return Object.entries(dayMeals).map(([id, label]) =>
      `<option value="${id}"${selected === id ? ' selected' : ''}>${esc(label)}</option>`).join('');
  }

  function bestMeal() {
    const hour = new Date().getHours();
    if (hour < 10) return 'breakfast';
    if (hour < 14) return 'lunch';
    if (hour < 17 || hour >= 21) return 'snack';
    return 'dinner';
  }

  function open(view, meal = bestMeal()) {
    stopUpload();
    targetMeal = meal;
    note = '';
    currentItem = null;
    paint(view);
    if (!dialog.open) dialog.showModal();
  }

  function paint(view, body, title) {
    currentView = view;
    const tabs = {
      add: appText('Lägg till mat'), scan: appText('Streckkod'),
      photo: appText('Matfoto'), saved: appText('Sparade måltider'),
    };
    dialog.innerHTML = appMarkup`<div class="nt-dialog-head"><h3 id="nt-dialog-title">${esc(title || tabs[view])}</h3>
      <button type="button" class="nt-circle" data-n-close aria-label="Stäng">×</button></div>
      ${body ?? `<div class="nt-tabs" aria-label="${esc(appText('Sätt att lägga till mat'))}">
        ${Object.entries(tabs).map(([id, label]) => `<button type="button" data-n-tab="${id}"
          aria-pressed="${id === view}">${esc(id === 'add' ? appText('Sök') : id === 'saved' ? appText('Sparade') : label)}</button>`).join('')}
      </div>${{ add: lookupView, scan: scanView, photo: photoView, saved: favoritesView }[view]()}`}
      <p class="nt-message" role="status"></p>`;
    if (view === 'add') search('');
  }

  function lookupView() {
    return appMarkup`<label class="nt-field">Sök i snabbvalen
      <input type="search" class="nt-search" placeholder="Till exempel havregryn" autocomplete="off"></label>
      <div class="nt-results" data-n-results></div>
      <button class="nt-secondary" type="button" data-n-manual>Lägg till egen mat</button>`;
  }

  function search(query) {
    const recent = Object.values(storage.days).flat().slice().reverse().map(line => ({ ...line.food, grams: line.grams }));
    const all = [...new Map([...recent, ...foods].reverse().map(food => [food.name.toLocaleLowerCase(appLocale), food])).values()].reverse();
    const q = query.trim().toLocaleLowerCase(appLocale);
    choices = all.filter(food => !q || [food.name, food.original].some(
      value => value?.toLocaleLowerCase(appLocale).includes(q))).slice(0, 10);
    dialog.querySelector('[data-n-results]').innerHTML = choices.length ? resultRows(choices)
      : appMarkup('<p class="nt-muted">Inga snabbval matchar. Lägg till maten själv.</p>');
  }

  function resultRows(results) {
    return results.map((food, i) => appMarkup`<button type="button" class="nt-line" data-n-choice="${i}">
      <span><b>${esc(food.name)}</b>${food.brand ? `<small>${esc(food.brand)}</small>` : ''}</span>
      <span>${food.kcal == null ? '›' : appText`${rounded(food.kcal)} kcal / 100 g`}</span></button>`).join('');
  }

  function scanView() {
    return appMarkup`<label class="nt-upload">${icon('scan')} <strong>Ta eller välj bild på streckkod</strong>
      <input type="file" accept="image/*" capture="environment" data-n-file="scan"></label>
      <form class="nt-code" data-n-form="code">
        <label class="nt-field">Streckkodsnummer<input name="code" type="text" inputmode="numeric" pattern="[0-9]{8}|[0-9]{12,14}" required placeholder="3017620422003"></label>
        <button class="nt-primary" type="submit">Sök produkt</button>
      </form>
      <p class="nt-muted">Produktdata från <a href="https://world.openfoodfacts.org/" target="_blank" rel="noopener noreferrer">Open Food Facts</a>.</p>
      <div class="nt-results" data-n-results></div>`;
  }

  function photoView() {
    return appMarkup`<label class="nt-upload">${icon('photo')} <strong>Ta eller välj matfoto</strong>
      <input type="file" accept="image/*" capture="environment" data-n-file="photo"></label>
      <p class="nt-muted">Du får förslag på maträtt. Bekräfta rätt mat och mängd själv. Fotot analyseras på datorn.</p>
      <div data-n-preview></div><div class="nt-results" data-n-results></div>
      <button class="nt-secondary" type="button" data-n-manual>Lägg till egen mat</button>`;
  }

  function favoritesView() {
    if (!storage.favorites.length) return appMarkup`<p class="nt-muted">Här hamnar måltider du sparar från matloggen.</p>`;
    return appMarkup`<label class="nt-field">Lägg till i måltid<select data-n-meal>${selectMeal(targetMeal)}</select></label>
      <div class="nt-favorites">${storage.favorites.map(favorite => appMarkup`<div class="nt-favorite">
        <button type="button" class="nt-line" data-n-repeat="${esc(favorite.id)}">
          <span><b>${esc(favorite.name)}</b><small>${esc(favorite.items.map(line => line.food.name).join(' · '))}</small></span><span>+</span>
        </button>
        <button type="button" class="nt-circle" data-n-remove-favorite="${esc(favorite.id)}" aria-label="Ta bort sparad måltid">×</button>
      </div>`).join('')}</div>`;
  }

  function editFood(food, existing = null) {
    stopUpload();
    currentItem = { food, existing };
    const manual = !food.name || !known(food.kcal);
    const portion = existing?.grams ?? food.grams ?? 100;
    const source = food.source === 'photo' ? appText('Fotoförslag · justera mat och portion före loggning.')
      : food.source === 'catalog' ? appText('Uppskattade värden per 100 g.') : food.source === 'barcode'
        ? appText('Produktdata från Open Food Facts.') : '';
    paint('portion', appMarkup`<form data-n-form="portion">
      ${source ? `<p class="nt-muted">${esc(source)}</p>` : ''}
      <label class="nt-field">Livsmedel<input name="name" value="${esc(food.name)}" maxlength="120" required></label>
      <div class="nt-fields">
        <label class="nt-field">Måltid<select name="meal">${selectMeal(existing?.meal || targetMeal)}</select></label>
        <label class="nt-field">Mängd (g)<input name="grams" type="number" inputmode="decimal" min="1" max="5000" step="any" value="${portion}" required></label>
      </div>
      <details class="nt-details" ${manual ? 'open' : ''}><summary>Näringsvärden per 100 g</summary>
        <div class="nt-fields">${nutrients.map(k => `<label class="nt-field">${esc(labels[k])}${k === 'kcal' ? '' : ' (g)'}
          <input name="${k}" type="number" inputmode="decimal" min="0" max="${k === 'kcal' ? 1000 : 100}" step="any"
            value="${known(food[k]) ? food[k] : ''}"></label>`).join('')}</div>
      </details>
      <div class="nt-portion-total"><span>För den här portionen</span><strong data-n-portion-total></strong></div>
      <button type="submit" class="nt-primary">${existing ? appText('Spara ändringar') : appText('Lägg till i matloggen')}</button>
      ${existing ? appMarkup('<button type="button" class="nt-text-btn nt-danger" data-n-delete>Ta bort från matloggen</button>') : ''}
    </form>`, existing ? appText('Ändra portion') : appText('Bekräfta portion'));
    updatePortion();
  }

  function guess(label) {
    const match = foods.find(food => food.dish === label);
    if (match) return { ...match, source: 'photo' };
    const name = label.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
    return { name, source: 'photo' };
  }

  function showChoices(items) {
    choices = items;
    dialog.querySelector('[data-n-results]').innerHTML = resultRows(items);
  }

  function newRequest() {
    activeRequest?.abort();
    const controller = new AbortController();
    activeRequest = controller;
    return controller.signal;
  }

  async function lookup(code) {
    const signal = newRequest();
    const results = dialog.querySelector('[data-n-results]');
    results.innerHTML = '';
    message(appText('Söker efter produkt…'));
    try {
      const response = await fetch('/__dev/nutrition/product?code=' + encodeURIComponent(code), { signal });
      if (signal.aborted) return;
      if (response.status === 404) {
        message(appText('Produkten finns inte i databasen. Du kan lägga till den själv.'));
        results.innerHTML = appMarkup('<button type="button" class="nt-secondary" data-n-manual>Lägg till egen mat</button>');
        return;
      }
      if (!response.ok) throw new Error();
      const { product } = await response.json();
      if (signal.aborted) return;
      message('');
      showChoices([product]);
    } catch {
      if (!signal.aborted) message(appText('Kunde inte söka efter produkten. Försök igen.'));
    }
  }

  async function prepareImage(file) {
    if (file.size <= 5 * 1024 * 1024) return file;
    const image = await createImageBitmap(file);
    try {
      const scale = Math.min(1, 1800 / Math.max(image.width, image.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(image.width * scale));
      canvas.height = Math.max(1, Math.round(image.height * scale));
      canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
      return await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.9));
    } finally {
      image.close();
    }
  }

  async function upload(file, action) {
    stopUpload();
    const signal = newRequest();
    const results = dialog.querySelector('[data-n-results]');
    results.innerHTML = '';
    const preview = dialog.querySelector('[data-n-preview]');
    if (preview) {
      previewUrl = URL.createObjectURL(file);
      preview.innerHTML = appMarkup`<img class="nt-photo" src="${esc(previewUrl)}" alt="Ditt matfoto">`;
    }
    message(action === 'photo' ? appText('Analyserar matfoto…') : appText('Läser streckkod…'));
    try {
      const image = await prepareImage(file);
      if (signal.aborted) return;
      if (!image) throw new Error();
      const response = await fetch('/__dev/nutrition/' + action, {
        method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: image, signal,
      });
      if (response.status === 503) {
        if (!signal.aborted) message(appText('Bildanalysen är tillfälligt otillgänglig. Du kan lägga till maten manuellt.'));
        return;
      }
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (signal.aborted) return;
      if (action === 'scan') {
        if (!data.code) {
          message(appText('Ingen streckkod hittades. Prova en skarpare bild eller skriv siffrorna.'));
          return;
        }
        dialog.querySelector('[name="code"]').value = data.code;
        return lookup(data.code);
      }
      showChoices(data.suggestions.map(guess));
      message(appText('Välj förslaget som stämmer bäst.'));
    } catch {
      if (!signal.aborted) message(appText('Bilden kunde inte läsas. Prova en JPG eller PNG under 5 MB.'));
    }
  }

  function updatePortion() {
    const form = dialog.querySelector('[data-n-form="portion"]');
    const kcal = form.elements.kcal.valueAsNumber, grams = form.elements.grams.valueAsNumber;
    form.querySelector('[data-n-portion-total]').textContent = known(kcal) && known(grams)
      ? rounded(kcal * grams / 100) + ' kcal' : '– kcal';
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const action = button.dataset;
    if (action.nOpen) open(action.nOpen, action.meal);
    if (action.nEdit) {
      open('add');
      const line = storage.days[date].find(line => line.id === action.nEdit);
      editFood(line.food, line);
    }
    if (action.nSave) {
      open('saved', action.nSave);
      paint('save', appMarkup`<form data-n-form="favorite">
        <label class="nt-field">Namn på måltiden<input name="name" maxlength="80" placeholder="Till exempel min vanliga frukost" required></label>
        <button type="submit" class="nt-primary">Spara måltid</button>
      </form>`, appText('Spara måltid'));
    }
  });

  dialog.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const action = button.dataset;
    if ('nClose' in action) dialog.close();
    if (action.nTab) open(action.nTab, targetMeal);
    if ('nManual' in action) editFood({ source: currentView === 'photo' ? 'photo' : 'manual' });
    if ('nChoice' in action) editFood(choices[Number(action.nChoice)]);
    if ('nDelete' in action) commit(data => {
      data.days[date] = (data.days[date] || []).filter(line => line.id !== currentItem.existing.id);
    });
    if (action.nRepeat) commit(data => {
      const favorite = data.favorites.find(item => item.id === action.nRepeat);
      if (favorite) (data.days[date] ||= []).push(...favorite.items.map(line => ({ ...line, id: unique(), meal: targetMeal })));
    });
    if (action.nRemoveFavorite) commit(data => {
      data.favorites = data.favorites.filter(item => item.id !== action.nRemoveFavorite);
    });
  });
  dialog.addEventListener('input', event => {
    if (event.target.matches('.nt-search')) search(event.target.value);
    if (currentView === 'portion') updatePortion();
  });
  dialog.addEventListener('change', event => {
    const field = event.target;
    if (field.matches('[data-n-meal]')) targetMeal = field.value;
    if (field.dataset.nFile && field.files.length) upload(field.files[0], field.dataset.nFile);
  });
  dialog.addEventListener('submit', event => {
    event.preventDefault();
    const form = event.target;
    if (form.dataset.nForm === 'code') return lookup(form.elements.code.value.trim());
    const name = form.elements.name.value.trim();
    if (!name) return message(appText('Skriv ett namn först.'));
    if (form.dataset.nForm === 'favorite') return commit(data => {
      const items = (data.days[date] || []).filter(line => line.meal === targetMeal).map(({ food, grams }) => ({ food, grams }));
      if (items.length) data.favorites.push({ id: unique(), name, items });
    });
    const food = { name, source: currentItem.food.source };
    for (const k of nutrients) food[k] = known(form.elements[k].valueAsNumber) ? form.elements[k].valueAsNumber : null;
    commit(data => {
      const lines = data.days[date] ||= [];
      const line = { food, grams: form.elements.grams.valueAsNumber, meal: form.elements.meal.value,
        id: currentItem.existing?.id ?? unique() };
      const index = lines.findIndex(row => row.id === line.id);
      if (index >= 0) lines[index] = line;
      else lines.push(line);
    });
  });

  window.renderNutritionLog = selected => {
    const account = 'trainyze:nutrition-preview:v1:' + (currentUsername || 'demo');
    if (dialog.open && (selected !== date || key !== account)) dialog.close();
    date = selected;
    key = account;
    storage = read();
    root.hidden = false;
    render();
  };
})();
