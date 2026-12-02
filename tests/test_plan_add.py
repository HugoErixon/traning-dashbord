import unittest
from datetime import date

import plan_add
import plan_calendar
import session_analysis

TODAY = date(2026, 12, 2)
ZONES = {'E': {'text': '4:33–5:14/km'}, 'T': {'text': '3:53–4:01/km'}, 'I': {'text': '3:33–3:43/km'}}


class BuildTests(unittest.TestCase):
    def test_tomorrow_easy_8k(self):
        s = plan_add.build({'date': '2026-12-03', 'kind': 'easy', 'km': '8'}, TODAY, ZONES)
        self.assertEqual((s['week'], s['dow']), (plan_calendar.plan_week(date(2026, 12, 3)), 3))
        self.assertEqual(s['type'], 'easy')
        self.assertEqual(s['title'], 'Lugnt 8 km')
        self.assertEqual(s['detail'], 'Tempo 4:33–5:14/km')
        self.assertEqual(s['km'], 8.0)

    def test_titles_are_classified_as_their_kind(self):
        for kind, expected in (('easy', 'easy'), ('long', 'long'), ('threshold', 'threshold'),
                               ('interval', 'interval'), ('recovery', 'easy'), ('race', 'race')):
            s = plan_add.build({'date': '2026-12-05', 'kind': kind, 'km': 10}, TODAY)
            self.assertEqual(session_analysis.classify_session(s), expected, kind)

    def test_decimal_comma_and_own_title_and_note(self):
        s = plan_add.build({'date': '2026-12-02', 'kind': 'threshold', 'km': '10,5',
                            'title': ' 3 x 3 km  tröskel ', 'note': 'på band'}, TODAY, ZONES)
        self.assertEqual(s['km'], 10.5)
        self.assertEqual(s['title'], '3 x 3 km tröskel')
        self.assertEqual(s['detail'], 'Tempo 3:53–4:01/km · på band')

    def test_strength_needs_no_distance(self):
        s = plan_add.build({'date': '2026-12-04', 'kind': 'lift'}, TODAY)
        self.assertEqual((s['type'], s['km'], s['title']), ('lift', 0.0, 'Styrka'))

    def test_rejects_bad_input(self):
        for payload in ({'date': '2026-12-01', 'kind': 'easy', 'km': 8},
                        {'date': '2027-06-01', 'kind': 'easy', 'km': 8},
                        {'date': 'i morgon', 'kind': 'easy', 'km': 8},
                        {'date': '2026-12-03', 'kind': 'yoga', 'km': 8},
                        {'date': '2026-12-03', 'kind': 'easy'},
                        {'date': '2026-12-03', 'kind': 'easy', 'km': 0},
                        {'date': '2026-12-03', 'kind': 'easy', 'km': 500}):
            with self.assertRaises(ValueError, msg=payload):
                plan_add.build(payload, TODAY)


if __name__ == '__main__':
    unittest.main()


import os  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest import mock  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402

os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ.setdefault('USERS', f'hugo:{generate_password_hash("test-password")}')
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, 9, 0, tzinfo=tz)


class AddSessionApiTests(unittest.TestCase):
    def setUp(self):
        os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.csrf = self.client.post('/api/login', json={
            'username': 'hugo', 'password': 'test-password'}).get_json()['csrfToken']
        self.conn = mock.MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchone.return_value = (77,)
        for p in (mock.patch.object(garmin_server, 'db', return_value=self.conn),
                  mock.patch.object(garmin_server, 'datetime', FixedDatetime),
                  mock.patch.object(garmin_server, '_pace_context',
                                    return_value={'vdot': {'paces': ZONES}})):
            p.start()
            self.addCleanup(p.stop)

    def post(self, body):
        return self.client.post('/api/plan/sessions', json=body, headers={'X-CSRF-Token': self.csrf})

    def test_adds_one_planned_session_for_the_user(self):
        response = self.post({'date': '2026-12-03', 'kind': 'easy', 'km': 8})
        self.assertEqual(response.status_code, 200, response.get_json())
        session = response.get_json()['session']
        self.assertEqual((session['id'], session['title'], session['status']), (77, 'Lugnt 8 km', 'planned'))
        query, params = self.cur.execute.call_args.args
        self.assertIn('INSERT INTO plan_sessions', query)
        self.assertEqual(params[-1], 1)
        self.conn.commit.assert_called_once()

    def test_bad_input_is_400_and_nothing_is_written(self):
        response = self.post({'date': '2026-12-01', 'kind': 'easy', 'km': 8})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'invalid_session')
        self.cur.execute.assert_not_called()

    def test_requires_csrf(self):
        response = self.client.post('/api/plan/sessions', json={'date': '2026-12-03', 'kind': 'easy', 'km': 8})
        self.assertEqual(response.status_code, 403)
