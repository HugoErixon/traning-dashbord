"""Tester för klockoberoende VO₂max och tröskelfart (fitness_metrics.py) + API."""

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

import fitness_metrics  # noqa: E402
import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402
import vdot as vdot_model  # noqa: E402


TODAY = date(2026, 12, 1)


class FitnessMetricsModelTests(unittest.TestCase):
    def test_lap_model_derives_vo2max_threshold_and_28d_delta(self):
        # Halvmaratonprognos på 1:24:00 (5040 s) i dag och 1:26:00 (5160 s) för 28 dagar sedan.
        expected_vdot_today = vdot_model.from_race(vdot_model.HALF_KM, 5040)
        expected_vdot_28 = vdot_model.from_race(vdot_model.HALF_KM, 5160)
        expected_t_today = vdot_model.paces(expected_vdot_today)['T']['paceSec']
        expected_t_28 = vdot_model.paces(expected_vdot_28)['T']['paceSec']

        rp = {
            'available': True,
            'predictions': [{'key': 'half', 'seconds': 5040}],
            'history': [
                {'t': (TODAY - timedelta(days=28)).isoformat(), 'half': 5160},
                {'t': (TODAY - timedelta(days=14)).isoformat(), 'half': 5100},
                {'t': TODAY.isoformat(), 'half': 5040},
            ],
        }
        health = [{'date': (TODAY - timedelta(days=i)).isoformat(), 'resting_hr': 48} for i in range(10)]
        acts = [
            {
                'date': (TODAY - timedelta(days=2)).isoformat(),
                'type': 'running',
                'raw': {'duration': 2400, 'distance': 8000, 'averageHR': 152, 'maxHR': 194},
            },
            {
                'date': (TODAY - timedelta(days=5)).isoformat(),
                'type': 'running',
                'raw': {'duration': 3000, 'distance': 10000, 'averageHR': 155, 'maxHR': 192},
            },
            {
                'date': (TODAY - timedelta(days=9)).isoformat(),
                'type': 'running',
                'raw': {'duration': 2700, 'distance': 9000, 'averageHR': 150, 'maxHR': 195},
            },
        ]

        res = fitness_metrics.compute(acts, health, TODAY, race_prediction=rp, lthr_override=178)
        self.assertTrue(res['available'])
        self.assertEqual(res['vo2max']['source'], 'lap_model')
        self.assertEqual(res['vo2max']['value'], expected_vdot_today)
        self.assertEqual(res['vo2max']['change28'], round(expected_vdot_today - expected_vdot_28, 1))
        self.assertIsNotNone(res['vo2max']['submaxValue'])

        self.assertEqual(res['thresholdPace']['source'], 'lap_model')
        self.assertEqual(res['thresholdPace']['paceSec'], expected_t_today)
        self.assertEqual(res['thresholdPace']['change28Sec'], expected_t_today - expected_t_28)
        self.assertEqual(res['inputs'], {'lthr': 178, 'maxHr': 195, 'rhr': 48, 'runsUsed': 3})
        self.assertEqual(len(res['history']), 3)

    def test_hrr_fallback_from_steady_runs_excludes_short_and_treadmill(self):
        health = [{'date': (TODAY - timedelta(days=i)).isoformat(), 'resting_hr': 50} for i in range(10)]
        acts = [
            # Tre kvalificerande utomhuspass (4:30/km vid ~70 % HRR)
            {'date': (TODAY - timedelta(days=3)).isoformat(), 'type': 'running',
             'raw': {'duration': 2700, 'distance': 10000, 'averageHR': 150, 'maxHR': 190}},
            {'date': (TODAY - timedelta(days=8)).isoformat(), 'type': 'running',
             'raw': {'duration': 2700, 'distance': 10000, 'averageHR': 150, 'maxHR': 190}},
            {'date': (TODAY - timedelta(days=14)).isoformat(), 'type': 'running',
             'raw': {'duration': 2700, 'distance': 10000, 'averageHR': 150, 'maxHR': 190}},
            # För kort pass (< 12 min) -> ska exkluderas
            {'date': (TODAY - timedelta(days=1)).isoformat(), 'type': 'running',
             'raw': {'duration': 300, 'distance': 1500, 'averageHR': 175, 'maxHR': 190}},
            # Löpband utan bandfart -> ska exkluderas
            {'date': (TODAY - timedelta(days=2)).isoformat(), 'type': 'treadmill_running',
             'raw': {'duration': 2400, 'distance': 11000, 'averageHR': 140, 'maxHR': 190}},
        ]

        res = fitness_metrics.compute(acts, health, TODAY, race_prediction={'available': False}, max_hr_override=190)
        self.assertTrue(res['available'])
        self.assertEqual(res['vo2max']['source'], 'hrr_model')
        self.assertEqual(res['thresholdPace']['source'], 'hrr_model')
        self.assertEqual(res['inputs']['runsUsed'], 3)
        self.assertGreaterEqual(res['vo2max']['value'], 45.0)
        self.assertLessEqual(res['vo2max']['value'], 65.0)
        self.assertTrue(len(res['history']) >= 2)

    def test_insufficient_runs_returns_unavailable_with_reason(self):
        res = fitness_metrics.compute([], [], TODAY)
        self.assertFalse(res['available'])
        self.assertIsNone(res['vo2max'])
        self.assertIsNone(res['thresholdPace'])
        self.assertIn('För få jämna utomhuspass', res['reason'])


class FitnessMetricsEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})

    def test_fitness_metrics_endpoint_returns_expected_schema(self):
        fake = {
            'available': True,
            'vo2max': {'value': 56.2, 'change28': 0.8, 'source': 'lap_model',
                       'sourceLabel': 'Trainyzes fart–puls-modell', 'submaxValue': 55.4},
            'thresholdPace': {'paceSec': 239, 'pace': '3:59/km', 'kmh': 15.1,
                              'change28Sec': -4, 'source': 'lap_model',
                              'sourceLabel': 'Trainyzes fart–puls-modell'},
            'inputs': {'lthr': 180, 'maxHr': 198, 'rhr': 48, 'runsUsed': 12},
            'history': [{'date': TODAY.isoformat(), 'vo2max': 56.2, 'thresholdPaceSec': 239}],
        }
        with mock.patch.object(garmin_server, '_compute_trainyze_fitness', return_value=fake):
            resp = self.client.get('/api/fitness-metrics')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body['available'])
        self.assertEqual(body['vo2max']['value'], 56.2)
        self.assertEqual(body['thresholdPace']['pace'], '3:59/km')


if __name__ == '__main__':
    unittest.main()
