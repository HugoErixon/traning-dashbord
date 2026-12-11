"""Flytta ett pass och låt resten av planen anpassa sig. Regelbaserat, utan AI.

Atleten bestämmer var passet hamnar; motorn håller resten av planen sund runt
det. Allt är rena funktioner: in kommer planens rader (som i plan_sessions),
ut kommer en lista ändringar med en förklaring per ändring. Servern visar
listan som förhandsvisning och sparar den först när atleten bekräftar.

Reglerna, i den ordning de körs:

1. Passet hamnar på dagen atleten valde. Ett planerat löppass som redan ligger
   där byter plats med det (högst ett löppass per dag).
2. Styrka följer kvalitetspasset: låg det ett styrkepass samma dag som ett
   flyttat hårt pass följer det med, så att hårda dagar förblir hårda och
   lätta dagar lätta (Rønnestad och Mujika 2014, samma regel som planmotorn).
3. Minst en lätt dag mellan hårda pass (Seiler). Kvalitetspass, lopp och
   långpass räknas som hårda. Hamnar ett annat kvalitetspass dagen före eller
   efter, flyttas det till närmaste dag i samma vecka där det får luft, och
   ett lugnt pass byter plats med det. Långpass flyttas aldrig av motorn. Går
   det inte blir det en varning, aldrig en tyst ändring av atletens val.
4. Flyttas ett löppass till en annan vecka får den veckan öka högst 10 %
   (docs/PLANMOTOR.md, 3.2). Överskottet tas från veckans lugna pass, som
   aldrig kortas under 3 km. Veckan passet lämnar fylls inte på: missad volym
   ska inte tryckas in någon annanstans.
"""

from datetime import date
from functools import partial
import re

import plan_calendar
from app_language import localized

RUN_TYPES = ('run', 'easy', 'race')
HARD_TYPES = ('run', 'race')
MOVABLE = ('planned',)
WEEK_GROWTH = 1.10
MIN_EASY_KM = 3.0
HORIZON_WEEKS = 12
DAY_NAMES = ['måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag', 'söndag']
LONG_RE = re.compile(r'långpass|long run', re.IGNORECASE)


class MoveError(ValueError):
    """Flytten går inte att göra; meddelandet visas för atleten."""


def is_run(s):
    return s.get('type') in RUN_TYPES


def is_long(s):
    return s.get('type') == 'easy' and bool(LONG_RE.search(str(s.get('title') or '')))


def is_hard(s):
    return s.get('type') in HARD_TYPES or is_long(s)


def is_easy(s):
    return s.get('type') == 'easy' and not is_long(s)


def _day(s):
    return plan_calendar.session_date(s['week'], s['dow'])


def _label(s):
    return str(s.get('title') or 'Pass')


MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec']
ENGLISH_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def _where(week, dow, language):
    day = plan_calendar.session_date(week, dow)
    months = ENGLISH_MONTHS if language == 'en' else MONTHS
    return f'{localized(language, DAY_NAMES[dow])} {day.day} {months[day.month - 1]}'


def week_km(sessions, week):
    return sum(float(s.get('km') or 0) for s in sessions
               if s['week'] == week and is_run(s) and s.get('status') != 'skipped')


def move(sessions, session_id, to_week, to_dow, today=None, *, language='sv'):
    """Flytta passet `session_id` till (to_week, to_dow).

    `sessions` är planens rader med minst id, week, dow, type, km, title och
    status. Returnerar {'changes': [...], 'warnings': [...], 'summary': str}.
    En ändring är {'id', 'title', 'fromWeek', 'fromDow', 'toWeek', 'toDow',
    'fromKm', 'toKm', 'reason', 'primary'}. Inget i `sessions` ändras."""
    today = today or date.today()
    copy = partial(localized, language)
    where = partial(_where, language=language)
    rows = {s['id']: dict(s) for s in sessions}
    original = {sid: dict(s) for sid, s in rows.items()}
    target = rows.get(session_id)
    if target is None:
        raise MoveError('Passet finns inte i planen.')
    if target.get('status') not in MOVABLE:
        raise MoveError('Bara planerade pass kan flyttas. Genomförda och missade pass ligger kvar.')
    to_week, to_dow = int(to_week), int(to_dow)
    if not 0 <= to_dow <= 6:
        raise MoveError('Ogiltig veckodag.')
    to_day = plan_calendar.session_date(to_week, to_dow)
    if to_day < today:
        raise MoveError('Det går inte att flytta ett pass till en dag som redan har varit.')
    if _day(target) < today:
        raise MoveError('Passet har redan passerat. Det går inte att flytta i efterhand.')
    if to_week > plan_calendar.plan_week(today) + HORIZON_WEEKS:
        raise MoveError(f'Det går bara att flytta pass upp till {HORIZON_WEEKS} veckor framåt.')
    if (target['week'], target['dow']) == (to_week, to_dow):
        raise MoveError('Passet ligger redan den dagen.')

    reasons = {session_id: 'din flytt'}
    warnings = []
    from_week, from_dow = target['week'], target['dow']

    def movable(s):
        return s.get('status') in MOVABLE and _day(s) >= today

    def on_day(week, dow, pred):
        return [s for s in rows.values() if s['week'] == week and s['dow'] == dow and pred(s)]

    def place(s, week, dow, reason):
        # Den sista flytten förklarar var passet hamnade; atletens eget pass är alltid "din flytt".
        s['week'], s['dow'] = week, dow
        if s['id'] != session_id:
            reasons[s['id']] = reason

    # 1. Dagen atleten valde. Löppass byter plats; styrka krockar bara med styrka.
    same_kind = is_run if is_run(target) else (lambda s: s.get('type') == target.get('type'))
    occupant = [s for s in on_day(to_week, to_dow, same_kind) if s['id'] != session_id]
    place(target, to_week, to_dow, 'din flytt')
    for other in occupant:
        if not movable(other):
            raise MoveError(copy('{0} har redan ett genomfört pass. Välj en annan dag.',
                                 copy(DAY_NAMES[to_dow]).capitalize()))
        place(other, from_week, from_dow, copy('bytte plats med {0}', _label(target)))
    rests = [s for s in on_day(to_week, to_dow, lambda s: s.get('type') == 'rest') if movable(s)]
    if is_run(target):
        for rest in rests:
            place(rest, from_week, from_dow, copy('vilodagen byter plats med passet'))

    # 2. Styrka följer det hårda passet.
    if is_hard(target):
        lifts_here = on_day(to_week, to_dow, lambda s: s.get('type') == 'lift')
        for lift in on_day(from_week, from_dow, lambda s: s.get('type') == 'lift'):
            if lift['id'] in reasons or not movable(lift) or lifts_here:
                continue
            place(lift, to_week, to_dow, copy('styrkan följer kvalitetspasset (hårda dagar hårda, lätta lätta)'))
    elif any(is_hard(o) for o in occupant) and is_run(target):
        lifts_there = on_day(from_week, from_dow, lambda s: s.get('type') == 'lift')
        for lift in on_day(to_week, to_dow, lambda s: s.get('type') == 'lift'):
            if lift['id'] in reasons or not movable(lift) or lifts_there:
                continue
            place(lift, from_week, from_dow, copy('styrkan följer kvalitetspasset (hårda dagar hårda, lätta lätta)'))

    # 3. Minst en lätt dag mellan hårda pass.
    def hard_days(exclude=()):
        return {(_day(s), s['id']) for s in rows.values()
                if is_hard(s) and s.get('status') != 'skipped' and s['id'] not in exclude}

    def crowded(day, exclude):
        return [sid for d, sid in hard_days(exclude) if abs((d - day).days) < 2]

    def relocate(hard):
        """Flytta ett hårt pass till närmaste dag i samma vecka med luft runt sig.
        Långpass flyttas aldrig av motorn; de ligger där atleten har tid för dem."""
        if hard['id'] == session_id or not movable(hard) or is_long(hard):
            return
        home = _day(hard)
        options = []
        for dow in range(7):
            day = plan_calendar.session_date(hard['week'], dow)
            if day < today or dow == hard['dow'] or crowded(day, (hard['id'],)):
                continue
            runs = on_day(hard['week'], dow, is_run)
            if any(not (is_easy(r) and movable(r)) or r['id'] == session_id for r in runs):
                continue
            options.append((abs((day - home).days), day > home, dow, runs))
        if not options:
            return
        _, _, dow, runs = min(options)
        old_week, old_dow = hard['week'], hard['dow']
        place(hard, old_week, dow, copy('minst en lätt dag mellan hårda pass'))
        for easy in runs:
            place(easy, old_week, old_dow, copy('bytte plats med {0}', _label(hard)))
        for rest in on_day(old_week, dow, lambda s: s.get('type') == 'rest' and movable(s)):
            place(rest, old_week, old_dow, copy('vilodagen byter plats med passet'))
        lifts_there = on_day(old_week, dow, lambda s: s.get('type') == 'lift')
        for lift in on_day(old_week, old_dow, lambda s: s.get('type') == 'lift'):
            if lift['id'] == session_id or not movable(lift) or lifts_there:
                continue
            place(lift, old_week, dow, copy('styrkan följer kvalitetspasset (hårda dagar hårda, lätta lätta)'))

    # Ett hårt pass som fick byta plats flyttas självt; atletens pass ligger fast
    # och då är det grannarna som får flytta på sig.
    for displaced in [rows[sid] for sid in list(reasons) if sid != session_id]:
        if is_hard(displaced) and crowded(_day(displaced), (displaced['id'],)):
            relocate(displaced)
    if is_hard(target):
        for neighbour_id in crowded(to_day, (session_id,)):
            relocate(rows[neighbour_id])

    for s in rows.values():
        if not is_hard(s) or s.get('status') == 'skipped':
            continue
        for other_id in crowded(_day(s), (s['id'],)):
            if other_id < s['id']:
                continue
            other = rows[other_id]
            first, second = sorted((s, other), key=_day)
            if _day(first) == _day(second):
                text = copy('{0} och {1} ligger samma dag.', _label(first), _label(second))
            else:
                text = copy('{0} och {1} ligger dag efter dag ({2} och {3}).', _label(first), _label(second),
                            copy(DAY_NAMES[first['dow']]), copy(DAY_NAMES[second['dow']]))
            text += ' ' + copy('Kör det andra passet lugnt om benen känns tunga.')
            # Bara krockar som flytten skapade eller rörde; gamla krockar är inte flyttens fel.
            if first['id'] in reasons or second['id'] in reasons:
                warnings.append(text)

    # 4. Veckan passet flyttas till får öka högst 10 %.
    if is_run(target) and to_week != from_week:
        before = week_km(original.values(), to_week)
        after = week_km(rows.values(), to_week)
        limit = before * WEEK_GROWTH
        excess = after - limit if before > 0 else 0
        if excess > 0.05:
            easy = sorted((s for s in rows.values() if s['week'] == to_week and is_easy(s)
                           and movable(s) and s['id'] != session_id),
                          key=lambda s: -float(s.get('km') or 0))
            room = sum(max(0.0, float(s.get('km') or 0) - MIN_EASY_KM) for s in easy)
            share = min(1.0, excess / room) if room else 0
            for s in easy:
                km = float(s.get('km') or 0)
                cut = round((km - MIN_EASY_KM) * share * 2) / 2 if km > MIN_EASY_KM else 0
                if cut <= 0:
                    continue
                s['km'] = round(km - cut, 1)
                reasons.setdefault(s['id'], '')
                s['_shortened'] = True
            after = week_km(rows.values(), to_week)
            if after > limit + 0.5:
                warnings.append(copy('Veckan blir {0} km, {1} % mer än planerat. Fundera på att stryka ett lugnt pass.',
                                     round(after), round((after / before - 1) * 100)))

    changes = []
    for sid, s in rows.items():
        o = original[sid]
        moved = (s['week'], s['dow']) != (o['week'], o['dow'])
        shortened = s.get('_shortened') and float(s.get('km') or 0) != float(o.get('km') or 0)
        if not moved and not shortened:
            continue
        reason = copy(reasons.get(sid) or '')
        if shortened:
            pct = round((week_km(rows.values(), s['week']) / max(week_km(original.values(), s['week']), 0.1) - 1) * 100)
            short = copy('kortas så att veckan ökar högst 10 % (nu {0} %)', f'{pct:+d}')
            reason = f'{reason}; {short}' if reason else short
        changes.append({
            'id': sid, 'title': _label(s), 'type': s.get('type'),
            'fromWeek': o['week'], 'fromDow': o['dow'], 'toWeek': s['week'], 'toDow': s['dow'],
            'fromKm': float(o.get('km') or 0), 'toKm': float(s.get('km') or 0),
            'reason': reason, 'primary': sid == session_id,
            'text': _change_text(o, s, reason, where, language),
        })
    changes.sort(key=lambda c: (not c['primary'], plan_calendar.session_date(c['toWeek'], c['toDow'])))
    others = len(changes) - 1
    summary = copy('{0} flyttas till {1}.', _label(target), where(to_week, to_dow))
    if others:
        summary += ' ' + copy('Planen anpassas på 1 punkt.' if others == 1 else 'Planen anpassas på {0} punkter.', others)
    else:
        summary += ' ' + copy('Inget annat behöver ändras.')
    return {'changes': changes, 'warnings': list(dict.fromkeys(warnings)), 'summary': summary}


def _change_text(old, new, reason, where, language):
    parts = []
    if (old['week'], old['dow']) != (new['week'], new['dow']):
        parts.append(f"{where(old['week'], old['dow'])} → {where(new['week'], new['dow'])}")
    if float(old.get('km') or 0) != float(new.get('km') or 0):
        old_km, new_km = float(old.get('km') or 0), float(new.get('km') or 0)
        numbers = f'{old_km:g} → {new_km:g}'
        parts.append((numbers if language == 'en' else numbers.replace('.', ',')) + ' km')
    text = f"{_label(new)}: {', '.join(parts)}"
    return f'{text} ({reason})' if reason else text
