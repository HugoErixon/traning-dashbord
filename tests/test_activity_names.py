import unittest

import activity_names


class CleanNameTests(unittest.TestCase):
    def test_trims_and_collapses_whitespace(self):
        self.assertEqual(activity_names.clean_name('  Tröskel   4 x 2 km\n'), 'Tröskel 4 x 2 km')

    def test_empty_means_back_to_garmin(self):
        self.assertIsNone(activity_names.clean_name('   '))
        self.assertIsNone(activity_names.clean_name(None))

    def test_rejects_too_long_and_non_text(self):
        with self.assertRaises(ValueError):
            activity_names.clean_name('x' * (activity_names.MAX_LENGTH + 1))
        with self.assertRaises(ValueError):
            activity_names.clean_name(42)

    def test_control_characters_become_spaces(self):
        self.assertEqual(activity_names.clean_name('Lugnt\x00pass\x7f'), 'Lugnt pass')


class ApplyTests(unittest.TestCase):
    def test_overrides_name_and_keeps_garmins(self):
        raw = {'activityId': 7, 'activityName': 'Stenungsund Running'}
        out = activity_names.apply(raw, {'7': 'Backintervaller'})
        self.assertEqual(out['activityName'], 'Backintervaller')
        self.assertEqual(out['originalName'], 'Stenungsund Running')
        self.assertTrue(out['customName'])
        self.assertEqual(raw['activityName'], 'Stenungsund Running')

    def test_untouched_without_a_name(self):
        raw = {'activityId': 8, 'activityName': 'Gothenburg Running'}
        self.assertIs(activity_names.apply(raw, {'7': 'Annat'}), raw)
        self.assertEqual(activity_names.apply_all([raw], {}), [raw])

    def test_detail_payload_uses_id_and_name(self):
        out = activity_names.apply({'id': 7, 'name': 'Running'}, {'7': 'Långpass'}, key='name')
        self.assertEqual(out['name'], 'Långpass')

    def test_with_name_sets_and_removes(self):
        names = activity_names.with_name({}, 7, 'Lugnt')
        self.assertEqual(names, {'7': 'Lugnt'})
        self.assertEqual(activity_names.with_name(names, 7, None), {})


if __name__ == '__main__':
    unittest.main()
