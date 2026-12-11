// Chattrutan på startsidan: ett tomt skal för appens AI-tränare.
// Själva chatten byggs senare; nu visas bara rutan med ett avstängt fält.
// Namnet står på ett ställe (COACH_NAME) så att det är lätt att byta.
(() => {
  const COACH_NAME = 'Yze';
  const root = document.getElementById('st-chat');
  if (!root) return;
  const esc = value => escapeHtml(String(value ?? ''));
  root.innerHTML = appMarkup`
    <header class="ch-head">
      <span class="ch-avatar" aria-hidden="true">${esc(COACH_NAME.slice(0, 1))}<i></i></span>
      <span class="ch-name"><strong>${esc(COACH_NAME)}</strong><small>Din tränare i Trainyze</small></span>
      <span class="ch-soon">Kommer snart</span>
    </header>
    <div class="ch-thread" aria-live="polite">
      <p class="ch-bubble">Hej! Snart kan du fråga mig om ditt pass, din sömn eller din plan, och få svar utifrån din egen data.</p>
    </div>
    <form class="ch-form" onsubmit="return false" aria-label="Skriv till ${esc(COACH_NAME)}">
      <input type="text" class="ch-input" placeholder="Fråga ${esc(COACH_NAME)}…" disabled aria-disabled="true">
      <button type="submit" class="ch-send" disabled aria-label="Skicka">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"
          stroke-linejoin="round" aria-hidden="true"><path d="M5 12h13"/><path d="M13 6l6 6-6 6"/></svg>
      </button>
    </form>`;
  window.TRAINYZE_COACH_NAME = COACH_NAME;
})();
