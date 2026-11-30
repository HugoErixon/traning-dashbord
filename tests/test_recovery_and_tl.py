"""Tester för Trainyzes egna Training Load, sömnpoäng och TL-drivna CNS-poäng."""

import unittest
from datetime import date, timedelta

import recovery_model
import training_load


class TrainyzeTrainingLoadTests(unittest.TestCase):
    def test_hr_and_duration_ignore_garmin_tl_and_boost_intervals(self):
        steady = {
            'activityType': {'typeKey': 'running'},
            'duration': 3600,
            'averageHR': 150,
            'maxHR': 158,
            'activityTrainingLoad': 999,  # ska ignoreras när puls + tid finns
        }
        intervals = {
            'activityType': {'typeKey': 'track_running'},
            'duration': 3600,
            'averageHR': 150,
            'maxHR': 192,
            'activityTrainingLoad': 1,
        }
        load_steady = training_load.compute_activity_load(steady, rhr_base=50.0, max_hr=195.0)
        load_intervals = training_load.compute_activity_load(intervals, rhr_base=50.0, max_hr=195.0)
        self.assertNotEqual(load_steady, 999)
        self.assertGreater(load_steady, 50)
        self.assertGreater(load_intervals, load_steady)

    def test_synthetic_load_and_no_hr_fallbacks(self):
        self.assertEqual(training_load.compute_activity_load({'activityTrainingLoad': 123}), 123.0)
        self.assertEqual(
            training_load.compute_activity_load({'activityType': {'typeKey': 'running'}, 'duration': 1800}),
            45.0,
        )
        self.assertEqual(training_load.compute_activity_load({}), 0.0)


class RecoveryModelTests(unittest.TestCase):
    def _prior(self):
        return [
            {
                'date': (date(2026, 11, 1) + timedelta(days=i)).isoformat(),
                'hrv_avg': 65 + (i % 3) - 1,
                'resting_hr': 49 + (i % 2),
                'sleep_hours': 7.8,
                'sleep_start': '2026-11-01 23:00',
            }
            for i in range(14)
        ]

    def test_sleep_score_rewards_good_night_over_short_poor_night(self):
        prior = self._prior()
        good = recovery_model.compute_sleep_score(
            sleep_hours=8.2, deep_pct=20, rem_pct=24, awake_pct=2,
            sleep_start='2026-11-15 23:10', hrv_avg=74, resting_hr=47, prior_health=prior,
        )
        poor = recovery_model.compute_sleep_score(
            sleep_hours=5.4, deep_pct=10, rem_pct=13, awake_pct=12,
            sleep_start='2026-11-15 02:15', hrv_avg=45, resting_hr=56, prior_health=prior,
        )
        self.assertGreaterEqual(good, 85)
        self.assertLessEqual(poor, 60)

    def test_cns_decreases_after_workout_based_on_tl(self):
        prior = self._prior()
        rest_cns = recovery_model.compute_cns(
            hrv_avg=70, resting_hr=48, sleep_score=86, prior_health=prior,
            today_tl=0.0, chronic_tl=80.0, sleep_hours=8.0,
        )
        after_easy = recovery_model.compute_cns(
            hrv_avg=70, resting_hr=48, sleep_score=86, prior_health=prior,
            today_tl=75.0, chronic_tl=80.0, sleep_hours=8.0,
        )
        after_hard = recovery_model.compute_cns(
            hrv_avg=70, resting_hr=48, sleep_score=86, prior_health=prior,
            today_tl=180.0, chronic_tl=80.0, sleep_hours=8.0,
        )
        self.assertEqual(rest_cns['source'], 'trainyze')
        self.assertEqual(rest_cns['score'], rest_cns['morningScore'])
        self.assertEqual(rest_cns['workoutPenalty'], 0)
        self.assertGreater(after_easy['workoutPenalty'], 0)
        self.assertGreater(after_hard['workoutPenalty'], after_easy['workoutPenalty'])
        self.assertLess(after_easy['score'], rest_cns['score'])
        self.assertLess(after_hard['score'], after_easy['score'])


if __name__ == '__main__':
    unittest.main()
