// Ta bort pass: längst ner i passets detaljruta (planpass, DELETE /api/plan/<id>)
// och i passdetaljen för ett genomfört pass (DELETE /api/activities/<id>).
// Ett tryck på "Ta bort passet" frågar först; inget tas bort förrän man bekräftar.
//
// Ett genomfört pass tas bara bort ur Trainyze. Garmin har kvar det, och servern
// minns att det är borttaget så att synken inte lägger in det igen. Planpass som
// bedömts mot passet blir planerade (eller missade) igen.
//
// Rutorna byggs av app.js (openPlanSessionDetails och openActivityDetails); app.js
// sätter bara dialog.dataset.sessionId och content.dataset.activityId.
(() => {
  const esc = value => escapeHtml(String(value ?? ''));

  function section(text) {
    return appMarkup`<section class="tb-delete">
        <button type="button" class="tb-start" data-tb-start>Ta bort passet</button>
        <div class="tb-confirm" hidden>
          <p>${esc(text)}</p>
          <div class="tb-actions">
            <button type="button" class="tb-btn" data-tb-cancel>Avbryt</button>
            <button type="button" class="tb-btn tb-danger" data-tb-confirm>Ta bort</button>
          </div>
        </div>
      </section>`;
  }

  async function remove(url) {
    const res = await fetch(url, { method: 'DELETE' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || appText('Passet kunde inte tas bort.'));
    return data;
  }

  async function refreshViews() {
    window.invalidateCalendar?.();
    if (typeof loadPlan === 'function') await loadPlan();
    window.loadWeekCard?.();
    const calendar = document.getElementById('kl-weeks');
    if (calendar?.offsetParent) window.loadCalendar?.();
  }

  // Kopplar knapparna i en sektion. onDone körs när servern har tagit bort passet.
  function wire(root, url, onDone) {
    const box = root.querySelector('.tb-delete');
    const start = box.querySelector('[data-tb-start]');
    const confirmBox = box.querySelector('.tb-confirm');
    let busy = false;
    box.addEventListener('click', async event => {
      if (event.target.closest('[data-tb-start]')) {
        start.hidden = true;
        confirmBox.hidden = false;
        return;
      }
      if (event.target.closest('[data-tb-cancel]') && !busy) {
        confirmBox.hidden = true;
        start.hidden = false;
        box.querySelector('.tb-error')?.remove();
        return;
      }
      const confirm = event.target.closest('[data-tb-confirm]');
      if (!confirm || busy) return;
      busy = true;
      confirm.disabled = true;
      confirm.textContent = appText('Tar bort…');
      box.querySelector('.tb-error')?.remove();
      try {
        await remove(url);
        confirmBox.innerHTML = appMarkup`<p class="tb-done">Passet är borttaget.</p>`;
        await refreshViews();
        setTimeout(onDone, 700);
      } catch (err) {
        confirmBox.insertAdjacentHTML('beforeend', `<p class="tb-error">${esc(err.message)}</p>`);
        confirm.disabled = false;
        confirm.textContent = appText('Ta bort');
      } finally {
        busy = false;
      }
    });
  }

  function enhancePlanDialog(dialog) {
    const id = Number(dialog.dataset.sessionId);
    if (!Number.isSafeInteger(id) || id <= 0) return;
    const session = typeof PLAN_SESSIONS !== 'undefined' && PLAN_SESSIONS.find(s => s.id === id);
    const text = session?.status === 'completed'
      ? appText('Passet tas bort ur planen. Aktiviteten från klockan ligger kvar.')
      : appText('Passet tas bort ur planen. Det går inte att ångra.');
    dialog.insertAdjacentHTML('beforeend', section(text));
    wire(dialog, `/api/plan/${id}`, () => dialog.open && dialog.close());
  }

  function enhanceActivity(content) {
    const id = Number(content.dataset.activityId);
    if (!Number.isSafeInteger(id) || id <= 0 || content.querySelector('.tb-delete')) return;
    if (!content.querySelector('#activity-detail-title')) return;  // laddar eller fel
    const source = content.dataset.source === 'strava' ? 'Strava' : 'Garmin Connect';
    content.insertAdjacentHTML('beforeend', section(
      appText('Passet tas bort ur Trainyze och kommer inte tillbaka vid nästa synk. Det ligger kvar i {0}.', source)));
    wire(content, `/api/activities/${id}`, () => {
      document.querySelector('#activity-overlay .activity-close')?.click();
    });
  }

  new MutationObserver(records => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.id === 'plan-session-dialog') enhancePlanDialog(node);
      }
    }
  }).observe(document.body, { childList: true });

  const content = document.getElementById('activity-detail-content');
  if (content) new MutationObserver(() => enhanceActivity(content)).observe(content, { childList: true });
})();
