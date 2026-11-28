"""Samsung Health CSV/ZIP-exportadapter med Trainyze-kompatibla dataformat.

Samsung Health saknar ett publikt moln-API (OAuth/REST) för tredjeparter.
Denna modul tolkar användarens exporterade ZIP-arkiv eller enskilda CSV-filer
(träning, sömn, puls, stress och HRV) och normaliserar dem till samma format
som resten av Trainyze använder.
"""

from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import io
import re
import zipfile


# Placerar Samsung-ID:n i spannet [2^60, 2^61 - 1] så att de alltid är
# positiva 64-bitars BIGINT i PostgreSQL utan att krocka med Garmin/Strava/Intervals.
_ID_PREFIX = 1 << 60
_ID_MASK = (1 << 60) - 1
_MAX_ZIP_FILES = 200
_MAX_MEMBER_BYTES = 15 * 1024 * 1024
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}')


class SamsungHealthError(RuntimeError):
    """Ogiltig eller oläsbar Samsung Health-export."""


def stable_activity_id(raw_id):
    """Deterministiskt, kollisionsfritt positivt BIGINT för ett Samsung-pass."""
    text = str(raw_id or '').strip()
    if not text:
        raise ValueError('Aktivitets-ID saknas.')
    digest = hashlib.sha256(f'samsung:{text}'.encode('utf-8')).digest()
    value = int.from_bytes(digest[:8], 'big') & _ID_MASK
    return _ID_PREFIX | value


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(',', '.')
    if not text or text.lower() in ('none', 'null', 'nan', '-'):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _col(row, *candidates):
    """Hämtar första matchande kolumnvärde (exakt eller suffix efter punkt)."""
    for name in candidates:
        if name in row and row[name] != '':
            return row[name]
    for name in candidates:
        suffix = '.' + name
        for key, val in row.items():
            if key.endswith(suffix) and val != '':
                return val
    return None


def _col_with_key(row, *candidates):
    """Som _col, men returnerar även det faktiska kolumnnamnet."""
    for name in candidates:
        if name in row and row[name] != '':
            return row[name], name
    for name in candidates:
        suffix = '.' + name
        for key, val in row.items():
            if key.endswith(suffix) and val != '':
                return val, key
    return None, ''


def _parse_datetime(raw):
    text = str(raw or '').strip()
    if not text:
        return None
    cleaned = text.replace('Z', '').split('+')[0].strip()
    for fmt in (
        '%Y-%m-%d %H:%M:%S.%f',
        '%Y-%m-%d %H:%M:%S',
        '%Y-%m-%dT%H:%M:%S.%f',
        '%Y-%m-%dT%H:%M:%S',
        '%Y-%m-%d %H:%M',
        '%Y-%m-%d',
    ):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    match = _DATE_RE.match(cleaned)
    if match:
        try:
            return datetime.strptime(match.group(0), '%Y-%m-%d')
        except ValueError:
            return None
    return None


def _iso_date(raw):
    dt = _parse_datetime(raw)
    if dt:
        return dt.date().isoformat()
    num = _num(raw)
    if num and num > 1_000_000_000_000:
        try:
            return datetime.utcfromtimestamp(num / 1000.0).date().isoformat()
        except (OSError, OverflowError, ValueError):
            return None
    return None


def _is_metadata_row(first_row, second_row):
    if not first_row or not second_row:
        return False
    joined = ','.join(cell.strip().lower() for cell in first_row if cell.strip())
    if joined.startswith('com.samsung.'):
        return True
    if len(first_row) <= 4 and len(second_row) > len(first_row):
        return True
    return False


def _read_samsung_csv(text):
    """Läser Samsung Healths 2-raders eller vanliga 1-raders CSV-filer."""
    cleaned = str(text or '').lstrip('\ufeff')
    rows = [r for r in csv.reader(io.StringIO(cleaned)) if any(c.strip() for c in r)]
    if len(rows) < 2:
        return []
    header_idx = 1 if _is_metadata_row(rows[0], rows[1]) else 0
    if header_idx >= len(rows) - 1:
        return []
    headers = [h.strip().lower() for h in rows[header_idx]]
    out = []
    for raw_row in rows[header_idx + 1:]:
        if not any(c.strip() for c in raw_row):
            continue
        item = {}
        for idx, key in enumerate(headers):
            if not key:
                continue
            item[key] = raw_row[idx].strip() if idx < len(raw_row) else ''
        if item:
            out.append(item)
    return out


_NUMERIC_EXERCISE_TYPES = {
    '1001': 'walking',
    '1002': 'running',
    '11007': 'cycling',
    '13001': 'hiking',
    '14001': 'swimming',
    '10001': 'strength_training',
    '10002': 'strength_training',
    '10003': 'strength_training',
    '10004': 'strength_training',
}


def _map_exercise_type(raw_type):
    text = str(raw_type or '').strip().lower()
    if not text:
        return 'other'
    num = _num(text)
    if num is not None and num.is_integer():
        code = str(int(num))
        if code in _NUMERIC_EXERCISE_TYPES:
            return _NUMERIC_EXERCISE_TYPES[code]
    if text in _NUMERIC_EXERCISE_TYPES:
        return _NUMERIC_EXERCISE_TYPES[text]
    if 'trail' in text:
        return 'trail_running'
    if 'treadmill' in text or 'löpband' in text:
        return 'treadmill_running'
    if 'run' in text or 'löp' in text:
        return 'running'
    if 'strength' in text or 'weight' in text or 'styrka' in text:
        return 'strength_training'
    if 'cycl' in text or 'bike' in text or 'cyk' in text:
        return 'cycling'
    if 'swim' in text or 'sim' in text:
        return 'swimming'
    if 'hike' in text or 'vandring' in text:
        return 'hiking'
    if 'walk' in text or 'promenad' in text:
        return 'walking'
    return 'other'


def _activity_label(type_key, custom_name):
    if custom_name:
        return custom_name
    labels = {
        'running': 'Löpning (Samsung Health)',
        'trail_running': 'Terränglöpning (Samsung Health)',
        'treadmill_running': 'Löpband (Samsung Health)',
        'strength_training': 'Styrketräning (Samsung Health)',
        'cycling': 'Cykling (Samsung Health)',
        'swimming': 'Simning (Samsung Health)',
        'walking': 'Promenad (Samsung Health)',
        'hiking': 'Vandring (Samsung Health)',
    }
    return labels.get(type_key, 'Pass (Samsung Health)')


def parse_exercise_rows(rows):
    """Konvertera Samsung Health exercise-rader till Trainyzes aktivitetsformat."""
    activities = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        start_raw = _col(row, 'start_time', 'start_date', 'create_time')
        start_dt = _parse_datetime(start_raw)
        if not start_dt:
            continue
        start_local = start_dt.strftime('%Y-%m-%dT%H:%M:%S')
        raw_type = _col(row, 'exercise_type', 'type', 'activity_type')
        type_key = _map_exercise_type(raw_type)
        distance = _num(_col(row, 'distance'))
        dur_raw, dur_key = _col_with_key(row, 'duration', 'duration_ms', 'moving_time')
        dur_val = _num(dur_raw)
        duration = None
        if dur_val is not None and dur_val > 0:
            if dur_val > 100000 or 'ms' in dur_key or 'millisecond' in dur_key:
                duration = round(dur_val / 1000.0, 2)
            else:
                duration = round(dur_val, 2)
        if duration is None:
            end_dt = _parse_datetime(_col(row, 'end_time', 'end_date'))
            if end_dt and end_dt > start_dt:
                duration = round((end_dt - start_dt).total_seconds(), 2)
        avg_hr = _num(_col(row, 'mean_heart_rate', 'average_heart_rate', 'heart_rate', 'avg_hr'))
        max_hr = _num(_col(row, 'max_heart_rate', 'max_hr'))
        calories = _num(_col(row, 'calorie', 'calories'))
        elev_gain = _num(_col(row, 'altitude_gain', 'elevation_gain', 'total_elevation_gain'))
        custom_name = _col(row, 'custom_title', 'title', 'name')
        raw_id = _col(row, 'datauuid', 'uuid', 'id') or f'{start_local}:{type_key}:{distance or 0}:{duration or 0}'
        activities.append({
            'activityId': stable_activity_id(raw_id),
            'externalActivityId': str(raw_id),
            'source': 'samsung',
            'activityName': _activity_label(type_key, custom_name),
            'activityType': {'typeKey': type_key},
            'startTimeLocal': start_local,
            'distance': distance,
            'duration': duration,
            'elapsedDuration': duration,
            'averageHR': avg_hr,
            'maxHR': max_hr,
            'elevationGain': elev_gain,
            'calories': calories,
            'locationName': None,
            'manufacturer': 'Samsung Health',
            'eventType': {'typeKey': 'uncategorized'},
        })
    return activities


def parse_wellness_files(sleep_rows=None, hr_rows=None, stress_rows=None, hrv_rows=None):
    """Aggregera sömn, vilopuls, stress och HRV per dag till health_history-format."""
    by_day = {}

    def bucket(day_str):
        return by_day.setdefault(day_str, {
            'sleep_hours': [],
            'sleep_score': [],
            'hr_values': [],
            'resting_hr_values': [],
            'stress_values': [],
            'hrv_values': [],
        })

    for row in sleep_rows or []:
        if not isinstance(row, dict):
            continue
        day_str = _iso_date(_col(row, 'end_time', 'day_time', 'date', 'start_time', 'create_time'))
        if not day_str:
            continue
        b = bucket(day_str)
        dur_raw, dur_key = _col_with_key(row, 'sleep_duration', 'duration', 'total_sleep_time')
        dur_val = _num(dur_raw)
        hours = None
        if dur_val is not None and dur_val > 0:
            if 'ms' in dur_key or dur_val > 10000:
                hours = dur_val / 3_600_000.0
            elif dur_val > 24:
                hours = dur_val / 60.0
            else:
                hours = dur_val
        else:
            s_dt = _parse_datetime(_col(row, 'start_time'))
            e_dt = _parse_datetime(_col(row, 'end_time'))
            if s_dt and e_dt and e_dt > s_dt:
                hours = (e_dt - s_dt).total_seconds() / 3600.0
        if hours is not None and 0 < hours <= 24:
            b['sleep_hours'].append(hours)
        score = _num(_col(row, 'sleep_score', 'efficiency', 'factor_01'))
        if score is not None and 0 <= score <= 100:
            b['sleep_score'].append(score)

    for row in hr_rows or []:
        if not isinstance(row, dict):
            continue
        day_str = _iso_date(_col(row, 'start_time', 'day_time', 'date', 'create_time', 'end_time'))
        if not day_str:
            continue
        b = bucket(day_str)
        rhr = _num(_col(row, 'resting_heart_rate', 'rhr'))
        if rhr is not None and 25 <= rhr <= 140:
            b['resting_hr_values'].append(rhr)
        hr = _num(_col(row, 'heart_rate', 'min_heart_rate', 'min'))
        if hr is not None and 25 <= hr <= 220:
            b['hr_values'].append(hr)

    for row in stress_rows or []:
        if not isinstance(row, dict):
            continue
        day_str = _iso_date(_col(row, 'start_time', 'day_time', 'date', 'create_time'))
        if not day_str:
            continue
        b = bucket(day_str)
        score = _num(_col(row, 'score', 'stress', 'stress_level'))
        if score is not None and 0 <= score <= 100:
            b['stress_values'].append(score)

    for row in hrv_rows or []:
        if not isinstance(row, dict):
            continue
        day_str = _iso_date(_col(row, 'start_time', 'day_time', 'date', 'create_time'))
        if not day_str:
            continue
        b = bucket(day_str)
        hrv = _num(_col(row, 'hrv', 'rmssd', 'sdnn'))
        if hrv is not None and 0 < hrv <= 300:
            b['hrv_values'].append(hrv)

    records = []
    for day_str in sorted(by_day):
        b = by_day[day_str]
        sleep_hours = round(sum(b['sleep_hours']), 2) if b['sleep_hours'] else None
        if sleep_hours is not None and sleep_hours > 24:
            sleep_hours = 24.0
        sleep_score = int(round(sum(b['sleep_score']) / len(b['sleep_score']))) if b['sleep_score'] else None
        resting_hr = None
        if b['resting_hr_values']:
            resting_hr = int(round(sum(b['resting_hr_values']) / len(b['resting_hr_values'])))
        elif b['hr_values']:
            resting_hr = int(round(min(b['hr_values'])))
        stress_avg = int(round(sum(b['stress_values']) / len(b['stress_values']))) if b['stress_values'] else None
        hrv_avg = int(round(sum(b['hrv_values']) / len(b['hrv_values']))) if b['hrv_values'] else None

        if all(v is None for v in (sleep_hours, sleep_score, hrv_avg, resting_hr, stress_avg)):
            continue
        records.append({
            'date': day_str,
            'sleep_score': sleep_score,
            'sleep_hours': sleep_hours,
            'hrv_avg': hrv_avg,
            'resting_hr': resting_hr,
            'readiness': None,
            'stress_avg': stress_avg,
        })
    return records


def _classify_csv(filename, rows):
    lower = str(filename or '').lower()
    if 'exercise' in lower or 'workout' in lower or 'activity' in lower:
        return 'exercise'
    if 'sleep' in lower:
        return 'sleep'
    if 'hrv' in lower or 'rmssd' in lower:
        return 'hrv'
    if 'heart_rate' in lower or 'heartrate' in lower or 'pulse' in lower:
        return 'hr'
    if 'stress' in lower:
        return 'stress'
    if rows:
        keys = set(rows[0].keys())
        joined = ' '.join(keys)
        if 'exercise_type' in joined or 'altitude_gain' in joined:
            return 'exercise'
        if 'sleep_duration' in joined or 'sleep_score' in joined:
            return 'sleep'
        if 'rmssd' in joined or 'hrv' in joined:
            return 'hrv'
        if 'stress' in joined:
            return 'stress'
        if 'heart_rate' in joined:
            return 'hr'
    return None


def parse_export_bytes(filename, raw_bytes):
    """Tolka en Samsung Health ZIP-export eller enskild CSV-fil."""
    if not raw_bytes:
        raise SamsungHealthError('Filen är tom.')
    name = str(filename or '').strip()
    lower = name.lower()
    buckets = {'exercise': [], 'sleep': [], 'hr': [], 'stress': [], 'hrv': []}

    buf = io.BytesIO(raw_bytes)
    if lower.endswith('.zip') or zipfile.is_zipfile(buf):
        buf.seek(0)
        try:
            with zipfile.ZipFile(buf) as zf:
                members = [
                    info for info in zf.infolist()
                    if not info.is_dir()
                    and '__macosx' not in info.filename.lower()
                    and info.filename.lower().endswith('.csv')
                ][:_MAX_ZIP_FILES]
                for info in members:
                    if info.file_size > _MAX_MEMBER_BYTES:
                        continue
                    text = zf.read(info.filename).decode('utf-8-sig', errors='replace')
                    rows = _read_samsung_csv(text)
                    kind = _classify_csv(info.filename, rows)
                    if kind and rows:
                        buckets[kind].extend(rows)
        except zipfile.BadZipFile as exc:
            raise SamsungHealthError('Ogiltig ZIP-fil från Samsung Health.') from exc
    elif lower.endswith('.csv'):
        text = raw_bytes.decode('utf-8-sig', errors='replace')
        rows = _read_samsung_csv(text)
        kind = _classify_csv(name, rows)
        if kind and rows:
            buckets[kind].extend(rows)
    else:
        raise SamsungHealthError('Endast .zip eller .csv från Samsung Health stöds.')

    activities = parse_exercise_rows(buckets['exercise'])
    wellness = parse_wellness_files(
        sleep_rows=buckets['sleep'],
        hr_rows=buckets['hr'],
        stress_rows=buckets['stress'],
        hrv_rows=buckets['hrv'],
    )
    if not activities and not wellness:
        raise SamsungHealthError(
            'Hittade ingen tränings- eller hälsodata i filen. Kontrollera att du valt rätt Samsung Health-export.'
        )
    return {'activities': activities, 'wellness': wellness}
