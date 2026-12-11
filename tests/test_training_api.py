import os
import unittest
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
import plan_calendar  # noqa: E402
import season_plan  # noqa: E402
import vdot  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


class FakeCursor:
    def __init__(self, log, results):
        self.log, self.results, self.rowcount = log, results, 0

    def execute(self, sql, params=None):
        self.log.append((' '.join(sql.split()), params))
        self.rowcount = 3 if sql.strip().startswith('DELETE') else 1

    def fetchall(self):
        sql = self.log[-1][0]
        for key, rows in self.results.items():
            if key in sql:
                return rows
        return []

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self, log, results):
        self.log, self.results = log, results

    def cursor(self, *args, **kwargs):
        return FakeCursor(self.log, self.results)

    def commit(self):
        self.log.append(('COMMIT', None))


class TrainingApiTests(unittest.TestCase):
    TODAY = date(2026, 11, 28)  # lördag, planvecka 48

    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()
        self.sql = []
        self.results = {}
        zones = vdot.paces(55.2)
        frames = season_plan.build(date(2027, 3, 7), 'half', 54, 18, 48, zones=zones)
        meta = {'params': {'distance': 'half'}, 'raceName': 'Málaga halvmaraton',
                'target': {'distance': 'half', 'raceDate': date(2027, 3, 7), 'seconds': 4920}}
        pace = {'vdot': {'available': True, 'vdot': 55.2, 'source': 'predictor',
                         'sourceLabel': 'Prognos', 'paces': zones,
                         'goal': {'label': 'Halvmaraton 1:22:00', 'vdot': 57.0,
                                  'paces': vdot.paces(57.0)}}}

        @contextmanager
        def fake_db():
            yield FakeConn(self.sql, self.results)

        class FakeNow:
            @staticmethod
            def now(tz=None):
                from datetime import datetime
                return datetime(2026, 11, 28, 9, 0)

        self.patches = [
            patch.object(garmin_server, '_season_weeks', return_value=(frames, meta)),
            patch.object(garmin_server, '_pace_context', return_value=pace),
            patch.object(garmin_server, 'get_cache', return_value=None),
            patch.object(garmin_server, '_threshold_hr', return_value=None),
            patch.object(garmin_server, '_latest_lactate_hr', return_value=170),
            patch.object(garmin_server, '_season_target', return_value=meta['target']),
            patch.object(garmin_server, 'db', fake_db),
            patch.object(garmin_server, 'datetime', FakeNow),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def login(self):
        return self.client.post('/api/login', json={
            'username': 'hugo', 'password': 'test-password'}).get_json()['csrfToken']

    def test_routes_require_login(self):
        for url in ('/api/training-plan/preview', '/api/physiology', '/api/intensity',
                    '/api/training-library'):
            self.assertEqual(self.client.get(url).status_code, 401, url)

    def test_preview_starts_next_week_with_sessions_and_checks(self):
        self.login()
        data = self.client.get('/api/training-plan/preview?weeks=2').get_json()
        self.assertTrue(data['available'])
        self.assertEqual([w['week'] for w in data['weeks']], [49, 50])
        week = data['weeks'][0]
        self.assertTrue(week['sessions'])
        self.assertTrue(week['checks'])
        self.assertEqual(data['lthr'], {'value': 170, 'source': 'garmin'})
        first = week['sessions'][0]
        monday = plan_calendar.plan_monday(49)
        self.assertEqual(first['date'], date.fromordinal(monday.toordinal() + first['dow']).isoformat())

    def test_judged_session_rewrites_the_next_quality_session(self):
        # Ett pass på måltempo: nästa kvalitetspass skrivs om (mer tid i zonen),
        # på den dag det ligger, och bara planmotorns planerade pass.
        held = {'discipline': 'run', 'kind': 'threshold', 'repVerdict': 'on_target', 'flags': []}
        self.results['FROM plan_sessions WHERE user_id=%s AND week BETWEEN'] = [
            (48, 1, 'Tröskel', 'completed', held)]
        today = date(2026, 11, 28)
        preview = garmin_server._training_preview(1, 2, 'current', today)
        week49 = next(w for w in preview['weeks'] if w['week'] == 49)
        quality = [s for s in week49['sessions'] if garmin_server.training_engine.quality_family(s['title'])]
        self.assertTrue(quality)
        first = quality[0]
        self.results["ai_note='Trainyze planmotor'"] = [
            (11, 49, 4, first['title'].split(' ')[0] + ' 1 × 1 min', 'gammal text', 5.0),
            (12, 49, 6, 'Långpass 18 km', 'lugnt', 18.0)]
        changed = garmin_server._progress_upcoming(1, today)
        self.assertEqual(changed, 1)
        update = [q for q in self.sql if q[0].startswith('UPDATE plan_sessions SET title=%s')]
        self.assertEqual(len(update), 1)
        title, detail, km, _, sid, uid = update[0][1]
        self.assertEqual((sid, uid), (11, 1))
        self.assertEqual(title, first['title'])
        self.assertIn(' · Syfte: ', detail)

    def test_preview_current_week_skips_past_days(self):
        self.login()
        data = self.client.get('/api/training-plan/preview?weeks=1&from=current').get_json()
        self.assertEqual(data['weeks'][0]['week'], 48)
        self.assertTrue(all(s['dow'] >= 5 for s in data['weeks'][0]['sessions']))

    def test_preview_rejects_bad_options(self):
        self.login()
        self.assertEqual(self.client.get('/api/training-plan/preview?weeks=9').status_code, 400)
        self.assertEqual(self.client.get('/api/training-plan/preview?from=x').status_code, 400)

    def test_preview_without_season(self):
        self.login()
        with patch.object(garmin_server, '_season_weeks', return_value=(None, None)):
            data = self.client.get('/api/training-plan/preview').get_json()
        self.assertFalse(data['available'])
        self.assertIn('mållopp', data['reason'])

    def test_apply_requires_csrf(self):
        self.login()
        self.assertEqual(self.client.post('/api/training-plan/apply', json={'weeks': 1}).status_code, 403)

    def test_apply_replaces_only_planned_sessions_from_next_week(self):
        token = self.login()
        response = self.client.post('/api/training-plan/apply', json={'weeks': 1},
                                    headers={'X-CSRF-Token': token})
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertEqual(body['weeks'], [49])
        self.assertGreater(body['applied'], 3)
        deletes = [(s, p) for s, p in self.sql if s.startswith('DELETE')]
        self.assertEqual(len(deletes), 1)
        self.assertIn("status='planned'", deletes[0][0])
        self.assertEqual(deletes[0][1][1:], (49, 0))
        inserts = [p for s, p in self.sql if s.startswith('INSERT INTO plan_sessions')]
        self.assertEqual(len(inserts), body['applied'])
        self.assertTrue(all(p[-2] == 'Trainyze planmotor' for p in inserts))
        self.assertTrue(all('Syfte:' in p[6] for p in inserts))

    def test_apply_keeps_completed_session_on_same_day_and_type(self):
        token = self.login()
        preview = self.client.get('/api/training-plan/preview?weeks=1').get_json()
        first = preview['weeks'][0]['sessions'][0]
        self.results["status='completed'"] = [(first['dow'], first['type'])]
        body = self.client.post('/api/training-plan/apply', json={'weeks': 1},
                                headers={'X-CSRF-Token': token}).get_json()
        inserts = [p for s, p in self.sql if s.startswith('INSERT INTO plan_sessions')]
        self.assertFalse(any(p[2] == first['dow'] and p[3] == first['type'] for p in inserts))
        self.assertEqual(body['applied'], len(inserts))

    def test_skeleton_covers_every_week_with_paces_only_now(self):
        self.login()
        data = self.client.get('/api/training-plan/skeleton').get_json()
        self.assertTrue(data['available'])
        weeks = [w['week'] for w in data['weeks']]
        self.assertEqual(weeks[0], 48)
        self.assertEqual(weeks[-1], plan_calendar.plan_week(date(2027, 3, 7)))
        self.assertIn('detail', data['weeks'][0]['sessions'][0])
        later = data['weeks'][1]['sessions'][0]
        self.assertNotIn('detail', later)
        self.assertNotIn('structure', later)
        self.assertIn('title', later)

    def test_preview_with_style_and_saving_it(self):
        token = self.login()
        data = self.client.get('/api/training-plan/preview?weeks=1&style=daily').get_json()
        self.assertEqual(data['style']['selected'], 'daily')
        self.assertGreaterEqual(len(data['profile']['days']), 6)
        self.assertEqual(self.client.get('/api/training-plan/preview?style=x').status_code, 400)
        with patch.object(garmin_server, 'set_cache') as saved:
            body = self.client.put('/api/plan-style', json={'style': 'few'},
                                   headers={'X-CSRF-Token': token}).get_json()
        saved.assert_called_once_with('plan-style:v1', {'style': 'few'}, 1)
        self.assertEqual(body['selected'], 'few')

    def test_preview_adapts_paces_to_recent_sessions(self):
        self.login()
        held = {'discipline': 'run', 'kind': 'threshold', 'repVerdict': 'on_target', 'flags': []}
        self.results['FROM plan_sessions WHERE user_id=%s AND week BETWEEN'] = [
            (48, 1, 'Tröskel', 'completed', held), (47, 3, 'Tröskel', 'completed', held)]
        data = self.client.get('/api/training-plan/preview?weeks=1').get_json()
        self.assertEqual(data['adapt']['base'], 55.2)
        self.assertEqual(data['vdot'], 55.7)
        self.assertEqual(len(data['adapt']['sessions']), 2)

    # ─── Planbyggaren ───────────────────────────────────────────

    BUILDER = {'distance': 'half', 'goalSeconds': 4920, 'raceDate': '2027-03-07', 'raceName': 'Málaga',
               'days': [1, 2, 3, 5, 6], 'longRunDay': 6, 'qualityDays': [1, 3], 'quality': 2, 'kind': 'classic'}

    def test_plan_builder_build_saves_choices_and_replaces_the_future_plan(self):
        token = self.login()
        saved = {}

        def store(key, value, user_id=1):
            saved[key] = value

        with patch.object(garmin_server, 'set_cache', side_effect=store), \
                patch.object(garmin_server, '_season_base', return_value=(54.0, 18.0)), \
                patch.object(garmin_server, '_store_race_prediction'), \
                patch.object(garmin_server, '_plan_setup', side_effect=lambda uid: saved.get('plan-setup:v1')):
            response = self.client.post('/api/plan-builder/build', json=self.BUILDER,
                                        headers={'X-CSRF-Token': token})
        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(saved['race-target:v1'], {'distance': 'half', 'seconds': 4920, 'deadline': '2027-03-07'})
        self.assertEqual(saved['plan-setup:v1']['qualityDays'], [1, 3])
        self.assertEqual(saved['plan-setup:v1']['peakKm'], body['requirements']['suggestedPeakKm'])
        self.assertEqual(saved['season-plan:v1']['peakKm'], saved['plan-setup:v1']['peakKm'])
        self.assertEqual(body['weeks'], [48, 49, 50, 51])
        # Först bort med alla planerade pass från i dag och framåt, sedan in med de nya.
        first_delete = next(s for s, _ in self.sql if s.startswith('DELETE'))
        self.assertIn('week > %s OR (week = %s AND dow >= %s)', first_delete)
        inserts = [p for s, p in self.sql if s.startswith('INSERT INTO plan_sessions')]
        self.assertEqual(len(inserts), body['applied'])
        runs = {(p[1], p[2]) for p in inserts if p[3] != 'lift'}
        self.assertTrue(all(dow in (1, 2, 3, 5, 6) for _, dow in runs))
        quality = {p[2] for p in inserts if p[3] == 'run' and 'Långpass' not in p[5]}
        self.assertTrue(quality <= {1, 3}, quality)

    def test_plan_builder_build_rejects_bad_choices(self):
        token = self.login()
        response = self.client.post('/api/plan-builder/build', json={**self.BUILDER, 'longRunDay': 0},
                                    headers={'X-CSRF-Token': token})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'invalid_plan_setup')
        self.assertFalse(any(s.startswith(('DELETE', 'INSERT')) for s, _ in self.sql))

    def test_plan_builder_delete_removes_future_sessions_and_choices(self):
        token = self.login()
        with patch.object(garmin_server, 'clear_cache') as cleared:
            response = self.client.delete('/api/plan-builder', headers={'X-CSRF-Token': token})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'removed': 3})
        delete, params = next((s, p) for s, p in self.sql if s.startswith('DELETE'))
        self.assertIn("status='planned'", delete)
        self.assertEqual(params, (1, 48, 48, 5))
        cleared.assert_called_once_with('plan-setup:v1', user_id=1)

    def test_plan_builder_view_and_check(self):
        self.login()
        self.results['COUNT(*)'] = [(0,)]
        with patch.object(garmin_server, '_season_base', return_value=(54.0, 18.0)), \
                patch.object(garmin_server, '_race_target',
                             return_value={'distance': 'half', 'seconds': 4920, 'deadline': '2027-03-07'}):
            view = self.client.get('/api/plan-builder').get_json()
            check = self.client.post('/api/plan-builder/check', json={
                'distance': '10k', 'goalSeconds': 2400, 'raceDate': '2027-05-01'},
                headers={'X-CSRF-Token': self.login()}).get_json()
        self.assertFalse(view['hasPlan'])
        self.assertEqual(view['baseKm'], 54)
        self.assertEqual(view['requirements']['recommendedPeakKm'], 70)
        self.assertEqual(check['distance'], '10k')
        self.assertGreater(check['recommendedPeakKm'], 50)

    def test_physiology_has_equivalents_zones_and_goal_gap(self):
        self.login()
        data = self.client.get('/api/physiology').get_json()
        self.assertTrue(data['available'])
        self.assertEqual(data['vdot']['vdot'], 55.2)
        self.assertIn('SUBT', data['zones'])
        self.assertGreater(data['zones']['SUBT']['lowSec'], data['zones']['T']['paceSec'])
        self.assertEqual(data['zones']['T']['hr'], {'low': 162, 'high': 170})
        labels = [e['label'] for e in data['equivalents']]
        self.assertEqual(len(labels), 6)
        goal = data['goal']
        self.assertAlmostEqual(goal['gap'], 1.8, places=1)
        self.assertIn(goal['realistic']['level'], ('realistic', 'ambitious', 'unrealistic'))
        self.assertEqual(goal['realistic']['level'], 'realistic')

    def test_intensity_sums_heart_rate_zones(self):
        self.login()
        self.results['FROM activities'] = [
            {'date': '2026-11-24', 'type': 'running', 'raw': {
                'activityType': {'typeKey': 'running'}, 'distance': 10000, 'duration': 3000,
                'hrTimeInZone_1': 600, 'hrTimeInZone_2': 1200, 'hrTimeInZone_3': 600,
                'hrTimeInZone_4': 480, 'hrTimeInZone_5': 120, 'activityTrainingLoad': 120}},
        ]
        data = self.client.get('/api/intensity?weeks=4').get_json()
        self.assertEqual(len(data['weeks']), 4)
        week = data['weeks'][-1]
        self.assertEqual(round(week['lowMin']), 40)
        self.assertEqual(round(week['thresholdMin']), 8)
        self.assertEqual(round(week['highMin']), 2)
        self.assertAlmostEqual(week['lowShare'], 0.8, places=2)
        self.assertIn('summary', data['load'])
        self.assertTrue(data['assumptions'])

    def test_training_library_has_groups_and_research(self):
        self.login()
        data = self.client.get('/api/training-library').get_json()
        self.assertTrue(data['available'])
        self.assertEqual(len(data['groups']), 7)
        self.assertTrue(all(g['sessions'] for g in data['groups']))
        self.assertTrue(data['research'])


if __name__ == '__main__':
    unittest.main()
