import os
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


RAW = {'activityId': 42, 'activityName': 'Stenungsund Running'}


class ActivityNameApiTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.cache = {}
        patches = [
            patch.object(garmin_server, 'get_cache',
                         side_effect=lambda key, user_id=1: (self.cache[key], 0) if key in self.cache else None),
            patch.object(garmin_server, 'set_cache',
                         side_effect=lambda key, value, user_id=1: self.cache.__setitem__(key, value)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def login(self):
        return self.client.post('/api/login', json={
            'username': 'hugo', 'password': 'test-password'}).get_json()['csrfToken']

    def put(self, csrf, name):
        return self.client.put('/api/activities/42/name', json={'name': name}, headers={'X-CSRF-Token': csrf})

    def test_requires_an_owned_activity(self):
        csrf = self.login()
        with patch.object(garmin_server, '_stored_activity_for_user', return_value=None):
            self.assertEqual(self.put(csrf, 'Lugnt').status_code, 404)

    def test_requires_csrf(self):
        self.login()
        with patch.object(garmin_server, '_stored_activity_for_user', return_value=RAW):
            response = self.client.put('/api/activities/42/name', json={'name': 'Lugnt'})
        self.assertEqual(response.status_code, 403)

    def test_rename_shows_in_the_list_and_empty_restores(self):
        csrf = self.login()
        listing = lambda: garmin_server.jsonify({'activities': [dict(RAW)], 'source': 'database'})
        with patch.object(garmin_server, '_stored_activity_for_user', return_value=RAW), \
             patch.object(garmin_server, '_activities_response', side_effect=listing):
            saved = self.put(csrf, '  Backintervaller ')
            named = self.client.get('/api/activities').get_json()['activities'][0]
            restored = self.put(csrf, '')
            plain = self.client.get('/api/activities').get_json()['activities'][0]
        self.assertEqual(saved.get_json()['name'], 'Backintervaller')
        self.assertEqual(named['activityName'], 'Backintervaller')
        self.assertEqual(named['originalName'], 'Stenungsund Running')
        self.assertFalse(restored.get_json()['customName'])
        self.assertEqual(plain['activityName'], 'Stenungsund Running')

    def test_too_long_name_is_rejected(self):
        csrf = self.login()
        with patch.object(garmin_server, '_stored_activity_for_user', return_value=RAW):
            self.assertEqual(self.put(csrf, 'x' * 200).status_code, 400)


if __name__ == '__main__':
    unittest.main()
