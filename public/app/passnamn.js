// Egna namn på pass: en penna bredvid rubriken i passvyn gör rubriken till ett
// textfält. Namnet sparas i Trainyze (PUT /api/activities/<id>/name,
// activity_names.py) och visas sedan överallt där passet listas; Garmins namn
// rörs inte. Ett tomt fält återställer Garmins namn. Bara Garminpass: Strava-
// passen ligger inte i databasen.
//
// Passvyn ritas av app.js (renderActivityDetail); den här filen lyssnar på när
// rubriken dyker upp i stället för att ändra där.
(() => {
  const PEN = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>';
  const content = document.getElementById('activity-detail-content');
  if (!content) return;

  function decorate() {
    const title = content.querySelector('#activity-detail-title');
    if (!title || title.dataset.pnReady || content.dataset.source !== 'garmin') return;
    title.dataset.pnReady = '1';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'pn-edit';
    button.setAttribute('aria-label', appText('Byt namn på passet'));
    button.innerHTML = PEN;
    button.addEventListener('click', () => edit(title));
    title.append(button);
  }

  function edit(title) {
    const current = title.firstChild?.nodeType === Node.TEXT_NODE ? title.firstChild.textContent : title.textContent;
    const form = document.createElement('form');
    form.className = 'pn-form';
    form.innerHTML = `<input class="pn-input" type="text" maxlength="80" autocomplete="off" enterkeyhint="done"
        aria-label="${escapeHtml(appText('Passets namn'))}" placeholder="${escapeHtml(appText('Tomt = Garmins namn'))}">
      <div class="pn-actions">
        <button type="button" class="pn-cancel">${escapeHtml(appText('Avbryt'))}</button>
        <button type="submit" class="pn-save">${escapeHtml(appText('Spara'))}</button>
      </div>
      <p class="pn-error" role="alert" hidden></p>`;
    const input = form.querySelector('.pn-input');
    input.value = current.trim();
    title.hidden = true;
    title.after(form);
    input.focus();
    input.select();

    const close = () => { form.remove(); title.hidden = false; };
    form.querySelector('.pn-cancel').addEventListener('click', close);
    input.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
    form.addEventListener('submit', async e => {
      e.preventDefault();
      const save = form.querySelector('.pn-save');
      const error = form.querySelector('.pn-error');
      save.disabled = true;
      error.hidden = true;
      try {
        const res = await fetch(`/api/activities/${content.dataset.activityId}/name`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: input.value }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || data.message || appText('Namnet kunde inte sparas.'));
        title.firstChild.textContent = data.name;
        close();
        refreshLists();
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
        save.disabled = false;
      }
    });
  }

  // Listorna som visar passnamn hämtas om, så att det nya namnet syns direkt.
  function refreshLists() {
    window.invalidateCalendar?.();
    if (typeof loadRecentActivities === 'function') loadRecentActivities(false);
    if (document.getElementById('page-running')?.classList.contains('active')) {
      window.loadRunning?.();
      window.loadWeekCard?.();
    }
  }

  new MutationObserver(decorate).observe(content, { childList: true });
})();
