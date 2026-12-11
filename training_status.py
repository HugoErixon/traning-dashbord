"""Trainyze training status from stored activity and measurement history."""
from datetime import timedelta
from statistics import median

import training_load
from training_load import _day, _number


STATES = {
    'productive': ('Produktiv', 'Konditionstrenden stiger vid en belastning nära din vanliga nivå.'),
    'maintaining': ('Bibehåller', 'Konditionstrenden är stabil vid en belastning nära din vanliga nivå.'),
    'recovery': ('Återhämtning', 'Belastningen är lägre än vanligt under den senaste veckan.'),
    'peaking': ('Formtopp på gång', 'Du har sänkt belastningen inför loppet och konditionstrenden håller i sig.'),
    'strained': ('Ansträngd', 'Din HRV eller vilopuls avviker från din personliga baslinje.'),
    'unproductive': ('Oproduktiv', 'Konditionstrenden sjunker trots en belastning nära din vanliga nivå.'),
    'detraining': ('Tappad träningsform', 'Två lättare veckor sammanfaller med en sjunkande konditionstrend.'),
    'overreaching': ('Mycket hög belastning', 'Belastningen ligger långt över din vanliga nivå samtidigt som återhämtningen visar en försämring.'),
    'building': ('Ökad belastning', 'Belastningen har ökat jämfört med din vanliga nivå.'),
    'insufficient': ('Samlar underlag', 'Fler registrerade pass eller konditionsmätningar behövs för en bedömning.'),
}


def _window(rows, key, today, start, end, minimum):
    by_day = {}
    for row in rows:
        day = _day(row.get('date'))
        value = _number(row.get(key))
        if day and value and start <= (today - day).days <= end:
            by_day[day] = value
    return median(by_day.values()) if len(by_day) >= minimum else None


def _change(rows, key, today, recent, baseline, minimum, samples, invert=False):
    current = _window(rows, key, today, 0, recent - 1, minimum)
    previous = _window(rows, key, today, recent, recent + baseline - 1, samples)
    if current is None or previous is None:
        return None
    return 100 * ((previous / current if invert else current / previous) - 1)


def _load(activities, today):
    periods = [[], [], []]
    for row in activities:
        day = _day(row.get('date'))
        if day is None:
            continue
        age = (today - day).days
        if 0 <= age < 42:
            periods[min(age // 7, 2)].append(row.get('raw') or {})
    if len(periods[2]) < 8:
        return None, None
    max_hr = training_load.estimate_max_hr(activities)

    def _has_tl(raw):
        return ((_number(raw.get('duration')) and _number(raw.get('averageHR')))
                or _number(raw.get('activityTrainingLoad')))

    if all(sum(bool(_has_tl(raw)) for raw in period) >= 0.8 * len(period) for period in periods):
        current, previous, baseline = (
            sum(training_load.compute_activity_load(raw, max_hr=max_hr) for raw in period)
            for period in periods
        )
        return (current / (baseline / 4), previous / (baseline / 4)), 'Aktivitetsbelastning'

    if all(sum(bool(_number(raw.get('duration'))) for raw in period) >= 0.8 * len(period) for period in periods):
        current, previous, baseline = (sum(_number(raw.get('duration')) for raw in period) for period in periods)
        return (current / (baseline / 4), previous / (baseline / 4)), 'Träningstid'

    return None, None


def assess(activities, metrics, health, today, taper=False, forecast=()):
    load, load_label = _load(activities, today)
    predicted = [{'date': row.get('t'), 'half': row.get('half')} for row in forecast]
    fitness = _change(predicted, 'half', today, 14, 28, 3, 5, invert=True)
    fitness_label = 'Trainyzes löpprognos'
    threshold = 2
    if fitness is None:
        fitness = _change(metrics, 'lactate_pace', today, 14, 28, 3, 5, invert=True)
        fitness_label = 'Tröskelfart'
    if fitness is None:
        fitness = _change(metrics, 'vo2max', today, 14, 28, 3, 5)
        fitness_label, threshold = 'VO₂max', 3
    trend = None if fitness is None else 1 if fitness >= threshold else -1 if fitness <= -threshold else 0
    hrv = _change(health, 'hrv_avg', today, 7, 28, 4, 14)
    pulse = _change(health, 'resting_hr', today, 7, 28, 4, 14)
    impaired = (hrv is not None and hrv <= -12) or (pulse is not None and pulse >= 7)
    current, previous = load or (None, None)
    state = 'insufficient'
    if load is not None:
        if impaired:
            state = 'overreaching' if current >= 1.5 and load_label == 'Aktivitetsbelastning' else 'strained'
        elif current < 0.8:
            if taper and previous >= 0.8 and trend in (0, 1) and (hrv is not None or pulse is not None):
                state = 'peaking'
            elif previous < 0.8 and trend == -1:
                state = 'detraining'
            else:
                state = 'recovery'
        elif current >= 1.25:
            state = 'building'
        elif trend is not None:
            state = {-1: 'unproductive', 0: 'maintaining', 1: 'productive'}[trend]
    label, description = STATES[state]
    signals = [
        {'label': load_label or 'Belastning', 'change': round(100 * (current - 1)) if load else None},
        {'label': fitness_label if fitness is not None else 'Kondition', 'change': round(fitness, 1) if fitness is not None else None},
        {'label': 'HRV', 'change': round(hrv, 1) if hrv is not None else None},
        {'label': 'Vilopuls', 'change': round(pulse, 1) if pulse is not None else None},
    ]
    return {'state': state, 'label': label, 'description': description, 'signals': signals}
