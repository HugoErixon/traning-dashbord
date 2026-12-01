"""Klockoberoende beräkningar av VO₂max och tröskelfart för Trainyze.

Två kompletterande modeller som bygger helt på universell rådata (löppassens
varv/distans/tid/puls, maxpuls och vilopuls) utan Garmins egna mått:

1. Primär modell (`lap_model`): Utgår från Trainyzes egen 42-dagars
   fart–puls-modell (`race_predictor`), härleder effektiv VO₂max (Daniels VDOT)
   från halvmaratonprognosen och räknar ut motsvarande tröskelfart (88 % av
   VO₂max enligt Daniels).
2. Reservmodell (`hrr_model`): Submaximal pulsreserv-skattning (`%HRR`) på jämna
   utomhuspass (≥ 12 min, ≥ 1,5 km, 55–94 % HRR). Används automatiskt när
   varvmodellen saknar underlag (t.ex. under en period med enbart lugna pass).

Ren Python utan databas, nätverk eller AI-anrop.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
import statistics

import race_predictor
import training_load
import vdot as vdot_model


SOURCE_LABELS = {
    'lap_model': 'Trainyzes fart–puls-modell',
    'hrr_model': 'Submaximal pulsreserv (%HRR)',
}

WINDOW_DAYS = 42
HALF_LIFE_DAYS = 21
MIN_SUBMAX_RUNS = 3
MIN_DURATION_SEC = 720
MIN_DISTANCE_M = 1500
MIN_HRR = 0.55
MAX_HRR = 0.94
DEFAULT_MAX_HR = 190
DEFAULT_RHR = 50.0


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


def _activity_type(row):
    raw = row.get('raw') if isinstance(row.get('raw'), dict) else {}
    return str(
        row.get('type')
        or (raw.get('activityType') or {}).get('typeKey')
        or raw.get('type')
        or ''
    ).lower()


def _has_belt_speed(row, raw):
    if row.get('paceSource') == 'belt' or raw.get('paceSource') == 'belt':
        return True
    if raw.get('beltSpeeds') or row.get('beltSpeeds'):
        return True
    for lap in row.get('laps') or raw.get('laps') or []:
        if isinstance(lap, dict) and lap.get('beltKmh'):
            return True
    return False


def _resolve_rhr(health_rows, today, rhr_override):
    override = _num(rhr_override)
    if override is not None and 30 <= override <= 110:
        return round(override)
    recent = []
    for row in health_rows or []:
        if not isinstance(row, dict):
            continue
        day = _day(row.get('date'))
        val = _num(row.get('resting_hr') if 'resting_hr' in row else row.get('restingHR'))
        if day and val is not None and 30 <= val <= 110 and 0 <= (today - day).days <= 28:
            recent.append(val)
    if recent:
        return round(statistics.median(recent))
    return round(DEFAULT_RHR)


def _resolve_max_hr(activities, today, max_hr_override):
    override = _num(max_hr_override)
    if override is not None and 140 <= override <= 225:
        return round(override)
    est = race_predictor.estimate_lthr(activities, today)
    if est and est.get('maxHr') and 140 <= est['maxHr'] <= 225:
        return round(est['maxHr'])
    peaks = []
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        raw = act.get('raw') if isinstance(act.get('raw'), dict) else act
        mhr = _num(raw.get('maxHR'))
        if mhr is not None and 140 <= mhr <= 225:
            peaks.append(mhr)
    if peaks:
        return round(training_load.estimate_max_hr(activities))
    return DEFAULT_MAX_HR


def _submax_samples(activities, rhr, max_hr):
    samples = []
    denom = max(max_hr - rhr, 30.0)
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        act_type = _activity_type(act)
        if 'run' not in act_type:
            continue
        raw = act.get('raw') if isinstance(act.get('raw'), dict) else act
        if 'treadmill' in act_type and not _has_belt_speed(act, raw):
            continue
        day = _day(act.get('date') or raw.get('startTimeLocal'))
        dur = _num(act.get('duration') if act.get('duration') is not None else raw.get('duration'))
        dist = _num(act.get('distance') if act.get('distance') is not None else raw.get('distance'))
        avg_hr = _num(act.get('averageHR') if act.get('averageHR') is not None else raw.get('averageHR'))
        if not (day and dur and dist and avg_hr):
            continue
        if dur < MIN_DURATION_SEC or dist < MIN_DISTANCE_M:
            continue
        if not (rhr + 20 <= avg_hr <= max_hr):
            continue

        gap_speed = _num(raw.get('avgGradeAdjustedSpeed'))
        if gap_speed is not None and 1.5 <= gap_speed <= 7.0:
            speed_mps = gap_speed
        else:
            speed_mps = dist / dur
            if not (1.5 <= speed_mps <= 7.0):
                continue

        hrr = (avg_hr - rhr) / denom
        if not (MIN_HRR <= hrr <= MAX_HRR):
            continue

        vo2_est = vdot_model._vo2(speed_mps * 60.0) / hrr
        if not (vdot_model.MIN_VDOT <= vo2_est <= vdot_model.MAX_VDOT):
            continue
        samples.append((day, vo2_est, dur / 60.0))
    samples.sort(key=lambda item: item[0])
    return samples


def _hrr_estimate_on(samples, day):
    in_win = [(d, val, mins) for d, val, mins in samples if 0 <= (day - d).days <= WINDOW_DAYS]
    if len(in_win) < MIN_SUBMAX_RUNS:
        return None
    weights = [math.exp(-(day - d).days / HALF_LIFE_DAYS) * mins for d, _, mins in in_win]
    total_w = sum(weights)
    if total_w <= 0:
        return None
    est = sum(w * val for w, (_, val, _) in zip(weights, in_win)) / total_w
    return round(est, 1)


def _format_pace_sec(pace_sec):
    pace_sec = int(round(pace_sec))
    return f'{pace_sec // 60}:{pace_sec % 60:02d}/km'


def _delta_28(history, today, current_vo2, current_pace_sec):
    target_day = today - timedelta(days=28)
    best = None
    best_dist = None
    for row in history:
        d = _day(row.get('date'))
        if not d or d >= today:
            continue
        dist = abs((d - target_day).days)
        if dist <= 7 and (best_dist is None or dist < best_dist):
            best = row
            best_dist = dist
    if not best:
        return None, None
    return (
        round(current_vo2 - best['vo2max'], 1),
        int(round(current_pace_sec - best['thresholdPaceSec'])),
    )


def compute(
    activities,
    health_rows,
    today,
    race_prediction=None,
    lthr_override=None,
    max_hr_override=None,
    rhr_override=None,
    history_days=180,
):
    """Beräkna klockoberoende VO₂max, tröskelfart, 28-dagarsförändring och historik."""
    today = _day(today) or date.today()
    rhr = _resolve_rhr(health_rows, today, rhr_override)
    max_hr = _resolve_max_hr(activities, today, max_hr_override)
    lthr_ov = _num(lthr_override)
    lthr = round(lthr_ov) if (lthr_ov is not None and 140 <= lthr_ov <= 215) else round(max_hr * 0.90)

    samples = _submax_samples(activities, rhr, max_hr)
    runs_used = sum(1 for d, _, _ in samples if 0 <= (today - d).days <= WINDOW_DAYS)
    submax_today = _hrr_estimate_on(samples, today)

    # 1. Primär källa: Trainyzes fart–puls-modell via race_prediction
    half_sec = None
    if isinstance(race_prediction, dict) and race_prediction.get('available'):
        for pred in race_prediction.get('predictions') or []:
            if isinstance(pred, dict) and pred.get('key') == 'half' and _num(pred.get('seconds')):
                half_sec = float(pred['seconds'])
                break

    if half_sec:
        vo2_val = vdot_model.from_race(vdot_model.HALF_KM, half_sec)
        if vo2_val is not None:
            paces = vdot_model.paces(vo2_val)
            t_pace_sec = int(paces['T']['paceSec'])
            history = []
            seen_dates = set()
            for entry in race_prediction.get('history') or []:
                if not isinstance(entry, dict):
                    continue
                d = _day(entry.get('t') or entry.get('date'))
                h_sec = _num(entry.get('half'))
                if not d or not h_sec or (today - d).days > history_days or d > today:
                    continue
                v = vdot_model.from_race(vdot_model.HALF_KM, h_sec)
                if v is None:
                    continue
                p = vdot_model.paces(v)
                d_iso = d.isoformat()
                seen_dates.add(d_iso)
                history.append({
                    'date': d_iso,
                    'vo2max': round(v, 1),
                    'thresholdPaceSec': int(p['T']['paceSec']),
                })
            if today.isoformat() not in seen_dates:
                history.append({
                    'date': today.isoformat(),
                    'vo2max': round(vo2_val, 1),
                    'thresholdPaceSec': t_pace_sec,
                })
            history.sort(key=lambda r: r['date'])
            change28, change28_sec = _delta_28(history, today, vo2_val, t_pace_sec)
            return {
                'available': True,
                'vo2max': {
                    'value': round(vo2_val, 1),
                    'change28': change28,
                    'source': 'lap_model',
                    'sourceLabel': SOURCE_LABELS['lap_model'],
                    'submaxValue': submax_today,
                },
                'thresholdPace': {
                    'paceSec': t_pace_sec,
                    'pace': _format_pace_sec(t_pace_sec),
                    'kmh': round(3600.0 / t_pace_sec, 1),
                    'change28Sec': change28_sec,
                    'source': 'lap_model',
                    'sourceLabel': SOURCE_LABELS['lap_model'],
                },
                'inputs': {
                    'lthr': int(lthr),
                    'maxHr': int(max_hr),
                    'rhr': int(rhr),
                    'runsUsed': runs_used,
                },
                'history': history,
            }

    # 2. Reservmodell: Submaximal %HRR på jämna löppass
    if submax_today is not None:
        paces = vdot_model.paces(submax_today)
        t_pace_sec = int(paces['T']['paceSec'])
        offsets = list(range(history_days, 0, -3)) + [0]
        history = []
        for off in offsets:
            d = today - timedelta(days=off)
            v = _hrr_estimate_on(samples, d)
            if v is None:
                continue
            p = vdot_model.paces(v)
            history.append({
                'date': d.isoformat(),
                'vo2max': round(v, 1),
                'thresholdPaceSec': int(p['T']['paceSec']),
            })
        change28, change28_sec = _delta_28(history, today, submax_today, t_pace_sec)
        return {
            'available': True,
            'vo2max': {
                'value': round(submax_today, 1),
                'change28': change28,
                'source': 'hrr_model',
                'sourceLabel': SOURCE_LABELS['hrr_model'],
                'submaxValue': round(submax_today, 1),
            },
            'thresholdPace': {
                'paceSec': t_pace_sec,
                'pace': _format_pace_sec(t_pace_sec),
                'kmh': round(3600.0 / t_pace_sec, 1),
                'change28Sec': change28_sec,
                'source': 'hrr_model',
                'sourceLabel': SOURCE_LABELS['hrr_model'],
            },
            'inputs': {
                'lthr': int(lthr),
                'maxHr': int(max_hr),
                'rhr': int(rhr),
                'runsUsed': runs_used,
            },
            'history': history,
        }

    return {
        'available': False,
        'vo2max': None,
        'thresholdPace': None,
        'inputs': {
            'lthr': int(lthr),
            'maxHr': int(max_hr),
            'rhr': int(rhr),
            'runsUsed': runs_used,
        },
        'history': [],
        'reason': (
            f'För få jämna utomhuspass de senaste sex veckorna ({runs_used} av minst '
            f'{MIN_SUBMAX_RUNS} pass ≥ 12 min med pulsdata) för att räkna ut egen VO₂max och tröskelfart.'
        ),
    }
