import os
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 30, 9, 0, tzinfo=tz)


class DeleteEndpointTests(unittest.TestCase):
    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        self.client = garmin_server.app.test_client()
        login = self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})
        self.csrf = login.get_json()['csrfToken']
        self.conn = mock.MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.rowcount = 1
        self.cur.fetchall.return_value = []
        for p in (mock.patch.object(garmin_server, 'db', return_value=self.conn),
                  mock.patch.object(garmin_server, 'clear_cache'),
                  mock.patch.object(garmin_server, 'datetime', FixedDatetime)):
            p.start()
            self.addCleanup(p.stop)

    def delete(self, url):
        return self.client.delete(url, headers={'X-CSRF-Token': self.csrf})

    def sql(self, start):
        return [c.args for c in self.cur.execute.call_args_list if c.args[0].lstrip().startswith(start)]

    def test_plan_session_is_deleted_for_the_owner_only(self):
        response = self.delete('/api/plan/7')
        self.assertEqual(response.status_code, 200, response.get_json())
        (query, params), = self.sql('DELETE FROM plan_sessions')
        self.assertIn('user_id=%s', query)
        self.assertEqual(params, (7, 1))
        self.conn.commit.assert_called_once()

    def test_unknown_plan_session_is_404(self):
        self.cur.rowcount = 0
        response = self.delete('/api/plan/7')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()['code'], 'session_not_found')
        self.conn.commit.assert_not_called()

    def test_delete_needs_csrf(self):
        response = self.client.delete('/api/plan/7')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.sql('DELETE'), [])

    def test_activity_is_remembered_removed_and_its_plan_sessions_reopened(self):
        # Pass 11 låg i går (missat nu), pass 12 i dag (planerat igen).
        self.cur.fetchall.return_value = [(11, 49, 6), (12, 49, 0)]
        with mock.patch.object(garmin_server.plan_calendar, 'session_date',
                               side_effect=lambda w, d: FixedDatetime(2026, 11, 29 if d == 6 else 30).date()):
            response = self.delete('/api/activities/555')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.sql('INSERT INTO deleted_activities')[0][1][:2], (1, 555))
        self.assertEqual(self.sql('DELETE FROM activities')[0][1], (555, 1))
        self.assertEqual(self.sql('DELETE FROM session_verdicts')[0][1], (555, 1))
        updates = self.sql('UPDATE plan_sessions')
        self.assertEqual([(u[1][0], u[1][2]) for u in updates], [('missed', 11), ('planned', 12)])
        self.conn.commit.assert_called_once()

    def test_sync_skips_deleted_activities(self):
        acts = [{'activityId': 555}, {'activityId': 556}]
        with mock.patch.object(garmin_server, '_deleted_activity_ids', return_value={555}):
            self.assertEqual(garmin_server._without_deleted(acts, 1), [{'activityId': 556}])

    def test_unreadable_deleted_list_shows_everything(self):
        acts = [{'activityId': 555}]
        with mock.patch.object(garmin_server, '_deleted_activity_ids', side_effect=RuntimeError('db')):
            self.assertEqual(garmin_server._without_deleted(acts, 1), acts)

    def test_ingest_never_saves_a_deleted_activity(self):
        with mock.patch.object(garmin_server, '_deleted_activity_ids', return_value={555}), \
             mock.patch.object(garmin_server, '_unseen_activity_ids', return_value=set()), \
             mock.patch.object(garmin_server, 'save_activities') as save:
            garmin_server.ingest_activities([{'activityId': 555}, {'activityId': 556}], 1)
        save.assert_called_once_with([{'activityId': 556}], 1)


if __name__ == '__main__':
    unittest.main()
