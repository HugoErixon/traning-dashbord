/* Intervals.icu & Samsung Health i mobilappen (Profil -> Anslutningar) */
(function () {
  const state = {
    intervals: {
      configured: false,
      connected: false,
      mode: null,
      athleteId: null,
      athleteName: null,
    },
    samsung: {
      imported: false,
      lastImport: null,
      activities: 0,
      wellnessDays: 0,
    },
  };

  function esc(value) {
    if (typeof escapeHtml === 'function') return escapeHtml(value);
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function setBadge(id, connected, label) {
    if (typeof setIntegrationState === 'function') {
      setIntegrationState(id, connected, label);
      return;
    }
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle('is-connected', !!connected);
    el.innerHTML = `<i></i>${esc(label)}`;
  }

  async function reloadAppViews() {
    const tasks = [];
    if (typeof loadHealth === 'function') tasks.push(loadHealth());
    if (typeof loadRecentActivities === 'function') tasks.push(loadRecentActivities());
    if (typeof loadTrainingLoad === 'function') tasks.push(loadTrainingLoad());
    if (typeof loadToday === 'function') tasks.push(loadToday());
    if (typeof loadOverview === 'function') tasks.push(loadOverview());
    if (typeof window.loadTrainingStatus === 'function') tasks.push(window.loadTrainingStatus());
    if (tasks.length) await Promise.allSettled(tasks);
  }

  function renderCards() {
    const iv = state.intervals;
    const ivBadge = iv.connected
      ? appText('Ansluten')
      : (iv.configured ? appText('Ej ansluten') : appText('API-nyckel redo'));
    setBadge('settings-intervals-state', iv.connected, ivBadge);

    const ivCopy = document.getElementById('settings-intervals-copy');
    const ivPrimary = document.getElementById('settings-intervals-primary');
    const ivDisconnect = document.getElementById('settings-intervals-disconnect');
    if (ivCopy) {
      if (iv.connected) {
        const who = iv.athleteName || iv.athleteId || 'konto';
        const modeLabel = iv.mode === 'api_key' ? 'personlig API-nyckel' : 'OAuth';
        ivCopy.textContent = appText`Ansluten som ${who} (${modeLabel}). Synkar pass, sömn, HRV och belastning.`;
      } else {
        ivCopy.textContent = appText('Anslut med OAuth eller personlig API-nyckel. Synkar pass och hälsodata (Garmin prioriteras om båda finns).');
      }
    }
    if (ivPrimary) ivPrimary.textContent = iv.connected ? 'Hantera / Synka' : 'Koppla Intervals.icu';
    if (ivDisconnect) ivDisconnect.style.display = iv.connected ? '' : 'none';

    const sh = state.samsung;
    setBadge('settings-samsung-state', sh.imported, sh.imported ? appText('Importerad') : appText('Ej importerad'));
    const shCopy = document.getElementById('settings-samsung-copy');
    const shPrimary = document.getElementById('settings-samsung-primary');
    const shClear = document.getElementById('settings-samsung-clear');
    if (shCopy) {
      if (sh.imported) {
        shCopy.textContent = appText`Senaste import: ${sh.activities} pass och ${sh.wellnessDays} hälsodagar. Du kan även synka automatiskt via Intervals.icu.`;
      } else {
        shCopy.textContent = appText('Saknar moln-API — importera ZIP/CSV-export här eller koppla automatisk synk via Health Connect & Intervals.icu.');
      }
    }
    if (shPrimary) shPrimary.textContent = sh.imported ? appText('Importera mer') : appText('Anslut / Importera');
    if (shClear) shClear.style.display = sh.imported ? '' : 'none';
  }

  async function loadIntegrationStatuses() {
    try {
      const [ivRes, shRes] = await Promise.all([
        fetch('/api/intervals/status'),
        fetch('/api/samsung/status'),
      ]);
      if (ivRes.ok) {
        const ivData = await ivRes.json();
        state.intervals = {
          configured: !!ivData.configured,
          connected: !!ivData.connected,
          mode: ivData.mode || null,
          athleteId: ivData.athleteId || null,
          athleteName: ivData.athleteName || null,
        };
      }
      if (shRes.ok) {
        const shData = await shRes.json();
        state.samsung = {
          imported: !!shData.imported,
          lastImport: shData.lastImport || null,
          activities: Number(shData.activities || 0),
          wellnessDays: Number(shData.wellnessDays || 0),
        };
      }
      renderCards();
    } catch (_) {
      renderCards();
    }
  }

  function closeModal() {
    document.getElementById('tz-integration-modal')?.remove();
  }

  function setModalMsg(text, isError) {
    const el = document.getElementById('tz-int-msg');
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!isError);
  }

  function openIntervalsModal() {
    closeModal();
    const iv = state.intervals;
    let bodyHtml = '';
    if (iv.connected) {
      const modeLabel = iv.mode === 'api_key' ? appText('Personlig API-nyckel') : 'OAuth 2.0';
      const who = esc(iv.athleteName || iv.athleteId || appText('Ansluten'));
      bodyHtml = appMarkup`
        <p class="tz-int-intro">Ditt Intervals.icu-konto är anslutet. Garmin prioriteras automatiskt om du också har Garmin kopplat.</p>
        <div class="tz-int-meta">
          <div class="tz-int-stat"><span>Atlet</span><strong>${who}</strong></div>
          <div class="tz-int-stat"><span>Läge</span><strong>${modeLabel}</strong></div>
        </div>
        <button type="button" class="tz-int-btn intervals" data-int-action="sync-intervals" id="tz-iv-sync-btn">Synka pass och hälsa nu</button>
        <button type="button" class="tz-int-btn danger" data-int-action="disconnect-intervals" id="tz-iv-disconnect-btn">Koppla från Intervals.icu</button>
      `;
    } else {
      const oauthHint = iv.configured
        ? appText('Öppnar Intervals.icu så du kan godkänna läsåtkomst för pass och hälsodata.')
        : appText('OAuth Client ID/Secret saknas i serverns konfiguration — använd din personliga API-nyckel nedan för att testa direkt.');
      bodyHtml = appMarkup`
        <div class="tz-int-section">
          <h3>OAuth 2.0</h3>
          <p>${oauthHint}</p>
          <button type="button" class="tz-int-btn intervals" data-int-action="connect-intervals-oauth" id="tz-iv-oauth-btn" ${iv.configured ? '' : 'disabled'}>Anslut med Intervals.icu</button>
        </div>
        <div class="tz-int-section">
          <h3>Personlig API-nyckel</h3>
          <p>Hittas i Intervals.icu under <strong>Settings → Developer Settings</strong>. Fungerar direkt utan OAuth-setup.</p>
          <div class="tz-int-field">
            <label for="tz-iv-apikey">API-nyckel</label>
            <input type="password" id="tz-iv-apikey" placeholder="Klistra in din Intervals.icu API-nyckel" autocomplete="off">
          </div>
          <div class="tz-int-field">
            <label for="tz-iv-athlete">Athlete ID (valfritt, standard 0)</label>
            <input type="text" id="tz-iv-athlete" value="0" placeholder="0 eller i12345" autocomplete="off">
          </div>
          <button type="button" class="tz-int-btn secondary" data-int-action="connect-intervals-key" id="tz-iv-key-btn">Verifiera &amp; anslut med nyckel</button>
        </div>
      `;
    }

    document.body.insertAdjacentHTML('beforeend', appMarkup`
      <div id="tz-integration-modal" class="tz-int-overlay" role="presentation">
        <div class="tz-int-modal" role="dialog" aria-modal="true" aria-labelledby="tz-int-title">
          <div class="tz-int-head">
            <div>
              <span class="tz-int-kicker">INTERVALS.ICU</span>
              <h2 id="tz-int-title">${iv.connected ? appText('Intervals.icu anslutet') : appText('Koppla Intervals.icu')}</h2>
            </div>
            <button type="button" class="tz-int-close" data-int-action="close-modal" aria-label="Stäng">✕</button>
          </div>
          <div class="tz-int-body">
            ${bodyHtml}
            <p id="tz-int-msg" class="tz-int-msg" role="status"></p>
          </div>
        </div>
      </div>
    `);
  }

  function openSamsungModal() {
    closeModal();
    const sh = state.samsung;
    const statusSection = sh.imported ? appMarkup`
      <div class="tz-int-meta">
        <div class="tz-int-stat"><span>Importerade pass</span><strong>${sh.activities}</strong></div>
        <div class="tz-int-stat"><span>Hälsodagar</span><strong>${sh.wellnessDays}</strong></div>
      </div>
    ` : '';

    document.body.insertAdjacentHTML('beforeend', appMarkup`
      <div id="tz-integration-modal" class="tz-int-overlay" role="presentation">
        <div class="tz-int-modal" role="dialog" aria-modal="true" aria-labelledby="tz-int-title">
          <div class="tz-int-head">
            <div>
              <span class="tz-int-kicker is-samsung">SAMSUNG HEALTH</span>
              <h2 id="tz-int-title">Samsung Health i Trainyze</h2>
            </div>
            <button type="button" class="tz-int-close" data-int-action="close-modal" aria-label="Stäng">✕</button>
          </div>
          <div class="tz-int-body">
            <p class="tz-int-intro">Samsung Health har inget publikt moln-API för direkt inloggning. Därför finns två sätt att få in dina pass, sömn, vilopuls och stress:</p>
            ${statusSection}
            <div class="tz-int-section">
              <h3>1. Importera exportfil (ZIP eller CSV)</h3>
              <p>I Samsung Health-appen: <strong>Inställningar → Ladda ner personuppgifter</strong>, och välj den exporterade <code>.zip</code>-filen eller en enskild <code>.csv</code>-fil.</p>
              <div class="tz-int-field">
                <label for="tz-sh-file">Välj Samsung Health-export (.zip / .csv)</label>
                <input type="file" id="tz-sh-file" accept=".zip,.csv">
              </div>
              <button type="button" class="tz-int-btn samsung" data-int-action="import-samsung" id="tz-sh-import-btn">Importera data</button>
            </div>
            <div class="tz-int-section">
              <h3>2. Automatisk synk via Intervals.icu</h3>
              <ol class="tz-int-steps">
                <li>Slå på synk från Samsung Health till <strong>Health Connect</strong> (Android) eller appen <strong>Health Sync</strong>.</li>
                <li>Låt <strong>Intervals.icu</strong> läsa pass och hälsodata därifrån (eller via Strava/Health Sync).</li>
                <li>Anslut ditt Intervals.icu-konto i Trainyze så uppdateras allt automatiskt.</li>
              </ol>
              <button type="button" class="tz-int-btn secondary" data-int-action="switch-to-intervals">Öppna Intervals.icu →</button>
            </div>
            <p id="tz-int-msg" class="tz-int-msg" role="status"></p>
          </div>
        </div>
      </div>
    `);
  }

  async function connectIntervalsOAuth() {
    const btn = document.getElementById('tz-iv-oauth-btn');
    if (btn) btn.disabled = true;
    setModalMsg(appText('Öppnar Intervals.icu…'), false);
    try {
      const res = await fetch('/api/intervals/connect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.authorizationUrl) {
        throw new Error(data.error || appText('Kunde inte starta OAuth mot Intervals.icu.'));
      }
      window.location.assign(data.authorizationUrl);
    } catch (err) {
      setModalMsg(err.message || appText('Anslutningen misslyckades.'), true);
      if (btn) btn.disabled = false;
    }
  }

  async function connectIntervalsKey() {
    const keyInput = document.getElementById('tz-iv-apikey');
    const idInput = document.getElementById('tz-iv-athlete');
    const btn = document.getElementById('tz-iv-key-btn');
    const apiKey = (keyInput?.value || '').trim();
    const athleteId = (idInput?.value || '0').trim() || '0';
    if (!apiKey) {
      setModalMsg(appText('Klistra in din API-nyckel först.'), true);
      return;
    }
    if (btn) btn.disabled = true;
    setModalMsg(appText('Verifierar nyckel och hämtar data…'), false);
    try {
      const res = await fetch('/api/intervals/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ apiKey, athleteId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || appText('Kunde inte verifiera API-nyckeln.'));
      await loadIntegrationStatuses();
      await reloadAppViews();
      openIntervalsModal();
      setModalMsg(appText('Ansluten! Första synken körs nu i bakgrunden.'), false);
    } catch (err) {
      setModalMsg(err.message || appText('Fel vid anslutning.'), true);
      if (btn) btn.disabled = false;
    }
  }

  async function syncIntervals() {
    const btn = document.getElementById('tz-iv-sync-btn');
    if (btn) {
      btn.disabled = true;
      btn.textContent = appText('Synkar…');
    }
    setModalMsg(appText('Hämtar pass och hälsodata från Intervals.icu…'), false);
    try {
      const res = await fetch('/api/intervals/sync', { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || appText('Synken misslyckades.'));
      await loadIntegrationStatuses();
      await reloadAppViews();
      setModalMsg(appText`Klart! ${data.activities || 0} pass och ${data.wellnessDays || 0} hälsodagar synkade.`, false);
    } catch (err) {
      setModalMsg(err.message || appText('Synken misslyckades.'), true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = appText('Synka pass och hälsa nu');
      }
    }
  }

  async function disconnectIntervals() {
    const btn = document.getElementById('tz-iv-disconnect-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await fetch('/api/intervals/disconnect', { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || appText('Kunde inte koppla från.'));
      await loadIntegrationStatuses();
      closeModal();
    } catch (err) {
      setModalMsg(err.message || appText('Kunde inte koppla från.'), true);
      if (btn) btn.disabled = false;
    }
  }

  async function importSamsung() {
    const fileInput = document.getElementById('tz-sh-file');
    const btn = document.getElementById('tz-sh-import-btn');
    const file = fileInput?.files?.[0];
    if (!file) {
      setModalMsg(appText('Välj en .zip- eller .csv-fil först.'), true);
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.textContent = appText('Importerar…');
    }
    setModalMsg(appText('Läser Samsung Health-export…'), false);
    try {
      const form = new FormData();
      form.append('file', file);
      const res = await fetch('/api/samsung/import', { method: 'POST', body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || appText('Importen misslyckades.'));
      await loadIntegrationStatuses();
      await reloadAppViews();
      openSamsungModal();
      setModalMsg(appText`Klart! Importerade ${data.activities || 0} pass och ${data.wellnessDays || 0} hälsodagar.`, false);
    } catch (err) {
      setModalMsg(err.message || appText('Importen misslyckades.'), true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = appText('Importera data');
      }
    }
  }

  async function clearSamsung() {
    try {
      const res = await fetch('/api/samsung/clear', { method: 'POST' });
      if (res.ok) await loadIntegrationStatuses();
    } catch (_) {
      // ignoreras
    }
  }

  document.addEventListener('click', event => {
    const overlay = document.getElementById('tz-integration-modal');
    if (overlay && event.target === overlay) {
      closeModal();
      return;
    }
    const trigger = event.target.closest('[data-int-action]');
    if (!trigger) {
      if (event.target.closest('[data-page="settings"]')) {
        loadIntegrationStatuses();
      }
      return;
    }
    const action = trigger.dataset.intAction;
    if (action === 'open-intervals') openIntervalsModal();
    else if (action === 'open-samsung') openSamsungModal();
    else if (action === 'switch-to-intervals') openIntervalsModal();
    else if (action === 'close-modal') closeModal();
    else if (action === 'connect-intervals-oauth') connectIntervalsOAuth();
    else if (action === 'connect-intervals-key') connectIntervalsKey();
    else if (action === 'sync-intervals') syncIntervals();
    else if (action === 'disconnect-intervals') disconnectIntervals();
    else if (action === 'import-samsung') importSamsung();
    else if (action === 'clear-samsung') clearSamsung();
  });

  if (typeof authReady !== 'undefined' && authReady && typeof authReady.then === 'function') {
    authReady.then(() => loadIntegrationStatuses());
  }
})();
