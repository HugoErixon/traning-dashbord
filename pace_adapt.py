"""This week's paces from where the athlete is now and how the last sessions went.

The starting point is today's VDOT (vdot.current(): the race predictor, a race
or threshold pace), so the paces never assume a fitness the athlete does not
have yet. On top of that comes a small step from the recent quality sessions,
the way Runna adapts: reps held at the target pace move the paces a little
faster, reps that fell short hold them or move them back.

The step is recomputed from the last three weeks every time, not stacked week
on week. Real fitness gains reach the paces through the VDOT itself (the
predictor reads every new run), so the step only has to say whether the paces
the plan asked for were the right ones.

A missed session says nothing about fitness and is left out. Pure: callers pass
in the rows they loaded.
"""

from datetime import timedelta

WINDOW_DAYS = 21
MAX_SESSIONS = 4
STEP_UP = 0.5
STEP_UP_STRONG = 0.8
STEP_DOWN = -0.5
MAX_OFFSET = 1.0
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


def adapt(base_vdot, sessions, today, goal_vdot=None):
    """The VDOT to plan this week's paces with, and why.

    `sessions` are plan rows: {'date': date, 'title': str, 'status': str,
    'execution': dict | None}. Returns {'base', 'vdot', 'step', 'reason',
    'sessions': [...]}."""
    if not base_vdot:
        return None
    since = today - timedelta(days=WINDOW_DAYS)
    judged = []
    for row in sorted(sessions or [], key=lambda r: r['date'], reverse=True):
        if not since <= row['date'] < today or row.get('status') != 'completed':
            continue
        verdict = judge(row.get('execution'))
        if verdict:
            judged.append({'date': row['date'].isoformat(), 'title': row.get('title') or '',
                           'verdict': verdict,
                           'headline': (row.get('execution') or {}).get('headline')})
        if len(judged) >= MAX_SESSIONS:
            break

    verdicts = [j['verdict'] for j in judged]
    good = sum(v in ('held', 'fast') for v in verdicts)
    bad = verdicts.count('missed_target')
    step, reason = 0.0, ''
    if not judged:
        reason = 'Inga bedömda kvalitetspass de senaste tre veckorna: tempona utgår från din nuvarande form.'
    elif bad >= 2:
        step = STEP_DOWN
        reason = 'Flera pass blev långsammare än målet eller kortare: tempona backar lite.'
    elif verdicts[0] == 'missed_target':
        reason = 'Senaste kvalitetspasset nådde inte målet: tempona står still.'
    elif good >= 2 and not bad:
        strong = verdicts[:3].count('fast') >= 2
        step = STEP_UP_STRONG if strong else STEP_UP
        reason = ('Du har sprungit dragen snabbare än målet: tempona skärps.' if strong
                  else 'Du har klarat dragen på måltempo: tempona skärps lite.')
    else:
        reason = 'Blandat resultat i de senaste passen: tempona står still.'

    vdot = round(base_vdot + max(-MAX_OFFSET, min(MAX_OFFSET, step)), 1)
    return {'base': round(base_vdot, 1), 'vdot': vdot, 'step': round(vdot - base_vdot, 1),
            'goal': round(goal_vdot, 1) if goal_vdot else None,
            'reason': reason, 'sessions': judged}


# Defensiv start: planens första veckor räknas på ett något lägre VDOT än
# dagens form, så att de första kvalitetspassen blir kontrollerade i stället
# för att börja på gränsen. Steget från passen (adapt) ligger ovanpå, så den
# som klarar dragen kommer snabbare upp i full fart. Hugo 2026-12-11: "lite
# mer defensiv med tempona till en början".
RAMP_IN = (1.5, 1.0, 0.5)


def ramp_in(week_index):
    """VDOT-avdraget för planens vecka `week_index` (0 = första veckan)."""
    if week_index is None or week_index < 0 or week_index >= len(RAMP_IN):
        return 0.0
    return RAMP_IN[week_index]


def ramp_note(week_index, vdot):
    """Raden som förklarar inkörningen för en vecka, eller None."""
    offset = ramp_in(week_index)
    if not offset or not vdot:
        return None
    return (f'Inkörning vecka {week_index + 1} av {len(RAMP_IN)}: tempona utgår från VDOT '
            f'{round(vdot - offset, 1)}, {offset:g} under din nuvarande form.')
