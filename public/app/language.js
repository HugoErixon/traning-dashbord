// Mobile display copy. Keep identifiers and user-entered text outside these helpers.
const appLanguage = document.documentElement.lang === 'sv' ? 'sv' : 'en';
const appLocale = appLanguage === 'sv' ? 'sv-SE' : 'en-GB';
const appLanguageHeader = 'X-Trainyze-Language';
const appLanguageCookie = 'trainyze_app_language';

function appInterpolate(message, values) {
  return message.replace(/\{(\d+)\}/g, (placeholder, index) =>
    Number(index) < values.length ? String(values[index]) : placeholder);
}

function appEnglishCopy(part, quote = '') {
  return part.replace(/^(\s*)([\s\S]*?)(\s*)$/, (_, before, message, after) => {
    let translated = window.trainyzeEnglish[message];
    if (translated === undefined) return part;
    if (quote) translated = translated.replaceAll(quote, quote === '"' ? '&quot;' : '&#39;');
    return before + translated + after;
  });
}

function appText(source, ...values) {
  const message = typeof source === 'string'
    ? source
    : source.map((part, index) => part + (index < values.length ? `{${index}}` : '')).join('');
  return appInterpolate(appLanguage === 'en' ? appEnglishCopy(message) : message, values);
}

function appMarkup(source, ...values) {
  if (appLanguage === 'sv') {
    return typeof source === 'string' ? source : String.raw({ raw: source }, ...values);
  }
  const markup = typeof source === 'string'
    ? source
    : source.map((part, index) => part + (index < values.length ? `{${index}}` : '')).join('');
  const translated = markup.replace(/<!--[\s\S]*?-->|<(?:[^<>"']|"[^"]*"|'[^']*')+>|[^<]+/g, part => {
    if (part.startsWith('<!--')) return part;
    if (!part.startsWith('<')) return appEnglishCopy(part);
    return part.replace(/(\s+(?:aria-label|aria-valuetext|alt|placeholder|title|content)\s*=\s*)(["'])(.*?)\2/gis,
      (_, attribute, quote, value) => attribute + quote + appEnglishCopy(value, quote) + quote);
  });
  return appInterpolate(translated, values);
}

function changeAppLanguage(language) {
  if (!['en', 'sv'].includes(language) || language === appLanguage) return;
  const secure = location.protocol === 'https:' ? '; Secure' : '';
  document.cookie = `${appLanguageCookie}=${language}; Path=/app; Max-Age=31536000; SameSite=Lax${secure}`;
  try { sessionStorage.setItem('trainyze:restore-language-settings', '1'); } catch { /* private browsing */ }
  location.reload();
}
