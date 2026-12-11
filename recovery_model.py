"""Klockoberoende sömnpoäng och TL-driven CNS-poäng för Trainyze.

Beräknar:
1. Egen sömnpoäng (0–100) från sömnlängd, nattlig HRV + vilopuls, sömnstadier
   (djup/REM/vaken) och läggtidsregelbundenhet — utan Garmins sleepScore.
2. Egen CNS-poäng (0–100) i två steg:
   - Morgon-CNS från HRV (45 %), egen sömnpoäng (35 %) och vilopuls (20 %).
   - Direkt avdrag från dagens genomförda träningsbelastning (Trainyze TL)
     skalat mot din normala 28-dagars dags-TL så att CNS sjunker efter pass.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
import statistics


def _num(val):
    if val is None or isinstance(val, bool) or val == '':
        return None
    try:
        out = float(val)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def _clamp(lo, hi, val):
    return max(lo, min(hi, val))


def _mean_sd(values):
    if not values:
        return None, None
    mean = sum(values) / len(values)
    sd = statistics.stdev(values) if len(values) >= 2 else 0.0
    return mean, sd


def _bed_minutes(sleep_start):
    text = str(sleep_start or '').strip()
    if len(text) < 16:
        return None
    try:
        hh, mm = int(text[11:13]), int(text[14:16])
    except ValueError:
        return None
    mins = hh * 60 + mm
    if mins > 12 * 60:
        mins -= 1440
    return mins if -360 <= mins <= 360 else None


def compute_sleep_score(
    sleep_hours,
    deep_pct=None,
    rem_pct=None,
    awake_pct=None,
    sleep_start=None,
    hrv_avg=None,
    resting_hr=None,
    prior_health=None,
):
    """Beräkna sömnpoäng (0–100) enbart från rå sömn-, HRV- och vilopulsdata."""
    sh = _num(sleep_hours)
    if sh is None or sh <= 0:
        return None

    prior = list(prior_health or [])
    ln_hrv_hist = [math.log(_num(p.get('hrv_avg'))) for p in prior
                   if _num(p.get('hrv_avg')) and _num(p.get('hrv_avg')) > 0]
    rhr_hist = [_num(p.get('resting_hr')) for p in prior if _num(p.get('resting_hr'))]
    bed_hist = [m for m in (_bed_minutes(p.get('sleep_start')) for p in prior[-14:]) if m is not None]

    parts = []
    dur_score = _clamp(15.0, 100.0, 100.0 - max(0.0, 8.0 - sh) * 20.0)
    parts.append((0.40, dur_score))

    hrv_val = _num(hrv_avg)
    rhr_val = _num(resting_hr)
    rec_parts = []
    if hrv_val and hrv_val > 0 and len(ln_hrv_hist) >= 7:
        m, sd = _mean_sd(ln_hrv_hist)
        z_hrv = (math.log(hrv_val) - m) / max(sd, 0.06)
        rec_parts.append((0.60, _clamp(15.0, 100.0, 78.0 + 15.0 * z_hrv)))
    if rhr_val is not None and len(rhr_hist) >= 7:
        m, sd = _mean_sd(rhr_hist)
        z_rhr = (m - rhr_val) / max(sd, 1.5)
        rec_parts.append((0.40, _clamp(15.0, 100.0, 78.0 + 14.0 * z_rhr)))
    if rec_parts:
        rec_score = sum(w * v for w, v in rec_parts) / sum(w for w, _ in rec_parts)
        parts.append((0.30, rec_score))

    dp = _num(deep_pct)
    rp = _num(rem_pct)
    ap = _num(awake_pct)
    if dp is not None and rp is not None:
        deep_s = _clamp(0.0, 100.0, 100.0 - max(0.0, 15.0 - dp) * 3.5 - max(0.0, dp - 30.0) * 1.5)
        rem_s = _clamp(0.0, 100.0, 100.0 - max(0.0, 20.0 - rp) * 3.5 - max(0.0, rp - 32.0) * 1.5)
        if ap is not None:
            awake_s = _clamp(0.0, 100.0, 100.0 - max(0.0, ap - 4.0) * 3.0)
            arch_score = 0.40 * deep_s + 0.40 * rem_s + 0.20 * awake_s
        else:
            arch_score = 0.50 * deep_s + 0.50 * rem_s
        parts.append((0.20, arch_score))

    bed_min = _bed_minutes(sleep_start)
    if bed_min is not None and len(bed_hist) >= 5:
        med_bed = statistics.median(bed_hist)
        diff_min = abs(bed_min - med_bed)
        reg_score = _clamp(25.0, 100.0, 100.0 - max(0.0, diff_min - 30.0) * 0.4)
        parts.append((0.10, reg_score))

    return int(round(sum(w * v for w, v in parts) / sum(w for w, _ in parts)))


def workout_penalty(load, chronic_tl=None):
    """Avdraget från dagens TL, skalat mot din normala dags-TL (minst 40)."""
    load = max(0.0, _num(load) or 0.0)
    ref_tl = max(_num(chronic_tl) or 0.0, 40.0)
    return min(45, int(round(18.0 * (load / ref_tl)))) if load > 0 else 0


def compute_cns(
    hrv_avg=None,
    resting_hr=None,
    sleep_score=None,
    prior_health=None,
    today_tl=0.0,
    chronic_tl=None,
    sleep_hours=None,
):
    """Beräkna morgon-CNS (HRV + sömn + vilopuls) minus avdrag från dagens TL."""
    prior = list(prior_health or [])
    ln_hrv_hist = [math.log(_num(p.get('hrv_avg'))) for p in prior
                   if _num(p.get('hrv_avg')) and _num(p.get('hrv_avg')) > 0]
    rhr_hist = [_num(p.get('resting_hr')) for p in prior if _num(p.get('resting_hr'))]

    hrv_val = _num(hrv_avg)
    rhr_val = _num(resting_hr)
    sl_val = _num(sleep_score)
    sh_val = _num(sleep_hours)

    hrv_pts = sleep_pts = rhr_pts = None
    morning_parts = []

    if hrv_val and hrv_val > 0:
        if len(ln_hrv_hist) >= 7:
            m, sd = _mean_sd(ln_hrv_hist)
            z_hrv = (math.log(hrv_val) - m) / max(sd, 0.06)
            hrv_pts = int(round(_clamp(0.0, 100.0, 75.0 + 16.0 * z_hrv)))
            morning_parts.append((0.45, hrv_pts))
        elif ln_hrv_hist:
            avg_prior = sum(math.exp(v) for v in ln_hrv_hist) / len(ln_hrv_hist)
            hrv_pts = int(round(_clamp(0.0, 100.0, (hrv_val / avg_prior) * 100.0)))
            morning_parts.append((0.45, hrv_pts))

    if sl_val is not None:
        sleep_pts = int(round(_clamp(0.0, 100.0, sl_val)))
        morning_parts.append((0.35, sleep_pts))

    if rhr_val is not None and len(rhr_hist) >= 7:
        m, sd = _mean_sd(rhr_hist)
        z_rhr = (m - rhr_val) / max(sd, 1.5)
        rhr_pts = int(round(_clamp(0.0, 100.0, 75.0 + 15.0 * z_rhr)))
        morning_parts.append((0.20, rhr_pts))

    morning_score = None
    if morning_parts:
        morning_score = int(round(
            sum(w * v for w, v in morning_parts) / sum(w for w, _ in morning_parts)
        ))

    load_today = max(0.0, _num(today_tl) or 0.0)
    penalty = workout_penalty(load_today, chronic_tl)
    score = max(5, morning_score - penalty) if morning_score is not None else None

    return {
        'score': score,
        'morningScore': morning_score,
        'workoutPenalty': penalty,
        'todayLoad': int(round(load_today)),
        'source': 'trainyze',
        'parts': [
            {
                'label': 'HRV',
                'weight': 45,
                'value': hrv_pts,
                'raw': f'{int(round(hrv_val))} ms' if hrv_val is not None else '',
            },
            {
                'label': 'Sömn',
                'weight': 35,
                'value': sleep_pts,
                'raw': f'{sh_val:.1f} h'.replace('.', ',') if sh_val else '',
            },
            {
                'label': 'Vilopuls',
                'weight': 20,
                'value': rhr_pts,
                'raw': f'{int(round(rhr_val))} bpm' if rhr_val is not None else '',
            },
        ],
    }


def cns_history(health_rows, loads_by_date, dates):
    """CNS dag för dag, räknat om ur sparade nätter och pass.

    CNS sparas inte per dag, så kurvan räknas om med samma modell som dagens
    tal: varje dag ser bara nätterna före sig (32 dagar bakåt, som live) och
    passen dittills. ``health_rows`` är health_history-rader som dictar med
    'date' (YYYY-MM-DD), ``loads_by_date`` Trainyze-TL per dag. Dagar utan
    sömn, HRV och vilopuls ger score None och visas som ett hål i kurvan."""
    rows = sorted((r for r in health_rows or [] if r.get('date')), key=lambda r: str(r['date']))
    by_date = {str(r['date'])[:10]: r for r in rows}
    loads = {str(k)[:10]: float(v or 0) for k, v in (loads_by_date or {}).items()}
    out = []
    for day in dates:
        d = date.fromisoformat(day)
        lo32 = (d - timedelta(days=32)).isoformat()
        lo28 = (d - timedelta(days=28)).isoformat()
        prior = [r for r in rows if lo32 <= str(r['date'])[:10] < day]
        row = by_date.get(day) or {}
        sleep_score = compute_sleep_score(
            sleep_hours=row.get('sleep_hours'),
            deep_pct=row.get('deep_pct'),
            rem_pct=row.get('rem_pct'),
            awake_pct=row.get('awake_pct'),
            sleep_start=row.get('sleep_start'),
            hrv_avg=row.get('hrv_avg'),
            resting_hr=row.get('resting_hr'),
            prior_health=prior,
        )
        hist_tl = sum(v for k, v in loads.items() if lo28 <= k < day)
        cns = compute_cns(
            hrv_avg=row.get('hrv_avg'),
            resting_hr=row.get('resting_hr'),
            sleep_score=sleep_score,
            prior_health=prior,
            today_tl=loads.get(day, 0.0),
            chronic_tl=hist_tl / 28.0 if hist_tl > 0 else None,
            sleep_hours=row.get('sleep_hours'),
        )
        out.append({
            'date': day,
            'score': cns['score'],
            'morning': cns['morningScore'],
            'penalty': cns['workoutPenalty'],
            'load': cns['todayLoad'],
        })
    return out


def cns_intraday(morning, workouts, chronic_tl=None):
    """CNS under dygnet: morgonens tal, sedan ett steg ned när varje pass är klart.

    ``workouts`` är dictar med 'end' (ms), 'load' och gärna 'name'. Avdraget efter
    ett pass räknas på dagens samlade TL dittills med samma formel som dagens tal,
    så sista steget hamnar på exakt samma CNS som compute_cns ger."""
    if morning is None:
        return []
    steps, total = [], 0.0
    for w in sorted((w for w in workouts or [] if w.get('end') is not None), key=lambda w: w['end']):
        total += max(0.0, _num(w.get('load')) or 0.0)
        penalty = workout_penalty(total, chronic_tl)
        steps.append({'time': int(w['end']), 'start': w.get('start'), 'name': w.get('name') or '',
                      'load': int(round(_num(w.get('load')) or 0)), 'penalty': penalty,
                      'score': max(5, int(morning) - penalty)})
    return steps
