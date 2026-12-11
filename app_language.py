"""Language selection and display copy for the Trainyze mobile app."""
import json
import re
from functools import lru_cache
from pathlib import Path

DEFAULT_LANGUAGE = 'en'
LANGUAGE_COOKIE = 'trainyze_app_language'
LANGUAGE_HEADER = 'X-Trainyze-Language'
CATALOG = Path(__file__).resolve().parent / 'public/app/locales/en.json'

# Match text separately from markup. Attribute values such as IDs, form values,
# actions, and URLs must stay identical in both languages.
MARKUP = re.compile(
    r'<!--[\s\S]*?-->|<(?:(?:script|style)\b[^>]*>[\s\S]*?</(?:script|style)>'
    r'|(?:[^<>"\']|"[^"]*"|\'[^\']*\')+)>|[^<]+',
    re.IGNORECASE,
)
DISPLAY_ATTRIBUTE = re.compile(
    r'(\s+(?:aria-label|aria-valuetext|alt|placeholder|title|content)\s*=\s*)(["\'])(.*?)\2',
    re.IGNORECASE | re.DOTALL,
)


def app_language(value):
    return 'sv' if value == 'sv' else DEFAULT_LANGUAGE


@lru_cache(maxsize=1)
def english_messages():
    return json.loads(CATALOG.read_text(encoding='utf-8'))


def clear_catalog_cache():
    english_messages.cache_clear()
    _message_patterns.cache_clear()


def _translate_markup_text(text, quote=''):
    match = re.fullmatch(r'(\s*)(.*?)(\s*)', text, re.DOTALL)
    leading, value, trailing = match.groups()
    translated = english_messages().get(value, value)
    if translated != value and quote:
        translated = translated.replace(quote, '&quot;' if quote == '"' else '&#39;')
    return leading + translated + trailing


def translate_markup(markup):
    def translate_part(match):
        part = match.group()
        if part.lower().startswith(('<!--', '<script', '<style')):
            return part
        if part.startswith('<'):
            return DISPLAY_ATTRIBUTE.sub(
                lambda attr: attr[1] + attr[2] + _translate_markup_text(attr[3], attr[2]) + attr[2], part
            )
        return _translate_markup_text(part)

    return MARKUP.sub(translate_part, markup)


def render_app_html(html, language):
    html = html.replace('<html lang="sv">', f'<html lang="{language}">', 1)
    return translate_markup(html) if language == 'en' else html


def catalog_script():
    return 'window.trainyzeEnglish = Object.assign(Object.create(null), ' + json.dumps(
        english_messages(), ensure_ascii=True
    ) + ');\n'


def render_manifest(manifest, language):
    manifest = json.loads(manifest)
    manifest['lang'] = language
    if language == 'sv':
        manifest['description'] = 'Dagens träning, plan och återhämtning i fickan.'
    return json.dumps(manifest, ensure_ascii=False)


# Only display fields are eligible. Identifiers, names, imported workouts and
# free text entered by the athlete must retain their original values.
DISPLAY_FIELDS = frozenset({
    'label', 'description', 'headline', 'message', 'reason',
    'summary', 'verdictLabel', 'statusLabel', 'sourceLabel', 'phaseLabel', 'levelLabel',
    'focus', 'guidance', 'recommendation', 'subtitle', 'explanation', 'advice',
    'aim', 'purpose', 'reasons', 'warnings', 'execution', 'rpe', 'tips', 'fueling',
    'interpretation', 'assumptions', 'short', 'loadNote', 'paceNote',
})
GENERATED_ROUTES = frozenset({
    '/api/training-library', '/api/training-plan/preview', '/api/strength/program',
    '/api/training-plan/skeleton', '/api/plan-style',
    '/api/season-plan', '/api/season-plan/rebuild', '/api/physiology', '/api/fitness-metrics',
    '/api/endurance-score', '/api/weekly-report',
    '/api/today', '/api/adaptive-plan/today', '/api/adaptive-plan/checkin',
    '/api/training-status', '/api/intensity', '/api/session-verdict', '/api/strain',
    '/api/overview', '/api/analysis', '/api/race-predictor', '/api/health',
    '/api/health/stress-history', '/api/vdot', '/api/niggles', '/api/training-paces',
    '/api/training-plan/apply', '/api/register', '/api/forgot-password', '/api/reset-password',
})
GENERATED_CONTENT = frozenset({
    '/api/training-library', '/api/training-plan/preview', '/api/strength/program',
    '/api/training-plan/skeleton', '/api/plan-style',
    '/api/season-plan', '/api/season-plan/rebuild', '/api/weekly-report', '/api/physiology',
})
GENERATED_FIELDS = frozenset({'title', 'detail', 'text', 'note', 'notes', 'body', 'tip', 'why', 'rules'})
TODAY_ROUTES = frozenset({'/api/today', '/api/adaptive-plan/today', '/api/adaptive-plan/checkin'})
PLACEHOLDER = re.compile(r'\{(\d+)\}')


@lru_cache(maxsize=1)
def _message_patterns():
    patterns = {}
    for source, translated in english_messages().items():
        if not PLACEHOLDER.search(source):
            continue
        parts = PLACEHOLDER.split(source)
        prefix = parts[0].split(' ', 1)[0]
        if len(prefix) < 2 or '<' in source:
            continue
        pattern = re.escape(parts[0])
        for index, suffix in zip(parts[1::2], parts[2::2]):
            pattern += f'(?P<v{index}>[^\n]*?)' + re.escape(suffix)
        patterns.setdefault(prefix, []).append((re.compile(pattern), translated))
    return patterns


def english_text(text):
    messages = english_messages()
    if text in messages:
        return messages[text]
    for pattern, translated in _message_patterns().get(text.split(' ', 1)[0], ()):
        match = pattern.fullmatch(text)
        if match:
            return PLACEHOLDER.sub(lambda token: match[f'v{token[1]}'], translated)
    return text


def localized(language, source, *values):
    if language == 'en':
        source = english_messages().get(source, source)
    return source.format(*values) if values else source


def english_push_body(body):
    parts = []
    for part in body.split(' · '):
        part = re.sub(r'(?<=\d),(?=\d)', '.', part)
        part = re.sub(r'^Sov (\d+(?:\.\d+)?) h', r'Slept \1 h', part)
        part = re.sub(r'\b[Bb]eredskap (\d+/100)', r'readiness \1', part)
        part = re.sub(r'^(\d+) pass\b', r'\1 workouts', part)
        part = re.sub(r'(?<= km) totalt\b', ' total', part)
        parts.append(english_text(part))
    return ' · '.join(parts)


def _generated_workout_text(text):
    translated = english_text(text)
    if translated != text:
        return translated
    if ' · ' in text:
        return ' · '.join(_generated_workout_text(part) for part in text.split(' · '))
    if text.startswith('Syfte: '):
        return 'Purpose: ' + english_text(text.removeprefix('Syfte: '))
    for source in ('Sub-tröskel', 'Långa tröskeldrag', 'Tröskel', 'Intervaller', 'Kort fartpass',
                   'Dubbeltröskel PM', 'Dubbeltröskel AM'):
        if text.startswith((source + ' ', source + ':')):
            return english_text(source) + _generated_workout_text(text[len(source):])
    # These are fragments the workout engine appends after formatting the numbers.
    for source in ('puls under', 'puls', 'återhämtning', 'lugnt', 'stegringar', 'jämnt och lugnt'):
        text = re.sub(r'(?<!\w)' + source + r'(?!\w)', lambda _: english_text(source), text)
    return re.sub(r'(?<=\d),(?=\d)', '.', text)


def translate_api(payload, path, status):
    fields = DISPLAY_FIELDS if path in GENERATED_ROUTES else frozenset()
    if path in GENERATED_CONTENT:
        fields |= GENERATED_FIELDS
    if status >= 400:
        fields |= {'error', 'message'}
    if not fields and path != '/api/plan':
        return payload

    def visit(value, key=None):
        if isinstance(value, dict):
            result = {name: visit(item, name) for name, item in value.items()}
            if value.get('ai_note') == 'Trainyze planmotor':
                for field in ('title', 'detail'):
                    if isinstance(value.get(field), str):
                        result['display' + field.title()] = _generated_workout_text(value[field])
            elif path in TODAY_ROUTES and key in (None, 'decision') and isinstance(value.get('detail'), str):
                result['detail'] = english_text(value['detail'])
            if path == '/api/niggles' and isinstance(value.get('label'), str) and key == 'areas':
                result['sourceLabel'] = value['label']
            return result
        if isinstance(value, list):
            return [visit(item, key) for item in value]
        if not isinstance(value, str) or key not in fields:
            return value
        if path in GENERATED_CONTENT and key in ('title', 'detail', 'text'):
            return _generated_workout_text(value)
        return english_text(value)

    return visit(payload)
