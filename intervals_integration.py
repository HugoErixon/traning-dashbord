"""Intervals.icu OAuth 2.0 / API-nyckel-adapter med Trainyze-kompatibla dataformat.

Stöder både fleranvändar-OAuth 2.0 (för skalning till 1 000+ användare) och
personlig API-nyckel (HTTP Basic ``API_KEY:<nyckel>``) samt webhooks.
Normaliserar både aktiviteter och hälsodata (HRV, vilopuls, sömn, stress,
beredskap) till samma format som resten av Trainyze använder.
"""

from __future__ import annotations

from datetime import date, timedelta
import hashlib
import hmac
import re
from urllib.parse import urlencode

import requests


AUTH_URL = 'https://intervals.icu/oauth/authorize'
TOKEN_URL = 'https://intervals.icu/api/oauth/token'
API_BASE_URL = 'https://intervals.icu/api/v1'
DEFAULT_SCOPE = 'ACTIVITY:READ,WELLNESS:READ'

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
# Placerar Intervals-ID:n i spannet [2^61, 2^62 - 1] så att de alltid är
# positiva 64-bitars BIGINT i PostgreSQL utan att krocka med Garmin/Strava.
_ID_PREFIX = 1 << 61
_ID_MASK = (1 << 61) - 1


class IntervalsError(RuntimeError):
    """Allmänt fel vid kommunikation med Intervals.icu."""


class IntervalsRateLimited(IntervalsError):
    """Intervals.icu svarade 429 — backa av innan nästa synk."""


def authorization_url(client_id, redirect_uri, state, scope=DEFAULT_SCOPE):
    """Bygg OAuth 2.0-auktoriseringslänk till Intervals.icu."""
    return AUTH_URL + '?' + urlencode({
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'scope': scope,
        'state': state,
    })


def exchange_code(client_id, client_secret, code, redirect_uri=None, timeout=15):
    """Byt en OAuth-auktoriseringskod mot en åtkomsttoken."""
    data = {
        'client_id': client_id,
        'client_secret': client_secret,
        'code': code,
        'grant_type': 'authorization_code',
    }
    if redirect_uri:
        data['redirect_uri'] = redirect_uri
    try:
        response = requests.post(TOKEN_URL, data=data, timeout=timeout)
    except requests.RequestException as exc:
        raise IntervalsError('Kunde inte nå Intervals.icu.') from exc
    return _token_response(response)


def _token_response(response):
    try:
        payload = response.json()
    except ValueError as exc:
        raise IntervalsError('Intervals.icu returnerade ett ogiltigt svar.') from exc
    if not response.ok or payload.get('error') or not payload.get('access_token'):
        raise IntervalsError('Intervals.icu kunde inte godkänna anslutningen.')
    return payload


def _auth_kwargs(auth):
    """Returnerar requests-kwargs (headers / auth) för OAuth eller API-nyckel."""
    if isinstance(auth, str):
        token = auth.strip()
        if not token:
            raise IntervalsError('Intervals.icu-token saknas.')
        return {'headers': {'Authorization': f'Bearer {token}'}}
    if isinstance(auth, dict):
        if auth.get('api_key'):
            return {'auth': ('API_KEY', str(auth['api_key']).strip())}
        if auth.get('access_token'):
            return {'headers': {'Authorization': f"Bearer {str(auth['access_token']).strip()}"}}
    raise IntervalsError('Intervals.icu är inte anslutet.')


def api_get(auth, path, params=None, timeout=20):
    """Gör ett GET-anrop mot Intervals.icu REST API v1."""
    kwargs = _auth_kwargs(auth)
    try:
        response = requests.get(
            API_BASE_URL + path,
            params=params,
            timeout=timeout,
            **kwargs,
        )
    except requests.RequestException as exc:
        raise IntervalsError('Kunde inte nå Intervals.icu API.') from exc
    if response.status_code in (401, 403):
        raise IntervalsError('Intervals.icu-åtkomsten är ogiltig eller återkallad.')
    if response.status_code == 429:
        raise IntervalsRateLimited('Intervals.icu begränsar anropen tillfälligt.')
    if not response.ok:
        raise IntervalsError(f'Intervals.icu API svarade med status {response.status_code}.')
    try:
        return response.json()
    except ValueError as exc:
        raise IntervalsError('Intervals.icu returnerade ett ogiltigt JSON-svar.') from exc


def athlete_profile(auth, athlete_id='0'):
    """Hämta grundprofil för verifiering av nyckel/token."""
    aid = str(athlete_id or '0').strip() or '0'
    return api_get(auth, f'/athlete/{aid}')


def athlete_activities(auth, oldest_date, newest_date=None, athlete_id='0'):
    """Hämta aktiviteter inom ett datumspann (YYYY-MM-DD)."""
    aid = str(athlete_id or '0').strip() or '0'
    params = {'oldest': str(oldest_date)[:10]}
    if newest_date:
        params['newest'] = str(newest_date)[:10]
    data = api_get(auth, f'/athlete/{aid}/activities', params=params)
    return data if isinstance(data, list) else []


def athlete_wellness(auth, oldest_date, newest_date=None, athlete_id='0'):
    """Hämta dagliga wellness-poster (sömn, HRV, vilopuls, stress, m.m.)."""
    aid = str(athlete_id or '0').strip() or '0'
    params = {'oldest': str(oldest_date)[:10]}
    if newest_date:
        params['newest'] = str(newest_date)[:10]
    data = api_get(auth, f'/athlete/{aid}/wellness', params=params)
    return data if isinstance(data, list) else []


def stable_activity_id(raw_id):
    """Deterministiskt, kollisionsfritt positivt BIGINT för ett Intervals-ID."""
    text = str(raw_id or '').strip()
    if not text:
        raise ValueError('Aktivitets-ID saknas.')
    digest = hashlib.sha256(f'intervals:{text}'.encode('utf-8')).digest()
    value = int.from_bytes(digest[:8], 'big') & _ID_MASK
    return _ID_PREFIX | value


def _type_key(sport_type):
    value = str(sport_type or '').strip().lower()
    if value in ('trailrun', 'trail_run', 'trail_running'):
        return 'trail_running'
    if value in ('virtualrun', 'virtual_run', 'treadmill', 'treadmill_running'):
        return 'treadmill_running'
    if value in ('run', 'running', 'race', 'track'):
        return 'running'
    if value in ('weighttraining', 'weight_training', 'workout', 'strength', 'crossfit'):
        return 'strength_training'
    if 'ride' in value or value in ('cycling', 'bike', 'gravelride', 'mountainbikeride'):
        return 'cycling'
    if value in ('swim', 'swimming', 'openwaterswim'):
        return 'swimming'
    if value in ('walk', 'walking'):
        return 'walking'
    if value in ('hike', 'hiking'):
        return 'hiking'
    return value or 'other'


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_round(value):
    num = _num(value)
    return int(round(num)) if num is not None else None


def normalize_activity(activity):
    """Konvertera en Intervals.icu-aktivitet till Trainyzes standardformat."""
    if not isinstance(activity, dict):
        raise ValueError('Ogiltig aktivitet.')
    raw_id = activity.get('id')
    activity_id = stable_activity_id(raw_id)
    moving = _num(activity.get('moving_time'))
    elapsed = _num(activity.get('elapsed_time'))
    duration = moving if moving is not None and moving > 0 else elapsed
    is_race = bool(activity.get('race'))
    source_label = activity.get('device_name') or activity.get('source') or 'Intervals.icu'
    return {
        'activityId': activity_id,
        'externalActivityId': str(raw_id),
        'source': 'intervals',
        'activityName': activity.get('name') or 'Intervals-aktivitet',
        'activityType': {'typeKey': _type_key(activity.get('type'))},
        'startTimeLocal': activity.get('start_date_local'),
        'distance': _num(activity.get('distance')),
        'duration': duration,
        'elapsedDuration': elapsed,
        'averageHR': _num(activity.get('average_heartrate')),
        'maxHR': _num(activity.get('max_heartrate')),
        'elevationGain': _num(activity.get('total_elevation_gain')),
        'avgPower': _num(activity.get('average_watts')),
        'maxPower': _num(activity.get('max_watts')),
        'averageCadence': _num(activity.get('average_cadence')),
        'calories': _num(activity.get('calories')),
        'trainingLoad': _num(activity.get('icu_training_load')),
        'locationName': None,
        'manufacturer': str(source_label),
        'intervalsUrl': f'https://intervals.icu/activities/{raw_id}',
        'eventType': {'typeKey': 'race' if is_race else 'uncategorized'},
    }


def _scale_readiness(value):
    num = _num(value)
    if num is None or num <= 0:
        return None
    if num <= 10:
        return int(round(num * 10))
    return int(round(min(100.0, num)))


def _scale_stress(value):
    num = _num(value)
    if num is None or num <= 0:
        return None
    # Intervals subjektiva stresskala är 1–4; Garmin/enhetsvärden ligger på 0–100.
    if num <= 4:
        return int(round(num * 25))
    return int(round(min(100.0, num)))


def normalize_wellness_day(record):
    """Konvertera en Intervals.icu wellness-dag till Trainyzes health_history-form.

    Returnerar ``None`` om posten saknar ett giltigt ISO-datum (YYYY-MM-DD)
    eller saknar alla hälsomätvärden.
    """
    if not isinstance(record, dict):
        return None
    day_str = str(record.get('id') or '')[:10]
    if not _DATE_RE.match(day_str):
        return None
    sleep_secs = _num(record.get('sleepSecs'))
    sleep_hours = round(sleep_secs / 3600.0, 2) if sleep_secs and sleep_secs > 0 else None
    sleep_score = _int_round(record.get('sleepScore'))
    if sleep_score is not None and not (0 <= sleep_score <= 100):
        sleep_score = None
    hrv_raw = _num(record.get('hrv'))
    hrv_avg = int(round(hrv_raw)) if hrv_raw and hrv_raw > 0 else None
    rhr_raw = _num(record.get('restingHR'))
    resting_hr = int(round(rhr_raw)) if rhr_raw and rhr_raw > 0 else None
    readiness = _scale_readiness(record.get('readiness'))
    stress_avg = _scale_stress(record.get('stress'))
    if all(v is None for v in (sleep_hours, sleep_score, hrv_avg, resting_hr, readiness, stress_avg)):
        return None
    return {
        'date': day_str,
        'sleep_score': sleep_score,
        'sleep_hours': sleep_hours,
        'hrv_avg': hrv_avg,
        'resting_hr': resting_hr,
        'readiness': readiness,
        'stress_avg': stress_avg,
    }


def date_window(days, today=None):
    """Returnerar (oldest_iso, newest_iso) för de senaste ``days`` dagarna."""
    end = today or date.today()
    start = end - timedelta(days=max(1, min(365, int(days))))
    return start.isoformat(), end.isoformat()


def verify_webhook_secret(supplied, expected):
    """Konstant-tidsverifiering av webhook-hemlighet."""
    if not expected or not supplied:
        return False
    return hmac.compare_digest(str(supplied).strip(), str(expected).strip())


def parse_webhook_events(payload):
    """Extrahera normaliserade händelser från en Intervals.icu-webhook."""
    if not isinstance(payload, dict):
        return []
    raw_events = payload.get('events')
    if not isinstance(raw_events, list):
        raw_events = [payload] if payload.get('type') else []
    out = []
    for item in raw_events:
        if not isinstance(item, dict):
            continue
        event_type = str(item.get('type') or '').strip().upper()
        athlete_id = str(item.get('athlete_id') or '').strip()
        if not event_type or not athlete_id:
            continue
        activity = item.get('activity') if isinstance(item.get('activity'), dict) else {}
        out.append({
            'type': event_type,
            'athlete_id': athlete_id,
            'activity_id': str(activity.get('id') or item.get('activity_id') or '') or None,
            'date': str(item.get('date') or '')[:10] or None,
        })
    return out
