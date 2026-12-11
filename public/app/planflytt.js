// Flytta pass (premium): knappen längst ner i passets detaljruta öppnar datumvalet.
// Ett tryck på en dag visar hur planen anpassar sig (POST /api/plan/<id>/move
// med dryRun), och "Flytta" sparar ändringarna. Reglerna finns i plan_adjust.py: krockar
// byter plats, hårda pass får en lätt dag emellan, styrkan följer
// kvalitetspasset och en vecka som tar emot ett pass ökar högst 10 %.
//
// Utan premium (window.trainyzePremium från /api/session) visas ett låst läge;
// spärren gäller i servern (402 premium_required). Rutan byggs av app.js
// (openPlanSessionDetails); den här filen fyller på den när den öppnas.
(() => {
  const esc = value => escapeHtml(String(value ?? ''));
  const RANGE_DAYS = 14;

  const LOCK = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2"/>
    <path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>`;

  function addDays(d, n) { const out = new Date(d); out.setDate(out.getDate() + n); return out; }

  function sessionDate(s) { return addDays(getMondayOfISOWeek(s.week), Number(s.dow) || 0); }

  function premium() { return !!window.trainyzePremium?.active; }

  function dayChips(current) {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const currentKey = localDateKey(current);
    const chips = [];
    for (let i = 0; i < RANGE_DAYS; i++) {
      const d = addDays(today, i);
      const key = localDateKey(d);
      if (key === currentKey) continue;
      const name = i === 0 ? appText('I dag') : i === 1 ? appText('I morgon')
        : d.toLocaleDateString(appLocale, { weekday: 'short' });
      chips.push(`<button type="button" class="pf-day" data-pf-date="${key}" aria-pressed="false">
          <span>${name}</span><b>${d.getDate()}</b></button>`);
    }
    return chips.join('');
  }

  function moveSection(canMove) {
    const content = canMove
      ? appMarkup`<p class="pf-hint">Välj en dag. Du ser hur planen anpassar sig innan något sparas.</p>
        <div class="pf-days" role="group" aria-label="Flytta till dag"></div>
        <div class="pf-preview" aria-live="polite"></div>`
      : appMarkup`<p class="pf-hint">Flytta ett pass så anpassar Trainyze resten av veckan: krockar byter plats, hårda pass får en lätt dag
          emellan och veckan ökar aldrig mer än 10 %. Ingår i Trainyze Premium.</p>`;
    return appMarkup`<details class="plan-session-section pf-move">
        <summary class="pf-btn pf-toggle">${canMove ? '' : LOCK}<span>Flytta passet</span></summary>
        ${content}
      </details>`;
  }

  async function post(id, date, dryRun) {
    const res = await fetch(`/api/plan/${id}/move`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ date, dryRun }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || appText('Passet kunde inte flyttas.'));
      err.code = data.code;
      throw err;
    }
    return data;
  }

  function renderPreview(box, data) {
    const others = data.changes.filter(c => !c.primary);
    box.innerHTML = appMarkup`<p class="pf-summary">${esc(data.summary)}</p>
      ${others.length ? `<ul class="pf-changes">${others.map(c => `<li>${esc(c.text)}</li>`).join('')}</ul>` : ''}
      ${data.warnings.length ? `<ul class="pf-warnings">${data.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
      <div class="pf-actions">
        <button type="button" class="pf-btn pf-cancel" data-pf-cancel>Avbryt</button>
        <button type="button" class="pf-btn pf-confirm" data-pf-confirm>Flytta</button>
      </div>`;
  }

  async function refreshViews() {
    window.invalidateCalendar?.();
    if (typeof loadPlan === 'function') await loadPlan();
    window.loadWeekCard?.();
    const calendar = document.getElementById('kl-weeks');
    if (calendar?.offsetParent) window.loadCalendar?.();
  }

  function enhance(dialog) {
    const id = Number(dialog.dataset.sessionId);
    const session = typeof PLAN_SESSIONS !== 'undefined' && PLAN_SESSIONS.find(s => s.id === id);
    if (!session || session.status !== 'planned') return;
    const date = sessionDate(session);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    if (date < today) return;
    const canMove = premium();
    const html = moveSection(canMove);
    const deleteSection = dialog.querySelector('.tb-delete');
    if (deleteSection) deleteSection.insertAdjacentHTML('beforebegin', html);
    else dialog.insertAdjacentHTML('beforeend', html);
    if (!canMove) return;

    const section = dialog.querySelector('.pf-move');
    const toggle = section.querySelector('.pf-toggle');
    const days = section.querySelector('.pf-days');
    const box = section.querySelector('.pf-preview');
    days.innerHTML = dayChips(date);
    let chosen = null;
    let busy = false;

    section.addEventListener('click', async event => {
      const chip = event.target.closest('[data-pf-date]');
      if (chip && !busy) {
        chosen = chip.dataset.pfDate;
        days.querySelectorAll('[data-pf-date]').forEach(el => el.setAttribute('aria-pressed', String(el === chip)));
        box.innerHTML = appMarkup('<p class="pf-hint">Räknar…</p>');
        try {
          const data = await post(id, chosen, true);
          if (chosen === chip.dataset.pfDate) renderPreview(box, data);
        } catch (err) {
          if (chosen === chip.dataset.pfDate) box.innerHTML = `<p class="pf-error">${esc(err.message)}</p>`;
        }
        return;
      }
      if (event.target.closest('[data-pf-cancel]') && !busy) {
        chosen = null;
        box.innerHTML = '';
        days.querySelectorAll('[data-pf-date]').forEach(el => el.setAttribute('aria-pressed', 'false'));
        section.open = false;
        toggle.focus();
        return;
      }
      const confirm = event.target.closest('[data-pf-confirm]');
      if (confirm && chosen && !busy) {
        busy = true;
        confirm.disabled = true;
        confirm.textContent = appText('Flyttar…');
        try {
          const data = await post(id, chosen, false);
          box.innerHTML = appMarkup`<p class="pf-done">Klart. ${esc(data.summary)}</p>`;
          await refreshViews();
          setTimeout(() => dialog.open && dialog.close(), 900);
        } catch (err) {
          box.insertAdjacentHTML('beforeend', `<p class="pf-error">${esc(err.message)}</p>`);
          confirm.disabled = false;
          confirm.textContent = appText('Flytta');
        } finally {
          busy = false;
        }
      }
    });
  }

  new MutationObserver(records => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.id === 'plan-session-dialog') enhance(node);
      }
    }
  }).observe(document.body, { childList: true });
})();
