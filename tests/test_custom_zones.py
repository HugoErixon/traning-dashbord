"""Egna fart- och pulszoner i profilen styr planmotorns tempon och puls."""
import unittest

import runner_profile
import training_engine

VDOT_PACES = {
    'E': {'key': 'E', 'lowSec': 270, 'highSec': 311, 'paceSec': 290, 'pace': '4:50', 'text': '4:30–5:11/km'},
    'T': {'key': 'T', 'lowSec': 231, 'highSec': 239, 'paceSec': 235, 'pace': '3:55', 'text': '3:51–3:59/km'},
    'I': {'key': 'I', 'lowSec': 211, 'highSec': 221, 'paceSec': 216, 'pace': '3:36', 'text': '3:31–3:41/km', 'per400Sec': 86},
}
HR = [{'min': 100, 'max': 140}, {'min': 141, 'max': 152}, {'min': 153, 'max': 164},
      {'min': 165, 'max': 176}, {'min': 177, 'max': 195}]


class CustomZoneTests(unittest.TestCase):
    def profile(self, **data):
        return runner_profile.normalize(data)

    def test_own_threshold_replaces_vdot_and_keeps_the_rest(self):
        paces, source = runner_profile.apply_pace_zones(
            VDOT_PACES, self.profile(paceZones={'threshold': {'fast': '3:50', 'slow': '4:00'}}))
        self.assertEqual(source, 'manual')
        self.assertEqual((paces['T']['lowSec'], paces['T']['highSec'], paces['T']['paceSec']), (230, 240, 235))
        self.assertEqual(paces['T']['text'], '3:50–4:00/km')
        self.assertEqual(paces['E'], VDOT_PACES['E'])
        self.assertNotIn('source', VDOT_PACES['T'])  # originalet ändras inte

    def test_interval_updates_400m_split(self):
        paces, _ = runner_profile.apply_pace_zones(
            VDOT_PACES, self.profile(paceZones={'interval': {'fast': '3:20', 'slow': '3:30'}}))
        self.assertEqual(paces['I']['per400Sec'], round(205 * 0.4))

    def test_no_custom_zones_means_vdot(self):
        paces, source = runner_profile.apply_pace_zones(VDOT_PACES, self.profile())
        self.assertEqual(source, 'vdot')
        self.assertEqual(paces, VDOT_PACES)

    def test_new_pace_keys_are_accepted(self):
        profile = self.profile(paceZones={'half': {'fast': '3:55', 'slow': '4:02'},
                                          'repetition': {'fast': '3:15', 'slow': '3:25'}})
        self.assertEqual(set(profile['paceZones']), {'half', 'repetition'})

    def test_hr_map_from_five_zones(self):
        hr = runner_profile.hr_map(self.profile(hrZones=HR))
        self.assertEqual(hr['E'], (None, 152))
        self.assertEqual(hr['M'], (153, 164))
        self.assertEqual(hr['T'], (165, 176))
        self.assertEqual(hr['I'], (177, 195))
        self.assertIsNone(runner_profile.hr_map(self.profile()))

    def test_engine_uses_own_hr_zones(self):
        hr = runner_profile.hr_map(self.profile(hrZones=HR))
        self.assertEqual(training_engine.hr_text('E', hr), 'puls under 152')
        self.assertEqual(training_engine.hr_text('T', hr), 'puls 165–176')
        self.assertEqual(training_engine.hr_text('R', hr), '')
        self.assertEqual(training_engine.hr_zones(hr)['zones']['T'], {'low': 165, 'high': 176})
        # Tröskelpuls som tal fungerar som förut.
        self.assertEqual(training_engine.hr_text('T', 180), 'puls 171–180')


if __name__ == '__main__':
    unittest.main()
