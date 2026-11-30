// Snabb data: appen visar senast hämtade data direkt och uppdaterar i bakgrunden.
//
// Varje GET mot /api/ sparas i webbläsarens Cache Storage (en cache per
// användare). Nästa gång samma adress efterfrågas svarar den sparade datan
// direkt, och en ny hämtning går till servern samtidigt. Är svaret annorlunda
// sparas det och sidan som visas ritas om med den nya datan. Knappen "ladda om"
// i topbaren snurrar så länge bakgrundshämtningar pågår.
//
// Undantag, som alltid går till servern:
// - inloggning, anslutningar och annat som inte är data (SKIP), och klimatet,
//   som är livedata där sensorernas ålder ändrar svaret varje gång,
// - adresser med refresh=1 och svar med `refreshing: true` (de pollas),
// - de första sekunderna efter en ändring (POST/PUT/PATCH/DELETE), så att
//   en sida som laddas om efter att man sparat något visar det nya direkt.
//
// Service workern (sw.js) cachar fortfarande ingenting: den här cachen visar
// aldrig gammal data utan att samtidigt hämta ny. performLogout() tömmer den.
(() => {
  if (!('caches' in window)) return;

  const PREFIX = 'trainyze-data:';
  const FRESH_MS = 10_000;       // ett svar så här nytt används utan att fråga servern igen
  const MAX_AGE_MS = 7 * 86400_000;
  const AFTER_WRITE_MS = 15_000; // efter en ändring hämtas allt från servern först
  const SKIP = /^\/api\/(session|login|logout|register|forgot-password|reset-password|garmin|strava\/(connect|callback|disconnect)|intervals\/(connect|callback|disconnect)|calendar\/(auth|callback|connect)|push|sync|refresh|assistant|climate)/;

  const networkFetch = window.fetch;
  let lastWrite = 0;
  let pending = 0;
  let rerenderTimer = null;

  const cacheName = () => PREFIX + (typeof currentUsername === 'string' && currentUsername ? currentUsername : 'anon');

  function cacheable(url, method, options) {
    if (method !== 'GET' || options?.cache === 'no-store') return false;
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) return false;
    if (SKIP.test(url.pathname) || url.searchParams.get('refresh') === '1') return false;
    return true;
  }

  function busy(delta) {
    pending = Math.max(0, pending + delta);
    const btn = document.getElementById('topbar-refresh');
    if (btn && !btn.disabled) btn.classList.toggle('is-busy', pending > 0);
  }

  // Ritar om sidan som visas med den nya datan. Hoppar över medan man skriver
  // eller har en ruta öppen; då syns den nya datan nästa gång sidan öppnas.
  function rerender() {
    clearTimeout(rerenderTimer);
    rerenderTimer = setTimeout(() => {
      const active = document.activeElement;
      if (active && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return;
      if (document.querySelector('dialog[open], .activity-overlay.is-open')) return;
      const id = document.querySelector('.page.active')?.id?.replace(/^page-/, '');
      if (!id || typeof goto !== 'function') return;
      const y = window.scrollY;
      const scrollTo = window.scrollTo;
      window.scrollTo = () => {};  // goto() hoppar annars upp till toppen
      try { goto(id); } finally { window.scrollTo = scrollTo; }
      if (window.scrollY !== y) scrollTo.call(window, 0, y);
    }, 250);
  }

  async function store(cache, key, response) {
    const text = await response.clone().text();
    try {
      if (JSON.parse(text)?.refreshing) return null;
    } catch { return null; }
    const headers = new Headers(response.headers);
    headers.set('X-Trainyze-Cached-At', String(Date.now()));
    await cache.put(key, new Response(text, { status: response.status, headers }));
    return text;
  }

  async function fromNetwork(cache, key, input, options) {
    const response = await networkFetch(input, options);
    if (response.ok) await store(cache, key, response).catch(() => {});
    return response;
  }

  async function revalidate(cache, key, input, options, oldText) {
    busy(1);
    try {
      const response = await networkFetch(input, options);
      if (!response.ok) return;
      const text = await store(cache, key, response);
      if (text !== null && text !== oldText) rerender();
    } catch {
      // Ingen kontakt: den sparade datan får stå kvar.
    } finally {
      busy(-1);
    }
  }

  window.fetch = async (input, options = {}) => {
    const method = String(options.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (method !== 'GET' && url.pathname.startsWith('/api/')) {
      lastWrite = Date.now();
      const response = await networkFetch(input, options);
      lastWrite = Date.now();
      return response;
    }
    if (!cacheable(url, method, options)) return networkFetch(input, options);
    try {
      await authReady;  // cachen är per användare
      const cache = await caches.open(cacheName());
      const key = url.pathname + url.search;
      if (Date.now() - lastWrite < AFTER_WRITE_MS) return await fromNetwork(cache, key, input, options);
      const hit = await cache.match(key);
      const age = hit ? Date.now() - Number(hit.headers.get('X-Trainyze-Cached-At') || 0) : Infinity;
      if (!hit || age > MAX_AGE_MS) return await fromNetwork(cache, key, input, options);
      if (age > FRESH_MS) revalidate(cache, key, input, options, await hit.clone().text());
      return hit;
    } catch {
      return networkFetch(input, options);
    }
  };

  window.clearDataCache = async () => {
    try {
      for (const name of await caches.keys()) if (name.startsWith(PREFIX)) await caches.delete(name);
    } catch { /* inget att tömma */ }
  };
})();
