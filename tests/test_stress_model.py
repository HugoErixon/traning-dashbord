"""Tester för den klockoberoende stressmodellen (stress_model.py) och API-integrationen."""

from datetime import date, datetime, timedelta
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
import stress_model  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


MIN_MS = 60_000
BASE_MS = 1_795_993_200_000  # 2026-11-30 00:00 Stockholm (UTC+1)


class IntradayStressModelTests(unittest.TestCase):
    def test_masks_steps_and_activities_and_scores_sedentary_buckets(self):
        # Kvart 0 (vila: 48 bpm), kvart 1 (hög vilopuls: 78 bpm),
        # kvart 2 (många steg -> aktivitet), kvart 3 (inom träningspass -> aktivitet)
        hr_samples = []
        for q, bpm in [(0, 48), (1, 78), (2, 115), (3, 145)]:
            for m in range(0, 14, 2):
                hr_samples.append([BASE_MS + (q * 15 + m) * MIN_MS, bpm])

        step_buckets = [
            {'startGMT': '2026-11-29T23:00:00.0', 'steps': 0},
            {'startGMT': '2026-11-29T23:15:00.0', 'steps': 10},
            {'startGMT': '2026-11-29T23:30:00.0', 'steps': 950},
        ]
        activity_windows = [
            (BASE_MS + 45 * MIN_MS, BASE_MS + 60 * MIN_MS),
        ]

        res = stress_model.compute_intraday_stress(
            hr_samples,
            step_buckets=step_buckets,
            activity_windows=activity_windows,
            rhr_base=50.0,
        )
        self.assertEqual(res['source'], 'trainyze')
        curve = res['day']['curve']
        self.assertEqual(len(curve), 4)
        self.assertLessEqual(curve[0][1], 25)       # vila
        self.assertGreater(curve[1][1], 50)         # förhöjd stillasittande puls
        self.assertIsNone(curve[2][1])              # steg > 450 -> aktivitet
        self.assertIsNone(curve[3][1])              # träningsfönster -> aktivitet
        self.assertEqual(res['day']['activityMin'], 28)
        self.assertGreater(res['day']['minutes']['rest'], 0)

    def test_light_steps_use_30th_percentile_instead_of_activity_mask(self):
        # 250 steg med kort promenadtopp (95, 92) men mest stillasittande (50-53 bpm)
        # ska inte bli Aktivitet och ska inte ge hög stress från promenadtoppen.
        vals = [50, 52, 51, 53, 95, 92, 50]
        hr_samples = [[BASE_MS + i * 2 * MIN_MS, bpm] for i, bpm in enumerate(vals)]
        step_buckets = [{'startGMT': '2026-11-29T23:00:00.0', 'steps': 250}]
        res = stress_model.compute_intraday_stress(hr_samples, step_buckets=step_buckets, rhr_base=50.0)
        self.assertEqual(res['day']['activityMin'], 0)
        self.assertIsNotNone(res['day']['curve'][0][1])
        self.assertLessEqual(res['day']['curve'][0][1], 25)

    def test_blends_overnight_hrv_readings(self):
        hr_samples = [[BASE_MS + m * MIN_MS, 50] for m in range(0, 14, 2)]
        low_hrv = [{'readingTimeGMT': '2026-11-29T23:05:00.0', 'hrvValue': 38}]
        high_hrv = [{'readingTimeGMT': '2026-11-29T23:05:00.0', 'hrvValue': 90}]

        res_low = stress_model.compute_intraday_stress(
            hr_samples, rhr_base=50.0, hrv_readings=low_hrv, hrv_base_ln=4.1, hrv_sd_ln=0.15,
        )
        res_high = stress_model.compute_intraday_stress(
            hr_samples, rhr_base=50.0, hrv_readings=high_hrv, hrv_base_ln=4.1, hrv_sd_ln=0.15,
        )
        self.assertGreater(res_low['avg'], res_high['avg'])

    def test_normal_awake_sitting_hr_stays_in_rest_or_low(self):
        # Normal vaken vilopuls (+10 till +15 bpm över sovande RHR) ska inte ge hög stress.
        hr_samples = []
        for q, bpm in [(0, 60), (1, 65)]:
            for m in range(0, 14, 2):
                hr_samples.append([BASE_MS + (q * 15 + m) * MIN_MS, bpm])
        res = stress_model.compute_intraday_stress(hr_samples, rhr_base=50.0)
        self.assertLessEqual(res['avg'], 35)
        self.assertTrue(all(pt[1] <= 35 for pt in res['day']['curve']))


class DailyStressSeriesTests(unittest.TestCase):
    def test_causal_baseline_warmup_and_stress_response(self):
        start = date(2026, 11, 1)
        health = []
        acts = []
        for i in range(12):
            d = (start + timedelta(days=i)).isoformat()
            if i == 10:
                # Sliten dag: låg HRV, hög RHR, kort sömn + hårt pass
                health.append({'date': d, 'hrv_avg': 38, 'resting_hr': 56, 'sleep_hours': 5.5})
                acts.append({'date': d, 'raw': {'duration': 3600, 'averageHR': 170, 'maxHR': 190}})
            elif i == 11:
                # Återhämtad dag: hög HRV, låg RHR, god sömn, vila
                health.append({'date': d, 'hrv_avg': 82, 'resting_hr': 46, 'sleep_hours': 8.8})
            else:
                health.append({'date': d, 'hrv_avg': 65, 'resting_hr': 49, 'sleep_hours': 7.5})
                if i % 2 == 0:
                    acts.append({'date': d, 'raw': {'duration': 2400, 'averageHR': 142, 'maxHR': 175}})

        out = stress_model.compute_daily_stress_series(health, acts)
        # Första 7 dagarna är uppvärmning
        self.assertIsNone(out['by_date'][start.isoformat()]['score'])
        self.assertIsNone(out['by_date'][(start + timedelta(days=6)).isoformat()]['score'])
        # Dag 10 ska ha tydligt högre stress än dag 11
        s_hard = out['by_date'][(start + timedelta(days=10)).isoformat()]['score']
        s_easy = out['by_date'][(start + timedelta(days=11)).isoformat()]['score']
        self.assertIsNotNone(s_hard)
        self.assertIsNotNone(s_easy)
        self.assertGreater(s_hard, s_easy + 15)

    def test_double_run_day_with_normal_morning_does_not_spike_to_70(self):
        start = date(2026, 11, 1)
        health = []
        acts = []
        for i in range(15):
            d = (start + timedelta(days=i)).isoformat()
            if i == 14:
                # Normal morgon + två pass samma dag (likt dubbelpassdag)
                health.append({'date': d, 'hrv_avg': 62, 'resting_hr': 50, 'sleep_hours': 7.5})
                acts.append({'date': d, 'raw': {'duration': 2400, 'averageHR': 152, 'maxHR': 188}})
                acts.append({'date': d, 'raw': {'duration': 4200, 'averageHR': 162, 'maxHR': 188}})
            else:
                health.append({'date': d, 'hrv_avg': 65, 'resting_hr': 49, 'sleep_hours': 7.5})
                if i % 2 == 0:
                    acts.append({'date': d, 'raw': {'duration': 2700, 'averageHR': 148, 'maxHR': 185}})

        out = stress_model.compute_daily_stress_series(health, acts)
        s_double = out['by_date'][(start + timedelta(days=14)).isoformat()]['score']
        self.assertIsNotNone(s_double)
        self.assertLess(s_double, 60)


class StressHistoryEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})

    def test_stress_history_uses_trainyze_source_and_live_cache(self):
        today = date.today().isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        fake_ctx = {
            'by_date': {yesterday: {'score': 27}, today: {'score': 31}},
            'values': [{'date': yesterday, 'value': 27}, {'date': today, 'value': 31}],
        }
        live_health = {
            'date': today,
            'stress': {'avg': 39, 'max': 78, 'source': 'trainyze'},
        }
        with mock.patch.object(garmin_server, '_trainyze_stress_context', return_value=(fake_ctx, [])), \
             mock.patch.object(garmin_server, 'get_cache', return_value=(live_health, 1000.0)):
            resp = self.client.get('/api/health/stress-history?days=30')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body['source'], 'trainyze')
        self.assertEqual(body['values'], [
            {'date': yesterday, 'value': 27},
            {'date': today, 'value': 39},
        ])


    def test_cns_history_ends_on_todays_live_number(self):
        live_health = {'cns': {'source': 'trainyze', 'score': 58, 'morningScore': 80,
                               'workoutPenalty': 22, 'todayLoad': 140}}
        with mock.patch.object(garmin_server, 'get_cache', return_value=(live_health, 1000.0)):
            resp = self.client.get('/api/health/cns-history?days=14')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(len(body['values']), 14)
        self.assertEqual(body['values'][-1]['date'], date.today().isoformat())
        self.assertEqual(body['values'][-1]['score'], 58)
        self.assertEqual(body['values'][-1]['morning'], 80)
        self.assertEqual(body['values'][-1]['penalty'], 22)
        self.assertIsNone(body['values'][0]['score'])
        self.assertEqual(body['today']['date'], date.today().isoformat())
        self.assertEqual(body['today']['morning'], 80)
        self.assertEqual(body['today']['score'], 58)

    def test_earlier_day_stress_falls_back_to_the_daily_score_without_garmin(self):
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        fake_ctx = {'by_date': {yesterday: {'score': 33}}, 'values': []}
        with mock.patch.object(garmin_server, '_trainyze_stress_context', return_value=(fake_ctx, [])), \
             mock.patch.object(garmin_server, '_garmin_connected', return_value=False), \
             mock.patch.object(garmin_server, 'get_cache', return_value=None):
            resp = self.client.get(f'/api/health/day/{yesterday}/stress')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()['stress']['avg'], 33)
        self.assertIsNone(resp.get_json()['stress']['day'])

    def test_earlier_day_stress_builds_the_curve_from_that_days_heart_rate(self):
        day = date.today() - timedelta(days=2)
        start = int(datetime.combine(day, datetime.min.time()).timestamp() * 1000)
        hr = {'heartRateValues': [[start + i * 120_000, 55 + (i % 7)] for i in range(300)], 'restingHeartRate': 50}
        client = mock.Mock()
        client.get_heart_rates.return_value = hr
        client.get_steps_data.return_value = []
        client.get_hrv_data.return_value = {}
        fake_ctx = {'by_date': {}, 'values': []}
        with mock.patch.object(garmin_server, '_trainyze_stress_context', return_value=(fake_ctx, [])), \
             mock.patch.object(garmin_server, '_garmin_connected', return_value=True), \
             mock.patch.object(garmin_server, 'get_garmin', return_value=client), \
             mock.patch.object(garmin_server, 'get_cache', return_value=None), \
             mock.patch.object(garmin_server, 'set_cache') as saved:
            resp = self.client.get(f'/api/health/day/{day.isoformat()}/stress')
        self.assertEqual(resp.status_code, 200)
        stress = resp.get_json()['stress']
        self.assertTrue(stress['day']['curve'])
        client.get_heart_rates.assert_called_once_with(day.isoformat())
        saved.assert_called_once()

if __name__ == '__main__':
    unittest.main()
