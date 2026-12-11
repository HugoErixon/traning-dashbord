"""Dygnets stresskurva och tid per nivå ur Garmins stressValuesArray."""
import os
import unittest

from werkzeug.security import generate_password_hash

os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402

MIN = 60_000


class StressBreakdownTests(unittest.TestCase):
    def test_minutes_per_level_follow_garmins_limits(self):
        # Fem mätningar à 3 min: vila, låg, medel, hög och gränsvärdet 25 (vila).
        values = [[i * 3 * MIN, v] for i, v in enumerate([10, 40, 60, 90, 25])]
        day = garmin_server._stress_breakdown({'stressValuesArray': values})
        self.assertEqual(day['minutes'], {'rest': 6, 'low': 3, 'medium': 3, 'high': 3})
        self.assertEqual(day['activityMin'], 0)

    def test_curve_is_quarter_hour_means_and_activity_has_no_value(self):
        values = [[0, 20], [3 * MIN, 40],          # första kvarten: medel 30
                  [15 * MIN, -2], [18 * MIN, -2],   # andra kvarten: träning, ingen mätning
                  [30 * MIN, -1]]                   # klockan av: räknas inte alls
        day = garmin_server._stress_breakdown({'stressValuesArray': values})
        self.assertEqual(day['curve'], [[0, 30], [15 * MIN, None]])
        self.assertEqual(day['activityMin'], 6)

    def test_missing_or_broken_data_gives_none(self):
        self.assertIsNone(garmin_server._stress_breakdown({}))
        self.assertIsNone(garmin_server._stress_breakdown(None))
        self.assertIsNone(garmin_server._stress_breakdown({'stressValuesArray': [[None, 5], 'x', [1]]}))


if __name__ == '__main__':
    unittest.main()
