"""Tester för nya startsidan (public/landing/) och beta-anmälningar (/api/beta-signup)."""

from contextlib import contextmanager
import os
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


class _FakeCursor:
    def __init__(self, executed):
        self._executed = executed

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self._executed.append((sql, params))


class _FakeConn:
    def __init__(self, executed):
        self._executed = executed
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return _FakeCursor(self._executed)

    def commit(self):
        self.committed = True


class BetaLandingTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.BETA_SIGNUP_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()

    def test_root_serves_new_beta_landing_and_assets_load(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn('__ASSETV__', html)
        self.assertIn('<html lang="en"', html)
        self.assertIn('styles.css?v=', html)
        self.assertIn('landing.css?v=', html)
        self.assertIn('ambient-fibers.js?v=', html)
        self.assertIn('landing.js?v=', html)
        # beta@trainyze.com has no MX record, so the page must not send people there.
        self.assertNotIn('beta@trainyze.com', html)
        self.assertIn('lp-beta-form', html)
        # Beta application must be further down the page, after hero and features.
        self.assertLess(html.index('class="lp-hero"'), html.index('id="features"'))
        self.assertLess(html.index('id="features"'), html.index('id="lp-beta-form"'))
        resp.close()

        for path in ('/styles.css', '/landing.css', '/ambient-fibers.js', '/landing.js', '/app/'):
            with self.subTest(path=path):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200)
                r.close()

    def test_beta_signup_validates_and_saves_without_login(self):
        bad = self.client.post('/api/beta-signup', json={
            'name': 'Test', 'email': 'not-an-email', 'watch': 'Garmin',
        })
        self.assertEqual(bad.status_code, 400)

        executed = []

        @contextmanager
        def fake_db():
            yield _FakeConn(executed)

        with mock.patch.object(garmin_server, 'db', fake_db):
            ok = self.client.post('/api/beta-signup', json={
                'name': 'Sara',
                'email': 'sara@example.com',
                'watch': 'Coros',
                'goal': 'Halvmaraton',
                'note': 'Springer 4 pass/v',
                'lang': 'sv',
            })
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(ok.get_json()['ok'])
        self.assertEqual(len(executed), 1)
        self.assertIn('INSERT INTO beta_signups', executed[0][0])


if __name__ == '__main__':
    unittest.main()
