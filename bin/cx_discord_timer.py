"""When a timer runs. Times are those of the computer that runs CX."""
import datetime
import re

SHORTEST = 600
MOST = 10            # Timers per conversation
FAILURES = 3         # Failed runs in a row until a timer pauses
WAIT = 3600          # How long a run at a fixed time waits for a busy conversation
NOTHING = 'NOTHING NEW'
ONLY_NEWS = f'\n\n(A timer sent this message. If there is nothing new since the last time, reply with exactly {NOTHING}.)'
UNITS = dict(m=60, min=60, mins=60, minute=60, minutes=60, h=3600, hr=3600, hrs=3600, hour=3600, hours=3600,
             d=86400, day=86400, days=86400, w=604800, week=604800, weeks=604800)
DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
HELP = 'Write an interval such as `30m`, `every hour` or `2 days`, or a time such as `8:00`, `weekdays 8:30` or `mon, thu 6 pm`.'


def parse(words):
    """dict(every=seconds) or dict(at=[hour, minute], days=[0-6]). Anything unclear is refused."""
    text = re.sub(r'\s+', ' ', words.strip().lower())
    found = re.fullmatch(r'(?:every )?(?:(\d{1,4}) ?)?([a-z]+)', text)
    if found and found[2] in UNITS and (found[1] or text.startswith('every ')):
        every = int(found[1] or 1) * UNITS[found[2]]
        if every < SHORTEST:
            raise ValueError('The shortest interval is 10 minutes.')
        if every > 31 * 86400:
            raise ValueError('The longest interval is 31 days.')
        return dict(every=every)
    found = re.fullmatch(r'(?:(.*?)[ ,]*(?:\bat )?)??(\d{1,2})(?:[:.](\d\d))? ?(am|pm)?', text)
    if not found or not (found[3] or found[4]):
        raise ValueError(HELP)
    hour, minute = int(found[2]), int(found[3] or 0)
    if found[4]:
        if not 1 <= hour <= 12:
            raise ValueError(HELP)
        hour = hour % 12 + (12 if found[4] == 'pm' else 0)
    if hour > 23 or minute > 59:
        raise ValueError(HELP)
    return dict(at=[hour, minute], days=weekdays((found[1] or '').strip()))


def weekdays(words):
    words = re.sub(r'^every ', '', words)
    if words in ('', 'day', 'daily', 'every'):
        return list(range(7))
    if words in ('weekday', 'weekdays', 'workdays'):
        return list(range(5))
    if words in ('weekend', 'weekends'):
        return [5, 6]
    days = set()
    for word in re.split(r'[ ,]+(?:and )?', words):
        match = [index for index, day in enumerate(DAYS) if len(word) >= 3 and (day.startswith(word) or day + 's' == word)]
        if len(match) != 1:
            raise ValueError(HELP)
        days.add(match[0])
    return sorted(days)


def following(timer, now):
    """The next regular time after now. Missed ones do not add up."""
    if 'every' in timer:
        last = timer.get('next') or now
        return last + ((now - last) // timer['every'] + 1) * timer['every'] if last <= now else last
    start = datetime.datetime.fromtimestamp(now)
    for day in range(9):
        date = start.date() + datetime.timedelta(days=day)
        # A naive local time follows a change to or from daylight saving time.
        moment = datetime.datetime.combine(date, datetime.time(*timer['at'])).timestamp()
        if date.weekday() in timer['days'] and moment > now:
            return moment
    raise ValueError(HELP)


def valid(timer):
    """A damaged record must not end the bot."""
    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
    at, days = timer.get('at'), timer.get('days')
    return (isinstance(timer.get('id'), str) and isinstance(timer.get('text'), str) and number(timer.get('next'))
            and (number(timer.get('every')) and timer['every'] >= SHORTEST or
                 isinstance(at, list) and len(at) == 2 and all(map(number, at)) and 0 <= at[0] < 24 and 0 <= at[1] < 60
                 and isinstance(days, list) and bool(days) and all(day in range(7) for day in days)))


def due(timer, now):
    """Whether to run it. After the clock was set back, the next time can be too far away."""
    latest = following(dict(timer, next=now), now)
    timer['next'] = min(timer['next'], latest)
    return timer['next'] <= now


def title(timer):
    words = describe(timer)
    return words[0].upper() + words[1:]


def describe(timer):
    if 'every' in timer:
        for name, size in (('week', 604800), ('day', 86400), ('hour', 3600), ('minute', 60)):
            if timer['every'] % size == 0:
                count = timer['every'] // size
                return f'every {name}' if count == 1 else f'every {count} {name}s'
    hour, minute = timer['at']
    days = timer['days']
    words = {7: 'every day', 5: 'on weekdays' if days == [0, 1, 2, 3, 4] else ''}.get(len(days)) or ', '.join(DAYS[day].capitalize() for day in days)
    return f'{words} at {hour}:{minute:02}'
