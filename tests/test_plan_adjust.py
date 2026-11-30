import unittest
from datetime import date

import plan_adjust

# Måndag i planvecka 49; flyttarna görs i vecka 50 och 51.
TODAY = date(2026, 11, 30)


def week(w, first_id):
    rows = [
        (1, 'run', 12, 'Sub-tröskel 10 × 1000 m'),
        (1, 'lift', 0, 'Styrka efter löpningen'),
        (2, 'easy', 8, '8 km lugnt'),
        (3, 'run', 11, 'Långa tröskeldrag 4 × 8 min'),
        (3, 'lift', 0, 'Styrka efter löpningen'),
        (4, 'easy', 6, '6 km återhämtning'),
        (5, 'easy', 8, '8 km lugnt + stegringar'),
        (6, 'easy', 18, 'Långpass 18 km'),
    ]
    return [{'id': first_id + i, 'week': w, 'dow': dow, 'type': t, 'km': km, 'title': title,
             'status': 'planned'} for i, (dow, t, km, title) in enumerate(rows)]


def by_id(result):
    return {c['id']: c for c in result['changes']}


class MoveTests(unittest.TestCase):
    def setUp(self):
        self.plan = week(50, 1) + week(51, 101)

    def move(self, sid, to_week, to_dow, plan=None):
        return plan_adjust.move(plan or self.plan, sid, to_week, to_dow, TODAY)

    def test_move_to_empty_day_changes_nothing_else(self):
        result = self.move(3, 50, 0)  # lugnt onsdag → måndag
        self.assertEqual(len(result['changes']), 1)
        self.assertTrue(result['changes'][0]['primary'])
        self.assertIn('Inget annat', result['summary'])

    def test_quality_swaps_and_neighbour_gets_air(self):
        result = self.move(1, 50, 2)  # tisdagens kvalitet → onsdag
        changes = by_id(result)
        self.assertEqual((changes[1]['toDow'], changes[1]['primary']), (2, True))
        self.assertEqual(changes[3]['toDow'], 1)          # onsdagens lugna byter plats
        self.assertEqual(changes[2]['toDow'], 2)          # styrkan följer kvalitetspasset
        self.assertEqual(changes[4]['toDow'], 4)          # torsdagens kvalitet flyttas till fredag
        self.assertEqual(changes[6]['toDow'], 3)          # fredagens lugna tar torsdagen
        self.assertEqual(changes[5]['toDow'], 4)          # och torsdagens styrka följer med
        self.assertEqual(result['warnings'], [])

    def test_displaced_quality_finds_its_own_space(self):
        result = self.move(3, 50, 1)  # onsdagens lugna → tisdag, där kvaliteten ligger
        changes = by_id(result)
        self.assertEqual(changes[3]['toDow'], 1)
        # Kvaliteten hamnade först på onsdag, dagen före torsdagens tröskel,
        # och flyttar då själv till måndag. Styrkan följer med.
        self.assertEqual(changes[1]['toDow'], 0)
        self.assertEqual(changes[2]['toDow'], 0)
        self.assertNotIn(4, changes)
        self.assertEqual(result['warnings'], [])

    def test_input_is_not_modified(self):
        before = [dict(s) for s in self.plan]
        self.move(1, 50, 2)
        self.assertEqual(self.plan, before)

    def test_unavoidable_crowding_is_a_warning(self):
        # Långpasset till lördag: söndag blir tom, men tröskeln på torsdag
        # har bara två dagars luft kvar, så inget behöver flyttas.
        result = self.move(8, 50, 5)
        self.assertEqual(by_id(result)[8]['toDow'], 5)
        self.assertEqual(by_id(result)[7]['toDow'], 6)
        # Långpasset till fredag: torsdagens kvalitet har ingen lucka kvar
        # mellan tisdag och fredag, och det blir en varning.
        crowded = self.move(8, 50, 4)
        self.assertTrue(crowded['warnings'] or by_id(crowded).get(4))

    def test_next_week_grows_at_most_ten_percent(self):
        result = self.move(4, 51, 0)  # 11 km kvalitet till måndag veckan efter
        planned = plan_adjust.week_km(self.plan, 51)
        after = {s['id']: dict(s) for s in self.plan}
        for c in result['changes']:
            after[c['id']].update(week=c['toWeek'], dow=c['toDow'], km=c['toKm'])
        self.assertLessEqual(plan_adjust.week_km(after.values(), 51), planned * 1.10 + 0.5)
        shortened = [c for c in result['changes'] if c['toKm'] < c['fromKm']]
        self.assertTrue(shortened)
        self.assertTrue(all(c['toKm'] >= plan_adjust.MIN_EASY_KM for c in shortened))
        self.assertTrue(all(c['type'] == 'easy' and 'Långpass' not in c['title'] for c in shortened))

    def test_lift_only_collides_with_lift(self):
        result = self.move(2, 50, 3)  # styrka tisdag → torsdag, där det redan finns styrka
        changes = by_id(result)
        self.assertEqual(changes[2]['toDow'], 3)
        self.assertEqual(changes[5]['toDow'], 1)
        self.assertNotIn(4, changes)

    def test_errors(self):
        done = [dict(s) for s in self.plan]
        done[2]['status'] = 'completed'  # onsdagens lugna är genomfört
        cases = [
            (lambda: self.move(1, 50, 2, done), 'genomfört'),
            (lambda: self.move(1, 48, 2), 'redan har varit'),
            (lambda: self.move(1, 50, 1), 'redan den dagen'),
            (lambda: self.move(999, 50, 2), 'finns inte'),
            (lambda: self.move(1, 49 + plan_adjust.HORIZON_WEEKS + 1, 2), 'veckor framåt'),
        ]
        done_move = [dict(s) for s in self.plan]
        done_move[0]['status'] = 'completed'
        cases.append((lambda: self.move(1, 50, 2, done_move), 'Bara planerade'))
        for call, text in cases:
            with self.subTest(text=text):
                with self.assertRaises(plan_adjust.MoveError) as ctx:
                    call()
                self.assertIn(text, str(ctx.exception))

    def test_long_run_counts_as_hard(self):
        self.assertTrue(plan_adjust.is_hard({'type': 'easy', 'title': 'Långpass 18 km'}))
        self.assertFalse(plan_adjust.is_hard({'type': 'easy', 'title': '8 km lugnt'}))


if __name__ == '__main__':
    unittest.main()
