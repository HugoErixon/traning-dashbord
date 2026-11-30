"""Personbästa ur Garmins get_personal_record (/api/personal-records)."""
import os
import unittest

from werkzeug.security import generate_password_hash

os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server as gs  # noqa: E402


class PersonalRecordsTests(unittest.TestCase):
    def test_maps_garmin_running_records(self):
        data = gs.personal_records_from_garmin([
            {'typeId': 3, 'value': 1092.97, 'activityId': 11, 'activityName': 'Trollhättan Running',
             'prStartTimeGmtFormatted': '2026-04-26T09:59:28.0'},
            {'typeId': 1, 'value': 195.37, 'prStartTimeGmtFormatted': '2025-07-04T11:19:27.0'},
            {'typeId': 7, 'value': 21872.63, 'prStartTimeGmtFormatted': '2026-02-28T13:07:42.0'},
            {'typeId': 8, 'value': 50665.3},                    # cykel, ska inte med
            {'typeId': 13, 'value': 143045.0},                  # steg, ska inte med
            {'typeId': 4, 'value': 0},                          # tomt värde, ska inte med
        ])
        self.assertEqual([r['key'] for r in data['records']], ['1k', '5k'])
        five = data['records'][1]
        self.assertEqual(five['seconds'], 1093)
        self.assertEqual(five['paceSec'], 219)
        self.assertEqual(five['date'], '2026-04-26')
        self.assertEqual(five['activityId'], 11)
        self.assertEqual(data['longestRun']['km'], 21.87)

    def test_requires_login(self):
        self.assertEqual(gs.app.test_client().get('/api/personal-records').status_code, 401)

    def test_empty_input(self):
        self.assertEqual(gs.personal_records_from_garmin(None), {'records': [], 'longestRun': None})


if __name__ == '__main__':
    unittest.main()
