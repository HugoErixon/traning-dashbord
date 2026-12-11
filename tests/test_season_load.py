import unittest

import season_plan


def weeks():
    return [
        {'week': 50, 'phase': 'base', 'recovery': False, 'targetKm': 60, 'longRunKm': 18},
        {'week': 51, 'phase': 'base', 'recovery': False, 'targetKm': 64, 'longRunKm': 19},
        {'week': 52, 'phase': 'base', 'recovery': False, 'targetKm': 68, 'longRunKm': 20},
        {'week': 53, 'phase': 'taper', 'recovery': False, 'targetKm': 40, 'longRunKm': 14},
    ]


class FitLoadTests(unittest.TestCase):
    def test_overreaching_cuts_volume_and_quality(self):
        out = {w['week']: w for w in season_plan.fit_load(weeks(), {'state': 'overreaching'}, {}, 50)}
        self.assertEqual(out[50]['targetKm'], 48)
        self.assertEqual(out[51]['targetKm'], 51)
        self.assertEqual(out[51]['qualityCap'], 1)
        self.assertIn('lägre volym', out[51]['loadNote'])
        self.assertEqual(out[52]['targetKm'], 68)  # längre fram följer rampen

    def test_strained_cuts_ten_percent(self):
        out = {w['week']: w for w in season_plan.fit_load(weeks(), {'state': 'strained'}, {}, 50)}
        self.assertEqual(out[50]['targetKm'], 54)

    def test_building_holds_next_week(self):
        out = {w['week']: w for w in season_plan.fit_load(weeks(), {'state': 'building'}, {}, 50)}
        self.assertEqual(out[50]['targetKm'], 60)
        self.assertEqual(out[51]['targetKm'], 60)

    def test_return_after_break_caps_at_recent_average(self):
        actual = {47: 20, 48: 25, 49: 30}
        out = {w['week']: w for w in season_plan.fit_load(weeks(), {'state': 'detraining'}, actual, 50)}
        self.assertEqual(out[50]['targetKm'], 28)
        self.assertEqual(out[51]['targetKm'], 28)
        self.assertLessEqual(out[50]['longRunKm'], 28 * 0.30)

    def test_normal_state_and_taper_untouched(self):
        out = season_plan.fit_load(weeks(), {'state': 'productive'}, {}, 50)
        self.assertEqual([w['targetKm'] for w in out], [60, 64, 68, 40])
        out = {w['week']: w for w in season_plan.fit_load(weeks(), {'state': 'overreaching'}, {}, 53)}
        self.assertEqual(out[53]['targetKm'], 40)


if __name__ == '__main__':
    unittest.main()
