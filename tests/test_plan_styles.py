import unittest
from datetime import date, timedelta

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
    START = date(2026, 11, 16)

    def test_no_sessions_keeps_current_fitness(self):
        result = pace_adapt.adapt(44.0, [], self.TODAY)
        self.assertEqual(result['vdot'], 44.0)
        self.assertEqual((result['step'], result['volume']), (0, 0))

    def test_a_new_plan_starts_below_current_fitness(self):
        result = pace_adapt.adapt(44.0, [], self.TODAY, since=self.START)
        self.assertEqual(result['vdot'], 43.0)

    def test_target_reached_climbs_back_then_alternates_time_and_pace(self):
        days = [date(2026, 11, d) for d in (17, 19, 22, 24, 26)]
        steps = []
        for n in range(1, 6):
            r = pace_adapt.adapt(44.0, [row(d) for d in days[:n]], self.TODAY, since=self.START)
            steps.append((r['step'], r['volume']))
        self.assertEqual(steps, [(-0.5, 0), (0.0, 0), (0.0, 1), (0.5, 1), (0.5, 2)])

    def test_clearly_fast_raises_the_pace(self):
        rows = [row(date(2026, 11, 26), 'too_fast', delta=-4)]
        result = pace_adapt.adapt(44.0, rows, self.TODAY)
        self.assertEqual((result['vdot'], result['volume']), (44.5, 0))

    def test_too_slow_eases_the_pace_and_cut_short_the_volume(self):
        rows = [row(date(2026, 11, 20)), row(date(2026, 11, 26), 'too_slow', ['reps_below_target_pace'])]
        self.assertEqual(pace_adapt.adapt(44.0, rows, self.TODAY)['vdot'], 43.5)
        rows = [row(date(2026, 11, 20)), row(date(2026, 11, 26), flags=['fewer_reps_than_planned'])]
        result = pace_adapt.adapt(44.0, rows, self.TODAY)
        self.assertEqual((result['step'], result['volume']), (0, 0))

    def test_mixed_holds(self):
        rows = [row(date(2026, 11, 26), flags=['faded_across_reps'])]
        result = pace_adapt.adapt(44.0, rows, self.TODAY)
        self.assertEqual((result['step'], result['volume']), (0, 0))

    def test_steps_are_capped(self):
        rows = [row(date(2026, 11, 17) + timedelta(days=i), 'too_fast', delta=-5) for i in range(10)]
        result = pace_adapt.adapt(44.0, rows, self.TODAY, since=self.START)
        self.assertEqual(result['step'], pace_adapt.MAX_STEP)
        self.assertLessEqual(result['volume'], pace_adapt.MAX_VOLUME)

    def test_missed_easy_old_and_unjudged_rows_are_ignored(self):
        rows = [row(date(2026, 11, 26), status='missed'),
                row(date(2026, 11, 25), kind='easy'),
                row(date(2026, 11, 1)),
                row(date(2026, 11, 24), flags=['treadmill_speed_missing']),
                row(date(2026, 11, 23))]
        result = pace_adapt.adapt(44.0, rows, self.TODAY)
        self.assertEqual(len(result['sessions']), 1)
        self.assertEqual(result['volume'], 1)

    def test_without_vdot(self):
        self.assertIsNone(pace_adapt.adapt(None, [row(self.TODAY)], self.TODAY))


if __name__ == '__main__':
    unittest.main()


class OverloadTests(unittest.TestCase):
    def test_more_reps_or_longer_reps_within_daniels_cap(self):
        zones = vdot.paces(50)
        base = training_engine.quality_session('vo2', 0, 80, zones, 'half')
        more = training_engine.quality_session('vo2', 0, 80, zones, 'half', overload=1)
        self.assertEqual(more['structure'][1]['reps'], base['structure'][1]['reps'] + 1)
        two = training_engine.quality_session('threshold', 2, 90, zones, 'half', overload=1)
        self.assertIn('2 × 17 min', two['title'])
        # Daniels tak vinner: låg veckovolym ger inte fler drag.
        low = training_engine.quality_session('vo2', 0, 30, zones, 'half', overload=2)
        self.assertEqual(low['structure'][1]['reps'],
                         training_engine.quality_session('vo2', 0, 30, zones, 'half')['structure'][1]['reps'])
