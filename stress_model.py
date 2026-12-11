"""Klockoberoende fysiologisk stressmodell (0–100) för Trainyze.

Beräknar både:
1. Löpande dygnskurva i 15-minuterskvartar ("Under dygnet") från rå dygnspuls,
   15-minuterssteg, träningspassens tidsfönster och valfri nattlig HRV-serie.
2. Daglig stresspoäng + 30-dagarshistorik från nattens/morgonens HRV, vilopuls,
   sömntid och rå Banister TRIMP (puls × tid), kalibrerad mot en strikt
   bakåtblickande 28-dagarsbaslinje.

Använder inga Garmin-beräknade mått (ingen Garmin stress, Body Battery,
Training Readiness eller activityTrainingLoad).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import math
import statistics


STRESS_LEVELS = (('rest', 25), ('low', 50), ('medium', 75), ('high', 100))


def _num(val):
    if val is None or isinstance(val, bool) or val == '':
        return None
    try:
        out = float(val)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def _clamp(val, lo, hi):
    return max(lo, min(hi, val))


def _mean_sd(values):
    if not values:
        return None, None
    mean = sum(values) / len(values)
    sd = statistics.stdev(values) if len(values) >= 2 else 0.0
    return mean, sd


def _parse_gmt_ms(raw):
    if raw is None or raw == '':
        return None
    num = _num(raw)
    if num is not None:
        return int(num if num > 1e11 else num * 1000)
    text = str(raw).strip().replace('Z', '')
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S'):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    return None


def _percentile(sorted_vals, pct):
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * pct))))
    return sorted_vals[idx]


def compute_intraday_stress(
    hr_samples,
    step_buckets=None,
    activity_windows=None,
    rhr_base=None,
    hrv_readings=None,
    hrv_base_ln=None,
    hrv_sd_ln=None,
    morning_z=0.0,
    bucket_min=15,
    step_threshold=450,
):
    """Bygg 15-minuters stresskurva och fördelning per nivå från rå dygnspuls + rörelse."""
    bucket_ms_len = bucket_min * 60_000
    hr_by_bucket = defaultdict(list)
    all_hrs = []

    for row in hr_samples or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        ts = _num(row[0])
        bpm = _num(row[1])
        if ts is None or bpm is None or not (30 <= bpm <= 220):
            continue
        ts_int = int(ts if ts > 1e11 else ts * 1000)
        b_key = (ts_int // bucket_ms_len) * bucket_ms_len
        hr_by_bucket[b_key].append(bpm)
        all_hrs.append(bpm)

    if not hr_by_bucket:
        return None

    rhr = _num(rhr_base)
    if rhr is None or not (30 <= rhr <= 110):
        rhr = _percentile(sorted(all_hrs), 0.10) or 52.0

    steps_by_bucket = defaultdict(float)
    for item in step_buckets or []:
        if isinstance(item, dict):
            ts_ms = _parse_gmt_ms(item.get('startGMT'))
            steps = _num(item.get('steps'))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            ts_ms = _parse_gmt_ms(item[0])
            steps = _num(item[1])
        else:
            continue
        if ts_ms is not None and steps is not None and steps >= 0:
            b_key = (ts_ms // bucket_ms_len) * bucket_ms_len
            steps_by_bucket[b_key] += steps

    windows = []
    for win in activity_windows or []:
        if isinstance(win, (list, tuple)) and len(win) >= 2:
            s_ms, e_ms = _num(win[0]), _num(win[1])
            if s_ms is not None and e_ms is not None and e_ms > s_ms:
                windows.append((int(s_ms), int(e_ms)))

    hrv_by_bucket = defaultdict(list)
    for item in hrv_readings or []:
        if isinstance(item, dict):
            ts_ms = _parse_gmt_ms(item.get('readingTimeGMT') or item.get('startGMT'))
            val = _num(item.get('hrvValue') or item.get('value'))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            ts_ms = _parse_gmt_ms(item[0])
            val = _num(item[1])
        else:
            continue
        if ts_ms is not None and val is not None and val > 0:
            b_key = (ts_ms // bucket_ms_len) * bucket_ms_len
            hrv_by_bucket[b_key].append(val)

    offset = 2.5 * max(-1.5, min(1.5, _num(morning_z) or 0.0))
    minutes = {key: 0 for key, _ in STRESS_LEVELS}
    activity_min = 0
    curve = []
    scores = []

    for b_key in sorted(hr_by_bucket):
        vals = hr_by_bucket[b_key]
        est_min = min(bucket_min, max(2, len(vals) * 2))
        b_end = b_key + bucket_ms_len
        in_activity = any(b_end > s_ms and b_key < e_ms for s_ms, e_ms in windows)
        bucket_steps = steps_by_bucket.get(b_key, 0.0)
        if in_activity or bucket_steps > step_threshold:
            activity_min += est_min
            curve.append([b_key, None])
            continue

        hr_b = _percentile(sorted(vals), 0.25) if bucket_steps > 40 else statistics.median(vals)
        delta = hr_b - rhr
        if delta <= 0:
            hr_score = max(5.0, 12.0 + 0.8 * delta)
        elif delta <= 10.0:
            hr_score = 12.0 + 1.2 * delta
        else:
            hr_score = 24.0 + 1.6 * (delta - 10.0)

        if b_key in hrv_by_bucket and hrv_base_ln is not None:
            hrv_b = statistics.median(hrv_by_bucket[b_key])
            sd_ln = max(_num(hrv_sd_ln) or 0.12, 0.12)
            hrv_score = 20.0 + 11.0 * (hrv_base_ln - math.log(hrv_b)) / sd_ln
            raw_score = 0.5 * hr_score + 0.5 * hrv_score
        else:
            raw_score = hr_score

        score = max(5, min(98, int(round(raw_score + offset))))
        for level, upper in STRESS_LEVELS:
            if score <= upper:
                minutes[level] += est_min
                break
        curve.append([b_key, score])
        scores.append(score)

    if not curve:
        return None

    return {
        'avg': round(sum(scores) / len(scores)) if scores else None,
        'max': max(scores) if scores else None,
        'day': {'curve': curve, 'minutes': minutes, 'activityMin': activity_min},
        'source': 'trainyze',
    }


def compute_daily_stress_series(health_rows, activities):
    """Beräkna daglig stress (0–100) från rå HRV, vilopuls, sömn och Banister TRIMP."""
    health_by_date = {}
    for row in health_rows or []:
        if isinstance(row, dict) and row.get('date'):
            d_str = str(row['date'])[:10]
            health_by_date[d_str] = row

    all_dates = sorted(health_by_date.keys())
    if not all_dates:
        return {'by_date': {}, 'values': []}

    max_hrs = []
    acts_by_date = defaultdict(list)
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        raw = act.get('raw') if isinstance(act.get('raw'), dict) else act
        d_str = str(act.get('date') or raw.get('startTimeLocal') or '')[:10]
        if d_str:
            acts_by_date[d_str].append(raw)
        mhr = _num(raw.get('maxHR'))
        if mhr is not None and 120 <= mhr <= 220:
            max_hrs.append(mhr)

    max_hr_est = _percentile(sorted(max_hrs), 0.98) if max_hrs else 195.0

    first_day = date.fromisoformat(all_dates[0])
    last_day = date.fromisoformat(all_dates[-1])

    daily_trimp = {}
    rhr_history = []
    cur_d = first_day
    while cur_d <= last_day:
        d_str = cur_d.isoformat()
        h = health_by_date.get(d_str) or {}
        rhr_val = _num(h.get('resting_hr'))
        recent_rhrs = [v for dt, v in rhr_history if cur_d - timedelta(days=28) <= dt < cur_d]
        rhr_base = (sum(recent_rhrs) / len(recent_rhrs)) if recent_rhrs else (rhr_val or 50.0)

        trimp_sum = 0.0
        for raw in acts_by_date.get(d_str, []):
            dur_sec = _num(raw.get('duration'))
            avg_hr = _num(raw.get('averageHR'))
            if dur_sec and dur_sec > 0 and avg_hr and avg_hr > 0:
                dur_min = dur_sec / 60.0
                hrr = min(max((avg_hr - rhr_base) / max(max_hr_est - rhr_base, 30.0), 0.2), 1.0)
                trimp_sum += dur_min * hrr * 0.64 * math.exp(1.92 * hrr)
        daily_trimp[d_str] = trimp_sum
        if rhr_val is not None and 30 <= rhr_val <= 120:
            rhr_history.append((cur_d, rhr_val))
        cur_d += timedelta(days=1)

    by_date = {}
    values = []
    for d_str in all_dates:
        d = date.fromisoformat(d_str)
        h = health_by_date[d_str]
        w_start = (d - timedelta(days=28)).isoformat()
        prior_health = [health_by_date[k] for k in all_dates if w_start <= k < d_str]

        hrv_val = _num(h.get('hrv_avg'))
        rhr_val = _num(h.get('resting_hr'))
        sleep_val = _num(h.get('sleep_hours'))
        trimp_today = daily_trimp.get(d_str, 0.0)
        trimp_yest = daily_trimp.get((d - timedelta(days=1)).isoformat())

        ln_hrv_hist = [math.log(_num(p['hrv_avg'])) for p in prior_health
                       if _num(p.get('hrv_avg')) and _num(p['hrv_avg']) > 0]
        rhr_hist = [_num(p['resting_hr']) for p in prior_health if _num(p.get('resting_hr'))]
        sleep_hist = [_num(p['sleep_hours']) for p in prior_health if _num(p.get('sleep_hours'))]
        trimp_hist = [daily_trimp[(d - timedelta(days=off)).isoformat()]
                      for off in range(1, 29)
                      if (d - timedelta(days=off)).isoformat() in daily_trimp]

        hrv_base_ln, hrv_sd_ln = _mean_sd(ln_hrv_hist) if len(ln_hrv_hist) >= 7 else (None, None)
        rhr_base, rhr_sd = _mean_sd(rhr_hist) if len(rhr_hist) >= 7 else (None, None)
        sleep_base, sleep_sd = _mean_sd(sleep_hist) if len(sleep_hist) >= 7 else (None, None)

        parts = []
        if hrv_val and hrv_val > 0 and hrv_base_ln is not None:
            z_hrv = _clamp((hrv_base_ln - math.log(hrv_val)) / max(hrv_sd_ln, 0.08), -2.5, 3.0)
            parts.append((0.35, z_hrv))

        if rhr_val is not None and rhr_base is not None:
            z_rhr = _clamp((rhr_val - rhr_base) / max(rhr_sd, 2.0), -2.5, 3.0)
            parts.append((0.30, z_rhr))

        if sleep_val is not None and sleep_base is not None:
            z_sleep = _clamp((sleep_base - sleep_val) / max(sleep_sd, 0.6), -2.5, 3.0)
            parts.append((0.15, z_sleep))

        if len(trimp_hist) >= 7:
            t_mean, t_sd = _mean_sd(trimp_hist)
            t_sd_eff = max(t_sd, 25.0)
            z_today = (trimp_today - t_mean) / t_sd_eff
            z_yest = ((trimp_yest - t_mean) / t_sd_eff) if trimp_yest is not None else z_today
            z_load = _clamp(0.65 * z_today + 0.35 * z_yest, -2.5, 3.0)
            parts.append((0.20, z_load))

        score = None
        z_total = None
        if len(parts) >= 2:
            w_sum = sum(w for w, _ in parts)
            z_total = sum(w * z for w, z in parts) / w_sum
            score = max(5, min(95, round(26 + 7.5 * z_total)))
            values.append({'date': d_str, 'value': score})

        by_date[d_str] = {
            'score': score,
            'z_total': z_total,
            'rhr_base': rhr_base,
            'hrv_base_ln': hrv_base_ln,
            'hrv_sd_ln': hrv_sd_ln,
        }

    return {'by_date': by_date, 'values': values}
