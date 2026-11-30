import os
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
from tests.test_plan_adjust import week  # noqa: E402


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 30, 9, 0, tzinfo=tz)


class MoveEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        self.client = garmin_server.app.test_client()
        login = self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})
        self.csrf = login.get_json()['csrfToken']
        self.premium = login.get_json()['premium']
        self.conn = mock.MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchone.return_value = {'week': 50}
        self.cur.fetchall.return_value = week(50, 1)
        self.cur.rowcount = 1
        for p in (mock.patch.object(garmin_server, 'db', return_value=self.conn),
                  mock.patch.object(garmin_server, 'datetime', FixedDatetime)):
            p.start()
            self.addCleanup(p.stop)

    def move(self, payload, sid=1):
        return self.client.post(f'/api/plan/{sid}/move', json=payload, headers={'X-CSRF-Token': self.csrf})

    def updates(self):
        return [c.args for c in self.cur.execute.call_args_list if c.args[0].lstrip().startswith('UPDATE')]

    def test_owner_has_premium_in_session(self):
        self.assertTrue(self.premium['active'])
        self.assertIn('plan_edit', self.premium['features'])

    def test_dry_run_saves_nothing(self):
        response = self.move({'date': '2026-12-09', 'dryRun': True})  # onsdag v. 50
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertTrue(body['dryRun'])
        self.assertGreater(len(body['changes']), 1)
        self.assertEqual(self.updates(), [])

    def test_apply_writes_every_change_guarded_by_old_position(self):
        response = self.move({'date': '2026-12-09'})
        self.assertEqual(response.status_code, 200, response.get_json())
        changes = response.get_json()['changes']
        updates = self.updates()
        self.assertEqual(len(updates), len(changes))
        for (sql, params), change in zip(updates, changes):
            self.assertIn("status='planned'", sql)
            self.assertEqual(params[4:], (change['id'], 1, change['fromWeek'], change['fromDow']))

    def test_concurrent_change_rolls_back(self):
        self.cur.rowcount = 0
        response = self.move({'date': '2026-12-09'})
        self.assertEqual(response.status_code, 409)
        self.conn.rollback.assert_called_once()

    def test_rejected_move_explains_why(self):
        response = self.move({'date': '2026-11-01'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'move_rejected')
        self.assertEqual(self.move({'date': 'i morgon'}).get_json()['code'], 'invalid_date')

    def test_without_premium_the_server_refuses(self):
        with mock.patch.object(garmin_server, 'PREMIUM_USERS', set()), \
                mock.patch.object(garmin_server, 'PREMIUM_FOR_ALL', False):
            response = self.move({'date': '2026-12-09', 'dryRun': True})
            self.assertEqual(response.status_code, 402)
            self.assertEqual(response.get_json()['code'], 'premium_required')
            self.cur.execute.assert_not_called()
        with mock.patch.object(garmin_server, 'PREMIUM_USERS', set()), \
                mock.patch.object(garmin_server, 'PREMIUM_FOR_ALL', True):
            self.assertEqual(self.move({'date': '2026-12-09', 'dryRun': True}).status_code, 200)
            self.assertEqual(garmin_server._premium_status(7)['source'], 'beta')

    def test_requires_csrf(self):
        response = self.client.post('/api/plan/1/move', json={'date': '2026-12-09'})
        self.assertEqual(response.status_code, 403)


if __name__ == '__main__':
    unittest.main()
