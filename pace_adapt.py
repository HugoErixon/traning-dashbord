"""Progressive overload for the plan's quality sessions, one session at a time.

The starting point is today's VDOT (vdot.current(): the race predictor, a race
or threshold pace). A plan from the plan builder starts a little below it
(START_STEP) so the first sessions are controlled. After that every judged
quality session decides the next one:

- reached the target pace: the next session is a bit harder. Below current
  form the pace comes back up first (+0.5 VDOT); at form it alternates more
  time in the zone (one more rep, or longer reps when there are only one or
  two; Daniels' per-session cap still applies) and a slightly faster pace.
- clearly faster than the target: the pace goes up.
- slower than the target: the pace goes back; cut short: less volume.
- mixed (faded, high drift): the next session stays the same.

The state is replayed from the plan's start every time, not stored, so
deleting or re-judging a session can never leave it out of step. Real fitness
gains also reach the paces through the VDOT itself (the predictor reads every
run), which is why the pace step is capped at MAX_STEP.

A missed session says nothing about fitness and is left out. Pure: callers pass
in the rows they loaded.
"""

from datetime import timedelta

WINDOW_DAYS = 21
MAX_SESSIONS = 6
STEP_UP = 0.5
STEP_DOWN = -0.5
# A rep this much faster than the band (percent) counts as clearly faster.
CLEARLY_FAST_PCT = -2.0

QUALITY_KINDS = ('interval', 'threshold')
FAIL_FLAGS = ('reps_below_target_pace', 'fewer_reps_than_planned', 'cut_session_short',
              'slower_than_target')
WARN_FLAGS = ('faded_across_reps', 'high_cardiac_drift')


def judge(execution):
    """'held', 'fast', 'missed_target', 'mixed' or None (cannot be judged)."""
    execution = execution or {}
    if execution.get('discipline') not in (None, 'run'):
        return None
    if execution.get('kind') not in QUALITY_KINDS:
        return None
    flags = set(execution.get('flags') or [])
    verdict = execution.get('repVerdict') or execution.get('paceVerdict')
    if 'treadmill_speed_missing' in flags or verdict is None:
        return None
    if flags & set(FAIL_FLAGS) or verdict == 'too_slow':
        return 'missed_target'
    if flags & set(WARN_FLAGS):
        return 'mixed'
    delta = execution.get('repDeltaPct') if execution.get('repVerdict') else execution.get('paceDeltaPct')
    if verdict == 'too_fast' or (delta is not None and delta <= CLEARLY_FAST_PCT):
        return 'fast'
    return 'held'


# Progressiv överbelastning (Hugo 2026-12-11): ett pass i taget. Nådde
# löparen måltempot blir nästa kvalitetspass lite svårare, annars inte.
# Planen börjar lite under dagens form (START_STEP) och tar sig upp därifrån.
START_STEP = -1.0
MIN_STEP = -2.0
MAX_STEP = 1.0
MAX_VOLUME = 3
VOLUME_FLAGS = ('fewer_reps_than_planned', 'cut_session_short')


def _next(step, volume, verdict, flags, last=None):
    """Ett pass bedömt: (nytt tempo-steg, ny volymnivå, vad som hände).
    `last` är förra passets ändring: vid full form växlar tid och tempo."""
    can_pace, can_volume = step < MAX_STEP, volume < MAX_VOLUME
    if verdict == 'fast':
        if can_pace:
            return min(MAX_STEP, step + STEP_UP), volume, 'pace_up'
        return step, min(MAX_VOLUME, volume + 1), 'volume_up' if can_volume else 'hold'
    if verdict == 'held':
        # Under formen: först tillbaka till full fart. Sedan växelvis mer tid
        # i zonen och lite högre tempo (tiden kan stoppas av Daniels tak).
        if step < 0:
            return min(0.0, step + STEP_UP), volume, 'pace_up'
        if can_volume and (last != 'volume_up' or not can_pace):
            return step, volume + 1, 'volume_up'
        if can_pace:
            return min(MAX_STEP, step + STEP_UP), volume, 'pace_up'
        return step, volume, 'hold'
    if verdict == 'missed_target':
        if set(flags) & set(VOLUME_FLAGS) and volume > 0:
            return step, volume - 1, 'volume_down'
        return max(MIN_STEP, step + STEP_DOWN), volume, 'pace_down'
    return step, volume, 'hold'


REASONS = {
    'pace_up': 'Du nådde måltempot: nästa pass går lite fortare.',
    'volume_up': 'Du nådde måltempot: nästa pass får lite mer tid i zonen.',
    'volume_down': 'Passet blev kortare än planerat: nästa pass får lite mindre volym.',
    'pace_down': 'Dragen blev långsammare än målet: nästa pass går lite lugnare.',
    'hold': 'Nästa pass ligger kvar på samma nivå.',
}


def adapt(base_vdot, sessions, today, goal_vdot=None, since=None):
    """Tempona och volymen för kommande kvalitetspass, pass för pass.

    `sessions` är planrader {'date', 'title', 'status', 'execution'}. Med
    `since` (planens startdag) räknas varje bedömt pass sedan dess och planen
    börjar på START_STEP; utan räknas de senaste WINDOW_DAYS från nivå 0.
    Returnerar {'base', 'vdot', 'step', 'volume', 'reason', 'sessions'}."""
    if not base_vdot:
        return None
    first = since or (today - timedelta(days=WINDOW_DAYS))
    step = START_STEP if since else 0.0
    volume = 0
    judged = []
    for row in sorted(sessions or [], key=lambda r: r['date']):
        if not first <= row['date'] < today or row.get('status') != 'completed':
            continue
        execution = row.get('execution') or {}
        verdict = judge(execution)
        if not verdict:
            continue
        last = judged[-1]['change'] if judged else None
        step, volume, change = _next(step, volume, verdict, execution.get('flags') or [], last)
        judged.append({'date': row['date'].isoformat(), 'title': row.get('title') or '',
                       'verdict': verdict, 'change': change, 'headline': execution.get('headline')})
    if judged:
        reason = REASONS[judged[-1]['change']]
    elif since:
        reason = 'Planen börjar lite under din nuvarande form och skärps när du når måltempot.'
    else:
        reason = 'Inga bedömda kvalitetspass ännu: tempona utgår från din nuvarande form.'
    vdot = round(base_vdot + step, 1)
    return {'base': round(base_vdot, 1), 'vdot': vdot, 'step': round(step, 1), 'volume': volume,
            'goal': round(goal_vdot, 1) if goal_vdot else None,
            'reason': reason, 'sessions': list(reversed(judged))[:MAX_SESSIONS]}
