"""Plan styles: different ways to fill the same season toward the same goal.

The season frame (season_plan.py) decides phases, weekly volume and the long run.
A style decides how each week is filled: how many days, how many quality
sessions and which kinds. Every style keeps the engine's guard rails (80/20,
spacing between hard days, Daniels' caps per session, lighter recovery weeks).

Pure and deterministic. No style chosen = the engine's old behaviour, driven by
the runner profile (training_engine.QUALITY_BY_LEVEL).
"""

from itertools import combinations

import training_engine

CACHE_KEY = 'plan-style:v1'

# days = (min, max, default when the profile says nothing).
# quality = sessions per week besides the long run, in base/specific.
# kinds = None → the engine's own order for the distance and phase.
STYLES = {
    'few': {
        'label': 'Lite tid',
        'short': '3–4 dagar · 1 kvalitet',
        'text': 'Ett kvalitetspass och ett långpass i veckan, resten lugnt. För dig som har '
                'mycket annat i livet eller är ny.',
        'days': (3, 4, 4), 'quality': 1, 'kinds': None,
    },
    'classic': {
        'label': 'Två kvalitet',
        'short': '4–5 dagar · 2 kvalitet',
        'text': 'Två kvalitetspass och ett långpass i veckan: ett tröskelpass och ett '
                'intervallpass (Daniels). Det vanliga upplägget för ett tidsmål.',
        'days': (4, 5, 5), 'quality': 2,
        'kinds': {'base': ['threshold', 'vo2', 'hills'],
                  'specific': ['threshold', 'race_pace', 'vo2'],
                  'sharpen': ['race_pace', 'vo2'],
                  'taper': ['race_pace', 'speed'],
                  'race': ['race_pace']},
    },
    'daily': {
        'label': 'Varje dag',
        'short': '6–7 dagar · 2 kvalitet',
        'text': 'Spring nästan varje dag, men kortare och lugnare. Två kvalitetspass och ett '
                'långpass, samma veckovolym fördelad på fler dagar.',
        'days': (6, 7, 6), 'quality': 2, 'kinds': None, 'min_easy': 3.0, 'km_per_quality': 20,
    },
    'threshold': {
        'label': 'Norsk tröskel',
        'short': '5–6 dagar · 3 sub-tröskel',
        'text': 'Mycket kontrollerad tröskel i korta drag (norska modellen) i stället för '
                'VO2-intervaller. Tre sub-tröskelpass i uppbyggnaden. Kräver vana.',
        'days': (5, 6, 6), 'quality': 3, 'km_per_quality': 13,
        'kinds': {'base': ['subt_short', 'subt_long', 'subt_short'],
                  'specific': ['subt_long', 'subt_short', 'race_pace'],
                  'sharpen': ['race_pace', 'subt_short', 'subt_long'],
                  'taper': ['race_pace', 'subt_short'],
                  'race': ['race_pace']},
    },
}
ORDER = ('few', 'classic', 'daily', 'threshold')
# Ett kvalitetspass är 7–10 km med uppvärmning. Under ungefär 15 km per pass
# och vecka går 80/20 inte ihop, så låg volym ger färre pass än upplägget säger.
# Sub-tröskel sliter mindre och klarar 13 km per pass (norska modellen). Varje
# dag behöver 20: annars äter kvalitetspassen upp km som de lugna dagarna behöver.
KM_PER_QUALITY = 15
# Used when the athlete has not picked one and it must be named.
SUGGEST_BY_LEVEL = {'new': 'few', 'recreational': 'classic', 'experienced': 'classic',
                    'competitive': 'threshold', '': 'classic'}


def valid(key):
    return key in STYLES


def catalogue(selected=None, experience=''):
    """The choices as the app shows them."""
    return {
        'selected': selected if valid(selected) else None,
        'suggested': SUGGEST_BY_LEVEL.get(experience or '', 'classic'),
        'styles': [{'key': k, 'label': STYLES[k]['label'], 'short': STYLES[k]['short'],
                    'text': STYLES[k]['text'], 'days': list(STYLES[k]['days'][:2]),
                    'quality': STYLES[k]['quality']} for k in ORDER],
    }


def _circ_gap(a, b):
    d = abs(a - b)
    return min(d, 7 - d)


def _spread(pool, n, keep):
    """n days out of `pool`, always with `keep`, as evenly spread as possible."""
    rest = [d for d in pool if d != keep]
    best, best_key = None, None
    for combo in combinations(rest, n - 1):
        days = sorted(combo + (keep,))
        gaps = [_circ_gap(a, b) for a, b in zip(days, days[1:] + days[:1])]
        key = (min(gaps), -max(gaps), -sum(days))
        if best_key is None or key > best_key:
            best, best_key = days, key
    return best


def run_days(key, profile):
    """(days, long run day) for a style, starting from the athlete's own days.

    Inside the style's range the profile's days are used as they are. Too many
    days: the best spread subset that keeps the long run day. Too few: days are
    added from the engine's default pattern, since picking the style is the
    athlete saying they want to run that often."""
    lo, hi, default = STYLES[key]['days']
    profile = profile or {}
    days = sorted(set(profile.get('preferredDays') or []))
    long_day = profile.get('longRunDay')
    if lo <= len(days) <= hi:
        chosen = days
    else:
        n = min(hi, max(lo, len(days) or default))
        if len(days) > n:
            keep = long_day if long_day in days else (6 if 6 in days else days[-1])
            chosen = _spread(days, n, keep)
        else:
            chosen = list(days)
            for d in training_engine.DEFAULT_DAYS[n] + list(range(7)):
                if len(chosen) >= n:
                    break
                if d not in chosen:
                    chosen.append(d)
            chosen = sorted(chosen)
    if long_day not in chosen:
        long_day = 6 if 6 in chosen else chosen[-1]
    return chosen, long_day


def profile_for(key, profile):
    """The runner profile with the style's days. Without a style it is unchanged."""
    if not valid(key):
        return profile
    days, long_day = run_days(key, profile)
    # sessionsPerWeek = days: the engine's double threshold needs ≥ 9 and stays off.
    return {**(profile or {}), 'preferredDays': days, 'longRunDay': long_day,
            'sessionsPerWeek': len(days)}


def quality_count(key, target_km):
    """Kvalitetspass per vecka för upplägget vid den här volymen."""
    per = STYLES[key].get('km_per_quality', KM_PER_QUALITY)
    return max(1, min(STYLES[key]['quality'], int(float(target_km or 0) // per)))


def engine_options(key, frame):
    """Keyword arguments for training_engine.build_week() for one season week."""
    if not valid(key):
        return {}
    style = STYLES[key]
    options = {'quality': quality_count(key, frame.get('targetKm')),
               'kinds': (style['kinds'] or {}).get(frame['phase'])}
    if style.get('min_easy'):
        options['min_easy'] = style['min_easy']
    return options
