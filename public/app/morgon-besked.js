// Morgonbriefens besked: sidan efter incheckningen. Säger om dagen är en vanlig
// träningsdag eller inte, utifrån samma beslut som /api/today (adaptive_plan.py:
// sömn, HRV, vilopuls, belastning och incheckningen).
//
// Är dagens pass ett kvalitetspass och signalerna pekar nedåt (decision.option
// === 'easy_swap') kan atleten köra lugnt i dag och flytta kvalitetspasset. Flytten
// går genom plan_adjust (POST /api/plan/<id>/move): först en förhandsvisning
// (dryRun), sedan exakt de ändringarna. Hamnar inget löppass på dagen efter
// flytten läggs ett lugnt pass in (POST /api/plan/sessions). Flytten är premium.
(() => {
  const esc = value => escapeHtml(String(value ?? ''));
  const RANGE_DAYS = 5;

  const TITLES = {
    keep: 'Träna som vanligt',
    keepOption: 'Träna som vanligt, men känn efter',
    reduce: 'Ta det lugnare i dag',
    reschedule: 'Kör lugnt i dag',
    rest: 'Vila i dag',
    no_session: 'Vilodag enligt planen',
  };
  const TONES = { keep: 'good', reduce: 'warn', reschedule: 'warn', rest: 'bad', no_session: 'neutral' };

  function addDays(d, n) { const out = new Date(d); out.setDate(out.getDate() + n); return out; }

  function premium() { return !!window.trainyzePremium?.active; }

  function easyKm(decision) {
    const km = Number(decision.proposedChange?.km) || Number(decision.session?.km) * 0.6 || 6;
    return Math.max(4, Math.min(12, Math.round(km)));
  }

  function dayChips(suggested) {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const chips = [];
    for (let i = 1; i <= RANGE_DAYS; i++) {
      const d = addDays(today, i);
      const key = localDateKey(d);
      const name = i === 1 ? appText('I morgon') : d.toLocaleDateString(appLocale, { weekday: 'short' });
      chips.push(`<button type="button" class="pf-day" data-mb-date="${key}" aria-pressed="${key === suggested}">
          <span>${esc(name)}</span><b>${d.getDate()}</b></button>`);
    }
    return chips.join('');
  }

  function swapSection(decision) {
    const km = easyKm(decision);
    if (!premium()) {
      return appMarkup`<section class="mb-swap mb-locked">
          <h4>Kör lugnt och flytta passet</h4>
          <p>Med Trainyze Premium flyttar du kvalitetspasset härifrån, och planen anpassas runt det.</p>
        </section>`;
    }
    return appMarkup`<section class="mb-swap">
        <h4>Kör lugnt och flytta passet</h4>
        <p class="mb-hint">${appText`Kör ${km} km lugnt i dag. Välj vilken dag kvalitetspasset flyttas till, så ser du hur planen anpassar sig innan något sparas.`}</p>
        <div class="pf-days mb-days" role="group" aria-label="${esc(appText('Flytta till dag'))}">${dayChips('')}</div>
        <div class="mb-preview" aria-live="polite"></div>
      </section>`;
  }

  function html(decision) {
    if (!decision?.action) return '';
    const action = decision.action;
    const option = decision.option === 'easy_swap' && decision.session?.id;
    const key = action === 'keep' && option ? 'keepOption' : action;
    const session = decision.session;
    const title = session ? (session.displayTitle || session.title) : '';
    const reasons = (decision.reasons || []).slice(0, 3);
    return appMarkup`<div class="mb-verdict" data-tone="${TONES[action] || 'neutral'}">
        <span class="mb-badge" aria-hidden="true">${action === 'keep' ? '✓' : action === 'rest' ? '☾' : '↓'}</span>
        <h3 id="mo-step-title" tabindex="-1">${appText(TITLES[key] || TITLES.keep)}</h3>
        ${title ? `<p class="mb-session">${esc(appText`Dagens pass: ${title}`)}</p>` : ''}
        ${decision.detail ? `<p class="mb-detail">${esc(decision.detail)}</p>` : ''}
        ${reasons.length ? `<ul class="mb-reasons">${reasons.map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}
      </div>
      ${option ? swapSection(decision) : ''}
      ${option ? appMarkup`<button class="mo-secondary mb-keep" type="button" data-mb-keep>Kör passet som planerat</button>` : ''}
      <button class="mo-secondary" type="button" data-mo="edit">Ändra mina svar</button>`;
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.code === 'dev_readonly' ? appText('Betan är skrivskyddad i den här simulatorn.')
        : data.error || data.message || appText('Passet kunde inte flyttas.'));
    }
    return data;
  }

  function landsToday(changes) {
    const { week, dow } = getISOWeekInfo();
    return changes.some(c => c.toWeek === week && c.toDow === dow && ['run', 'easy'].includes(c.type));
  }

  function renderPreview(box, data, km) {
    const others = data.changes.filter(c => !c.primary);
    const easyNote = landsToday(data.changes) ? '' :
      `<li>${esc(appText`Ett lugnt pass på ${km} km läggs in i dag.`)}</li>`;
    box.innerHTML = appMarkup`<p class="pf-summary">${esc(data.summary)}</p>
      <ul class="pf-changes">${others.map(c => `<li>${esc(c.text)}</li>`).join('')}${easyNote}</ul>
      ${data.warnings.length ? `<ul class="pf-warnings">${data.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
      <div class="pf-actions">
        <button type="button" class="pf-btn pf-cancel" data-mb-cancel>Avbryt</button>
        <button type="button" class="pf-btn pf-confirm" data-mb-confirm>Flytta och kör lugnt</button>
      </div>`;
  }

  async function refreshViews() {
    window.invalidateCalendar?.();
    if (typeof loadPlan === 'function') await loadPlan();
    window.loadWeekCard?.();
  }

  // root är #mo-step. onChanged(decision) ritar om morgonvyn med det nya beskedet.
  function bind(root, decision, onChanged) {
    const section = root.querySelector('.mb-swap:not(.mb-locked)');
    const keep = root.querySelector('[data-mb-keep]');
    keep?.addEventListener('click', () => {
      section?.remove();
      keep.remove();
      root.querySelector('.mb-verdict')?.insertAdjacentHTML('beforeend',
        appMarkup('<p class="mb-done">Kör passet som planerat. Värm upp ordentligt och bryt om det känns tungt.</p>'));
    });
    if (!section) return;
    const id = decision.session.id;
    const km = easyKm(decision);
    const days = section.querySelector('.mb-days');
    const box = section.querySelector('.mb-preview');
    let chosen = null;
    let preview = null;
    let busy = false;

    section.addEventListener('click', async event => {
      const chip = event.target.closest('[data-mb-date]');
      if (chip && !busy) {
        chosen = chip.dataset.mbDate;
        days.querySelectorAll('[data-mb-date]').forEach(el => el.setAttribute('aria-pressed', String(el === chip)));
        box.innerHTML = appMarkup('<p class="mb-hint">Räknar…</p>');
        try {
          const data = await postJson(`/api/plan/${id}/move`, { date: chosen, dryRun: true });
          if (chosen !== chip.dataset.mbDate) return;
          preview = data;
          renderPreview(box, data, km);
        } catch (err) {
          box.innerHTML = `<p class="pf-error">${esc(err.message)}</p>`;
        }
        return;
      }
      if (event.target.closest('[data-mb-cancel]')) {
        chosen = preview = null;
        box.innerHTML = '';
        days.querySelectorAll('[data-mb-date]').forEach(el => el.setAttribute('aria-pressed', 'false'));
        return;
      }
      const confirm = event.target.closest('[data-mb-confirm]');
      if (!confirm || !chosen || busy) return;
      busy = true;
      confirm.disabled = true;
      confirm.textContent = appText('Flyttar…');
      try {
        const data = await postJson(`/api/plan/${id}/move`, { date: chosen, dryRun: false });
        let easyAdded = false;
        if (!landsToday(data.changes || preview?.changes || [])) {
          await postJson('/api/plan/sessions', { date: localDateKey(new Date()), kind: 'easy', km,
            note: appText('Bytte mot kvalitetspasset efter morgonincheckningen.') });
          easyAdded = true;
        }
        keep?.remove();
        section.innerHTML = appMarkup`<p class="mb-done">Klart. ${esc(data.summary)} ${easyAdded ? appText`I dag: ${km} km lugnt.` : ''}</p>`;
        await refreshViews();
        onChanged?.();
      } catch (err) {
        box.insertAdjacentHTML('beforeend', `<p class="pf-error">${esc(err.message)}</p>`);
        confirm.disabled = false;
        confirm.textContent = appText('Flytta och kör lugnt');
      } finally {
        busy = false;
      }
    });
  }

  window.morningVerdict = { html, bind };
})();
