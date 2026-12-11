"""Lägg till ett eget pass i planen.

Atleten skriver själv in ett pass ("i morgon 8 km lugnt") i stället för att
generera en hel vecka. Ett pass blir en rad i plan_sessions på den dagens
planvecka och veckodag, med status 'planned'. Rubriken innehåller passets
sort med ord som session_analysis.classify_session känner igen, så att passet
bedöms med rätt måttstock när det är genomfört, och detaljen får tempot ur
atletens VDOT-zoner. Här finns ingen databas eller nätverkstrafik.
"""

from datetime import date, timedelta

import plan_calendar

MAX_DAYS_AHEAD = 12 * 7
MAX_KM = 100.0

# sort → (planens type, rubrik, VDOT-zon för tempot)
KINDS = {
    'easy': ('easy', 'Lugnt {km}', 'E'),
    'long': ('run', 'Långpass {km}', 'E'),
    'threshold': ('run', 'Tröskel {km}', 'T'),
    'interval': ('run', 'Intervaller {km}', 'I'),
    'recovery': ('easy', 'Återhämtning {km}', 'E'),
    'run': ('run', 'Löpning {km}', None),
    'race': ('race', 'Lopp {km}', None),
    'lift': ('lift', 'Styrka', None),
}
RUN_KINDS = {k for k, v in KINDS.items() if v[0] != 'lift'}


def _km_text(km):
    return f"{('%g' % km).replace('.', ',')} km"


def build(payload, today=None, zones=None):
    """Ett pass att spara, eller ValueError med ett besked till atleten."""
    payload = payload if isinstance(payload, dict) else {}
    today = today or date.today()
    try:
        day = date.fromisoformat(str(payload.get('date') or '')[:10])
    except ValueError:
        raise ValueError('Välj en dag.')
    if day < today:
        raise ValueError('Dagar som redan passerat går inte att planera.')
    if day > today + timedelta(days=MAX_DAYS_AHEAD):
        raise ValueError('Det går att planera högst tolv veckor framåt.')

    kind = str(payload.get('kind') or '').strip().lower()
    if kind not in KINDS:
        raise ValueError('Välj vilken sorts pass det är.')
    session_type, title_tpl, zone = KINDS[kind]

    km = 0.0
    if kind in RUN_KINDS:
        try:
            km = float(str(payload.get('km') if payload.get('km') is not None else '').replace(',', '.'))
        except ValueError:
            raise ValueError('Skriv hur långt passet är i km.')
        if km != km or km <= 0:
            raise ValueError('Skriv hur långt passet är i km.')
        if km > MAX_KM:
            raise ValueError(f'Högst {MAX_KM:g} km per pass.')
        km = round(km, 1)

    title = ' '.join(str(payload.get('title') or '').split())[:80]
    if not title:
        title = title_tpl.format(km=_km_text(km))

    note = ' '.join(str(payload.get('note') or '').split())[:300]
    pace = ((zones or {}).get(zone) or {}).get('text') if zone else None
    detail = ' · '.join(p for p in (f'Tempo {pace}' if pace else '', note) if p)

    return {
        'week': plan_calendar.plan_week(day), 'dow': day.weekday(), 'date': day.isoformat(),
        'type': session_type, 'km': km, 'title': title, 'detail': detail,
    }
