import io
import os
import unittest
from unittest import mock
import zipfile

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
import intervals_integration  # noqa: E402
import samsung_health_integration  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


def _build_sample_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            'com.samsung.shealth.exercise.20261128.csv',
            'com.samsung.shealth.exercise,1,2\n'
            'datauuid,start_time,exercise_type,distance,duration,mean_heart_rate,max_heart_rate,calorie,altitude_gain\n'
            'ex-1,2026-11-28 07:30:00,1002,10200,2850000,154,174,640,48\n'
            'ex-2,2026-11-27 17:00:00,10001,0,2400000,118,145,280,0\n',
        )
        zf.writestr(
            'com.samsung.shealth.sleep.20261128.csv',
            'com.samsung.shealth.sleep,1,2\n'
            'start_time,end_time,sleep_duration,sleep_score\n'
            '2026-11-27 23:00:00,2026-11-28 06:45:00,465,86\n',
        )
        zf.writestr(
            'com.samsung.shealth.tracker.heart_rate.20261128.csv',
            'com.samsung.shealth.tracker.heart_rate,1,2\n'
            'start_time,heart_rate\n'
            '2026-11-28 03:10:00,46\n'
            '2026-11-28 09:00:00,72\n',
        )
        zf.writestr(
            'com.samsung.shealth.stress.20261128.csv',
            'com.samsung.shealth.stress,1,2\n'
            'start_time,score\n'
            '2026-11-28 10:00:00,32\n'
            '2026-11-28 14:00:00,48\n',
        )
    return buf.getvalue()


class SamsungHealthParsingTests(unittest.TestCase):
    def test_stable_activity_id_in_expected_range_and_disjoint_from_intervals(self):
        sh_id = samsung_health_integration.stable_activity_id('ex-1')
        iv_id = intervals_integration.stable_activity_id('ex-1')
        self.assertGreaterEqual(sh_id, 1 << 60)
        self.assertLess(sh_id, 1 << 61)
        self.assertNotEqual(sh_id, iv_id)

    def test_parse_zip_extracts_activities_and_wellness(self):
        parsed = samsung_health_integration.parse_export_bytes('samsung_export.zip', _build_sample_zip())
        activities = parsed['activities']
        wellness = parsed['wellness']
        self.assertEqual(len(activities), 2)
        self.assertEqual(activities[0]['source'], 'samsung')
        self.assertEqual(activities[0]['activityType']['typeKey'], 'running')
        self.assertEqual(activities[0]['distance'], 10200.0)
        self.assertEqual(activities[0]['duration'], 2850.0)
        self.assertEqual(activities[0]['averageHR'], 154.0)
        self.assertEqual(activities[1]['activityType']['typeKey'], 'strength_training')

        self.assertEqual(len(wellness), 1)
        self.assertEqual(wellness[0], {
            'date': '2026-11-28',
            'sleep_score': 86,
            'sleep_hours': 7.75,
            'hrv_avg': None,
            'resting_hr': 46,
            'readiness': None,
            'stress_avg': 40,
        })


class SamsungHealthEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.cache_store = {}

        def fake_get_cache(key, user_id=1):
            val = self.cache_store.get((user_id, key))
            return (val, 1000.0) if val is not None else None

        def fake_set_cache(key, value, user_id=1):
            self.cache_store[(user_id, key)] = value

        def fake_clear_cache(*keys, user_id=1):
            for key in keys:
                self.cache_store.pop((user_id, key), None)

        patchers = [
            mock.patch.object(garmin_server, 'get_cache', side_effect=fake_get_cache),
            mock.patch.object(garmin_server, 'set_cache', side_effect=fake_set_cache),
            mock.patch.object(garmin_server, 'clear_cache', side_effect=fake_clear_cache),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.client = garmin_server.app.test_client()
        login = self.client.post('/api/login', json={
            'username': 'hugo', 'password': 'test-password',
        })
        self.csrf = login.get_json()['csrfToken']

    def test_import_status_invalid_file_and_clear(self):
        initial = self.client.get('/api/samsung/status')
        self.assertEqual(initial.status_code, 200)
        self.assertFalse(initial.get_json()['imported'])

        bad = self.client.post(
            '/api/samsung/import',
            data={'file': (io.BytesIO(b'not a valid export'), 'notes.txt')},
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': self.csrf},
        )
        self.assertEqual(bad.status_code, 400)

        good = self.client.post(
            '/api/samsung/import',
            data={'file': (io.BytesIO(_build_sample_zip()), 'export.zip')},
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': self.csrf},
        )
        self.assertEqual(good.status_code, 200)
        payload = good.get_json()
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['activities'], 2)
        self.assertEqual(payload['wellnessDays'], 1)

        after = self.client.get('/api/samsung/status').get_json()
        self.assertTrue(after['imported'])
        self.assertEqual(after['activities'], 2)
        self.assertEqual(after['wellnessDays'], 1)

        cleared = self.client.post('/api/samsung/clear', headers={'X-CSRF-Token': self.csrf})
        self.assertEqual(cleared.status_code, 200)
        self.assertFalse(cleared.get_json()['imported'])


if __name__ == '__main__':
    unittest.main()
