from datetime import date, timedelta
import unittest

from training_status import assess


TODAY = date(2026, 11, 28)


class TrainingStatusTests(unittest.TestCase):
    def evaluate(self, current=100, previous=100, pace=250, hrv=60, taper=False,
                 load_key='activityTrainingLoad'):
        days = [TODAY - timedelta(days=i) for i in range(42)]
        activities = [
            {'date': day, 'raw': {load_key: value}}
            for i, day in enumerate(days)
            if (value := current if i < 7 else previous if i < 14 else 100)
        ]
        metrics = [{'date': day, 'lactate_pace': pace if i < 14 else 250}
                   for i, day in enumerate(days)]
        health = [{'date': day, 'hrv_avg': hrv if i < 7 else 60}
                  for i, day in enumerate(days)]
        return assess(activities, metrics, health, TODAY, taper)

    def test_status_rules(self):
        for expected, parameters in (
            ('productive', {'pace': 242}),
            ('maintaining', {}),
            ('unproductive', {'pace': 260}),
            ('recovery', {'current': 60, 'pace': 260}),
            ('peaking', {'current': 60, 'taper': True}),
            ('detraining', {'current': 60, 'previous': 60, 'pace': 260}),
            ('strained', {'hrv': 50}),
            ('overreaching', {'current': 160, 'hrv': 50}),
            ('building', {'current': 160}),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(self.evaluate(**parameters)['state'], expected)

    def test_duration_fallback_is_disclosed(self):
        result = self.evaluate(current=160, hrv=50, load_key='duration')
        self.assertEqual(result['state'], 'strained')
        self.assertEqual(result['signals'][0], {'label': 'Träningstid', 'change': 60})

    def test_missing_history_does_not_imply_stable_fitness_or_recovery(self):
        result = assess([], [], [], TODAY, taper=True)
        self.assertEqual(result['state'], 'insufficient')
        self.assertTrue(all(signal['change'] is None for signal in result['signals']))

    def test_trainyze_forecast_can_supply_fitness_without_garmin(self):
        days = [TODAY - timedelta(days=i) for i in range(42)]
        activities = [{'date': day, 'raw': {'duration': 1800}} for day in days]
        forecast = [{'t': day, 'half': 5100 if i < 14 else 5250}
                    for i, day in enumerate(days)]
        result = assess(activities, [], [], TODAY, forecast=forecast)
        self.assertEqual(result['state'], 'productive')
        self.assertEqual(result['signals'][1]['label'], 'Trainyzes löpprognos')
