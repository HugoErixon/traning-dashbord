// Appens skal i mobilappen: menyn under profilknappen uppe till höger.
// Ett tryck på gubben fäller ned en liten meny med Profil och Inställningar.
// Ett tryck utanför, Escape eller ett sidbyte stänger den.
(() => {
  const btn = document.querySelector('.topbar-profile');
  if (!btn) return;
  btn.removeAttribute('data-action');
  btn.setAttribute('aria-haspopup', 'menu');
  btn.setAttribute('aria-expanded', 'false');
  btn.setAttribute('aria-controls', 'profile-menu');

  const ICON = {
    profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1"/>',
  };
  const item = (tab, label, sub, icon) => `<button type="button" role="menuitem" data-profile-menu="${tab}">
      <span class="pm-icon"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[icon]}</svg></span>
      <span class="pm-text"><strong>${label}</strong><small>${sub}</small></span>
    </button>`;

  const menu = document.createElement('div');
  menu.className = 'profile-menu';
  menu.id = 'profile-menu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  menu.innerHTML = item('runner', 'Profil', 'Löparprofil, mål och fysiologi', 'profile')
    + item('settings', 'Inställningar', 'Anslutningar, notiser och konto', 'settings');
  btn.closest('.topbar-actions')?.appendChild(menu);

  function setOpen(open) {
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
    btn.classList.toggle('is-open', open);
    if (open) menu.querySelector('button')?.focus({ preventScroll: true });
  }

  btn.addEventListener('click', event => {
    event.stopPropagation();
    setOpen(menu.hidden);
  });

  menu.addEventListener('click', event => {
    const choice = event.target.closest('[data-profile-menu]');
    if (!choice) return;
    event.stopPropagation();
    setOpen(false);
    if (choice.dataset.profileMenu === 'settings') {
      goto('prefs');
    } else {
      goto('settings');
      setProfileTab(choice.dataset.profileMenu);
    }
    window.scrollTo(0, 0);
  });

  document.addEventListener('click', event => {
    if (!menu.hidden && !menu.contains(event.target)) setOpen(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !menu.hidden) { setOpen(false); btn.focus(); }
  });
  window.addEventListener('scroll', () => { if (!menu.hidden) setOpen(false); }, { passive: true });
})();
