"""Planbyggaren: löparens egna val (mål, dagar, kvalitetsdagar) → planmotorns ram.

Ren och deterministisk. Servern sparar valen i cache `plan-setup:v1` och låter
dem gå före löparprofilen och upplägget (plan_styles) när veckorna byggs.

`requirements()` säger vad målet kräver: toppvolym, kvalitetspass, långpass och
om volymen hinner byggas säkert. Siffrorna bygger på samma underlag som resten
av motorn (Daniels VDOT, 80/20, högst ~10 % ökning per vecka med var fjärde
vecka lättare, Nielsen 2014 och Frandsen 2025 i docs/PLANMOTOR.md). Appen visar
slutsatserna, inte källorna.
"""
from datetime import date, timedelta

import plan_styles
import season_plan
import vdot as vdot_model

CACHE_KEY = 'plan-setup:v1'
KINDS = ('classic', 'threshold')

# Toppvolym (km/vecka) mot målets VDOT, per distans. Interpoleras linjärt.
# Ungefär vad Daniels och Pfitzinger-programmen lägger på toppen för en löpare
# på den nivån; HM 1:22 (VDOT ≈ 57) ger ~70 km.
PEAK_BY_VDOT = {
    '5k': [(30, 18), (35, 22), (40, 28), (45, 35), (50, 45), (55, 55), (60, 65), (70, 80)],
    '10k': [(30, 22), (35, 26), (40, 32), (45, 40), (50, 50), (55, 60), (60, 72), (70, 88)],
    'half': [(30, 26), (35, 30), (40, 38), (45, 46), (50, 55), (55, 66), (60, 78), (70, 95)],
    'marathon': [(30, 35), (35, 40), (40, 50), (45, 60), (50, 70), (55, 85), (60, 100), (70, 120)],
}
# Kortaste rimliga uppbyggnad för distansen, i veckor.
MIN_WEEKS = {'5k': 6, '10k': 8, 'half': 10, 'marathon': 14}
# Rimlig formökning: ungefär 1 VDOT på 6–7 veckors jämn träning.
VDOT_PER_WEEK = 0.15
MAX_SEASON_GAIN = 4.0
WEEKLY_GROWTH = 0.10
MIN_WEEKLY_STEP = 2.0


def _interp(table, x):
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def recommended_peak(distance, goal_vdot):
    return round(_interp(PEAK_BY_VDOT[distance], float(goal_vdot)))


def reachable_peak(base_km, build_weeks):
    """Högsta veckovolym som hinns med ≤ 10 % ökning per vecka (minst +2 km),
    var fjärde vecka avlastning och samma tak som säsongsplanen (bas × 1,6)."""
    base = max(10.0, float(base_km or 0))
    km = base
    for i in range(max(0, int(build_weeks))):
        if (i + 1) % season_plan.RECOVERY_EVERY == 0:
            continue
        km += max(km * WEEKLY_GROWTH, MIN_WEEKLY_STEP)
    return round(min(km, base * 1.6))


def build_weeks(distance, weeks_left):
    """Veckor då volymen får öka: allt före skärpning, nedtrappning och loppvecka."""
    lengths = season_plan.PHASE_LENGTHS[distance]
    return max(0, int(weeks_left) - lengths['taper'] - lengths['sharpen'] - 1)


def recommended_quality(goal_vdot, base_km, experience=''):
    if experience == 'new' or goal_vdot < 38 or (base_km or 0) < 20:
        return 1
    return 2


def requirements(distance, goal_seconds, race_date, today, base_km, current_vdot=None,
                 experience=''):
    """Vad målet kräver och om det hinns. Bara siffror; appen skriver texten."""
    if distance not in season_plan.RACE_KM:
        raise ValueError('Okänd distans.')
    goal = vdot_model.goal_vdot(season_plan.RACE_KM[distance], goal_seconds) if goal_seconds else None
    level = goal or current_vdot or 45.0
    days_left = (race_date - today).days
    weeks_left = max(0, days_left // 7)
    recommended = recommended_peak(distance, level)
    reachable = reachable_peak(base_km, build_weeks(distance, weeks_left))
    suggested = max(round(float(base_km or 0)), min(recommended, reachable))
    gap = round(goal - current_vdot, 1) if goal and current_vdot else None
    km = season_plan.RACE_KM[distance]
    current_seconds = vdot_model.race_time(current_vdot, km) if current_vdot else None
    if gap is None:
        verdict = 'unknown'
    elif current_seconds and current_seconds <= goal_seconds:
        verdict = 'reached'
    elif gap <= weeks_left * VDOT_PER_WEEK:
        verdict = 'realistic'
    elif gap <= weeks_left * VDOT_PER_WEEK * 1.7 + 0.5:
        verdict = 'ambitious'
    else:
        verdict = 'hard'
    realistic = current_vdot + min(weeks_left * VDOT_PER_WEEK, MAX_SEASON_GAIN) if current_vdot else None
    return {
        'distance': distance,
        'goalSeconds': goal_seconds or None,
        'currentSeconds': current_seconds,
        'realisticSeconds': vdot_model.race_time(realistic, km) if realistic else None,
        'goalVdot': round(goal, 1) if goal else None,
        'currentVdot': round(current_vdot, 1) if current_vdot else None,
        'vdotGap': gap,
        'verdict': verdict,
        'weeksLeft': weeks_left,
        'minWeeks': MIN_WEEKS[distance],
        'shortTime': weeks_left < MIN_WEEKS[distance],
        'baseKm': round(float(base_km or 0)),
        'recommendedPeakKm': recommended,
        'reachablePeakKm': reachable,
        'suggestedPeakKm': suggested,
        'volumeLimited': reachable < recommended,
        'longRunKm': season_plan.LONG_RUN_CAP[distance],
        'quality': recommended_quality(level, base_km, experience),
        'weeklyGrowthPct': round(WEEKLY_GROWTH * 100),
        'recoveryEvery': season_plan.RECOVERY_EVERY,
    }


# ─── Valen ────────────────────────────────────────────────────────────

def _int(value, label, low, high):
    if isinstance(value, bool) or value in (None, ''):
        raise ValueError(f'{label} saknas.')
    try:
        number = int(str(value))
    except (TypeError, ValueError):
        raise ValueError(f'{label} måste vara ett heltal.') from None
    if not low <= number <= high:
        raise ValueError(f'{label} måste vara mellan {low} och {high}.')
    return number


def _days(value, label):
    if not isinstance(value, list) or any(type(d) is not int or d not in range(7) for d in value):
        raise ValueError(f'{label} måste vara veckodagar mellan 0 och 6.')
    return sorted(set(value))


def normalize(data, today):
    """Löparens val, kontrollerade. Kastar ValueError med en text som kan visas."""
    if not isinstance(data, dict):
        raise ValueError('Ange valen som ett JSON-objekt.')
    distance = data.get('distance')
    if distance not in season_plan.RACE_KM:
        raise ValueError('Välj en distans: 5 km, 10 km, halvmaraton eller maraton.')
    seconds = _int(data.get('goalSeconds'), 'Måltiden', 600, 43200)
    try:
        race_date = date.fromisoformat(str(data.get('raceDate') or '')[:10])
    except ValueError:
        raise ValueError('Ange loppets datum.') from None
    if race_date < today + timedelta(days=21):
        raise ValueError('Loppet behöver ligga minst tre veckor fram.')
    if race_date > today + timedelta(days=550):
        raise ValueError('Loppet kan ligga högst ett och ett halvt år fram.')
    name = data.get('raceName') or ''
    if not isinstance(name, str) or len(name.strip()) > 40:
        raise ValueError('Loppets namn får vara högst 40 tecken.')
    days = _days(data.get('days'), 'Löpdagarna')
    if not 2 <= len(days) <= 7:
        raise ValueError('Välj mellan två och sju löpdagar.')
    long_day = data.get('longRunDay')
    if type(long_day) is not int or long_day not in days:
        raise ValueError('Långpassdagen måste vara en av löpdagarna.')
    quality_days = _days(data.get('qualityDays') or [], 'Kvalitetsdagarna')
    if any(d not in days or d == long_day for d in quality_days):
        raise ValueError('Kvalitetsdagarna måste vara löpdagar och inte långpassdagen.')
    quality = _int(data.get('quality', 2), 'Antalet kvalitetspass', 1, 3)
    kind = data.get('kind') or 'classic'
    if kind not in KINDS:
        raise ValueError('Välj typ av kvalitetspass.')
    peak = data.get('peakKm')
    if peak in (None, ''):
        peak = None
    else:
        try:
            peak = float(str(peak).replace(',', '.'))
        except (TypeError, ValueError):
            peak = -1
        if not 10 <= peak <= 250:
            raise ValueError('Toppvolymen måste vara 10–250 km per vecka.')
        peak = round(peak)
    return {'distance': distance, 'goalSeconds': seconds, 'raceDate': race_date.isoformat(),
            'raceName': name.strip(), 'days': days, 'longRunDay': long_day,
            'qualityDays': quality_days, 'quality': quality, 'kind': kind, 'peakKm': peak}


def style_for(setup):
    """Upplägget i plan_styles som bär valen: kvalitetspassens sorter och km per pass."""
    return 'threshold' if setup.get('kind') == 'threshold' else 'classic'


def profile_for(setup, athlete):
    """Löparprofilen med löparens egna dagar. Valen går före upplägget."""
    days = list(setup['days'])
    return {**(athlete or {}), 'preferredDays': days, 'longRunDay': setup['longRunDay'],
            'sessionsPerWeek': len(days)}


# Hur många löppass en vecka behöver vid en viss volym (km/vecka). Valda
# löpdagar är tillgänglighet: under ~22 km räcker tre pass, över ~70 km används
# alla sju. Färre men längre lugna pass är bättre än många korta när
# volymen är låg (Daniels: lugna pass ≥ 30 min).
RUN_DAYS_BY_KM = ((22, 3), (35, 4), (50, 5), (70, 6))


def run_days_for(target_km, quality=1):
    km = float(target_km or 0)
    days = next((n for limit, n in RUN_DAYS_BY_KM if km < limit), 7)
    # Kvalitetspassen och långpasset behöver minst en lugn dag till.
    return max(days, int(quality) + 2)


def engine_options(setup, frame):
    """Argument till training_engine.build_week() för en säsongsvecka."""
    style = plan_styles.STYLES[style_for(setup)]
    per = style.get('km_per_quality', plan_styles.KM_PER_QUALITY)
    quality = max(1, min(int(setup.get('quality') or 1), int(float(frame.get('targetKm') or 0) // per)))
    options = {'quality': quality, 'kinds': (style['kinds'] or {}).get(frame['phase'])}
    if setup.get('qualityDays'):
        options['quality_days'] = list(setup['qualityDays'])
    runs = run_days_for(frame.get('targetKm'), quality)
    if runs < len(setup['days']):
        options['max_run_days'] = runs
    elif len(setup['days']) >= 6:
        options['min_easy'] = 3.0
    return options
