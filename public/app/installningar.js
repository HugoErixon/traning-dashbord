// Inställningar i mobilappen: ett nav (page-prefs) med en lista över områden,
// där varje rad öppnar ett eget rum:
//   Utseende      → page-prefslook     tema: följ systemet, ljust eller mörkt
//   Anslutningar  → page-prefsconnect  Garmin, Strava, Intervals.icu, Samsung Health, Google Kalender
//   Notiser       → page-prefsnotify   notiser på den här enheten
//   Mål och profil→ settings           löparprofilen (befintlig sida)
//   Verktyg       → page-prefstools    uppdatera data, klimat, användare, AI Control
//   Konto         → page-prefsaccount  inloggning och utloggning
//
// Korten för anslutningar, notiser, verktyg och konto finns redan på profilsidan
// (index.html) med all sin logik i app.js. De flyttas hit en gång när sidan
// laddas, så att id:n och data-action fungerar precis som förut.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => escapeHtml(String(value ?? ''));

  // ─── Flytta in de befintliga korten i rummen ──────────────────

  function adopt() {
    const settings = $('page-settings');
    if (!settings) return;
    const grid = settings.querySelector('.integration-grid');
    const push = grid?.querySelector('.integration-push');
    const connectSection = grid?.closest('.settings-section');
    const tools = settings.querySelector('.settings-tools');
    const account = settings.querySelector('.settings-account-card');

    if (push) $('ps-notify-slot')?.appendChild(push);
    if (grid) $('ps-connect-slot')?.appendChild(grid);
    if (connectSection) {
      const summary = connectSection.querySelector('#settings-connection-summary');
      if (summary) $('ps-connect-summary')?.appendChild(summary);
      connectSection.remove();
    }
    if (tools) {
      // Dag/natt bor nu under Utseende, och Mitt mål under Mål och profil.
      tools.querySelector('#theme-toggle')?.setAttribute('hidden', '');
      tools.querySelector('#rp-goal-shortcut')?.setAttribute('hidden', '');
      const links = tools.querySelector('.settings-link-grid');
      if (links) $('ps-tools-slot')?.appendChild(links);
      tools.remove();
    }
    if (account) $('ps-account-slot')?.appendChild(account);
    // Profilsidans flikar döljer delar med profile-pane-hidden; i rummen gäller inte det.
    for (const el of [grid, push, account]) el?.classList.remove('profile-pane-hidden');

    // Fliken Inställningar på profilsidan leder hit i stället.
    // (Fliken Inställningar på profilsidan är borttagen; Inställningar nås från menyn.)
  }

  // ─── Utseende ─────────────────────────────────────────────────

  function themeChoice() {
    const forced = document.documentElement.getAttribute('data-theme');
    return forced === 'light' || forced === 'dark' ? forced : 'system';
  }
  const THEME_TEXT = { system: appText('Följer telefonen'), light: appText('Ljust'), dark: appText('Mörkt') };

  function setTheme(choice) {
    if (choice === 'system') {
      document.documentElement.removeAttribute('data-theme');
      try { localStorage.removeItem('trainyze:theme'); } catch { /* privat läge */ }
      renderThemeToggle();
    } else {
      applyTheme(choice);
    }
    renderLook();
    renderHub();
  }

  function renderLook() {
    const root = $('ps-look');
    if (!root) return;
    const choice = themeChoice();
    const option = (key, label, sub) => `<button type="button" class="ps-theme" data-ps-theme="${key}" aria-pressed="${choice === key}">
        <span class="ps-theme-preview" data-preview="${key}"><i></i><i></i><i></i></span>
        <b>${label}</b><small>${sub}</small></button>`;
    root.innerHTML = appMarkup`<section class="sd-card">
        <h3 class="sd-title">Tema</h3>
        <div class="ps-themes">
          ${option('system', appText('Automatiskt'), appText('Som telefonen'))}
          ${option('light', appText('Ljust'), appText('Dagläge'))}
          ${option('dark', appText('Mörkt'), appText('Nattläge'))}
        </div>
        <p class="ps-note">Automatiskt byter mellan ljust och mörkt när telefonen gör det. Valet sparas på den här enheten.</p>
      </section>`;
  }

  document.addEventListener('click', event => {
    const btn = event.target.closest('[data-ps-theme]');
    if (btn) setTheme(btn.dataset.psTheme);
    const language = event.target.closest('[data-ps-language]');
    if (language) changeAppLanguage(language.dataset.psLanguage);
  });
  window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { renderLook(); });

  // ─── Navet ────────────────────────────────────────────────────

  const ICONS = {
    look: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/>',
    language: '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    connect: '<path d="M9 7H7a5 5 0 0 0 0 10h2M15 7h2a5 5 0 0 1 0 10h-2M8 12h8"/>',
    notify: '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    tools: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
    account: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  };

  function row(key, page, title, value, tone) {
    return `<button type="button" class="ps-row" data-action="goto" data-page="${page}" data-ps="${key}">
        <span class="ps-icon" data-ps-tone="${tone}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[key]}</svg></span>
        <span class="ps-row-text"><b>${esc(title)}</b>${value ? `<small>${esc(value)}</small>` : ''}</span>
        <span class="ps-chev" aria-hidden="true">›</span>
      </button>`;
  }

  function text(id) { return ($(id)?.textContent || '').replace(/\s+/g, ' ').trim(); }

  function renderHub() {
    const root = $('ps-hub');
    if (!root) return;
    const name = currentUsername
      ? currentUsername.charAt(0).toUpperCase() + currentUsername.slice(1)
      : appText('Ditt konto');
    root.innerHTML = appMarkup`
      <section class="sd-card ps-me">
        <span class="ps-avatar" aria-hidden="true">${esc(name.slice(0, 1).toUpperCase())}</span>
        <span class="ps-me-text"><b>${esc(name)}</b><small>Inloggad i Trainyze</small></span>
      </section>
      <div class="ps-group">
        ${row('look', 'prefslook', appText('Utseende'), THEME_TEXT[themeChoice()], 'blue')}
        ${row('language', 'prefslanguage', appText('Språk'), appLanguage === 'sv' ? 'Svenska' : 'English', 'blue')}
        ${row('connect', 'prefsconnect', appText('Anslutningar'), text('settings-connection-summary') || appText('Garmin, Strava och fler'), 'green')}
        ${row('notify', 'prefsnotify', appText('Notiser'), text('settings-push-state') || appText('Påminnelser och varningar'), 'red')}
      </div>
      <div class="ps-group">
        ${row('profile', 'profile', appText('Mål och profil'), appText('Mål, önskemål, puls- och fartzoner'), 'amber')}
        ${row('tools', 'prefstools', appText('Verktyg'), appText('Uppdatera data, klimat och mer'), 'muted')}
        ${row('account', 'prefsaccount', appText('Konto'), appText('Inloggning och utloggning'), 'muted')}
      </div>
      <p class="ps-version">Trainyze · version ${esc(window.TRAINYZE_ASSET_VERSION || '')}</p>`;
  }

  // ─── Laddning ─────────────────────────────────────────────────

  window.loadPrefs = id => {
    if (id === 'prefs') { renderHub(); loadSettingsPage().then(renderHub, () => {}); refreshPushUi().then(renderHub, () => {}); }
    if (id === 'prefslook') renderLook();
    if (id === 'prefsconnect') loadSettingsPage();
    if (id === 'prefsnotify') refreshPushUi();
    if (id === 'prefsaccount') renderSettingsPage?.();
  };

  const version = document.querySelector('script[src*="installningar.js"]')?.src.match(/v=([^&]+)/)?.[1];
  if (version) window.TRAINYZE_ASSET_VERSION = version;
  adopt();
  for (const button of document.querySelectorAll('[data-ps-language]')) {
    button.setAttribute('aria-pressed', String(button.dataset.psLanguage === appLanguage));
  }
  authReady.then(() => {
    try {
      if (sessionStorage.getItem('trainyze:restore-language-settings') !== '1') return;
      sessionStorage.removeItem('trainyze:restore-language-settings');
    } catch { return; }
    goto('prefs');
    requestAnimationFrame(() => goto('prefslanguage'));
    updatePushLanguage().catch(() => {});
  });
})();
