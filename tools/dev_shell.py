"""Lokal utvecklingsserver för Trainyzes frontend – webbsidan och mobilappen.

Ingen databas, ingen Garmin, ingen Python-miljö behövs; bara Python 3.

    python3 tools/dev_shell.py              # påhittad data (mock), http://localhost:3100
    python3 tools/dev_shell.py --g3         # din riktiga data direkt från G3 (hemmanätet/Tailscale), skrivskyddat
    python3 tools/dev_shell.py --prod       # din riktiga data via trainyze.com (internet), skrivskyddat
    python3 tools/dev_shell.py --prod --skriv   # riktig data, även ändringar tillåts
    python3 tools/dev_shell.py --lan        # nås även från telefonen (samma nät/Tailscale)

Sidor:
    /            webbsidan (public/index.html)
    /app/        mobilappen (public/app/)
    /__iphone/   iPhone 15 Pro-simulatorn som visar /app/ (tools/iphone/)

--g3 skickar alla /api/-anrop direkt till Trainyze på G3 (port 3000), först via
Tailscale (100.82.234.62) och annars via hemmanätet (192.168.1.195). Snabbast och
oberoende av internet och Cloudflare. --prod går i stället via trainyze.com.
I båda lägena loggar du in med ditt vanliga konto en gång; sessionskakan sparas
bara för localhost (i simulatorns egen Chrome-profil, i upp till 30 dagar). Skrivskyddat läge
släpper bara igenom inloggning och utloggning – allt annat som skulle ändra
något (plan, anteckningar, coachfrågor som kan flytta pass) stoppas med ett
tydligt besked. Lägg till --skriv när du verkligen vill testa sådant.

Servern skickar samma Content-Security-Policy som produktionen, utom att
inbäddning från samma origin tillåts (simulatorn visar appen i en iframe).
Endast för utveckling – aldrig i produktion.
"""
import argparse
import http.client
import json
import math
import mimetypes
import random
import ssl
import sys
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
from urllib.parse import parse_qsl, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import activity_names
import plan_add
import adaptive_plan
import endurance_score
import pace_adapt
import plan_adjust
import plan_calendar
import plan_styles
import plan_builder
import recovery_model
import runner_profile
import season_plan
import strength_overview
import strength_program
import training_engine
import training_status
import vdot
from app_language import (
    LANGUAGE_COOKIE, LANGUAGE_HEADER, app_language, catalog_script, clear_catalog_cache,
    render_app_html, render_manifest, translate_api,
)

MOCK_RUNNER_PROFILE = runner_profile.normalize({})
MOCK_GOAL = {'goal_title': 'Mitt första 10 km-lopp', 'goal_deadline': None,
             'current_best': None, 'secondary_goal': None, 'start_date': None}
MOCK_VDOT = None
PUBLIC = ROOT / 'public'
IPHONE = Path(__file__).resolve().parent / 'iphone'
PROD_HOST = 'trainyze.com'
BETA_HOST = 'g3.tail91d6c1.ts.net'
# Trainyze på G3 lyssnar på port 3000. Tailscale först (fungerar även borta),
# sedan hemmanätet.
G3_CANDIDATES = [('100.82.234.62', 3000), ('192.168.1.195', 3000)]
UPSTREAM = None  # (scheme, host, port), sätts i main()
WRITE_ALLOWED_READONLY = {'/api/login', '/api/logout'}
mimetypes.add_type('application/manifest+json', '.webmanifest')
CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'self'; "
    "script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https://tile.openstreetmap.org; "
    "connect-src 'self' https://tiles.openfreemap.org https://api.open-meteo.com https://archive-api.open-meteo.com; "
    "form-action 'self'"
)

ARGS = None


def asset_version():
    files = [p for p in list(PUBLIC.rglob('*')) + list(IPHONE.rglob('*')) if p.is_file()]
    return str(int(max(p.stat().st_mtime for p in files)))


# ── Påhittad data ──────────────────────────────────────────────────────────
PLAN_EPOCH = date(2025, 12, 29)


def plan_week_dow(d):
    monday = d - timedelta(days=d.weekday())
    return (monday - PLAN_EPOCH).days // 7 + 1, d.weekday()


# Flyttade pass i mockläget: id → (vecka, dag, km), så att en flytt syns efter omladdning.
MOCK_MOVES = {}
# Borttagna pass i mockläget, så att de håller sig borta efter omladdning.
MOCK_DELETED = set()
MOCK_ADDED = []  # pass som lagts till med POST /api/plan/sessions
MOCK_CHECKINS = adaptive_plan.AdaptivePlanStore()
MOCK_USER_ID = 2


def mock_plan():
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    pattern = [
        ('easy', 'Lugnt Z2', 8, 'Lugn puls, du ska kunna prata hela vägen.'),
        ('run', 'Intervaller 6×1000 m', 10, '2 km uppvärmning\n6×1000 m i 4:05/km, 2 min joggvila\n2 km nedjogg'),
        ('lift', 'Styrka – underkropp', None, 'Knäböj 4×6 · Rumänsk marklyft 3×8 · Utfall 3×10/ben'),
        ('easy', 'Återhämtning', 6, 'Mycket lugnt, gärna mjukt underlag.'),
        ('rest', 'Vila', None, 'Planerad vila.'),
        ('run', 'Tempopass', 11, '3 km uppv. + 5 km tempo i 4:20/km + 3 km nedv.'),
        ('easy', 'Långpass', 16, 'Jämnt och lugnt, sista 2 km lite snabbare.'),
    ]
    sessions = []
    mode = MOCK_PLAN_MODE['mode']
    for offset in range(21):
        d = monday + timedelta(days=offset)
        if mode != 'demo' and d >= today:
            continue  # borttagen eller ersatt av planbyggaren; historiken ligger kvar
        typ, title, km, detail = pattern[offset % 7]
        week, dow = plan_week_dow(d)
        status = 'planned'
        if d < today:
            status = 'missed' if offset == 3 else 'completed'
        if 1000 + offset in MOCK_DELETED:
            continue
        moved = MOCK_MOVES.get(1000 + offset)
        if moved:
            week, dow, km = moved
        sessions.append({
            'id': 1000 + offset, 'week': week, 'dow': dow, 'type': typ, 'title': title,
            'km': km, 'detail': detail, 'status': status,
            'ai_note': 'Trainyze planmotor',
            'strength_recommendations': [], 'strength_recommendation_text': '',
        })
    if mode == 'built':
        sessions += [s for s in mock_built_sessions() if s['id'] not in MOCK_DELETED]
    return {'sessions': sessions + [dict(s) for s in MOCK_ADDED]}


def mock_today():
    today = date.today()
    plan = mock_plan()['sessions']
    week, dow = plan_week_dow(today)
    session = next((s for s in plan if s['week'] == week and s['dow'] == dow and s['type'] != 'rest'), None)
    return {
        'date': today.isoformat(), 'mode': 'active', 'action': 'keep' if session else 'no_session',
        'tone': 'good', 'headline': 'Kör passet som planerat' if session else 'Vilodag – njut av den',
        'summary': 'Kör passet som planerat',
        'detail': 'Sömnen och HRV ligger inom din normala nivå och belastningen är balanserad (ACWR 1,05).',
        'reasons': ['HRV inom baslinjen', 'Sömn 7 h 42 min', 'ACWR 1,05'],
        'signals': [], 'warnings': [], 'confidence': 'high', 'dataQuality': 'good',
        'session': session, 'proposedChange': None, 'readiness': 74,
        'checkin': MOCK_CHECKINS.get_checkin(MOCK_USER_ID, today), 'decisionId': 'mock', 'lastEvaluatedAt': time.time(),
        'coachBriefing': {
            'purpose': 'Höja tröskeln och vänja benen vid 10 km-fart.',
            'execution': 'Jämna intervaller – sista ska kännas som den första. Stanna hellre en rep tidigare än att tappa form.',
            'rpe': '7–8 av 10 på intervallerna',
            'tips': 'Ta joggvilan på riktigt; gå inte.',
            'fueling': 'Lätt måltid 2–3 h innan, vatten under passet räcker.',
        } if session else {},
    }


def mock_health():
    return {**mock_stress_day(date.today()), **{
        'date': date.today().isoformat(),
        'readiness': {'score': 71, 'level': 'HIGH', 'feedback': 'Redo'},
        'hrv': {'lastNightAvg': 62, 'weeklyAvg': 59, 'status': 'BALANCED', 'pct': 105,
                'balancedLow': 52, 'balancedUpper': 68, 'component': 80},
        'restingHR': {'value': 46, 'sevenDayAvg': 47, 'min': 44},
        'sleep': {'totalSec': 27720, 'deepSec': 5300, 'remSec': 6100, 'score': 82,
                  'deepPct': 19, 'remPct': 22, 'lightPct': 54, 'awakePct': 5,
                  'sourceDate': date.today().isoformat(), 'fallback': False},
        'bodyBattery': {'current': 78, 'max': 92, 'charged': 61, 'drained': 34},
        'respiration': {'avg': 14, 'sleepAvg': 13},
        'spo2': {'avg': 96, 'min': 91},
    }}


def mock_cns_history(days=30):
    """30 dagar CNS ur recovery_model med påhittade nätter och pass, så att
    kurvan i mockläget följer samma modell som servern."""
    rng = random.Random(7)
    today = date.today()
    rows, loads = [], {}
    for i in range(days + 32, -1, -1):
        d = today - timedelta(days=i)
        tired = 1 if d.weekday() in (2, 6) else 0  # dagen efter kvalitetspass och långpass
        block = 5 * math.sin(i / 9)  # tyngre och lättare veckor
        rows.append({'date': d.isoformat(), 'hrv_avg': 60 + block - 4 * tired + rng.gauss(0, 2.5),
                     'resting_hr': 46 + 2 * tired + rng.gauss(0, 1), 'sleep_hours': 7.4 + rng.gauss(0, 0.6),
                     'deep_pct': 19, 'rem_pct': 22, 'awake_pct': 5})
        if d.weekday() in (1, 5):
            loads[d.isoformat()] = 140 + rng.uniform(-20, 40)
        elif d.weekday() in (0, 3):
            loads[d.isoformat()] = 60
    dates = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    values = recovery_model.cns_history(rows, loads, dates)
    # Dagens förlopp: vaknade 06:40, ett lugnt pass i morse och ett intervallpass kl 17.
    midnight = int(time.mktime(today.timetuple())) * 1000
    hour = 3600 * 1000
    morning = 88
    steps = recovery_model.cns_intraday(morning, [
        {'start': midnight + 7 * hour, 'end': midnight + 7 * hour + 40 * 60000, 'load': 45, 'name': 'Lugnt morgonjogg'},
        {'start': midnight + 17 * hour, 'end': midnight + 18 * hour + 5 * 60000, 'load': 120, 'name': 'Intervaller 5 × 1 km'},
    ], chronic_tl=70)
    now = int(time.time() * 1000)
    done = [s for s in steps if s['time'] <= now]
    score = done[-1]['score'] if done else morning
    values[-1].update(score=score, morning=morning, penalty=morning - score)
    today_block = {'date': today.isoformat(), 'morning': morning, 'score': score, 'now': now,
                   'wake': midnight + int(6.67 * hour), 'steps': steps}
    scores = [v['score'] for v in values if v['score'] is not None]
    return {'today': today_block, 'days': days, 'avg': round(sum(scores) / len(scores)), 'values': values, 'source': 'trainyze'}


def mock_stress_day(day):
    """Påhittat dygn med stress per kvart: lugn natt, toppar på dagen och ett pass."""
    rng = random.Random(day.toordinal())
    midnight = int(time.mktime(day.timetuple())) * 1000
    now = int(time.time() * 1000)
    curve, minutes, activity = [], {'rest': 0, 'low': 0, 'medium': 0, 'high': 0}, 0
    workout = 17 if day.weekday() in (1, 3, 5) else None
    for q in range(96):
        ts = midnight + q * 15 * 60000
        if ts > now:
            break
        hour = q / 4
        if workout is not None and workout <= hour < workout + 1:
            curve.append([ts, None])
            activity += 15
            continue
        base = 12 if hour < 6.5 else 30 + 18 * math.sin((hour - 7) / 3) + rng.uniform(-10, 22)
        value = max(1, min(99, round(base + (25 if rng.random() < 0.06 else 0))))
        curve.append([ts, value])
        key = 'rest' if value <= 25 else 'low' if value <= 50 else 'medium' if value <= 75 else 'high'
        minutes[key] += 15
    vals = [v for _, v in curve if v is not None]
    if not vals:
        return {}
    return {'stress': {'avg': round(sum(vals) / len(vals)), 'max': max(vals), 'source': 'trainyze',
                       'day': {'curve': curve, 'minutes': minutes, 'activityMin': activity}}}


def mock_stress_history():
    today = date.today()
    days = [today - timedelta(days=i) for i in range(44, -1, -1)]
    return {'days': 45, 'source': 'trainyze',
            'values': [{'date': d.isoformat(), 'value': mock_stress_day(d).get('stress', {}).get('avg')} for d in days]}


def mock_activities():
    out = []
    today = date.today()
    kinds = [('running', 'Intervaller', 10400, 2820, 158), ('running', 'Lugn löpning', 8100, 2950, 136),
             ('strength_training', 'Styrka', 0, 2700, 112), ('running', 'Långpass', 16200, 5600, 141)]
    for i, (typ, name, dist, dur, hr) in enumerate(kinds):
        d = today - timedelta(days=1 + i * 2)
        out.append({'activityId': 9000 + i, 'activityName': name, 'startTimeLocal': f'{d.isoformat()} 17:30:00',
                    'distance': dist, 'duration': dur, 'averageHR': hr, 'activityType': {'typeKey': typ}})
    return {'activities': activity_names.apply_all(out, MOCK_ACTIVITY_NAMES), 'source': 'mock'}


MOCK_ACTIVITY_NAMES = {}


def mock_endurance_score():
    today = date.today()
    recent = mock_activities()['activities']
    history = [
        {**activity, 'date': today - timedelta(days=1 + i * 2 + week * 7)}
        for week in range(12)
        for i, activity in enumerate(recent)
    ]
    return endurance_score.compute(history, today)


def mock_activity_detail(activity_id):
    """Passvyn för ett påhittat pass: bara rubrik och nyckeltal, ingen karta."""
    raw = next((a for a in mock_activities()['activities'] if a['activityId'] == activity_id), None)
    if raw is None:
        return None
    dist, dur = raw['distance'], raw['duration']
    return {'activity': {
        'id': activity_id, 'name': raw['activityName'], 'type': raw['activityType']['typeKey'],
        'date': raw['startTimeLocal'], 'location': 'Göteborg',
        'overview': {'distance': dist, 'movingDuration': dur, 'averageHR': raw['averageHR'],
                     'pace': dur / (dist / 1000) if dist else None},
        'route': [], 'series': [], 'heartRateZones': [], 'powerZones': [], 'laps': [],
    }}


def mock_training_status():
    today = date.today()
    days = [today - timedelta(days=i) for i in range(42)]
    activities = [
        {'date': day, 'raw': {'duration': (4000, 3600, 4700, 3100, 4200, 3300)[i // 7],
                              'averageHR': 145}}
        for i, day in enumerate(days) if i % 2 == 0
    ]
    metrics = [{'date': day, 'lactate_pace': 242 if i < 14 else 250}
               for i, day in enumerate(days)]
    health = [
        {'date': today - timedelta(days=i),
         'hrv_avg': (65, 57, 55, 62, 58, 61)[i // 7] if i < 42 else 60,
         'resting_hr': (45, 48, 49, 46, 47, 46)[i // 7] if i < 42 else 47}
        for i in range(training_status.RESPONSE_HISTORY_DAYS)
    ]
    return training_status.assess(activities, metrics, health, today)


def mock_strength_rows():
    """Två pass i veckan i ett halvår med långsamt ökande vikter och ett uppehåll i oktober."""
    today = date.today()
    rows, rid = [], 0
    lifts_a = [('Knäböj', 70, 5), ('Bänkpress', 55, 6), ('Rodd', 35, 8)]
    lifts_b = [('Marklyft', 90, 5), ('Axelpress', 30, 8), ('Latsdrag', 45, 10)]
    for week in range(26, 0, -1):
        if 8 <= week <= 10:
            continue
        for offset, lifts in ((1, lifts_a), (4, lifts_b)):
            day = today - timedelta(weeks=week, days=-offset)
            if day >= today:
                continue
            gain = (26 - week) * 0.6 - (3 if week < 8 else 0)
            for name, base, reps in lifts:
                rid += 1
                rows.append({'id': rid, 'session_id': day.isoformat(), 'exercise': name, 'sets': 3,
                             'reps': reps, 'weight': round((base + gain) / 2.5) * 2.5, 'created_at': 0})
    return rows


def mock_strength_overview(days=90):
    today = date.today()
    entries = strength_overview.normalize_rows(mock_strength_rows(), {}, today)
    payload = strength_overview.overview(entries, today, days)
    payload['todaySession'] = {'sessionId': today.isoformat(), 'activity': None, 'rows': []}
    return payload


def mock_strength_program():
    today = date.today()
    week, _ = plan_week_dow(today)
    return {**strength_program.program('heavy', {}, today),
            'week': week, 'isoWeek': today.isocalendar().week, 'phase': 'Bas'}


# Planbyggaren i mockläget: Hugos exempel, halvmaraton på 1:45 i maj, med den
# riktiga planmotorn. Två kvalitetspass på måltempo ger tempoanpassningen något att visa.
MOCK_RACE = {'date': date(2027, 5, 22), 'distance': 'half', 'seconds': 6300, 'label': 'Göteborgsvarvet'}
MOCK_PLAN_STYLE = {'style': None}
# Planbyggaren: valen (None = inga) och planens läge. 'demo' = den påhittade
# planen i mock_plan(), 'cleared' = borttagen, 'built' = byggd av planbyggaren.
MOCK_SETUP = {'value': None}
MOCK_PLAN_MODE = {'mode': 'demo'}
MOCK_BASE_KM = 32
MOCK_VDOT_NOW = 42.6


def mock_race():
    setup = MOCK_SETUP['value']
    if not setup:
        return MOCK_RACE
    return {'date': date.fromisoformat(setup['raceDate']), 'distance': setup['distance'],
            'seconds': setup['goalSeconds'],
            'label': setup['raceName'] or season_plan.RACE_LABELS[setup['distance']]}


def mock_frames(zones):
    race = mock_race()
    setup = MOCK_SETUP['value'] or {}
    return season_plan.build(race['date'], race['distance'], MOCK_BASE_KM, 12,
                             plan_calendar.plan_week(date.today()), zones=zones,
                             goal_seconds=race['seconds'], race_name=race['label'],
                             peak_override=setup.get('peakKm'))


def mock_training(query, skeleton=False):
    today = date.today()
    current = plan_calendar.plan_week(today)
    style = query.get('style') or MOCK_PLAN_STYLE['style']
    if style and not plan_styles.valid(style):
        return None
    race, setup = mock_race(), MOCK_SETUP['value']
    goal_vdot = vdot.goal_vdot(season_plan.RACE_KM[race['distance']], race['seconds'])
    held = {'discipline': 'run', 'kind': 'threshold', 'repVerdict': 'on_target', 'flags': [],
            'headline': 'Intervallerna på måltempo'}
    rows = [{'date': today - timedelta(days=d), 'title': t, 'status': 'completed', 'execution': held}
            for d, t in ((3, 'Tröskel 3 × 10 min'), (6, 'Intervaller 5 × 3 min'))]
    adapted = pace_adapt.adapt(MOCK_VDOT_NOW, rows, today, goal_vdot)
    zones, goal_zones = vdot.paces(adapted['vdot']), vdot.paces(goal_vdot)
    frames = mock_frames(zones)
    athlete = {**MOCK_RUNNER_PROFILE, 'experience': 'recreational'}
    profile = plan_builder.profile_for(setup, athlete) if setup else plan_styles.profile_for(style, athlete)
    count = 120 if skeleton else int(query.get('weeks') or 1)
    first = current + (0 if skeleton or query.get('from') == 'current' else 1)
    counts, seen, weeks = {}, {}, []
    for f in frames:
        counts[f['phase']] = counts.get(f['phase'], 0) + 1
    for f in frames:
        index = seen.get(f['phase'], 0)
        seen[f['phase']] = index + 1
        if not first <= f['week'] < first + count:
            continue
        frame = {**f, 'indexInPhase': index}
        built = training_engine.build_week(
            frame, zones, profile, race['distance'], None,
            goal_zones if f['phase'] in ('sharpen', 'taper', 'race') else None,
            today.weekday() if f['week'] == current else 0, race['date'].weekday(),
            race['label'], **(plan_builder.engine_options(setup, frame) if setup
                              else plan_styles.engine_options(style, frame)))
        monday = plan_calendar.plan_monday(f['week'])
        sessions = [{**x, 'date': (monday + timedelta(days=x['dow'])).isoformat()} for x in built['sessions']]
        if skeleton and f['week'] != current:
            sessions = [{k: x.get(k) for k in ('dow', 'day', 'date', 'kind', 'type', 'title', 'km', 'zone', 'slot')}
                        for x in sessions]
        weeks.append({**{k: f[k] for k in ('week', 'isoWeek', 'monday', 'phase', 'phaseLabel', 'aim',
                                           'recovery', 'targetKm', 'longRunKm')},
                      'indexInPhase': index, 'phaseWeeks': counts[f['phase']], 'phaseWeekNumber': index + 1,
                      'sessions': sessions, 'summary': built['summary'], 'checks': built['checks'],
                      'existing': {'planned': 0, 'kept': 0}})
    return {'available': True,
            'race': {'date': race['date'].isoformat(), 'distance': race['distance'], 'label': race['label'],
                     'daysLeft': (race['date'] - today).days, 'goalSeconds': race['seconds']},
            'vdot': adapted['vdot'], 'lthr': None, 'adapt': adapted,
            'style': plan_styles.catalogue(style, athlete['experience']),
            'profile': {'experience': 'recreational', 'days': profile['preferredDays'],
                        'longRunDay': profile['longRunDay'], 'sessionsPerWeek': profile['sessionsPerWeek']},
            'from': 'current' if skeleton else query.get('from', 'next'), 'skeleton': skeleton, 'weeks': weeks,
            'setup': setup}


def mock_season():
    current = plan_calendar.plan_week(date.today())
    race = mock_race()
    weeks = mock_frames(vdot.paces(MOCK_VDOT_NOW))
    for w in weeks:
        w.update(actualKm=0, actualLongKm=0, plannedKm=0, current=w['week'] == current, past=False,
                 status=season_plan.week_status(w['targetKm'], 0, 0, False, w['week'] == current))
    return {'available': True,
            'race': {'date': race['date'].isoformat(), 'distance': race['distance'], 'label': race['label'],
                     'goalSeconds': race['seconds'], 'weeksLeft': weeks[-1]['week'] - current},
            'baseKm': MOCK_BASE_KM, 'baseLongKm': 12, 'peakKm': max(w['targetKm'] for w in weeks),
            'peakOverride': (MOCK_SETUP['value'] or {}).get('peakKm'),
            'vdot': MOCK_VDOT_NOW, 'currentWeek': current, 'weeks': weeks}


def mock_plan_builder():
    today = date.today()
    race = mock_race()
    return {'setup': MOCK_SETUP['value'], 'hasPlan': MOCK_PLAN_MODE['mode'] != 'cleared',
            'plannedSessions': sum(1 for s in mock_plan()['sessions'] if s['status'] == 'planned'),
            'target': {'distance': race['distance'], 'goalSeconds': race['seconds'],
                       'raceDate': race['date'].isoformat()},
            'profile': {'days': MOCK_RUNNER_PROFILE['preferredDays'], 'longRunDay': MOCK_RUNNER_PROFILE['longRunDay'],
                        'experience': 'recreational'},
            'baseKm': MOCK_BASE_KM, 'baseLongKm': 12, 'vdot': MOCK_VDOT_NOW,
            'requirements': plan_builder.requirements(race['distance'], race['seconds'], race['date'], today,
                                                      MOCK_BASE_KM, MOCK_VDOT_NOW, 'recreational')}


def mock_built_sessions():
    """Planbyggarens fyra första veckor som rader i plan_sessions."""
    data = mock_training({'weeks': 4, 'from': 'current'})
    rows = []
    for w in data['weeks']:
        for i, x in enumerate(w['sessions']):
            rows.append({'id': 3000 + len(rows), 'week': w['week'], 'dow': x['dow'], 'type': x['type'],
                         'title': x['title'], 'km': x['km'], 'detail': x['detail'] + ' · Syfte: ' + x['purpose'],
                         'status': 'planned', 'ai_note': 'Trainyze planmotor',
                         'strength_recommendations': [], 'strength_recommendation_text': ''})
    return rows


MOCK_GET = {
    '/api/season-plan': mock_season,
    '/api/plan-builder': mock_plan_builder,
    '/api/session': lambda: {'authenticated': True, 'username': 'demo', 'userId': MOCK_USER_ID, 'isAdmin': False,
                             'garminConnected': True, 'stravaConfigured': False, 'stravaConnected': False,
                             'stravaAthlete': None, 'csrfToken': 'dev',
                             'premium': {'active': True, 'source': 'beta', 'features': ['plan_edit']}},
    '/api/goals': lambda: {'goal': MOCK_GOAL},
    '/api/runner-profile': lambda: runner_profile.payload(MOCK_RUNNER_PROFILE),
    '/api/training-paces': lambda: {'anchor': {}, 'bands': {}, 'vdot': vdot.current(manual=MOCK_VDOT)},
    '/api/vdot': lambda: vdot.current(manual=MOCK_VDOT),
    '/api/today': mock_today,
    '/api/training-status': mock_training_status,
    '/api/endurance-score': mock_endurance_score,
    '/api/health': mock_health,
    '/api/strength/overview': mock_strength_overview,
    '/api/strength/program': mock_strength_program,
    '/api/health/spark': lambda: {'sleep': [74, 80, 68, 85, 79, 77, 82], 'hrv': [55, 58, 61, 57, 60, 59, 62],
                                  'rhr': [48, 47, 47, 49, 46, 47, 46], 'strain': [35, 62, 20, 48, 70, 15, 41]},
    '/api/plan': mock_plan,
    '/api/activities': mock_activities,
}

COACH_REPLIES = [
    'Du ligger bra till. Senaste fyra veckorna har du ökat volymen med **8 %** utan att vilopulsen stigit.\n\n'
    '- Fortsätt med en kvalitetsdag och ett långpass i veckan\n- Håll lugna pass verkligen lugna',
    'Fokusera på jämnhet i dag. Börja försiktigt – första intervallen ska kännas lite för lätt.',
    'Sömnen har varit stabil, i snitt **7 h 31 min** senaste veckan. Djupsömnen ligger på 19 %, vilket är bra.',
]


# ── Server ─────────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = 'TrainyzeDev/2'

    def log_message(self, fmt, *args):  # tystare: bara fel
        if ARGS.verbose or (len(args) > 1 and str(args[1])[:1] in '45'):
            super().log_message(fmt, *args)

    # -- svar
    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        # Samma CSP som produktionen (garmin_server.secure_response), så att det
        # som blockeras på trainyze.com också blockeras här. Enda skillnaden:
        # inbäddning från samma origin tillåts, annars kan simulatorn inte visa appen.
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(body)))
        for key, value in (extra or []):
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, data, status=200):
        path = urlparse(self.path).path
        language = self.headers.get(LANGUAGE_HEADER) if path.startswith('/api/') else None
        if language == 'en':
            data = translate_api(data, path, status)
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def _redirect(self, to):
        self.send_response(302)
        self.send_header('Location', to)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _app_language(self):
        cookies = SimpleCookie(self.headers.get('Cookie', ''))
        preference = cookies.get(LANGUAGE_COOKIE)
        return app_language(preference.value if preference else None)

    def _file(self, base, rel):
        file = (base / rel).resolve()
        if base.resolve() not in file.parents or not file.is_file():
            return self._send(404, b'Not Found', 'text/plain')
        body = file.read_bytes()
        if file.suffix == '.html':
            body = body.replace(b'__ASSETV__', asset_version().encode())
        ctype = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json'):
            ctype += '; charset=utf-8'
        self._send(200, body, ctype)

    def _nutrition_preview(self, action):
        # Bilder och loggdata stannar på utvecklingsdatorn.
        if self.client_address[0] not in ('127.0.0.1', '::1'):
            return self._json({'error': 'not_found'}, 404)
        from nutrition_preview import MAX_IMAGE_BYTES, lookup_product, recognize_food, scan_barcode
        try:
            if action == 'product' and self.command in ('GET', 'HEAD'):
                args = dict(parse_qsl(urlparse(self.path).query))
                product = lookup_product(args.get('code', ''))
                return self._json({'product': product}, 200 if product else 404)
            if action in ('photo', 'scan') and self.command == 'POST':
                origin = self.headers.get('Origin')
                if origin and urlparse(origin).netloc != self.headers.get('Host'):
                    return self._json({'error': 'invalid_origin'}, 403)
                length = int(self.headers.get('Content-Length') or 0)
                if not 0 < length <= MAX_IMAGE_BYTES:
                    return self._json({'error': 'invalid_image'}, 413)
                image = self.rfile.read(length)
                if action == 'photo':
                    return self._json({'suggestions': recognize_food(image)})
                return self._json({'code': scan_barcode(image)})
        except ValueError as exc:
            code = str(exc) if str(exc) in ('invalid_image', 'invalid_barcode') else 'invalid_input'
            return self._json({'error': code}, 400)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            self.log_error('Nutrition preview (%s): %s', action, exc)
            return self._json({'error': 'preview_unavailable'}, 503)
        return self._json({'error': 'not_found'}, 404)

    # -- routing
    def _route(self):
        path = urlparse(self.path).path
        if path.startswith('/__dev/nutrition/'):
            return self._nutrition_preview(path.removeprefix('/__dev/nutrition/'))
        if path.startswith('/api/'):
            return self._proxy() if UPSTREAM else self._mock(path)
        if path == '/__dev/info':
            return self._json({'mode': ('g3' if ARGS.g3 else 'beta' if ARGS.beta else 'prod') if UPSTREAM else 'mock',
                               'upstream': f'{UPSTREAM[1]}:{UPSTREAM[2]}' if UPSTREAM else None,
                               'readonly': bool(UPSTREAM and not ARGS.skriv), 'version': asset_version()})
        if path == '/__dev/version':
            return self._json({'version': asset_version()})
        if path in ('/__iphone', '/app'):
            return self._redirect(path + '/')
        if path.startswith('/__iphone/'):
            return self._file(IPHONE, path[len('/__iphone/'):] or 'index.html')
        if path in ('/app/', '/app/index.html'):
            clear_catalog_cache()
            language = self._app_language()
            html = (PUBLIC / 'app/index.html').read_text(encoding='utf-8')
            if self.client_address[0] in ('127.0.0.1', '::1'):
                html = html.replace('</head>', '<meta name="trainyze-nutrition-preview" content="local"></head>', 1)
            rendered = render_app_html(html.replace('__ASSETV__', asset_version()), language)
            return self._send(200, rendered.encode(), 'text/html; charset=utf-8',
                              [('Content-Language', language)])
        if path == '/app/locale-catalog.js':
            return self._send(200, catalog_script().encode(), 'application/javascript')
        if path == '/app/manifest.json':
            language = self._app_language()
            manifest = (PUBLIC / 'app/manifest.json').read_text(encoding='utf-8')
            return self._send(200, render_manifest(manifest, language).encode(),
                              'application/manifest+json', [('Content-Language', language)])
        if path in ('/', ''):
            return self._file(PUBLIC, 'index.html')
        return self._file(PUBLIC, path.lstrip('/'))

    def do_GET(self):
        self._route()

    def do_HEAD(self):
        self._route()

    def do_POST(self):
        global MOCK_RUNNER_PROFILE, MOCK_GOAL, MOCK_VDOT
        path = urlparse(self.path).path
        if path.startswith('/__dev/nutrition/'):
            return self._nutrition_preview(path.removeprefix('/__dev/nutrition/'))
        if not path.startswith('/api/'):
            return self._send(405, b'Method Not Allowed', 'text/plain')
        if UPSTREAM:
            return self._proxy()
        length = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(length) or b'{}') if length else {}
        except ValueError:
            body = {}
        if path == '/api/adaptive-plan/checkin' and self.command == 'POST':
            try:
                checkin = MOCK_CHECKINS.save_checkin(MOCK_USER_ID, date.today(), body)
            except (TypeError, ValueError) as exc:
                return self._json({'error': str(exc)}, status=400)
            decision = adaptive_plan.evaluate({
                'session': mock_today()['session'], 'checkin': checkin,
            })
            return self._json({'ok': True, 'checkin': checkin, 'decision': decision})
        if path == '/api/vdot' and self.command == 'PUT':
            try:
                raw = body.get('vdot')
                value = None if raw in (None, '') else float(str(raw).replace(',', '.'))
                if value is not None and not vdot.MIN_VDOT <= value <= vdot.MAX_VDOT:
                    raise ValueError()
            except (ValueError, TypeError):
                return self._json({'message': 'VDOT måste vara mellan 25 och 85.'}, status=400)
            MOCK_VDOT = value
            return self._json(vdot.current(manual=MOCK_VDOT))
        if path == '/api/plan-builder/check':
            try:
                race_day = date.fromisoformat(str(body.get('raceDate') or '')[:10])
                return self._json(plan_builder.requirements(body.get('distance'), int(body.get('goalSeconds') or 0) or None,
                                                            race_day, date.today(), MOCK_BASE_KM, MOCK_VDOT_NOW,
                                                            'recreational'))
            except (TypeError, ValueError) as exc:
                return self._json({'error': str(exc) or 'Ange distans, mål och datum.', 'code': 'invalid_plan_setup'},
                                  status=400)
        if path == '/api/plan-builder/build':
            try:
                setup = plan_builder.normalize(body, date.today())
            except ValueError as exc:
                return self._json({'error': str(exc), 'code': 'invalid_plan_setup'}, status=400)
            req = plan_builder.requirements(setup['distance'], setup['goalSeconds'],
                                            date.fromisoformat(setup['raceDate']), date.today(),
                                            MOCK_BASE_KM, MOCK_VDOT_NOW, 'recreational')
            setup['peakKm'] = setup['peakKm'] or req['suggestedPeakKm']
            MOCK_SETUP['value'] = setup
            MOCK_PLAN_MODE['mode'] = 'built'
            MOCK_ADDED.clear()
            time.sleep(0.6)
            return self._json({'applied': len(mock_built_sessions()), 'removed': 0, 'setup': setup,
                               'requirements': req, 'weeks': []})
        if path == '/api/plan-builder' and self.command == 'DELETE':
            removed = sum(1 for s in mock_plan()['sessions'] if s['status'] == 'planned')
            MOCK_SETUP['value'] = None
            MOCK_PLAN_MODE['mode'] = 'cleared'
            MOCK_ADDED.clear()
            return self._json({'removed': removed})
        if path == '/api/plan-style':
            style = body.get('style') or None
            if style is not None and not plan_styles.valid(style):
                return self._json({'error': 'Okänt upplägg.', 'code': 'invalid_plan_style'}, status=400)
            MOCK_PLAN_STYLE['style'] = style
            return self._json(plan_styles.catalogue(style, 'recreational'))
        if path == '/api/runner-profile':
            if self.command != 'PUT':
                return self._json({'error': 'Method Not Allowed'}, status=405)
            try:
                MOCK_RUNNER_PROFILE = runner_profile.normalize(body)
            except ValueError as exc:
                return self._json({'message': str(exc)}, status=400)
            return self._json(runner_profile.payload(MOCK_RUNNER_PROFILE))
        if path == '/api/goals' and self.command == 'PUT':
            title = str(body.get('goalTitle') or '').strip()
            if not title or len(title) > 200:
                return self._json({'message': 'Skriv ett mål på max 200 tecken.'}, status=400)
            MOCK_GOAL = {'goal_title': title, 'goal_deadline': body.get('goalDeadline') or None,
                         'current_best': body.get('currentBest') or None,
                         'secondary_goal': body.get('secondaryGoal') or None,
                         'start_date': date.today().isoformat()}
            return self._json({'ok': True, 'goal': MOCK_GOAL})
        renamed = path.removeprefix('/api/activities/').removesuffix('/name')
        if self.command == 'PUT' and path.endswith('/name') and renamed.isdigit():
            raw = next((a for a in mock_activities()['activities'] if a['activityId'] == int(renamed)), None)
            if raw is None:
                return self._json({'error': 'Aktiviteten hittades inte.'}, status=404)
            try:
                name = activity_names.clean_name(body.get('name'))
            except ValueError as exc:
                return self._json({'error': str(exc), 'code': 'invalid_name'}, status=400)
            MOCK_ACTIVITY_NAMES.update(activity_names.with_name(MOCK_ACTIVITY_NAMES, renamed, name))
            if name is None:
                MOCK_ACTIVITY_NAMES.pop(renamed, None)
            original = raw.get('originalName', raw['activityName'])
            return self._json({'ok': True, 'activityId': int(renamed), 'name': name or original,
                               'originalName': original, 'customName': name is not None})
        if path == '/api/plan/sessions' and self.command == 'POST':
            try:
                session = plan_add.build(body, date.today(), vdot.current(manual=MOCK_VDOT).get('paces'))
            except ValueError as exc:
                return self._json({'error': str(exc), 'code': 'invalid_session'}, status=400)
            session.update(id=2000 + len(MOCK_ADDED), status='planned', ai_note=None,
                           strength_recommendations=[], strength_recommendation_text='')
            session.pop('date', None)
            MOCK_ADDED.append(session)
            return self._json({'ok': True, 'session': session})
        plan_id = path.removeprefix('/api/plan/')
        if self.command == 'DELETE' and plan_id.isdigit():
            session = next((s for s in mock_plan()['sessions'] if s['id'] == int(plan_id)), None)
            if not session:
                return self._json({'error': 'Passet finns inte i planen.', 'code': 'session_not_found'}, status=404)
            if session['status'] == 'completed':
                return self._json({'error': 'Ett genomfört pass kan inte tas bort.', 'code': 'session_completed'},
                                  status=409)
            MOCK_DELETED.add(int(plan_id))
            return self._json({'ok': True, 'deleted': int(plan_id)})
        move = path.removeprefix('/api/plan/').removesuffix('/move')
        if path.endswith('/move') and move.isdigit():
            try:
                target = date.fromisoformat(str(body.get('date') or '')[:10])
                result = plan_adjust.move(mock_plan()['sessions'], int(move), *plan_week_dow(target), date.today(),
                                          language=app_language(self.headers.get(LANGUAGE_HEADER, 'sv')))
            except (ValueError, plan_adjust.MoveError) as exc:
                return self._json({'error': str(exc), 'code': 'move_rejected'}, status=400)
            if not body.get('dryRun'):
                for change in result['changes']:
                    MOCK_MOVES[change['id']] = (change['toWeek'], change['toDow'], change['toKm'] or None)
            return self._json({'dryRun': bool(body.get('dryRun')), **result})
        if path == '/api/assistant':
            time.sleep(1.2)
            return self._json({'reply': random.choice(COACH_REPLIES)})
        if path == '/api/login':
            return self._json({**MOCK_GET['/api/session'](), 'ok': True, 'username': body.get('username') or 'demo'})
        return self._json({'ok': True})

    do_PUT = do_PATCH = do_DELETE = do_POST

    def _mock(self, path):
        if path in ('/api/training-plan/preview', '/api/training-plan/skeleton'):
            query = dict(parse_qsl(urlparse(self.path).query))
            data = mock_training(query, skeleton=path.endswith('skeleton'))
            if data is None:
                return self._json({'error': 'Okänt upplägg.', 'code': 'invalid_training_options'}, status=400)
            return self._json(data)
        if path.startswith('/api/health/day/') and path.endswith('/stress'):
            return self._json(mock_stress_day(date.fromisoformat(path.split('/')[4])))
        if path == '/api/strength/overview':
            query = dict(parse_qsl(urlparse(self.path).query))
            days = int(query.get('days') or 90)
            return self._json(mock_strength_overview(days if days in (30, 90, 180) else 90))
        if path == '/api/health/stress-history':
            return self._json(mock_stress_history())
        if path == '/api/health/cns-history':
            query = dict(parse_qsl(urlparse(self.path).query))
            return self._json(mock_cns_history(max(7, min(90, int(query.get('days') or 30)))))
        detail = path.removeprefix('/api/activities/')
        if detail.isdigit():
            data = mock_activity_detail(int(detail))
            return self._json(data) if data else self._json({'error': 'Aktiviteten hittades inte.'}, status=404)
        maker = MOCK_GET.get(path)
        return self._json(maker() if maker else {})

    def _proxy(self):
        path = urlparse(self.path).path
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else None
        if self.command not in ('GET', 'HEAD') and not ARGS.skriv and path not in WRITE_ALLOWED_READONLY:
            return self._json({'error': 'Skrivskyddat utvecklingsläge: ändringar mot den riktiga datan är avstängda. '
                                        'Starta med --skriv för att tillåta dem.',
                               'code': 'dev_readonly'}, status=403)
        scheme, host, port = UPSTREAM
        headers = {'Host': (host if port == 443 else f'{host}:{port}') if scheme == 'https' else f'{host}:{port}',
                   'User-Agent': 'trainyze-dev-proxy',
                   'Accept': self.headers.get('Accept', 'application/json')}
        for name in ('Cookie', 'Content-Type', 'X-CSRF-Token', LANGUAGE_HEADER):
            if self.headers.get(name):
                headers[name] = self.headers[name]
        try:
            if scheme == 'https':
                conn = http.client.HTTPSConnection(host, port, timeout=90, context=ssl.create_default_context())
            else:
                conn = http.client.HTTPConnection(host, port, timeout=90)
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as exc:
            return self._json({'error': f'{host} kunde inte nås: {exc}', 'code': 'network'}, status=502)
        extra = []
        for key, value in resp.getheaders():
            if key.lower() == 'set-cookie':
                # Kakan ska gälla localhost, inte trainyze.com.
                parts = [p for p in value.split(';') if not p.strip().lower().startswith('domain=')]
                extra.append(('Set-Cookie', ';'.join(parts)))
        if self.headers.get(LANGUAGE_HEADER) == 'en' and not resp.getheader('Content-Language'):
            # Older beta versions return Swedish display copy.
            if resp.getheader('Content-Type', '').startswith('application/json'):
                try:
                    data = json.dumps(translate_api(json.loads(data), path, resp.status), ensure_ascii=False).encode()
                except ValueError:
                    pass
        self._send(resp.status, data, resp.getheader('Content-Type', 'application/json'), extra)


def find_g3():
    """Första G3-adressen som svarar på /api/healthz."""
    for host, port in G3_CANDIDATES:
        try:
            conn = http.client.HTTPConnection(host, port, timeout=3)
            conn.request('GET', '/api/healthz')
            if conn.getresponse().status == 200:
                return ('http', host, port)
        except OSError:
            continue
    return None


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--port', type=int, default=3100)
    ap.add_argument('--lan', action='store_true', help='lyssna på alla nätverk (för telefonen)')
    ap.add_argument('--g3', action='store_true', help='riktig data direkt från G3 (hemmanätet/Tailscale)')
    ap.add_argument('--prod', action='store_true', help='riktig data via trainyze.com (internet)')
    ap.add_argument('--beta', action='store_true', help='betans API på G3 (Tailscale), nyaste serverkoden')
    ap.add_argument('--skriv', action='store_true', help='tillåt ändringar i --g3/--prod-läge')
    ap.add_argument('--verbose', action='store_true')
    ARGS = ap.parse_args()
    global UPSTREAM
    if ARGS.g3:
        UPSTREAM = find_g3()
        if not UPSTREAM:
            raise SystemExit('G3 svarar inte på port 3000 via Tailscale eller hemmanätet. '
                             'Prova --prod (via trainyze.com) eller kontrollera att Tailscale är på.')
    elif ARGS.beta:
        UPSTREAM = ('https', BETA_HOST, 8444)
    elif ARGS.prod:
        UPSTREAM = ('https', PROD_HOST, 443)
    host = '0.0.0.0' if ARGS.lan else '127.0.0.1'
    source = f'G3 ({UPSTREAM[1]})' if ARGS.g3 else 'G3 beta' if ARGS.beta else 'trainyze.com'
    mode = (f'live data from {source}' + ('' if ARGS.skriv else ' (read-only)')) if UPSTREAM else 'mock data'
    print(f'Trainyze dev – {mode}', flush=True)
    print(f'  Website:   http://localhost:{ARGS.port}/', flush=True)
    print(f'  Mobile app: http://localhost:{ARGS.port}/app/', flush=True)
    print(f'  iPhone:     http://localhost:{ARGS.port}/__iphone/', flush=True)
    ThreadingHTTPServer((host, ARGS.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
