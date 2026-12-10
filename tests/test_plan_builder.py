import unittest
from datetime import date

import plan_builder
import season_plan
import training_engine
import vdot


TODAY = date(2026, 12, 7)


def setup(**overrides):
    data = {'distance': 'half', 'goalSeconds': 4920, 'raceDate': '2027-03-07', 'raceName': 'Málaga',
            'days': [1, 2, 3, 5, 6], 'longRunDay': 6, 'qualityDays': [1, 3], 'quality': 2,
            'kind': 'classic', 'peakKm': None}
    data.update(overrides)
    return data


class RequirementsTests(unittest.TestCase):
    def test_half_marathon_in_1_22_needs_about_70_km(self):
        goal = vdot.goal_vdot(season_plan.RACE_KM['half'], 4920)
        self.assertAlmostEqual(plan_builder.recommended_peak('half', goal), 70, delta=3)

    def test_peak_grows_with_distance_and_level(self):
        self.assertLess(plan_builder.recommended_peak('5k', 50), plan_builder.recommended_peak('marathon', 50))
        self.assertLess(plan_builder.recommended_peak('half', 40), plan_builder.recommended_peak('half', 55))

    def test_reachable_peak_respects_ten_percent_and_recovery_weeks(self):
        # Fyra veckor: tre ökningar (10 %) och en avlastningsvecka.
        self.assertEqual(plan_builder.reachable_peak(40, 4), round(40 * 1.1 ** 3))
        self.assertEqual(plan_builder.reachable_peak(40, 0), 40)
        # Taket är bas × 1,6, samma som säsongsplanen.
        self.assertEqual(plan_builder.reachable_peak(40, 40), 64)

    def test_low_volume_limits_the_peak(self):
        r = plan_builder.requirements('half', 4920, date(2027, 3, 7), TODAY, 32, 42.6)
        self.assertTrue(r['volumeLimited'])
        self.assertEqual(r['suggestedPeakKm'], r['reachablePeakKm'])
        self.assertLess(r['reachablePeakKm'], r['recommendedPeakKm'])
        self.assertEqual(r['verdict'], 'hard')
        self.assertLess(r['realisticSeconds'], r['currentSeconds'])

    def test_goal_already_within_fitness(self):
        r = plan_builder.requirements('10k', 2700, date(2027, 4, 1), TODAY, 50, 52)
        self.assertEqual(r['verdict'], 'reached')
        self.assertLessEqual(r['currentSeconds'], 2700)

    def test_short_time_is_flagged(self):
        r = plan_builder.requirements('marathon', 11400, date(2027, 1, 20), TODAY, 60, 52)
        self.assertTrue(r['shortTime'])

    def test_beginners_get_one_quality_session(self):
        r = plan_builder.requirements('5k', 1800, date(2027, 4, 1), TODAY, 15, 35, 'new')
        self.assertEqual(r['quality'], 1)


class NormalizeTests(unittest.TestCase):
    def test_valid_setup(self):
        s = plan_builder.normalize(setup(peakKm='64,5'), TODAY)
        self.assertEqual(s['days'], [1, 2, 3, 5, 6])
        self.assertEqual(s['peakKm'], 64)
        self.assertEqual(s['raceName'], 'Málaga')

    def test_rejects_bad_choices(self):
        bad = [
            setup(distance='ultra'),
            setup(goalSeconds=100),
            setup(raceDate='2026-12-14'),       # för nära
            setup(raceDate='2029-01-01'),       # för långt bort
            setup(days=[6]),                    # en dag
            setup(longRunDay=0),                # inte en löpdag
            setup(qualityDays=[6]),             # långpassdagen
            setup(qualityDays=[0]),             # inte en löpdag
            setup(quality=5),
            setup(kind='hiit'),
            setup(peakKm=500),
            setup(raceName='x' * 41),
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                plan_builder.normalize(data, TODAY)


class EngineTests(unittest.TestCase):
    def frame(self, km=55, phase='base'):
        frames = season_plan.build(date(2027, 3, 7), 'half', km, 16, 50, zones=vdot.paces(54))
        return next(f for f in frames if f['phase'] == phase and not f['recovery'])

    def test_quality_lands_on_chosen_days(self):
        s = plan_builder.normalize(setup(qualityDays=[2, 5], days=[0, 2, 3, 5, 6]), TODAY)
        frame = self.frame()
        week = training_engine.build_week(frame, vdot.paces(54), plan_builder.profile_for(s, {}), 'half',
                                          **plan_builder.engine_options(s, frame))
        quality = {x['dow'] for x in week['sessions'] if x['type'] == 'run' and not x['kind'].startswith('long')}
        self.assertTrue(quality)
        self.assertLessEqual(quality, {2, 5})
        runs = {x['dow'] for x in week['sessions'] if x['type'] != 'lift'}
        self.assertLessEqual(runs, {0, 2, 3, 5, 6})

    def test_low_volume_caps_quality_count(self):
        s = plan_builder.normalize(setup(quality=3), TODAY)
        self.assertEqual(plan_builder.engine_options(s, {'targetKm': 20, 'phase': 'base'})['quality'], 1)
        self.assertEqual(plan_builder.engine_options(s, {'targetKm': 60, 'phase': 'base'})['quality'], 3)

    def test_norwegian_threshold_uses_sub_threshold_kinds(self):
        s = plan_builder.normalize(setup(kind='threshold'), TODAY)
        kinds = plan_builder.engine_options(s, {'targetKm': 60, 'phase': 'base'})['kinds']
        self.assertTrue(all(k.startswith('subt') for k in kinds))

    def week_for(self, days, km):
        s = plan_builder.normalize(setup(days=days, qualityDays=[1, 3]), TODAY)
        frame = {**self.frame(), 'targetKm': km}
        week = training_engine.build_week(frame, vdot.paces(54), plan_builder.profile_for(s, {}), 'half',
                                          **plan_builder.engine_options(s, frame))
        return week, {x['dow'] for x in week['sessions'] if x['type'] != 'lift'}

    def test_all_days_available_does_not_fill_every_day(self):
        week, runs = self.week_for([0, 1, 2, 3, 4, 5, 6], 40)
        self.assertEqual(len(runs), 5)
        self.assertIn(6, runs)
        self.assertLessEqual({1, 3}, runs)
        # Ingen lucka direkt i följd: vilodagarna sprids ut.
        self.assertLessEqual(training_engine._longest_streak(runs), 3)

    def test_high_volume_uses_all_days(self):
        _, runs = self.week_for([0, 1, 2, 3, 4, 5, 6], 75)
        self.assertEqual(len(runs), 7)

    def test_run_days_follow_volume(self):
        self.assertEqual(plan_builder.run_days_for(18), 3)
        self.assertEqual(plan_builder.run_days_for(18, quality=2), 4)
        self.assertEqual(plan_builder.run_days_for(60), 6)
        self.assertEqual(plan_builder.run_days_for(90), 7)

    def test_fewer_chosen_days_than_needed_keeps_the_choice(self):
        _, runs = self.week_for([1, 3, 5, 6], 60)
        self.assertEqual(runs, {1, 3, 5, 6})


if __name__ == '__main__':
    unittest.main()
