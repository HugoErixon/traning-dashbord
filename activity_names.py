"""Egna namn på pass.

Garmin döper passen efter orten ("Stenungsund Running"). Atleten kan ge ett
pass ett eget namn i Trainyze; Garmins namn rörs inte. Namnen sparas per
användare i cache `activity-names:v1` som {"<activityId>": "Eget namn"} och
läggs över `activityName` när passen läses, med Garmins namn kvar i
`originalName`. Att spara i en egen nyckel i stället för i `activities.raw`
gör att namnet överlever att synken skriver över raden med Garmins data.
Här finns ingen databas eller nätverkstrafik.
"""

import re

CACHE_KEY = 'activity-names:v1'
MAX_LENGTH = 80

_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def clean_name(value):
    """Ett tomt namn betyder "tillbaka till Garmins namn" och ger None."""
    if value is not None and not isinstance(value, str):
        raise ValueError('Namnet måste vara text.')
    name = ' '.join(_CONTROL.sub(' ', value or '').split())
    if len(name) > MAX_LENGTH:
        raise ValueError(f'Namnet får vara högst {MAX_LENGTH} tecken.')
    return name or None


def with_name(names, activity_id, name):
    """Ny namnkarta med passets namn satt, eller borttaget när name är None."""
    out = dict(names or {})
    if name is None:
        out.pop(str(activity_id), None)
    else:
        out[str(activity_id)] = name
    return out


def apply(activity, names, key='activityName'):
    """Passet med sitt egna namn, om det har något. Ändrar aldrig originalet."""
    if not names or not isinstance(activity, dict):
        return activity
    activity_id = activity.get('activityId', activity.get('id'))
    name = names.get(str(activity_id)) if activity_id is not None else None
    if not name:
        return activity
    out = dict(activity)
    out['originalName'] = activity.get(key)
    out[key] = name
    out['customName'] = True
    return out


def apply_all(activities, names, key='activityName'):
    if not names:
        return activities
    return [apply(a, names, key) for a in activities or []]
