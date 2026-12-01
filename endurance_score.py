"""Klockoberoende Uthållighetspoäng (Endurance Score) för Trainyze.

Beräknas uteslutande från universell träningsdata som alla träningsklockor ger
(varaktighet, snittpuls, maxpuls, aktivitetstyp och effektiv VO₂max) — utan
Garmins egna poäng eller Firstbeat-mått.

Fyra delar bygger totalpoängen (2 000–12 000):
1. Senaste 90 dagarnas uthållighetsbelastning (Banister TRIMP × längdfaktor,
   exponentiellt viktad med halveringstid 35 dagar).
2. Aerob kapacitet (effektiv VO₂max / VDOT från `fitness_metrics`).
3. Långpass & sammanhängande pass (≥ 60 min senaste 90 dagarna).
4. Kontinuitet (antal aktiva veckor av de senaste 12 veckorna).

Ren Python utan databas, nätverk eller AI-anrop.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import math

import training_load


TIERS = (
    (5100, 'recreational', 'Motionär'),
    (5800, 'intermediate', 'Mellannivå'),
    (6600, 'trained', 'Tränad'),
    (7500, 'well_trained', 'Vältränad'),
    (8600, 'expert', 'Expert'),
    (9800, 'superior', 'Överlägsen'),
    (None, 'elite', 'Elit'),
)

WINDOW_DAYS = 90
MIN_ACTIVITIES = 3
MIN_DURATION_SEC = 600
LONG_SESSION_MIN = 60.0
LOAD_DECAY_DAYS = 35.0
LONG_DECAY_DAYS = 45.0
DAY_WEIGHT_SUM = sum(math.exp(-age / LOAD_DECAY_DAYS) for age in range(WINDOW_DAYS))


def _day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _num(value):
    if value is None or isinstance(value, bool) or value == '':
        return None
    try:
        out = float(value)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def _clamp(val, lo, hi):
    return max(lo, min(hi, val))


def _sport_group(raw, act):
    type_key = str(
        (raw.get('activityType') or {}).get('typeKey')
        or act.get('type')
        or raw.get('type')
        or ''
    ).lower()
    if 'run' in type_key:
        return 'running', 'Löpning'
    if 'cycl' in type_key or 'bik' in type_key or 'ride' in type_key:
        return 'cycling', 'Cykling'
    if 'strength' in type_key or 'weight' in type_key:
        return 'strength', 'Styrka'
    if 'hockey' in type_key:
        return 'hockey', 'Ishockey'
    if 'ski' in type_key:
        return 'skiing', 'Skidor'
    if 'swim' in type_key:
        return 'swimming', 'Simning'
    if 'walk' in type_key or 'hik' in type_key:
        return 'walking', 'Promenad'
    return 'other', 'Övrigt'


def _duration_factor(dur_min):
    if dur_min < 45.0:
        return 1.0
    if dur_min <= 90.0:
        return 1.0 + 0.25 * (dur_min - 45.0) / 45.0
    return 1.25 + 0.30 * min(1.0, (dur_min - 90.0) / 90.0)


def _classify(score):
    for upper, key, label in TIERS:
        if upper is None or score < upper:
            return key, label
    return 'elite', 'Elit'


def _score_on(day, entries, vo2):
    start = day - timedelta(days=WINDOW_DAYS - 1)
    daily_credit = defaultdict(float)
    long_hours = 0.0
    long_count = 0
    week_counts = defaultdict(int)
    week_mins = defaultdict(float)
    recent_count = 0

    for item in entries:
        d = item['date']
        if not (start <= d <= day):
            continue
        recent_count += 1
        age = (day - d).days
        daily_credit[d] += item['credit']
        if item['durMin'] >= LONG_SESSION_MIN:
            long_count += 1
            long_hours += (min(item['durMin'], 240.0) / 60.0) * math.exp(-age / LONG_DECAY_DAYS)
        if age < 84:
            week_idx = age // 7
            week_counts[week_idx] += 1
            week_mins[week_idx] += item['durMin']

    weighted_credit = sum(
        credit * math.exp(-(day - d).days / LOAD_DECAY_DAYS)
        for d, credit in daily_credit.items()
    )
    avg_daily_credit = weighted_credit / DAY_WEIGHT_SUM
    active_weeks = sum(
        1 for w in range(12)
        if week_counts[w] >= 2 or week_mins[w] >= 90.0
    )

    vo2_eff = _num(vo2) if _num(vo2) is not None else 45.0
    load_pts = 4200.0 * (1.0 - math.exp(-avg_daily_credit / 75.0))
    vo2_pts = 3200.0 * _clamp((vo2_eff - 25.0) / 55.0, 0.0, 1.0)
    long_pts = 1600.0 * (1.0 - math.exp(-long_hours / 10.0))
    consistency_pts = 800.0 * (active_weeks / 12.0)

    total = int(_clamp(round(2500.0 + load_pts + vo2_pts + long_pts + consistency_pts), 2000, 12000))
    return {
        'score': total,
        'recentCount': recent_count,
        'activeWeeks': active_weeks,
        'longSessionsCount': long_count,
        'components': {
            'load': round(load_pts),
            'vo2': round(vo2_pts),
            'longSessions': round(long_pts),
            'consistency': round(consistency_pts),
        },
    }


def _vo2_for_day(day, default_vo2, vo2_by_date):
    if not vo2_by_date:
        return default_vo2
    iso = day.isoformat()
    if iso in vo2_by_date:
        return vo2_by_date[iso]
    best = None
    best_dist = None
    for k, val in vo2_by_date.items():
        kd = _day(k)
        if not kd or kd > day:
            continue
        dist = (day - kd).days
        if dist <= 21 and (best_dist is None or dist < best_dist):
            best = val
            best_dist = dist
    return best if best is not None else default_vo2


def compute(
    activities,
    today,
    vo2max=None,
    rhr=50.0,
    max_hr=None,
    history_days=90,
    vo2_by_date=None,
):
    """Beräkna klockoberoende Uthållighetspoäng (Endurance Score) från universell data."""
    today = _day(today) or date.today()
    rhr_val = _num(rhr)
    if rhr_val is None or not (30 <= rhr_val <= 110):
        rhr_val = 50.0

    max_hr_val = _num(max_hr)
    if max_hr_val is None or not (120 <= max_hr_val <= 225):
        max_hr_val = training_load.estimate_max_hr(activities)

    entries = []
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        raw = act.get('raw') if isinstance(act.get('raw'), dict) else act
        d = _day(act.get('date') or raw.get('startTimeLocal'))
        dur_sec = _num(raw.get('duration') if raw.get('duration') is not None else act.get('duration'))
        if not d or not dur_sec or dur_sec < MIN_DURATION_SEC:
            continue
        # Strippa Garmins proprietära activityTrainingLoad så uträkningen alltid är klockoberoende.
        clean_raw = {k: v for k, v in raw.items() if k != 'activityTrainingLoad'}
        if 'duration' not in clean_raw:
            clean_raw['duration'] = dur_sec
        if 'averageHR' not in clean_raw and act.get('averageHR') is not None:
            clean_raw['averageHR'] = act.get('averageHR')
        if 'maxHR' not in clean_raw and act.get('maxHR') is not None:
            clean_raw['maxHR'] = act.get('maxHR')
        if 'activityType' not in clean_raw and act.get('activityType') is not None:
            clean_raw['activityType'] = act.get('activityType')
        tl = training_load.compute_activity_load(clean_raw, rhr_base=rhr_val, max_hr=max_hr_val)
        dur_min = dur_sec / 60.0
        credit = tl * _duration_factor(dur_min)
        sport_key, sport_label = _sport_group(clean_raw, act)
        entries.append({
            'date': d,
            'durMin': dur_min,
            'credit': credit,
            'sportKey': sport_key,
            'sportLabel': sport_label,
        })

    start_90 = today - timedelta(days=WINDOW_DAYS - 1)
    recent_entries = [e for e in entries if start_90 <= e['date'] <= today]
    if len(recent_entries) < MIN_ACTIVITIES:
        return {
            'available': False,
            'reason': (
                f'För få registrerade pass de senaste 90 dagarna ({len(recent_entries)} av minst '
                f'{MIN_ACTIVITIES} pass ≥ 10 min) för att räkna ut Uthållighetspoäng.'
            ),
        }

    current = _score_on(today, entries, vo2max)
    level, level_label = _classify(current['score'])

    # Sportbidrag de senaste 90 dagarna
    by_sport = {}
    total_credit = 0.0
    for e in recent_entries:
        age = (today - e['date']).days
        w_cred = e['credit'] * math.exp(-age / LOAD_DECAY_DAYS)
        total_credit += w_cred
        bucket = by_sport.setdefault(e['sportKey'], {
            'key': e['sportKey'], 'label': e['sportLabel'],
            'credit': 0.0, 'minutes': 0.0, 'sessions': 0,
        })
        bucket['credit'] += w_cred
        bucket['minutes'] += e['durMin']
        bucket['sessions'] += 1

    sports = sorted(by_sport.values(), key=lambda s: s['credit'], reverse=True)
    denom_cred = total_credit if total_credit > 0 else 1.0
    sports_out = []
    pct_sum = 0
    for s in sports:
        pct = round(s['credit'] / denom_cred * 100)
        pct_sum += pct
        sports_out.append({
            'key': s['key'],
            'label': s['label'],
            'sharePct': pct,
            'hours': round(s['minutes'] / 60.0, 1),
            'sessions': s['sessions'],
        })
    if sports_out and pct_sum != 100:
        sports_out[0]['sharePct'] = max(0, sports_out[0]['sharePct'] + (100 - pct_sum))

    # Historik var tredje dag + i dag
    offsets = sorted(set(list(range(history_days, 0, -3)) + [0]), reverse=True)
    history = []
    for off in offsets:
        d = today - timedelta(days=off)
        v_d = _vo2_for_day(d, vo2max, vo2_by_date)
        pt = _score_on(d, entries, v_d)
        if pt['recentCount'] >= MIN_ACTIVITIES:
            history.append({'date': d.isoformat(), 'score': pt['score']})

    target_28 = today - timedelta(days=28)
    ref_28 = None
    best_dist = None
    for h in history:
        hd = _day(h['date'])
        if not hd or hd >= today:
            continue
        dist = abs((hd - target_28).days)
        if dist <= 7 and (best_dist is None or dist < best_dist):
            ref_28 = h
            best_dist = dist
    change28 = round(current['score'] - ref_28['score']) if ref_28 else None

    return {
        'available': True,
        'score': current['score'],
        'level': level,
        'levelLabel': level_label,
        'change28': change28,
        'components': current['components'],
        'sports': sports_out,
        'activeWeeks': current['activeWeeks'],
        'longSessionsCount': current['longSessionsCount'],
        'history': history,
    }
