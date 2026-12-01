import unittest
from datetime import date

import pace_adapt
import plan_styles
import season_plan
import training_engine
import vdot


def week_for(style, frame, zones, profile):
    profile = plan_styles.profile_for(style, profile)
    return training_engine.build_week({**frame, 'indexInPhase': 1}, zones, profile, 'half',
                                      **plan_styles.engine_options(style, frame))


class PlanStyleTests(unittest.TestCase):
    def setUp(self):
        self.zones = vdot.paces(44)
        self.frames = season_plan.build(date(2027, 4, 25), 'half', 45, 14, 49, zones=self.zones)
        self.base = next(f for f in self.frames if f['phase'] == 'base' and not f['recovery']
                         and f['targetKm'] >= 45)

    def test_days_follow_style_range(self):
        profile = {'preferredDays': [1, 3, 5, 6], 'longRunDay': 6}
        self.assertEqual(plan_styles.run_days('classic', profile), ([1, 3, 5, 6], 6))
        days, long_day = plan_styles.run_days('daily', profile)
        self.assertEqual(len(days), 6)
        self.assertTrue({1, 3, 5, 6} <= set(days))
        self.assertEqual(long_day, 6)
        days, long_day = plan_styles.run_days('few', {'preferredDays': list(range(7)), 'longRunDay': 5})
        self.assertEqual(len(days), 4)
        self.assertIn(5, days)
        self.assertEqual(long_day, 5)

    def test_no_style_keeps_profile(self):
        profile = {'preferredDays': [1, 3], 'experience': 'new'}
        self.assertIs(plan_styles.profile_for(None, profile), profile)
        self.assertEqual(plan_styles.engine_options(None, self.base), {})

    def test_styles_fill_the_same_week_differently(self):
        profile = {'experience': 'recreational'}
        weeks = {key: week_for(key, self.base, self.zones, profile) for key in plan_styles.ORDER}
        runs = {key: [s for s in w['sessions'] if s['type'] != 'lift'] for key, w in weeks.items()}
        kinds = {key: {s['kind'] for s in r} for key, r in runs.items()}
        self.assertEqual(len(runs['few']), 4)
        self.assertGreaterEqual(len(runs['daily']), 6)
        self.assertIn('vo2', kinds['classic'])
        self.assertIn('threshold', kinds['classic'])
        quality = [s for s in runs['threshold'] if s['kind'] in training_engine.LIBRARY]
        self.assertEqual(len(quality), 3)
        self.assertTrue(all(s['kind'].startswith('subt') for s in quality))

    def test_low_volume_gets_fewer_quality_sessions(self):
        self.assertEqual(plan_styles.quality_count('classic', 25), 1)
        self.assertEqual(plan_styles.quality_count('classic', 40), 2)
        self.assertEqual(plan_styles.quality_count('threshold', 30), 2)

    def test_catalogue_suggests_by_level(self):
        data = plan_styles.catalogue(None, 'new')
        self.assertIsNone(data['selected'])
        self.assertEqual(data['suggested'], 'few')
        self.assertEqual([s['key'] for s in data['styles']], list(plan_styles.ORDER))
        self.assertEqual(plan_styles.catalogue('bogus')['selected'], None)


def row(day, verdict='on_target', flags=(), kind='interval', status='completed', delta=0.0):
    return {'date': day, 'title': 'Intervaller', 'status': status,
            'execution': {'discipline': 'run', 'kind': kind, 'repVerdict': verdict,
                          'repDeltaPct': delta, 'flags': list(flags)}}


class PaceAdaptTests(unittest.TestCase):
    TODAY = date(2026, 12, 1)

    def test_no_sessions_keeps_current_fitness(self):
        result = pace_adapt.adapt(44.0, [], self.TODAY)
        self.assertEqual(result['vdot'], 44.0)
        self.assertEqual(result['step'], 0)

    def test_held_sessions_step_up(self):
        rows = [row(date(2026, 11, 26)), row(date(2026, 11, 24))]
        self.assertEqual(pace_adapt.adapt(44.0, rows, self.TODAY)['vdot'], 44.5)

    def test_clearly_fast_sessions_step_up_more(self):
        rows = [row(date(2026, 11, 26), 'too_fast', delta=-4), row(date(2026, 11, 24), 'too_fast', delta=-5)]
        self.assertEqual(pace_adapt.adapt(44.0, rows, self.TODAY)['vdot'], 44.8)

    def test_latest_miss_holds(self):
        rows = [row(date(2026, 11, 26), 'too_slow', ['reps_below_target_pace']),
                row(date(2026, 11, 24)), row(date(2026, 11, 20))]
        self.assertEqual(pace_adapt.adapt(44.0, rows, self.TODAY)['step'], 0)

    def test_two_misses_step_down(self):
        rows = [row(date(2026, 11, 26), 'too_slow'), row(date(2026, 11, 24), flags=['fewer_reps_than_planned'])]
        self.assertEqual(pace_adapt.adapt(44.0, rows, self.TODAY)['vdot'], 43.5)

    def test_missed_easy_old_and_unjudged_rows_are_ignored(self):
        rows = [row(date(2026, 11, 26), status='missed'),
                row(date(2026, 11, 25), kind='easy'),
                row(date(2026, 11, 1)),
                row(date(2026, 11, 24), flags=['treadmill_speed_missing']),
                row(date(2026, 11, 23))]
        result = pace_adapt.adapt(44.0, rows, self.TODAY)
        self.assertEqual(len(result['sessions']), 1)
        self.assertEqual(result['step'], 0)

    def test_without_vdot(self):
        self.assertIsNone(pace_adapt.adapt(None, [row(self.TODAY)], self.TODAY))


if __name__ == '__main__':
    unittest.main()
