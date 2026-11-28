import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
import intervals_integration  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


class IntervalsNormalizationTests(unittest.TestCase):
    def test_stable_activity_id_is_deterministic_positive_bigint(self):
        first = intervals_integration.stable_activity_id('i98765432')
        second = intervals_integration.stable_activity_id('i98765432')
        other = intervals_integration.stable_activity_id('i98765433')
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertGreaterEqual(first, 1 << 61)
        self.assertLess(first, 1 << 62)

    def test_normalize_activity_maps_run_and_race_fields(self):
        raw = {
            'id': 'i4242',
            'name': 'Halvmaraton',
            'type': 'Run',
            'start_date_local': '2026-11-20T09:00:00',
            'distance': 21097.5,
            'moving_time': 5400,
            'elapsed_time': 5412,
            'average_heartrate': 168.4,
            'max_heartrate': 186,
            'total_elevation_gain': 112.0,
            'average_watts': 315,
            'average_cadence': 182,
            'icu_training_load': 134,
            'race': True,
            'device_name': 'Garmin Forerunner 965',
        }
        norm = intervals_integration.normalize_activity(raw)
        self.assertEqual(norm['source'], 'intervals')
        self.assertEqual(norm['externalActivityId'], 'i4242')
        self.assertEqual(norm['activityType']['typeKey'], 'running')
        self.assertEqual(norm['eventType']['typeKey'], 'race')
        self.assertEqual(norm['distance'], 21097.5)
        self.assertEqual(norm['duration'], 5400.0)
        self.assertEqual(norm['averageHR'], 168.4)
        self.assertEqual(norm['trainingLoad'], 134.0)
        self.assertEqual(norm['manufacturer'], 'Garmin Forerunner 965')

    def test_normalize_wellness_day_converts_sleep_hrv_and_scales(self):
        rec = intervals_integration.normalize_wellness_day({
            'id': '2026-11-28',
            'sleepSecs': 27900,  # 7.75 h
            'sleepScore': 84.2,
            'hrv': 67.6,
            'restingHR': 46,
            'readiness': 8,      # 1–10 → 80
            'stress': 2,         # 1–4 → 50
        })
        self.assertEqual(rec, {
            'date': '2026-11-28',
            'sleep_score': 84,
            'sleep_hours': 7.75,
            'hrv_avg': 68,
            'resting_hr': 46,
            'readiness': 80,
            'stress_avg': 50,
        })

    def test_normalize_wellness_day_skips_empty_or_invalid_dates(self):
        self.assertIsNone(intervals_integration.normalize_wellness_day({'id': 'bad-date', 'hrv': 60}))
        self.assertIsNone(intervals_integration.normalize_wellness_day({'id': '2026-11-28'}))

    def test_parse_webhook_events_extracts_activity_and_wellness(self):
        events = intervals_integration.parse_webhook_events({
            'secret': 'top-secret',
            'events': [
                {'type': 'ACTIVITY_UPLOADED', 'athlete_id': 'i101', 'activity': {'id': 'i555'}},
                {'type': 'WELLNESS_UPDATED', 'athlete_id': 'i101', 'date': '2026-11-28'},
            ],
        })
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]['type'], 'ACTIVITY_UPLOADED')
        self.assertEqual(events[0]['activity_id'], 'i555')
        self.assertEqual(events[1]['type'], 'WELLNESS_UPDATED')
        self.assertEqual(events[1]['date'], '2026-11-28')


class IntervalsConnectAndWebhookTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server._TESTING_INTERVALS_STATES.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patchers = [
            mock.patch.object(garmin_server, 'INTERVALS_CLIENT_ID', 'icu-client'),
            mock.patch.object(garmin_server, 'INTERVALS_CLIENT_SECRET', 'icu-secret'),
            mock.patch.object(garmin_server, 'INTERVALS_REDIRECT_URI',
                              'https://trainyze.test/intervals/callback'),
            mock.patch.object(garmin_server, 'INTERVALS_TOKEN_ROOT', Path(self.tmp.name)),
            mock.patch.object(garmin_server, 'INTERVALS_WEBHOOK_SECRET', 'hook-secret-123'),
            mock.patch.object(garmin_server, 'get_cache', return_value=None),
            mock.patch.object(garmin_server, 'set_cache'),
            mock.patch.object(garmin_server, 'clear_cache'),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = garmin_server.app.test_client()
        login = self.client.post('/api/login', json={
            'username': 'hugo', 'password': 'test-password',
        })
        self.csrf = login.get_json()['csrfToken']

    def post(self, path, payload=None):
        return self.client.post(path, json=payload, headers={'X-CSRF-Token': self.csrf})

    def test_oauth_connect_callback_status_and_replay_protection(self):
        resp = self.post('/api/intervals/connect')
        self.assertEqual(resp.status_code, 200)
        url = resp.get_json()['authorizationUrl']
        state = parse_qs(urlparse(url).query)['state'][0]

        token_payload = {
            'access_token': 'icu-access-token',
            'scope': 'ACTIVITY:READ,WELLNESS:READ',
            'athlete': {'id': 'i777', 'name': 'Hugo Löpare'},
        }
        with mock.patch.object(intervals_integration, 'exchange_code', return_value=token_payload):
            cb = self.client.get('/intervals/callback', query_string={
                'state': state, 'code': 'auth-code-1',
            })
        self.assertEqual(cb.status_code, 200)
        self.assertIn(b'data-intervals-status="connected"', cb.data)

        status = self.client.get('/api/intervals/status').get_json()
        self.assertTrue(status['connected'])
        self.assertEqual(status['mode'], 'oauth')
        self.assertEqual(status['athleteId'], 'i777')
        self.assertEqual(status['athleteName'], 'Hugo Löpare')

        # Återanvändning av engångs-state ska nekas
        replay = self.client.get('/intervals/callback', query_string={
            'state': state, 'code': 'auth-code-1',
        })
        self.assertEqual(replay.status_code, 400)
        self.assertIn(b'data-intervals-status="expired"', replay.data)

    def test_api_key_connect_sync_and_disconnect(self):
        with mock.patch.object(intervals_integration, 'athlete_profile',
                               return_value={'id': 'i888', 'name': 'Hugo API'}):
            resp = self.post('/api/intervals/connect', {'apiKey': 'my-personal-key'})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body['connected'])
        self.assertEqual(body['mode'], 'api_key')
        self.assertEqual(body['athleteId'], 'i888')

        sample_act = [{
            'id': 'i1001', 'name': 'Distanspass', 'type': 'Run',
            'start_date_local': '2026-11-28T07:30:00', 'distance': 10000, 'moving_time': 2850,
        }]
        sample_well = [{
            'id': '2026-11-28', 'sleepSecs': 28800, 'hrv': 70, 'restingHR': 45,
        }]
        with mock.patch.object(intervals_integration, 'athlete_activities', return_value=sample_act), \
             mock.patch.object(intervals_integration, 'athlete_wellness', return_value=sample_well):
            sync_resp = self.post('/api/intervals/sync')
        self.assertEqual(sync_resp.status_code, 200)
        self.assertEqual(sync_resp.get_json(), {'ok': True, 'activities': 1, 'wellnessDays': 1})

        disc = self.post('/api/intervals/disconnect')
        self.assertEqual(disc.status_code, 200)
        self.assertFalse(disc.get_json()['connected'])
        self.assertFalse(garmin_server._intervals_token_path('hugo').exists())

    def test_webhook_requires_secret_and_matches_athlete(self):
        garmin_server._save_intervals_tokens('hugo', {
            'access_token': 'tok', 'athlete_id': 'i777', 'athlete': {'id': 'i777'},
        })
        bad = self.client.post('/api/intervals/webhook', json={
            'secret': 'wrong', 'events': [{'type': 'ACTIVITY_UPLOADED', 'athlete_id': 'i777'}],
        })
        self.assertEqual(bad.status_code, 401)

        ok = self.client.post('/api/intervals/webhook', json={
            'secret': 'hook-secret-123',
            'events': [
                {'type': 'ACTIVITY_UPLOADED', 'athlete_id': 'i777', 'activity': {'id': 'i99'}},
                {'type': 'WELLNESS_UPDATED', 'athlete_id': 'i777', 'date': '2026-11-28'},
                {'type': 'ACTIVITY_UPLOADED', 'athlete_id': 'i_unknown', 'activity': {'id': 'i100'}},
            ],
        })
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_json(), {'ok': True, 'received': 3, 'triggered': 2})


if __name__ == '__main__':
    unittest.main()
