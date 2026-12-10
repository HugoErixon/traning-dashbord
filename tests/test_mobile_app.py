import json
import os
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from werkzeug.security import generate_password_hash


os.environ['APP_TESTING'] = '1'
os.environ['SESSION_SECRET'] = 'test-session-secret-with-at-least-32-characters'
os.environ['SESSION_COOKIE_SECURE'] = 'false'
os.environ['USERS'] = f'hugo:{generate_password_hash("test-password")}'
os.environ['DATABASE_URL'] = 'postgresql://unused-in-tests@127.0.0.1:1/unused-in-tests'

import garmin_server  # noqa: E402
from security import parse_users  # noqa: E402
from user_store import MemoryUserStore  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]


class MobileAppTests(unittest.TestCase):
    """Mobilappen (PWA) under /app/ är en egen frontend mot samma API."""

    def setUp(self):
        garmin_server.app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
        garmin_server.LOGIN_LIMITER.clear()
        garmin_server.USER_STORE = MemoryUserStore(parse_users(os.environ['USERS']))
        garmin_server.refresh_users()
        self.client = garmin_server.app.test_client()

    def test_app_page_is_served_without_login(self):
        # Appen visar själv inloggningen; skyddet ligger i API:t.
        res = self.client.get('/app/')
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertEqual(res.headers['Content-Language'], 'en')
        self.assertIn('<html lang="en">', html)
        self.assertIn('>Running</span>', html)
        self.assertIn('href="/app/manifest.json"', html)
        self.assertNotIn('__ASSETV__', html)
        versions = re.findall(r'(?:app\.js|styles\.css|ambient-fibers\.js)\?v=([0-9a-f]{12})', html)
        self.assertEqual(len(versions), 3)
        self.assertEqual(set(versions), {garmin_server.ASSET_VERSION})

    def test_app_without_slash_redirects(self):
        res = self.client.get('/app')
        self.assertIn(res.status_code, (301, 308))
        self.assertTrue(res.headers['Location'].endswith('/app/'))

    def test_training_status_requires_login(self):
        self.assertEqual(self.client.get('/api/training-status').status_code, 401)

    def test_food_log_preview_is_only_enabled_by_the_local_dev_server(self):
        page = self.client.get('/app/').get_data(as_text=True)
        self.assertIn('id="nutrition-log" hidden', page)
        self.assertNotIn('name="trainyze-nutrition-preview"', page)
        self.assertEqual(self.client.get('/__dev/nutrition/product?code=3017620422003').status_code, 404)

    def test_historical_breathing_uses_selected_day_and_authenticated_user(self):
        today = datetime.now(garmin_server.LOCAL_TZ).date()
        yesterday = (today - timedelta(days=1)).isoformat()
        path = f'/api/health/day/{yesterday}/breath'
        self.assertEqual(self.client.get(path).status_code, 401)
        self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})

        garmin = mock.Mock()
        garmin.get_respiration_data.return_value = {'avgSleepRespirationValue': 14.2}
        garmin.get_spo2_data.return_value = {'averageSpO2': 97, 'lowestSpO2': 92}
        with (mock.patch.object(garmin_server, '_garmin_connected', return_value=True),
              mock.patch.object(garmin_server, 'get_garmin', return_value=garmin) as get_garmin,
              mock.patch.object(garmin_server, 'get_cache', return_value=None) as get_cache,
              mock.patch.object(garmin_server, 'set_cache') as set_cache):
            self.assertEqual(self.client.get(f'/api/health/day/{today}/breath').status_code, 400)
            self.assertEqual(self.client.get(f'/api/health/day/{yesterday}/unknown').status_code, 400)
            result = self.client.get(path)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json, {
            'respiration': {'avg': None, 'sleepAvg': 14}, 'spo2': {'avg': 97, 'min': 92},
        })
        garmin.get_respiration_data.assert_called_once_with(yesterday)
        garmin.get_spo2_data.assert_called_once_with(yesterday)
        get_garmin.assert_called_once_with('hugo')
        get_cache.assert_called_once_with(f'health-day:v1:breath:{yesterday}', 1)
        set_cache.assert_called_once_with(f'health-day:v1:breath:{yesterday}', result.json, 1)

    def test_historical_sleep_scores_saved_data_and_shows_only_the_selected_timeline(self):
        day = datetime.now(garmin_server.LOCAL_TZ).date() - timedelta(days=1)
        iso = day.isoformat()
        path = f'/api/health/day/{iso}/night'
        self.client.post('/api/login', json={'username': 'hugo', 'password': 'test-password'})

        stage = {'activityLevel': 1, 'startGMT': '2026-11-30T00:00:00', 'endGMT': '2026-11-30T01:00:00'}
        garmin = mock.Mock()
        cursor = mock.MagicMock()
        cursor.fetchall.return_value = [{
            'date': iso, 'sleep_hours': 7, 'deep_pct': 20, 'rem_pct': 25,
            'sleep_start': '2026-11-29 23:00', 'hrv_avg': 65, 'resting_hr': 45,
        }]
        database = mock.MagicMock()
        database.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = cursor

        with (mock.patch.object(garmin_server, '_garmin_connected', return_value=True),
              mock.patch.object(garmin_server, 'get_garmin', return_value=garmin),
              mock.patch.object(garmin_server, 'get_cache', return_value=None),
              mock.patch.object(garmin_server, 'set_cache'),
              mock.patch.object(garmin_server, 'db', database)):
            for day_from_garmin, timeline in ((iso, [stage]), ((day - timedelta(days=1)).isoformat(), [])):
                with self.subTest(day_from_garmin=day_from_garmin):
                    garmin.get_sleep_data.return_value = {
                        'dailySleepDTO': {'calendarDate': day_from_garmin, 'sleepTimeSeconds': 25200},
                        'sleepLevels': [stage],
                    }
                    result = self.client.get(path)
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json['sleep']['sourceDate'], iso)
                    self.assertEqual(result.json['sleep']['score'], 87)
                    self.assertEqual(result.json['sleep'].get('levels', []), timeline)

        self.assertEqual(cursor.execute.call_args.args[1], (1, (day - timedelta(days=32)).isoformat(), iso))

    def test_swedish_preference_renders_swedish_app_and_manifest(self):
        self.client.set_cookie('trainyze_app_language', 'sv', path='/app')
        page = self.client.get('/app/')
        self.assertEqual(page.headers['Content-Language'], 'sv')
        self.assertIn('Cookie', page.headers['Vary'])
        self.assertIn('<html lang="sv">', page.get_data(as_text=True))
        self.assertIn('>Löpning</span>', page.get_data(as_text=True))
        self.assertIn('>Språk</h2>', page.get_data(as_text=True))
        self.assertEqual(json.loads(self.client.get('/app/manifest.json').data)['lang'], 'sv')

    def test_invalid_language_cookie_falls_back_to_english(self):
        self.client.set_cookie('trainyze_app_language', 'de', path='/app')
        self.assertEqual(self.client.get('/app/').headers['Content-Language'], 'en')

    def test_mobile_api_errors_use_requested_language(self):
        for language, message in (('en', 'Please log in again.'), ('sv', 'Du behöver logga in igen.')):
            with self.subTest(language=language):
                res = self.client.get('/api/training-status', headers={'X-Trainyze-Language': language})
                self.assertEqual(res.status_code, 401)
                self.assertEqual(res.headers['Content-Language'], language)
                self.assertEqual(res.json['code'], 'authentication_required')
                self.assertEqual(res.json['error'], message)

    def test_localized_generated_plan_keeps_original_fields_and_athlete_text(self):
        from app_language import translate_api

        generated = {'title': 'Långpass', 'detail': 'Vila', 'ai_note': 'Trainyze planmotor'}
        custom = {'title': 'Långpass', 'detail': 'Vila', 'ai_note': ''}
        payload = {'sessions': [generated, custom]}
        localized = translate_api(payload, '/api/plan', 200)
        self.assertEqual(localized['sessions'][0], {
            **generated, 'displayTitle': 'Long run', 'displayDetail': 'Rest',
        })
        self.assertEqual(localized['sessions'][1], custom)
        self.assertNotIn('displayTitle', generated)

    def test_app_assets_are_served(self):
        for path in ('/app/app.js', '/app/styles.css', '/app/ambient-fibers.js', '/app/manifest.json',
                     '/app/language.js', '/app/locale-catalog.js',
                     '/app/runner-profile.js', '/app/runner-profile.css',
                     '/app/halsa.js', '/app/halsa.css', '/app/nutrition.js', '/app/nutrition.css', '/app/lopning.js', '/app/lopning.css', '/app/plan-rum.js', '/app/plan-rum.css', '/app/planbyggare.js', '/app/planbyggare.css', '/app/skal.js', '/app/skal.css', '/app/kalender.js', '/app/kalender.css', '/app/planflytt.js', '/app/planflytt.css', '/app/tabort.js', '/app/tabort.css', '/app/snabbdata.js', '/app/varv.js', '/app/varv.css', '/app/halsa-rum.js', '/app/halsa-rum.css', '/app/chatt.js', '/app/chatt.css', '/app/styrka.js', '/app/styrka.css', '/app/installningar.js', '/app/installningar.css', '/app/min-sida.js', '/app/min-sida.css', '/app/profil.js', '/app/profil.css', '/app/passnamn.js', '/app/passnamn.css', '/app/nytt-pass.js', '/app/nytt-pass.css',
                     '/app/training-status.js', '/app/training-status.css',
                     '/app/kropp.js', '/app/kropp.css', '/app/morgon.js', '/app/morgon.css', '/app/morgon-besked.js', '/app/morgon-besked.css', '/app/intro.css',
                     '/app/start.js', '/app/start.css', '/app/start-endurance.js', '/app/start-endurance.css',
                     '/app/start-detalj.js', '/app/start-detalj.css', '/app/prognos.js', '/app/prognos.css',
                     '/app/integrations.js', '/app/integrations.css',
                     '/app/icons/icon-192.png', '/app/icons/apple-touch-icon.png',
                     '/app/sw.js'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_manifest_scopes_the_pwa_to_app(self):
        manifest = json.loads((ROOT / 'public' / 'app' / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['start_url'], '/app/')
        self.assertEqual(manifest['scope'], '/app/')
        self.assertEqual(manifest['display'], 'standalone')

    def test_app_page_keeps_the_strict_security_headers(self):
        res = self.client.get('/app/')
        self.assertEqual(res.headers.get('X-Frame-Options'), 'DENY')
        self.assertIn("script-src 'self'", res.headers.get('Content-Security-Policy', ''))

    def test_app_assets_resolve_inside_app(self):
        # Kopian av webbsidan använder relativa sökvägar; de ska peka på filer i
        # public/app/, annars laddar appen tyst webbsidans versioner.
        html = (ROOT / 'public' / 'app' / 'index.html').read_text(encoding='utf-8')
        for ref in re.findall(r'(?:src|href)="(?!https?://|/|#|data:)([^"?]+)', html):
            with self.subTest(ref=ref):
                self.assertTrue((ROOT / 'public' / 'app' / ref).is_file(), f'{ref} saknas i public/app/')

    def test_app_assets_change_the_asset_version(self):
        before = garmin_server._asset_version()
        real_read = Path.read_bytes

        def changed(self_path):
            data = real_read(self_path)
            return data + b'\n/* nytt */' if self_path.parent.name == 'app' and self_path.name == 'styles.css' else data

        with mock.patch.object(Path, 'read_bytes', changed):
            after = garmin_server._asset_version()
        self.assertNotEqual(before, after, 'versionen ändras inte när appens css ändras')


    def test_body_tab_assets_are_versioned_and_load_after_app_js(self):
        html = self.client.get('/app/').get_data(as_text=True)
        for name in ('kropp.js', 'kropp.css'):
            with self.subTest(name=name):
                self.assertIn(f'{name}?v={garmin_server.ASSET_VERSION}', html)
        self.assertLess(html.index('app.js?v='), html.index('kropp.js?v='))

    def test_body_tab_pages_share_one_subnav(self):
        # Befintliga hälsovyer delar undermeny även när de öppnas via genvägar.
        html = (ROOT / 'public' / 'app' / 'index.html').read_text(encoding='utf-8')
        app_js = (ROOT / 'public' / 'app' / 'app.js').read_text(encoding='utf-8')
        pages = ('health', 'sleep', 'niggles', 'habits')
        for page in pages:
            with self.subTest(page=page):
                start = html.index(f'id="page-{page}"')
                subnav = html[html.index('<div class="subnav"', start):]
                subnav = subnav[:subnav.index('</div>')]
                self.assertEqual(re.findall(r'data-page="(\w+)"', subnav), list(pages))
                self.assertIn(f"{page}: 'health-tab'", app_js)
        self.assertNotIn('id="page-journal"', html)


    def test_app_has_its_own_service_worker_scoped_to_app(self):
        # Notiser ska öppna hemskärmsappen, inte webbsidan i Safari.
        res = self.client.get('/app/sw.js')
        self.assertEqual(res.status_code, 200)
        self.assertIn('javascript', res.headers['Content-Type'])
        self.assertEqual(res.headers.get('Cache-Control'), 'no-cache')
        app_js = (ROOT / 'public' / 'app' / 'app.js').read_text(encoding='utf-8')
        self.assertIn("register('/app/sw.js', { scope: APP_SW_SCOPE })", app_js)
        self.assertIn("client: 'app'", app_js)

    def test_only_mobile_app_can_request_geolocation(self):
        for path, directive in (('/app/', 'geolocation=(self)'), ('/', 'geolocation=()')):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(directive, response.headers['Permissions-Policy'])

    def test_morning_view_is_reachable_from_start(self):
        html = (ROOT / 'public' / 'app' / 'index.html').read_text(encoding='utf-8')
        app_js = (ROOT / 'public' / 'app' / 'app.js').read_text(encoding='utf-8')
        self.assertIn('id="page-morning"', html)
        self.assertIn('id="mo-entry-health"', html[html.index('id="page-health-tab"'):html.index('id="health-cards"')])
        self.assertIn('id="mo-entry-home"', html[html.index('id="st-tiles"'):html.index('id="st-pass"')])
        self.assertIn("morning: 'home'", app_js)
        self.assertLess(html.index('kropp.js?v='), html.index('morgon.js?v='))

    def test_start_page_has_four_tiles_and_todays_session(self):
        # Start → Idag: sömn, CNS, träningsstatus och stress, och dagens pass under.
        html = self.client.get('/app/').get_data(as_text=True)
        for name in ('start.js', 'start.css'):
            with self.subTest(name=name):
                self.assertIn(f'{name}?v={garmin_server.ASSET_VERSION}', html)
        self.assertLess(html.index('app.js?v='), html.index('start.js?v='))
        home = html[html.index('id="page-home"'):]
        self.assertLess(home.index('id="st-tiles"'), home.index('id="st-pass"'))
        tiles = home[home.index('id="st-tiles"'):home.index('id="st-pass"')]
        self.assertEqual(re.findall(r'class="st-label">(\w+)<', tiles), ['Sleep', 'CNS', 'Status', 'Stress'])
        # Rutan Status drivs av träningsstatusen (training-status.js → start.js).
        self.assertIn('data-tile="status"', tiles)
        self.assertIn('training-status.js?v=', html)
        # Prognoskortet ligger under dagens pass, och uthållighetskortet med graf över Yze.
        self.assertLess(home.index('id="st-pass"'), home.index('id="st-goal"'))
        self.assertIn('start-endurance.js?v=', html)
        self.assertIn('start-endurance.css?v=', html)
        self.assertLess(home.index('id="st-goal"'), home.index('id="st-endurance"'))
        self.assertLess(home.index('id="st-endurance"'), home.index('id="st-chat"'))
        self.assertIn('id="st-endurance-viz"', home)

    def test_tiles_open_their_own_pages_under_start(self):
        # Sömn, Status och Stress öppnar egna korta sidor, inte långa översikter.
        html = (ROOT / 'public' / 'app' / 'index.html').read_text(encoding='utf-8')
        app_js = (ROOT / 'public' / 'app' / 'app.js').read_text(encoding='utf-8')
        start_js = (ROOT / 'public' / 'app' / 'start.js').read_text(encoding='utf-8')
        for page in ('night', 'trainingstatus', 'stress', 'prognosis', 'cns'):
            with self.subTest(page=page):
                self.assertIn(f'id="page-{page}"', html)
                self.assertIn(f"{page}: 'home'", app_js)
                self.assertTrue(f'data-page="{page}"' in start_js or f"goto('{page}')" in start_js)
        self.assertIn('id="ts-slot"', html)
        self.assertLess(html.index('start.js?v='), html.index('start-detalj.js?v='))

    def test_topbar_has_back_refresh_and_profile_on_one_row(self):
        html = (ROOT / 'public' / 'app' / 'index.html').read_text(encoding='utf-8')
        topbar = html[html.index('<header class="topbar">'):html.index('</header>')]
        for marker in ('id="topbar-back"', 'class="topbar-brand"', 'id="topbar-refresh"', 'data-page="settings"'):
            with self.subTest(marker=marker):
                self.assertIn(marker, topbar)
        # Tillbaka-knappen står där loggan står, före den, och syns inte från början.
        self.assertLess(topbar.index('id="topbar-back"'), topbar.index('class="topbar-brand"'))
        self.assertRegex(topbar, r'id="topbar-back"[^>]*hidden')


    def test_background_jobs_are_off_in_tests_and_can_be_turned_off(self):
        # En beta mot produktionens databas måste kunna köra utan egna jobb.
        self.assertFalse(garmin_server.BACKGROUND_JOBS)
        self.assertIsNone(garmin_server.scheduler)
        src = (ROOT / 'garmin_server.py').read_text(encoding='utf-8')
        self.assertIn("config.get('BACKGROUND_JOBS', 'true')", src)
        for guarded in ('if BACKGROUND_JOBS:\n    start_mqtt_listener()',
                        'if BACKGROUND_JOBS:\n    scheduler = BackgroundScheduler',
                        'if BACKGROUND_JOBS:\n    threading.Thread(target=_bootstrap_history'):
            with self.subTest(job=guarded):
                self.assertIn(guarded, src)


if __name__ == '__main__':
    unittest.main()
