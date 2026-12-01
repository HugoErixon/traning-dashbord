"""Tester för klockoberoende Uthållighetspoäng (endurance_score.py) + API."""

from datetime import date, timedelta
import os
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import endurance_score  # noqa: E402
import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


TODAY = date(2026, 12, 1)


class EnduranceScoreTests(unittest.TestCase):
    def test_high_volume_long_runs_and_vo2_beat_light_training(self):
        high_acts = []
        light_acts = []
        for day_off in range(84):
            d = (TODAY - timedelta(days=day_off)).isoformat()
            if day_off % 7 == 0:
                # Veckans långpass 95 min + högre puls
                high_acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'running'},
                    'duration': 5700, 'averageHR': 156, 'maxHR': 195,
                }})
            elif day_off % 2 == 1:
                high_acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'running'},
                    'duration': 3000, 'averageHR': 148, 'maxHR': 195,
                }})
            if day_off % 10 == 0:
                light_acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'running'},
                    'duration': 1800, 'averageHR': 135, 'maxHR': 195,
                }})

        high = endurance_score.compute(high_acts, TODAY, vo2max=58.0, rhr=48.0, max_hr=195.0)
        light = endurance_score.compute(light_acts, TODAY, vo2max=39.0, rhr=55.0, max_hr=195.0)

        self.assertTrue(high['available'])
        self.assertTrue(light['available'])
        self.assertGreater(high['score'], light['score'] + 2000)
        self.assertIn(high['level'], ('well_trained', 'expert', 'superior', 'elite'))
        self.assertIn(light['level'], ('recreational', 'intermediate'))
        self.assertEqual(high['activeWeeks'], 12)
        self.assertGreater(high['longSessionsCount'], 5)

    def test_multisport_breakdown_sums_to_100_and_orders_top_sport_first(self):
        acts = []
        for day_off in range(30):
            d = (TODAY - timedelta(days=day_off)).isoformat()
            if day_off % 3 == 0:
                acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'running'},
                    'duration': 3600, 'averageHR': 155, 'maxHR': 195,
                }})
            if day_off % 6 == 1:
                acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'cycling'},
                    'duration': 3000, 'averageHR': 138, 'maxHR': 195,
                }})
            if day_off % 7 == 2:
                acts.append({'date': d, 'raw': {
                    'activityType': {'typeKey': 'strength_training'},
                    'duration': 2700, 'averageHR': 115, 'maxHR': 195,
                }})

        res = endurance_score.compute(acts, TODAY, vo2max=55.0, max_hr=195.0)
        self.assertTrue(res['available'])
        sports = res['sports']
        self.assertEqual(sports[0]['key'], 'running')
        self.assertEqual(sum(s['sharePct'] for s in sports), 100)
        self.assertEqual({s['key'] for s in sports}, {'running', 'cycling', 'strength'})
        self.assertTrue(len(res['history']) >= 5)

    def test_change28_tracks_progress_and_strips_garmin_tl(self):
        # Fler och längre pass senaste 28 dagarna än perioden innan -> positiv change28
        acts = []
        for day_off in range(75, 29, -4):
            d = (TODAY - timedelta(days=day_off)).isoformat()
            acts.append({'date': d, 'raw': {
                'activityType': {'typeKey': 'running'},
                'duration': 1800, 'averageHR': 140, 'maxHR': 195,
                'activityTrainingLoad': 9999,  # ska ignoreras
            }})
        for day_off in range(28, -1, -2):
            d = (TODAY - timedelta(days=day_off)).isoformat()
            acts.append({'date': d, 'raw': {
                'activityType': {'typeKey': 'running'},
                'duration': 4200, 'averageHR': 158, 'maxHR': 195,
            }})

        res = endurance_score.compute(acts, TODAY, vo2max=55.0, max_hr=195.0)
        self.assertTrue(res['available'])
        self.assertIsNotNone(res['change28'])
        self.assertGreater(res['change28'], 0)
        self.assertLess(res['score'], 11000)

    def test_insufficient_activities_returns_unavailable(self):
        res = endurance_score.compute([], TODAY)
        self.assertFalse(res['available'])
        self.assertIn('För få registrerade pass', res['reason'])


class EnduranceScoreEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})

    def test_endurance_score_endpoint_returns_expected_schema(self):
        fake = {
            'available': True,
            'score': 7820,
            'level': 'expert',
            'levelLabel': 'Expert',
            'change28': 195,
            'components': {'load': 2600, 'vo2': 1800, 'longSessions': 720, 'consistency': 800},
            'sports': [{'key': 'running', 'label': 'Löpning', 'sharePct': 82, 'hours': 48.5, 'sessions': 40}],
            'activeWeeks': 12,
            'longSessionsCount': 11,
            'history': [{'date': TODAY.isoformat(), 'score': 7820}],
        }
        with mock.patch.object(garmin_server, '_compute_trainyze_endurance', return_value=fake):
            resp = self.client.get('/api/endurance-score')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body['available'])
        self.assertEqual(body['score'], 7820)
        self.assertEqual(body['sports'][0]['sharePct'], 82)


if __name__ == '__main__':
    unittest.main()
