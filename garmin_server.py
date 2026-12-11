from flask import Flask, request, jsonify, send_from_directory, g as flask_g, session
from garminconnect import Garmin
from pathlib import Path
from dotenv import dotenv_values
from html import escape
from urllib.parse import urlparse
import base64
import hmac
import hashlib
import json
import logging
import secrets
import shutil
import time
import requests
import psycopg2
import psycopg2.extras
import subprocess
import tempfile
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import os
import yaml
import re
import strava_integration
import intervals_integration
import samsung_health_integration
import plan_adjust
import plan_calendar
import season_plan
import training_engine
import plan_styles
import plan_builder
import pace_adapt
import training_load as load_model
import training_status
import lab_tests
import runner_profile
from app_language import (
    LANGUAGE_COOKIE, LANGUAGE_HEADER, app_language, catalog_script, english_push_body,
    english_text, render_app_html, render_manifest, translate_api,
)
import niggles
import strength_program
import weekly_report
import stress_model
import recovery_model
import fitness_metrics
import endurance_score
from plan_changes import PLAN_CHANGE_SCHEMA, InvalidPlanChange, validate_proposal
from apscheduler.schedulers.background import BackgroundScheduler
try:
    from pywebpush import webpush, WebPushException
except ImportError:  # notiser ar valfria - appen ska starta anda
    webpush, WebPushException = None, Exception
try:
    import paho.mqtt.client as mqtt_client
except ImportError:  # klimatavlasningar ar valfria - appen ska starta anda
    mqtt_client = None
from werkzeug.exceptions import HTTPException
from security import LoginRateLimiter, parse_users, verify_user
from user_store import MemoryUserStore, DbUserStore, DuplicateUserError, UserStoreError
from ai_control import AiControlStore
from adaptive_plan import AdaptivePlanStore, evaluate as evaluate_adaptive_plan
from lifestyle import LifestyleStore, analyze_impacts
from activity_feedback import ActivityFeedbackStore
from strength_progression import (
    build_default_recommendations,
    build_strength_recommendations,
    recommendation_summary,
)
import session_analysis
import activity_names
import plan_add
import treadmill
import pace_progression
import vdot as vdot_model
import body_trends
import race_predictor
import strength_overview
import training_insights
import sleep_analysis
import strain_analysis
import training_analysis
from activity_detail import normalize_activity_detail

try:
    from webauthn import (
        base64url_to_bytes,
        generate_authentication_options,
        generate_registration_options,
        options_to_json,
        verify_authentication_response,
        verify_registration_response,
    )
    from webauthn.helpers.structs import (
        AuthenticatorAttachment,
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )
    WEBAUTHN_AVAILABLE = True
except ImportError:
    WEBAUTHN_AVAILABLE = False

# Google Calendar (valfritt — kräver google_credentials.json)
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request as GRequest
    from googleapiclient.discovery import build as gbuild
    GCAL_AVAILABLE = True
except ImportError:
    GCAL_AVAILABLE = False

def _as_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


# Standardattributen på en LogRecord; allt annat kommer från extra= och hör
# hemma i loggraden.
_LOG_RECORD_BUILTINS = frozenset(vars(logging.LogRecord(
    'x', logging.INFO, 'x', 0, 'x', None, None))) | {'message', 'asctime', 'taskName'}


class _JsonLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'level': record.levelname,
            'message': record.getMessage(),
            'logger': record.name,
        }
        # Allt som skickats med extra= ska med. Listan var tidigare fast, så
        # fält som 'provider' och 'detail' försvann tyst — och då säger
        # "LLM provider unreachable" ingenting om vilken leverantör eller varför.
        for field, value in record.__dict__.items():
            if field in _LOG_RECORD_BUILTINS or field.startswith('_') or value is None:
                continue
            try:
                json.dumps(value)
            except (TypeError, ValueError):
                value = str(value)
            payload[field] = value
        if record.exc_info:
            payload['exception'] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


logger = logging.getLogger('training_dashboard')
if not logger.handlers:
    _log_handler = logging.StreamHandler()
    _log_handler.setFormatter(_JsonLogFormatter())
    logger.addHandler(_log_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

config = {**dotenv_values('.env'), **os.environ}
APP_TESTING = _as_bool(config.get('APP_TESTING'))
# Bakgrundsjobben (Garmin-synk, notiser, veckorapport, MQTT-sensorer, historik
# vid start) får bara köras av EN server per databas. En testinstans mot samma
# databas, t.ex. mobilappens beta på G3, sätter BACKGROUND_JOBS=false; annars
# skulle varje synk och morgonnotis ske två gånger.
BACKGROUND_JOBS = not APP_TESTING and _as_bool(config.get('BACKGROUND_JOBS', 'true'))
# Premium (betalspärren). Det finns ingen betalning än: premium ges till
# användar-id i PREMIUM_USERS (standard ägaren, 1). Betan på G3 sätter
# PREMIUM_FOR_ALL=true så att alla testare ser premiumfunktionerna. Spärren
# gäller i servern; appen visar bara ett låst läge.
PREMIUM_FOR_ALL = _as_bool(config.get('PREMIUM_FOR_ALL'))
PREMIUM_USERS = {int(part) for part in str(config.get('PREMIUM_USERS', '1')).split(',')
                 if part.strip().isdigit()}
PREMIUM_FEATURES = ('plan_edit',)
SESSION_SECRET = str(config.get('SESSION_SECRET') or '').strip()
if not SESSION_SECRET and APP_TESTING:
    SESSION_SECRET = 'test-session-secret-not-for-production'
if len(SESSION_SECRET) < 32:
    raise RuntimeError('SESSION_SECRET must be configured with at least 32 characters')

try:
    USERS = parse_users(config.get('USERS'), config.get('SITE_PASSWORD'))
except ValueError as exc:
    raise RuntimeError(str(exc)) from exc

app = Flask(__name__, static_folder='public')
app.config.update(
    SECRET_KEY=SESSION_SECRET,
    SESSION_COOKIE_NAME='training_session',
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=_as_bool(config.get('SESSION_COOKIE_SECURE')),
    SESSION_COOKIE_SAMESITE='Strict',
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_REFRESH_EACH_REQUEST=True,
    MAX_CONTENT_LENGTH=1024 * 1024,
    TESTING=APP_TESTING,
)

for _username, _user in USERS.items():
    if not _user['password_hashed']:
        logger.warning('Legacy plaintext credential configured; run the auth migration', extra={
            'event': 'auth.legacy_password',
            'user_id': _user['id'],
        })

ANTHROPIC_KEY = config.get('ANTHROPIC_API_KEY', '')

# --- AI-leverantörer ---------------------------------------------------------
# Flera leverantörer kan kedjas: LLM_PROVIDERS=gemini,cerebras,groq. Kedjan
# används i ordning och nästa tas bara vid kvot- eller nätverksfel, aldrig vid
# ett riktigt fel som en trasig prompt — det felet skulle upprepas hos alla och
# bara bränna kvot. Poängen är att kunna stapla flera gratisnivåer på varandra.
GEMINI_API_KEY  = config.get('GEMINI_API_KEY', '')
GEMINI_MODEL    = config.get('GEMINI_MODEL', 'gemini-3.7-flash')
ANTHROPIC_MODEL = config.get('ANTHROPIC_MODEL', 'claude-sonnet-4-6')

# Groq, Cerebras, OpenRouter, Mistral och Cloudflare talar alla OpenAI:s
# chat-completions, så samma adapter räcker — bara URL, modell och nyckel
# skiljer.
# Modellnamnen byts ut ofta hos leverantörerna; sätt <NAMN>_MODEL i .env om
# defaulten slutar finnas.
OPENAI_COMPATIBLE_PROVIDERS = {
    'groq': ('https://api.groq.com/openai/v1/chat/completions', 'openai/gpt-oss-120b'),
    'cerebras': ('https://api.cerebras.ai/v1/chat/completions', 'gpt-oss-120b'),
    'openrouter': ('https://openrouter.ai/api/v1/chat/completions', 'openrouter/free'),
    'mistral': ('https://api.mistral.ai/v1/chat/completions', 'mistral-small-latest'),
}

# Claude Code CLI kör på abonnemanget i stället för API-nyckeln, precis som
# Bryggan. Det är samma konto som Bryggan använder, så andra användare av sajten
# får inte äta upp den kvoten — CLAUDE_CLI_USERS anger vilka användar-id som
# får gå den vägen; övriga hoppar direkt vidare i kedjan.
CLAUDE_CLI_BIN = (config.get('CLAUDE_CLI_BIN') or shutil.which('claude')
                  or str(Path.home() / '.local' / 'bin' / 'claude'))
CLAUDE_CLI_MODEL = config.get('CLAUDE_CLI_MODEL', 'sonnet')
# Coachchatten är det enda anrop där en människa väntar på ett resonemang, så
# den får den större modellen och mer tid. Bakgrundsjobben stannar på sonnet.
CLAUDE_CLI_CHAT_MODEL = config.get('CLAUDE_CLI_CHAT_MODEL', 'opus')
CLAUDE_CLI_CHAT_TIMEOUT = int(config.get('CLAUDE_CLI_CHAT_TIMEOUT') or 90)
COACH_TIMEOUT = 40          # övriga leverantörer i kedjan
COACH_MAX_TOKENS = 3000
COACH_MESSAGE_MAX = 2000
CLAUDE_CLI_EFFORT = str(config.get('CLAUDE_CLI_EFFORT') or '').strip()
CLAUDE_CLI_USERS = {int(part) for part in
                    re.findall(r'\d+', str(config.get('CLAUDE_CLI_USERS', '1')))}
# Varje anrop startar en egen Node-process. Fler än ett par samtidigt på G3 ger
# bara långsammare svar för alla.
CLAUDE_CLI_MAX_CONCURRENT = max(1, int(config.get('CLAUDE_CLI_MAX_CONCURRENT', '2')))
# Abonnemangets gräns räknas i timmar, inte sekunder — att fråga igen om en
# halv minut är meningslöst.
CLAUDE_CLI_LIMIT_COOLDOWN = float(config.get('CLAUDE_CLI_LIMIT_COOLDOWN', '900'))
_claude_cli_slots = threading.BoundedSemaphore(CLAUDE_CLI_MAX_CONCURRENT)

_MODEL_ALIASES = {
    'gemini': {
        'gemini-2.0-flash': 'gemini-3.7-flash',
        'gemini-flash': 'gemini-3.7-flash',
    },
    'anthropic': {
        'claude-3-5-sonnet-latest': 'claude-sonnet-4-6',
    },
    'groq': {
        'llama-3.3-70b-versatile': 'openai/gpt-oss-120b',
    },
    'cerebras': {
        'llama-3.3-70b': 'gpt-oss-120b',
    },
    'openrouter': {
        'meta-llama/llama-3.3-70b-instruct:free': 'openrouter/free',
    },
}


def _provider_spec(name):
    """Nyckel, modell och URL för en leverantör, eller None om namnet är okänt.

    Slås upp vid anropet i stället för vid import: konfigurationen ska kunna
    bytas ut utan att modulen laddas om, och nyckeln läses från modulens egna
    globaler så att den går att ersätta i test."""
    if name == 'gemini':
        model = _MODEL_ALIASES['gemini'].get(GEMINI_MODEL, GEMINI_MODEL)
        return {'kind': 'gemini', 'key': GEMINI_API_KEY, 'model': model,
                'label': 'Gemini'}
    if name == 'anthropic':
        model = _MODEL_ALIASES['anthropic'].get(ANTHROPIC_MODEL, ANTHROPIC_MODEL)
        return {'kind': 'anthropic', 'key': ANTHROPIC_KEY, 'model': model,
                'label': 'Anthropic'}
    if name in ('claude_cli', 'claude-cli', 'claude-code'):
        binary = CLAUDE_CLI_BIN if os.access(CLAUDE_CLI_BIN, os.X_OK) else ''
        return {'kind': 'claude_cli', 'key': binary, 'model': CLAUDE_CLI_MODEL,
                'label': 'Claude Code'}
    if name == 'cloudflare':
        account_id = config.get('CLOUDFLARE_ACCOUNT_ID', '').strip()
        default_url = (f'https://api.cloudflare.com/client/v4/accounts/{account_id}'
                       '/ai/v1/chat/completions') if account_id else ''
        return {
            'kind': 'openai',
            'key': (config.get('CLOUDFLARE_API_TOKEN', '')
                    or config.get('CLOUDFLARE_API_KEY', '')),
            'model': config.get('CLOUDFLARE_MODEL', '@cf/openai/gpt-oss-20b'),
            'url': config.get('CLOUDFLARE_URL', '') or default_url,
            'label': 'Cloudflare',
        }
    if name in OPENAI_COMPATIBLE_PROVIDERS:
        url, default_model = OPENAI_COMPATIBLE_PROVIDERS[name]
        raw_model = config.get(f'{name.upper()}_MODEL', default_model)
        model = _MODEL_ALIASES.get(name, {}).get(raw_model, raw_model)
        return {
            'kind': 'openai',
            'key': config.get(f'{name.upper()}_API_KEY', ''),
            'model': model,
            'url': config.get(f'{name.upper()}_URL', url),
            'label': name.capitalize(),
        }
    return None


def _provider_configured(name):
    spec = _provider_spec(name)
    if not spec or not spec['key']:
        return False
    if spec['kind'] == 'openai' and not spec.get('url'):
        return False
    if name == 'anthropic' and spec['key'].startswith('sk-ant-placeholder'):
        return False
    if spec['kind'] == 'claude_cli' and not _claude_cli_allowed():
        return False
    return True


def _claude_cli_allowed():
    """Får den aktuella användaren köras på ägarens Claude-abonnemang?

    Utanför en request finns ingen användare att fråga om; då är det servern
    själv som kör, och den tillhör ägaren."""
    try:
        return uid() in CLAUDE_CLI_USERS
    except RuntimeError:
        return True


def _resolve_llm_chain():
    """Leverantörskedjan i prioritetsordning.

    LLM_PROVIDERS är den nya formen. LLM_PROVIDER (singular) stöds fortfarande
    så att befintliga .env-filer fungerar oförändrat.

    Utan någon av dem används EN leverantör, precis som förr. Kedjan byggs
    aldrig automatiskt, för flera av leverantörerna kostar pengar och en tyst
    fallback till en betald tjänst är inget man ska kunna råka ut för — den
    som vill kedja får skriva ut ordningen själv."""
    raw = config.get('LLM_PROVIDERS') or config.get('LLM_PROVIDER') or ''
    names = [n.strip().lower() for n in raw.split(',') if n.strip()]
    if not names:
        names = ['gemini']
    names = ['claude_cli' if n in ('claude-cli', 'claude-code') else n for n in names]
    seen, chain = set(), []
    for name in names:
        if _provider_spec(name) and name not in seen:
            seen.add(name)
            chain.append(name)
    return chain


LLM_CHAIN = _resolve_llm_chain()
# Behålls för bakåtkompatibilitet: en del kod och tester läser den enskilda
# leverantören.
LLM_PROVIDER = LLM_CHAIN[0] if LLM_CHAIN else 'gemini'

# När en leverantör svarat 429 är det slöseri att fortsätta fråga den under
# hela väntetiden — nästa request hoppar direkt vidare i kedjan i stället.
_llm_cooldowns = {}
_llm_cooldown_guard = threading.Lock()
LLM_TRANSIENT_COOLDOWN = float(config.get('LLM_TRANSIENT_COOLDOWN', '30'))
# En leverantor som saknar giltigt konto ar inte tillfalligt nere - det ar
# ingen ide att fraga igen forran nagon gjort nagot at saken.
LLM_DISABLED_COOLDOWN = float(config.get('LLM_DISABLED_COOLDOWN', '3600'))
AUTH_FAILURE_CODES = (401, 402, 403, 404)


def _llm_cooldown_remaining(name):
    with _llm_cooldown_guard:
        return max(0.0, _llm_cooldowns.get(name, 0.0) - time.time())


def _set_llm_cooldown(name, seconds):
    if not seconds or seconds <= 0:
        return
    with _llm_cooldown_guard:
        _llm_cooldowns[name] = max(_llm_cooldowns.get(name, 0.0), time.time() + seconds)


def reset_llm_cooldowns():
    with _llm_cooldown_guard:
        _llm_cooldowns.clear()


def llm_available():
    return any(_provider_configured(name) for name in LLM_CHAIN)


class LLMQuotaError(RuntimeError):
    """Leverantören avvisade anropet på grund av kvot/rate limit (HTTP 429).

    Egen typ så att anropsställena kan skilja "vi har slut på kvot just nu" —
    ett väntat, övergående tillstånd som ska falla tillbaka på cache — från
    riktiga fel som en trasig prompt eller ett ogiltigt svar."""

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


# Gemini svarar på 429 med hur länge man bör vänta. Är väntan kort beror den på
# att vi själva sköt iväg flera anrop på en gång, och då är ett omförsök rätt.
# Är den lång är dygns-/minutkvoten faktiskt slut och då ska vi fela snabbt
# i stället för att låta en request hänga — anropsställena har cache att falla
# tillbaka på.
LLM_RETRY_MAX_WAIT = float(config.get('LLM_RETRY_MAX_WAIT', '10'))


def _gemini_retry_after(error_obj):
    """Plocka ut föreslagen väntetid (sekunder) ur ett Gemini-felsvar."""
    for detail in error_obj.get('details') or []:
        delay = detail.get('retryDelay')
        if isinstance(delay, str) and delay.endswith('s'):
            try:
                return float(delay[:-1])
            except ValueError:
                pass
    match = re.search(r'retry in ([0-9.]+)s', error_obj.get('message') or '')
    return float(match.group(1)) if match else None


class LLMTransientError(RuntimeError):
    """Leverantören var tillfälligt onåbar (nätverksfel eller 5xx).

    Skiljs från kvotfel eftersom den inte har någon meningsfull väntetid, men
    är precis som kvotfel något som ska få kedjan att gå vidare till nästa."""


class LLMUnavailableError(RuntimeError):
    """Leverantören avvisade oss av konto-skäl: ogiltig nyckel, obetald faktura,
    saknad behörighet eller saknad modell/resurs (401/402/403/404).

    Kedjan ska gå vidare — en leverantör utan konto eller modell är oanvändbar,
    inte ett tecken på att prompten är trasig. Men den ska parkeras länge: det
    hjälper inte att fråga igen om trettio sekunder när det som saknas är en
    betalningsmetod eller rätt modellnamn."""


# Chatten ska hänga ihop över flera frågor, så tidigare turer följer med in i
# anropet. Historiken kommer från klienten och normaliseras därför hårt: både
# leverantörerna (som kräver att första turen är användarens och att rollerna
# växlar) och prompt-kostnaden sätter gränser.
CHAT_HISTORY_MAX_MESSAGES = 24
# Coachens svar får nu ta plats, så historiken behöver rymma några av dem.
CHAT_HISTORY_MAX_CHARS = 24000
CHAT_MESSAGE_MAX_CHARS = 8000


def normalize_history(history):
    """Gör klientens samtalshistorik till en säker, strikt växlande lista.

    Resultatet börjar alltid på en användartur och slutar på en assistenttur —
    den aktuella frågan skickas separat och läggs till efteråt. Blir samtalet
    för långt faller de äldsta turerna bort först; det är sista utbytena som
    bär "det"/"den" som frågan syftar på."""
    if not isinstance(history, list):
        return []

    cleaned = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role, content = item.get('role'), item.get('content')
        if role not in ('user', 'assistant') or not isinstance(content, str):
            continue
        content = content.strip()[:CHAT_MESSAGE_MAX_CHARS]
        if not content:
            continue
        if cleaned and cleaned[-1]['role'] == role:
            # Två turer i rad från samma part avvisas av flera leverantörer.
            cleaned[-1]['content'] = f"{cleaned[-1]['content']}\n\n{content}"[:CHAT_MESSAGE_MAX_CHARS]
            continue
        cleaned.append({'role': role, 'content': content})

    # En avslutande användartur är den aktuella frågan igen — släng den hellre
    # än att låta modellen se samma fråga två gånger.
    while cleaned and cleaned[-1]['role'] == 'user':
        cleaned.pop()

    del cleaned[:-CHAT_HISTORY_MAX_MESSAGES]
    while cleaned and (cleaned[0]['role'] == 'assistant'
                       or sum(len(m['content']) for m in cleaned) > CHAT_HISTORY_MAX_CHARS):
        cleaned.pop(0)
    return cleaned


def _call_gemini(prompt, max_tokens, system, timeout, spec, allow_wait,
                 history=None, json_mode=False, json_schema=None):
    turns = [{'role': 'model' if m['role'] == 'assistant' else 'user',
              'parts': [{'text': m['content']}]} for m in (history or [])]
    body = {
        'contents': turns + [{'role': 'user', 'parts': [{'text': prompt}]}],
        'generationConfig': {'maxOutputTokens': max_tokens},
    }
    # Gemini 3.x använder medium thinking som standard. Thinking-tokens räknas
    # mot maxOutputTokens, så korta Trainyze-svar kunde bli tomma eller kapas
    # innan modellen hann skriva själva svaret. Låg nivå räcker för coachning
    # och strukturerad sammanfattning och lämnar budget åt användarsvaret.
    if spec['model'].startswith('gemini-3'):
        body['generationConfig']['thinkingConfig'] = {'thinkingLevel': 'LOW'}
    if json_mode:
        body['generationConfig']['responseMimeType'] = 'application/json'
    if system:
        body['system_instruction'] = {'parts': [{'text': system}]}

    for attempt in (1, 2):
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{spec['model']}:generateContent",
            json=body,
            headers={'x-goog-api-key': spec['key'], 'Content-Type': 'application/json'},
            timeout=timeout)
        try:
            rj = resp.json()
        except Exception:
            rj = {}
        if resp.status_code == 200 and 'error' not in rj:
            break
        err = rj.get('error') if isinstance(rj.get('error'), dict) else {}
        code = err.get('code') or resp.status_code
        err_msg = err.get('message') or resp.text[:200]
        if code != 429:
            if code in AUTH_FAILURE_CODES:
                raise LLMUnavailableError(f"Gemini {code}: {err_msg}")
            if isinstance(code, int) and code >= 500:
                raise LLMTransientError(f"Gemini {code}: {err_msg}")
            raise RuntimeError(f"Gemini {code}: {err_msg}")
        wait = _gemini_retry_after(err)
        # Att sova är bara värt det när ingen annan leverantör kan ta över —
        # annars är det snabbare att falla vidare i kedjan direkt.
        if attempt == 2 or not allow_wait or wait is None or wait > LLM_RETRY_MAX_WAIT:
            raise LLMQuotaError(f"Gemini 429: {err_msg}", retry_after=wait)
        logger.warning('LLM rate limited, retrying', extra={
            'event': 'llm.rate_limited', 'retry_after_s': wait, 'model': spec['model']})
        time.sleep(wait)

    try:
        return rj['candidates'][0]['content']['parts'][0]['text']
    except (KeyError, IndexError, TypeError) as exc:
        finish = ((rj.get('candidates') or [{}])[0]).get('finishReason', 'okänt')
        raise RuntimeError(f'Gemini gav tomt svar (finishReason: {finish})') from exc


def _call_anthropic(prompt, max_tokens, system, timeout, spec, allow_wait,
                    history=None, json_mode=False, json_schema=None):
    payload = {'model': spec['model'], 'max_tokens': max_tokens,
               'messages': list(history or []) + [{'role': 'user', 'content': prompt}]}
    if json_schema:
        # https://platform.claude.com/docs/en/build-with-claude/structured-outputs
        payload['output_config'] = {'format': {'type': 'json_schema', 'schema': json_schema}}
    elif json_mode:
        system = (system or '') + '\nReturn only valid JSON, without markdown or commentary.'
    if system:
        payload['system'] = system
    resp = requests.post('https://api.anthropic.com/v1/messages',
        json=payload,
        headers={'x-api-key': spec['key'], 'anthropic-version': '2023-06-01',
                 'content-type': 'application/json'}, timeout=timeout)
    if resp.status_code >= 500:
        raise LLMTransientError(f'Anthropic {resp.status_code}: {resp.text[:200]}')
    if resp.status_code in AUTH_FAILURE_CODES:
        raise LLMUnavailableError(f'Anthropic {resp.status_code}: {resp.text[:200]}')
    try:
        rj = resp.json()
    except Exception:
        rj = {}
    if 'error' in rj or resp.status_code >= 400:
        err = rj.get('error') if isinstance(rj.get('error'), dict) else {}
        message = err.get('message') or resp.text[:200]
        err_type = err.get('type')
        if resp.status_code == 429 or err_type == 'rate_limit_error':
            try:
                wait = float(resp.headers.get('retry-after', ''))
            except (TypeError, ValueError):
                wait = None
            raise LLMQuotaError(f'Anthropic: {message}', retry_after=wait)
        if resp.status_code in AUTH_FAILURE_CODES or err_type in ('authentication_error', 'permission_error', 'not_found_error'):
            raise LLMUnavailableError(f'Anthropic {resp.status_code}: {message}')
        raise RuntimeError(f'Anthropic: {message}')
    if rj.get('stop_reason') == 'max_tokens':
        raise RuntimeError('Anthropic-svaret avbröts vid tokengränsen.')
    blocks = rj.get('content') or []
    text = ''.join(b.get('text', '') for b in blocks
                   if isinstance(b, dict) and b.get('type', 'text') == 'text')
    if not text.strip():
        raise RuntimeError('Anthropic gav tomt svar')
    return text


def _call_openai_compatible(prompt, max_tokens, system, timeout, spec, allow_wait,
                            history=None, json_mode=False, json_schema=None):
    """Groq, Cerebras, OpenRouter, Mistral — samma chat-completions-format."""
    messages = ([{'role': 'system', 'content': system}] if system else []) + \
               list(history or []) + [{'role': 'user', 'content': prompt}]
    payload = {'model': spec['model'], 'max_tokens': max_tokens, 'messages': messages}
    # GPT-OSS använder medium reasoning som standard och reasoning-tokens delar
    # samma tak som svaret. Det var därför Groq returnerade JSON avklippt mitt i
    # en sträng trots HTTP 200. Groq stöder både low och JSON object mode.
    if spec['label'] == 'Groq' and spec['model'].startswith('openai/gpt-oss-'):
        payload['reasoning_effort'] = 'low'
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
            payload['reasoning_format'] = 'hidden'
    resp = requests.post(spec['url'],
        json=payload,
        headers={'Authorization': f"Bearer {spec['key']}",
                 'Content-Type': 'application/json'}, timeout=timeout)
    if resp.status_code == 429:
        try:
            wait = float(resp.headers.get('retry-after', ''))
        except (TypeError, ValueError):
            wait = None
        raise LLMQuotaError(f'{spec["label"]} 429: {resp.text[:200]}', retry_after=wait)
    if resp.status_code in AUTH_FAILURE_CODES:
        raise LLMUnavailableError(
            f'{spec["label"]} {resp.status_code}: {resp.text[:200]}')
    if resp.status_code >= 500:
        raise LLMTransientError(f'{spec["label"]} {resp.status_code}')
    try:
        rj = resp.json()
    except Exception:
        rj = {}
    if resp.status_code >= 400 or 'error' in rj:
        err = rj.get('error') if isinstance(rj.get('error'), dict) else {}
        detail = rj.get('error') if isinstance(rj.get('error'), str) else \
                 err.get('message', resp.text[:200])
        err_code = err.get('code')
        if resp.status_code in AUTH_FAILURE_CODES or err_code in ('model_not_found', 'invalid_model'):
            raise LLMUnavailableError(f'{spec["label"]}: {detail}')
        raise RuntimeError(f'{spec["label"]}: {detail}')
    try:
        return rj['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f'{spec["label"]} gav tomt svar') from exc


def _claude_cli_prompt(prompt, history):
    """CLI:t tar en enda användartur, så tidigare turer skrivs in som text."""
    # Ett meddelande som börjar med / skulle annars kunna tolkas som ett
    # CLI-kommando. Slash-kommandona är avstängda, men det ska inte hänga på
    # en enda flagga.
    prompt = prompt if not prompt.startswith('/') else ' ' + prompt
    if not history:
        return prompt
    lines = []
    for message in history:
        who = 'Coachen' if message['role'] == 'assistant' else 'Löparen'
        lines.append(f'[{who}]\n{message["content"]}')
    return ('Tidigare i samma samtal:\n<samtal>\n' + '\n\n'.join(lines) +
            '\n</samtal>\n\nLöparens nya meddelande:\n' + prompt)


def _claude_cli_env():
    env = dict(os.environ)
    # Som i Bryggan: körs vi själva inifrån en Claude-session vägrar CLI:t
    # annars starta ett nästlat klientanrop. Och en API-nyckel i miljön skulle
    # tyst flytta anropet från abonnemanget till betald API — hela poängen är
    # att slippa den.
    for key in ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_SESSION_ID',
                'CLAUDE_CODE_ENTRYPOINT', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'):
        env.pop(key, None)
    if CLAUDE_CLI_EFFORT:
        env['CLAUDE_CODE_EFFORT_LEVEL'] = CLAUDE_CLI_EFFORT
    return env


def _call_claude_cli(prompt, max_tokens, system, timeout, spec, allow_wait,
                     history=None, json_mode=False, json_schema=None):
    """Claude Code CLI i utskriftsläge: inga verktyg, inga MCP-servrar, inga
    projektinställningar och ingen sparad session — en ren textmodell."""
    if json_mode and not json_schema:
        system = (system or '') + '\nReturn only valid JSON, without markdown or commentary.'
    workdir = Path(tempfile.gettempdir()) / 'trainyze-claude'
    workdir.mkdir(exist_ok=True)
    if not _claude_cli_slots.acquire(timeout=min(timeout, 20)):
        raise LLMTransientError('Claude Code är upptagen med andra anrop.')
    system_file = None
    try:
        command = [spec['key'], '-p', '--output-format', 'json', '--tools', '',
                   '--no-session-persistence', '--setting-sources', '',
                   '--strict-mcp-config', '--disable-slash-commands',
                   '--model', spec['model']]
        if system:
            # Kontexten kan bli större än vad ett enskilt kommandoradsargument
            # tål, så den går via fil.
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.txt',
                                             dir=workdir, delete=False) as handle:
                handle.write(system)
                system_file = handle.name
            command += ['--system-prompt-file', system_file]
        if json_schema:
            command += ['--json-schema', json.dumps(json_schema, ensure_ascii=False)]
        try:
            proc = subprocess.run(command, input=_claude_cli_prompt(prompt, history),
                                  capture_output=True, text=True, timeout=timeout,
                                  cwd=workdir, env=_claude_cli_env())
        except FileNotFoundError as exc:
            raise LLMUnavailableError(f'Claude Code saknas: {exc}') from exc
        except subprocess.TimeoutExpired as exc:
            raise LLMTransientError(f'Claude Code svarade inte inom {timeout} s') from exc
    finally:
        _claude_cli_slots.release()
        if system_file:
            try:
                os.unlink(system_file)
            except OSError:
                pass

    result = None
    for line in reversed((proc.stdout or '').strip().splitlines()):
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and candidate.get('type') == 'result':
            result = candidate
            break
    detail = ((result or {}).get('result') or proc.stderr or proc.stdout or '').strip()[:300]
    if result is None:
        if 'not logged in' in detail.lower() or '/login' in detail:
            raise LLMUnavailableError(f'Claude Code: {detail}')
        raise LLMTransientError(f'Claude Code (kod {proc.returncode}): {detail}')
    if result.get('is_error'):
        status = result.get('api_error_status')
        lowered = detail.lower()
        if status == 429 or ('limit' in lowered and ('usage' in lowered or 'rate' in lowered)):
            raise LLMQuotaError(f'Claude Code: {detail}', retry_after=CLAUDE_CLI_LIMIT_COOLDOWN)
        if status in AUTH_FAILURE_CODES or 'not logged in' in lowered or '/login' in detail:
            raise LLMUnavailableError(f'Claude Code {status}: {detail}')
        if status is None or (isinstance(status, int) and status >= 500):
            raise LLMTransientError(f'Claude Code {status}: {detail}')
        raise RuntimeError(f'Claude Code {status}: {detail}')
    if json_schema and isinstance(result.get('structured_output'), (dict, list)):
        return json.dumps(result['structured_output'], ensure_ascii=False)
    text = result.get('result')
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError('Claude Code gav tomt svar')
    return text


_LLM_CALLERS = {'gemini': _call_gemini, 'anthropic': _call_anthropic,
                'openai': _call_openai_compatible, 'claude_cli': _call_claude_cli}


def _coach_provider_overrides():
    return {'claude_cli': {'model': CLAUDE_CLI_CHAT_MODEL, 'timeout': CLAUDE_CLI_CHAT_TIMEOUT}}


def call_llm(prompt, max_tokens=1024, system=None, timeout=45, history=None,
             json_mode=False, json_schema=None, provider_overrides=None):
    """Skicka en prompt till leverantörskedjan och returnera svarstexten.

    `history` är tidigare turer i samma samtal ({'role', 'content'}), redan
    normaliserade med normalize_history() — de skickas som riktiga chattturer
    så att uppföljningsfrågor förstår vad "det" syftar på.

    Går igenom LLM_CHAIN i ordning och hoppar över leverantörer som nyligen
    svarat 429. Faller vidare vid kvot- och nätverksfel; ett riktigt fel (trasig
    prompt, tomt svar) kastas direkt eftersom det skulle upprepas överallt.
    Kastar LLMQuotaError om alla leverantörer är slut på kvot.

    `provider_overrides` = {leverantörstyp: {'model', 'timeout'}} gäller bara
    det här anropet, t.ex. en större modell för coachchatten."""
    configured = [name for name in LLM_CHAIN if _provider_configured(name)]
    if not configured:
        raise RuntimeError('Ingen AI-leverantör är konfigurerad.')

    ready = [name for name in configured if not _llm_cooldown_remaining(name)]
    # Är allt nedkylt är ett försök ändå bättre än ett säkert nej — kvoten kan
    # ha återställts tidigare än leverantören gissade.
    order = ready or configured

    last_error = None
    for position, name in enumerate(order):
        spec = _provider_spec(name)
        override = (provider_overrides or {}).get(spec['kind']) or {}
        if override.get('model'):
            spec = {**spec, 'model': override['model']}
        call_timeout = override.get('timeout') or timeout
        caller = _LLM_CALLERS[spec['kind']]
        try:
            text = caller(prompt, max_tokens, system, call_timeout, spec,
                          allow_wait=(position == len(order) - 1), history=history,
                          json_mode=json_mode or bool(json_schema),
                          **({'json_schema': json_schema} if json_schema else {}))
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError(f'{spec["label"]} gav tomt svar')
            if position > 0:
                logger.info('LLM served by fallback provider', extra={
                    'event': 'llm.fallback_used', 'provider': name,
                    'model': spec['model'], 'position': position})
            return text
        except LLMQuotaError as exc:
            _set_llm_cooldown(name, exc.retry_after or LLM_TRANSIENT_COOLDOWN)
            logger.warning('LLM provider out of quota', extra={
                'event': 'llm.quota', 'provider': name,
                'retry_after_s': exc.retry_after})
            last_error = exc
        except LLMUnavailableError as exc:
            _set_llm_cooldown(name, LLM_DISABLED_COOLDOWN)
            logger.warning('LLM provider rejected our account', extra={
                'event': 'llm.unavailable', 'provider': name,
                'detail': str(exc)[:200]})
            last_error = exc
        except (LLMTransientError, requests.RequestException) as exc:
            _set_llm_cooldown(name, LLM_TRANSIENT_COOLDOWN)
            logger.warning('LLM provider unreachable', extra={
                'event': 'llm.transient', 'provider': name, 'detail': str(exc)[:200]})
            last_error = LLMTransientError(str(exc))

    raise last_error


TOKEN_DIR     = str(Path.home() / '.garminconnect')
DATABASE_URL  = config.get('DATABASE_URL', '')
GCAL_ID       = config.get('GOOGLE_CALENDAR_ID', 'primary')
GCAL_CREDS    = 'google_credentials.json'
GCAL_SCOPES   = ['https://www.googleapis.com/auth/calendar.readonly']
LOCAL_TZ      = ZoneInfo('Europe/Stockholm')
ENABLE_HSTS   = _as_bool(config.get('ENABLE_HSTS'))
LOGIN_LIMITER = LoginRateLimiter(
    max_attempts=int(config.get('LOGIN_MAX_ATTEMPTS', '8')),
    window_seconds=int(config.get('LOGIN_WINDOW_SECONDS', '900')),
)
# Andra skiktet: begränsar totala inloggningsförsök per IP oavsett användarnamn,
# så att en angripare inte kan spraya olika konton från samma adress obehindrat.
LOGIN_IP_LIMITER = LoginRateLimiter(
    max_attempts=int(config.get('LOGIN_IP_MAX_ATTEMPTS', '20')),
    window_seconds=int(config.get('LOGIN_WINDOW_SECONDS', '900')),
)
REGISTER_LIMITER = LoginRateLimiter(
    max_attempts=int(config.get('REGISTER_MAX_ATTEMPTS', '3')),
    window_seconds=int(config.get('REGISTER_WINDOW_SECONDS', '3600')),
)
FORGOT_PASSWORD_LIMITER = LoginRateLimiter(
    max_attempts=int(config.get('FORGOT_PASSWORD_MAX_ATTEMPTS', '5')),
    window_seconds=int(config.get('FORGOT_PASSWORD_WINDOW_SECONDS', '3600')),
)
BETA_SIGNUP_LIMITER = LoginRateLimiter(max_attempts=5, window_seconds=900)
RESEND_API_KEY = config.get('RESEND_API_KEY', '')
MAIL_FROM = config.get('MAIL_FROM', 'Trainyze <noreply@trainyze.com>')
PUBLIC_BASE_URL = config.get('PUBLIC_BASE_URL', 'https://trainyze.com')
_public_url = urlparse(PUBLIC_BASE_URL)
AI_CONTROL_ENABLED = _as_bool(config.get('AI_CONTROL_ENABLED'))
AI_RP_ID = str(config.get('AI_RP_ID') or _public_url.hostname or 'trainyze.com').strip()
AI_ORIGIN = str(config.get('AI_ORIGIN') or
                f'{_public_url.scheme or "https"}://{_public_url.netloc or AI_RP_ID}').rstrip('/')
AI_PASSKEY_BOOTSTRAP_TOKEN = str(config.get('AI_PASSKEY_BOOTSTRAP_TOKEN') or '')
AI_AGENT_TOKEN = str(config.get('AI_AGENT_TOKEN') or '')
AI_STEP_UP_TTL_SECONDS = min(max(int(config.get('AI_STEP_UP_TTL_SECONDS', '600')), 60), 1800)
STRAVA_CLIENT_ID = str(config.get('STRAVA_CLIENT_ID') or '').strip()
STRAVA_CLIENT_SECRET = str(config.get('STRAVA_CLIENT_SECRET') or '').strip()
STRAVA_REDIRECT_URI = str(config.get('STRAVA_REDIRECT_URI') or
                          f"{PUBLIC_BASE_URL.rstrip('/')}/strava/callback").strip()
STRAVA_TOKEN_ROOT = Path(config.get('STRAVA_TOKEN_DIR') or (Path.home() / '.strava'))
INTERVALS_CLIENT_ID = str(config.get('INTERVALS_CLIENT_ID') or '').strip()
INTERVALS_CLIENT_SECRET = str(config.get('INTERVALS_CLIENT_SECRET') or '').strip()
INTERVALS_REDIRECT_URI = str(config.get('INTERVALS_REDIRECT_URI') or
                             f"{PUBLIC_BASE_URL.rstrip('/')}/intervals/callback").strip()
INTERVALS_TOKEN_ROOT = Path(config.get('INTERVALS_TOKEN_DIR') or (Path.home() / '.intervals'))
INTERVALS_WEBHOOK_SECRET = str(config.get('INTERVALS_WEBHOOK_SECRET') or '').strip()

def uid():
    return getattr(flask_g, 'uid', 1)

def uname():
    return getattr(flask_g, 'uname', list(USERS.keys())[0] if USERS else 'hugo')

def gcal_token():
    return f'google_token_{uname()}.json'

# Kvar efter att AC-styrningen togs bort: vattenlarmet skriver fortfarande
# lockout-flaggan bredvid AC-flaggan, och pingar keepern om den skulle vara igång.
AC_KEEPER_URL = config.get('AC_KEEPER_URL', 'http://127.0.0.1:8089')
AC_CONTROL_FLAG = config.get('AC_CONTROL_FLAG', '/home/hugoerixon/tuya-ac-keeper/data/control_enabled')
WATER_TOKEN = config.get('WATER_TOKEN', '')  # delad hemlighet för ESP32-vattensensorn
AC_BUTTON_TOKEN = config.get('AC_BUTTON_TOKEN', WATER_TOKEN)  # fysisk ESP32-knapp, fallback till vatten-token
# Lockout-flagga: ligger i samma katalog som AC-flaggan (keeperns data/-katalog).
WATER_LOCKOUT_FLAG = config.get('WATER_LOCKOUT_FLAG', os.path.join(os.path.dirname(AC_CONTROL_FLAG), 'water_lockout'))
# --- Klimatsensorer (Zigbee → zigbee2mqtt → MQTT) ---
# Dashboarden prenumererar sjalv pa MQTT. Tidigare gick avlasningarna omvagen via
# ac-keeper, vilket band ihop ren avlasning med AC-styrning; nar keepern togs bort
# forsvann aven temperaturen ur granssnittet.
MQTT_HOST = config.get('MQTT_HOST', '127.0.0.1')
MQTT_PORT = int(config.get('MQTT_PORT', '1883'))
MQTT_USERNAME = config.get('MQTT_USERNAME', '')
MQTT_PASSWORD = config.get('MQTT_PASSWORD', '')
MQTT_BASE_TOPIC = config.get('MQTT_BASE_TOPIC', 'zigbee2mqtt')
MQTT_ENABLED = config.get('MQTT_ENABLED', '1').strip().lower() not in ('0', 'false', 'off', 'no')
# En sensor som inte horts av pa sa har lange raknas som tyst i granssnittet.
# SNZB-02P rapporterar normalt var femte minut; en halvtimmes tystnad ar ett fel.
CLIMATE_STALE_SECONDS = int(config.get('CLIMATE_STALE_SECONDS', '1800'))
CLIMATE_RETENTION_DAYS = int(config.get('CLIMATE_RETENTION_DAYS', '90'))

WEATHER_LAT = float(config.get('WEATHER_LAT', '58.35593'))
WEATHER_LON = float(config.get('WEATHER_LON', '11.22411'))
WEATHER_LOCATION = config.get('WEATHER_LOCATION', 'Smögen')

if not APP_TESTING and (len(WATER_TOKEN) < 16 or len(AC_BUTTON_TOKEN) < 16):
    logger.warning('Hardware API token is missing or too short', extra={'event': 'auth.weak_hardware_token'})

def _send_verification_email(to_email, username, token, language=None):
    """Skickar verifieringslänk via Resend. Returnerar True/False (loggar fel, kastar aldrig)."""
    if not RESEND_API_KEY:
        logger.error('Cannot send verification email: RESEND_API_KEY not configured',
                      extra={'event': 'mail.no_api_key'})
        return False
    link = f"{PUBLIC_BASE_URL.rstrip('/')}/api/verify-email?token={token}"
    if language:
        link += f'&app={language}'
    username = escape(username)
    english = language == 'en'
    heading = f'Welcome to Trainyze, {username}!' if english else f'Välkommen till Trainyze, {username}!'
    intro = ('Use the link below to verify your email address and activate your account.' if english
             else 'Klicka på länken nedan för att verifiera din e-postadress och aktivera ditt konto:')
    button = 'Verify email address' if english else 'Verifiera e-postadress'
    expiry = ('This link is valid for 24 hours. If you did not create this account, you can ignore this email.'
              if english else 'Länken är giltig i 24 timmar. Om du inte skapade det här kontot kan du ignorera mejlet.')
    html = f'''<div style="font-family:sans-serif;max-width:480px;margin:0 auto;">
      <h2 style="color:#111;">{heading}</h2>
      <p>{intro}</p>
      <p><a href="{escape(link)}" style="display:inline-block;background:#C8F135;color:#1a2200;
         padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:700;">
         {button}</a></p>
      <p style="color:#666;font-size:13px;">{expiry}</p>
    </div>'''
    try:
        r = requests.post(
            'https://api.resend.com/emails',
            headers={'Authorization': f'Bearer {RESEND_API_KEY}', 'Content-Type': 'application/json'},
            json={'from': MAIL_FROM, 'to': [to_email], 'subject': button,
                  'html': html},
            timeout=8,
        )
        if not r.ok:
            logger.error('Verification email rejected by Resend', extra={
                'event': 'mail.send_failed', 'status': r.status_code, 'body': r.text[:300],
            })
            return False
        return True
    except Exception as e:
        logger.exception('Verification email send failed', extra={'event': 'mail.send_exception'})
        return False


def _send_password_reset_email(to_email, username, token, language=None):
    """Skickar återställningslänk via Resend. Returnerar True/False (loggar fel, kastar aldrig)."""
    if not RESEND_API_KEY:
        logger.error('Cannot send password reset email: RESEND_API_KEY not configured',
                      extra={'event': 'mail.no_api_key'})
        return False
    path = '/app/' if language else '/index.html'
    link = f"{PUBLIC_BASE_URL.rstrip('/')}{path}?reset={token}"
    username = escape(username)
    english = language == 'en'
    heading = 'Reset your password' if english else 'Återställ ditt lösenord'
    intro = (f'Hi {username}, use the link below to choose a new password.' if english
             else f'Hej {username}, klicka på länken nedan för att välja ett nytt lösenord:')
    button = 'Reset password' if english else 'Återställ lösenord'
    expiry = ('This link is valid for 1 hour. If you did not request a reset, you can ignore this email.'
              if english else 'Länken är giltig i 1 timme. Om du inte bad om detta kan du ignorera mejlet.')
    html = f'''<div style="font-family:sans-serif;max-width:480px;margin:0 auto;">
      <h2 style="color:#111;">{heading}</h2>
      <p>{intro}</p>
      <p><a href="{escape(link)}" style="display:inline-block;background:#C8F135;color:#1a2200;
         padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:700;">
         {button}</a></p>
      <p style="color:#666;font-size:13px;">{expiry}</p>
    </div>'''
    try:
        r = requests.post(
            'https://api.resend.com/emails',
            headers={'Authorization': f'Bearer {RESEND_API_KEY}', 'Content-Type': 'application/json'},
            json={'from': MAIL_FROM, 'to': [to_email], 'subject': heading,
                  'html': html},
            timeout=8,
        )
        if not r.ok:
            logger.error('Password reset email rejected by Resend', extra={
                'event': 'mail.send_failed', 'status': r.status_code, 'body': r.text[:300],
            })
            return False
        return True
    except Exception:
        logger.exception('Password reset email send failed', extra={'event': 'mail.send_exception'})
        return False

WEATHER_CODES = {
    0: 'klart',
    1: 'mest klart',
    2: 'halvklart',
    3: 'mulet',
    45: 'dimma',
    48: 'rimfrost-dimma',
    51: 'lätt duggregn',
    53: 'duggregn',
    55: 'kraftigt duggregn',
    61: 'lätt regn',
    63: 'regn',
    65: 'kraftigt regn',
    71: 'lätt snöfall',
    73: 'snöfall',
    75: 'kraftigt snöfall',
    80: 'lätta regnskurar',
    81: 'regnskurar',
    82: 'kraftiga regnskurar',
    95: 'åska',
}

def _get_outdoor_temperature_history(hours=24):
    """Hämta utetemperatur för grafen. Fel här ska inte slå ut rumstempgrafen."""
    end = datetime.now(LOCAL_TZ)
    start = end - timedelta(hours=hours)
    try:
        params = {
            'latitude': WEATHER_LAT,
            'longitude': WEATHER_LON,
            'hourly': 'temperature_2m',
            'timezone': 'auto',
            'start_date': start.date().isoformat(),
            'end_date': end.date().isoformat(),
        }
        r = requests.get('https://api.open-meteo.com/v1/forecast', params=params, timeout=6)
        r.raise_for_status()
        hourly = (r.json() or {}).get('hourly') or {}
        times = hourly.get('time') or []
        temps = hourly.get('temperature_2m') or []
        points = []
        for ts, temp in zip(times, temps):
            if temp is None:
                continue
            dt = datetime.fromisoformat(ts).replace(tzinfo=LOCAL_TZ)
            if start <= dt <= end:
                points.append({'t': dt.isoformat(), 'temp': temp})
        return points
    except Exception as e:
        print('weather history unavailable:', e)
        return []

# --- Databas & Connection Pool ---
try:
    from psycopg2.pool import ThreadedConnectionPool
except ImportError:
    ThreadedConnectionPool = None

_DB_POOL = None
_DB_POOL_LOCK = threading.Lock()

def _get_db_pool():
    global _DB_POOL
    if _DB_POOL is None and DATABASE_URL and ThreadedConnectionPool:
        with _DB_POOL_LOCK:
            if _DB_POOL is None:
                try:
                    _DB_POOL = ThreadedConnectionPool(minconn=1, maxconn=10, dsn=DATABASE_URL, sslmode='prefer')
                except Exception as e:
                    logging.getLogger('training_dashboard').warning(f"Kunde inte initiera connection pool: {e}")
                    _DB_POOL = None
    return _DB_POOL

class _PooledConnContext:
    def __init__(self, pool, conn):
        self.pool = pool
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            try:
                self.conn.rollback()
            except Exception:
                pass
        else:
            try:
                self.conn.commit()
            except Exception:
                pass
        try:
            self.pool.putconn(self.conn)
        except Exception:
            try:
                self.conn.close()
            except Exception:
                pass

class _DirectConnContext:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            try:
                self.conn.rollback()
            except Exception:
                pass
        else:
            try:
                self.conn.commit()
            except Exception:
                pass
        try:
            self.conn.close()
        except Exception:
            pass

def db():
    """Returnerar en context-manager för databasanslutning.
    Använder ThreadedConnectionPool om tillgänglig, annars direkt anslutning."""
    pool = _get_db_pool()
    if pool:
        try:
            conn = pool.getconn()
            conn.autocommit = False
            return _PooledConnContext(pool, conn)
        except Exception:
            pass
    conn = psycopg2.connect(DATABASE_URL, sslmode='prefer')
    conn.autocommit = False
    return _DirectConnContext(conn)

def setup_db():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''CREATE TABLE IF NOT EXISTS activities (
                id BIGINT PRIMARY KEY, name TEXT, date TEXT, type TEXT,
                distance REAL, duration REAL, avg_hr INTEGER,
                raw JSONB, created_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS cache (
                key TEXT PRIMARY KEY, value JSONB, updated_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS strength_exercises (
                id SERIAL PRIMARY KEY,
                session_id TEXT NOT NULL,
                exercise TEXT NOT NULL,
                sets INTEGER,
                reps TEXT,
                weight REAL,
                note TEXT,
                created_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS user_notes (
                id SERIAL PRIMARY KEY,
                text TEXT NOT NULL,
                category TEXT DEFAULT 'general',
                created_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS journal_entries (
                id SERIAL PRIMARY KEY,
                entry_date TEXT NOT NULL,
                mood TEXT DEFAULT '',
                energy INTEGER,
                text TEXT NOT NULL,
                created_at REAL,
                updated_at REAL,
                user_id INTEGER DEFAULT 1,
                UNIQUE(entry_date, user_id))''')
            cur.execute('''CREATE TABLE IF NOT EXISTS plan_sessions (
                id SERIAL PRIMARY KEY,
                week INTEGER NOT NULL,
                dow INTEGER NOT NULL,
                type TEXT NOT NULL,
                km REAL DEFAULT 0,
                title TEXT NOT NULL,
                detail TEXT DEFAULT '',
                status TEXT DEFAULT 'planned',
                original_week INTEGER,
                original_dow INTEGER,
                ai_note TEXT,
                modified_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS health_history (
                date TEXT PRIMARY KEY,
                sleep_score INTEGER, sleep_hours REAL, deep_pct INTEGER, rem_pct INTEGER,
                hrv_avg INTEGER, resting_hr INTEGER, readiness INTEGER, body_battery INTEGER,
                stress_avg INTEGER, created_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS metric_history (
                date TEXT PRIMARY KEY,
                vo2max REAL, endurance_score INTEGER,
                lactate_hr INTEGER, lactate_pace REAL,
                hrv_status TEXT, created_at REAL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS user_goals (
                user_id INTEGER PRIMARY KEY,
                goal_title TEXT NOT NULL,
                goal_deadline TEXT,
                current_best TEXT,
                secondary_goal TEXT,
                start_date TEXT,
                updated_at REAL)''')
            # En rad per mottagen sensoravlasning. Ingen user_id: sensorerna sitter
            # i hemmet, inte hos en anvandare, och sidan ar agarlast anda.
            cur.execute('''CREATE TABLE IF NOT EXISTS sensor_readings (
                id BIGSERIAL PRIMARY KEY,
                sensor TEXT NOT NULL,
                ts TIMESTAMPTZ NOT NULL,
                temperature_c REAL,
                humidity_pct REAL,
                battery_pct REAL,
                linkquality INTEGER)''')
            cur.execute('''CREATE INDEX IF NOT EXISTS sensor_readings_ts_idx
                ON sensor_readings (ts DESC)''')
            cur.execute('''CREATE INDEX IF NOT EXISTS sensor_readings_sensor_ts_idx
                ON sensor_readings (sensor, ts DESC)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS strava_oauth_states (
                state_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at REAL NOT NULL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS beta_signups (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                watch TEXT NOT NULL DEFAULT '',
                goal TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                lang TEXT NOT NULL DEFAULT 'sv',
                created_at DOUBLE PRECISION NOT NULL)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS intervals_oauth_states (
                state_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at REAL NOT NULL)''')
        conn.commit()
    print('Databas: klar')

def migrate_db():
    with db() as conn:
        with conn.cursor() as cur:
            for tbl in ('activities', 'user_notes', 'journal_entries', 'plan_sessions', 'strength_exercises',
                        'health_history', 'metric_history'):
                try:
                    cur.execute(f'ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS user_id INTEGER DEFAULT 1')
                except Exception as e:
                    print(f'migrate_db {tbl} user_id:', e)
            try:
                cur.execute('ALTER TABLE health_history ADD COLUMN IF NOT EXISTS body_battery INTEGER')
            except Exception as e:
                print('migrate_db health_history body_battery:', e)
            try:
                # Hur passet faktiskt genomfördes (tempo, varv, puls, vikter)
                # jämfört med vad som var planerat — se session_analysis.py.
                cur.execute('ALTER TABLE plan_sessions ADD COLUMN IF NOT EXISTS execution JSONB')
            except Exception as e:
                print('migrate_db plan_sessions execution:', e)
            try:
                # Reps kvar i tanken (RIR) per set, valfritt. Styr hur mycket
                # nästa förslag höjer vikten — se strength_progression.py.
                cur.execute('ALTER TABLE strength_exercises ADD COLUMN IF NOT EXISTS rir REAL')
            except Exception as e:
                print('migrate_db strength_exercises rir:', e)
            try:
                # Planens ursprungliga text sparas när ett godkänt tempoförslag
                # skriver om den, så anpassningen går att utvärdera i efterhand.
                cur.execute('ALTER TABLE plan_sessions ADD COLUMN IF NOT EXISTS detail_original TEXT')
            except Exception as e:
                print('migrate_db plan_sessions detail_original:', e)
            try:
                # Föreslagna måltempon väntar här tills användaren godkänt dem —
                # inget skrivs till planen automatiskt. Se pace_progression.py.
                cur.execute('''CREATE TABLE IF NOT EXISTS plan_proposals (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER DEFAULT 1,
                    session_id INTEGER NOT NULL,
                    status TEXT DEFAULT 'pending',
                    kind TEXT,
                    old_detail TEXT,
                    new_detail TEXT,
                    old_pace_sec INTEGER,
                    new_pace_sec INTEGER,
                    validation TEXT,
                    reason TEXT,
                    rationale TEXT,
                    anchor JSONB,
                    created_at REAL,
                    decided_at REAL)''')
                cur.execute('''CREATE INDEX IF NOT EXISTS plan_proposals_pending_idx
                    ON plan_proposals (user_id, status)''')
            except Exception as e:
                print('migrate_db plan_proposals:', e)
            try:
                cur.execute('ALTER TABLE health_history ADD COLUMN IF NOT EXISTS stress_avg INTEGER')
            except Exception as e:
                print('migrate_db health_history stress_avg:', e)
            try:
                # Pass som atleten har tagit bort ur Trainyze. Garmin har dem kvar,
                # så synken hoppar över dem här i stället för att lägga in dem igen.
                cur.execute('''CREATE TABLE IF NOT EXISTS deleted_activities (
                    user_id INTEGER NOT NULL,
                    activity_id BIGINT NOT NULL,
                    deleted_at REAL,
                    PRIMARY KEY (user_id, activity_id))''')
            except Exception as e:
                print('migrate_db deleted_activities:', e)
            try:
                # Ett omdöme per genomfört pass, skrivet av synken när passet
                # först dyker upp — vad det kostade och när nästa kvalitetspass
                # tidigast bör ligga. Se strain_analysis.session_verdict.
                cur.execute('''CREATE TABLE IF NOT EXISTS session_verdicts (
                    activity_id BIGINT NOT NULL,
                    user_id INTEGER DEFAULT 1,
                    activity_date TEXT,
                    verdict JSONB,
                    created_at REAL,
                    PRIMARY KEY (activity_id, user_id))''')
                cur.execute('''CREATE INDEX IF NOT EXISTS session_verdicts_recent_idx
                    ON session_verdicts (user_id, activity_date DESC)''')
            except Exception as e:
                print('migrate_db session_verdicts:', e)
            try:
                # En rad per enhet. Endpoint är unik hos push-tjänsten, så den
                # duger som nyckel och gör om-prenumeration till en uppdatering
                # i stället för en dubblett.
                cur.execute('''CREATE TABLE IF NOT EXISTS push_subscriptions (
                    endpoint TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    p256dh TEXT NOT NULL,
                    auth TEXT NOT NULL,
                    created_at REAL,
                    last_ok REAL)''')
                cur.execute('''CREATE INDEX IF NOT EXISTS push_subscriptions_user_idx
                    ON push_subscriptions (user_id)''')
                # 'web' = webbsidan på /, 'app' = mobilappen på /app/. En notis
                # måste öppna samma app som prenumererade, annars hamnar man i
                # Safari i stället för i hemskärmsappen.
                cur.execute('''ALTER TABLE push_subscriptions
                    ADD COLUMN IF NOT EXISTS client TEXT NOT NULL DEFAULT 'web' ''')
                cur.execute('''ALTER TABLE push_subscriptions
                    ADD COLUMN IF NOT EXISTS language TEXT NOT NULL DEFAULT 'en' ''')
            except Exception as e:
                print('migrate_db push_subscriptions:', e)
            try:
                # När natten började och slutade, plus resten av stadiefördelningen.
                # Utan tiderna går läggdagsregelbundenhet inte att mäta alls.
                # readiness och hrv_component behövs för att CNS ur historiken ska
                # bli samma tal som det live-räknade.
                for column, kind in (('sleep_start', 'TEXT'), ('sleep_end', 'TEXT'),
                                     ('light_pct', 'INTEGER'), ('awake_pct', 'INTEGER'),
                                     ('hrv_component', 'INTEGER'),
                                     ('calories_total', 'INTEGER'), ('calories_active', 'INTEGER'),
                                     ('calories_bmr', 'INTEGER')):
                    cur.execute(f'ALTER TABLE health_history ADD COLUMN IF NOT EXISTS {column} {kind}')
            except Exception as e:
                print('migrate_db health_history sleep timing:', e)
            for tbl in ('health_history', 'metric_history'):
                try:
                    cur.execute(f'ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {tbl}_pkey')
                    cur.execute(f'ALTER TABLE {tbl} ADD PRIMARY KEY (date, user_id)')
                except Exception as e:
                    print(f'migrate_db {tbl} pk:', e)
            try:
                cur.execute('CREATE UNIQUE INDEX IF NOT EXISTS journal_entries_date_user_idx ON journal_entries (entry_date, user_id)')
            except Exception as e:
                print('migrate_db journal_entries unique:', e)
            # Engångsflytt av det tidigare hårdkodade målet till user_goals (ägaren).
            try:
                cur.execute('SELECT 1 FROM user_goals WHERE user_id=1')
                if not cur.fetchone():
                    cur.execute('''INSERT INTO user_goals
                        (user_id, goal_title, goal_deadline, current_best, secondary_goal, start_date, updated_at)
                        VALUES (1,%s,%s,%s,%s,%s,%s)''',
                        ('Halvmara under 1:20', '2026-10-10', '1:26:19 (Göteborgsvarvet)',
                         'Bygg en stark kropp — löpstyrka, överkropp, core, rörlighet',
                         '2026-05-27', time.time()))
            except Exception as e:
                print('migrate_db user_goals seed:', e)
        conn.commit()
    print('Databas: migrering klar')

if not APP_TESTING:
    try:
        setup_db()
        migrate_db()
    except Exception:
        logger.exception('Database initialization failed', extra={'event': 'database.initialize_failed'})

# --- Klimatsensorer: MQTT-prenumeration ---
# Rostern (vilka sensorer som *borde* finnas) kommer fran zigbee2mqtt sjalv via det
# retainade topicet bridge/devices. Utan den skulle en sensor som slutat skicka bara
# tystna ur listan i stallet for att flaggas som trasig - vilket ar precis vad som
# hande med Tempsensor_3, som lag nere i 44 dagar innan nagon markte det.
_sensor_roster = {}
_sensor_roster_lock = threading.Lock()
_mqtt_state = {'connected': False, 'last_error': None, 'last_message_at': None}


def _store_sensor_reading(sensor, payload):
    """Sparar en avlasning. Kastar aldrig - MQTT-traden far inte do av ett db-fel."""
    temperature = payload.get('temperature')
    humidity = payload.get('humidity')
    if temperature is None and humidity is None:
        return
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''INSERT INTO sensor_readings
                       (sensor, ts, temperature_c, humidity_pct, battery_pct, linkquality)
                       VALUES (%s, %s, %s, %s, %s, %s)''',
                    (sensor, datetime.now(timezone.utc), temperature, humidity,
                     payload.get('battery'), payload.get('linkquality')))
            conn.commit()
        _mqtt_state['last_message_at'] = time.time()
    except Exception:
        logger.exception('Could not store sensor reading',
                         extra={'event': 'climate.store_failed', 'sensor': sensor})


def _update_sensor_roster(payload):
    """bridge/devices -> {friendly_name: beskrivning} for alla end devices."""
    if not isinstance(payload, list):
        return
    roster = {}
    for device in payload:
        if not isinstance(device, dict) or device.get('type') == 'Coordinator':
            continue
        name = device.get('friendly_name')
        if not name:
            continue
        definition = device.get('definition') or {}
        roster[name] = {
            'model': definition.get('model'),
            'vendor': definition.get('vendor'),
            'description': definition.get('description'),
        }
    if roster:
        with _sensor_roster_lock:
            _sensor_roster.clear()
            _sensor_roster.update(roster)


def _on_mqtt_message(client, userdata, message):
    topic = message.topic
    try:
        payload = json.loads(message.payload.decode('utf-8'))
    except Exception:
        return
    prefix = f'{MQTT_BASE_TOPIC}/'
    if not topic.startswith(prefix):
        return
    name = topic[len(prefix):]
    if name == 'bridge/devices':
        _update_sensor_roster(payload)
        return
    if name.startswith('bridge/') or '/' in name:
        return
    if not isinstance(payload, dict):
        return
    # zigbee2mqtt aterpublicerar sitt cachade lage vid uppstart. De meddelandena
    # saknar linkquality (det satts forst av radiomottagningen), och att spara dem
    # skulle datera om gamla varden till nu och dolja att en sensor tystnat.
    if payload.get('linkquality') is None:
        return
    _store_sensor_reading(name, payload)


def _on_mqtt_connect(client, userdata, flags, reason_code, properties=None):
    ok = getattr(reason_code, 'is_failure', None)
    ok = (not ok) if ok is not None else (reason_code == 0)
    _mqtt_state['connected'] = bool(ok)
    if ok:
        client.subscribe([(f'{MQTT_BASE_TOPIC}/+', 0), (f'{MQTT_BASE_TOPIC}/bridge/devices', 0)])
        logger.info('MQTT connected', extra={'event': 'climate.mqtt_connected',
                                             'host': MQTT_HOST, 'port': MQTT_PORT})
    else:
        _mqtt_state['last_error'] = f'connect: {reason_code}'
        logger.warning('MQTT connect refused', extra={'event': 'climate.mqtt_refused',
                                                      'reason': str(reason_code)})


def _on_mqtt_disconnect(client, userdata, *args):
    _mqtt_state['connected'] = False
    logger.warning('MQTT disconnected', extra={'event': 'climate.mqtt_disconnected'})


def start_mqtt_listener():
    """Startar MQTT-lyssnaren i bakgrunden. Fel far aldrig stoppa dashboarden."""
    if not MQTT_ENABLED:
        return
    if mqtt_client is None:
        logger.warning('paho-mqtt not installed, climate readings disabled',
                       extra={'event': 'climate.mqtt_missing'})
        _mqtt_state['last_error'] = 'paho-mqtt saknas'
        return
    try:
        client = mqtt_client.Client(mqtt_client.CallbackAPIVersion.VERSION2,
                                    client_id=f'trainyze-{uuid.uuid4().hex[:8]}')
        if MQTT_USERNAME:
            client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
        client.on_connect = _on_mqtt_connect
        client.on_disconnect = _on_mqtt_disconnect
        client.on_message = _on_mqtt_message
        # loop_start ager reconnect sjalv, sa en omstartad broker laker av sig sjalv.
        client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
        client.loop_start()
        logger.info('MQTT listener started', extra={'event': 'climate.mqtt_starting',
                                                    'topic': f'{MQTT_BASE_TOPIC}/+'})
    except Exception as e:
        _mqtt_state['last_error'] = str(e)
        logger.exception('Could not start MQTT listener', extra={'event': 'climate.mqtt_failed'})


def _bedroom_temp_stats(hours):
    """(snitt, min, max) för sovrummet, eller None. Bara till AI-kontext."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT avg(temperature_c), min(temperature_c), max(temperature_c)
                    FROM sensor_readings
                    WHERE temperature_c IS NOT NULL
                      AND ts > now() - make_interval(hours => %s)''', (hours,))
                row = cur.fetchone()
        if not row or row[0] is None:
            return None
        return tuple(round(float(v), 1) for v in row)
    except Exception:
        return None


def _bedroom_temp_daily(days):
    """[(datum, dygnssnitt)] för sovrummet. Bara till AI-kontext."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT (ts AT TIME ZONE 'Europe/Stockholm')::date AS day,
                                      avg(temperature_c)
                    FROM sensor_readings
                    WHERE temperature_c IS NOT NULL
                      AND ts > now() - make_interval(days => %s)
                    GROUP BY day ORDER BY day''', (days,))
                return [(str(day), round(float(avg), 1)) for day, avg in cur.fetchall()]
    except Exception:
        return []


def purge_old_sensor_readings():
    """Haller sensortabellen liten. Tre sensorer var femte minut blir ~250k rader/ar."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM sensor_readings WHERE ts < now() - make_interval(days => %s)",
                            (CLIMATE_RETENTION_DAYS,))
            conn.commit()
    except Exception:
        logger.exception('Could not purge sensor readings', extra={'event': 'climate.purge_failed'})


if BACKGROUND_JOBS:
    start_mqtt_listener()

# --- Användarlager ---
# I drift bor användarna i databasen (seedas från .env första gången); .env USERS
# är därefter bara bootstrap-reserv. I tester (APP_TESTING) rörs aldrig databasen.
USER_STORE = None
if not APP_TESTING:
    try:
        USER_STORE = DbUserStore(db)
        USER_STORE.ensure_schema()
        if USER_STORE.seed_from_env(USERS):
            logger.info('Seeded users table from .env', extra={'event': 'users.seeded'})
    except Exception:
        USER_STORE = None
        logger.exception('User store unavailable, falling back to .env users',
                         extra={'event': 'users.store_failed'})
if USER_STORE is None:
    USER_STORE = MemoryUserStore(USERS)

def refresh_users():
    """Ladda om USERS-snapshotten från lagret (anropas efter varje ändring)."""
    global USERS
    USERS = USER_STORE.all()

refresh_users()

# AI-kontrollen har ett separat lager eftersom dess passkeys och jobb aldrig
# får blandas ihop med träningsassistentens vanliga chattdata.
AI_CONTROL_STORE = AiControlStore(None if APP_TESTING else db)
if not APP_TESTING:
    try:
        AI_CONTROL_STORE.ensure_schema()
    except Exception:
        logger.exception('AI control store unavailable', extra={'event': 'ai.store_failed'})

# Den adaptiva motorn sparar beslutsunderlag separat från själva planen. Under
# skuggläget kan vi därför utvärdera råden utan att något pass skrivs om.
ADAPTIVE_PLAN_STORE = AdaptivePlanStore(None if APP_TESTING else db)
if not APP_TESTING:
    try:
        ADAPTIVE_PLAN_STORE.ensure_schema()
    except Exception:
        logger.exception('Adaptive plan store unavailable', extra={'event': 'adaptive.store_failed'})

LIFESTYLE_STORE = LifestyleStore(None if APP_TESTING else db)
if not APP_TESTING:
    try:
        LIFESTYLE_STORE.ensure_schema()
    except Exception:
        logger.exception('Lifestyle store unavailable', extra={'event': 'lifestyle.store_failed'})

ACTIVITY_FEEDBACK_STORE = ActivityFeedbackStore(None if APP_TESTING else db)
if not APP_TESTING:
    try:
        ACTIVITY_FEEDBACK_STORE.ensure_schema()
    except Exception:
        logger.exception('Activity feedback store unavailable', extra={'event': 'activity_feedback.store_failed'})

# --- Garmin ---
# Token migration note for Pi: if Hugo's existing tokens are at ~/.garminconnect/,
# run: mv ~/.garminconnect ~/.garminconnect_bak && mkdir ~/.garminconnect && mv ~/.garminconnect_bak ~/.garminconnect/hugo
_garmin_clients = {}

def get_garmin(username=None):
    global _garmin_clients
    if username is None:
        username = uname()
    if username in _garmin_clients:
        return _garmin_clients[username]
    token_dir = str(Path.home() / '.garminconnect' / username)
    Path(token_dir).mkdir(parents=True, exist_ok=True)
    g = Garmin()
    try:
        g.login(tokenstore=token_dir)
    except Exception:
        # Fallback to legacy path for the first user (backward compat)
        first_user = list(USERS.keys())[0] if USERS else 'hugo'
        if username == first_user:
            g = Garmin()
            g.login(tokenstore=TOKEN_DIR)
        else:
            raise
    _garmin_clients[username] = g
    return g

def save_activities(activities, user_id=1):
    with db() as conn:
        with conn.cursor() as cur:
            for a in activities:
                try:
                    cur.execute('''INSERT INTO activities (id,name,date,type,distance,duration,avg_hr,raw,created_at,user_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (id) DO UPDATE SET raw=EXCLUDED.raw, name=EXCLUDED.name''',
                        (a.get('activityId'), a.get('activityName'), a.get('startTimeLocal'),
                         a.get('activityType', {}).get('typeKey'),
                         a.get('distance'), a.get('duration'), a.get('averageHR'),
                         json.dumps(a), time.time(), user_id))
                except Exception as e:
                    print('Spara aktivitet fel:', e)
        conn.commit()

def get_cache(key, user_id=1):
    prefixed = f'{user_id}:{key}'
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT value, updated_at FROM cache WHERE key=%s", (prefixed,))
            return cur.fetchone()

def set_cache(key, value, user_id=1):
    prefixed = f'{user_id}:{key}'
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''INSERT INTO cache (key, value, updated_at) VALUES (%s, %s, %s)
                ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at''',
                (prefixed, json.dumps(value), time.time()))
        conn.commit()

def clear_cache(*keys, user_id=1):
    prefixed = [f'{user_id}:{k}' for k in keys]
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cache WHERE key = ANY(%s)", (prefixed,))
        conn.commit()

# --- Auth ---
@app.before_request
def begin_request():
    flask_g.request_id = uuid.uuid4().hex
    flask_g.request_started = time.perf_counter()


def _request_id():
    return getattr(flask_g, 'request_id', '')


def _api_error(code, message, status, extra=None):
    payload = {'error': message, 'code': code, 'requestId': _request_id()}
    if extra:
        payload.update(extra)
    return jsonify(payload), status


def _server_error(error, event, status=500, code='internal_error',
                  message='Ett oväntat serverfel inträffade.', extra=None):
    logger.exception('Request failed', extra={
        'event': event,
        'request_id': _request_id(),
        'path': request.path,
        'method': request.method,
        'user_id': getattr(flask_g, 'uid', None),
    })
    return _api_error(code, message, status, extra=extra)


def _configured_session_user():
    username = session.get('username')
    user = USERS.get(username)
    if not user or session.get('user_id') != user['id']:
        return None, None
    return username, user


def _ensure_csrf_token():
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def _widget_token_hash(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _widget_token_from_request():
    authorization = request.headers.get('Authorization', '')
    if authorization.lower().startswith('bearer '):
        return authorization[7:].strip()
    return request.headers.get('X-Widget-Token', '').strip()


def _widget_token_user():
    token = _widget_token_from_request()
    if not token:
        return None, False
    if len(token) > 256 or not token.startswith('tdw_'):
        return None, True
    return USER_STORE.user_for_widget_token_hash(_widget_token_hash(token)), True


@app.before_request
def check_auth():
    if not request.path.startswith('/api/'):
        return
    if request.method == 'OPTIONS':
        return
    if request.path in (
        '/api/login', '/api/session', '/api/healthz', '/api/register',
        '/api/forgot-password', '/api/reset-password',
    ):
        return
    if request.method == 'GET' and request.path == '/api/verify-email':
        return
    if request.method == 'POST' and request.path == '/api/beta-signup':
        return
    if request.method == 'POST' and request.path in (
        '/api/water', '/api/ac/button/off', '/api/ac/button/auto-on',
        '/api/intervals/webhook',
    ):
        return  # Hardware/webhook endpoints authenticate with separate, scoped tokens.
    if request.path.startswith('/api/ai/agent/'):
        return  # G3-agenten verifieras med en separat, lång bearer-token i varje endpoint.

    if request.method == 'GET' and request.path in (
        '/api/ac/bedtime', '/api/weather/current', '/api/sleep-coach'
    ) and request.remote_addr in ('127.0.0.1', '::1'):
        return  # ac-keeper (same host) polls these for pre-cool scheduling.

    if request.method == 'GET' and request.path == '/api/widget/mobile':
        widget_user, token_supplied = _widget_token_user()
        if token_supplied:
            if not widget_user:
                return _api_error('invalid_widget_token', 'Widgettoken är ogiltig eller återkallad.', 401)
            flask_g.uid = widget_user['id']
            flask_g.uname = widget_user['username']
            flask_g.widget_auth = True
            return

    username, user = _configured_session_user()
    if not user:
        session.clear()
        return _api_error('authentication_required', 'Du behöver logga in igen.', 401)

    flask_g.uid = user['id']
    flask_g.uname = username
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        expected = session.get('csrf_token') or ''
        supplied = request.headers.get('X-CSRF-Token', '')
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            return _api_error('invalid_csrf_token', 'Säkerhetstoken saknas eller är ogiltig.', 403)


@app.after_request
def secure_response(response):
    request_id = _request_id()
    response.headers['X-Request-ID'] = request_id
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    geolocation = '(self)' if request.path in ('/app/', '/app/index.html') else '()'
    response.headers['Permissions-Policy'] = f'camera=(), microphone=(), geolocation={geolocation}, payment=()'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
        "script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https://tile.openstreetmap.org; "
        "connect-src 'self' https://tiles.openfreemap.org https://api.open-meteo.com https://archive-api.open-meteo.com; "
        "form-action 'self'"
    )
    if request.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
        response.vary.update(('Cookie', LANGUAGE_HEADER))
        mobile_language = request.headers.get(LANGUAGE_HEADER)
        if mobile_language is not None and response.is_json:
            language = app_language(mobile_language)
            if language == 'en':
                payload = response.get_json()
                translated = translate_api(payload, request.path, response.status_code)
                if translated != payload:
                    response.set_data(app.json.dumps(translated))
            response.headers['Content-Language'] = language
    elif request.path in (
        '/', '/index.html', '/landing.html', '/app.js', '/styles.css',
        '/landing.css', '/landing.js', '/ambient-fibers.js',
        # Service workers: en cachad gammal version kan styra notiserna i ett dygn.
        '/sw.js', '/app/sw.js',
    ):
        response.headers['Cache-Control'] = 'no-cache'
    if ENABLE_HSTS:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'

    started = getattr(flask_g, 'request_started', None)
    duration_ms = round((time.perf_counter() - started) * 1000, 1) if started else None
    if request.path != '/api/healthz':
        logger.info('request', extra={
            'event': 'http.request',
            'request_id': request_id,
            'method': request.method,
            'path': request.path,
            'status': response.status_code,
            'duration_ms': duration_ms,
            'user_id': getattr(flask_g, 'uid', None),
        })
    return response


@app.errorhandler(Exception)
def unhandled_error(error):
    if isinstance(error, HTTPException):
        return error
    logger.exception('Unhandled request error', extra={
        'event': 'http.unhandled_error',
        'request_id': _request_id(),
        'method': request.method,
        'path': request.path,
        'user_id': getattr(flask_g, 'uid', None),
    })
    if request.path.startswith('/api/'):
        return _api_error('internal_error', 'Ett oväntat serverfel inträffade.', 500)
    return 'Internal Server Error', 500


# --- Endpoints ---
@app.get('/api/healthz')
def healthz():
    return jsonify({'status': 'ok'})


@app.get('/api/session')
def auth_session():
    username, user = _configured_session_user()
    if not user:
        session.clear()
        return jsonify({'authenticated': False})
    return jsonify({
        'authenticated': True,
        'username': username,
        'userId': user['id'],
        'isAdmin': bool(user.get('is_admin')),
        'garminConnected': _garmin_connected(username),
        'stravaConfigured': _strava_configured(),
        'stravaConnected': _strava_connected(username),
        'stravaAthlete': _strava_profile(username).get('athleteName'),
        'premium': _premium_status(user['id']),
        'csrfToken': _ensure_csrf_token(),
    })


@app.post('/api/login')
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip()
    password = data.get('password')
    if not username:
        username = next(iter(USERS))
    if not isinstance(password, str) or not password or len(username) > 64 or len(password) > 1024:
        return _api_error('invalid_credentials', 'Fel användarnamn eller lösenord.', 401)

    ip_key = request.remote_addr or 'unknown'
    ip_allowed, ip_retry_after = LOGIN_IP_LIMITER.check(ip_key)
    if not ip_allowed:
        response, status = _api_error(
            'too_many_login_attempts',
            'För många inloggningsförsök från din adress. Vänta en stund och försök igen.',
            429,
        )
        response.headers['Retry-After'] = str(ip_retry_after)
        logger.warning('Login rate limited (IP-wide)', extra={
            'event': 'auth.rate_limited_ip',
            'request_id': _request_id(),
        })
        return response, status

    limiter_key = f'{request.remote_addr or "unknown"}:{username.lower()}'
    allowed, retry_after = LOGIN_LIMITER.check(limiter_key)
    if not allowed:
        response, status = _api_error(
            'too_many_login_attempts',
            'För många inloggningsförsök. Vänta en stund och försök igen.',
            429,
        )
        response.headers['Retry-After'] = str(retry_after)
        logger.warning('Login rate limited', extra={
            'event': 'auth.rate_limited',
            'request_id': _request_id(),
        })
        return response, status

    user = verify_user(USERS, username, password)
    if not user:
        LOGIN_IP_LIMITER.record_failure(ip_key)
        LOGIN_LIMITER.record_failure(limiter_key)
        logger.warning('Invalid login attempt', extra={
            'event': 'auth.login_failed',
            'request_id': _request_id(),
        })
        return _api_error('invalid_credentials', 'Fel användarnamn eller lösenord.', 401)

    if user.get('email') and not user.get('email_verified'):
        LOGIN_IP_LIMITER.record_failure(ip_key)
        LOGIN_LIMITER.record_failure(limiter_key)
        return _api_error(
            'email_not_verified',
            'Du behöver verifiera din e-postadress innan du kan logga in. Kolla din inkorg.',
            403,
        )

    LOGIN_IP_LIMITER.reset(ip_key)
    LOGIN_LIMITER.reset(limiter_key)
    session.clear()
    session.permanent = True
    session['username'] = username
    session['user_id'] = user['id']
    csrf_token = _ensure_csrf_token()
    logger.info('Login succeeded', extra={
        'event': 'auth.login_succeeded',
        'request_id': _request_id(),
        'user_id': user['id'],
    })
    return jsonify({
        'ok': True,
        'username': username,
        'userId': user['id'],
        'isAdmin': bool(user.get('is_admin')),
        'garminConnected': _garmin_connected(username),
        'stravaConfigured': _strava_configured(),
        'stravaConnected': _strava_connected(username),
        'stravaAthlete': _strava_profile(username).get('athleteName'),
        'premium': _premium_status(user['id']),
        'csrfToken': csrf_token,
    })


@app.post('/api/register')
def register():
    if USER_STORE is None:
        return _api_error('registration_unavailable', 'Registrering är inte tillgänglig just nu.', 503)

    ip_key = f'register:{request.remote_addr or "unknown"}'
    allowed, retry_after = REGISTER_LIMITER.check(ip_key)
    if not allowed:
        response, status = _api_error(
            'too_many_registrations',
            'För många registreringsförsök från din adress. Vänta en stund och försök igen.',
            429,
        )
        response.headers['Retry-After'] = str(retry_after)
        return response, status

    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip()
    email = str(data.get('email') or '').strip()
    password = data.get('password')
    if not isinstance(password, str):
        password = ''

    try:
        new_id, token = USER_STORE.create_pending(username, email, password)
    except DuplicateUserError as e:
        REGISTER_LIMITER.record_failure(ip_key)
        return _api_error('duplicate_user', str(e), 409)
    except UserStoreError as e:
        REGISTER_LIMITER.record_failure(ip_key)
        return _api_error('invalid_registration', str(e), 400)

    refresh_users()
    language = request.headers.get(LANGUAGE_HEADER)
    sent = _send_verification_email(email, username, token, app_language(language) if language is not None else None)
    logger.info('User registered', extra={
        'event': 'auth.registered', 'request_id': _request_id(),
        'user_id': new_id, 'mail_sent': sent,
    })
    if not sent:
        return _api_error(
            'mail_send_failed',
            'Kontot skapades men verifieringsmejlet kunde inte skickas. Kontakta ägaren.',
            502,
        )
    return jsonify({'ok': True, 'message': 'Kolla din inkorg för en verifieringslänk.'})


@app.get('/api/verify-email')
def verify_email():
    token = request.args.get('token', '')
    username = USER_STORE.verify_email_token(token) if USER_STORE else None
    if username:
        refresh_users()
    ok = bool(username)
    mobile = request.args.get('app') in ('en', 'sv')
    language = request.args['app'] if mobile else 'sv'
    title = 'E-post verifierad' if ok else 'Länken är ogiltig eller har gått ut'
    body = (
        f'Ditt konto <strong>{escape(username)}</strong> är nu aktiverat. Du kan logga in.'
        if ok else
        'Länken har redan använts, gått ut, eller är felaktig. Registrera dig igen om det behövs.'
    )
    link_text = 'Gå till Trainyze'
    if language == 'en':
        title = 'Email verified' if ok else 'This link is invalid or has expired'
        body = (f'Your account <strong>{escape(username)}</strong> is active. You can now log in.'
                if ok else 'This link has already been used, has expired or is invalid. Register again if needed.')
        link_text = 'Open Trainyze'
    destination = PUBLIC_BASE_URL.rstrip('/') + ('/app/' if mobile else '/')
    html = f'''<!doctype html><html lang="{language}"><head><meta charset="utf-8">
      <title>{title}</title>
      <style>body{{font-family:sans-serif;background:#0D0F14;color:#E5E7EB;
        display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;}}
        .card{{background:#161A22;border:1px solid rgba(255,255,255,0.08);border-radius:16px;
        padding:32px;max-width:420px;text-align:center;}}
        a{{color:#C8F135;}}</style></head>
      <body><div class="card"><h2>{title}</h2><p>{body}</p>
      <p><a href="{escape(destination)}">{link_text}</a></p></div></body></html>'''
    return html, 200 if ok else 400


_BETA_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


@app.post('/api/beta-signup')
def beta_signup():
    ip_key = f'beta:{request.remote_addr or "unknown"}'
    allowed, retry_after = BETA_SIGNUP_LIMITER.check(ip_key)
    if not allowed:
        response, status = _api_error(
            'too_many_beta_signups',
            'För många ansökningar från din adress. Vänta en stund och försök igen.',
            429,
        )
        response.headers['Retry-After'] = str(retry_after)
        return response, status

    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    email = str(data.get('email') or '').strip()
    watch = str(data.get('watch') or '').strip()[:80]
    goal = str(data.get('goal') or '').strip()[:80]
    note = str(data.get('note') or '').strip()[:400]
    lang = 'en' if str(data.get('lang') or '').strip().lower() == 'en' else 'sv'

    if not name or len(name) > 80:
        return _api_error('invalid_beta_name', 'Ange ditt namn (max 80 tecken).', 400)
    if not email or len(email) > 160 or not _BETA_EMAIL_RE.fullmatch(email):
        return _api_error('invalid_beta_email', 'Ange en giltig e-postadress.', 400)

    BETA_SIGNUP_LIMITER.record_failure(ip_key)
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''INSERT INTO beta_signups (name, email, watch, goal, note, lang, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)''',
                    (name, email, watch, goal, note, lang, time.time()),
                )
            conn.commit()
    except Exception as exc:
        return _server_error(exc, 'beta.signup_failed', message='Ansökan kunde inte sparas just nu.')

    logger.info('Beta signup received', extra={
        'event': 'beta.signup', 'request_id': _request_id(),
        'watch': watch, 'goal': goal,
    })
    return jsonify({'ok': True}), 201


@app.get('/api/admin/beta-signups')
def admin_beta_signups():
    if uid() != 1:
        return _api_error('forbidden', 'Endast administratören kan se betaansökningar.', 403)
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    '''SELECT id, name, email, watch, goal, note, lang, created_at
                       FROM beta_signups ORDER BY created_at DESC LIMIT 200'''
                )
                rows = [dict(r) for r in cur.fetchall()]
        return jsonify({'signups': rows})
    except Exception as exc:
        return _server_error(exc, 'beta.list_failed', message='Kunde inte hämta betaansökningar.')


@app.post('/api/forgot-password')
def forgot_password():
    generic_response = jsonify({
        'ok': True,
        'message': 'Om kontot finns har vi skickat en länk för att återställa lösenordet.',
    })
    if USER_STORE is None:
        return generic_response

    ip_key = f'forgot-password:{request.remote_addr or "unknown"}'
    allowed, retry_after = FORGOT_PASSWORD_LIMITER.check(ip_key)
    if not allowed:
        response, status = _api_error(
            'too_many_requests',
            'För många förfrågningar från din adress. Vänta en stund och försök igen.',
            429,
        )
        response.headers['Retry-After'] = str(retry_after)
        return response, status
    FORGOT_PASSWORD_LIMITER.record_failure(ip_key)

    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip()
    result = USER_STORE.create_password_reset_token(email)
    if result:
        username, token = result
        language = request.headers.get(LANGUAGE_HEADER)
        sent = _send_password_reset_email(email, username, token, app_language(language) if language is not None else None)
        logger.info('Password reset requested', extra={
            'event': 'auth.password_reset_requested', 'request_id': _request_id(), 'mail_sent': sent,
        })
    return generic_response


@app.post('/api/reset-password')
def reset_password():
    if USER_STORE is None:
        return _api_error('registration_unavailable', 'Kontohantering är inte tillgänglig just nu.', 503)

    data = request.get_json(silent=True) or {}
    token = str(data.get('token') or '')
    password = data.get('password')
    if not isinstance(password, str):
        password = ''
    if not token:
        return _api_error('invalid_reset_token', 'Länken är ogiltig eller har gått ut.', 400)

    try:
        username = USER_STORE.reset_password_with_token(token, password)
    except UserStoreError as e:
        return _api_error('invalid_registration', str(e), 400)

    if not username:
        return _api_error('invalid_reset_token', 'Länken är ogiltig eller har gått ut.', 400)

    refresh_users()
    logger.info('Password reset completed', extra={
        'event': 'auth.password_reset_completed', 'request_id': _request_id(),
    })
    return jsonify({'ok': True, 'message': 'Lösenordet har återställts. Du kan nu logga in.'})


@app.post('/api/logout')
def logout():
    session.clear()
    return jsonify({'ok': True})


@app.post('/api/widget/token')
def create_widget_token():
    token = 'tdw_' + secrets.token_urlsafe(32)
    if not USER_STORE.set_widget_token_hash(uid(), _widget_token_hash(token)):
        return _api_error('user_not_found', 'Användaren kunde inte hittas.', 404)
    logger.info('Widget token rotated', extra={
        'event': 'widget.token_rotated',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True, 'token': token})


@app.delete('/api/widget/token')
def revoke_widget_token():
    if not USER_STORE.set_widget_token_hash(uid(), None):
        return _api_error('user_not_found', 'Användaren kunde inte hittas.', 404)
    logger.info('Widget token revoked', extra={
        'event': 'widget.token_revoked',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True})


# --- Användarhantering (admin) ---
def _current_is_admin():
    user = USERS.get(uname())
    return bool(user and user.get('is_admin'))


# --- Ägarens fjärrstyrda utvecklingsagent ----------------------------------
def _ai_owner_error(require_enabled=True):
    if uid() != 1 or not _current_is_admin():
        return _api_error('forbidden', 'Endast Trainyzes ägare har åtkomst.', 403)
    if require_enabled and not AI_CONTROL_ENABLED:
        return _api_error('ai_control_disabled', 'AI-kontrollen är inte aktiverad på servern.', 503)
    if not WEBAUTHN_AVAILABLE:
        return _api_error('webauthn_unavailable', 'Passkey-stödet saknas på servern.', 503)
    return None


def _ai_is_unlocked(now=None):
    now = time.time() if now is None else now
    verified_at = float(session.get('ai_verified_at') or 0)
    return verified_at > 0 and now - verified_at <= AI_STEP_UP_TTL_SECONDS


def _ai_secret_configured(value):
    value = str(value or '')
    return len(value) >= 32 and not value.lower().startswith(('replace-', 'change-', 'example-'))


def _ai_unlock_error():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    if not _ai_is_unlocked():
        return _api_error('passkey_required', 'Verifiera dig med Face ID för att fortsätta.', 403)
    return None


def _b64url(value):
    return base64.urlsafe_b64encode(bytes(value)).rstrip(b'=').decode('ascii')


def _pop_passkey_challenge(name):
    encoded = session.pop(name, None)
    expires = float(session.pop(f'{name}_expires', 0) or 0)
    if not encoded or expires < time.time():
        return None
    try:
        return base64url_to_bytes(encoded)
    except Exception:
        return None


def _store_passkey_challenge(name, challenge):
    session[name] = _b64url(challenge)
    session[f'{name}_expires'] = time.time() + 300


def _agent_auth_error():
    if not AI_CONTROL_ENABLED:
        return _api_error('ai_control_disabled', 'AI-kontrollen är inte aktiverad.', 503)
    authorization = request.headers.get('Authorization', '')
    supplied = authorization[7:].strip() if authorization.lower().startswith('bearer ') else ''
    if not _ai_secret_configured(AI_AGENT_TOKEN):
        return _api_error('agent_unavailable', 'G3-agenten är inte konfigurerad.', 503)
    if not supplied or not hmac.compare_digest(AI_AGENT_TOKEN, supplied):
        return _api_error('invalid_agent_token', 'Ogiltig agenttoken.', 401)
    return None


@app.get('/api/ai/status')
def ai_control_status():
    owner_error = _ai_owner_error(require_enabled=False)
    if owner_error and owner_error[1] == 403:
        return owner_error
    credentials = AI_CONTROL_STORE.credentials_for_user(uid()) if WEBAUTHN_AVAILABLE else []
    unlocked = AI_CONTROL_ENABLED and WEBAUTHN_AVAILABLE and _ai_is_unlocked()
    verified_at = float(session.get('ai_verified_at') or 0)
    return jsonify({
        'enabled': AI_CONTROL_ENABLED,
        'webauthnAvailable': WEBAUTHN_AVAILABLE,
        'configured': bool(credentials),
        'credentialCount': len(credentials),
        'registrationAllowed': bool(
            AI_CONTROL_ENABLED and WEBAUTHN_AVAILABLE and
            ((_ai_is_unlocked() and credentials) or
             (not credentials and _ai_secret_configured(AI_PASSKEY_BOOTSTRAP_TOKEN)))
        ),
        'unlocked': unlocked,
        'unlockedUntil': verified_at + AI_STEP_UP_TTL_SECONDS if unlocked else None,
        'agentConfigured': _ai_secret_configured(AI_AGENT_TOKEN),
        'rpId': AI_RP_ID,
    })


@app.post('/api/ai/passkeys/register/options')
def ai_passkey_registration_options():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    credentials = AI_CONTROL_STORE.credentials_for_user(uid())
    if credentials:
        if not _ai_is_unlocked():
            return _api_error('passkey_required', 'Verifiera befintlig passkey först.', 403)
    else:
        supplied = str((request.get_json(silent=True) or {}).get('bootstrapToken') or '')
        if not _ai_secret_configured(AI_PASSKEY_BOOTSTRAP_TOKEN):
            return _api_error('bootstrap_unavailable', 'Bootstrap-token saknas på servern.', 503)
        if not supplied or not hmac.compare_digest(AI_PASSKEY_BOOTSTRAP_TOKEN, supplied):
            return _api_error('invalid_bootstrap_token', 'Bootstrap-koden är ogiltig.', 403)

    options = generate_registration_options(
        rp_id=AI_RP_ID,
        rp_name='Trainyze AI Control',
        user_id=f'trainyze-owner:{uid()}'.encode('utf-8'),
        user_name=uname(),
        user_display_name='Trainyze ägare',
        timeout=60000,
        exclude_credentials=[PublicKeyCredentialDescriptor(id=value['credential_id'])
                             for value in credentials],
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    _store_passkey_challenge('ai_registration_challenge', options.challenge)
    session['ai_registration_authorized'] = True
    return app.response_class(options_to_json(options), mimetype='application/json')


@app.post('/api/ai/passkeys/register/verify')
def ai_passkey_registration_verify():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    challenge = _pop_passkey_challenge('ai_registration_challenge')
    authorized = bool(session.pop('ai_registration_authorized', False))
    if not challenge or not authorized:
        return _api_error('passkey_challenge_expired', 'Registreringen har gått ut. Försök igen.', 400)
    data = request.get_json(silent=True) or {}
    credential = data.get('credential')
    if not isinstance(credential, dict):
        return _api_error('invalid_passkey_response', 'Passkey-svaret saknas.', 400)
    try:
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=AI_RP_ID,
            expected_origin=AI_ORIGIN,
            require_user_verification=True,
        )
        transports = ((credential.get('response') or {}).get('transports') or [])
        AI_CONTROL_STORE.add_credential(
            uid(), verification.credential_id, verification.credential_public_key,
            verification.sign_count, transports=transports,
            label=str(data.get('label') or 'Face ID')[:80],
        )
    except Exception:
        logger.warning('Passkey registration failed', extra={
            'event': 'ai.passkey_registration_failed', 'request_id': _request_id(),
            'user_id': uid(),
        })
        return _api_error('invalid_passkey_response', 'Passkeyn kunde inte verifieras.', 400)
    session['ai_verified_at'] = time.time()
    logger.info('AI passkey registered', extra={
        'event': 'ai.passkey_registered', 'request_id': _request_id(), 'user_id': uid(),
    })
    return jsonify({'ok': True, 'unlockedForSeconds': AI_STEP_UP_TTL_SECONDS})


@app.post('/api/ai/passkeys/auth/options')
def ai_passkey_authentication_options():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    credentials = AI_CONTROL_STORE.credentials_for_user(uid())
    if not credentials:
        return _api_error('passkey_not_configured', 'Ingen passkey är registrerad.', 409)
    options = generate_authentication_options(
        rp_id=AI_RP_ID,
        timeout=60000,
        allow_credentials=[PublicKeyCredentialDescriptor(id=value['credential_id'])
                           for value in credentials],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _store_passkey_challenge('ai_authentication_challenge', options.challenge)
    return app.response_class(options_to_json(options), mimetype='application/json')


@app.post('/api/ai/passkeys/auth/verify')
def ai_passkey_authentication_verify():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    challenge = _pop_passkey_challenge('ai_authentication_challenge')
    if not challenge:
        return _api_error('passkey_challenge_expired', 'Verifieringen har gått ut. Försök igen.', 400)
    credential = (request.get_json(silent=True) or {}).get('credential')
    if not isinstance(credential, dict):
        return _api_error('invalid_passkey_response', 'Passkey-svaret saknas.', 400)
    try:
        credential_id = base64url_to_bytes(str(credential.get('rawId') or credential.get('id') or ''))
        stored = AI_CONTROL_STORE.credential(credential_id)
        if not stored or stored['user_id'] != uid():
            raise ValueError('Unknown credential')
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=AI_RP_ID,
            expected_origin=AI_ORIGIN,
            credential_public_key=stored['public_key'],
            credential_current_sign_count=stored['sign_count'],
            require_user_verification=True,
        )
        AI_CONTROL_STORE.update_credential_counter(credential_id, verification.new_sign_count)
    except Exception:
        logger.warning('Passkey authentication failed', extra={
            'event': 'ai.passkey_authentication_failed', 'request_id': _request_id(),
            'user_id': uid(),
        })
        return _api_error('invalid_passkey_response', 'Face ID-verifieringen misslyckades.', 403)
    session['ai_verified_at'] = time.time()
    logger.info('AI control unlocked', extra={
        'event': 'ai.unlocked', 'request_id': _request_id(), 'user_id': uid(),
    })
    return jsonify({'ok': True, 'unlockedForSeconds': AI_STEP_UP_TTL_SECONDS})


@app.post('/api/ai/lock')
def ai_control_lock():
    owner_error = _ai_owner_error()
    if owner_error:
        return owner_error
    session.pop('ai_verified_at', None)
    return jsonify({'ok': True})


@app.get('/api/ai/jobs')
def ai_jobs_list():
    unlock_error = _ai_unlock_error()
    if unlock_error:
        return unlock_error
    return jsonify({'jobs': AI_CONTROL_STORE.list_jobs(uid())})


@app.post('/api/ai/jobs')
def ai_jobs_create():
    unlock_error = _ai_unlock_error()
    if unlock_error:
        return unlock_error
    prompt = str((request.get_json(silent=True) or {}).get('prompt') or '').strip()
    if not prompt or len(prompt) > 4000:
        return _api_error('invalid_prompt', 'Instruktionen måste vara 1–4000 tecken.', 400)
    provider = 'codex'
    if prompt.startswith('/'):
        command, _, instruction = prompt.partition(' ')
        provider = command[1:].lower()
        if provider not in ('codex', 'claude'):
            return _api_error(
                'invalid_ai_provider', 'Börja med /codex eller /claude.', 400,
            )
        prompt = instruction.strip()
        if not prompt:
            return _api_error('invalid_prompt', 'Skriv en instruktion efter AI-valet.', 400)
    job = AI_CONTROL_STORE.create_job(uid(), prompt, provider=provider)
    logger.info('AI job queued', extra={
        'event': 'ai.job_queued', 'request_id': _request_id(), 'user_id': uid(),
        'job_id': job['id'], 'provider': provider,
    })
    return jsonify({'job': job}), 201


@app.get('/api/ai/jobs/<uuid:job_id>')
def ai_job_detail(job_id):
    unlock_error = _ai_unlock_error()
    if unlock_error:
        return unlock_error
    job = AI_CONTROL_STORE.get_job(str(job_id), uid())
    if not job:
        return _api_error('job_not_found', 'Uppdraget finns inte.', 404)
    return jsonify({'job': job})


@app.post('/api/ai/jobs/<uuid:job_id>/cancel')
def ai_job_cancel(job_id):
    unlock_error = _ai_unlock_error()
    if unlock_error:
        return unlock_error
    job = AI_CONTROL_STORE.get_job(str(job_id), uid())
    if not job:
        return _api_error('job_not_found', 'Uppdraget finns inte.', 404)
    if job['status'] != 'pending':
        return _api_error('job_already_started', 'Uppdraget har redan startat.', 409)
    AI_CONTROL_STORE.finish_job(str(job_id), 'cancelled')
    return jsonify({'ok': True})


@app.post('/api/ai/agent/jobs/next')
def ai_agent_next_job():
    auth_error = _agent_auth_error()
    if auth_error:
        return auth_error
    data = request.get_json(silent=True) or {}
    job = AI_CONTROL_STORE.claim_next(str(data.get('agentId') or 'g3'))
    return jsonify({'job': job})


@app.post('/api/ai/agent/jobs/<uuid:job_id>/events')
def ai_agent_job_event(job_id):
    auth_error = _agent_auth_error()
    if auth_error:
        return auth_error
    data = request.get_json(silent=True) or {}
    if not AI_CONTROL_STORE.append_event(str(job_id), data.get('kind'), data.get('message')):
        return _api_error('job_not_found', 'Uppdraget finns inte.', 404)
    return jsonify({'ok': True})


@app.post('/api/ai/agent/jobs/<uuid:job_id>/finish')
def ai_agent_finish_job(job_id):
    auth_error = _agent_auth_error()
    if auth_error:
        return auth_error
    data = request.get_json(silent=True) or {}
    status = str(data.get('status') or '')
    if status not in ('completed', 'failed'):
        return _api_error('invalid_job_status', 'Ogiltig jobbstatus.', 400)
    if not AI_CONTROL_STORE.finish_job(
            str(job_id), status, result=data.get('result'), error=data.get('error')):
        return _api_error('job_not_found', 'Uppdraget finns inte eller är redan klart.', 404)
    logger.info('AI job finished', extra={
        'event': 'ai.job_finished', 'request_id': _request_id(),
        'job_id': str(job_id), 'status': status,
    })
    return jsonify({'ok': True})


def _garmin_token_dir(username):
    return Path.home() / '.garminconnect' / username


def _garmin_connected(username):
    token_dir = _garmin_token_dir(username)
    try:
        if token_dir.is_dir() and any(token_dir.iterdir()):
            return True
    except OSError:
        pass
    # Första användarens tokens kan ligga kvar på legacy-platsen (rotkatalogen),
    # samma fallback som get_garmin använder.
    if username == next(iter(USERS), None):
        try:
            return (Path(TOKEN_DIR) / 'garmin_tokens.json').is_file()
        except OSError:
            return False
    return False


# --- Strava OAuth (per användare) ---
STRAVA_STATE_TTL_SECONDS = 10 * 60
_TESTING_STRAVA_STATES = {}
_strava_token_lock = threading.Lock()


def _strava_configured():
    return bool(STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET and STRAVA_REDIRECT_URI)


def _strava_token_path(username):
    return STRAVA_TOKEN_ROOT / f'{username}.json'


def _read_strava_tokens(username):
    try:
        payload = json.loads(_strava_token_path(username).read_text(encoding='utf-8'))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def _save_strava_tokens(username, payload):
    STRAVA_TOKEN_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _strava_token_path(username)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload), encoding='utf-8')
    temporary.chmod(0o600)
    temporary.replace(path)


def _strava_connected(username):
    payload = _read_strava_tokens(username)
    return bool(payload and payload.get('refresh_token'))


def _strava_profile(username):
    payload = _read_strava_tokens(username) or {}
    athlete = payload.get('athlete') or {}
    name = ' '.join(filter(None, (athlete.get('firstname'), athlete.get('lastname')))).strip()
    return {
        'connected': bool(payload.get('refresh_token')),
        'athleteId': athlete.get('id'),
        'athleteName': name or None,
        'scope': payload.get('scope') or '',
    }


def _strava_access_token(username):
    with _strava_token_lock:
        payload = _read_strava_tokens(username)
        if not payload or not payload.get('refresh_token'):
            raise strava_integration.StravaError('Strava är inte anslutet.')
        if float(payload.get('expires_at') or 0) > time.time() + 3600 \
                and payload.get('access_token'):
            return payload['access_token']
        refreshed = strava_integration.refresh_access_token(
            STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, payload['refresh_token'])
        refreshed['athlete'] = payload.get('athlete') or {}
        refreshed['scope'] = refreshed.get('scope') or payload.get('scope') or ''
        _save_strava_tokens(username, refreshed)
        return refreshed['access_token']


def _create_strava_state(user_id):
    state = secrets.token_urlsafe(32)
    digest = hashlib.sha256(state.encode('utf-8')).hexdigest()
    now = time.time()
    if APP_TESTING:
        _TESTING_STRAVA_STATES[digest] = (user_id, now)
        return state
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM strava_oauth_states WHERE created_at < %s',
                        (now - STRAVA_STATE_TTL_SECONDS,))
            cur.execute('INSERT INTO strava_oauth_states (state_hash,user_id,created_at) '
                        'VALUES (%s,%s,%s)', (digest, user_id, now))
        conn.commit()
    return state


def _consume_strava_state(state):
    if not state or len(state) > 256:
        return None
    digest = hashlib.sha256(state.encode('utf-8')).hexdigest()
    if APP_TESTING:
        entry = _TESTING_STRAVA_STATES.pop(digest, None)
        return entry[0] if entry and time.time() - entry[1] <= STRAVA_STATE_TTL_SECONDS else None
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM strava_oauth_states WHERE state_hash=%s '
                        'RETURNING user_id,created_at', (digest,))
            row = cur.fetchone()
        conn.commit()
    return row[0] if row and time.time() - row[1] <= STRAVA_STATE_TTL_SECONDS else None


def _strava_username_for_user_id(user_id):
    return next((name for name, user in USERS.items() if user.get('id') == user_id), None)


STRAVA_HISTORY_KEY = 'strava:history:v1'
STRAVA_HISTORY_DAYS = 365
STRAVA_HISTORY_TTL = 15 * 60


def _strava_history(username, force=False, allow_fetch=True):
    """Användarens Strava-aktiviteter senaste året, äldst först.

    Första gången hämtas hela året sida för sida; därefter bara det som
    tillkommit sedan senaste passet (med två dagars marginal för pass som
    laddats upp sent). Kommer ett nytt löppass räknas prognosen om."""
    user_id = USERS[username]['id']
    cached = get_cache(STRAVA_HISTORY_KEY, user_id)
    stored = cached[0] if cached and isinstance(cached[0], list) else []
    if not allow_fetch or (cached and not force and time.time() - cached[1] < STRAVA_HISTORY_TTL):
        return stored
    oldest = time.time() - STRAVA_HISTORY_DAYS * 86400
    after = oldest
    if stored:
        latest = max(str(a.get('startTimeLocal') or '') for a in stored)
        try:
            after = max(oldest, datetime.fromisoformat(latest[:19]).timestamp() - 2 * 86400)
        except ValueError:
            pass
    token = _strava_access_token(username)
    fetched = [strava_integration.normalize_summary(a) for a in
               strava_integration.athlete_activities_since(token, after)]
    by_id = {a['activityId']: a for a in stored}
    known = set(by_id)
    by_id.update({a['activityId']: a for a in fetched})
    cutoff = datetime.fromtimestamp(oldest).date().isoformat()
    history = sorted((a for a in by_id.values() if str(a.get('startTimeLocal') or '')[:10] >= cutoff),
                     key=lambda a: str(a.get('startTimeLocal') or ''))
    set_cache(STRAVA_HISTORY_KEY, history, user_id)
    new_runs = [a for a in fetched if a['activityId'] not in known
                and 'run' in str((a.get('activityType') or {}).get('typeKey') or '')]
    if new_runs and not APP_TESTING:
        try:
            refresh_race_prediction_async(user_id, username)
        except Exception:
            logger.exception('Race prediction refresh could not start', extra={
                'event': 'race_predictor.refresh_start_failed', 'user_id': user_id})
    return history


def _strava_activities(username, days=120, force=False):
    cutoff = (datetime.now(LOCAL_TZ).date() - timedelta(days=days)).isoformat()
    return [a for a in _strava_history(username, force=force)
            if str(a.get('startTimeLocal') or '')[:10] >= cutoff]


@app.get('/api/users')
def list_users():
    if not _current_is_admin():
        return _api_error('forbidden', 'Endast administratören kan hantera användare.', 403)
    return jsonify({'users': [
        {
            'id': rec['id'],
            'username': username,
            'isAdmin': bool(rec.get('is_admin')),
            'garminConnected': _garmin_connected(username),
            'stravaConnected': _strava_connected(username),
        }
        for username, rec in sorted(USERS.items(), key=lambda item: item[1]['id'])
    ]})


@app.post('/api/users')
def create_user():
    if not _current_is_admin():
        return _api_error('forbidden', 'Endast administratören kan hantera användare.', 403)
    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip()
    password = data.get('password')
    try:
        new_id = USER_STORE.create(username, password)
    except DuplicateUserError as exc:
        return _api_error('duplicate_username', str(exc), 409)
    except UserStoreError as exc:
        return _api_error('invalid_user', str(exc), 400)
    refresh_users()
    logger.info('User created', extra={
        'event': 'users.created',
        'request_id': _request_id(),
        'user_id': uid(),
        'created_user_id': new_id,
    })
    return jsonify({'ok': True, 'id': new_id, 'username': username}), 201


@app.delete('/api/users/<int:user_id>')
def delete_user(user_id):
    if not _current_is_admin():
        return _api_error('forbidden', 'Endast administratören kan hantera användare.', 403)
    if user_id == uid():
        return _api_error('cannot_delete_self', 'Du kan inte ta bort ditt eget konto.', 400)
    target = next((rec for rec in USERS.values() if rec['id'] == user_id), None)
    if not target:
        return _api_error('user_not_found', 'Användaren finns inte.', 404)
    if target.get('is_admin'):
        return _api_error('cannot_delete_admin', 'Administratörskontot kan inte tas bort.', 400)
    USER_STORE.delete(user_id)
    refresh_users()
    logger.info('User deleted', extra={
        'event': 'users.deleted',
        'request_id': _request_id(),
        'user_id': uid(),
        'deleted_user_id': user_id,
    })
    return jsonify({'ok': True})


# --- Garmin-koppling (per användare) ---
# Inloggningen sker med return_on_mfa=True: kräver Garmin en engångskod ligger
# MFA-tillståndet kvar på klientobjektet, som parkeras här tills koden kommer in.
GARMIN_CONNECT_LIMITER = LoginRateLimiter(max_attempts=5, window_seconds=900)
GARMIN_MFA_TTL_SECONDS = 300
_pending_garmin_mfa = {}
_pending_garmin_lock = threading.Lock()


def _prune_pending_garmin(now=None):
    now = time.time() if now is None else now
    for state_id in list(_pending_garmin_mfa):
        if now - _pending_garmin_mfa[state_id]['created'] > GARMIN_MFA_TTL_SECONDS:
            del _pending_garmin_mfa[state_id]


def _save_garmin_tokens(garmin_client, username):
    garmin_client.client.dump(str(_garmin_token_dir(username)))
    _garmin_clients.pop(username, None)
    if not APP_TESTING:
        threading.Thread(target=_initial_garmin_sync, args=(username,), daemon=True).start()


def _initial_garmin_sync(username):
    """Första hämtningen efter koppling — aktiviteter + historik i bakgrunden."""
    user_id = USERS.get(username, {}).get('id')
    if user_id is None:
        return
    try:
        run_sync(username=username, user_id=user_id)
    except Exception as e:
        print(f'Initial Garmin-synk ({username}) aktiviteter:', e)
    try:
        collect_health_history(14, username=username)
        collect_metric_history(45, username=username)
    except Exception as e:
        print(f'Initial Garmin-synk ({username}) historik:', e)


@app.post('/api/garmin/connect')
def garmin_connect():
    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip()
    password = data.get('password')
    if not email or '@' not in email or len(email) > 254 \
            or not isinstance(password, str) or not password or len(password) > 1024:
        return _api_error('invalid_garmin_credentials', 'Ange e-post och lösenord för Garmin Connect.', 400)

    limiter_key = f'garmin-connect:{uid()}'
    allowed, retry_after = GARMIN_CONNECT_LIMITER.check(limiter_key)
    if not allowed:
        response, status = _api_error(
            'too_many_attempts', 'För många försök. Vänta en stund och försök igen.', 429)
        response.headers['Retry-After'] = str(retry_after)
        return response, status

    garmin_client = Garmin(email=email, password=password, return_on_mfa=True)
    try:
        status_flag, _ = garmin_client.login()
    except Exception:
        GARMIN_CONNECT_LIMITER.record_failure(limiter_key)
        logger.warning('Garmin connect failed', extra={
            'event': 'garmin.connect_failed',
            'request_id': _request_id(),
            'user_id': uid(),
        })
        # 400, inte 401 — frontendens fetch-interceptor tolkar 401 som utgången session.
        return _api_error(
            'garmin_login_failed',
            'Garmin godkände inte inloggningen. Kontrollera e-post och lösenord.', 400)

    if status_flag == 'needs_mfa':
        state_id = secrets.token_urlsafe(24)
        with _pending_garmin_lock:
            _prune_pending_garmin()
            _pending_garmin_mfa[state_id] = {
                'garmin': garmin_client,
                'username': uname(),
                'created': time.time(),
            }
        logger.info('Garmin MFA required', extra={
            'event': 'garmin.mfa_required',
            'request_id': _request_id(),
            'user_id': uid(),
        })
        return jsonify({'ok': True, 'mfaRequired': True, 'stateId': state_id})

    GARMIN_CONNECT_LIMITER.reset(limiter_key)
    _save_garmin_tokens(garmin_client, uname())
    logger.info('Garmin connected', extra={
        'event': 'garmin.connected',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True, 'mfaRequired': False, 'connected': True})


@app.post('/api/garmin/mfa')
def garmin_mfa():
    data = request.get_json(silent=True) or {}
    state_id = str(data.get('stateId') or '')
    code = str(data.get('code') or '').strip()
    if not state_id or not code or len(code) > 16:
        return _api_error('invalid_mfa_request', 'Ange engångskoden från Garmin.', 400)
    with _pending_garmin_lock:
        _prune_pending_garmin()
        entry = _pending_garmin_mfa.get(state_id)
        if entry and entry['username'] == uname():
            del _pending_garmin_mfa[state_id]
        else:
            entry = None
    if not entry:
        return _api_error(
            'mfa_state_expired',
            'Kopplingsförsöket har gått ut — börja om med e-post och lösenord.', 410)
    try:
        entry['garmin'].resume_login(None, code)
    except Exception:
        logger.warning('Garmin MFA failed', extra={
            'event': 'garmin.mfa_failed',
            'request_id': _request_id(),
            'user_id': uid(),
        })
        return _api_error(
            'invalid_mfa_code',
            'Garmin godkände inte koden — börja om med e-post och lösenord.', 400)
    GARMIN_CONNECT_LIMITER.reset(f'garmin-connect:{uid()}')
    _save_garmin_tokens(entry['garmin'], uname())
    logger.info('Garmin connected', extra={
        'event': 'garmin.connected',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True, 'connected': True})


# --- Mål per användare ---
# I tester (APP_TESTING) bor målen i minnet, i drift i user_goals-tabellen.
_TESTING_GOALS = {}


def get_user_goal(user_id):
    if APP_TESTING:
        goal = _TESTING_GOALS.get(user_id)
        return dict(goal) if goal else None
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM user_goals WHERE user_id=%s', (user_id,))
            row = cur.fetchone()
    return dict(row) if row else None


def save_user_goal(user_id, goal):
    if APP_TESTING:
        _TESTING_GOALS[user_id] = dict(goal)
        return
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''INSERT INTO user_goals
                (user_id, goal_title, goal_deadline, current_best, secondary_goal, start_date, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (user_id) DO UPDATE SET
                    goal_title=EXCLUDED.goal_title, goal_deadline=EXCLUDED.goal_deadline,
                    current_best=EXCLUDED.current_best, secondary_goal=EXCLUDED.secondary_goal,
                    start_date=EXCLUDED.start_date, updated_at=EXCLUDED.updated_at''',
                (user_id, goal['goal_title'], goal.get('goal_deadline'), goal.get('current_best'),
                 goal.get('secondary_goal'), goal.get('start_date'), time.time()))
        conn.commit()


def _goal_prompt_block(user_id, performance=True):
    """Målrader för AI-prompterna, byggda från användarens eget mål.

    Med `performance` följer race predictor och passtrender med, så att varje
    AI-planering utgår från var löparen faktiskt står mot målet."""
    goal = None
    try:
        goal = get_user_goal(user_id)
    except Exception as e:
        print('goal prompt fetch:', e)
    if not goal:
        text = 'GOAL: No explicit goal set yet — coach for general fitness, consistency and health.'
        extra = _performance_prompt_block(user_id) if performance else ''
        return text + ('\n' + extra if extra else '')
    line = f"GOAL: {goal['goal_title']}"
    if goal.get('goal_deadline'):
        line += f" · Deadline: {goal['goal_deadline']}"
    if goal.get('current_best'):
        line += f" · Current best: {goal['current_best']}"
    lines = [line]
    if goal.get('secondary_goal'):
        lines.append(f"SECONDARY GOAL: {goal['secondary_goal']}")
    season = _season_prompt_block(user_id) if performance else ''
    if season:
        lines.append(season)
    if performance:
        # Labbtest, känningar och veckans styrkeprogram: varje planerande
        # prompt ska se samma kropp och samma styrkeplan som coachen.
        for extra in (_lab_prompt_block(user_id), _niggles_prompt_block(user_id),
                      _strength_program_prompt_block(user_id)):
            if extra:
                lines.append(extra)
    performance = _performance_prompt_block(user_id) if performance else ''
    if performance:
        lines.append(performance)
    return '\n'.join(lines)


@app.get('/api/runner-profile')
def runner_profile_view():
    try:
        row = get_cache(runner_profile.CACHE_KEY, uid())
        profile = runner_profile.normalize(row[0] if row else {})
        return jsonify(runner_profile.payload(profile))
    except Exception as exc:
        return _server_error(exc, 'runner_profile.load_failed', message='Löparprofilen kunde inte läsas.')


@app.put('/api/runner-profile')
def runner_profile_save():
    try:
        profile = runner_profile.normalize(request.get_json(silent=True))
    except ValueError as exc:
        return _api_error('invalid_runner_profile', str(exc), 400)
    try:
        set_cache(runner_profile.CACHE_KEY, profile, uid())
        return jsonify(runner_profile.payload(profile))
    except Exception as exc:
        return _server_error(exc, 'runner_profile.save_failed', message='Löparprofilen kunde inte sparas.')


@app.get('/api/goals')
def get_goals():
    try:
        goal = get_user_goal(uid())
    except Exception as e:
        return _server_error(e, 'goals.load_failed', message='Kunde inte hämta målet.')
    return jsonify({'goal': goal})


@app.put('/api/goals')
def put_goals():
    data = request.get_json(silent=True) or {}
    title = str(data.get('goalTitle') or '').strip()
    if not title or len(title) > 200:
        return _api_error('invalid_goal', 'Skriv ett mål på max 200 tecken.', 400)
    deadline = str(data.get('goalDeadline') or '').strip()
    if deadline and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', deadline):
        return _api_error('invalid_goal_deadline', 'Deadline måste vara ett datum (ÅÅÅÅ-MM-DD).', 400)
    try:
        existing = get_user_goal(uid()) or {}
        goal = {
            'goal_title': title,
            'goal_deadline': deadline or None,
            'current_best': str(data.get('currentBest') or '').strip()[:200] or None,
            'secondary_goal': str(data.get('secondaryGoal') or '').strip()[:300] or None,
            'start_date': existing.get('start_date') or date.today().isoformat(),
        }
        save_user_goal(uid(), goal)
        saved = get_user_goal(uid())
    except Exception as e:
        return _server_error(e, 'goals.save_failed', message='Kunde inte spara målet.')
    logger.info('Goal saved', extra={
        'event': 'goals.saved',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True, 'goal': saved})


@app.post('/api/garmin/disconnect')
def garmin_disconnect():
    username = uname()
    token_dir = _garmin_token_dir(username)
    if token_dir.is_dir():
        shutil.rmtree(token_dir, ignore_errors=True)
    _garmin_clients.pop(username, None)
    logger.info('Garmin disconnected', extra={
        'event': 'garmin.disconnected',
        'request_id': _request_id(),
        'user_id': uid(),
    })
    return jsonify({'ok': True, 'connected': False})


def _strava_callback_page(status):
    messages = {
        'connected': ('Strava är anslutet', 'Aktiviteterna synkas nu till Trainyze.'),
        'denied': ('Anslutningen avbröts', 'Strava gav inte Trainyze åtkomst.'),
        'scope': ('Behörighet saknas', 'Tillåt åtkomst till aktiviteter och försök igen.'),
        'expired': ('Länken har gått ut', 'Stäng fönstret och starta anslutningen igen.'),
        'error': ('Strava kunde inte anslutas', 'Försök igen om en stund.'),
    }
    title, message = messages.get(status, messages['error'])
    return f'''<!doctype html><html lang="sv"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>{title}</title><style>
      body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0f14;
      color:#e5e7eb;font-family:system-ui,sans-serif}}.card{{width:min(380px,calc(100% - 40px));
      padding:30px;border:1px solid #303641;border-radius:16px;background:#161a22;text-align:center}}
      b{{color:#fc5200}}p{{color:#9ca3af;line-height:1.5}}a{{color:#c8f135}}</style></head>
      <body data-strava-status="{status}"><div class="card"><b>STRAVA</b><h2>{title}</h2>
      <p>{message}</p><a href="/">Tillbaka till Trainyze</a></div>
      <script src="/strava-callback.js?v=1"></script></body></html>'''


@app.post('/api/strava/connect')
def strava_connect():
    if not _strava_configured():
        return _api_error(
            'strava_not_configured',
            'Strava behöver konfigureras av Trainyzes administratör först.', 503)
    state = _create_strava_state(uid())
    return jsonify({
        'authorizationUrl': strava_integration.authorization_url(
            STRAVA_CLIENT_ID, STRAVA_REDIRECT_URI, state),
    })


@app.get('/strava/callback')
def strava_callback():
    state = str(request.args.get('state') or '')
    user_id = _consume_strava_state(state)
    if user_id is None:
        return _strava_callback_page('expired'), 400
    if request.args.get('error'):
        return _strava_callback_page('denied'), 400
    code = str(request.args.get('code') or '')
    if not code or len(code) > 512:
        return _strava_callback_page('error'), 400
    username = _strava_username_for_user_id(user_id)
    if not username:
        return _strava_callback_page('error'), 400
    try:
        payload = strava_integration.exchange_code(
            STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, code)
        scope = str(request.args.get('scope') or payload.get('scope') or '')
        granted = set(filter(None, re.split(r'[ ,]+', scope)))
        if 'activity:read_all' not in granted:
            return _strava_callback_page('scope'), 403
        payload['scope'] = scope
        _save_strava_tokens(username, payload)
        if not APP_TESTING:
            threading.Thread(
                target=_strava_activities, args=(username, 120, True), daemon=True
            ).start()
        logger.info('Strava connected', extra={
            'event': 'strava.connected', 'request_id': _request_id(), 'user_id': user_id,
        })
        return _strava_callback_page('connected')
    except Exception as exc:
        logger.exception('Strava callback failed', extra={
            'event': 'strava.connect_failed', 'request_id': _request_id(), 'user_id': user_id,
        })
        return _strava_callback_page('error'), 502


@app.get('/api/strava/status')
def strava_status():
    return jsonify({
        'configured': _strava_configured(),
        **_strava_profile(uname()),
    })


@app.post('/api/strava/sync')
def strava_sync():
    if not _strava_connected(uname()):
        return _api_error('strava_not_connected', 'Strava är inte anslutet.', 409)
    try:
        activities_out = _strava_activities(uname(), 120, True)
        return jsonify({'ok': True, 'activities': len(activities_out)})
    except Exception as exc:
        return _server_error(exc, 'strava.sync_failed', status=502,
                             code='strava_provider_error',
                             message='Strava kunde inte synkas just nu.')


def _forget_strava_data(user_id):
    """Stravas villkor: data som hämtats via deras API raderas när kopplingen tas bort."""
    clear_cache('strava:activities', STRAVA_HISTORY_KEY, RACE_PREDICTION_CACHE_KEY, user_id=user_id)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM cache WHERE key LIKE %s',
                        (f'{user_id}:' + STRAVA_LAPS_KEY.format('%'),))
        conn.commit()


@app.post('/api/strava/disconnect')
def strava_disconnect():
    username = uname()
    payload = _read_strava_tokens(username) or {}
    token = payload.get('refresh_token') or payload.get('access_token')
    if token and _strava_configured():
        try:
            requests.post(
                strava_integration.REVOKE_URL,
                auth=(STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET),
                data={'token': token, 'token_type_hint': 'refresh_token'}, timeout=10,
            )
        except requests.RequestException:
            logger.warning('Strava revoke unavailable', extra={
                'event': 'strava.revoke_failed', 'request_id': _request_id(), 'user_id': uid(),
            })
    try:
        _strava_token_path(username).unlink(missing_ok=True)
    except OSError as exc:
        return _server_error(exc, 'strava.disconnect_failed')
    _forget_strava_data(uid())
    return jsonify({'ok': True, 'connected': False})


# --- Intervals.icu-koppling (OAuth 2.0, personlig API-nyckel och webhooks) ---
INTERVALS_STATE_TTL_SECONDS = 10 * 60
INTERVALS_HISTORY_KEY = 'intervals:history:v1'
INTERVALS_HISTORY_DAYS = 365
INTERVALS_HISTORY_TTL = 15 * 60
_TESTING_INTERVALS_STATES = {}


def _intervals_configured():
    return bool(INTERVALS_CLIENT_ID and INTERVALS_CLIENT_SECRET and INTERVALS_REDIRECT_URI)


def _intervals_token_path(username):
    return INTERVALS_TOKEN_ROOT / f'{username}.json'


def _read_intervals_tokens(username):
    try:
        payload = json.loads(_intervals_token_path(username).read_text(encoding='utf-8'))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def _save_intervals_tokens(username, payload):
    INTERVALS_TOKEN_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _intervals_token_path(username)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload), encoding='utf-8')
    temporary.chmod(0o600)
    temporary.replace(path)


def _intervals_connected(username):
    payload = _read_intervals_tokens(username)
    return bool(payload and (payload.get('access_token') or payload.get('api_key')))


def _intervals_profile(username):
    payload = _read_intervals_tokens(username) or {}
    athlete = payload.get('athlete') or {}
    mode = 'api_key' if payload.get('api_key') else ('oauth' if payload.get('access_token') else None)
    return {
        'connected': bool(mode),
        'mode': mode,
        'athleteId': athlete.get('id') or payload.get('athlete_id'),
        'athleteName': athlete.get('name') or None,
        'scope': payload.get('scope') or '',
    }


def _intervals_auth(username):
    payload = _read_intervals_tokens(username)
    if not payload or not (payload.get('access_token') or payload.get('api_key')):
        raise intervals_integration.IntervalsError('Intervals.icu är inte anslutet.')
    athlete = payload.get('athlete') or {}
    athlete_id = str(athlete.get('id') or payload.get('athlete_id') or '0')
    return payload, athlete_id


def _create_intervals_state(user_id):
    state = secrets.token_urlsafe(32)
    digest = hashlib.sha256(state.encode('utf-8')).hexdigest()
    now = time.time()
    if APP_TESTING:
        _TESTING_INTERVALS_STATES[digest] = (user_id, now)
        return state
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM intervals_oauth_states WHERE created_at < %s',
                        (now - INTERVALS_STATE_TTL_SECONDS,))
            cur.execute('INSERT INTO intervals_oauth_states (state_hash,user_id,created_at) '
                        'VALUES (%s,%s,%s)', (digest, user_id, now))
        conn.commit()
    return state


def _consume_intervals_state(state):
    if not state or len(state) > 256:
        return None
    digest = hashlib.sha256(state.encode('utf-8')).hexdigest()
    if APP_TESTING:
        entry = _TESTING_INTERVALS_STATES.pop(digest, None)
        return entry[0] if entry and time.time() - entry[1] <= INTERVALS_STATE_TTL_SECONDS else None
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM intervals_oauth_states WHERE state_hash=%s '
                        'RETURNING user_id,created_at', (digest,))
            row = cur.fetchone()
        conn.commit()
    return row[0] if row and time.time() - row[1] <= INTERVALS_STATE_TTL_SECONDS else None


def _intervals_username_for_athlete(athlete_id):
    target = str(athlete_id or '').strip()
    if not target:
        return None
    for username in list(USERS.keys()):
        payload = _read_intervals_tokens(username) or {}
        athlete = payload.get('athlete') or {}
        stored_id = str(athlete.get('id') or payload.get('athlete_id') or '').strip()
        if stored_id and stored_id == target:
            return username
    return None


def _intervals_history(username, force=False, allow_fetch=True):
    """Användarens Intervals.icu-aktiviteter senaste året, äldst först (inkrementellt)."""
    user_id = USERS[username]['id']
    cached = get_cache(INTERVALS_HISTORY_KEY, user_id)
    stored = cached[0] if cached and isinstance(cached[0], list) else []
    if not allow_fetch or (cached and not force and time.time() - cached[1] < INTERVALS_HISTORY_TTL):
        return stored
    today = datetime.now(LOCAL_TZ).date()
    oldest_limit = today - timedelta(days=INTERVALS_HISTORY_DAYS)
    oldest = oldest_limit
    if stored:
        latest = max(str(a.get('startTimeLocal') or '')[:10] for a in stored)
        try:
            oldest = max(oldest_limit, date.fromisoformat(latest) - timedelta(days=2))
        except ValueError:
            pass
    auth, athlete_id = _intervals_auth(username)
    raw = intervals_integration.athlete_activities(
        auth, oldest.isoformat(), today.isoformat(), athlete_id=athlete_id)
    fetched = [intervals_integration.normalize_activity(a) for a in raw if isinstance(a, dict) and a.get('id')]
    by_id = {a['activityId']: a for a in stored}
    by_id.update({a['activityId']: a for a in fetched})
    cutoff = oldest_limit.isoformat()
    history = sorted((a for a in by_id.values() if str(a.get('startTimeLocal') or '')[:10] >= cutoff),
                     key=lambda a: str(a.get('startTimeLocal') or ''))
    set_cache(INTERVALS_HISTORY_KEY, history, user_id)
    if fetched and not APP_TESTING:
        try:
            ingest_activities(fetched, user_id, announce=True)
        except Exception:
            logger.exception('Intervals activity ingest failed', extra={
                'event': 'intervals.ingest_failed', 'user_id': user_id})
    return history


def _intervals_activities(username, days=120, force=False):
    cutoff = (datetime.now(LOCAL_TZ).date() - timedelta(days=days)).isoformat()
    return [a for a in _intervals_history(username, force=force)
            if str(a.get('startTimeLocal') or '')[:10] >= cutoff]


def _upsert_health_history_rows(user_id, records):
    """Sparar eller uppdaterar hälsodagar i health_history utan att skriva över med NULL."""
    if not records or APP_TESTING:
        return len(records)
    now = time.time()
    with db() as conn:
        with conn.cursor() as cur:
            for rec in records:
                cur.execute('''INSERT INTO health_history
                    (date, sleep_score, sleep_hours, hrv_avg, resting_hr, readiness, stress_avg, created_at, user_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (date, user_id) DO UPDATE SET
                        sleep_score=COALESCE(EXCLUDED.sleep_score, health_history.sleep_score),
                        sleep_hours=COALESCE(EXCLUDED.sleep_hours, health_history.sleep_hours),
                        hrv_avg=COALESCE(EXCLUDED.hrv_avg, health_history.hrv_avg),
                        resting_hr=COALESCE(EXCLUDED.resting_hr, health_history.resting_hr),
                        readiness=COALESCE(EXCLUDED.readiness, health_history.readiness),
                        stress_avg=COALESCE(EXCLUDED.stress_avg, health_history.stress_avg)''',
                    (rec['date'], rec['sleep_score'], rec['sleep_hours'],
                     rec['hrv_avg'], rec['resting_hr'], rec['readiness'],
                     rec['stress_avg'], now, user_id))
        conn.commit()
    return len(records)


def _sync_intervals_wellness(username, days=14):
    """Hämtar sömn, HRV, vilopuls, beredskap och stress från Intervals.icu till health_history."""
    user_id = USERS[username]['id']
    auth, athlete_id = _intervals_auth(username)
    oldest, newest = intervals_integration.date_window(days, today=datetime.now(LOCAL_TZ).date())
    raw = intervals_integration.athlete_wellness(auth, oldest, newest, athlete_id=athlete_id)
    records = [r for r in (intervals_integration.normalize_wellness_day(item) for item in raw) if r]
    return _upsert_health_history_rows(user_id, records)


def _initial_intervals_sync(username):
    try:
        _intervals_activities(username, 120, True)
    except Exception:
        logger.exception('Initial Intervals activity sync failed', extra={
            'event': 'intervals.initial_activities_failed', 'username': username})
    try:
        _sync_intervals_wellness(username, 14)
    except Exception:
        logger.exception('Initial Intervals wellness sync failed', extra={
            'event': 'intervals.initial_wellness_failed', 'username': username})


def _intervals_callback_page(status):
    messages = {
        'connected': ('Intervals.icu är anslutet', 'Pass och hälsodata synkas nu till Trainyze.'),
        'denied': ('Anslutningen avbröts', 'Intervals.icu gav inte Trainyze åtkomst.'),
        'expired': ('Länken har gått ut', 'Stäng fönstret och starta anslutningen igen.'),
        'error': ('Intervals.icu kunde inte anslutas', 'Försök igen om en stund.'),
    }
    title, message = messages.get(status, messages['error'])
    return f'''<!doctype html><html lang="sv"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>{title}</title><style>
      body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0f14;
      color:#e5e7eb;font-family:system-ui,sans-serif}}.card{{width:min(380px,calc(100% - 40px));
      padding:30px;border:1px solid #303641;border-radius:16px;background:#161a22;text-align:center}}
      b{{color:#38bdf8}}p{{color:#9ca3af;line-height:1.5}}a{{color:#c8f135}}</style></head>
      <body data-intervals-status="{status}"><div class="card"><b>INTERVALS.ICU</b><h2>{title}</h2>
      <p>{message}</p><a href="/app/">Tillbaka till Trainyze</a></div></body></html>'''


@app.post('/api/intervals/connect')
def intervals_connect():
    data = request.get_json(silent=True) or {}
    api_key = str(data.get('apiKey') or '').strip()
    if api_key:
        athlete_id = str(data.get('athleteId') or '0').strip() or '0'
        try:
            profile = intervals_integration.athlete_profile({'api_key': api_key}, athlete_id=athlete_id)
        except intervals_integration.IntervalsError as exc:
            return _api_error('intervals_auth_failed', str(exc), 400)
        resolved_id = str((profile or {}).get('id') or athlete_id)
        payload = {
            'api_key': api_key,
            'athlete_id': resolved_id,
            'athlete': {'id': resolved_id, 'name': (profile or {}).get('name')},
            'scope': intervals_integration.DEFAULT_SCOPE,
        }
        _save_intervals_tokens(uname(), payload)
        if not APP_TESTING:
            threading.Thread(target=_initial_intervals_sync, args=(uname(),), daemon=True).start()
        return jsonify({'ok': True, **_intervals_profile(uname())})

    if not _intervals_configured():
        return _api_error(
            'intervals_not_configured',
            'Intervals.icu OAuth behöver konfigureras av administratören (eller ange en personlig API-nyckel).',
            503,
        )
    state = _create_intervals_state(uid())
    return jsonify({
        'authorizationUrl': intervals_integration.authorization_url(
            INTERVALS_CLIENT_ID, INTERVALS_REDIRECT_URI, state),
    })


@app.get('/intervals/callback')
def intervals_callback():
    state = str(request.args.get('state') or '')
    user_id = _consume_intervals_state(state)
    if user_id is None:
        return _intervals_callback_page('expired'), 400
    if request.args.get('error'):
        return _intervals_callback_page('denied'), 400
    code = str(request.args.get('code') or '')
    if not code or len(code) > 512:
        return _intervals_callback_page('error'), 400
    username = _strava_username_for_user_id(user_id)
    if not username:
        return _intervals_callback_page('error'), 400
    try:
        payload = intervals_integration.exchange_code(
            INTERVALS_CLIENT_ID, INTERVALS_CLIENT_SECRET, code,
            redirect_uri=INTERVALS_REDIRECT_URI)
        athlete = payload.get('athlete') or {}
        if athlete.get('id'):
            payload['athlete_id'] = str(athlete['id'])
        _save_intervals_tokens(username, payload)
        if not APP_TESTING:
            threading.Thread(target=_initial_intervals_sync, args=(username,), daemon=True).start()
        logger.info('Intervals.icu connected', extra={
            'event': 'intervals.connected', 'request_id': _request_id(), 'user_id': user_id,
        })
        return _intervals_callback_page('connected')
    except Exception:
        logger.exception('Intervals.icu callback failed', extra={
            'event': 'intervals.connect_failed', 'request_id': _request_id(), 'user_id': user_id,
        })
        return _intervals_callback_page('error'), 502


@app.get('/api/intervals/status')
def intervals_status():
    return jsonify({
        'configured': _intervals_configured(),
        **_intervals_profile(uname()),
    })


@app.post('/api/intervals/sync')
def intervals_sync():
    if not _intervals_connected(uname()):
        return _api_error('intervals_not_connected', 'Intervals.icu är inte anslutet.', 409)
    try:
        activities_out = _intervals_activities(uname(), 120, True)
        wellness_days = _sync_intervals_wellness(uname(), 14)
        return jsonify({
            'ok': True,
            'activities': len(activities_out),
            'wellnessDays': wellness_days,
        })
    except intervals_integration.IntervalsRateLimited as exc:
        return _api_error('intervals_rate_limited', str(exc), 429)
    except Exception as exc:
        return _server_error(exc, 'intervals.sync_failed', status=502,
                             code='intervals_provider_error',
                             message='Intervals.icu kunde inte synkas just nu.')


@app.post('/api/intervals/disconnect')
def intervals_disconnect():
    username = uname()
    try:
        _intervals_token_path(username).unlink(missing_ok=True)
    except OSError as exc:
        return _server_error(exc, 'intervals.disconnect_failed')
    clear_cache(INTERVALS_HISTORY_KEY, user_id=uid())
    return jsonify({'ok': True, 'connected': False})


@app.post('/api/intervals/webhook')
def intervals_webhook():
    if not INTERVALS_WEBHOOK_SECRET:
        return _api_error('intervals_webhook_disabled', 'Webhook är inte konfigurerad.', 503)
    body = request.get_json(silent=True) or {}
    supplied = (
        request.headers.get('X-Intervals-Secret')
        or request.headers.get('X-Webhook-Secret')
        or (body.get('secret') if isinstance(body, dict) else None)
    )
    if not intervals_integration.verify_webhook_secret(supplied, INTERVALS_WEBHOOK_SECRET):
        return _api_error('invalid_webhook_secret', 'Ogiltig webhook-hemlighet.', 401)
    events = intervals_integration.parse_webhook_events(body)
    triggered = []
    seen = set()
    for ev in events:
        username = _intervals_username_for_athlete(ev['athlete_id'])
        if not username:
            continue
        is_wellness = 'WELLNESS' in ev['type']
        key = (username, 'wellness' if is_wellness else 'activity')
        if key in seen:
            continue
        seen.add(key)
        triggered.append({'username': username, 'kind': key[1]})
        if not APP_TESTING:
            target = _sync_intervals_wellness if is_wellness else _intervals_activities
            args = (username, 3) if is_wellness else (username, 30, True)
            threading.Thread(target=target, args=args, daemon=True).start()
    return jsonify({'ok': True, 'received': len(events), 'triggered': len(triggered)})


# --- Samsung Health (ZIP/CSV-exportimport + vägledning till automatisk synk) ---
SAMSUNG_IMPORT_KEY = 'samsung:import:v1'
SAMSUNG_MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def _samsung_status_payload(user_id):
    row = get_cache(SAMSUNG_IMPORT_KEY, user_id)
    meta = row[0] if row and isinstance(row[0], dict) else None
    if not meta:
        return {
            'imported': False,
            'lastImport': None,
            'activities': 0,
            'wellnessDays': 0,
        }
    return {
        'imported': True,
        'lastImport': meta.get('lastImport'),
        'activities': int(meta.get('activities') or 0),
        'wellnessDays': int(meta.get('wellnessDays') or 0),
    }


def _samsung_has_import(user_id):
    return bool(_samsung_status_payload(user_id)['imported'])


@app.get('/api/samsung/status')
def samsung_status():
    return jsonify(_samsung_status_payload(uid()))


@app.post('/api/samsung/import')
def samsung_import():
    upload = request.files.get('file')
    if not upload or not upload.filename:
        return _api_error('samsung_missing_file', 'Välj en .zip- eller .csv-fil från Samsung Health.', 400)
    raw_bytes = upload.read(SAMSUNG_MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > SAMSUNG_MAX_UPLOAD_BYTES:
        return _api_error('samsung_file_too_large', 'Filen är för stor (max 25 MB).', 400)
    try:
        parsed = samsung_health_integration.parse_export_bytes(upload.filename, raw_bytes)
    except samsung_health_integration.SamsungHealthError as exc:
        return _api_error('samsung_invalid_export', str(exc), 400)

    activities = parsed['activities']
    wellness = parsed['wellness']
    user_id = uid()
    if activities and not APP_TESTING:
        try:
            ingest_activities(activities, user_id, announce=False)
        except Exception as exc:
            return _server_error(exc, 'samsung.ingest_failed')
    if wellness and not APP_TESTING:
        try:
            _upsert_health_history_rows(user_id, wellness)
        except Exception as exc:
            return _server_error(exc, 'samsung.wellness_failed')

    last_import = datetime.now(LOCAL_TZ).isoformat(timespec='seconds')
    set_cache(SAMSUNG_IMPORT_KEY, {
        'lastImport': last_import,
        'activities': len(activities),
        'wellnessDays': len(wellness),
    }, user_id)
    return jsonify({
        'ok': True,
        'activities': len(activities),
        'wellnessDays': len(wellness),
        'lastImport': last_import,
    })


@app.post('/api/samsung/clear')
def samsung_clear():
    clear_cache(SAMSUNG_IMPORT_KEY, user_id=uid())
    return jsonify({'ok': True, 'imported': False})


@app.get('/api/status')
def status():
    return jsonify({'status': 'ok'})

def _cns_score_from_health(h):
    """Returnerar Trainyzes TL-drivna CNS-poäng när den finns, annars äldre reservformel."""
    if not h:
        return None
    cns = h.get('cns')
    if isinstance(cns, dict) and cns.get('source') == 'trainyze' and cns.get('score') is not None:
        return cns['score']
    hrv = h.get('hrv') or {}
    sleep = h.get('sleep') or {}
    readiness = h.get('readiness') or {}
    stress = h.get('stress') or {}
    hrv_pct = hrv.get('component') if hrv.get('component') is not None else hrv.get('pct')
    parts = []
    if hrv_pct is not None:
        parts.append((0.40, min(float(hrv_pct), 100)))
    if sleep.get('score') is not None:
        parts.append((0.30, float(sleep['score'])))
    if readiness.get('score') is not None:
        parts.append((0.20, float(readiness['score'])))
    if stress.get('avg') is not None:
        parts.append((0.10, 100 - min(float(stress['avg']), 100)))
    weight = sum(w for w, _ in parts)
    if not weight:
        return None
    return round(sum(w * v for w, v in parts) / weight)


def _daily_readiness_entry(entries):
    """Dagens beredskapsvärde ur Garmins lista — morgonens, inte det senaste.

    Garmin skickar flera värden per dag: vid uppvaknandet, i realtid och efter
    varje pass (AFTER_POST_EXERCISE_RESET), och listan är inte sorterad efter
    tid. Dagens CNS ska spegla natten och stå still över dagen, så vi tar det
    tidigaste värdet som bygger på nattens sömn. Utan sömnpoäng tas det
    tidigaste över huvud taget."""
    rows = [e for e in (entries or []) if isinstance(e, dict) and e.get('score') is not None]
    if not rows:
        return {}
    with_sleep = [e for e in rows if e.get('sleepScore') is not None]
    return min(with_sleep or rows, key=lambda e: str(e.get('timestamp') or ''))

def compute_bevel_rest_or_train(h):
    """Beräknar RestOrTrain-besked, Mål-Strain och Sömnskuld (Bevel / RestOrTrain)."""
    if not h:
        return {
            'decision': 'unknown',
            'badge': 'DATA SAKNAS',
            'badgeColor': 'gray',
            'headline': 'Väntar på hälsodata',
            'explanation': 'Synka Garmin för att beräkna dagens rekommendation.',
            'targetStrain': {'min': 0, 'max': 0, 'label': 'Okänt'},
            'sleepDebtMinutes': 0,
            'score': None,
        }

    cns = _cns_score_from_health(h)
    readiness_val = (h.get('readiness') or {}).get('score')
    score = readiness_val if readiness_val is not None else (cns if cns is not None else 50)

    sl = h.get('sleep') or {}
    total_sleep_sec = sl.get('totalSec') or 0
    sleep_debt_minutes = round((7.5 * 3600 - total_sleep_sec) / 60) if total_sleep_sec > 0 else 0

    if score >= 75:
        decision = 'train_hard'
        badge = 'KÖR HÅRT'
        badge_color = 'green'
        headline = 'Kroppen är toppåterhämtad'
        explanation = 'Hög beredskap och god återhämtning. Perfekt dag för kvalitetspass, tröskel eller långpass.'
        target_strain = {'min': 60, 'max': 85, 'label': 'Hög dos (60–85)'}
    elif score >= 50:
        decision = 'train_moderate'
        badge = 'ENLIGT PLAN'
        badge_color = 'blue'
        headline = 'Normal återhämtning'
        explanation = 'Kroppen svarar väl. Träna enligt plan och håll jämn ansträngning.'
        target_strain = {'min': 40, 'max': 65, 'label': 'Måttlig dos (40–65)'}
    elif score >= 35:
        decision = 'train_easy'
        badge = 'LUGNT PASS'
        badge_color = 'amber'
        headline = 'Nedsatt beredskap – kör lugnt'
        explanation = 'Återhämtningen är under normal nivå. Ersätt tuffa intervaller med lugn jogg (Zon 2).'
        target_strain = {'min': 20, 'max': 40, 'label': 'Aktiv vila (20–40)'}
    else:
        decision = 'rest'
        badge = 'VILA IDAG'
        badge_color = 'red'
        headline = 'Prioritera full vila och sömn'
        explanation = 'Låg beredskap och ackumulerad trötthet. Vila helt eller ta en lugn promenad.'
        target_strain = {'min': 0, 'max': 20, 'label': 'Vila (0–20)'}

    return {
        'decision': decision,
        'badge': badge,
        'badgeColor': badge_color,
        'headline': headline,
        'explanation': explanation,
        'targetStrain': target_strain,
        'sleepDebtMinutes': sleep_debt_minutes,
        'score': score,
    }

def _session_date(year, week, dow):
    return plan_calendar.session_date(week, dow)

def _mobile_widget_payload(user_id):
    today = date.today()
    year = today.year
    iso_week = plan_calendar.plan_week(today)
    monday = today - timedelta(days=today.weekday())
    next_monday = monday + timedelta(days=7)

    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT COALESCE(SUM(distance), 0) AS meters
                           FROM activities
                           WHERE user_id=%s AND date >= %s AND date < %s
                             AND type IN ('running','track_running','treadmill_running','trail_running')''',
                        (user_id, monday.isoformat(), next_monday.isoformat()))
            completed_km = round(float((cur.fetchone() or {}).get('meters') or 0) / 1000, 1)

            cur.execute('''SELECT COALESCE(SUM(km), 0) AS km
                           FROM plan_sessions
                           WHERE user_id=%s AND week=%s AND status IN ('planned','completed')''',
                        (user_id, iso_week))
            planned_km = round(float((cur.fetchone() or {}).get('km') or 0), 1)

            cur.execute('''SELECT id, week, dow, type, km, title, detail
                           FROM plan_sessions
                           WHERE user_id=%s AND status='planned'
                             AND type IN ('run','race')
                             AND (week > %s OR (week = %s AND dow >= %s))
                           ORDER BY week, dow
                           LIMIT 8''',
                        (user_id, iso_week, iso_week, today.weekday()))
            candidates = [dict(r) for r in cur.fetchall()]

    next_quality = None
    for session in candidates:
        try:
            session_day = _session_date(year, session['week'], session['dow'])
        except Exception:
            continue
        if session_day < today:
            continue
        next_quality = {
            'date': session_day.isoformat(),
            'weekday': session_day.strftime('%a'),
            'title': session.get('title'),
            'detail': session.get('detail'),
            'km': float(session.get('km') or 0),
            'type': session.get('type'),
        }
        break

    # Hälsocachen fylls bara av /api/health, alltså när någon öppnar
    # dashboarden — och run_sync tömmer den var tredje timme. Widgeten får
    # därför inte hänga på den ensam; utan reserv stod den tom ända tills
    # man råkade besöka sajten. health_history skrivs av den dagliga
    # rutinen och finns alltid.
    h_row = get_cache('health', user_id)
    health = h_row[0] if h_row else None
    source = 'live'
    if not has_health_payload(health or {}):
        try:
            health = latest_health_snapshot(user_id, today.isoformat()) or {}
        except Exception as e:
            print('Widget: kunde inte läsa hälsohistorik:', e)
            health = {}
        source = 'history' if health else 'none'
    sleep = health.get('sleep') or {}
    return {
        'date': today.isoformat(),
        'week': iso_week,
        'weeklyVolume': {
            'completedKm': completed_km,
            'plannedKm': planned_km,
            'remainingKm': round(max(0, planned_km - completed_km), 1) if planned_km else None,
        },
        'cns': {
            'score': _cns_score_from_health(health),
        },
        'sleep': {
            'score': sleep.get('score'),
            'sourceDate': sleep.get('sourceDate') or health.get('sourceDate') or today.isoformat(),
        },
        'nextQuality': next_quality,
        'source': source,
    }

@app.get('/api/widget/mobile')
def mobile_widget():
    return jsonify(_mobile_widget_payload(uid()))

@app.get('/api/weather/current')
def current_weather():
    """Aktuell utetemperatur från Open-Meteo."""
    try:
        params = {
            'latitude': WEATHER_LAT,
            'longitude': WEATHER_LON,
            'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m',
            'timezone': 'auto',
            'wind_speed_unit': 'ms',
        }
        r = requests.get('https://api.open-meteo.com/v1/forecast', params=params, timeout=6)
        r.raise_for_status()
        payload = r.json()
        current = payload.get('current') or {}
        units = payload.get('current_units') or {}
        code = current.get('weather_code')
        return jsonify({
            'ok': True,
            'source': 'Open-Meteo',
            'location': WEATHER_LOCATION,
            'latitude': WEATHER_LAT,
            'longitude': WEATHER_LON,
            'time': current.get('time'),
            'temperature_c': current.get('temperature_2m'),
            'apparent_temperature_c': current.get('apparent_temperature'),
            'humidity_pct': current.get('relative_humidity_2m'),
            'wind_speed_ms': current.get('wind_speed_10m'),
            'weather_code': code,
            'weather_text': WEATHER_CODES.get(code, 'okänt väderläge'),
            'units': units,
        })
    except Exception as e:
        return _server_error(
            e, 'weather.current_failed', status=502, code='weather_unavailable',
            message='Väderdata kunde inte hämtas.', extra={'ok': False, 'source': 'Open-Meteo'}
        )

# --- Klimat: sensoravläsningar direkt från MQTT ---
# Avläsningarna kommer från zigbee2mqtt och lagras av MQTT-tråden ovan. Ingen
# AC-styrning är inblandad: den här sidan läser bara av rummet.

@app.get('/api/climate')
def climate_current():
    """Senaste avläsningen per sensor, plus snitt över de som fortfarande svarar."""
    if uid() != 1:
        return jsonify({'available': False, 'error': 'Climate data is owner-only'}), 403
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT DISTINCT ON (sensor)
                        sensor, ts, temperature_c, humidity_pct, battery_pct, linkquality
                    FROM sensor_readings
                    ORDER BY sensor, ts DESC''')
                rows = cur.fetchall()
    except Exception as e:
        return _server_error(
            e, 'climate.current_failed', status=502, code='climate_unavailable',
            message='Klimatdata kunde inte hämtas.', extra={'available': False, 'sensors': []}
        )

    now = datetime.now(timezone.utc)
    sensors = {}
    for sensor, ts, temperature, humidity, battery, linkquality in rows:
        age = (now - ts).total_seconds()
        sensors[sensor] = {
            'name': sensor,
            'temperature_c': round(temperature, 1) if temperature is not None else None,
            'humidity_pct': round(humidity, 1) if humidity is not None else None,
            'battery_pct': round(battery) if battery is not None else None,
            'linkquality': linkquality,
            'ts': ts.isoformat(),
            'age_seconds': int(age),
            'stale': age > CLIMATE_STALE_SECONDS,
        }

    # En sensor som zigbee2mqtt känner till men som aldrig hört av sig ska synas som
    # tyst, inte saknas helt — annars märks ett avbrott först när någon undrar varför
    # snittet ser konstigt ut.
    with _sensor_roster_lock:
        roster = dict(_sensor_roster)
    for name, meta in roster.items():
        entry = sensors.get(name)
        if entry is None:
            entry = {
                'name': name, 'temperature_c': None, 'humidity_pct': None,
                'battery_pct': None, 'linkquality': None, 'ts': None,
                'age_seconds': None, 'stale': True,
            }
            sensors[name] = entry
        entry['model'] = meta.get('model')

    listed = sorted(sensors.values(), key=lambda s: s['name'])
    live = [s for s in listed if not s['stale']]
    temperatures = [s['temperature_c'] for s in live if s['temperature_c'] is not None]
    humidities = [s['humidity_pct'] for s in live if s['humidity_pct'] is not None]
    return jsonify({
        'available': True,
        'sensors': listed,
        'average': {
            'temperature_c': round(sum(temperatures) / len(temperatures), 1) if temperatures else None,
            'humidity_pct': round(sum(humidities) / len(humidities), 1) if humidities else None,
            'sensor_count': len(live),
        },
        'stale_after_seconds': CLIMATE_STALE_SECONDS,
        'mqtt': {'connected': _mqtt_state['connected'], 'error': _mqtt_state['last_error']},
    })


@app.get('/api/climate/history')
def climate_history():
    """Rums- och utetemperatur samt luftfuktighet för klimatgrafen."""
    if uid() != 1:
        return jsonify({'available': False, 'error': 'Climate data is owner-only'}), 403
    try:
        hours = int(request.args.get('hours', 24))
    except (TypeError, ValueError):
        hours = 24
    hours = max(1, min(168, hours))
    bucket_seconds = 300
    try:
        with db() as conn:
            with conn.cursor() as cur:
                # Snittet per femminutersfönster: sensorerna skickar i otakt, så råa
                # punkter skulle sicksacka mellan sensorer i stället för att visa rummet.
                cur.execute('''SELECT
                        to_timestamp(floor(extract(epoch FROM ts) / %s) * %s) AS bucket,
                        avg(temperature_c), avg(humidity_pct), count(DISTINCT sensor)
                    FROM sensor_readings
                    WHERE ts > now() - make_interval(hours => %s)
                    GROUP BY bucket
                    ORDER BY bucket''',
                    (bucket_seconds, bucket_seconds, hours))
                rows = cur.fetchall()
    except Exception as e:
        return _server_error(
            e, 'climate.history_failed', status=502, code='climate_unavailable',
            message='Klimathistoriken kunde inte hämtas.',
            extra={'available': False, 'points': [], 'humidity_points': []}
        )

    points, humidity_points = [], []
    for bucket, temperature, humidity, sensor_count in rows:
        stamp = bucket.isoformat()
        if temperature is not None:
            points.append({'t': stamp, 'temp': round(float(temperature), 1), 'sensors': sensor_count})
        if humidity is not None:
            humidity_points.append({'t': stamp, 'humidity': round(float(humidity), 1), 'sensors': sensor_count})
    return jsonify({
        'available': True,
        'hours': hours,
        'points': points,
        'humidity_points': humidity_points,
        'outside_points': _get_outdoor_temperature_history(hours),
        'outside_location': WEATHER_LOCATION,
    })


# --- Avvecklad AC-styrning ---
# tuya-ac-keeper är borttagen. Rutterna finns kvar och svarar 410 så att en gammal
# öppen flik, ett bokmärke eller ESP32-knappen får ett begripligt besked i stället
# för en 404 som ser ut som ett driftfel.
_AC_REMOVED_MESSAGE = 'AC-styrningen är borttagen. Klimatsidan visar bara sensoravläsningar.'


def _ac_removed():
    return jsonify({
        'ok': False, 'available': False, 'removed': True,
        'code': 'ac_removed', 'error': _AC_REMOVED_MESSAGE,
    }), 410


@app.get('/api/ac')
def ac_proxy():
    return _ac_removed()


@app.get('/api/ac/history')
def ac_history():
    return _ac_removed()


@app.get('/api/ac/loop')
def ac_loop_status():
    return _ac_removed()


@app.post('/api/ac/loop')
def ac_loop_control():
    return _ac_removed()


@app.get('/api/ac/bedtime')
def ac_bedtime_get():
    return _ac_removed()


@app.post('/api/ac/bedtime')
def ac_bedtime_set():
    return _ac_removed()


@app.post('/api/ac/manual-control')
def ac_manual_control():
    return _ac_removed()


@app.post('/api/ac/button/off')
def ac_button_off():
    return _ac_removed()


@app.post('/api/ac/button/auto-on')
def ac_button_auto_on():
    return _ac_removed()


@app.post('/api/ac/setpoint')
def ac_setpoint():
    return _ac_removed()

def _interval_work_laps_for_activity(client, activity_id):
    """Return fast 300-550 m work reps from Garmin splits for calendar labels."""
    try:
        splits = client.get_activity_splits(activity_id)
        laps = splits.get('lapDTOs') or splits.get('laps') or []
    except Exception:
        return []
    work = []
    for idx, lap in enumerate(laps):
        dist = lap.get('distance') or 0
        dur = lap.get('duration') or lap.get('elapsedDuration') or 0
        speed = lap.get('averageSpeed') or lap.get('avgSpeed') or 0
        if 300 <= dist <= 550 and dur <= 150 and speed > 0:
            work.append({'idx': idx, 'dist': dist, 'dur': dur, 'speed': speed})
    return sorted(work, key=lambda l: l['idx'])

def _add_calendar_activity_summaries(activities):
    try:
        client = get_garmin(uname())
    except Exception:
        return activities
    for activity in activities:
        type_key = ((activity.get('activityType') or {}).get('typeKey') or activity.get('type') or '').lower()
        name = (activity.get('activityName') or activity.get('name') or '').lower()
        if not any(token in type_key + ' ' + name for token in ('track', 'interval', 'fartlek', 'repeat')):
            continue
        activity_id = activity.get('activityId') or activity.get('id')
        if not activity_id:
            continue
        laps = _interval_work_laps_for_activity(client, activity_id)
        if len(laps) < 4:
            continue
        avg_dist = sum(l['dist'] for l in laps) / len(laps)
        rep_m = int(round(avg_dist / 100) * 100)
        activity['calendarSummary'] = {
            'kind': 'interval',
            'label': f"{len(laps)}×{rep_m}"
        }
    return activities

@app.get('/api/activities')
def activities():
    response = _activities_response()
    if isinstance(response, tuple):  # felsvar från _server_error
        return response
    data = response.get_json(silent=True) or {}
    names = _activity_names(uid()) if data.get('activities') else {}
    if not names:
        return response
    data['activities'] = activity_names.apply_all(data['activities'], names)
    return jsonify(data)


def _activities_response():
    try:
        days = max(1, min(365, int(request.args.get('days', 50))))
    except (TypeError, ValueError):
        days = 50
    start = (date.today() - timedelta(days=days)).isoformat()
    garmin_connected = _garmin_connected(uname())
    strava_connected = _strava_connected(uname())
    if request.args.get('refresh') == '1' and garmin_connected:
        try:
            client = get_garmin(uname())
            ingest_activities(client.get_activities(0, 100), uid())
        except Exception as e:
            print('activities refresh failed', e)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT raw FROM activities
                WHERE user_id=%s AND date >= %s
                ORDER BY date DESC LIMIT 200''', (uid(), start))
            rows = cur.fetchall()
    # Garmin remains the primary source when both providers are connected. This
    # avoids showing the same workout twice, since Strava commonly receives the
    # activity from Garmin itself.
    if rows and garmin_connected:
        activities_out = [r[0] for r in rows]
        if request.args.get('calendar') == '1':
            activities_out = _add_calendar_activity_summaries(activities_out)
        return jsonify({'activities': activities_out, 'source': 'database'})

    if not garmin_connected and _intervals_connected(uname()):
        try:
            activities_out = _without_deleted(_intervals_activities(
                uname(), days, request.args.get('refresh') == '1'), uid())
            return jsonify({'activities': activities_out, 'source': 'intervals'})
        except Exception as exc:
            logger.warning('Intervals.icu activities unavailable', extra={
                'event': 'intervals.activities_failed', 'request_id': _request_id(),
                'user_id': uid(),
            })
            if rows:
                activities_out = [r[0] for r in rows]
                if request.args.get('calendar') == '1':
                    activities_out = _add_calendar_activity_summaries(activities_out)
                return jsonify({'activities': activities_out, 'source': 'database'})
            return _server_error(exc, 'intervals.activities_failed', status=502,
                                 code='intervals_provider_error',
                                 message='Aktiviteterna kunde inte hämtas från Intervals.icu.')

    if strava_connected:
        try:
            activities_out = _without_deleted(_strava_activities(
                uname(), days, request.args.get('refresh') == '1'), uid())
            return jsonify({'activities': activities_out, 'source': 'strava'})
        except Exception as exc:
            logger.warning('Strava activities unavailable', extra={
                'event': 'strava.activities_failed', 'request_id': _request_id(),
                'user_id': uid(),
            })
            if rows:
                activities_out = [r[0] for r in rows]
                if request.args.get('calendar') == '1':
                    activities_out = _add_calendar_activity_summaries(activities_out)
                return jsonify({'activities': activities_out, 'source': 'database'})
            return _server_error(exc, 'strava.activities_failed', status=502,
                                 code='strava_provider_error',
                                 message='Aktiviteterna kunde inte hämtas från Strava.')

    if rows:
        activities_out = [r[0] for r in rows]
        if request.args.get('calendar') == '1':
            activities_out = _add_calendar_activity_summaries(activities_out)
        return jsonify({'activities': activities_out, 'source': 'database'})
    if not garmin_connected:
        return jsonify({'activities': [], 'source': 'not_connected', 'notConnected': True})
    try:
        client = get_garmin(uname())
        acts = client.get_activities(0, 50)
        ingest_activities(acts, uid())
        return jsonify({'activities': _without_deleted(acts, uid()), 'source': 'garmin'})
    except Exception as e:
        return _server_error(e, 'activities.load_failed', message='Aktiviteterna kunde inte hämtas.')


def _strava_load_raw(activity):
    overview = activity.get('overview') or {}
    return {
        'duration': overview.get('elapsedDuration') or overview.get('duration'),
        'averageHR': overview.get('averageHR'),
        'maxHR': overview.get('maxHR'),
        'activityType': {'typeKey': activity.get('type') or ''},
    }


@app.get('/api/strava/activities/<int:activity_id>')
def strava_activity_details(activity_id):
    """Return rich detail for an activity owned by the connected Strava athlete."""
    if activity_id <= 0:
        return _api_error('invalid_activity_id', 'Aktivitets-id är ogiltigt.', 400)
    if not _strava_connected(uname()):
        return _api_error('strava_not_connected', 'Strava är inte anslutet.', 409)
    cache_key = f'strava:activity-detail:{activity_id}'
    cached = get_cache(cache_key, uid())
    if cached and time.time() - cached[1] < 6 * 3600:
        return jsonify({'activity': _attach_trainyze_load(cached[0], _strava_load_raw(cached[0]), uid()),
                        'source': 'cache'})
    try:
        activity = strava_integration.activity_detail(
            _strava_access_token(uname()), activity_id)
        athlete_id = _strava_profile(uname()).get('athleteId')
        activity_athlete_id = activity.pop('_athleteId', None)
        if athlete_id and activity_athlete_id and int(activity_athlete_id) != int(athlete_id):
            return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
        set_cache(cache_key, activity, uid())
        return jsonify({'activity': _attach_trainyze_load(activity, _strava_load_raw(activity), uid()),
                        'source': 'strava'})
    except strava_integration.StravaError as exc:
        return _server_error(exc, 'strava.activity_detail_failed', status=502,
                             code='strava_provider_error',
                             message='Passdetaljerna kunde inte hämtas från Strava.')


def _stored_activity_for_user(activity_id, user_id):
    """Return the stored Garmin summary and enforce per-user ownership."""
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT raw FROM activities WHERE id=%s AND user_id=%s',
                        (activity_id, user_id))
            row = cur.fetchone()
    return row[0] if row else None


def _garmin_activity_part(client, method_name, activity_id, default):
    """A missing optional Garmin panel must not make the activity unusable."""
    try:
        return getattr(client, method_name)(activity_id)
    except Exception as exc:
        logger.info('Optional Garmin activity data unavailable', extra={
            'event': 'activity.detail_partial',
            'request_id': _request_id(),
            'user_id': uid(),
        })
        return default


def _is_strength_activity(raw):
    type_key = str(
        ((raw.get('activityType') or {}).get('typeKey')) or raw.get('type') or ''
    ).lower()
    return any(token in type_key for token in ('strength', 'fitness', 'weight', 'gym'))


def _stored_strength_exercises(activity_id, user_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT id, exercise, sets, reps, weight, note
                FROM strength_exercises
                WHERE session_id=%s AND user_id=%s ORDER BY id''',
                        (str(activity_id), user_id))
            rows = cur.fetchall()
    return [{
        'id': row[0], 'exercise': row[1], 'sets': row[2], 'reps': row[3],
        'weight': float(row[4]) if row[4] is not None else None,
        'note': row[5] or '',
    } for row in rows]


def _with_belt_speeds(detail, raw, activity_id, user_id=None):
    """Löpbandspass: bandets fart ersätter klockans i varven och översikten."""
    if not treadmill.is_treadmill(raw):
        return detail
    detail = treadmill.apply_to_detail(detail, _treadmill_speeds(activity_id, user_id or uid()))
    detail['treadmill'] = True
    return detail


def _attach_trainyze_load(detail, raw, user_id=None):
    """Beräkna och lägg till Trainyzes egen klockoberoende Training Load på passet."""
    uid_val = user_id or uid()
    rhr_base = 50.0
    max_hr = 195.0
    try:
        today = datetime.now(LOCAL_TZ).date()
        since_rhr = (today - timedelta(days=28)).isoformat()
        since_acts = (today - timedelta(days=90)).isoformat()
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT resting_hr FROM health_history
                    WHERE user_id=%s AND date >= %s AND resting_hr IS NOT NULL''',
                            (uid_val, since_rhr))
                rhr_vals = [float(r[0]) for r in cur.fetchall() if r[0]]
                if rhr_vals:
                    rhr_base = sum(rhr_vals) / len(rhr_vals)
                cur.execute('''SELECT raw FROM activities
                    WHERE user_id=%s AND date >= %s''', (uid_val, since_acts))
                acts = [{'raw': r[0]} for r in cur.fetchall() if r[0]]
                if acts:
                    max_hr = load_model.estimate_max_hr(acts)
    except Exception:
        pass
    tl = load_model.compute_activity_load(raw or {}, rhr_base=rhr_base, max_hr=max_hr)
    out = dict(detail)
    overview = dict(out.get('overview') or {})
    overview['trainyzeLoad'] = round(tl) if tl > 0 else None
    out['overview'] = overview
    return out


@app.delete('/api/activities/<int:activity_id>')
def delete_activity(activity_id):
    """Ta bort ett genomfört pass ur Trainyze. Garmin (eller Strava) rörs inte;
    passet hamnar i deleted_activities så att nästa synk inte lägger in det igen.
    Planpass som bedömts mot det blir planerade (eller missade) igen."""
    if activity_id <= 0:
        return _api_error('invalid_activity_id', 'Aktivitets-id är ogiltigt.', 400)
    user_id = uid()
    today = datetime.now(LOCAL_TZ).date()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''INSERT INTO deleted_activities (user_id, activity_id, deleted_at)
                VALUES (%s, %s, %s) ON CONFLICT DO NOTHING''', (user_id, activity_id, time.time()))
            cur.execute('DELETE FROM activities WHERE id=%s AND user_id=%s', (activity_id, user_id))
            cur.execute('DELETE FROM session_verdicts WHERE activity_id=%s AND user_id=%s', (activity_id, user_id))
            cur.execute('''SELECT id, week, dow FROM plan_sessions
                WHERE user_id=%s AND execution->>'activityId' = %s''', (user_id, str(activity_id)))
            for session_id, week, dow in cur.fetchall():
                status = 'missed' if plan_calendar.session_date(week, dow) < today else 'planned'
                cur.execute('''UPDATE plan_sessions SET status=%s, execution=NULL, modified_at=%s
                    WHERE id=%s AND user_id=%s''', (status, time.time(), session_id, user_id))
        conn.commit()
    clear_cache(f'activity-detail:v2:{activity_id}', RACE_LAPS_KEY.format(activity_id),
                treadmill.CACHE_KEY.format(activity_id),
                'training_review', 'analysis', user_id=user_id)
    logger.info('Activity deleted', extra={
        'event': 'activity.deleted', 'user_id': user_id, 'activity_id': activity_id})
    return jsonify({'ok': True, 'deleted': activity_id})


@app.get('/api/activities/<int:activity_id>')
def activity_details(activity_id):
    """Return route, charts, zones and laps for one owned Garmin activity."""
    if activity_id <= 0:
        return _api_error('invalid_activity_id', 'Aktivitets-id är ogiltigt.', 400)
    try:
        raw = _stored_activity_for_user(activity_id, uid())
        if raw is None:
            return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)

        strength_activity = _is_strength_activity(raw)
        strength_exercises = _stored_strength_exercises(activity_id, uid()) \
            if strength_activity else []
        cache_key = f'activity-detail:v2:{activity_id}'
        cached = get_cache(cache_key, uid())
        if cached and time.time() - cached[1] < 6 * 3600:
            cached_activity = dict(cached[0])
            if strength_activity:
                cached_activity['strengthExercises'] = strength_exercises
            enriched = _with_belt_speeds(cached_activity, raw, activity_id)
            return jsonify({'activity': _named_detail(_attach_trainyze_load(enriched, raw, uid()), activity_id),
                            'source': 'cache'})

        if not _garmin_connected(uname()):
            return _api_error('garmin_not_connected',
                              'Garmin behöver anslutas för att visa passdetaljer.', 409)
        client = get_garmin(uname())
        exercise_sets = _garmin_activity_part(
            client, 'get_activity_exercise_sets', activity_id, {}) \
            if strength_activity else {}
        normalized = normalize_activity_detail(
            raw=raw,
            activity=_garmin_activity_part(client, 'get_activity', activity_id, {}),
            details=_garmin_activity_part(client, 'get_activity_details', activity_id, {}),
            splits=_garmin_activity_part(client, 'get_activity_splits', activity_id, {}),
            hr_zones=_garmin_activity_part(
                client, 'get_activity_hr_in_timezones', activity_id, []),
            power_zones=_garmin_activity_part(
                client, 'get_activity_power_in_timezones', activity_id, []),
            weather=_garmin_activity_part(client, 'get_activity_weather', activity_id, {}),
            gear=_garmin_activity_part(client, 'get_activity_gear', activity_id, []),
            exercise_sets=exercise_sets,
            strength_exercises=strength_exercises,
        )
        set_cache(cache_key, normalized, uid())
        enriched = _with_belt_speeds(normalized, raw, activity_id)
        return jsonify({'activity': _named_detail(_attach_trainyze_load(enriched, raw, uid()), activity_id),
                        'source': 'garmin'})
    except Exception as exc:
        return _server_error(exc, 'activity.detail_failed',
                             message='Passdetaljerna kunde inte hämtas.')


def _feedback_source(raw):
    return 'strava' if str(raw or '').lower() == 'strava' else 'garmin'


def _feedback_activity_owned(activity_id, source, user_id, username):
    if source == 'garmin':
        return _stored_activity_for_user(activity_id, user_id) is not None
    return _strava_connected(username)


@app.get('/api/activities/<int:activity_id>/feedback')
def activity_feedback_get(activity_id):
    source = _feedback_source(request.args.get('source'))
    if not _feedback_activity_owned(activity_id, source, uid(), uname()):
        return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
    return jsonify({'activityId': activity_id, 'source': source,
                    'feedback': ACTIVITY_FEEDBACK_STORE.get(uid(), source, activity_id)})


@app.put('/api/activities/<int:activity_id>/feedback')
def activity_feedback_save(activity_id):
    source = _feedback_source(request.args.get('source'))
    if not _feedback_activity_owned(activity_id, source, uid(), uname()):
        return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
    try:
        value = ACTIVITY_FEEDBACK_STORE.save(
            uid(), source, activity_id, request.get_json(silent=True) or {})
        clear_cache(f'activity-ai:v1:{source}:{activity_id}', user_id=uid())
        return jsonify({'ok': True, 'activityId': activity_id, 'source': source,
                        'feedback': value})
    except (TypeError, ValueError) as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return _server_error(exc, 'activity_feedback.save_failed',
                             message='Passkänslan kunde inte sparas.')


@app.get('/api/activities/<int:activity_id>/treadmill')
def activity_treadmill_get(activity_id):
    raw = _stored_activity_for_user(activity_id, uid())
    if raw is None:
        return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
    speeds = _treadmill_speeds(activity_id, uid())
    return jsonify({'activityId': activity_id, 'treadmill': treadmill.is_treadmill(raw),
                    'laps': {str(k): v for k, v in speeds.items()}})


@app.put('/api/activities/<int:activity_id>/treadmill')
def activity_treadmill_save(activity_id):
    """Spara bandets fart per varv och räkna om passets utförandeanalys."""
    raw = _stored_activity_for_user(activity_id, uid())
    if raw is None:
        return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
    if not treadmill.is_treadmill(raw):
        return _api_error('not_treadmill', 'Bandets fart kan bara anges för löpbandspass.', 400)
    try:
        speeds = treadmill.clean_speeds(request.get_json(silent=True) or {})
    except ValueError as exc:
        return _api_error('invalid_speed', str(exc), 400)
    key = treadmill.CACHE_KEY.format(activity_id)
    try:
        if speeds:
            set_cache(key, {'laps': speeds, 'savedAt': time.time()}, uid())
        else:
            clear_cache(key, user_id=uid())
        clear_cache(f'activity-ai:v1:garmin:{activity_id}', user_id=uid())
        updated = _refresh_executions_for_activity(raw, activity_id, uid(), uname())
        activity_day = str(raw.get('startTimeLocal') or '')[:10]
        if activity_day == datetime.now(LOCAL_TZ).date().isoformat():
            # Dagens analys bygger på passets tempo och ska inte leva kvar med klockans.
            clear_cache('training_review', user_id=uid())
        if not APP_TESTING:
            try:
                refresh_race_prediction_async(uid(), uname(), force_garmin=False)
            except Exception:
                logger.exception('Race prediction refresh could not start', extra={
                    'event': 'race_predictor.refresh_start_failed', 'user_id': uid()})
        return jsonify({'ok': True, 'activityId': activity_id,
                        'laps': speeds, 'executions': updated})
    except Exception as exc:
        return _server_error(exc, 'treadmill.save_failed',
                             message='Bandets fart kunde inte sparas.')


def _activity_names(user_id):
    """Atletens egna passnamn (activity_names.py), {"<activityId>": namn}."""
    row = get_cache(activity_names.CACHE_KEY, user_id)
    return row[0] if row and isinstance(row[0], dict) else {}


def _named_detail(detail, activity_id):
    detail = dict(detail)
    detail.setdefault('id', activity_id)
    return activity_names.apply(detail, _activity_names(uid()), key='name')


@app.put('/api/activities/<int:activity_id>/name')
def activity_name_save(activity_id):
    """Ge ett Garminpass ett eget namn; tomt namn återställer Garmins."""
    raw = _stored_activity_for_user(activity_id, uid())
    if raw is None:
        return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
    try:
        name = activity_names.clean_name((request.get_json(silent=True) or {}).get('name'))
    except ValueError as exc:
        return _api_error('invalid_name', str(exc), 400)
    try:
        names = activity_names.with_name(_activity_names(uid()), activity_id, name)
        set_cache(activity_names.CACHE_KEY, names, uid())
        original = raw.get('activityName') or ''
        return jsonify({'ok': True, 'activityId': activity_id, 'name': name or original,
                        'originalName': original, 'customName': name is not None})
    except Exception as exc:
        return _server_error(exc, 'activity_name.save_failed',
                             message='Namnet kunde inte sparas.')


def _refresh_executions_for_activity(raw, activity_id, user_id, username):
    """Räkna om utförandet för planpass som bedömts mot den här aktiviteten."""
    updated = []
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT * FROM plan_sessions WHERE user_id=%s
                AND execution->>'activityId' = %s''', (user_id, str(activity_id)))
            sessions = cur.fetchall()
        with conn.cursor() as cur:
            for session in sessions:
                execution = _build_session_execution(
                    session, [raw], None, user_id, username=username,
                    lactate_hr=_latest_lactate_hr(user_id))
                if not execution:
                    continue
                cur.execute('''UPDATE plan_sessions SET execution = %s
                    WHERE id = %s AND user_id = %s''',
                            (psycopg2.extras.Json(execution), session['id'], user_id))
                updated.append({'id': session['id'], 'headline': execution.get('headline')})
        conn.commit()
    if updated:
        _progress_upcoming_safe(user_id)
    return updated


def _activity_ai_detail(activity_id, source, user_id, username):
    """Load an owned activity from the detail cache used by the open modal."""
    if source == 'strava':
        if not _strava_connected(username):
            return None
        cache_key = f'strava:activity-detail:{activity_id}'
        cached = get_cache(cache_key, user_id)
        if cached:
            return dict(cached[0])
        detail = strava_integration.activity_detail(
            _strava_access_token(username), activity_id)
        athlete_id = _strava_profile(username).get('athleteId')
        detail_athlete_id = detail.pop('_athleteId', None)
        if athlete_id and detail_athlete_id and int(detail_athlete_id) != int(athlete_id):
            return None
        set_cache(cache_key, detail, user_id)
        return detail

    raw = _stored_activity_for_user(activity_id, user_id)
    if raw is None:
        return None
    cached = get_cache(f'activity-detail:v2:{activity_id}', user_id)
    if cached:
        detail = dict(cached[0])
    else:
        strength_exercises = _stored_strength_exercises(activity_id, user_id) \
            if _is_strength_activity(raw) else []
        detail = normalize_activity_detail(
            raw=raw, strength_exercises=strength_exercises)
    detail = _with_belt_speeds(detail, raw, activity_id, user_id)
    detail['source'] = 'garmin'
    return detail


def _activity_ai_plan_context(activity, user_id):
    day_text = str(activity.get('date') or '')[:10]
    try:
        activity_day = date.fromisoformat(day_text)
    except ValueError:
        return None
    week, dow = _iso_week_dow(activity_day)
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT title,type,km,detail,status,execution
                FROM plan_sessions WHERE user_id=%s AND week=%s AND dow=%s
                ORDER BY CASE WHEN status='completed' THEN 0 ELSE 1 END, id LIMIT 1''',
                        (user_id, week, dow))
            row = cur.fetchone()
    return dict(row) if row else None


def _activity_ai_series_summary(series):
    points = [point for point in (series or []) if isinstance(point, dict)]
    if not points:
        return None

    def mean(key, subset):
        values = [float(point[key]) for point in subset
                  if isinstance(point.get(key), (int, float))]
        return round(sum(values) / len(values), 1) if values else None

    middle = max(1, len(points) // 2)
    first, second = points[:middle], points[middle:]
    return {
        'samples': len(points),
        'firstHalf': {key: mean(key, first) for key in ('heartRate', 'pace', 'power')},
        'secondHalf': {key: mean(key, second) for key in ('heartRate', 'pace', 'power')},
    }


def _activity_ai_prompt(activity, planned, feedback=None):
    evidence = {
        'activity': {
            'name': activity.get('name'), 'type': activity.get('type'),
            'date': activity.get('date'), 'source': activity.get('source'),
            'overview': activity.get('overview') or {},
            'laps': (activity.get('laps') or [])[:60],
            'heartRateZones': activity.get('heartRateZones') or [],
            'powerZones': activity.get('powerZones') or [],
            'seriesTrend': _activity_ai_series_summary(activity.get('series')),
            'strengthExercises': activity.get('strengthExercises') or [],
            'exerciseSets': (activity.get('exerciseSets') or [])[:80],
        },
        'plannedSession': planned,
        'athleteFeedback': feedback or None,
    }
    if activity.get('treadmill'):
        # Klockans fart på band är en handledsgissning; bandets fart är sanningen.
        evidence['treadmill'] = (
            'Treadmill run. Laps with beltKmh use the belt speed the athlete entered, so their '
            'pace is exact and constant within the lap. ' + (
                'The overview distance/pace is recomputed from those laps.' if activity.get('beltSpeeds')
                else 'No belt speeds entered yet: watch pace, distance and lap-to-lap pace changes '
                     'are wrist estimates. Do NOT judge pace, pace consistency or fade; judge heart '
                     'rate only and tell the athlete to enter the belt speeds on the activity.'))
        # Tempokurvan är alltid klockans, även när varven har bandets fart.
        trend = evidence['activity']['seriesTrend']
        if trend:
            evidence['activity']['seriesTrend'] = {
                k: ({kk: vv for kk, vv in v.items() if kk != 'pace'} if isinstance(v, dict) else v)
                for k, v in trend.items()}
    return f'''Analyze one completed workout retrospectively. Be an evidence-driven running and
strength coach. Use only the supplied measurements. Compare against the planned session when one
exists; otherwise assess pacing consistency, heart-rate response, power, elevation, laps, and the
workout's likely purpose without inventing a target. Pace values are seconds per kilometer. Be
direct when execution missed the plan and specific when it went well. Do not diagnose illness or
injury. Write all user-facing text in Swedish.

MEASURED WORKOUT DATA:
{json.dumps(evidence, ensure_ascii=False, default=str)}

Respond ONLY with valid JSON:
{{
  "tone": "good|mixed|warning|neutral",
  "headline": "a concrete assessment, max 9 words",
  "summary": "2-4 concise sentences using the most relevant measured numbers",
  "highlights": ["2-4 short factual observations"],
  "nextStep": "one useful takeaway for the next similar workout"
}}'''


def _normalize_activity_ai_response(payload):
    if not isinstance(payload, dict):
        raise ValueError('AI-svaret är inte ett objekt.')
    tone = str(payload.get('tone') or 'neutral').lower()
    if tone not in {'good', 'mixed', 'warning', 'neutral'}:
        tone = 'neutral'
    headline = str(payload.get('headline') or '').strip()[:160]
    summary = str(payload.get('summary') or '').strip()[:1200]
    next_step = str(payload.get('nextStep') or '').strip()[:500]
    highlights = [str(item).strip()[:300] for item in (payload.get('highlights') or [])
                  if str(item).strip()][:4]
    if not headline or not summary:
        raise ValueError('AI-svaret saknar rubrik eller sammanfattning.')
    return {
        'tone': tone, 'headline': headline, 'summary': summary,
        'highlights': highlights, 'nextStep': next_step,
        'generatedAt': datetime.now(timezone.utc).isoformat(),
    }


# En analys per pass räcker, men två klick i rad (eller två flikar) startade
# tidigare två parallella LLM-anrop som båda drog kvot och båda kunde falla på
# 429. Låset gör att bara den första genererar; resten väntar in cachen.
_ai_overview_locks = {}
_ai_overview_locks_guard = threading.Lock()


def _ai_overview_lock(key):
    with _ai_overview_locks_guard:
        lock = _ai_overview_locks.get(key)
        if lock is None:
            lock = _ai_overview_locks[key] = threading.Lock()
        return lock


@app.post('/api/activities/<int:activity_id>/ai-overview')
def activity_ai_overview(activity_id):
    """Create once, cache permanently, and return an AI review for any owned workout."""
    if activity_id <= 0:
        return _api_error('invalid_activity_id', 'Aktivitets-id är ogiltigt.', 400)
    source = 'strava' if request.args.get('source') == 'strava' else 'garmin'
    cache_key = f'activity-ai:v1:{source}:{activity_id}'
    cached = get_cache(cache_key, uid())
    if cached:
        return jsonify({'overview': cached[0], 'cached': True})
    if not llm_available():
        return _api_error('ai_not_configured', 'AI-analysen är inte konfigurerad.', 503)
    try:
        with _ai_overview_lock(f'{uid()}:{cache_key}'):
            # Kan ha fyllts i medan vi väntade på låset.
            cached = get_cache(cache_key, uid())
            if cached:
                return jsonify({'overview': cached[0], 'cached': True})
            activity = _activity_ai_detail(activity_id, source, uid(), uname())
            if activity is None:
                return _api_error('activity_not_found', 'Aktiviteten hittades inte.', 404)
            activity['source'] = source
            planned = _activity_ai_plan_context(activity, uid())
            feedback = ACTIVITY_FEEDBACK_STORE.get(uid(), source, activity_id)
            text = call_llm(_activity_ai_prompt(activity, planned, feedback),
                            max_tokens=800, json_mode=True)
            cleaned = text.strip().replace('```json', '').replace('```', '').strip()
            overview = _normalize_activity_ai_response(json.loads(cleaned))
            set_cache(cache_key, overview, uid())
            return jsonify({'overview': overview, 'cached': False})
    except LLMQuotaError as exc:
        # Väntat och övergående — logga som varning utan stack trace så att
        # riktiga fel fortsätter synas i loggen.
        logger.warning('AI overview hit provider quota', extra={
            'event': 'activity.ai_quota',
            'request_id': _request_id(),
            'activity_id': activity_id,
            'retry_after_s': exc.retry_after,
        })
        return _api_error('ai_quota_exceeded',
                          'AI-kvoten är slut just nu. Försök igen om en stund.', 429,
                          extra={'retryAfter': exc.retry_after})
    except (ValueError, json.JSONDecodeError) as exc:
        return _server_error(exc, 'activity.ai_invalid_response', status=502,
                             code='ai_invalid_response',
                             message='AI-översikten fick ett ogiltigt svar.')
    except Exception as exc:
        return _server_error(exc, 'activity.ai_failed', status=502,
                             code='ai_provider_error',
                             message='AI-översikten kunde inte skapas just nu.')

# ─────────────────────────────────────────────
# WEBBNOTISER (Web Push)
# ─────────────────────────────────────────────
# På iPhone måste sajten läggas till på hemskärmen innan Safari ens tillåter
# att fråga om lov — push från en vanlig flik är blockerat av Apple. Servern
# märker inget av det; den skickar likadant oavsett plattform.
VAPID_PUBLIC_KEY  = config.get('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = config.get('VAPID_PRIVATE_KEY', '')
VAPID_SUBJECT     = config.get('VAPID_SUBJECT', 'mailto:hugo.erixon13@gmail.com')
# En morgonrapport som kommer kl 20 ar inte en morgonrapport.
MORNING_REPORT_HOURS = (
    int(config.get('MORNING_REPORT_FROM', '5')),
    int(config.get('MORNING_REPORT_TO', '11')))


def push_available():
    return bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and webpush is not None)


def _forget_subscription(endpoint):
    """Ta bort en prenumeration som push-tjänsten sagt är död."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM push_subscriptions WHERE endpoint=%s', (endpoint,))
            conn.commit()
    except Exception as exc:
        print('push: kunde inte rensa prenumeration:', exc)


def push_url_for(client, url):
    """Länken en notis ska öppna på en viss klient.

    Webbsidans länkar ('/', '/?activity=…') pekas om till mobilappen ('/app/',
    '/app/?activity=…') för enheter som prenumererat från appen. iPhone öppnar
    en länk utanför hemskärmsappens scope i Safari, så det här är skillnaden
    mellan att landa i appen och att landa på fel ställe."""
    url = url or '/'
    if client == 'app' and url.startswith('/') and not url.startswith('/app/'):
        return '/app' + url
    return url


def send_push(user_id, title, body, url='/', tag='trainyze'):
    """Skicka en notis till alla enheter en användare registrerat.

    Returnerar antalet enheter som tog emot den. Prenumerationer som svarar
    404/410 är permanent döda — då har appen avinstallerats eller ikonen
    raderats — och rensas bort direkt, annars växer tabellen med skräp."""
    if not push_available():
        return 0
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT endpoint, p256dh, auth, client, language FROM push_subscriptions
                    WHERE user_id=%s''', (user_id,))
                rows = cur.fetchall()
    except Exception as exc:
        print('push: kunde inte läsa prenumerationer:', exc)
        return 0

    sent = 0
    for row in rows:
        endpoint, p256dh, auth = row[:3]
        client = row[3] if len(row) > 3 else 'web'
        english_app = client == 'app' and app_language(row[4] if len(row) > 4 else None) == 'en'
        display_title = title
        if english_app and (not tag.startswith('activity-') or tag == 'activity-synced' or title == 'Nytt pass'):
            display_title = english_text(title)
        payload = json.dumps({'title': display_title, 'body': english_push_body(body) if english_app else body,
                              'url': push_url_for(client, url), 'tag': tag})
        try:
            webpush(
                subscription_info={'endpoint': endpoint,
                                   'keys': {'p256dh': p256dh, 'auth': auth}},
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={'sub': VAPID_SUBJECT},
                timeout=15)
            sent += 1
            try:
                with db() as conn:
                    with conn.cursor() as cur:
                        cur.execute('UPDATE push_subscriptions SET last_ok=%s WHERE endpoint=%s',
                                    (time.time(), endpoint))
                    conn.commit()
            except Exception:
                pass
        except WebPushException as exc:
            status = getattr(exc.response, 'status_code', None)
            if status in (404, 410):
                logger.info('Dropping dead push subscription', extra={
                    'event': 'push.subscription_gone', 'user_id': user_id, 'status': status})
                _forget_subscription(endpoint)
            else:
                logger.warning('Push delivery failed', extra={
                    'event': 'push.failed', 'user_id': user_id, 'status': status,
                    'detail': str(exc)[:200]})
        except Exception as exc:
            logger.warning('Push delivery error', extra={
                'event': 'push.error', 'user_id': user_id, 'detail': str(exc)[:200]})
    return sent


@app.get('/api/push/key')
def push_public_key():
    """Publika VAPID-nyckeln som webbläsaren prenumererar med."""
    return jsonify({'key': VAPID_PUBLIC_KEY, 'available': push_available()})


@app.post('/api/push/subscribe')
def push_subscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    keys = data.get('keys') or {}
    p256dh, auth = keys.get('p256dh'), keys.get('auth')
    client = 'app' if data.get('client') == 'app' else 'web'
    language = app_language(request.headers.get(LANGUAGE_HEADER)) if client == 'app' else 'sv'
    if not endpoint or not p256dh or not auth:
        return _api_error('invalid_subscription', 'Prenumerationen saknar nycklar.', 400)
    try:
        with db() as conn:
            with conn.cursor() as cur:
                # Samma enhet kan prenumerera om efter en omregistrering; då ska
                # raden bytas ut, och byter användare på enheten ska den följa med.
                cur.execute('''INSERT INTO push_subscriptions
                        (endpoint, user_id, p256dh, auth, created_at, client, language)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (endpoint) DO UPDATE SET
                        user_id=EXCLUDED.user_id, p256dh=EXCLUDED.p256dh,
                        auth=EXCLUDED.auth, client=EXCLUDED.client, language=EXCLUDED.language''',
                    (endpoint, uid(), p256dh, auth, time.time(), client, language))
            conn.commit()
    except Exception as exc:
        return _server_error(exc, 'push.subscribe_failed',
                             message='Kunde inte spara notisinställningen.')
    logger.info('Push subscription stored', extra={
        'event': 'push.subscribed', 'user_id': uid()})
    return jsonify({'ok': True})


@app.post('/api/push/unsubscribe')
def push_unsubscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    if not endpoint:
        return _api_error('invalid_subscription', 'Ingen prenumeration angiven.', 400)
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM push_subscriptions WHERE endpoint=%s AND user_id=%s',
                            (endpoint, uid()))
            conn.commit()
    except Exception as exc:
        return _server_error(exc, 'push.unsubscribe_failed',
                             message='Kunde inte ta bort notisinställningen.')
    return jsonify({'ok': True})


@app.get('/api/push/status')
def push_status():
    """Hur många enheter den inloggade användaren har registrerat."""
    count = 0
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM push_subscriptions WHERE user_id=%s', (uid(),))
                count = cur.fetchone()[0]
    except Exception as exc:
        print('push status:', exc)
    return jsonify({'devices': count, 'available': push_available()})


@app.post('/api/push/test')
def push_test():
    """Skicka en testnotis så att uppsättningen går att verifiera på riktigt."""
    if not push_available():
        return _api_error('push_not_configured', 'Notiser är inte konfigurerade på servern.', 503)
    sent = send_push(uid(), 'Trainyze', 'Testnotis — notiser fungerar.', url='/?vy=morgon',
                     tag='push-test')
    if not sent:
        return _api_error('no_devices',
                          'Ingen enhet tog emot notisen. Aktivera notiser på enheten först.', 404)
    return jsonify({'ok': True, 'devices': sent})


# ─────────────────────────────────────────────
# HRV-LOGIK (Garmin HRV Status + personlig baslinje)
# ─────────────────────────────────────────────
# Garmin returnerar:
#   status: BALANCED / UNBALANCED / LOW / POOR / NONE  (trend över 7-dygns-snitt mot baslinje)
#   baseline: { lowUpper, balancedLow, balancedUpper }  (din personliga balanced-range)
# Primär signal = Garmins status (samma symbol som i Garmin Connect-appen).
# Sekundär finmätare = gårnattens HRV relativt baslinjebandet + råförhållande mot veckosnitt.

HRV_STATUS_LIGHT = {       # status → trafikljus
    'BALANCED':   'green',
    'UNBALANCED': 'amber',
    'LOW':        'red',
    'POOR':       'red',
    'NONE':       None,
}
HRV_STATUS_CAP = {         # status → taklimit för HRV-komponenten i CNS (trendstraff)
    'BALANCED':   100,
    'UNBALANCED':  80,
    'LOW':         60,
    'POOR':        45,
    'NONE':        None,
}
HRV_STATUS_VERDICT = {     # status → kort verdikt
    'BALANCED':   'HRV balanserad — autonoma nervsystemet ligger i ditt normala spann',
    'UNBALANCED': 'HRV i obalans — utanför ditt normala spann, träna med viss försiktighet',
    'LOW':        'HRV låg — under baslinjen, prioritera återhämtning',
    'POOR':       'HRV mycket låg — längre låg trend, vila rekommenderas',
    'NONE':       'Inte tillräckligt med baslinjedata ännu',
}

def hrv_component(last_night, low_upper, balanced_low, status, raw_pct):
    """
    HRV-komponent (0–100) för CNS-scoren.
    Bygger på gårnattens HRV relativt din personliga baslinje (samma som Garmins nattprick),
    med ett tak baserat på Garmins trendstatus. Faller tillbaka på råförhållande om baslinje saknas.
    """
    pos = None
    if last_night and balanced_low and low_upper:
        if last_night >= balanced_low:
            pos = 100.0
        elif last_night >= low_upper:
            span = balanced_low - low_upper
            pos = 70 + 30 * (last_night - low_upper) / span if span else 85.0
        else:
            pos = max(25.0, 70 * last_night / low_upper)
    cap = HRV_STATUS_CAP.get((status or 'NONE').upper())
    if pos is None:
        # Ingen baslinje → använd råförhållande (gammal metod) som fallback
        if raw_pct is None:
            return cap  # kan vara None
        pos = min(raw_pct, 100)
    if cap is None:
        return round(pos)
    return round(min(pos, cap))

def hrv_signal(status, last_night, weekly):
    """
    Returnerar (light, verdict) för trafikljuset.
    Primärt Garmins status; om den saknas faller vi tillbaka på Kiviniemi ±5% mot veckosnitt.
    """
    st = (status or 'NONE').upper()
    light = HRV_STATUS_LIGHT.get(st)
    if light:
        return light, HRV_STATUS_VERDICT.get(st, st.title())
    # Fallback: råförhållande
    if last_night and weekly:
        diff = (last_night - weekly) / weekly * 100
        if diff >= 5:   return 'green', f'HRV +{diff:.0f}% vs weekly avg — train hard'
        if diff <= -5:  return 'red',   f'HRV {diff:.0f}% vs weekly avg — rest or Z2'
        return 'amber', f'HRV {diff:+.0f}% vs weekly avg — normal session'
    return 'amber', 'HRV data unavailable'


def safe_health_fetch(label, default, fetcher):
    try:
        value = fetcher()
        return default if value is None else value
    except Exception as e:
        print(f'Garmin health {label} unavailable: {e}', flush=True)
        return default


def has_health_payload(result):
    return any([
        result.get('readiness', {}).get('score') is not None,
        result.get('hrv', {}).get('lastNightAvg') is not None,
        result.get('restingHR', {}).get('value') is not None,
        result.get('sleep', {}).get('totalSec') is not None,
        result.get('bodyBattery', {}).get('max') is not None,
        result.get('stress', {}).get('avg') is not None,
        result.get('respiration', {}).get('avg') is not None,
        result.get('spo2', {}).get('avg') is not None,
    ])


def has_sleep_levels(result):
    return bool(((result or {}).get('sleep') or {}).get('levels'))


def health_sleep_is_fallback(result):
    """Kommer sömnen i payloaden från en tidigare natt än den den visas som?

    Flaggan sätts på två ställen med olika form: ögonblicksbilden ur databasen
    märker hela payloaden, medan det live-hämtade svaret bara märker sömnblocket
    (`sleep.fallback`) eftersom resten av dagens siffror är färska. Ett enkelt
    `result.get('fallback')` missar därför precis det fall flaggan finns för —
    natten som ännu inte hunnit synka från klockan."""
    if not isinstance(result, dict):
        return False
    return bool(result.get('fallback') or (result.get('sleep') or {}).get('fallback'))


def health_sleep_source_date(result):
    """Vilken natt sömnen i payloaden faktiskt kommer från (ISO-datum)."""
    if not isinstance(result, dict):
        return None
    sleep = result.get('sleep') or {}
    return sleep.get('sourceDate') or result.get('sourceDate') or result.get('date')


def latest_health_snapshot(user_id, display_date):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, sleep_score, sleep_hours, deep_pct, rem_pct,
                                  hrv_avg, resting_hr, body_battery, stress_avg,
                                  readiness, hrv_component
                           FROM health_history
                           WHERE user_id=%s AND (
                               sleep_score IS NOT NULL OR sleep_hours IS NOT NULL OR
                               hrv_avg IS NOT NULL OR resting_hr IS NOT NULL OR
                               body_battery IS NOT NULL OR stress_avg IS NOT NULL
                           )
                           ORDER BY date DESC LIMIT 1''', (user_id,))
            row = cur.fetchone()
    if not row:
        return None

    (source_date, sleep_score, sleep_hours, deep_pct, rem_pct, hrv_avg, resting_hr,
     body_battery, stress_avg, readiness, hrv_comp) = row
    total_sec = round(float(sleep_hours) * 3600) if sleep_hours is not None else None
    snapshot = {
        'date': display_date,
        'sourceDate': source_date.isoformat() if hasattr(source_date, 'isoformat') else source_date,
        'fallback': True,
        'readiness': {'score': readiness, 'level': None, 'feedback': None},
        'hrv': {'lastNightAvg': hrv_avg, 'weeklyAvg': None, 'status': None, 'pct': None,
                'balancedLow': None, 'balancedUpper': None, 'lowUpper': None,
                'component': hrv_comp, 'light': 'amber', 'verdict': 'Senaste sparade HRV'},
        'restingHR': {'value': resting_hr, 'sevenDayAvg': None, 'min': None},
        'sleep': {'totalSec': total_sec, 'deepSec': None, 'remSec': None, 'score': sleep_score,
                  'deepPct': deep_pct or 0, 'remPct': rem_pct or 0, 'levels': [],
                  'startGMT': None, 'endGMT': None},
        'bodyBattery': {'current': body_battery, 'max': body_battery, 'charged': None, 'drained': None},
        'stress': {'avg': stress_avg, 'max': None},
        'respiration': {'avg': None, 'sleepAvg': None},
        'spo2': {'avg': None, 'min': None},
    }
    snapshot['cns'] = {'score': _cns_score_from_health(snapshot)}
    return snapshot



def _fetch_live_health(user_id, username):
    """Hämta dagens hälsodata från Garmin, cacha den och spara dagens rad.

    Delas av /api/health och allt som läser beredskapen i bakgrunden
    (morgonrapport, coach, widget). Förut fylldes cachen bara när någon
    öppnade sidan, och synken tömmer den var 15:e minut — däremellan räknade
    bakgrunden CNS ur health_history, utan Garmins beredskap och utan
    HRV-komponent, och fick fram ett helt annat tal (91 mot 64 samma dag)."""
    today = date.today().isoformat()
    client = get_garmin(username)
    sleep     = safe_health_fetch('sleep', {}, lambda: client.get_sleep_data(today))
    hrv       = safe_health_fetch('hrv', {}, lambda: client.get_hrv_data(today))
    bb        = safe_health_fetch('body battery', [], lambda: client.get_body_battery(today, today))
    steps     = safe_health_fetch('steps', [], lambda: client.get_steps_data(today))
    readiness = safe_health_fetch('training readiness', [], lambda: client.get_training_readiness(today))
    hr        = safe_health_fetch('heart rates', {}, lambda: client.get_heart_rates(today))
    resp      = safe_health_fetch('respiration', {}, lambda: client.get_respiration_data(today))
    spo2      = safe_health_fetch('spo2', {}, lambda: client.get_spo2_data(today))
    summary   = safe_health_fetch('daily summary', {}, lambda: client.get_user_summary(today))

    sleep = sleep if isinstance(sleep, dict) else {}
    hrv = hrv if isinstance(hrv, dict) else {}
    bb = bb if isinstance(bb, list) else []
    steps = steps if isinstance(steps, list) else []
    readiness = readiness if isinstance(readiness, list) else []
    hr = hr if isinstance(hr, dict) else {}
    resp = resp if isinstance(resp, dict) else {}
    spo2 = spo2 if isinstance(spo2, dict) else {}

    sleep_source_date = today
    if not (sleep.get('sleepLevels') or sleep.get('sleepMovement')):
        previous_day = (date.today() - timedelta(days=1)).isoformat()
        previous_sleep = safe_health_fetch('sleep fallback', {}, lambda: client.get_sleep_data(previous_day))
        if isinstance(previous_sleep, dict) and (previous_sleep.get('sleepLevels') or previous_sleep.get('sleepMovement')):
            sleep = previous_sleep
            sleep_source_date = previous_day

    s = sleep.get('dailySleepDTO', {})
    total_sleep_sec = s.get('sleepTimeSeconds', 0)
    deep_sec  = s.get('deepSleepSeconds', 0)
    rem_sec   = s.get('remSleepSeconds', 0)
    sleep_scores = s.get('sleepScores') or {}
    sleep_score_val = sleep_scores.get('overall', {}).get('value') if isinstance(sleep_scores, dict) else None

    hrv_sum  = hrv.get('hrvSummary', {})
    hrv_base = hrv_sum.get('baseline') or {}
    hrv_ln   = hrv_sum.get('lastNightAvg')
    hrv_wk   = hrv_sum.get('weeklyAvg')
    hrv_st   = hrv_sum.get('status')
    hrv_pct  = round((hrv_ln / hrv_wk) * 100) if hrv_wk and hrv_ln else None
    hrv_comp = hrv_component(hrv_ln, hrv_base.get('lowUpper'), hrv_base.get('balancedLow'), hrv_st, hrv_pct)
    hrv_lt, hrv_verdict = hrv_signal(hrv_st, hrv_ln, hrv_wk)

    bb_today = bb[0] if bb and isinstance(bb[0], dict) else {}
    bb_vals  = bb_today.get('bodyBatteryValuesArray') or []
    bb_points = [v[1] for v in bb_vals if v and len(v) > 1 and v[1] is not None]
    bb_now   = bb_points[-1] if bb_points else None
    bb_max   = max(bb_points, default=None)

    ready    = _daily_readiness_entry(readiness)
    sleep_hours_val = round(total_sleep_sec / 3600, 2) if total_sleep_sec else None
    deep_pct_val = round(deep_sec / total_sleep_sec * 100) if total_sleep_sec else 0
    rem_pct_val = round(rem_sec / total_sleep_sec * 100) if total_sleep_sec else 0
    light_pct_val = round((s.get('lightSleepSeconds') or 0) / total_sleep_sec * 100) if total_sleep_sec else 0
    awake_pct_val = round((s.get('awakeSleepSeconds') or 0) / total_sleep_sec * 100) if total_sleep_sec else 0
    sleep_start_str = _local_sleep_stamp(s, 'sleepStartTimestampGMT')

    stress_ctx, stress_acts = _trainyze_stress_context(user_id, days=35, extra_today={
        'date': today,
        'hrv_avg': hrv_ln,
        'resting_hr': hr.get('restingHeartRate'),
        'sleep_hours': sleep_hours_val,
    })
    day_ctx = stress_ctx['by_date'].get(today) or {}
    rhr_base = day_ctx.get('rhr_base') or hr.get('lastSevenDaysAvgRestingHeartRate') or hr.get('restingHeartRate')
    computed_stress = stress_model.compute_intraday_stress(
        hr.get('heartRateValues') or [],
        step_buckets=steps,
        activity_windows=_activity_windows_for_day(stress_acts, today),
        rhr_base=rhr_base,
        hrv_readings=hrv.get('hrvReadings') or [],
        hrv_base_ln=day_ctx.get('hrv_base_ln'),
        hrv_sd_ln=day_ctx.get('hrv_sd_ln'),
        morning_z=day_ctx.get('z_total') or 0.0,
    )
    if computed_stress is None:
        computed_stress = {
            'avg': day_ctx.get('score'),
            'max': None,
            'day': None,
            'source': 'trainyze_daily',
        }

    trainyze_sleep_score, trainyze_cns = _compute_trainyze_sleep_and_cns(
        user_id,
        today,
        sleep_hours=sleep_hours_val,
        deep_pct=deep_pct_val if total_sleep_sec else None,
        rem_pct=rem_pct_val if total_sleep_sec else None,
        awake_pct=awake_pct_val if total_sleep_sec else None,
        sleep_start=sleep_start_str,
        hrv_avg=hrv_ln,
        resting_hr=hr.get('restingHeartRate'),
        activities=stress_acts,
    )
    effective_sleep_score = trainyze_sleep_score if trainyze_sleep_score is not None else sleep_score_val

    result = {
        'date': today,
        'readiness':   {'score': ready.get('score'), 'level': ready.get('level'), 'feedback': ready.get('feedbackShort')},
        'hrv':         {'lastNightAvg': hrv_ln, 'weeklyAvg': hrv_wk, 'status': hrv_st, 'pct': hrv_pct,
                        'balancedLow': hrv_base.get('balancedLow'), 'balancedUpper': hrv_base.get('balancedUpper'),
                        'lowUpper': hrv_base.get('lowUpper'), 'component': hrv_comp,
                        'light': hrv_lt, 'verdict': hrv_verdict},
        'restingHR':   {'value': hr.get('restingHeartRate'), 'sevenDayAvg': hr.get('lastSevenDaysAvgRestingHeartRate'), 'min': hr.get('minHeartRate')},
        'sleep':       {'totalSec': total_sleep_sec, 'deepSec': deep_sec, 'remSec': rem_sec, 'score': effective_sleep_score,
                        'scoreSource': 'trainyze' if trainyze_sleep_score is not None else 'garmin',
                        'deepPct': deep_pct_val,
                        'remPct':  rem_pct_val,
                        'lightPct': light_pct_val,
                        'awakePct': awake_pct_val,
                        'levels': (sleep.get('sleepLevels') or sleep.get('sleepMovement') or []),
                        'sourceDate': sleep_source_date,
                        'fallback': sleep_source_date != today,
                        'startGMT': s.get('sleepStartTimestampGMT'),
                        'endGMT':   s.get('sleepEndTimestampGMT')},
        'bodyBattery': {'current': bb_now, 'max': bb_max, 'charged': bb_today.get('charged'), 'drained': bb_today.get('drained')},
        'stress':      computed_stress,
        **_breathing_metrics(resp, spo2),
        'daily':       _daily_activity(summary),
    }
    result['restOrTrain'] = compute_bevel_rest_or_train(result)
    has_payload = has_health_payload(result)
    if not has_payload:
        snapshot = latest_health_snapshot(user_id, today)
        if snapshot:
            result = snapshot
            result['restOrTrain'] = compute_bevel_rest_or_train(result)
            has_payload = True
    if trainyze_cns and trainyze_cns.get('score') is not None:
        result['cns'] = trainyze_cns
    else:
        result['cns'] = {'score': _cns_score_from_health(result)}
    if has_payload:
        set_cache('health', result, user_id)

    # Spara även till health_history så Analysis-fliken får dagens data direkt.
    # En natt som fallit tillbaka på gårdagen får aldrig skrivas under dagens
    # datum — då står gårdagens sömn som i natt tills den riktiga natten
    # synkar, och allt som läser historiken (morgonrapport, dagens analys)
    # bygger sitt omdöme på fel natt.
    try:
        if not has_payload or health_sleep_is_fallback(result):
            return result
        sl = result['sleep']
        daily_cal = result.get('daily') or {}
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''INSERT INTO health_history
                    (date, sleep_score, sleep_hours, deep_pct, rem_pct, hrv_avg, resting_hr, body_battery,
                     stress_avg, readiness, hrv_component, calories_total, calories_active, calories_bmr,
                     created_at, user_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (date, user_id) DO UPDATE SET
                        sleep_score=EXCLUDED.sleep_score, sleep_hours=EXCLUDED.sleep_hours,
                        deep_pct=EXCLUDED.deep_pct, rem_pct=EXCLUDED.rem_pct,
                        hrv_avg=EXCLUDED.hrv_avg, resting_hr=EXCLUDED.resting_hr,
                        body_battery=EXCLUDED.body_battery, stress_avg=EXCLUDED.stress_avg,
                        readiness=COALESCE(EXCLUDED.readiness, health_history.readiness),
                        hrv_component=COALESCE(EXCLUDED.hrv_component, health_history.hrv_component),
                        calories_total=COALESCE(EXCLUDED.calories_total, health_history.calories_total),
                        calories_active=COALESCE(EXCLUDED.calories_active, health_history.calories_active),
                        calories_bmr=COALESCE(EXCLUDED.calories_bmr, health_history.calories_bmr)''',
                    (today, sl.get('score'),
                     round(sl.get('totalSec', 0) / 3600, 2) if sl.get('totalSec') else None,
                     sl.get('deepPct'), sl.get('remPct'),
                     result['hrv'].get('lastNightAvg'),
                     result['restingHR'].get('value'),
                     result['bodyBattery'].get('max'),
                     result['stress'].get('avg'),
                     (result.get('readiness') or {}).get('score'),
                     result['hrv'].get('component'),
                     daily_cal.get('caloriesTotal'),
                     daily_cal.get('caloriesActive'),
                     daily_cal.get('caloriesBmr'),
                     time.time(), user_id))
            conn.commit()
    except Exception:
        pass

    return result


def _trainyze_stress_context(user_id, days=60, extra_today=None):
    """Beräkna Trainyzes Garmin-oberoende stressserie från rå hälsodata + pass."""
    health_rows = []
    acts = []
    if not APP_TESTING:
        since = (date.today() - timedelta(days=days + 32)).isoformat()
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute('''SELECT date, hrv_avg, resting_hr, sleep_hours
                                   FROM health_history
                                   WHERE user_id=%s AND date >= %s
                                   ORDER BY date''', (user_id, since))
                    health_rows = [
                        {'date': r[0], 'hrv_avg': r[1], 'resting_hr': r[2], 'sleep_hours': r[3]}
                        for r in cur.fetchall()
                    ]
                    cur.execute('''SELECT date, raw FROM activities
                                   WHERE user_id=%s AND date >= %s
                                   ORDER BY date''', (user_id, since))
                    acts = [{'date': r[0], 'raw': r[1]} for r in cur.fetchall()]
        except Exception:
            health_rows, acts = [], []

    if extra_today and extra_today.get('date'):
        t_date = extra_today['date']
        by_d = {r['date']: dict(r) for r in health_rows if r.get('date')}
        merged = by_d.get(t_date, {'date': t_date})
        for k in ('hrv_avg', 'resting_hr', 'sleep_hours'):
            if extra_today.get(k) is not None:
                merged[k] = extra_today[k]
        by_d[t_date] = merged
        health_rows = [by_d[k] for k in sorted(by_d)]

    return stress_model.compute_daily_stress_series(health_rows, acts), acts


def _activity_windows_for_day(activities, day_str):
    """Returnerar (start_ms, end_ms) i UTC epok-ms för pass som startat på day_str."""
    windows = []
    for act in activities or []:
        raw = act.get('raw') if isinstance(act.get('raw'), dict) else act
        start_raw = str(raw.get('startTimeLocal') or act.get('date') or '')[:19]
        if not start_raw.startswith(day_str):
            continue
        dur_sec = None
        try:
            dur_sec = float(raw.get('duration'))
        except (TypeError, ValueError):
            dur_sec = None
        if not dur_sec or dur_sec <= 0:
            continue
        dt = None
        for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S'):
            try:
                dt = datetime.strptime(start_raw, fmt).replace(tzinfo=LOCAL_TZ)
                break
            except ValueError:
                continue
        if dt is not None:
            s_ms = int(dt.timestamp() * 1000)
            windows.append((s_ms, s_ms + int(dur_sec * 1000)))
    return windows


def _compute_trainyze_sleep_and_cns(
    user_id,
    today_str,
    sleep_hours=None,
    deep_pct=None,
    rem_pct=None,
    awake_pct=None,
    sleep_start=None,
    hrv_avg=None,
    resting_hr=None,
    activities=None,
):
    """Beräknar Trainyzes Garmin-oberoende sömnpoäng och TL-drivna CNS-poäng."""
    prior_health = []
    acts = list(activities or [])
    if not APP_TESTING:
        since = (date.today() - timedelta(days=32)).isoformat()
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute('''SELECT date, hrv_avg, resting_hr, sleep_hours, sleep_start
                                   FROM health_history
                                   WHERE user_id=%s AND date >= %s AND date < %s
                                   ORDER BY date''', (user_id, since, today_str))
                    prior_health = [
                        {'date': r[0], 'hrv_avg': r[1], 'resting_hr': r[2],
                         'sleep_hours': r[3], 'sleep_start': r[4]}
                        for r in cur.fetchall()
                    ]
                    if activities is None:
                        cur.execute('''SELECT date, raw FROM activities
                                       WHERE user_id=%s AND date >= %s
                                       ORDER BY date''', (user_id, since))
                        acts = [{'date': r[0], 'raw': r[1]} for r in cur.fetchall()]
        except Exception:
            prior_health = []

    rhr_vals = [float(p['resting_hr']) for p in prior_health if p.get('resting_hr')]
    rhr_base = (sum(rhr_vals) / len(rhr_vals)) if rhr_vals else (float(resting_hr) if resting_hr else 50.0)
    max_hr = load_model.estimate_max_hr(acts)

    cutoff_28 = (date.fromisoformat(today_str) - timedelta(days=28)).isoformat()
    today_tl = 0.0
    hist_tl = 0.0
    for act in acts:
        d_str = str(act.get('date') or '')[:10]
        if not d_str:
            continue
        load = load_model.compute_activity_load(act.get('raw') or {}, rhr_base=rhr_base, max_hr=max_hr)
        if d_str == today_str:
            today_tl += load
        elif cutoff_28 <= d_str < today_str:
            hist_tl += load
    chronic_tl = hist_tl / 28.0 if hist_tl > 0 else None

    sleep_score = recovery_model.compute_sleep_score(
        sleep_hours=sleep_hours,
        deep_pct=deep_pct,
        rem_pct=rem_pct,
        awake_pct=awake_pct,
        sleep_start=sleep_start,
        hrv_avg=hrv_avg,
        resting_hr=resting_hr,
        prior_health=prior_health,
    )
    cns = recovery_model.compute_cns(
        hrv_avg=hrv_avg,
        resting_hr=resting_hr,
        sleep_score=sleep_score,
        prior_health=prior_health,
        today_tl=today_tl,
        chronic_tl=chronic_tl,
        sleep_hours=sleep_hours,
    )
    return sleep_score, cns


@app.get('/api/health')
def health_data():
    today = date.today().isoformat()
    row = get_cache('health', uid())
    if row and (time.time() - row[1]) < 10 * 60 and has_health_payload(row[0]) and (
            not health_sleep_is_fallback(row[0]) or has_sleep_levels(row[0])) and (
            (row[0].get('stress') or {}).get('source') in ('trainyze', 'trainyze_daily')) and (
            (row[0].get('cns') or {}).get('source') == 'trainyze'):
        return jsonify(row[0])

    if not _garmin_connected(uname()):
        snapshot = latest_health_snapshot(uid(), today)
        if snapshot:
            has_alt_source = _intervals_connected(uname()) or _samsung_has_import(uid())
            if has_alt_source:
                snapshot['notConnected'] = False
                snapshot['source'] = 'intervals' if _intervals_connected(uname()) else 'samsung'
            else:
                snapshot['notConnected'] = True
            stress_ctx, stress_acts = _trainyze_stress_context(uid(), days=35)
            snap_date = snapshot.get('sourceDate') or today
            day_score = (stress_ctx['by_date'].get(snap_date) or {}).get('score')
            if day_score is not None:
                snapshot['stress'] = {'avg': day_score, 'max': None, 'source': 'trainyze_daily'}
            sl = snapshot.get('sleep') or {}
            sh = round(sl['totalSec'] / 3600, 2) if sl.get('totalSec') else None
            t_sleep, t_cns = _compute_trainyze_sleep_and_cns(
                uid(),
                today,
                sleep_hours=sh,
                deep_pct=sl.get('deepPct') if sh else None,
                rem_pct=sl.get('remPct') if sh else None,
                hrv_avg=(snapshot.get('hrv') or {}).get('lastNightAvg'),
                resting_hr=(snapshot.get('restingHR') or {}).get('value'),
                activities=stress_acts,
            )
            if t_sleep is not None:
                sl['score'] = t_sleep
                sl['scoreSource'] = 'trainyze'
            if t_cns.get('score') is not None:
                snapshot['cns'] = t_cns
            return jsonify(snapshot)
        return jsonify({
            'date': today, 'fallback': True, 'notConnected': True,
            'readiness': {'score': None, 'level': None, 'feedback': None},
            'hrv': {'lastNightAvg': None, 'weeklyAvg': None, 'status': None, 'pct': None,
                    'balancedLow': None, 'balancedUpper': None, 'lowUpper': None,
                    'component': None, 'light': 'amber', 'verdict': 'Koppla ditt Garmin-konto'},
            'restingHR': {'value': None, 'sevenDayAvg': None, 'min': None},
            'sleep': {'totalSec': None, 'deepSec': None, 'remSec': None, 'score': None,
                      'deepPct': 0, 'remPct': 0, 'levels': [], 'startGMT': None, 'endGMT': None},
            'bodyBattery': {'current': None, 'max': None, 'charged': None, 'drained': None},
            'stress': {'avg': None, 'max': None},
            'respiration': {'avg': None, 'sleepAvg': None},
            'spo2': {'avg': None, 'min': None},
        })

    try:
        return jsonify(_fetch_live_health(uid(), uname()))
    except Exception as e:
        return _server_error(e, 'health.load_failed', message='Hälsodatan kunde inte hämtas.')


def _breathing_metrics(resp, spo2):
    avg_resp = resp.get('avgWakingRespirationValue') or resp.get('avgRespirationValue')
    sleep_resp = resp.get('avgSleepRespirationValue')
    avg_spo2 = spo2.get('averageSpO2')
    return {
        'respiration': {'avg': round(avg_resp) if avg_resp else None,
                        'sleepAvg': round(sleep_resp) if sleep_resp else None},
        'spo2': {'avg': round(avg_spo2) if avg_spo2 else None,
                 'min': spo2.get('lowestSpO2')},
    }


def _historical_garmin_sleep(username, day):
    night = safe_health_fetch('historical sleep', {}, lambda: get_garmin(username).get_sleep_data(day))
    night = night if isinstance(night, dict) else {}
    dto = night.get('dailySleepDTO') or {}
    total = dto.get('sleepTimeSeconds') if dto.get('calendarDate') in (None, day) else None
    if not total:
        return {}

    def pct(stage):
        seconds = dto.get(stage + 'SleepSeconds')
        return round(seconds / total * 100) if seconds is not None else None

    return {'sleep': {
        'sourceDate': day,
        'totalSec': total,
        'deepPct': pct('deep'),
        'remPct': pct('rem'),
        'lightPct': pct('light'),
        'awakePct': pct('awake'),
        'levels': night.get('sleepLevels') or [],
        'startGMT': dto.get('sleepStartTimestampGMT'),
        'endGMT': dto.get('sleepEndTimestampGMT'),
        'startLocal': _local_sleep_stamp(dto, 'sleepStartTimestampLocal'),
        'endLocal': _local_sleep_stamp(dto, 'sleepEndTimestampLocal'),
    }}


def _score_historical_night(user_id, day, stored):
    iso = day.isoformat()
    since = (day - timedelta(days=32)).isoformat()
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, sleep_hours, deep_pct, rem_pct, light_pct, awake_pct,
                                  sleep_start, sleep_end, hrv_avg, resting_hr
                           FROM health_history
                           WHERE user_id=%s AND date BETWEEN %s AND %s
                           ORDER BY date''', (user_id, since, iso))
            rows = cur.fetchall()

    prior = [row for row in rows if str(row['date']) < iso]
    night = next((row for row in rows if str(row['date']) == iso), {})
    sleep = {
        'sourceDate': iso,
        'totalSec': round(float(night['sleep_hours']) * 3600) if night.get('sleep_hours') is not None else None,
        'deepPct': night.get('deep_pct'), 'remPct': night.get('rem_pct'),
        'lightPct': night.get('light_pct'), 'awakePct': night.get('awake_pct'),
        'startLocal': night.get('sleep_start'), 'endLocal': night.get('sleep_end'),
    }
    sleep.update({key: value for key, value in stored.items() if value is not None})
    total = sleep['totalSec']
    sleep['score'] = recovery_model.compute_sleep_score(
        sleep_hours=round(total / 3600, 2) if total else None,
        deep_pct=sleep['deepPct'],
        rem_pct=sleep['remPct'],
        awake_pct=sleep['awakePct'],
        sleep_start=sleep['startLocal'],
        hrv_avg=night.get('hrv_avg'),
        resting_hr=night.get('resting_hr'),
        prior_health=prior,
    )
    return {'sleep': sleep, 'hrv': {'lastNightAvg': night.get('hrv_avg')},
            'restingHR': {'value': night.get('resting_hr')}}


def _historical_stress_day(user_id, day, cache_key):
    """En tidigare dags stress med samma modell som dagens (stress_model).

    Dygnskurvan räknas ur den dagens puls, steg och HRV från Garmin; utan Garmin
    eller utan pulsdata blir det bara dagssnittet ur stresserien."""
    stress_ctx, acts = _trainyze_stress_context(user_id, days=35)
    day_ctx = stress_ctx['by_date'].get(day) or {}
    stress = None
    if _garmin_connected(uname()):
        client = get_garmin(uname())
        hr = safe_health_fetch('historical heart rates', {}, lambda: client.get_heart_rates(day))
        steps = safe_health_fetch('historical steps', [], lambda: client.get_steps_data(day))
        hrv = safe_health_fetch('historical hrv', {}, lambda: client.get_hrv_data(day))
        hr = hr if isinstance(hr, dict) else {}
        hrv = hrv if isinstance(hrv, dict) else {}
        stress = stress_model.compute_intraday_stress(
            hr.get('heartRateValues') or [],
            step_buckets=steps if isinstance(steps, list) else [],
            activity_windows=_activity_windows_for_day(acts, day),
            rhr_base=day_ctx.get('rhr_base') or hr.get('restingHeartRate'),
            hrv_readings=hrv.get('hrvReadings') or [],
            hrv_base_ln=day_ctx.get('hrv_base_ln'),
            hrv_sd_ln=day_ctx.get('hrv_sd_ln'),
            morning_z=day_ctx.get('z_total') or 0.0,
        )
    if stress is None:
        stress = {'avg': day_ctx.get('score'), 'max': None, 'day': None, 'source': 'trainyze_daily'}
    result = {'stress': stress}
    if stress.get('day'):
        set_cache(cache_key, result, user_id)
    return result


@app.get('/api/health/day/<day>/<area>')
def historical_health_day(day, area):
    today = datetime.now(LOCAL_TZ).date()
    try:
        selected = date.fromisoformat(day)
    except ValueError:
        selected = None
    if (selected is None or selected.isoformat() != day
            or not today - timedelta(days=30) <= selected < today
            or area not in ('night', 'food', 'breath', 'stress')):
        return jsonify({}), 400

    user_id = uid()
    key = f'health-day:v1:{area}:{day}'
    cached = get_cache(key, user_id)
    fresh = cached and time.time() - cached[1] < 3600
    if area == 'night':
        stored = cached[0] if fresh else {}
        try:
            if not fresh and _garmin_connected(uname()):
                stored = _historical_garmin_sleep(uname(), day)
                if stored:
                    set_cache(key, stored, user_id)
            return jsonify(_score_historical_night(user_id, selected, stored.get('sleep') or {}))
        except Exception as exc:
            return _server_error(exc, 'health.day_failed', message='Hälsodatan kunde inte hämtas.')
    if area == 'stress':
        try:
            return jsonify(cached[0] if fresh else _historical_stress_day(user_id, day, key))
        except Exception as exc:
            return _server_error(exc, 'health.day_failed', message='Hälsodatan kunde inte hämtas.')
    if fresh:
        return jsonify(cached[0])
    if not _garmin_connected(uname()):
        return jsonify({})

    def read(label, fetch):
        result = safe_health_fetch(label, {}, fetch)
        return result if isinstance(result, dict) else {}

    try:
        client = get_garmin(uname())
        if area == 'breath':
            resp = read('historical respiration', lambda: client.get_respiration_data(day))
            spo2 = read('historical SpO2', lambda: client.get_spo2_data(day))
            result = _breathing_metrics(resp, spo2)
            has_data = any(v is not None for block in result.values() for v in block.values())
        else:
            daily = read('historical daily summary', lambda: client.get_user_summary(day))
            result = {'daily': _daily_activity(daily)}
            has_data = any(v is not None for v in result['daily'].values())
        if has_data:
            set_cache(key, result, user_id)
        return jsonify(result)
    except Exception as exc:
        return _server_error(exc, 'health.day_failed', message='Hälsodatan kunde inte hämtas.')


@app.get('/api/health/spark')
def health_spark():
    """Senaste 7 dagarnas värden för hem-sidans mini-grafer (HRV, Strain, Sömn, RHR)."""
    user_id = uid()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT sleep_score, hrv_avg, resting_hr, date
                FROM health_history WHERE user_id=%s ORDER BY date DESC LIMIT 7''', (user_id,))
            rows = cur.fetchall()[::-1]  # äldst först

    # Hämta 7-dagars faktisk strain från aktiviteter
    today = date.today()
    activities = _recent_activities(user_id, days=14)
    chronic, _ = _load_context(user_id)
    ref = strain_analysis.reference_load(activities, today=today, chronic=chronic)
    series = strain_analysis.strain_series(activities, today=today, days=7, reference=ref)
    strain_vals = [int(round(pt.get('strain', 0))) for pt in series]

    return jsonify({
        'sleep': [r[0] for r in rows if r[0] is not None],
        'hrv':   [r[1] for r in rows if r[1] is not None],
        'rhr':   [r[2] for r in rows if r[2] is not None],
        'strain': strain_vals,
    })

@app.get('/api/health/stress-history')
def health_stress_history():
    days = max(7, min(90, int(request.args.get('days', 30))))
    today_str = date.today().isoformat()
    start = (date.today() - timedelta(days=days)).isoformat()
    stress_ctx, _ = _trainyze_stress_context(uid(), days=days)
    by_date = {v['date']: v['value'] for v in stress_ctx['values'] if v['date'] >= start}

    cached = get_cache('health', uid())
    if cached and isinstance(cached[0], dict):
        c_stress = cached[0].get('stress') or {}
        if c_stress.get('source') in ('trainyze', 'trainyze_daily') and c_stress.get('avg') is not None:
            c_date = cached[0].get('date') or today_str
            if c_date >= start:
                by_date[c_date] = c_stress['avg']

    values = [{'date': d, 'value': by_date[d]} for d in sorted(by_date)]
    nums = [v['value'] for v in values if v['value'] is not None]
    avg = round(sum(nums) / len(nums), 1) if nums else None
    return jsonify({'days': days, 'avg': avg, 'values': values, 'source': 'trainyze'})


@app.get('/api/health/cns-history')
def health_cns_history():
    """CNS per dag för CNS-sidans kurva, omräknat ur health_history och passen.

    Ingenting av CNS sparas per dag, så varje dag räknas med samma modell som
    dagens tal (recovery_model.cns_history). Dagens punkt tas ur hälsocachen när
    den finns, så att kurvan slutar på exakt samma tal som står överst."""
    days = max(7, min(90, int(request.args.get('days', 30))))
    user_id = uid()
    today = date.today()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    since = (today - timedelta(days=days + 32)).isoformat()
    rows, acts = [], []
    if not APP_TESTING:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT date, hrv_avg, resting_hr, sleep_hours, deep_pct, rem_pct,
                                      awake_pct, sleep_start
                               FROM health_history WHERE user_id=%s AND date >= %s
                               ORDER BY date''', (user_id, since))
                cols = ('date', 'hrv_avg', 'resting_hr', 'sleep_hours', 'deep_pct', 'rem_pct',
                        'awake_pct', 'sleep_start')
                rows = [dict(zip(cols, r)) for r in cur.fetchall()]
                cur.execute('''SELECT date, raw FROM activities WHERE user_id=%s AND date >= %s''',
                            (user_id, since))
                acts = [{'date': r[0], 'raw': r[1]} for r in cur.fetchall()]
    for r in rows:
        r['date'] = str(r['date'])[:10]

    # Samma TL-modell som live-CNS; vilopulsbasen är fönstrets snitt.
    rhr_vals = [float(r['resting_hr']) for r in rows if r.get('resting_hr')]
    rhr_base = sum(rhr_vals) / len(rhr_vals) if rhr_vals else 50.0
    max_hr = load_model.estimate_max_hr(acts)
    today_str = today.isoformat()
    loads, today_workouts = {}, []
    for act in acts:
        d_str = str(act.get('date') or '')[:10]
        if not d_str:
            continue
        raw = act.get('raw') or {}
        load = load_model.compute_activity_load(raw, rhr_base=rhr_base, max_hr=max_hr)
        loads[d_str] = loads.get(d_str, 0.0) + load
        start = _local_ms(raw.get('startTimeLocal'))
        if d_str == today_str and start is not None:
            today_workouts.append({'start': start, 'end': start + int(float(raw.get('duration') or 0) * 1000),
                                   'load': load, 'name': raw.get('activityName') or ''})

    values = recovery_model.cns_history(rows, loads, dates)
    cached = get_cache('health', user_id)
    health = cached[0] if cached and isinstance(cached[0], dict) else {}
    live = health.get('cns') or {}
    if live.get('source') == 'trainyze' and live.get('score') is not None and values:
        values[-1].update(score=live['score'], morning=live.get('morningScore'),
                          penalty=live.get('workoutPenalty') or 0, load=live.get('todayLoad') or 0)
    scores = [v['score'] for v in values if v['score'] is not None]
    avg = round(sum(scores) / len(scores)) if scores else None

    # Dygnet: morgonens tal från uppvaknandet, ett steg ned efter varje pass.
    lo28 = (today - timedelta(days=28)).isoformat()
    hist_tl = sum(v for k, v in loads.items() if lo28 <= k < today_str)
    morning = values[-1]['morning'] if values else None
    steps = recovery_model.cns_intraday(morning, today_workouts, hist_tl / 28.0 if hist_tl > 0 else None)
    if steps and values and values[-1]['score'] is not None:
        # Sista steget ska landa på talet överst, även om live-TL räknats lite annorlunda.
        steps[-1].update(score=values[-1]['score'], penalty=values[-1]['penalty'])
    sleep = health.get('sleep') or {}
    wake = _gmt_ms(sleep.get('endGMT')) if sleep.get('sourceDate', today_str) == today_str else None
    day = {'date': today_str, 'morning': morning, 'score': values[-1]['score'] if values else None,
           'wake': wake, 'now': int(time.time() * 1000), 'steps': steps}
    return jsonify({'days': days, 'avg': avg, 'values': values, 'today': day, 'source': 'trainyze'})


def _local_ms(value):
    """Garmins lokala tid ('YYYY-MM-DD HH:MM:SS') som epoch-ms i Stockholmstid."""
    text = str(value or '').replace('T', ' ')[:19]
    try:
        return int(datetime.strptime(text, '%Y-%m-%d %H:%M:%S').replace(tzinfo=LOCAL_TZ).timestamp() * 1000)
    except ValueError:
        return None


def _gmt_ms(value):
    """Garmins GMT-tid, som epoch-ms eller som text, till epoch-ms."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or '').replace('T', ' ')[:19]
    try:
        return int(datetime.strptime(text, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return None


@app.get('/api/calories/history')
def calories_history():
    """Dagliga brända kalorier (BMR + aktivt + träning) för valbart intervall."""
    try:
        days = max(1, min(90, int(request.args.get('days', 7))))
    except (TypeError, ValueError):
        days = 7
    today = datetime.now(LOCAL_TZ).date()
    end_raw = (request.args.get('end') or '').strip()
    try:
        end_date = date.fromisoformat(end_raw[:10]) if end_raw else today
    except ValueError:
        end_date = today
    if end_date > today:
        end_date = today
    start_date = end_date - timedelta(days=days - 1)
    user_id = uid()
    username = uname()

    hh_by_date = {}
    known_bmr = None
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, calories_total, calories_active, calories_bmr
                FROM health_history
                WHERE user_id=%s AND date BETWEEN %s AND %s''',
                        (user_id, start_date.isoformat(), end_date.isoformat()))
            for d_str, c_tot, c_act, c_bmr in cur.fetchall():
                hh_by_date[str(d_str)[:10]] = {
                    'total': int(c_tot) if c_tot is not None else None,
                    'active': int(c_act) if c_act is not None else None,
                    'bmr': int(c_bmr) if c_bmr is not None else None,
                }
            cur.execute('''SELECT calories_bmr FROM health_history
                WHERE user_id=%s AND calories_bmr IS NOT NULL
                ORDER BY date DESC LIMIT 1''', (user_id,))
            bmr_row = cur.fetchone()
            if bmr_row and bmr_row[0]:
                known_bmr = int(bmr_row[0])

    # Komplettera med dagens färska värde ur cache om health_history saknar det.
    cached_health = get_cache('health', user_id)
    if cached_health and isinstance(cached_health[0], dict):
        c_date = str(cached_health[0].get('date') or today.isoformat())[:10]
        c_daily = cached_health[0].get('daily') or {}
        if start_date.isoformat() <= c_date <= end_date.isoformat() and c_daily.get('caloriesTotal') is not None:
            hh_by_date[c_date] = {
                'total': c_daily.get('caloriesTotal'),
                'active': c_daily.get('caloriesActive'),
                'bmr': c_daily.get('caloriesBmr'),
            }
        if known_bmr is None and c_daily.get('caloriesBmr'):
            known_bmr = int(c_daily['caloriesBmr'])

    # Backfilla upp till 10 saknade dagar från Garmin och spara i health_history.
    if _garmin_connected(username):
        missing = [
            (start_date + timedelta(days=i)).isoformat()
            for i in range(days)
            if (start_date + timedelta(days=i)) < today
            and (hh_by_date.get((start_date + timedelta(days=i)).isoformat()) or {}).get('total') is None
        ]
        if missing:
            try:
                client = get_garmin(username)
                fetched_rows = []
                for day_str in reversed(missing[-10:]):
                    try:
                        daily_cal = _daily_activity(client.get_user_summary(day_str) or {})
                    except Exception:
                        continue
                    if daily_cal.get('caloriesTotal') is None:
                        continue
                    hh_by_date[day_str] = {
                        'total': daily_cal.get('caloriesTotal'),
                        'active': daily_cal.get('caloriesActive'),
                        'bmr': daily_cal.get('caloriesBmr'),
                    }
                    if known_bmr is None and daily_cal.get('caloriesBmr'):
                        known_bmr = int(daily_cal['caloriesBmr'])
                    fetched_rows.append((
                        day_str, daily_cal.get('caloriesTotal'),
                        daily_cal.get('caloriesActive'), daily_cal.get('caloriesBmr'),
                        time.time(), user_id,
                    ))
                if fetched_rows:
                    with db() as conn:
                        with conn.cursor() as cur:
                            for row_vals in fetched_rows:
                                cur.execute('''INSERT INTO health_history
                                    (date, calories_total, calories_active, calories_bmr, created_at, user_id)
                                    VALUES (%s,%s,%s,%s,%s,%s)
                                    ON CONFLICT (date, user_id) DO UPDATE SET
                                        calories_total=COALESCE(EXCLUDED.calories_total, health_history.calories_total),
                                        calories_active=COALESCE(EXCLUDED.calories_active, health_history.calories_active),
                                        calories_bmr=COALESCE(EXCLUDED.calories_bmr, health_history.calories_bmr)''',
                                            row_vals)
                        conn.commit()
            except Exception:
                pass

    # Träningens kalorier per dag ur aktiviteter.
    training_by_date = {}
    acts = _training_activities(user_id, start_date, end_date)
    if not acts:
        acts = [{'date': row.get('startTimeLocal'), 'raw': row}
                for row in _strava_history(_username_for(user_id), allow_fetch=False)]
    for act in acts:
        d_str = str(act.get('date') or '')[:10]
        if not (start_date.isoformat() <= d_str <= end_date.isoformat()):
            continue
        cal = (act.get('raw') or {}).get('calories')
        try:
            cal_val = round(float(cal)) if cal is not None else 0
        except (TypeError, ValueError):
            cal_val = 0
        if cal_val > 0:
            training_by_date[d_str] = training_by_date.get(d_str, 0) + cal_val

    series = []
    totals, actives, trainings = [], [], []
    for i in range(days):
        d_str = (start_date + timedelta(days=i)).isoformat()
        stored = hh_by_date.get(d_str)
        training = training_by_date.get(d_str, 0)
        if stored and stored.get('total') is not None:
            tot = int(stored['total'])
            bmr = stored.get('bmr') if stored.get('bmr') is not None else known_bmr
            act = stored.get('active')
            if act is None and bmr is not None:
                act = max(0, tot - bmr)
            if bmr is None and act is not None:
                bmr = max(0, tot - act)
            estimated = False
        elif training > 0 and known_bmr is not None:
            bmr = known_bmr
            act = training
            tot = bmr + act
            estimated = True
        else:
            tot = None
            bmr = None
            act = None
            estimated = False

        if tot is not None:
            totals.append(tot)
        if act is not None:
            actives.append(act)
        if tot is not None or training > 0:
            trainings.append(training)
        series.append({
            'date': d_str,
            'total': tot,
            'bmr': bmr,
            'active': act,
            'training': training,
            'estimated': estimated,
        })

    return jsonify({
        'start': start_date.isoformat(),
        'end': end_date.isoformat(),
        'days': days,
        'series': series,
        'summary': {
            'avgTotal': round(sum(totals) / len(totals)) if totals else None,
            'totalKcal': sum(totals) if totals else None,
            'avgActive': round(sum(actives) / len(actives)) if actives else None,
            'avgTraining': round(sum(trainings) / len(trainings)) if trainings else None,
        },
    })


# Garmins personbästa (get_personal_record). typeId → distans för löpning;
# 7 är längsta löppasset i meter. Övriga typer (cykel, steg, streak) används inte.
PR_RUN_TYPES = {1: ('1k', '1 km', 1.0), 2: ('mile', '1 mile', 1.609344), 3: ('5k', '5 km', 5.0),
                4: ('10k', '10 km', 10.0), 5: ('half', 'Halvmaraton', 21.0975), 6: ('marathon', 'Maraton', 42.195)}
PR_LONGEST_RUN = 7
PERSONAL_RECORDS_KEY = 'garmin:personal-records'
PERSONAL_RECORDS_TTL = 12 * 3600


def _pr_date(record):
    """Datumet för rekordet ur Garmins GMT-tid (rekordets start), som YYYY-MM-DD lokalt."""
    stamp = str(record.get('prStartTimeGmtFormatted') or '')[:19]
    try:
        return datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).date().isoformat()
    except ValueError:
        return None


def personal_records_from_garmin(records):
    """Gör om Garmins lista till löparens personbästa: tid, tempo, datum och pass."""
    out, longest = [], None
    for r in records or []:
        type_id, value = r.get('typeId'), r.get('value')
        if not isinstance(value, (int, float)) or value <= 0:
            continue
        if type_id in PR_RUN_TYPES:
            key, label, km = PR_RUN_TYPES[type_id]
            seconds = round(float(value))
            out.append({'key': key, 'label': label, 'km': km, 'seconds': seconds,
                        'paceSec': round(seconds / km), 'date': _pr_date(r),
                        'activityId': r.get('activityId'), 'activityName': r.get('activityName')})
        elif type_id == PR_LONGEST_RUN:
            longest = {'km': round(float(value) / 1000, 2), 'date': _pr_date(r),
                       'activityId': r.get('activityId'), 'activityName': r.get('activityName')}
    out.sort(key=lambda x: x['km'])
    return {'records': out, 'longestRun': longest}


@app.get('/api/personal-records')
def personal_records():
    """Personbästa från Garmin, sparade i 12 timmar. ?refresh=1 hämtar om."""
    cached = get_cache(PERSONAL_RECORDS_KEY, uid())
    from_cache = lambda **extra: jsonify({**cached[0], 'source': 'cache', 'fetchedAt': cached[1], **extra})
    if cached and time.time() - cached[1] < PERSONAL_RECORDS_TTL and request.args.get('refresh') != '1':
        return from_cache()
    if not _garmin_connected(uname()):
        if cached:
            return from_cache(notConnected=True)
        return jsonify({'records': [], 'longestRun': None, 'source': 'none', 'notConnected': True})
    try:
        data = personal_records_from_garmin(get_garmin().get_personal_record())
    except Exception as exc:
        if cached:
            return from_cache(stale=True)
        return _server_error(exc, 'garmin.personal_records_failed', status=502, code='garmin_provider_error',
                             message='Personbästa kunde inte hämtas från Garmin.')
    set_cache(PERSONAL_RECORDS_KEY, data, uid())
    return jsonify({**data, 'source': 'garmin', 'fetchedAt': time.time()})


def _local_sleep_stamp(dto, key):
    """Garmins lokala sömntider kommer som millisekunder — spara som 'YYYY-MM-DD HH:MM'."""
    value = dto.get(key)
    if not value:
        return None
    try:
        seconds = float(value) / 1000.0 if float(value) > 100000000000 else float(value)
        # Tidsstämpeln är redan lokal tid uttryckt som epok, så den ska läsas som UTC.
        return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%d %H:%M')
    except (TypeError, ValueError, OSError):
        return None


def _daily_activity(summary):
    """Steg, kalorier och rörelse för dagen ur Garmins dygnssammanfattning.

    Kalorierna delas upp: aktiva kalorier är det träningen kostat, medan
    totalen även innehåller basalomsättningen — det är den uppdelningen som
    säger något, inte totalsiffran.
    """
    summary = summary if isinstance(summary, dict) else {}

    def num(key):
        value = summary.get(key)
        try:
            return round(float(value)) if value is not None else None
        except (TypeError, ValueError):
            return None

    steps, goal = num('totalSteps'), num('dailyStepGoal')
    moderate, vigorous = num('moderateIntensityMinutes'), num('vigorousIntensityMinutes')
    # Garmin räknar hård intensitet dubbelt mot veckomålet.
    intensity = (moderate or 0) + 2 * (vigorous or 0) if (moderate or vigorous) else None

    return {
        'steps': steps,
        'stepGoal': goal,
        'stepPct': round(steps / goal * 100) if steps and goal else None,
        'distanceM': num('totalDistanceMeters'),
        'caloriesTotal': num('totalKilocalories'),
        'caloriesActive': num('activeKilocalories'),
        'caloriesBmr': num('bmrKilocalories'),
        'floors': num('floorsAscended'),
        'floorGoal': num('userFloorsAscendedGoal'),
        'intensityMinutes': intensity,
        'intensityGoal': num('intensityMinutesGoal'),
    }


STRESS_LEVELS = (('rest', 25), ('low', 50), ('medium', 75), ('high', 100))


def _stress_breakdown(stress, bucket_min=15):
    """Dygnets stresskurva och tid per nivå ur Garmins stressValuesArray.

    Garmin mäter var tredje minut: 0–100 är stress, -1 betyder att klockan
    inte satt på och -2 att rörelsen var för stor för en mätning (träning).
    Kurvan slås ihop till kvartar (medel av giltiga värden) så att svaret
    blir litet, och nivåerna följer Garmins egna gränser 25/50/75."""
    values = (stress or {}).get('stressValuesArray') or []
    minutes = {key: 0 for key, _ in STRESS_LEVELS}
    activity = 0
    buckets = {}
    step = 3
    for row in values:
        if not isinstance(row, (list, tuple)) or len(row) < 2 or row[0] is None or row[1] is None:
            continue
        ts, value = int(row[0]), int(row[1])
        key = ts // (bucket_min * 60_000) * bucket_min * 60_000
        if value == -2:
            activity += step
            buckets.setdefault(key, [])
            continue
        if value < 0:
            continue
        for level, upper in STRESS_LEVELS:
            if value <= upper:
                minutes[level] += step
                break
        buckets.setdefault(key, []).append(value)
    curve = [[key, round(sum(vals) / len(vals)) if vals else None]
             for key, vals in sorted(buckets.items())]
    return {'curve': curve, 'minutes': minutes, 'activityMin': activity} if curve else None


def _fetch_day_health(client, day_str):
    sleep = client.get_sleep_data(day_str) or {}
    s = sleep.get('dailySleepDTO', {}) or {}
    total = s.get('sleepTimeSeconds') or 0
    deep  = s.get('deepSleepSeconds') or 0
    rem   = s.get('remSleepSeconds') or 0
    scores = s.get('sleepScores') or {}
    sleep_score = (scores.get('overall', {}) or {}).get('value') if isinstance(scores, dict) else None
    hrv = client.get_hrv_data(day_str) or {}
    hrv_avg = (hrv.get('hrvSummary') or {}).get('lastNightAvg')
    rhr = None
    try:
        rhr = (client.get_heart_rates(day_str) or {}).get('restingHeartRate')
    except Exception:
        pass
    stress_avg = None
    try:
        stress_avg = (client.get_stress_data(day_str) or {}).get('avgStressLevel')
    except Exception:
        pass
    bb_max = None
    try:
        bb = client.get_body_battery(day_str, day_str) or []
        vals = (bb[0].get('bodyBatteryValuesArray') if bb else []) or []
        bb_max = max((v[1] for v in vals if v and v[1] is not None), default=None)
    except Exception:
        pass
    light = s.get('lightSleepSeconds') or 0
    awake = s.get('awakeSleepSeconds') or 0
    daily_cal = {}
    try:
        daily_cal = _daily_activity(client.get_user_summary(day_str) or {})
    except Exception:
        daily_cal = {}
    return {'date': day_str, 'sleep_score': sleep_score,
            'sleep_hours': round(total / 3600, 2) if total else None,
            'deep_pct': round(deep / total * 100) if total else None,
            'rem_pct':  round(rem / total * 100)  if total else None,
            'light_pct': round(light / total * 100) if total else None,
            'awake_pct': round(awake / total * 100) if total else None,
            'sleep_start': _local_sleep_stamp(s, 'sleepStartTimestampLocal'),
            'sleep_end': _local_sleep_stamp(s, 'sleepEndTimestampLocal'),
            'hrv_avg': hrv_avg, 'resting_hr': rhr, 'body_battery': bb_max,
            'stress_avg': stress_avg,
            'calories_total': daily_cal.get('caloriesTotal'),
            'calories_active': daily_cal.get('caloriesActive'),
            'calories_bmr': daily_cal.get('caloriesBmr')}


def collect_health_history(days=14, username=None):
    """Backfillar saknade dagar i health_history från Garmin (idempotent)."""
    if username is None:
        username = list(USERS.keys())[0] if USERS else 'hugo'
    user_id = USERS.get(username, {}).get('id', 1)
    try:
        client = get_garmin(username)
    except Exception as e:
        print('health-history: garmin-fel', e)
        return
    today = date.today()
    with db() as conn:
        with conn.cursor() as cur:
            # Treat a day as "have" only when newer history columns are filled too,
            # so older sparse rows get re-fetched once and backfilled.
            # Nätter som saknar de nya tidskolumnerna hämtas om en gång. Nätter
            # helt utan sömndata undantas — där finns inget att fylla i.
            cur.execute('''SELECT date FROM health_history
                WHERE user_id=%s AND body_battery IS NOT NULL AND stress_avg IS NOT NULL
                  AND (sleep_start IS NOT NULL OR sleep_hours IS NULL)''', (user_id,))
            have = {r[0] for r in cur.fetchall()}
    added = 0
    for i in range(1, days + 1):
        d = (today - timedelta(days=i)).isoformat()
        if d in have:
            continue
        try:
            rec = _fetch_day_health(client, d)
        except Exception as e:
            print(f'health-history {d} fel:', e)
            continue
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''INSERT INTO health_history
                    (date, sleep_score, sleep_hours, deep_pct, rem_pct, light_pct, awake_pct,
                     sleep_start, sleep_end, hrv_avg, resting_hr, body_battery, stress_avg,
                     calories_total, calories_active, calories_bmr, created_at, user_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (date, user_id) DO UPDATE SET sleep_score=EXCLUDED.sleep_score,
                        sleep_hours=EXCLUDED.sleep_hours, deep_pct=EXCLUDED.deep_pct,
                        rem_pct=EXCLUDED.rem_pct, light_pct=EXCLUDED.light_pct,
                        awake_pct=EXCLUDED.awake_pct, sleep_start=EXCLUDED.sleep_start,
                        sleep_end=EXCLUDED.sleep_end, hrv_avg=EXCLUDED.hrv_avg,
                        resting_hr=EXCLUDED.resting_hr,
                        body_battery=EXCLUDED.body_battery, stress_avg=EXCLUDED.stress_avg,
                        calories_total=COALESCE(EXCLUDED.calories_total, health_history.calories_total),
                        calories_active=COALESCE(EXCLUDED.calories_active, health_history.calories_active),
                        calories_bmr=COALESCE(EXCLUDED.calories_bmr, health_history.calories_bmr)''',
                    (rec['date'], rec['sleep_score'], rec['sleep_hours'], rec['deep_pct'],
                     rec['rem_pct'], rec.get('light_pct'), rec.get('awake_pct'),
                     rec.get('sleep_start'), rec.get('sleep_end'),
                     rec['hrv_avg'], rec['resting_hr'], rec['body_battery'],
                     rec['stress_avg'], rec.get('calories_total'),
                     rec.get('calories_active'), rec.get('calories_bmr'),
                     time.time(), user_id))
            conn.commit()
        added += 1
    print(f'health-history: {added} nya dagar tillagda')


# --- Fitness-mätare (VO2max, uthållighet, mjölksyratröskel, HRV-status) historik ---
def _find_num(obj, keys, depth=0):
    """Sök rekursivt efter första numeriska värdet under någon av nyckelnamnen (case-insensitive substr)."""
    if depth > 6 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if any(kk in kl for kk in keys) and isinstance(v, (int, float)) and not isinstance(v, bool):
                return v
        for v in obj.values():
            r = _find_num(v, keys, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_num(v, keys, depth + 1)
            if r is not None:
                return r
    return None


def _fetch_day_metrics(client, day_str):
    """Hämtar fitness-mätare för en dag. Varje mätare är skyddad — saknas metoden
    (t.ex. get_lactate_threshold på garminconnect 0.3.2) hoppas den bara över."""
    vo2max = endurance = lt_hr = lt_pace = hrv_status = None
    try:
        mm = client.get_max_metrics(day_str)
        vo2max = _find_num(mm, ['vo2maxprecise', 'vo2maxvalue', 'vo2max'])
    except Exception:
        pass
    try:
        # Single-day call gives precise daily values. Passing enddate switches Garmin
        # to weekly aggregation, which can hide points in the Analysis tab.
        es = client.get_endurance_score(day_str)
        endurance = _find_num(es, ['overallscore', 'enduranceScore'.lower(), 'avg', 'gauge'])
    except Exception:
        pass
    try:
        if hasattr(client, 'get_lactate_threshold'):
            # latest=True ger den aktuella tröskeln. Daglig aggregering returnerar tomma
            # listor ({"speed": [], "heart_rate": []}) eftersom LT bara uppdateras då och då.
            lt = client.get_lactate_threshold(latest=True, start_date=day_str, end_date=day_str)
            lt_hr = _find_num(lt, ['heartrate', 'lactatethresholdheartrate'])
            speed = _find_num(lt, ['speed', 'lactatethresholdspeed'])  # m/s
            # Garmin ger löp-LT-farten 10x för liten (0.42 m/s istället för 4.22). En riktig
            # löptröskelfart ligger aldrig under ~1.5 m/s, så skala upp i så fall.
            if speed and 0 < speed < 1.5:
                speed *= 10
            if speed and speed > 0:
                lt_pace = round(1000.0 / speed, 1)  # sek/km
    except Exception:
        pass
    try:
        hrv = client.get_hrv_data(day_str) or {}
        hrv_status = (hrv.get('hrvSummary') or {}).get('status')
    except Exception:
        pass
    return {'date': day_str, 'vo2max': vo2max, 'endurance_score': int(endurance) if endurance is not None else None,
            'lactate_hr': int(lt_hr) if lt_hr is not None else None, 'lactate_pace': lt_pace,
            'hrv_status': hrv_status}


def collect_metric_history(days=45, username=None):
    """Backfillar fitness-mätare i metric_history (idempotent). Tål saknade metoder."""
    if username is None:
        username = list(USERS.keys())[0] if USERS else 'hugo'
    user_id = USERS.get(username, {}).get('id', 1)
    try:
        client = get_garmin(username)
    except Exception as e:
        print('metric-history: garmin-fel', e)
        return
    today = date.today()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, vo2max, endurance_score, lactate_hr, lactate_pace, hrv_status, created_at
                FROM metric_history WHERE user_id=%s''', (user_id,))
            have = {r[0]: r[1:] for r in cur.fetchall()}
    added = 0
    for i in range(0, days + 1):
        d = (today - timedelta(days=i)).isoformat()
        existing = have.get(d)
        # Revisit sparse rows created by older collectors. HRV status alone is not
        # enough for the Analysis tab's fitness trend cards.
        checked_at = existing[5] if existing else None
        recently_checked = checked_at and (time.time() - checked_at) < 20 * 3600
        if existing and any(v is not None for v in existing[:4]) and recently_checked:
            continue
        if existing and all(v is not None for v in existing[:4]):
            continue
        try:
            rec = _fetch_day_metrics(client, d)
        except Exception as e:
            print(f'metric-history {d} fel:', e)
            continue
        # Hoppa över helt tomma dagar (ingen mätare alls) så vi inte fyller tabellen med null-rader
        if not any(rec[k] is not None for k in ('vo2max', 'endurance_score', 'lactate_hr', 'lactate_pace', 'hrv_status')):
            continue
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''INSERT INTO metric_history
                    (date, vo2max, endurance_score, lactate_hr, lactate_pace, hrv_status, created_at, user_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (date, user_id) DO UPDATE SET vo2max=EXCLUDED.vo2max,
                        endurance_score=EXCLUDED.endurance_score, lactate_hr=EXCLUDED.lactate_hr,
                        lactate_pace=EXCLUDED.lactate_pace, hrv_status=EXCLUDED.hrv_status''',
                    (rec['date'], rec['vo2max'], rec['endurance_score'], rec['lactate_hr'],
                     rec['lactate_pace'], rec['hrv_status'], time.time(), user_id))
            conn.commit()
        added += 1
    print(f'metric-history: {added} nya dagar tillagda')


@app.get('/api/analysis')
def analysis():
    """A decision-ready training picture, derived from the user's own history."""
    try:
        window = max(30, min(120, int(request.args.get('days', 60) or 60)))
    except (TypeError, ValueError):
        return _api_error('invalid_window', 'Analysperioden måste vara ett antal dagar.', 400)

    today = date.today()
    start_date = today - timedelta(days=window)
    activity_start = min(start_date - timedelta(days=6), today - timedelta(weeks=8))
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT date, hrv_avg, resting_hr, sleep_score
                    FROM health_history WHERE date >= %s AND user_id=%s ORDER BY date''',
                            (start_date.isoformat(), uid()))
                health_rows = [dict(row) for row in cur.fetchall()]
                cur.execute('''SELECT date, vo2max, endurance_score, lactate_hr,
                        lactate_pace, hrv_status
                    FROM metric_history WHERE date >= %s AND user_id=%s ORDER BY date''',
                            (start_date.isoformat(), uid()))
                metric_rows = [dict(row) for row in cur.fetchall()]
                cur.execute('''SELECT date, type, distance, raw
                    FROM activities WHERE date >= %s AND user_id=%s ORDER BY date''',
                            (activity_start.isoformat(), uid()))
                activities = [dict(row) for row in cur.fetchall()]
                cur.execute('''SELECT week, dow, status, type, km, execution
                    FROM plan_sessions WHERE user_id=%s''', (uid(),))
                plan_rows = [dict(row) for row in cur.fetchall()]
    except Exception as exc:
        return _server_error(exc, 'analysis.history_failed', message='Analysunderlaget kunde inte hämtas.')

    daily_load = {}
    for activity in activities:
        day = str(activity.get('date') or '')[:10]
        raw = activity.get('raw') or {}
        try:
            load = float(raw.get('activityTrainingLoad') or 0)
        except (TypeError, ValueError):
            load = 0
        if day and load > 0:
            daily_load[day] = daily_load.get(day, 0) + load
    load_series = []
    for offset in range(window + 1):
        day = start_date + timedelta(days=offset)
        rolling = sum(daily_load.get((day - timedelta(days=back)).isoformat(), 0)
                      for back in range(7))
        if rolling > 0 or load_series:
            load_series.append({'t': day.isoformat(), 'v': round(rolling, 1)})

    metrics = training_analysis.build_metrics(health_rows, metric_rows, load_series)
    volume = training_analysis.weekly_volume(activities, today=today)

    dated_plan = []
    for row in plan_rows:
        try:
            session_day = _plan_session_date(row, today)
        except (TypeError, ValueError):
            continue
        if start_date <= session_day < today:
            row['date'] = session_day.isoformat()
            dated_plan.append(row)
    execution = training_analysis.execution_summary(dated_plan)

    goal_record = get_user_goal(uid())
    pace = _pace_context(uid())
    goal = {
        'title': (goal_record or {}).get('goal_title'),
        'deadline': (goal_record or {}).get('goal_deadline'),
        'daysLeft': None,
        'anchor': pace.get('anchor'),
        'goalPace': pace.get('goalPace'),
        'feasibility': pace.get('goalFeasibility'),
        'bands': pace.get('bands'),
    }
    if goal['deadline']:
        try:
            goal['daysLeft'] = (date.fromisoformat(goal['deadline']) - today).days
        except ValueError:
            pass

    latest_status = next((row.get('hrv_status') for row in reversed(metric_rows)
                          if row.get('hrv_status')), None)
    return jsonify({
        'windowDays': window,
        'generatedAt': datetime.now(LOCAL_TZ).isoformat(),
        'dataCoverage': {'healthDays': len(health_rows), 'metricDays': len(metric_rows)},
        'hrvStatus': latest_status,
        'overview': training_analysis.overview(metrics, volume, execution, goal),
        'volume': volume,
        'execution': execution,
        'goal': goal,
        'metrics': metrics,
    })


@app.get('/api/overview')
def body_overview():
    """Long-term trends for the start page: VO2max, HRV, resting pulse, sleep."""
    try:
        window = max(30, min(365, int(request.args.get('days', 90) or 90)))
    except (TypeError, ValueError):
        return _api_error('invalid_window', 'Perioden måste vara ett antal dagar.', 400)

    today = date.today()
    # Sömn/HRV-jämförelsen behöver sina fyra månader även när perioden är kort,
    # och varje trend historik före perioden för att kunna mäta startnivån.
    history_days = max(window, 120) + 30
    start_date = (today - timedelta(days=history_days)).isoformat()
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT date, sleep_score, sleep_hours, hrv_avg, resting_hr,
                        body_battery, stress_avg
                    FROM health_history WHERE date >= %s AND user_id=%s ORDER BY date''',
                            (start_date, uid()))
                health_rows = [dict(row) for row in cur.fetchall()]
                cur.execute('''SELECT date, vo2max, endurance_score, lactate_pace
                    FROM metric_history WHERE date >= %s AND user_id=%s ORDER BY date''',
                            (start_date, uid()))
                metric_rows = [dict(row) for row in cur.fetchall()]
    except Exception as exc:
        return _server_error(exc, 'overview.history_failed', message='Trenderna kunde inte hämtas.')

    return jsonify(body_trends.overview(health_rows, metric_rows, today, window))


# --- Race predictor och passanalyser -----------------------------------------
# Prognosen räknas om vid varje anrop ur det som senast synkats. Garmins egen
# prognoshistorik hämtas från Garmin Connect högst var tredje timme; svarar
# Garmin inte används senast sparade historik, och utan den bär tröskelfarten
# prognosen ensam.
RACE_PREDICTION_TTL = int(config.get('RACE_PREDICTION_TTL', str(3 * 3600)))
RACE_TARGET_KEY = 'race-target:v1'


def _garmin_race_history(user_id, username, allow_fetch=True, force=False):
    key = 'garmin-race-predictions:v1'
    row = None
    try:
        row = get_cache(key, user_id)
    except Exception as exc:
        print('race history cache:', exc)
    if row and not force and (time.time() - row[1]) < RACE_PREDICTION_TTL:
        return row[0]
    if allow_fetch and username and _garmin_connected(username):
        today = datetime.now(LOCAL_TZ).date()
        try:
            entries = get_garmin(username).get_race_predictions(
                (today - timedelta(days=365)).isoformat(), today.isoformat(), 'daily')
            if isinstance(entries, list) and entries:
                set_cache(key, entries, user_id)
                return entries
        except Exception as exc:
            logger.warning('Garmin race predictions failed', extra={
                'event': 'race_predictor.garmin_failed', 'detail': str(exc)[:200]})
    return row[0] if row else []


def _race_target(user_id):
    try:
        row = get_cache(RACE_TARGET_KEY, user_id)
    except Exception as exc:
        print('race target:', exc)
        return None
    return row[0] if row and isinstance(row[0], dict) else None


RACE_LAPS_KEY = 'laps:v2:{}'
# Prognosen behöver varven från sex veckor bakåt och kurvan ett halvår till.
RACE_HISTORY_DAYS = 230
LAP_BACKFILL_LIMIT = 40


def _lap_rows(splits):
    """Garmins varv i kompakt form: [sekunder, meter, puls, terrängjusterad fart, typ, maxpuls]."""
    rows = []
    for lap in (splits or {}).get('lapDTOs') or (splits or {}).get('laps') or []:
        if not isinstance(lap, dict):
            continue
        rows.append([round(lap.get('duration') or 0, 1), round(lap.get('distance') or 0, 1),
                     lap.get('averageHR'), lap.get('avgGradeAdjustedSpeed') or lap.get('averageSpeed'),
                     lap.get('intensityType'), lap.get('maxHR')])
    return rows


def _lap_rows_from_detail(detail):
    """Samma kompakta varvrader ur redan sparad passdetalj (activity-detail:v2)."""
    rows = []
    for lap in (detail or {}).get('laps') or []:
        if not isinstance(lap, dict):
            continue
        dur = lap.get('duration') or 0
        dist = lap.get('distance') or 0
        speed = round(dist / dur, 4) if dur > 0 and dist > 0 else None
        rows.append([round(dur, 1), round(dist, 1), lap.get('averageHR'),
                     speed, lap.get('type') or None, lap.get('maxHR')])
    return rows or None


def _race_runs(user_id, since):
    """Löppass med sparade varv (och inmatade bandfarter för löpbandspass)."""
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT id, date, type, name, distance, duration, avg_hr, raw FROM activities
                WHERE user_id=%s AND date >= %s AND type ILIKE %s ORDER BY date''',
                        (user_id, since, '%run%'))
            runs = [dict(r) for r in cur.fetchall()]
            lap_keys = [f'{user_id}:' + RACE_LAPS_KEY.format(r['id']) for r in runs]
            belt_keys = [f'{user_id}:' + treadmill.CACHE_KEY.format(r['id'])
                         for r in runs if treadmill.is_treadmill(r)]
            cur.execute('SELECT key, value FROM cache WHERE key = ANY(%s)', (lap_keys + belt_keys,))
            cached = {row['key']: row['value'] for row in cur.fetchall()}
            need_detail = []
            for run in runs:
                run['laps'] = cached.get(f'{user_id}:' + RACE_LAPS_KEY.format(run['id']))
                if treadmill.is_treadmill(run):
                    speeds = treadmill.lap_speeds(
                        cached.get(f'{user_id}:' + treadmill.CACHE_KEY.format(run['id'])))
                    if speeds:
                        run['beltSpeeds'] = speeds
                        if run['laps'] is None:
                            need_detail.append(run)
            if need_detail:
                detail_keys = [f'{user_id}:activity-detail:v2:{r["id"]}' for r in need_detail]
                cur.execute('SELECT key, value FROM cache WHERE key = ANY(%s)', (detail_keys,))
                details = {row['key']: row['value'] for row in cur.fetchall()}
                for run in need_detail:
                    run['laps'] = _lap_rows_from_detail(
                        details.get(f'{user_id}:activity-detail:v2:{run["id"]}'))
    return runs


def _backfill_laps(user_id, username, runs, limit=LAP_BACKFILL_LIMIT):
    """Hämta varv för pass som saknar dem; nyaste först, högst `limit` per gång."""
    missing = [r for r in reversed(runs) if r.get('laps') is None
               and (not treadmill.is_treadmill(r) or r.get('beltSpeeds'))][:limit]
    if not missing or not username or not _garmin_connected(username):
        return 0
    client = get_garmin(username)
    fetched = 0
    for run in missing:
        try:
            rows = _lap_rows(client.get_activity_splits(run['id']))
        except Exception as exc:
            logger.warning('Lap fetch failed', extra={
                'event': 'race_predictor.laps_failed', 'activity_id': run['id'],
                'detail': str(exc)[:200]})
            continue
        set_cache(RACE_LAPS_KEY.format(run['id']), rows, user_id)
        run['laps'] = rows
        fetched += 1
        time.sleep(0.5)
    return fetched


def _race_prediction(user_id, username, allow_fetch=True, force_garmin=False):
    today = datetime.now(LOCAL_TZ).date()
    since = (today - timedelta(days=RACE_HISTORY_DAYS)).isoformat()
    username = username or _username_for(user_id)
    source = _race_source(user_id, username)
    if source == 'strava':
        return _strava_race_prediction(user_id, username, today, since, allow_fetch)
    if source is None:
        return {'available': False, 'today': today.isoformat(), 'source': None,
                'history': [], 'comparisons': [], 'checks': [], 'method': '',
                'reason': 'Koppla Garmin eller Strava under Inställningar, så räknas en prognos '
                          'fram ur dina egna löppass.'}
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, lactate_pace, lactate_hr FROM metric_history
                WHERE user_id=%s AND date >= %s ORDER BY date''', (user_id, since))
            metrics = [dict(r) for r in cur.fetchall()]
    runs = _race_runs(user_id, since)
    if allow_fetch:
        try:
            _backfill_laps(user_id, username, runs)
        except Exception:
            logger.exception('Lap backfill failed', extra={'event': 'race_predictor.backfill_failed'})
    manual = _threshold_hr(user_id)
    return race_predictor.predictor(
        _garmin_race_history(user_id, username, allow_fetch, force=force_garmin), metrics,
        runs, today, target=_race_target(user_id), lthr_override=manual,
        lthr_source=_manual_lthr_source(user_id) if manual else None)

# --- Race predictor på Strava-data -----------------------------------------
# Användare utan Garmin får samma egna modell ur sina Strava-pass. Skillnaderna:
# varven hämtas från Strava (automatiska kilometervarv slås ihop, se
# strava_integration.lap_rows), farten är inte terrängjusterad, och
# tröskelpulsen är antingen användarens egen siffra eller uppskattad ur maxpulsen.
STRAVA_LAPS_KEY = 'strava-laps:v1:{}'
STRAVA_LAP_BACKFILL_LIMIT = 30
THRESHOLD_HR_KEY = 'threshold-hr:v1'


def _threshold_hr_entry(user_id):
    try:
        row = get_cache(THRESHOLD_HR_KEY, user_id)
    except Exception as exc:
        print('threshold hr:', exc)
        return {}
    return row[0] if row and isinstance(row[0], dict) else {}


def _threshold_hr(user_id):
    """Användarens egen tröskelpuls (egen siffra eller labbtest), eller None."""
    value = _threshold_hr_entry(user_id).get('hr')
    return value if isinstance(value, (int, float)) and 140 <= value <= 215 else None


def _manual_lthr_source(user_id):
    """'lab' när tröskelpulsen kommer från ett inmatat labbtest, annars 'manual'."""
    return 'lab' if _threshold_hr_entry(user_id).get('source') == 'lab' else 'manual'


def _has_garmin_runs(user_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM activities WHERE user_id=%s AND type ILIKE %s LIMIT 1",
                        (user_id, '%run%'))
            return cur.fetchone() is not None


def _race_source(user_id, username):
    """'garmin', 'strava' eller None. Garmin går först, precis som i aktivitetslistan."""
    if username and _garmin_connected(username):
        return 'garmin'
    try:
        if _has_garmin_runs(user_id):
            return 'garmin'
    except Exception as exc:
        print('race source:', exc)
    if username and _strava_connected(username):
        return 'strava'
    return None


def _strava_race_runs(user_id, username, since):
    """Löppass från Strava-historiken i samma form som _race_runs, med sparade varv."""
    history = _strava_history(username, allow_fetch=False)
    runs = []
    for activity in history:
        type_key = (activity.get('activityType') or {}).get('typeKey') or ''
        day = str(activity.get('startTimeLocal') or '')[:10]
        if 'run' not in type_key or not day or day < since:
            continue
        runs.append({'id': activity['activityId'], 'date': day, 'type': type_key,
                     'name': activity.get('activityName'), 'distance': activity.get('distance'),
                     'duration': activity.get('duration'), 'avg_hr': activity.get('averageHR'),
                     'raw': activity})
    keys = [f'{user_id}:' + STRAVA_LAPS_KEY.format(r['id']) for r in runs]
    if keys:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT key, value FROM cache WHERE key = ANY(%s)', (keys,))
                laps = dict(cur.fetchall())
        for run in runs:
            run['laps'] = laps.get(f'{user_id}:' + STRAVA_LAPS_KEY.format(run['id']))
    return sorted(runs, key=lambda r: r['date'])


def _backfill_strava_laps(user_id, username, runs, limit=STRAVA_LAP_BACKFILL_LIMIT):
    """Hämta varv för pass som saknar dem, nyaste först. Stravas anropsgräns gäller
    hela appen (alla användare tillsammans), därför få per gång och stopp vid 429."""
    missing = [r for r in reversed(runs) if r.get('laps') is None and r.get('avg_hr')
               and 'treadmill' not in str(r.get('type') or '')][:limit]
    if not missing:
        return 0
    token = _strava_access_token(username)
    fetched = 0
    for run in missing:
        try:
            rows = strava_integration.lap_rows(strava_integration.activity_laps(token, run['id']))
        except strava_integration.StravaRateLimited:
            logger.warning('Strava rate limit during lap backfill', extra={
                'event': 'race_predictor.strava_rate_limited', 'user_id': user_id})
            break
        except Exception as exc:
            logger.warning('Strava lap fetch failed', extra={
                'event': 'race_predictor.strava_laps_failed', 'activity_id': run['id'],
                'detail': str(exc)[:200]})
            continue
        set_cache(STRAVA_LAPS_KEY.format(run['id']), rows, user_id)
        run['laps'] = rows
        fetched += 1
        time.sleep(0.3)
    return fetched


def _strava_race_prediction(user_id, username, today, since, allow_fetch=True):
    runs = _strava_race_runs(user_id, username, since)
    if allow_fetch:
        try:
            _backfill_strava_laps(user_id, username, runs)
        except Exception:
            logger.exception('Strava lap backfill failed', extra={
                'event': 'race_predictor.strava_backfill_failed', 'user_id': user_id})
    manual = _threshold_hr(user_id)
    estimate = None if manual else race_predictor.estimate_lthr(runs, today)
    if not manual and not estimate:
        return {'available': False, 'today': today.isoformat(), 'source': 'strava',
                'history': [], 'comparisons': [], 'checks': [], 'method': '',
                'reason': 'Det behövs minst tre löppass med pulsband eller pulsklocka för att '
                          'uppskatta tröskelpulsen. Prognosen dyker upp när fler pass med puls har synkats.'}
    return race_predictor.predictor(
        [], [], runs, today, target=_race_target(user_id),
        lthr_override=manual or estimate['lthr'], source='strava',
        lthr_source=_manual_lthr_source(user_id) if manual else 'estimated',
        max_hr=None if manual else estimate['maxHr'])


# Prognosen sparas och räknas bara om när ett nytt löppass har kommit in —
# inte varje gång någon öppnar appen. Synken startar omräkningen i bakgrunden
# direkt när passet sparats, så sidan har den färdig när man tittar.
# Markören (antal löppass + senaste id) är skyddsnätet: missade synken att
# starta omräkningen ser nästa sidvisning att markören ändrats och startar den.
# v3: historiken täcker 180 dagar så att Översiktens periodval (30/90/180) räcker.
RACE_PREDICTION_CACHE_KEY = 'race-prediction:v3'
_race_refreshing = set()
_race_refresh_guard = threading.Lock()


def _username_for(user_id):
    return next((name for name, user in USERS.items() if user.get('id') == user_id), None)


def _race_marker(user_id):
    username = _username_for(user_id)
    if _race_source(user_id, username) == 'strava':
        runs = [a for a in _strava_history(username, allow_fetch=False)
                if 'run' in str((a.get('activityType') or {}).get('typeKey') or '')]
        return f"strava:{len(runs)}:{max((a['activityId'] for a in runs), default=0)}"
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT count(*), coalesce(max(id), 0) FROM activities
                WHERE user_id=%s AND type ILIKE %s''', (user_id, '%run%'))
            count, last = cur.fetchone()
            cur.execute('''SELECT count(*), coalesce(max(updated_at), 0) FROM cache
                WHERE key LIKE %s''', (f'{user_id}:' + treadmill.CACHE_KEY.format('%'),))
            belt_count, belt_updated = cur.fetchone()
    marker = f'{count}:{last}'
    return f'{marker}:belt:{belt_count}:{int(belt_updated)}' if belt_count else marker


def _store_race_prediction(user_id, username, force_garmin=False):
    marker = _race_marker(user_id)
    payload = _race_prediction(user_id, username, force_garmin=force_garmin)
    payload['computedAt'] = datetime.now(LOCAL_TZ).isoformat(timespec='minutes')
    set_cache(RACE_PREDICTION_CACHE_KEY, {'marker': marker, 'payload': payload}, user_id)
    return payload


def refresh_race_prediction_async(user_id, username=None, force_garmin=True):
    """Räkna om prognosen i en bakgrundstråd; högst en åt gången per användare."""
    with _race_refresh_guard:
        if user_id in _race_refreshing:
            return False
        _race_refreshing.add(user_id)

    def work():
        try:
            _store_race_prediction(user_id, username or _username_for(user_id), force_garmin)
            logger.info('Race prediction refreshed', extra={
                'event': 'race_predictor.refreshed', 'user_id': user_id})
        except Exception:
            logger.exception('Race prediction refresh failed', extra={
                'event': 'race_predictor.refresh_failed', 'user_id': user_id})
        finally:
            with _race_refresh_guard:
                _race_refreshing.discard(user_id)

    threading.Thread(target=work, name=f'race-prediction-{user_id}', daemon=True).start()
    return True


def _cached_race_prediction(user_id, username):
    row = get_cache(RACE_PREDICTION_CACHE_KEY, user_id)
    stored = row[0] if row and isinstance(row[0], dict) else None
    if not stored or not isinstance(stored.get('payload'), dict):
        return _store_race_prediction(user_id, username)
    payload = dict(stored['payload'])
    try:
        stale = stored.get('marker') != _race_marker(user_id)
    except Exception as exc:
        print('race marker:', exc)
        stale = False
    if stale:
        payload['refreshing'] = refresh_race_prediction_async(user_id, username) or \
            user_id in _race_refreshing
    return payload


def _training_insights(user_id, days=90):
    today = datetime.now(LOCAL_TZ).date()
    start = (today - timedelta(days=max(days, 84) + 7)).isoformat()
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, type, name, distance, duration, avg_hr, raw FROM activities
                WHERE user_id=%s AND date >= %s AND type ILIKE '%%run%%' ORDER BY date''',
                        (user_id, start))
            activities = [dict(r) for r in cur.fetchall()]
    return training_insights.insights(activities, today, days)


def _performance_prompt_block(user_id):
    """Race predictor och passanalyser som underlag för coachen och planeringen.

    Hämtar aldrig från Garmin — en prompt ska inte vänta på nätverket. Varje
    del sväljer sina egna fel så att en trasig källa inte fäller analysen."""
    if APP_TESTING:
        return ''
    lines = []
    try:
        row = get_cache(RACE_PREDICTION_CACHE_KEY, user_id)
        stored = row[0] if row and isinstance(row[0], dict) else {}
        pred = stored.get('payload') or _race_prediction(user_id, None, allow_fetch=False)
        if pred.get('available'):
            times = ', '.join(f"{p['label']} {p['time']} ({p['pace']})" for p in pred['predictions'])
            lines.append(f'RACE PREDICTOR (Trainyze own model, computed from data, not a promise): {times}.')
            model = pred.get('model') or {}
            if model:
                lines.append(
                    f"- Built from {model.get('laps')} steady laps (>=6 min) and {model.get('reps', 0)} "
                    "interval reps (2-6 min, scored by end-of-rep heart rate) of the last 6 weeks: "
                    f"heart rate vs grade-adjusted pace, read at {model.get('targetHr')} bpm "
                    f"(97 % of threshold HR {model.get('lthr')}). Each beat is worth about "
                    f"{model.get('secPerBeat')} s/km. Garmin's own prediction is not part of it.")
            for comp in pred.get('comparisons') or []:
                lines.append(f"- For comparison, {comp['label']}: half marathon {race_predictor._fmt(comp['half'])}.")
            change = pred.get('change28')
            if change:
                lines.append(f"- Half marathon change last 28 days: {change['half']:+d} s "
                             '(negative = faster).')
            target = pred.get('target')
            if target:
                lines.append(
                    f"- Target: {target['label']} {target['time']} ({target['pace']}). Gap now "
                    f"{target['gapSec']} s ({target['paceGapSec']} s/km)"
                    + (f", {target['weeksLeft']} weeks to {target['deadline']}, needs "
                       f"{target['neededPerWeekSec']} s/week; recent trend "
                       f"{target.get('recentPerWeekSec', 'unknown')} s/week" if target.get('deadline') else '')
                    + '. Plan sessions that close this gap, but be honest if it is not closing.')
    except Exception as exc:
        print('performance block predictor:', exc)
    try:
        lines.append('SESSION TRENDS (90 days, first half vs second half):\n'
                     + training_insights.describe(_training_insights(user_id)))
    except Exception as exc:
        print('performance block insights:', exc)
    return '\n'.join(lines)


@app.get('/api/race-predictor')
def race_predictor_view():
    try:
        return jsonify(_cached_race_prediction(uid(), uname()))
    except Exception as exc:
        return _server_error(exc, 'race_predictor.failed', message='Prognosen kunde inte räknas.')


@app.put('/api/race-target')
def race_target_save():
    data = request.get_json(silent=True) or {}
    distance = str(data.get('distance') or '')
    deadline = str(data.get('deadline') or '').strip() or None
    try:
        seconds = int(data.get('seconds'))
    except (TypeError, ValueError):
        seconds = 0
    if distance not in race_predictor.KM or not 600 <= seconds <= 43200:
        return _api_error('invalid_race_target', 'Ange distans och en måltid.', 400)
    if deadline and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', deadline):
        return _api_error('invalid_race_target', 'Datumet måste vara ÅÅÅÅ-MM-DD.', 400)
    lthr = data.get('lthr', ...)
    if lthr not in (..., None, ''):
        try:
            lthr = int(lthr)
        except (TypeError, ValueError):
            lthr = 0
        if not 140 <= lthr <= 215:
            return _api_error('invalid_race_target', 'Tröskelpulsen måste vara mellan 140 och 215.', 400)
    try:
        # Samma siffra som labbtestet satte = fältet bara visades igen; behåll
        # då källan, annars tappar prognosen att pulsen är uppmätt i labb.
        if lthr is not ... and lthr != _threshold_hr(uid()):
            # Tomt fält = använd klockans uppmätta eller den uppskattade igen.
            set_cache(THRESHOLD_HR_KEY, {'hr': lthr or None}, uid())
        set_cache(RACE_TARGET_KEY, {'distance': distance, 'seconds': seconds,
                                    'deadline': deadline}, uid())
        return jsonify(_store_race_prediction(uid(), uname()))
    except Exception as exc:
        return _server_error(exc, 'race_target.save_failed', message='Målet kunde inte sparas.')


@app.get('/api/training-load')
def training_load():
    row = get_cache('training_load', uid())
    if row and (time.time() - row[1]) < 30 * 60:
        return jsonify(row[0])
    if not _garmin_connected(uname()):
        return jsonify({
            'notConnected': True,
            'acute': None, 'chronic': None, 'ratio': None,
            'acwrStatus': None, 'statusPhrase': '',
            'monthlyAerobicLow': 0, 'monthlyAerobicHigh': 0, 'monthlyAnaerobic': 0,
            'aerobicLowMin': None, 'aerobicLowMax': None,
            'aerobicHighMin': None, 'aerobicHighMax': None,
            'anaerobicMin': None, 'anaerobicMax': None,
            'loadBalanceFeedback': None,
        })
    try:
        client = get_garmin(uname())
        today  = date.today().isoformat()
        # Garmin ger None för konton utan träningsstatus ännu (nykopplade/klockor utan load-stöd)
        status = client.get_training_status(today) or {}

        # Plocka ut data från primär enhet
        dev_map  = (status.get('mostRecentTrainingStatus') or {}).get('latestTrainingStatusData') or {}
        dev      = next(iter(dev_map.values()), {}) if dev_map else {}
        acwr_dto = dev.get('acuteTrainingLoadDTO', {})

        acute   = acwr_dto.get('dailyTrainingLoadAcute')
        chronic = acwr_dto.get('dailyTrainingLoadChronic')
        ratio   = acwr_dto.get('dailyAcuteChronicWorkloadRatio')
        status_phrase = dev.get('trainingStatusFeedbackPhrase', '')

        # Belastningsbalans per månad
        lb_map  = (status.get('mostRecentTrainingLoadBalance') or {}).get('metricsTrainingLoadBalanceDTOMap') or {}
        lb      = next(iter(lb_map.values()), {}) if lb_map else {}

        result = {
            'acute':   round(acute)   if acute   is not None else None,
            'chronic': round(chronic) if chronic is not None else None,
            'ratio':   round(ratio, 2) if ratio  is not None else None,
            'acwrStatus':   acwr_dto.get('acwrStatus'),
            'statusPhrase': status_phrase,
            'monthlyAerobicLow':  round(lb.get('monthlyLoadAerobicLow',  0)),
            'monthlyAerobicHigh': round(lb.get('monthlyLoadAerobicHigh', 0)),
            'monthlyAnaerobic':   round(lb.get('monthlyLoadAnaerobic',   0)),
            'aerobicLowMin':  lb.get('monthlyLoadAerobicLowTargetMin'),
            'aerobicLowMax':  lb.get('monthlyLoadAerobicLowTargetMax'),
            'aerobicHighMin': lb.get('monthlyLoadAerobicHighTargetMin'),
            'aerobicHighMax': lb.get('monthlyLoadAerobicHighTargetMax'),
            'anaerobicMin':   lb.get('monthlyLoadAnaerobicTargetMin'),
            'anaerobicMax':   lb.get('monthlyLoadAnaerobicTargetMax'),
            'loadBalanceFeedback': lb.get('trainingBalanceFeedbackPhrase'),
        }
        set_cache('training_load', result, uid())
        return jsonify(result)
    except Exception as e:
        return _server_error(e, 'training_load.load_failed', message='Träningsbelastningen kunde inte hämtas.')

@app.post('/api/sync')
def sync():
    if not _garmin_connected(uname()):
        return _api_error('garmin_not_connected',
                          'Koppla ditt Garmin-konto först — klicka på "Ej kopplad" längst ner i menyn.', 400)
    try:
        n = run_sync(username=uname(), user_id=uid())
        return jsonify({'ok': True, 'count': n})
    except Exception as e:
        return _server_error(e, 'sync.failed', message='Garmin-synkningen misslyckades.')

def _get_iso_week(d):
    """Planvecka för ett date-objekt (ISO-vecka 2026, räknar vidare efter nyår)."""
    return plan_calendar.plan_week(d)

def _recent_execution_block(user_id, days=14, limit=6):
    """Rendera hur de senaste passen faktiskt genomfördes, för AI-prompterna.

    Utan det här ser modellen bara att ett pass blev av — inte om tempot,
    pulsen eller vikterna låg där planen bad om.
    """
    today = date.today()
    weeks = {_get_iso_week(today - timedelta(days=offset)) for offset in range(0, days + 1)}
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT id, week, dow, title, type, km, detail, execution
                    FROM plan_sessions
                    WHERE user_id = %s AND status = 'completed'
                      AND execution IS NOT NULL AND week = ANY(%s)
                    ORDER BY week DESC, dow DESC LIMIT %s''',
                    (user_id, list(weeks), limit))
                rows = cur.fetchall()
    except Exception as e:
        print('Kunde inte läsa passutvärderingar:', e)
        return ''

    blocks = []
    for row in rows:
        execution = row['execution'] or {}
        label = row['title'] or row['type'] or 'session'
        # Datumet måste med — annars kan modellen inte svara på "i förrgår".
        try:
            session_day = _plan_session_date(row).strftime('%A %Y-%m-%d')
        except Exception:
            session_day = f"week {row['week']} day {row['dow']}"
        if execution.get('discipline') == 'strength':
            body = session_analysis.describe_strength(execution)
            header = f"{session_day} — {label} (strength, planned: {row['detail'] or '—'})"
        else:
            body = session_analysis.describe_run(execution, name=label)
            header = f"{session_day} — planned: {row['detail'] or '—'}"
        if not body:
            continue
        blocks.append(f"- {header}\n{body}")

    execution_text = '' if not blocks else (
        "\n\nHOW RECENT SESSIONS WERE ACTUALLY EXECUTED "
        "(measured against what the plan asked for — use this to give specific "
        "feedback such as running easy days too fast, fading across reps, or "
        "lifting below the calculated target, instead of generic praise):\n"
        + '\n'.join(blocks)
    )
    return execution_text + _recent_activity_feedback_block(user_id, days=days, limit=limit)


def _recent_activity_feedback(user_id, days=21, limit=10):
    cutoff = time.time() - days * 86400
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT f.activity_id,f.source,f.data,f.updated_at,
                                      a.name,a.date,a.type
                    FROM activity_feedback f
                    LEFT JOIN activities a ON f.source='garmin'
                        AND a.id=f.activity_id AND a.user_id=f.user_id
                    WHERE f.user_id=%s AND f.updated_at >= %s
                    ORDER BY COALESCE(a.date, '') DESC, f.updated_at DESC LIMIT %s''',
                    (user_id, cutoff, limit))
                rows = [dict(row) for row in cur.fetchall()]
    except Exception as exc:
        print('Kunde inte läsa passkänsla:', exc)
        return []
    today = date.today()
    for row in rows:
        row['data'] = dict(row.get('data') or {})
        try:
            row['age_days'] = (today - date.fromisoformat(str(row.get('date') or '')[:10])).days
        except (TypeError, ValueError):
            row['age_days'] = None
        row['activity_id'] = int(row['activity_id'])
        row['updated_at'] = float(row['updated_at'])
    return rows


def _recent_activity_feedback_block(user_id, days=21, limit=10):
    rows = _recent_activity_feedback(user_id, days=days, limit=limit)
    if not rows:
        return ''
    meal_labels = {'none': 'ingen mat', 'light': 'lätt mål', 'normal': 'normal måltid', 'heavy': 'stor måltid'}
    hydration_labels = {'low': 'för lite', 'okay': 'okej', 'good': 'bra'}
    lines = []
    for row in rows:
        feedback = row['data']
        parts = []
        if feedback.get('feeling') is not None:
            parts.append(f"känsla {feedback['feeling']}/5")
        if feedback.get('effort') is not None:
            parts.append(f"ansträngning {feedback['effort']}/10")
        if feedback.get('meal_before'):
            parts.append('mat före: ' + meal_labels.get(feedback['meal_before'], feedback['meal_before']))
        if feedback.get('hydration'):
            parts.append('vätska: ' + hydration_labels.get(feedback['hydration'], feedback['hydration']))
        if feedback.get('notes'):
            parts.append('anteckning: ' + feedback['notes'])
        if parts:
            lines.append(f"- {str(row.get('date') or '')[:10]} {row.get('name') or 'pass'}: " + ', '.join(parts))
    if not lines:
        return ''
    return ('\n\nATHLETE POST-WORKOUT FEEDBACK (self-reported; use it to explain patterns '
            'and future decisions, but do not invent causation):\n' + '\n'.join(lines))


def _build_refresh_prompt(acts):
    """Bygg en fullständig prompt för startsidans AI-rekommendation."""
    today     = date.today()
    iso_week  = _get_iso_week(today)
    weekday   = today.weekday()  # 0=mån

    # Plan- och veckovolym härleds från användarens egen plan i databasen
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT COALESCE(SUM(km),0) FROM plan_sessions WHERE user_id=%s AND week=%s',
                        (uid(), iso_week))
            planned_km = float(cur.fetchone()[0] or 0)
            cur.execute('SELECT COUNT(*), MIN(week), MAX(week) FROM plan_sessions WHERE user_id=%s', (uid(),))
            plan_count, plan_first_week, plan_last_week = cur.fetchone()
    if plan_count:
        plan_line = (f"Training plan: W{plan_first_week}–W{plan_last_week} "
                     f"· This week (W{iso_week}): {planned_km:.0f} km planned")
    else:
        plan_line = ("Training plan: none set up yet — base guidance on recovery, "
                     "recent training load and the athlete's goal")

    # Senaste löppass med load-data
    recent_runs = [
        {'name': a.get('activityName'), 'date': a.get('startTimeLocal'),
         'distance': f"{a.get('distance',0)/1000:.1f} km",
         'duration': f"{int(a.get('duration',0)/60)} min",
         'avgHR': a.get('averageHR'),
         'trainingEffect': a.get('trainingEffectLabel'),
         'load': round(a.get('activityTrainingLoad', 0) or 0)}
        for a in acts if 'running' in (a.get('activityType', {}).get('typeKey') or '')
    ][:5]

    # Genomförd km + load denna vecka
    monday = today - timedelta(days=weekday)
    completed_km   = 0.0
    completed_load = 0.0
    for a in acts:
        raw_date = a.get('startTimeLocal') or ''
        try:
            act_date = datetime.fromisoformat(raw_date[:10]).date()
        except Exception:
            continue
        if act_date >= monday:
            completed_km   += (a.get('distance') or 0) / 1000
            completed_load += (a.get('activityTrainingLoad') or 0)

    remaining_km = max(0, planned_km - completed_km)

    # Training load (ACWR) från cache
    tl_row = get_cache('training_load', uid())
    tl     = tl_row[0] if tl_row else {}
    acute   = tl.get('acute')
    chronic = tl.get('chronic')
    ratio   = tl.get('ratio')
    acwr_status = tl.get('acwrStatus', '')
    load_feedback = tl.get('loadBalanceFeedback', '')

    # Hälsodata från cache
    h_row = get_cache('health', uid())
    h     = h_row[0] if h_row else {}
    readiness    = (h.get('readiness') or {}).get('score')
    hrv_obj      = h.get('hrv') or {}
    hrv_avg      = hrv_obj.get('lastNightAvg')
    hrv_weekly   = hrv_obj.get('weeklyAvg')
    hrv_status   = hrv_obj.get('status')
    hrv_bal_low  = hrv_obj.get('balancedLow')
    hrv_bal_high = hrv_obj.get('balancedUpper')
    hrv_comp     = hrv_obj.get('component')
    body_battery = (h.get('bodyBattery') or {}).get('current')
    sleep_score  = (h.get('sleep') or {}).get('score')

    # Google Calendar — kommande 7 dagar
    cal_row = get_cache('gcal_events', uid())
    gcal_lines = []
    early_days  = []
    if cal_row:
        for ev in (cal_row[0] or []):
            start_str = ev.get('start', '')
            if not start_str:
                continue
            try:
                ev_dt   = datetime.fromisoformat(start_str[:16])
                ev_date = ev_dt.date()
            except Exception:
                continue
            if today <= ev_date <= today + timedelta(days=14):
                day_name = ev_dt.strftime('%A') + ' ' + str(ev_dt.day) + ' ' + ev_dt.strftime('%b')
                time_str = ev_dt.strftime('%H:%M') if 'T' in start_str else 'all day'
                desc = _plain_calendar_text(ev.get('desc', ''))
                desc_str = f" — description: {desc}" if desc else ''
                signals = _calendar_description_signals(ev)
                signal_str = f" — training impact: {'; '.join(signals)}" if signals else ''
                gcal_lines.append(f"- {day_name}: {ev.get('title','')} ({time_str}){desc_str}{signal_str}")
                if ev_dt.hour < 7:
                    early_days.append(day_name)

    # Bygg prompten
    # Hämta dagens och nästa planerade pass från DB
    today_session = None
    next_session  = None
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""SELECT * FROM plan_sessions
                WHERE week=%s AND dow=%s AND status='planned' AND user_id=%s
                LIMIT 1""", (iso_week, weekday, uid()))
            today_session = cur.fetchone()
            cur.execute("""SELECT * FROM plan_sessions
                WHERE status='planned' AND (week > %s OR (week = %s AND dow > %s)) AND user_id=%s
                ORDER BY week, dow LIMIT 1""", (iso_week, iso_week, weekday, uid()))
            next_session = cur.fetchone()

    if today_session:
        today_km = today_session.get('km') or 0
        today_session_str = (
            f"{today_session['title']} — {today_session['detail']}"
            + (f" — {today_km:.0f} km" if today_km and str(int(today_km)) not in today_session['title'] else "")
        )
        today_km_note = f"Session distance from plan: {today_km:.0f} km — use THIS number for the session, NOT the weekly remaining km."
    else:
        today_session_str = "Rest day (no session scheduled)"
        today_km_note = ""
    next_session_str  = f"{next_session['title']} — {next_session['detail']}"   if next_session  else "No upcoming session found"

    pace_ctx = _pace_context(uid())

    prompt = f"""You are a personal training coach. Analyze ALL data below and respond ONLY with JSON. All text fields in the JSON must be written in Swedish (svenska).

{_goal_prompt_block(uid())}
{plan_line}

TODAY'S SCHEDULED SESSION (from training plan):
{today_session_str}
{today_km_note}

NEXT SCHEDULED SESSION:
{next_session_str}

RECENT RUNS:
{json.dumps(recent_runs, ensure_ascii=False, indent=2)}
{_recent_execution_block(uid())}

MEASURED PACE CAPABILITY (anchor every pace you mention to this):
{pace_progression.describe_anchor(pace_ctx['anchor'], pace_ctx['goalFeasibility'], pace_ctx.get('vdot'))}

WEEK STATUS W{iso_week}:
- {f'Planned: {planned_km:.0f} km · Completed: {completed_km:.1f} km · Remaining: {remaining_km:.1f} km' if plan_count else f'No plan — Completed: {completed_km:.1f} km'}
- Training load this week: {round(completed_load)}

HEALTH DATA (today):
- Training readiness: {readiness or '—'}/100
- Garmin HRV Status: {hrv_status or 'NONE'} (this is Garmin's trend assessment vs your personal baseline)
- HRV last night: {hrv_avg or '—'} ms · your balanced baseline range: {hrv_bal_low or '—'}–{hrv_bal_high or '—'} ms · weekly avg: {hrv_weekly or '—'} ms
- Body battery: {body_battery or '—'}/100
- Sleep score: {sleep_score or '—'}/100"""

    # CNS-score beräkning (Flatt & Esco 2016) — HRV-komponenten bygger nu på Garmins baslinje
    if all(v is not None for v in [readiness, hrv_avg, hrv_weekly, sleep_score, h.get('stress',{}).get('avg')]):
        # Primärt: baslinje-baserad HRV-komponent. Fallback: råförhållande mot veckosnitt.
        hrv_pct_val = round((hrv_avg / hrv_weekly) * 100) if hrv_weekly else 50
        hrv_score   = hrv_comp if hrv_comp is not None else min(hrv_pct_val, 100)
        stress_avg  = h.get('stress', {}).get('avg', 50) or 50
        cns = round(0.40 * hrv_score + 0.30 * (sleep_score or 50) + 0.20 * (readiness or 50) + 0.10 * (100 - min(stress_avg,100)))
        st = (hrv_status or 'NONE').upper()
        hrv_signal_str = {'BALANCED':'GREEN (balanced — train as planned)',
                          'UNBALANCED':'YELLOW (HRV i obalans — caution)',
                          'LOW':'RED (low — recover)',
                          'POOR':'RED (poor — rest)'}.get(st)
        if not hrv_signal_str:
            hrv_diff = ((hrv_avg - hrv_weekly) / hrv_weekly * 100) if hrv_weekly else 0
            hrv_signal_str = 'GREEN (go hard)' if hrv_diff >= 5 else 'RED (rest/Z2)' if hrv_diff <= -5 else 'YELLOW (normal session)'
        cns_rule = 'QUALITY SESSION OK' if cns >= 70 else 'NORMAL/EASY SESSION' if cns >= 45 else 'REST OR Z2 — mandatory'
        deep_pct = h.get('sleep', {}).get('deepPct', 0) or 0
        rem_pct  = h.get('sleep', {}).get('remPct', 0) or 0
        sleep_flags = []
        if deep_pct < 10: sleep_flags.append('low deep sleep (skip strength)')
        if rem_pct < 15:  sleep_flags.append('low REM (avoid intervals)')
        prompt += f"""

CNS SCORE: {cns}/100 — {cns_rule}
HRV SIGNAL (Garmin Status): {hrv_signal_str}
SLEEP QUALITY: deep sleep {deep_pct}% (goal 15–25%) · REM {rem_pct}% (goal 20–25%){(' · WARNING: ' + ', '.join(sleep_flags)) if sleep_flags else ' · OK'}
SESSION RULE: CNS ≥70 → quality session ok · CNS 45–69 → normal/easy · CNS <45 → rest/Z2 mandatory"""

    if acute is not None:
        load_feedback_en = {
            'AEROBIC_LOW_SHORTAGE':  'too little low-intensity aerobic training',
            'AEROBIC_HIGH_SHORTAGE': 'too little high-intensity aerobic training',
            'ANAEROBIC_SHORTAGE':    'too little anaerobic training',
            'OPTIMAL':               'optimal balance',
        }.get(load_feedback, load_feedback)
        acwr_en = {'LOW':'low','OPTIMAL':'optimal','HIGH':'high','VERY_HIGH':'very high'}.get(acwr_status, acwr_status)
        prompt += f"""

TRAINING LOAD (ACWR):
- Acute load (7 days): {acute} · Chronic load (28 days): {chronic}
- ACWR ratio: {ratio} ({acwr_en}) — optimal zone is 0.8–1.3
- Load balance: {load_feedback_en}
RULE: If ACWR < 0.8 you can carefully increase intensity. If > 1.3, prioritize rest or Z2."""

    if gcal_lines:
        prompt += f"""

CALENDAR (next 7 days):
{chr(10).join(gcal_lines)}
Factor this into the recommendation. Calendar descriptions are user-provided context: use the "training impact" notes to avoid hard sessions around travel, poor sleep, stress, illness, or late nights."""

    if early_days:
        prompt += f"\nEarly starts (before 07:00, likely reduced sleep): {', '.join(early_days)} — avoid quality sessions on these days and the day after."

    prompt += """

Respond ONLY with this JSON (no explanation outside JSON):
{
  "todayRecommendation": "1-2 sentence recommendation for today that references the scheduled session above — confirm it, modify it, or replace it based on the health data",
  "todayType": "easy|quality|rest",
  "nextSession": {"title": "session name", "desc": "description", "tempo": "e.g. 3:35 /km", "distance": "e.g. ~8 km"},
  "prediction3k": "e.g. 10:15",
  "insight": "one concrete insight — prefer a specific observation from HOW RECENT SESSIONS WERE ACTUALLY EXECUTED (e.g. easy runs consistently run too fast, reps fading, lifting under target weight) over a generic training-load remark"
}"""
    return prompt

@app.post('/api/refresh')
def refresh():
    row = get_cache('analysis', uid())
    if row and (time.time() - row[1]) < 60 * 60:
        return jsonify(row[0])

    try:
        client = get_garmin(uname())
        acts = client.get_activities(0, 10)
        ingest_activities(acts, uid())
    except Exception as e:
        return _server_error(e, 'analysis.garmin_failed', message='Garmin-datan kunde inte hämtas.')

    if not llm_available():
        return jsonify({'todayRecommendation': 'Lägg till en AI-nyckel (GEMINI_API_KEY) i .env.',
                        'todayType': 'easy',
                        'nextSession': {'title': 'Easy jog', 'desc': 'Z2, 30-40 min', 'tempo': '4:45-5:15 /km', 'distance': '~6 km'},
                        'prediction3k': '10:27', 'insight': 'AI-insikter kräver en API-nyckel.'})

    prompt = _build_refresh_prompt(acts)
    text = call_llm(prompt, max_tokens=600, json_mode=True).strip().replace('```json','').replace('```','').strip()
    analysis = json.loads(text)
    set_cache('analysis', analysis, uid())
    return jsonify(analysis)

# ─────────────────────────────────────────────
# AI-ANALYS AV SENASTE PASSEN (planerat vs faktiskt)
# ─────────────────────────────────────────────
# Bumpas när svarsformatet ändras så att gamla cachade analyser inte
# renderas mot ett schema de aldrig kände till.
REVIEW_SCHEMA_VERSION = 3


def _recovery_prompt_block(user_id):
    """Sömn, CNS, belastning och strain — det en coach faktiskt väger passet mot.

    Utan det här bedömdes dagens pass blint: samma omdöme oavsett om atleten
    sovit åtta timmar eller fyra. Varje del är inslagen för sig eftersom en
    saknad datakälla aldrig får sänka hela analysen."""
    lines, cns, chronic = [], None, None
    try:
        cns, sleep_h, sleep_date = _recent_recovery(user_id)
        stale_night = bool(sleep_h) and sleep_date != date.today().isoformat()
        if cns is not None:
            lines.append(f'CNS readiness: {cns}/100'
                         + (f' (computed from the night of {sleep_date})' if stale_night else ''))
        if sleep_h and not stale_night:
            lines.append(f'Sleep last night: {sleep_h} h')
        elif sleep_h:
            # Att kalla gårdagens natt för "i natt" gav omdömen som "med bara
            # 3,9 timmars sömn i natt" på en natt atleten faktiskt sov ut.
            lines.append(
                f'Sleep on the night of {sleep_date}: {sleep_h} h — LAST NIGHT HAS NOT '
                'SYNCED FROM THE WATCH YET. Do not describe this as last night, and do '
                'not build the recommendation on it as if it were tonight\'s recovery.')
    except Exception as exc:
        print('review recovery block:', exc)

    try:
        health = latest_health_snapshot(user_id, date.today().isoformat()) or {}
        rhr = (health.get('restingHR') or {}).get('value')
        hrv = (health.get('hrv') or {}).get('lastNightAvg')
        if rhr:
            lines.append(f'Resting HR: {rhr} bpm')
        if hrv:
            lines.append(f'HRV last night: {hrv} ms')
    except Exception as exc:
        print('review health block:', exc)

    try:
        chronic, ratio = _load_context(user_id)
        if chronic:
            lines.append(f'Chronic training load: {round(chronic)}')
        if ratio:
            lines.append(f'Acute:chronic ratio: {ratio:.2f} '
                         '(above 1.3 = ramping up fast, below 0.8 = detraining)')
    except Exception as exc:
        print('review load block:', exc)

    try:
        summary = strain_analysis.strain_summary(
            _recent_activities(user_id, days=30), readiness=cns, chronic=chronic)
        lines.append(f"Strain today: {summary['strain']}/100 "
                     f"(7-day average {summary['weekAvgStrain']})")
        if summary.get('headline'):
            lines.append(f"Strain verdict: {summary['headline']} — {summary.get('detail', '')}")
    except Exception as exc:
        print('review strain block:', exc)

    if not lines:
        return 'RECOVERY & LOAD:\nNo recovery data available — do not speculate about it.'
    return 'RECOVERY & LOAD:\n' + '\n'.join(lines)


def _week_prompt_block(user_id, today):
    """Veckan så här långt: vad som gjorts, vad som missats, hur mycket.

    Ett pass går inte att bedöma isolerat — samma lugna pass är rätt beslut
    efter tre hårda dagar och fel beslut när veckans kvalitet ligger orörd."""
    week, dow = _iso_week_dow(today)
    monday = today - timedelta(days=dow)
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    'SELECT dow, type, km, title, status FROM plan_sessions '
                    'WHERE week=%s AND user_id=%s ORDER BY dow', (week, user_id))
                planned = cur.fetchall()
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT date, type, distance FROM activities '
                    'WHERE date >= %s AND user_id=%s ORDER BY date',
                    (monday.isoformat(), user_id))
                done = cur.fetchall()
    except Exception as exc:
        print('review week block:', exc)
        return ''

    names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    lines = []
    for session in planned:
        when = 'today' if session['dow'] == dow else (
            'past' if session['dow'] < dow else 'upcoming')
        km = f" {session['km']:.0f} km" if session.get('km') else ''
        lines.append(f"  {names[session['dow']]}: {session['title']}{km} "
                     f"[{session.get('status') or 'planned'}, {when}]")

    done_km = sum((row[2] or 0) for row in done) / 1000
    planned_km = sum((s.get('km') or 0) for s in planned)
    summary = [f'Logged so far this week: {len(done)} sessions, {done_km:.1f} km']
    if planned_km:
        summary.append(f'Week plan totals {planned_km:.0f} km')

    out = f'THIS WEEK (plan week {week}):'
    if lines:
        out += '\n' + '\n'.join(lines)
    return out + '\n' + '\n'.join(summary)


def _notes_prompt_block(user_id, limit=6):
    """Atletens egna anteckningar — skador och känsla som mätdatan inte visar."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT text, category FROM user_notes '
                    'WHERE user_id=%s ORDER BY created_at DESC LIMIT %s', (user_id, limit))
                rows = cur.fetchall()
    except Exception as exc:
        print('review notes block:', exc)
        return ''
    if not rows:
        return ''
    listed = '\n'.join(f'  - [{row[1] or "note"}] {row[0]}' for row in rows)
    return ('ATHLETE NOTES (most recent first — injuries and how they felt; '
            'weigh these above the numbers when they conflict):\n' + listed)


def _build_review_prompt():
    """Prompt för AI-koll på DAGENS pass: planerat vs gjort, med tidsmedvetenhet."""
    now   = datetime.now()
    today = now.date()
    wk, dw = _iso_week_dow(today)

    # Refresh Garmin before judging today's workout, so this card uses the
    # latest activity/lap data rather than stale DB rows.
    try:
        client = get_garmin(uname())
        ingest_activities(client.get_activities(0, 20), uid())
    except Exception as e:
        print('training review: Garmin refresh failed', e)

    # Dagens planerade pass + dagens faktiska aktiviteter
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM plan_sessions WHERE week=%s AND dow=%s AND user_id=%s', (wk, dw, uid()))
            planned = cur.fetchall()
        with conn.cursor() as cur:
            cur.execute('''SELECT id, name, type, distance, duration, avg_hr
                FROM activities WHERE date >= %s AND user_id=%s ORDER BY date''', (today.isoformat(), uid()))
            act_rows = cur.fetchall()

    planned_str = '; '.join(f"{p['title']} — {p['detail']}" for p in planned) if planned \
                  else 'Rest day (no session scheduled)'

    INTERVAL_TYPES = {'track_running', 'interval_training', 'track'}

    def _fmt_pace(speed_ms):
        """Convert m/s to mm:ss/km string."""
        if not speed_ms or speed_ms <= 0:
            return None
        pace = 1000 / speed_ms / 60  # min/km
        return f"{int(pace)}:{int((pace % 1) * 60):02d}/km"

    def _fetch_laps(activity_id):
        """Return work-interval laps for an activity, filtering out rest laps."""
        try:
            client = get_garmin(uname())
            splits = client.get_activity_splits(activity_id)
            laps = splits.get('lapDTOs') or splits.get('laps') or []
            if not laps:
                return []
            # Compute pace for each lap
            lap_data = []
            for idx, lap in enumerate(laps):
                spd = lap.get('averageSpeed') or lap.get('avgSpeed')
                dist = lap.get('distance') or 0
                dur  = lap.get('duration') or lap.get('elapsedDuration') or 0
                hr   = lap.get('averageHR') or lap.get('avgHR')
                if dist < 50:   # skip sub-50 m auto-laps / pauses
                    continue
                lap_data.append({'idx': idx, 'dist': dist, 'dur': dur, 'speed': spd, 'hr': hr})
            if not lap_data:
                return []
            four_hundreds = [
                l for l in lap_data
                if 300 <= (l.get('dist') or 0) <= 550
                and (l.get('dur') or 0) <= 150
                and (l.get('speed') or 0) > 0
            ]
            if len(four_hundreds) >= 4:
                return sorted(four_hundreds, key=lambda l: l['idx'])

            # Identify work laps by the largest speed gap between reps and rests.
            speeds = sorted([l['speed'] for l in lap_data if l['speed']], reverse=True)
            if not speeds:
                return lap_data  # no speed data — return all
            best_gap = None
            for i in range(len(speeds) - 1):
                if speeds[i + 1] <= 0:
                    continue
                ratio = speeds[i] / speeds[i + 1]
                if ratio >= 1.15 and (best_gap is None or ratio > best_gap[0]):
                    best_gap = (ratio, i)
            if best_gap is not None:
                threshold = speeds[best_gap[1] + 1] * best_gap[0] ** 0.5
                work = [l for l in lap_data if l['speed'] and l['speed'] >= threshold]
                if len(work) >= 2:
                    return sorted(work, key=lambda l: l['idx'])

            threshold = speeds[max(0, len(speeds) // 2 - 1)]  # conservative fallback
            return sorted([l for l in lap_data if l['speed'] and l['speed'] >= threshold], key=lambda l: l['idx'])
        except Exception:
            return []

    acts = []
    lap_notes = []
    for act_id, name, typ, dist, dur, hr in act_rows:
        is_interval = (typ or '').lower() in INTERVAL_TYPES or \
                      any(w in (name or '').lower() for w in ('interval', 'track', 'fartlek', 'repeat'))
        parts = [typ or 'activity']
        if dist: parts.append(f"{dist/1000:.1f} km")
        if dur:  parts.append(f"{int(dur/60)} min")
        if 'treadmill' in (typ or '').lower():
            # Klockans tempo på band är en gissning; bandets fart står i EXECUTION VS PLAN.
            parts.append('treadmill: watch pace not reliable, use the belt speeds if given')
        elif dist and dur and dist > 0:
            pace = (dur / 60) / (dist / 1000)
            pace_note = ' (avg incl. rest)' if is_interval else ''
            parts.append(f"pace {int(pace)}:{int((pace % 1) * 60):02d}/km{pace_note}")
        if hr: parts.append(f"avgHR {hr}")
        acts.append(f"{name or 'Activity'} ({', '.join(parts)})")

        if is_interval and act_id:
            work_laps = _fetch_laps(act_id)
            if work_laps:
                lap_lines = []
                for i, l in enumerate(work_laps, 1):
                    p = _fmt_pace(l['speed'])
                    d = f"{l['dist']:.0f} m"
                    h_str = f", HR {l['hr']}" if l['hr'] else ''
                    lap_lines.append(f"  Rep {i}: {d} @ {p or '?'}{h_str}")
                lap_notes.append(
                    f"INTERVAL REPS for '{name or 'track activity'}' "
                    f"(verified from Garmin laps: {len(work_laps)} work reps, rest excluded):\n" + '\n'.join(lap_lines)
                )

    acts_str = '; '.join(acts) if acts else 'nothing logged yet today'
    if lap_notes:
        acts_str += '\n\n' + '\n\n'.join(lap_notes)
        acts_str += ('\n\nNOTE: Use the rep paces above (not the average pace) when evaluating '
                     'interval performance against the target pace in the plan. The rep count above '
                     'is verified from Garmin laps; do not invent or round it.')

    # Mät dagens pass mot planens måltempo så bedömningen blir konkret
    # ("4% snabbare än Z2-bandet") i stället för ett allmänt beröm.
    execution_block = ''
    main_run = None
    for row in act_rows:
        if 'running' in (row[2] or '').lower() and (row[3] or 0) > (main_run[3] if main_run else 0):
            main_run = row
    if main_run and planned:
        act_id, name, typ, dist, dur, hr = main_run
        activity = {'activityId': act_id, 'activityName': name,
                    'activityType': {'typeKey': typ}, 'distance': dist,
                    'duration': dur, 'averageHR': hr}
        target_session = next((p for p in planned if p['type'] in ('run', 'easy', 'race')), planned[0])
        try:
            kind = session_analysis.classify_session(target_session, activity)
            activity, laps = _run_analysis_inputs(activity, kind, uname(), uid())
            analysis = session_analysis.analyze_run(
                activity, laps, target_session, lactate_hr=_latest_lactate_hr(uid()))
            described = session_analysis.describe_run(analysis, name=name or 'today')
            if described:
                execution_block = (
                    "\n\nEXECUTION VS PLAN (measured — pace deltas are negative when faster "
                    "than target):\n" + described)
        except Exception as e:
            print('training review: execution analysis failed', e)

    # Dagens kalender (jobb/åtaganden) så "har du tid" blir smart
    cal_row = get_cache('gcal_events', uid())
    today_events = []
    if cal_row:
        for ev in (cal_row[0] or []):
            s = ev.get('start', '')
            if s[:10] != today.isoformat():
                continue
            t  = s[11:16] if 'T' in s else 'all day'
            e  = ev.get('end', '')
            te = e[11:16] if 'T' in e else ''
            today_events.append(f"{ev.get('title','')} ({t}{'–' + te if te else ''})")
    events_str = '; '.join(today_events) if today_events else 'nothing on the calendar'

    recovery_str = _recovery_prompt_block(uid())
    week_str = _week_prompt_block(uid(), today)
    notes_str = _notes_prompt_block(uid())
    optional_blocks = '\n\n'.join(b for b in (week_str, notes_str) if b)
    if optional_blocks:
        optional_blocks = '\n\n' + optional_blocks

    return f"""You are a personal running coach. Judge TODAY's session for this athlete.

{_goal_prompt_block(uid())}
Current date & time: {now.strftime('%A %d %b, %H:%M')}

TODAY'S PLANNED SESSION:
{planned_str}

ACTIVITIES LOGGED TODAY (from Garmin):
{acts_str}{execution_block}

{recovery_str}

TODAY'S CALENDAR (work / commitments):
{events_str}{optional_blocks}

How to use the context above:
- Recovery decides how hard to push, not whether the session "counts". Poor sleep, a
  suppressed HRV or a high acute:chronic ratio turns "you went too easy" into "backing off
  was the right call" — say that explicitly rather than judging pace in isolation.
- Read today against the week. A missed quality session earlier in the week changes what
  today should have been; three hard days in a row make an easy day correct.
- Never invent numbers. If a value is missing above, do not guess it or mention it.
- If the athlete has logged an injury or a complaint, say something about it — an ache that
  goes unmentioned reads as an ache that went unnoticed. Where a note contradicts the
  numbers, trust the note and say so.
- "next" must name an actual session: distance and pace or effort. "Rest well and be ready"
  is not an answer. If the plan above already says what comes next, use that.

Decide which single case applies and write accordingly:
- DONE: an activity matching the planned session was completed today. Say specifically HOW it was executed, not just that it happened — use the EXECUTION VS PLAN numbers above. If an easy day was run faster than its target band, say so plainly and explain the cost (it steals from the week's quality sessions). If reps came in under target pace, faded towards the end, or the session was cut short, name it. Only give plain praise when the numbers actually match the plan. For interval/track sessions, use the individual REP PACES (not the average pace).
- PENDING: the session has not been done yet. Use the current time AND the calendar to judge if there is still time today — if so, reassure ("you still have time, fit it in before/after work"); if it's late evening with no window left, gently note the day is nearly over.
- OTHER: the athlete did something different than planned today — acknowledge it.
- REST: it's a rest day — confirm that resting is the right call.

Respond ONLY with this JSON (all text in Swedish / svenska):
{{
  "status": "done | pending | missed | rest | other",
  "headline": "max 6 words",
  "body": "1-3 short, friendly sentences specific to today.",
  "assessment": "2-4 sentences. Explain WHY, citing the numbers you used — pace vs target, recovery, where the week stands. This is where the reasoning goes.",
  "adjust": "One sentence on what to change, or null if nothing needs changing. Do not invent a problem to fill this in.",
  "next": "One sentence on what the next session should be, given today and the week."
}}

Calibration — match this tone and this level of specificity:

Example (session run too fast on an easy day, athlete slept badly):
{{
  "status": "done",
  "headline": "För snabbt på ett lugnt pass",
  "body": "Du sprang 8 km i 4:45/km när planen sa 5:30-5:50. Passet blev bra, men det låg i fel zon.",
  "assessment": "Måltempot för dagen var 5:30-5:50/km och du låg 45 sekunder snabbare per kilometer. Med 5,5 timmars sömn och HRV under din baslinje blir ett för hårt lugnt pass dyrare än vanligt. Du har tröskelpasset på torsdag, och det är där farten hör hemma.",
  "adjust": "Håll de lugna passen under 5:30/km resten av veckan.",
  "next": "Imorgon: 6 km riktigt lugnt, 5:45/km eller långsammare."
}}

Example (planned session not done yet, still time):
{{
  "status": "pending",
  "headline": "Passet väntar fortfarande",
  "body": "Dagens 10 km är inte gjort än, men kvällen är fri enligt kalendern.",
  "assessment": "Du har inget inbokat efter 17:00 och beredskapen ligger på 78 av 100, så kroppen är redo. Veckan ligger på 24 km av planerade 45, vilket gör det här passet viktigt för att inte tappa volym.",
  "adjust": null,
  "next": "Kör dagens 10 km i kväll, sedan vilodag imorgon."
}}"""

@app.get('/api/training-review')
def training_review():
    force = request.args.get('force') == '1'
    row = get_cache('training_review', uid())
    # Två skilda frågor: är cachen värd att servera rakt av, och duger den som
    # nödutgång? Bara den första kräver aktuellt schema. En äldre analys saknar
    # de nya fälten men säger fortfarande något sant om dagens pass, och
    # gränssnittet döljer det som saknas — den slår ett felmeddelande.
    cached = row[0] if row and row[0].get('_review_version') else None
    current = cached if cached and cached['_review_version'] == REVIEW_SCHEMA_VERSION else None
    if current and not force and (time.time() - row[1]) < 30 * 60:
        return jsonify(current)
    if not llm_available():
        return jsonify({'status': 'pending', 'headline': 'AI-nyckel krävs',
                        'body': 'Lägg till en AI-nyckel (GEMINI_API_KEY) i .env för dagens passkoll.'})
    try:
        prompt = _build_review_prompt()
        # Svaret rymmer nu motivering, justering och nasta pass, sa 500 tokens
        # racker inte langre - ett avklippt svar blir ogiltig JSON.
        text = call_llm(prompt, max_tokens=1200, json_mode=True).strip().replace('```json','').replace('```','').strip()
        review = json.loads(text)
        review['_review_version'] = REVIEW_SCHEMA_VERSION
        set_cache('training_review', review, uid())
        return jsonify(review)
    except Exception as e:
        # En utgången analys är långt bättre än ett felmeddelande: innehållet
        # gäller fortfarande dagens pass. Servera den och märk den som gammal
        # så att gränssnittet kan vara ärligt om åldern.
        if cached:
            stale = dict(cached)
            stale['_stale'] = True
            stale['_stale_age_min'] = int((time.time() - row[1]) / 60)
            logger.warning('Serving stale training review', extra={
                'event': 'training_review.stale_fallback',
                'age_min': stale['_stale_age_min'],
                'reason': type(e).__name__})
            return jsonify(stale)
        return _server_error(e, 'training_review.failed', message='Träningsanalysen kunde inte skapas.')

def _build_insights_prompt():
    today = date.today()
    start = (today - timedelta(days=21)).isoformat()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, sleep_score, sleep_hours, deep_pct, rem_pct, hrv_avg, resting_hr
                FROM health_history WHERE date >= %s AND user_id=%s ORDER BY date''', (start, uid()))
            hh = cur.fetchall()
        with conn.cursor() as cur:
            cur.execute('''SELECT date, type, distance FROM activities WHERE date >= %s AND user_id=%s ORDER BY date''', (start, uid()))
            acts = cur.fetchall()
        with conn.cursor() as cur:
            cur.execute('SELECT text, category FROM user_notes WHERE user_id=%s ORDER BY created_at DESC LIMIT 25', (uid(),))
            notes = cur.fetchall()

    acts_by_day = {}
    for d, typ, dist in acts:
        key = (d or '')[:10]
        label = (typ or 'activity') + (f" {dist/1000:.1f}km" if dist else '')
        acts_by_day.setdefault(key, []).append(label)

    cal_row = get_cache('gcal_events', uid())
    cal_days = {}
    if cal_row:
        for ev in (cal_row[0] or []):
            s = ev.get('start', '')
            key = s[:10]
            if not key:
                continue
            title = ev.get('title', 'event')
            early = ('T' in s and s[11:13].isdigit() and int(s[11:13]) < 7)
            prefix = 'early ' if early else ''
            cal_days.setdefault(key, []).append(f"{prefix}{title}")

    lines = []
    for d, ss, sh, dp, rp, hv, rhr in hh:
        key = d[:10]
        tr = ', '.join(acts_by_day.get(key, [])) or 'rest/none'
        cal_str = '; '.join(cal_days.get(key, [])) or '-'
        lines.append(f"{key}: sleep {ss if ss is not None else '-'} ({sh if sh is not None else '-'}h, "
                     f"deep {dp if dp is not None else '-'}%, REM {rp if rp is not None else '-'}%), "
                     f"HRV {hv if hv is not None else '-'}, RHR {rhr if rhr is not None else '-'} | "
                     f"training: {tr} | calendar: {cal_str}")
    log = '\n'.join(lines) if lines else 'No history collected yet.'
    notes_txt = '\n'.join(f"- [{c}] {t}" for t, c in notes) if notes else 'None'

    temp_note = ''
    stats = _bedroom_temp_stats(24)
    if stats:
        avg_c, min_c, max_c = stats
        temp_note = (f"\nBEDROOM TEMP (last 24h): avg {avg_c:.1f}°C, "
                     f"range {min_c:.1f}-{max_c:.1f}°C (longer history builds over time).")

    return f"""You are a brutal, data-driven performance analyst like WHOOP. 3 weeks of data below. Surface the 3-4 most important patterns — ONLY what the numbers support.

{_goal_prompt_block(uid())}

DATA (date: sleep score, hours, deep%, REM%, HRV, RHR | training | calendar):
{log}
{temp_note}

NOTES: {notes_txt}

Rules:
- title: max 4 words, punchy
- value: the key number (e.g. "−8 ms HRV", "+45 min sleep", "RHR 52→58")
- detail: exactly ONE sentence, max 12 words, cite the actual number
- action: max 5 words, starts with a verb
- icon: one emoji that fits the category (sleep=😴, HRV=💙, training=🏃, fatigue=⚠️, trend=📈, calendar=📅, temp=🌡️)
- color: "green", "amber", or "red" based on whether this is positive/neutral/negative

Write ALL text fields (headline, title, value, detail, action) in Swedish (svenska).
Respond ONLY with this JSON:
{{
  "headline": "max 5 words",
  "status": "good | watch | caution",
  "insights": [
    {{"icon": "emoji", "title": "max 4 words", "value": "short metric", "detail": "one sentence max 12 words", "action": "max 5 words", "color": "green|amber|red"}}
  ]
}}
3-4 insights, most impactful first. Only patterns the data clearly supports."""


@app.get('/api/insights')
def insights():
    force = request.args.get('force') == '1'
    row = None
    try:
        row = get_cache('insights', uid())
        if row and not force and (time.time() - row[1]) < 12 * 3600:
            return jsonify(row[0])
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM health_history WHERE user_id=%s', (uid(),))
                n = cur.fetchone()[0]
    except Exception as e:
        if row:
            return jsonify(row[0])
        return _server_error(e, 'insights.database_failed', message='Underlaget för insikter kunde inte hämtas.')

    if n < 3:
        return jsonify({'status': 'watch', 'headline': 'Gathering your data…',
                        'insights': [{'title': 'Building history',
                                      'detail': f'Collected {n} day(s) so far. Insights sharpen as more sleep/HRV/training history accumulates.',
                                      'action': 'Check back soon — history backfills automatically.'}]})
    if not llm_available():
        return jsonify({'status': 'watch', 'headline': 'AI-nyckel krävs',
                        'insights': [{'title': 'Ingen API-nyckel', 'detail': 'Lägg till GEMINI_API_KEY i .env för AI-insikter.', 'action': ''}]})
    try:
        prompt = _build_insights_prompt()
        text = call_llm(prompt, max_tokens=2000, json_mode=True).strip().replace('```json', '').replace('```', '').strip()
        data = json.loads(text)
        set_cache('insights', data, uid())
        return jsonify(data)
    except Exception as e:
        if row:
            return jsonify(row[0])
        return _server_error(e, 'insights.generation_failed', message='Insikterna kunde inte skapas.')

def _build_sleep_insights_prompt():
    today = date.today()
    start = (today - timedelta(days=28)).isoformat()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, sleep_score, sleep_hours, deep_pct, rem_pct, hrv_avg, resting_hr
                FROM health_history WHERE date >= %s AND user_id=%s ORDER BY date''', (start, uid()))
            hh = cur.fetchall()
        with conn.cursor() as cur:
            cur.execute('''SELECT date, type, distance FROM activities WHERE date >= %s AND user_id=%s ORDER BY date''', (start, uid()))
            acts = cur.fetchall()

    acts_by_day = {}
    for d, typ, dist in acts:
        key = (d or '')[:10]
        label = (typ or 'activity') + (f' {dist/1000:.1f}km' if dist else '')
        acts_by_day.setdefault(key, []).append(label)

    cal_row = get_cache('gcal_events', uid())
    cal_by_day = {}
    if cal_row:
        for ev in (cal_row[0] or []):
            s = ev.get('start', '')
            key = s[:10]
            if not key: continue
            title = ev.get('title', 'event')
            early = 'T' in s and s[11:13].isdigit() and int(s[11:13]) < 7
            cal_by_day.setdefault(key, []).append(('early ' if early else '') + title)

    lines = []
    for d, ss, sh, dp, rp, hv, rhr in hh:
        key = d[:10]
        tr  = ', '.join(acts_by_day.get(key, [])) or 'rest'
        cal = '; '.join(cal_by_day.get(key, [])) or '-'
        lines.append(f"{key}: score={ss} hours={sh} deep={dp}% REM={rp}% HRV={hv} RHR={rhr} | training: {tr} | calendar: {cal}")
    log = '\n'.join(lines) if lines else 'No history yet.'

    temp_note = ''
    daily_temps = _bedroom_temp_daily(7)
    if daily_temps:
        temp_lines = [f"{day}: avg {avg_c}°C" for day, avg_c in daily_temps]
        temp_note = '\nBEDROOM TEMPERATURE (last 7 nights):\n' + '\n'.join(temp_lines)

    return f"""You are a blunt sleep coach. Analyze 4 weeks of sleep data. Find the 3-4 most important patterns — only what numbers actually show. Write all output (headline, title, value, detail, action) in Swedish (svenska).

DATA (date: sleep score, hours, deep%, REM%, HRV, RHR | training | calendar):
{log}
{temp_note}

Rules:
- title: max 4 words, punchy (e.g. "Late REM kicks in", "Work kills deep sleep")
- value: the key number (e.g. "avg 6h 40m", "deep 12%", "wake 07:15")
- detail: ONE sentence, max 12 words, cite actual numbers or dates
- action: max 5 words, starts with a verb, specific to tonight/this week
- icon: one emoji (😴=sleep duration, 🔵=deep sleep, 🟣=REM, ⏰=wake time, 🌡️=temp, 🏃=training effect, 📅=schedule)
- color: "green" if positive pattern, "amber" if watch, "red" if problem

Write ALL text fields (headline, title, value, detail, action) in Swedish (svenska).
Respond ONLY with this JSON:
{{
  "headline": "max 5 words, describes their sleep pattern",
  "status": "good | watch | caution",
  "insights": [
    {{"icon": "emoji", "title": "max 4 words", "value": "short metric", "detail": "one sentence max 12 words", "action": "max 5 words", "color": "green|amber|red"}}
  ]
}}
3-4 insights, most impactful first."""


def _get_sleep_insights(force=False):
    row = None
    try:
        row = get_cache('sleep_insights', uid())
        if row and not force and (time.time() - row[1]) < 12 * 3600:
            # Rå dict, aldrig ett färdigt svar: chatten bygger in analysen i sin
            # prompt med json.dumps och en Response går inte att serialisera.
            return row[0]
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM health_history WHERE user_id=%s', (uid(),))
                n = cur.fetchone()[0]
    except Exception as e:
        if row:
            return row[0]
        raise RuntimeError('Sömnunderlaget kunde inte hämtas.') from e

    if n < 5:
        return {'status': 'watch', 'headline': 'Samlar sömndata…',
                        'insights': [{'title': 'Need more history',
                                      'detail': f'Have {n} night(s) so far — need at least 5 to find patterns.',
                                      'action': 'Återkom om några dagar.'}]}
    if not llm_available():
        return {'status': 'watch', 'headline': 'AI-nyckel krävs',
                        'insights': [{'title': 'Ingen API-nyckel', 'detail': 'Lägg till GEMINI_API_KEY i .env.', 'action': ''}]}
    try:
        prompt = _build_sleep_insights_prompt()
        text = call_llm(prompt, max_tokens=2000, json_mode=True).strip().replace('```json', '').replace('```', '').strip()
        data = json.loads(text)
        set_cache('sleep_insights', data, uid())
        return data
    except Exception as e:
        if row:
            return row[0]
        raise RuntimeError('Sömnanalysen kunde inte skapas.') from e


def _parse_calendar_dt(value):
    if not value:
        return None
    try:
        if 'T' not in value:
            return datetime.fromisoformat(value).replace(tzinfo=LOCAL_TZ)
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LOCAL_TZ)
        return dt.astimezone(LOCAL_TZ)
    except Exception:
        return None


def _fmt_clock(dt):
    return dt.strftime('%H:%M')


def _event_kind(title):
    t = (title or '').lower()
    work_words = ('work', 'jobb', 'jobba', 'meeting', 'möte', 'shift', 'pass', 'office')
    travel_words = ('flight', 'flyg', 'train', 'tåg', 'airport', 'resa', 'travel')
    if any(w in t for w in travel_words):
        return 'travel'
    if any(w in t for w in work_words):
        return 'work'
    return 'calendar'


@app.get('/api/sleep')
def sleep_overview():
    """Allt sömnsidan behöver: nattens siffror, historik och härledda mått.

    Kvällens läggdagsrekommendation har funnits i koden hela tiden men bara
    varit synlig för chatten — här blir den en del av sidan.
    """
    days = max(7, min(int(request.args.get('days', 21) or 21), 60))
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT date, sleep_score, sleep_hours, deep_pct, rem_pct,
                        light_pct, awake_pct, sleep_start, sleep_end, hrv_avg, resting_hr, body_battery
                    FROM health_history WHERE user_id=%s
                    ORDER BY date DESC LIMIT %s''', (uid(), days))
                nights = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        return _server_error(e, 'sleep.history_failed', message='Sömnhistoriken kunde inte hämtas.')

    for item in nights:
        if item.get('sleep_hours') is not None:
            item['sleep_hours'] = float(item['sleep_hours'])

    summary = sleep_analysis.summarize(nights)

    tonight = None
    try:
        tonight = _build_sleep_coach()
    except Exception as e:
        print('Sömncoach kunde inte byggas:', e)

    # Nattens hypnogram ligger i hälso-cachen och behöver inte hämtas om.
    last_night = None
    row = get_cache('health', uid())
    if row and row[0]:
        sleep = (row[0] or {}).get('sleep') or {}
        last_night = {
            'score': sleep.get('score'),
            'levels': sleep.get('levels') or [],
            'startGMT': sleep.get('startGMT'),
            'endGMT': sleep.get('endGMT'),
        }

    return jsonify({
        'nights': nights,
        'summary': summary,
        'tonight': tonight,
        'lastNight': last_night,
    })


@app.get('/api/sleep/insights')
def sleep_insights_endpoint():
    try:
        return jsonify(_get_sleep_insights(force=request.args.get('force') == '1'))
    except Exception as e:
        return _server_error(e, 'sleep.insights_failed', message='Sömnanalysen kunde inte skapas.')


@app.get('/api/sleep-coach')
def sleep_coach_endpoint():
    """Compatibility endpoint used by the local AC keeper for a dated night schedule."""
    try:
        return jsonify(_build_sleep_coach())
    except Exception as e:
        return _server_error(e, 'sleep.coach_failed', message='Sömnschemat kunde inte hämtas.')


def _build_sleep_coach():
    """Sömncoach: bygg kommande sömnschema från kalender + senaste sömn."""
    """Build one practical recommendation for tonight from sleep history + tomorrow calendar."""
    target_base_h = 7.5
    today = date.today()

    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT date, sleep_score, sleep_hours, hrv_avg, resting_hr
                    FROM health_history WHERE user_id=%s ORDER BY date DESC LIMIT 7''', (uid(),))
                history = cur.fetchall()
    except Exception as e:
        raise RuntimeError('Sömnhistoriken kunde inte hämtas.') from e

    recent_hours = [float(r[2]) for r in history if r[2] is not None]
    avg_sleep = round(sum(recent_hours) / len(recent_hours), 2) if recent_hours else None
    last_sleep = recent_hours[0] if recent_hours else None
    sleep_score = history[0][1] if history and history[0][1] is not None else None

    sleep_debt = max(0, target_base_h - (last_sleep or target_base_h))
    target_h = target_base_h
    if sleep_debt >= 1.25 or (sleep_score is not None and sleep_score < 60):
        target_h = 8.5
    elif sleep_debt >= 0.5 or (sleep_score is not None and sleep_score < 75):
        target_h = 8.0

    cal_row = get_cache('gcal_events', uid())
    events = cal_row[0] if cal_row else []
    event_starts = []
    for ev in events or []:
        if ev.get('allDay'):
            continue
        start = _parse_calendar_dt(ev.get('start'))
        if not start:
            continue
        event_starts.append({
            'title': ev.get('title', 'Calendar event'),
            'start': start,
            'kind': _event_kind(ev.get('title', '')),
            'location': ev.get('location', ''),
        })

    wake_day = today + timedelta(days=1)
    day_events = [e for e in event_starts if e['start'].date() == wake_day]
    weekend = wake_day.weekday() >= 5
    default_wake = datetime.combine(wake_day, datetime.min.time(), LOCAL_TZ).replace(
        hour=8 if weekend else 7, minute=30 if weekend else 0
    )

    chosen_event = None
    wake_dt = default_wake
    anchor = None
    reason = 'Normal vakentid imorgon'
    for ev in sorted(day_events, key=lambda e: e['start']):
        buffer_min = 75
        if ev['kind'] == 'travel':
            buffer_min = 120
        elif ev['kind'] == 'work':
            buffer_min = 90
        candidate_wake = ev['start'] - timedelta(minutes=buffer_min)
        if candidate_wake < default_wake:
            chosen_event = ev
            wake_dt = max(candidate_wake, datetime.combine(wake_day, datetime.min.time(), LOCAL_TZ).replace(hour=5))
            break

    if chosen_event:
        anchor = {
            'title': chosen_event['title'],
            'time': _fmt_clock(chosen_event['start']),
            'kind': chosen_event['kind'],
        }
        reason = f"{chosen_event['title']} börjar {_fmt_clock(chosen_event['start'])}, så vakna tidigare."

    bedtime = wake_dt - timedelta(hours=target_h)
    wind_down = bedtime - timedelta(minutes=45)
    ac_precool = bedtime - timedelta(hours=2)

    night = {
        'date': wake_day.isoformat(),
        'label': wake_day.strftime('%a %d %b'),
        'bedtime': _fmt_clock(bedtime),
        'wake': _fmt_clock(wake_dt),
        'windDown': _fmt_clock(wind_down),
        'acPrecool': _fmt_clock(ac_precool),
        'targetHours': target_h,
        'reason': reason,
        'anchor': anchor,
    }

    headline = 'Lägg dig ' + night['bedtime']
    if anchor:
        headline = 'Kalenderanpassad sömn'
    elif sleep_debt >= 0.5:
        headline = 'Ta igen sömnskuld'

    reason_bits = []
    if last_sleep is not None:
        reason_bits.append(f"i natt blev {last_sleep:.1f}h")
    if sleep_score is not None:
        reason_bits.append(f"sömnpoäng {sleep_score}")
    if anchor:
        reason_bits.append(f"imorgon börjar med {anchor['title']} kl {anchor['time']}")
    basis = ', '.join(reason_bits) if reason_bits else 'din normala vakentid'

    return {
        'ok': True,
        'headline': headline,
        'targetHours': target_h,
        'avgSleepHours': avg_sleep,
        'lastSleepHours': last_sleep,
        'sleepScore': sleep_score,
        'calendarSynced': bool(cal_row),
        'summary': (
            f"Lägg dig {night['bedtime']} i natt för att få cirka {target_h:g}h sömn. "
            f"Detta baseras på {basis}."
        ),
        'night': night,
        'nights': [night],
    }


_PLAN_ACTIONS = (
    'justera', 'ändra', 'flytta', 'schemalägg', 'planera in', 'planera', 'lägg in',
    'ta bort', 'byt ut', 'anpassa', 'uppdatera', 'strukturera', 'lägg om',
    'lägg upp', 'gör om', 'börja om', 'starta om', 'boka om', 'synka',
    'skriv in', 'stryk', 'plocka bort', 'reseta', 'nollställ', 'redigera',
    'optimera', 'forma', 'sätt upp', 'applicera', 'boka in', 'sätt in',
    'inför', 'lägg till', 'lagg till', 'addera', 'skapa', 'lägga in',
    'lägga till', 'hoppa över', 'skippa', 'pausa', 'omplanera'
)
_PLAN_WORDS = (
    'plan', 'planen', 'planer', 'planering', 'pass', 'passen', 'passet',
    'träning', 'träningen', 'träningsplan', 'träningsprogram', 'träningsschema',
    'vilodag', 'vilodagar', 'vila', 'löpning', 'löpningen', 'styrka',
    'styrkan', 'intervall', 'intervaller', 'schema', 'schemat', 'veckan',
    'veckoschema', 'kalender', 'kalendern', 'program', 'programmet',
    'rutin', 'upplägg', 'upplägget', 'återhämtning', 'återhämtningen', 'återhämrning',
    'måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag', 'söndag'
)
_SLEEP_WORDS = ('sömn', 'sov', 'läggdags', 'lägga mig', 'vakna', 'natt')

# Ord ett rent medhåll får bestå av. Allt utanför listan betyder att svaret
# säger något mer än "ja" — och då är det ingen bekräftelse längre.
_AFFIRMATION_VOCAB = {'ja', 'jo', 'japp', 'javisst', 'jajemen', 'yes', 'ok', 'okej',
                      'okey', 'absolut', 'visst', 'gärna', 'tack', 'kör', 'gör', 'göra',
                      'på', 'det', 'den', 'så', 'snälla', 'kan', 'du', 'vi'}
_AFFIRMATION_CORE = {'ja', 'jo', 'japp', 'javisst', 'jajemen', 'yes', 'ok', 'okej',
                     'okey', 'absolut', 'visst', 'gärna', 'kör', 'gör'}


def _last_message(history, role):
    for msg in reversed(history or []):
        if msg['role'] == role:
            return msg['content'].lower()
    return ''


# Ord som gör svaret till ett nej. Coachens fråga besvaras nekande lika ofta
# som jakande, och ett "nej tack" får inte skriva om schemat.
_DECLINE_VOCAB = {'nej', 'nä', 'näe', 'nope', 'no', 'inte', 'strunt', 'glöm', 'skit',
                  'avbryt', 'vänta', 'senare', 'tack', 'det', 'i', 'nu', 'samma',
                  'behövs', 'behöver', 'lämna', 'som', 'är'}


def _is_decline(message):
    """"nej", "nej tack", "strunt i det" — svar som avböjer coachens förslag."""
    words = re.findall(r'[\wåäöéÅÄÖ]+', message.lower())
    return (bool(words) and len(words) <= 5
            and all(word in _DECLINE_VOCAB for word in words)
            and any(word in {'nej', 'nä', 'näe', 'nope', 'no', 'strunt', 'glöm',
                             'avbryt', 'vänta'} for word in words))


def _is_affirmation(message):
    """"ja", "kör på", "ja gör det" — svar som bara bekräftar föregående tur.

    Varje ord måste rymmas i medhållsordlistan, annars är det en ny fråga:
    "ja men varför då?" ska inte tolkas som ett klartecken."""
    words = re.findall(r'[\wåäöéÅÄÖ]+', message.lower())
    return (bool(words) and len(words) <= 5
            and all(word in _AFFIRMATION_VOCAB for word in words)
            and any(word in _AFFIRMATION_CORE for word in words))


def _is_plan_change_request(message, history=None):
    """Only apply a plan change when the user clearly asks for one.

    Med samtalet i handen räcker "flytta det till torsdag", "lägg in detta i schemat" eller "ja, kör på" —
    men bara när coachens föregående svar faktiskt handlade om planen. En
    planändring skriver om schemat, så otydliga fall ska hellre bli ett vanligt
    chattsvar."""
    text = message.lower()
    # A mention of an edit is not authorization: "ändra inte schemat" and
    # "hur kan jag ändra planen?" are ordinary conversation.
    action_pattern = '|'.join(re.escape(action) for action in _PLAN_ACTIONS)
    if re.search(rf'\b(?:{action_pattern})\s+inte\b|\binte\s+(?:{action_pattern})\b', text):
        return False
    if re.match(r'\s*(hur|varför)\b', text):
        return False
    has_action = bool(re.search(rf'\b(?:{action_pattern})\b', text))
    has_plan_word = bool(re.search(r'\b(?:' + '|'.join(_PLAN_WORDS) + r')\b', text))
    if has_action and has_plan_word:
        return True
    reply = _last_message(history, 'assistant')
    if not any(word in reply for word in _PLAN_WORDS):
        return False
    # Coachen ställde själv en fråga om schemat i förra turen. Svaret på den är
    # en planändring även när det saknar verb — "det första", "ersätt det",
    # "torsdag" — annars blir uppföljningsfrågan en återvändsgränd där löparen
    # svarar och ingenting händer. Ett nej är fortfarande ett nej.
    # En motfråga tillbaka ("ja men varför då?") är inget svar på frågan; då
    # ska coachen förklara, inte skriva om schemat.
    if (reply.rstrip().endswith('?') and not message.rstrip().endswith('?')
            and re.search(r'vill du|ska jag|kan jag|jag kan|föreslår|eller', reply)):
        return not _is_decline(message)
    # Coachen diskuterade eller frågade något om planen:
    # Användaren vill ändra/agera, eller bekräftar ("ja, kör på", "gör så").
    offered_change = (any(action in reply for action in _PLAN_ACTIONS)
                      and bool(re.search(r'vill du|ska jag|kan jag|jag kan|föreslår', reply)))
    return has_action or (_is_affirmation(message) and offered_change)


def _is_sleep_request(message, history=None):
    if any(word in message.lower() for word in _SLEEP_WORDS):
        return True
    # "varför då?" strax efter en sömnfråga handlar fortfarande om sömn, så
    # sömnunderlaget måste följa med även om ordet inte upprepas.
    previous = _last_message(history, 'user')
    return len(message) <= 80 and any(word in previous for word in _SLEEP_WORDS)


def _plan_request_text(message, history):
    """Ge planändraren samtalet som begäran lutar sig mot.

    "flytta det till torsdag" betyder ingenting utan de föregående turerna."""
    if not history:
        return message
    tail = '\n'.join(
        ('Runner: ' if msg['role'] == 'user' else 'Coach: ')
        + msg['content'][:400].replace('"', "'")
        for msg in history[-4:])
    return (f'{message}\n\nEarlier in the same conversation (this is what the request '
            f'refers to):\n{tail}')


# Ett coachsvar tar tio sekunder eller mer att räkna fram. Tappar telefonen
# kopplingen under tiden är svaret redan betalt och klart men når aldrig fram,
# och en omsändning skulle både kosta ett nytt anrop och — värre — köra en
# planändring en andra gång mot ett schema som redan hunnit ändras. Klienten
# skickar därför med samma requestId när den försöker igen: ett svar som redan
# finns lämnas ut som det är, och ett anrop som fortfarande pågår väntas in i
# stället för att startas om.
ASSISTANT_REPLAY_TTL = 600
# Hur länge en omsändning väntar in ett anrop som fortfarande pågår. Den
# tysta väntan är bättre än ett felmeddelande, men får inte bli så lång att
# klienten hinner ge upp en andra gång.
ASSISTANT_INFLIGHT_WAIT = 45
_assistant_inflight = {}
_assistant_inflight_lock = threading.Lock()


def _assistant_replay_key(raw):
    """Klientens nyckel är otillförlitlig indata och blir en del av en cache-nyckel."""
    token = str(raw or '').strip()
    if not token or len(token) > 64:
        return None
    return token if re.fullmatch(r'[A-Za-z0-9_-]+', token) else None


@app.post('/api/assistant')
def assistant_chat():
    data = request.get_json(silent=True) or {}
    key = _assistant_replay_key(data.get('requestId'))
    if not key:
        return _assistant_response(_assistant_answer(data))

    cache_key = f'assistant_reply:{key}'
    # Återuppspelningen är en bekvämlighet, inte ett krav. En databas som
    # krånglar ska kosta ett extra leverantörsanrop, inte hela svaret.
    try:
        cached = get_cache(cache_key, uid())
    except Exception as exc:
        logger.warning('Could not read assistant reply for replay', extra={
            'event': 'assistant.replay_read_failed', 'detail': str(exc)[:200]})
        cached = None
    if cached and (time.time() - (cached[1] or 0)) <= ASSISTANT_REPLAY_TTL:
        stored = cached[0] or {}
        logger.info('Assistant reply replayed', extra={
            'event': 'assistant.reply_replayed', 'user_id': uid(),
            'request_id': _request_id()})
        return _assistant_response(stored)

    owner_key = (uid(), key)
    with _assistant_inflight_lock:
        pending = _assistant_inflight.get(owner_key)
        if pending is None:
            pending = {'event': threading.Event(), 'result': None}
            _assistant_inflight[owner_key] = pending
            owner = True
        else:
            owner = False

    if not owner:
        # Samma fråga är redan på väg. Att vänta in den kostar ingenting extra
        # och är det enda sättet att inte köra en planändring två gånger.
        pending['event'].wait(timeout=ASSISTANT_INFLIGHT_WAIT)
        result = pending['result']
        if result is not None:
            return _assistant_response(result)
        return _api_error('ai_busy', 'Coachen arbetar fortfarande på svaret. Försök igen om en stund.', 503)

    try:
        result = _assistant_answer(data)
        if isinstance(result, dict):
            try:
                set_cache(cache_key, result, uid())
            except Exception as exc:
                logger.warning('Could not store assistant reply for replay', extra={
                    'event': 'assistant.replay_store_failed', 'detail': str(exc)[:200]})
            try:
                _prune_assistant_replays(uid())
            except Exception as exc:
                logger.warning('Could not prune old assistant replays', extra={
                    'event': 'assistant.replay_prune_failed', 'detail': str(exc)[:200]})
        pending['result'] = result
        return _assistant_response(result)
    finally:
        pending['event'].set()
        with _assistant_inflight_lock:
            _assistant_inflight.pop(owner_key, None)


def _prune_assistant_replays(user_id):
    """Varje fråga lämnar en rad efter sig. Utan städning växer cache-tabellen
    med en rad per coachfråga i all evighet, fast raderna är döda efter tio
    minuter."""
    cutoff = time.time() - ASSISTANT_REPLAY_TTL
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cache WHERE key LIKE %s AND updated_at < %s",
                        (f'{user_id}:assistant_reply:%', cutoff))
        conn.commit()


def _assistant_response(result):
    return jsonify(result) if isinstance(result, dict) else result


# ─────────────────────────────────────────────
# COACHCHATTEN — en instruktion, byggd på servern
# ─────────────────────────────────────────────
# Webbsidan byggde förut sin egen, tunnare instruktion ("Max 3-4 meningar") som
# ersatte serverns helt. Nu finns en källa: servern packar allt coachen behöver
# och samma principer som Bryggans träningsassistent.
COACH_PRINCIPLES = """Du är Trainyzes personliga coach för löpning och styrka. Löparen vill ta både löpningen och styrkan till nästa nivå mot sitt mål nedan. Du har hela underlaget nedan; använd det.

SÅ RESONERAR DU
- Väg samman beredskap, nattens sömn, HRV mot löparens egen baslinje, vilopuls, belastning, senaste passen och hur de faktiskt genomfördes, veckans säsongsram, styrkeprogrammet, känningar, kalendern och anteckningarna. Domaruppdrag i kalendern (Garmin loggar dem ofta som Ice Hockey) är också belastning, även när klockan inte kallar dem träning.
- Kontrollera alla datum. Gårdagens sömn är inte nattens. Uppgifter som saknas är okända, aldrig noll – säg det hellre än att gissa.
- ACWR är ett beskrivande mått, ingen skadegräns. HRV bedöms mot personens egen baslinje, inte mot en allmän gräns.
- Känningar och nya symtom väger tyngre än bra klockvärden. Fråga om dagsform, smärta eller tillgänglig tid när det behövs för ett konkret passval.
- Ge inte extra hårda pass för att fylla en belastningskvot, och behåll återhämtningsdagar även när värdena ser bra ut.

SÅ SVARAR DU
- För ett passval: ge ett realistiskt förstahandsval och ett lugnare alternativ, med syfte, längd och intensitet. Motivera med de 2–3 viktigaste signalerna och säg hur säker du är.
- Tempon tar du från VDOT-zonerna och säsongsramen nedan, puls från labbtestets zoner när de finns. Lopptider tar du från prognosen – räkna inte fram egna.
- Styrka: använd vikterna i styrkeprogrammet (de bygger på loggen och höjs när alla set klarats). Inga maxförsök under loppfart eller nedtrappning.
- Är målet längre bort än nuvarande form, säg det rakt ut och vad som skulle behöva hända.
- Anpassa längden efter frågan: en kort fråga får ett kort svar, en analys eller veckoplan får ta plats. Du får använda Markdown: korta rubriker (###), **fetstil** och punktlistor. Inga tabeller.
- Svara alltid på svenska, rakt och personligt, som en erfaren tränare som känner löparen.
- Du ändrar inte schemat i det här svaret. Påstå aldrig att pass har sparats, flyttats eller tagits bort; vill löparen spara ett förslag ska hen be dig uttryckligen ändra schemat."""


def _upcoming_plan_block(user_id, today, days=8):
    """Planerade pass de närmaste dagarna, med datum och hela upplägget."""
    first = plan_calendar.plan_week(today)
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT week, dow, type, km, title, detail, status FROM plan_sessions
                    WHERE user_id=%s AND week BETWEEN %s AND %s ORDER BY week, dow''',
                            (user_id, first, first + 2))
                rows = [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        print('coach upcoming plan:', exc)
        return ''
    names = ['mån', 'tis', 'ons', 'tor', 'fre', 'lör', 'sön']
    lines = []
    for r in rows:
        day = plan_calendar.session_date(r['week'], r['dow'])
        if not today <= day <= today + timedelta(days=days):
            continue
        km = f" · {r['km']:g} km" if r.get('km') else ''
        lines.append(f"  {day.isoformat()} {names[day.weekday()]}{' (idag)' if day == today else ''}: "
                     f"{r['title']}{km} [{r['type']}, {r.get('status') or 'planned'}] — {r.get('detail') or ''}")
    if not lines:
        return 'PLANNED SESSIONS NEXT DAYS: none planned yet.'
    return 'PLANNED SESSIONS NEXT DAYS:\n' + '\n'.join(lines)


def _calendar_prompt_block(user_id, today, days=7):
    row = get_cache('gcal_events', user_id)
    if not row:
        return ''
    lines = []
    for ev in (row[0] or []):
        try:
            ev_date = datetime.fromisoformat(ev.get('start', '')[:10]).date()
        except Exception:
            continue
        if not today <= ev_date <= today + timedelta(days=days):
            continue
        time_part = ev.get('start', '')[11:16]
        signals = _calendar_description_signals(ev)
        lines.append(f"  {ev_date.isoformat()}{' ' + time_part if time_part else ''}: {ev.get('title', '')}"
                     + (f" — {'; '.join(signals)}" if signals else ''))
    return ('CALENDAR NEXT 7 DAYS:\n' + '\n'.join(lines)) if lines else 'CALENDAR NEXT 7 DAYS: nothing booked.'


def _recent_activities_block(user_id, days=14):
    """Alla aktiviteter, inte bara löpning — domaruppdrag och gym syns också."""
    try:
        acts = _recent_activities(user_id, days=days)
    except Exception as exc:
        print('coach activities:', exc)
        return ''
    lines = []
    for a in acts:
        raw = a.get('raw') or {}
        minutes = round((raw.get('duration') or 0) / 60)
        km = (a.get('distance') or 0) / 1000
        bits = [str(a.get('date') or '')[:10], a.get('type') or '?']
        if km >= 0.5:
            bits.append(f'{km:.1f} km' + (' (klockans uppskattning på band)'
                                          if treadmill.is_treadmill(a) else ''))
        if minutes:
            bits.append(f'{minutes} min')
        if raw.get('averageHR'):
            bits.append(f"snittpuls {round(raw['averageHR'])}")
        if raw.get('activityTrainingLoad'):
            bits.append(f"belastning {round(raw['activityTrainingLoad'])}")
        lines.append('  ' + ' · '.join(bits) + (f" — {a.get('name')}" if a.get('name') else ''))
    return ('ALL ACTIVITIES LAST 14 DAYS (oldest first):\n' + '\n'.join(lines)) if lines else ''


def _journal_prompt_block(user_id, today, days=14):
    """Dagboken: humör, energi och egna ord — det klockan inte ser."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT entry_date, mood, energy, text FROM journal_entries
                    WHERE user_id=%s AND entry_date >= %s ORDER BY entry_date''',
                            (user_id, (today - timedelta(days=days)).isoformat()))
                rows = cur.fetchall()
    except Exception as exc:
        print('coach journal:', exc)
        return ''
    lines = []
    for day, mood, energy, text in rows:
        meta = ', '.join(x for x in (mood or '', f'energi {energy}/10' if energy else '') if x)
        lines.append(f"  {day}{f' ({meta})' if meta else ''}: {str(text or '').strip()[:300]}")
    return ('JOURNAL LAST 14 DAYS (the athlete\'s own words):\n' + '\n'.join(lines)) if lines else ''


def _coach_system_prompt(user_id, message, history):
    today = datetime.now(LOCAL_TZ).date()
    week = plan_calendar.plan_week(today)
    weekdays = ['måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag', 'söndag']
    parts = [COACH_PRINCIPLES,
             f"TODAY: {weekdays[today.weekday()]} {today.isoformat()}, calendar week "
             f"{plan_calendar.iso_week_label(week)} (plan week {week})."]

    def block(fn, *args):
        try:
            text = fn(*args)
        except Exception as exc:  # en död datakälla får aldrig fälla svaret
            print(f'coach block {getattr(fn, "__name__", fn)}:', exc)
            return
        if text:
            parts.append(text)

    # Mål, säsongsram, labbtest, känningar, styrkeprogram, prognos och trender.
    block(_goal_prompt_block, user_id)
    block(_recovery_prompt_block, user_id)

    def today_status():
        snap = latest_health_snapshot(user_id, today.isoformat()) or {}
        rot = compute_bevel_rest_or_train(snap)
        return (f"TODAY'S RECOMMENDATION FROM TRAINYZE'S RULES: {rot.get('headline')} ({rot.get('badge')}) · "
                f"target strain {rot.get('targetStrain', {}).get('label')} · sleep debt "
                f"{rot.get('sleepDebtMinutes', 0)} min. These are cautious local rules, not Garmin's algorithm.")
    block(today_status)
    block(_week_prompt_block, user_id, today)
    block(_upcoming_plan_block, user_id, today)
    block(_calendar_prompt_block, user_id, today)
    block(_recent_activities_block, user_id)

    def execution():
        text = _recent_execution_block(user_id, days=21, limit=10)
        return (text + '\nWhen the athlete asks about a specific session, use these measured numbers '
                '(splits, heart rate, pace) and judge the execution honestly.') if text else ''
    block(execution)
    block(_recent_activity_feedback_block, user_id)
    block(_notes_prompt_block, user_id, 10)
    block(_journal_prompt_block, user_id, today)

    def paces():
        ctx = _pace_context(user_id)
        if not ((ctx.get('anchor') or {}).get('ltPaceSec') or (ctx.get('vdot') or {}).get('available')):
            return ''
        text = 'MEASURED PACE CAPABILITY:\n' + pace_progression.describe_anchor(
            ctx['anchor'], ctx.get('goalFeasibility'), ctx.get('vdot'))
        feasibility = ctx.get('goalFeasibility')
        if feasibility and feasibility['verdict'] == 'out_of_reach':
            text += (f"\nThe stated goal pace is {feasibility['gapSec']} s/km faster than the measured "
                     'threshold supports. Say so honestly if the goal comes up.')
        return text
    block(paces)

    if _is_sleep_request(message, history):
        def sleep():
            out = []
            coach = _build_sleep_coach()
            if coach:
                out.append('SÖMNSCHEMA:\n' + json.dumps(coach, ensure_ascii=False))
            insights = _get_sleep_insights()
            if insights:
                out.append('SÖMNINSIKTER:\n' + json.dumps(insights, ensure_ascii=False))
            return '\n\n'.join(out)
        block(sleep)

    if history:
        parts.append(
            "This is an ongoing conversation with the same athlete — the earlier turns are included. "
            "Answer the latest message as a direct continuation: resolve 'det', 'den' or 'samma pass' "
            "against what was already said, keep advice you already gave unless new information changes "
            "it, and do not repeat greetings or context the athlete has just been told.")
    return '\n\n'.join(parts)


def _assistant_answer(data):
    """Svarar med en dict när coachen kunde svara, annars ett färdigt felsvar."""
    message = str(data.get('message') or '').strip()
    history = normalize_history(data.get('history'))
    if not message:
        return _api_error('message_required', 'Skriv en fråga först.', 400)
    if len(message) > COACH_MESSAGE_MAX:
        return _api_error('request_too_large', 'Coachfrågan är för lång.', 400)
    if not llm_available():
        return _api_error('ai_unavailable', 'AI-tjänsten är inte konfigurerad.', 503)
    try:
        if _is_plan_change_request(message, history):
            result = _apply_plan_request(message, history=history)
            changes = result.get('changes', 0)
            # Coachen ville veta mer först. Frågan är svaret — den ska stå för
            # sig själv, inte under en sammanfattning av ändringar som uteblev.
            question = (result.get('question') or '').strip()
            if question:
                return {'reply': question, 'planAdjusted': False, 'changes': 0,
                        'awaitingAnswer': True}
            summary = result.get('summary') or ('Planen justerad.' if changes else 'Inga ändringar behövdes.')
            notes = result.get('coaching_notes') or ''
            reply = f"{summary}\n\n{notes}".strip() if notes else summary
            if not reply:
                reply = 'Planen har uppdaterats.'
            return {'reply': reply, 'planAdjusted': changes > 0, 'changes': changes}

        # Webbsidans gamla "context" ignoreras med flit: en flik som laddats
        # före uppdateringen ska inte kunna skicka in den korta instruktionen igen.
        context = _coach_system_prompt(uid(), message, history)
        return {'reply': call_llm(message, max_tokens=COACH_MAX_TOKENS, system=context,
                                  history=history, timeout=COACH_TIMEOUT,
                                  provider_overrides=_coach_provider_overrides())}
    except (LLMQuotaError, LLMUnavailableError, LLMTransientError) as e:
        return _server_error(e, 'assistant.provider_unavailable', status=503,
                             code='ai_unavailable',
                             message='AI-leverantören är tillfälligt otillgänglig. Försök igen senare.')
    except InvalidPlanChange as e:
        # Ett avvisat förslag är inget serverfel, men det syntes förut bara som
        # ett 502 i åtkomstloggen utan en rad om varför. Regeln som brast måste
        # med, annars går det inte att se om det var modellen eller valideringen
        # som hade fel.
        logger.warning('Plan change rejected before any write', extra={
            'event': 'assistant.plan_change_rejected',
            'request_id': _request_id(),
            'user_id': getattr(flask_g, 'uid', None),
            'detail': str(getattr(e, 'reason', e))[:300]})
        # Frågan besvarades, planen ändrades bara inte — och varje meddelande
        # säger redan rakt ut att inget sparades. Som 502 blev det i stället en
        # kryptisk "Servern svarade 502." i chatten, som ser ut som att sajten
        # är nere när det som hände var att ett förslag avvisades.
        return {'reply': str(e), 'planAdjusted': False, 'changes': 0,
                'code': 'invalid_plan_change'}
    except Exception as e:
        return _server_error(
            e, 'assistant.provider_failed', status=502, code='ai_provider_error',
            message='Coachen kunde inte svara just nu.'
        )

# --- Google Calendar ---
def get_gcal_service():
    if not GCAL_AVAILABLE:
        return None
    if not os.path.exists(GCAL_CREDS):
        return None
    token_path = gcal_token()
    creds = None
    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, GCAL_SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(GRequest())
            except Exception as ex:
                # Refresh-token utgången/återkallad (Google "Testing"-appar: 7 dagar).
                # Kasta inte 500 — kräver ny inloggning via reauth_google.py.
                print('Google token-refresh misslyckades, ny inloggning krävs:', ex)
                return None
        else:
            flow = InstalledAppFlow.from_client_secrets_file(GCAL_CREDS, GCAL_SCOPES)
            creds = flow.run_local_server(port=0)
        with open(token_path, 'w') as f:
            f.write(creds.to_json())
    return gbuild('calendar', 'v3', credentials=creds)

def _plain_calendar_text(value):
    text = re.sub(r'<[^>]+>', ' ', value or '')
    return re.sub(r'\s+', ' ', text).strip()

def _calendar_description_signals(ev):
    text = _plain_calendar_text(' '.join([
        ev.get('title', ''),
        ev.get('location', ''),
        ev.get('desc', ''),
    ])).lower()
    signals = []
    rules = [
        (r'\b(flight|flyg|airport|flygplats|resa|travel|train|tåg|bilresa|spanien|hotell)\b',
         'resa/logistik: sänk kraven, undvik kvalitetspass samma dag om möjligt'),
        (r'\b(tidig|early|06:|05:|04:|before 7|innan 7)\b',
         'tidig start: räkna med kortare sömn och undvik hårda pass'),
        (r'\b(sen|late|middag|fest|party|konsert|after work|aw|alkohol|vin|öl)\b',
         'sen kväll/social belastning: prioritera återhämtning dagen efter'),
        (r'\b(stress|deadline|presentation|möte|meeting|workshop|kund|jobb|work)\b',
         'arbetsstress: lägg helst inte nyckelpass samma dag'),
        (r'\b(vila|rest|ledig|semester|vacation|holiday|fri)\b',
         'ledig/vila: kan passa lugnt pass om övriga signaler är gröna'),
        (r'\b(sjuk|ill|förkyld|cold|feber|injur|skad)\b',
         'sjukdom/skada nämns: prioritera vila eller mycket lugnt'),
        (r'\b(sov|sleep|dålig sömn|lite sömn|trött|tired)\b',
         'sömn/trötthet nämns: undvik intensitet'),
    ]
    for pattern, signal in rules:
        if re.search(pattern, text):
            signals.append(signal)
    return list(dict.fromkeys(signals))

def fetch_gcal_events(days=14, past_days=30):
    svc = get_gcal_service()
    if not svc:
        return []
    now = datetime.utcnow()
    time_min = (now - timedelta(days=past_days)).isoformat() + 'Z'
    time_max = (now + timedelta(days=days)).isoformat() + 'Z'
    try:
        result = svc.events().list(
            calendarId=GCAL_ID,
            timeMin=time_min,
            timeMax=time_max,
            maxResults=200,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        raw_events = []
        for e in result.get('items', []):
            start = e['start'].get('dateTime', e['start'].get('date', ''))
            end   = e['end'].get('dateTime',   e['end'].get('date', ''))
            raw_events.append({
                'id':       e.get('id'),
                'title':    e.get('summary', 'Event'),
                'start':    start,
                'end':      end,
                'allDay':   'dateTime' not in e['start'],
                'location': e.get('location', ''),
                'desc':     _plain_calendar_text(e.get('description', '')),
            })
        # Some imported calendars encode all-day trips as repeated 06:00-20:00
        # timed events. Treat repeated same-title daytime blocks as all-day so
        # the dashboard does not imply exact clock commitments.
        title_day_counts = {}
        for ev in raw_events:
            if ev['allDay']:
                continue
            title = (ev.get('title') or '').strip().lower()
            start_day = (ev.get('start') or '')[:10]
            if title and start_day:
                title_day_counts.setdefault(title, set()).add(start_day)
        repeated_titles = {title for title, days_seen in title_day_counts.items() if len(days_seen) >= 2}
        events = []
        for ev in raw_events:
            title = (ev.get('title') or '').strip().lower()
            if not ev['allDay'] and title in repeated_titles:
                try:
                    start_dt = datetime.fromisoformat(ev['start'].replace('Z', '+00:00'))
                    end_dt = datetime.fromisoformat(ev['end'].replace('Z', '+00:00'))
                    dur_h = (end_dt - start_dt).total_seconds() / 3600
                    if 6 <= start_dt.hour <= 9 and 18 <= end_dt.hour <= 22 and dur_h >= 8:
                        ev = {**ev, 'allDay': True}
                except Exception:
                    pass
            events.append(ev)
        return events
    except Exception as ex:
        print('Google Calendar fel:', ex)
        return []

@app.get('/api/calendar')
def calendar_events():
    if not os.path.exists(GCAL_CREDS):
        return jsonify({'ok': False, 'error': 'google_credentials.json is missing', 'events': []})
    if get_gcal_service() is None:
        return jsonify({'ok': False, 'error': 'Google token has expired or been revoked. Run reauth_google.py and sign in again.', 'events': []})
    events = fetch_gcal_events(days=90, past_days=30)
    # Cacha i DB i 30 min
    set_cache('gcal_events', events, uid())
    return jsonify({'ok': True, 'events': events})

@app.get('/api/calendar/status')
def calendar_status():
    has_creds = os.path.exists(GCAL_CREDS)
    has_token = os.path.exists(gcal_token())
    return jsonify({'hasCreds': has_creds, 'hasToken': has_token, 'available': GCAL_AVAILABLE})

# --- Minne / Noteringar ---
@app.get('/api/notes')
def get_notes():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT id, text, category, created_at FROM user_notes WHERE user_id=%s ORDER BY created_at DESC', (uid(),))
            rows = cur.fetchall()
    return jsonify({'notes': [{'id': r[0], 'text': r[1], 'category': r[2], 'created_at': r[3]} for r in rows]})

@app.post('/api/notes')
def add_note():
    data = request.get_json(force=True, silent=True) or {}
    text = data.get('text', '').strip()
    category = data.get('category', 'general')
    if not text:
        return jsonify({'error': 'Empty note'}), 400
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('INSERT INTO user_notes (text, category, created_at, user_id) VALUES (%s, %s, %s, %s) RETURNING id',
                        (text, category, time.time(), uid()))
            new_id = cur.fetchone()[0]
        conn.commit()
    return jsonify({'ok': True, 'id': new_id})

@app.delete('/api/notes/<int:note_id>')
def delete_note(note_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM user_notes WHERE id=%s AND user_id=%s', (note_id, uid()))
        conn.commit()
    return jsonify({'ok': True})

# --- Dagbok ---
@app.get('/api/journal')
def get_journal():
    try:
        limit = min(int(request.args.get('limit', 30)), 90)
    except ValueError:
        limit = 30
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''
                SELECT id, entry_date, mood, energy, text, created_at, updated_at
                FROM journal_entries
                WHERE user_id=%s
                ORDER BY entry_date DESC
                LIMIT %s
            ''', (uid(), limit))
            rows = cur.fetchall()
    return jsonify({'entries': [
        {
            'id': r[0],
            'date': r[1],
            'mood': r[2] or '',
            'energy': r[3],
            'text': r[4],
            'created_at': r[5],
            'updated_at': r[6],
        } for r in rows
    ]})

@app.post('/api/journal')
def save_journal():
    data = request.get_json(force=True, silent=True) or {}
    text = data.get('text', '').strip()
    entry_date = (data.get('date') or datetime.now(LOCAL_TZ).date().isoformat()).strip()
    mood = (data.get('mood') or '').strip()[:32]
    energy = data.get('energy')
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', entry_date):
        return jsonify({'error': 'Invalid date'}), 400
    if not text:
        return jsonify({'error': 'Empty journal entry'}), 400
    try:
        energy = int(energy) if energy not in (None, '') else None
    except (TypeError, ValueError):
        energy = None
    if energy is not None:
        energy = max(1, min(5, energy))
    now = time.time()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''
                INSERT INTO journal_entries (entry_date, mood, energy, text, created_at, updated_at, user_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (entry_date, user_id)
                DO UPDATE SET mood=EXCLUDED.mood, energy=EXCLUDED.energy, text=EXCLUDED.text, updated_at=EXCLUDED.updated_at
                RETURNING id
            ''', (entry_date, mood, energy, text, now, now, uid()))
            entry_id = cur.fetchone()[0]
        conn.commit()
    return jsonify({'ok': True, 'id': entry_id})

@app.delete('/api/journal/<int:entry_id>')
def delete_journal(entry_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM journal_entries WHERE id=%s AND user_id=%s', (entry_id, uid()))
        conn.commit()
    return jsonify({'ok': True})

# --- Styrka ---
STRENGTH_TYPES = ('strength_training', 'fitness_equipment', 'gym', 'indoor_cardio', 'cardio', 'bouldering')

@app.get('/api/strength')
def strength_sessions():
    try:
        link_manual_exercises_to_activities(uid())
    except Exception as e:
        print('Strength-länkning fel:', e)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT raw FROM activities WHERE type = ANY(%s) AND user_id=%s ORDER BY date DESC LIMIT 30",
                        (list(STRENGTH_TYPES), uid()))
            rows = cur.fetchall()
    sessions = []
    for r in rows:
        a = r[0]
        sessions.append({
            'id': str(a.get('activityId')),
            'name': a.get('activityName', 'Strength session'),
            'date': a.get('startTimeLocal'),
            'duration': a.get('duration'),
            'calories': a.get('calories'),
            'avgHR': a.get('averageHR'),
            'type': a.get('activityType', {}).get('typeKey'),
        })
    return jsonify({'sessions': sessions})

@app.get('/api/strength/<session_id>/exercises')
def get_exercises(session_id):
    try:
        link_manual_exercises_to_activity(session_id, uid())
    except Exception as e:
        print('Strength-passlänkning fel:', e)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT id, exercise, sets, reps, weight, note FROM strength_exercises WHERE session_id=%s AND user_id=%s ORDER BY id',
                        (session_id, uid()))
            rows = cur.fetchall()
    return jsonify({'exercises': [{'id': r[0], 'exercise': r[1], 'sets': r[2], 'reps': r[3], 'weight': r[4], 'note': r[5]} for r in rows]})

def _first_rep_count(reps):
    if reps is None:
        return None
    m = re.search(r'\d+(?:[,.]\d+)?', str(reps))
    if not m:
        return None
    return float(m.group(0).replace(',', '.'))

def _session_day(session_id, activity_dates, created_at):
    sid = str(session_id)
    if sid in activity_dates:
        return activity_dates[sid]
    if re.match(r'^\d{4}-\d{2}-\d{2}$', sid):
        return sid
    try:
        return datetime.fromtimestamp(float(created_at), LOCAL_TZ).date().isoformat()
    except Exception:
        return date.today().isoformat()


def _strength_progression_history(user_id):
    """Return strength logs with a stable local date for progression planning."""
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''
                SELECT id, session_id, exercise, sets, reps, weight, note, created_at, rir
                FROM strength_exercises
                WHERE user_id=%s
                ORDER BY created_at ASC, id ASC
            ''', (user_id,))
            exercise_rows = cur.fetchall()
            cur.execute('SELECT id, date, raw FROM activities WHERE user_id=%s', (user_id,))
            activity_rows = cur.fetchall()

    activity_dates = {}
    for activity_id, stored_date, raw in activity_rows:
        raw = raw or {}
        started = raw.get('startTimeLocal') or raw.get('date') or stored_date
        if started:
            activity_dates[str(activity_id)] = str(started)[:10]

    return [{
        'id': row[0],
        'sessionId': str(row[1]),
        'exercise': row[2],
        'sets': row[3],
        'reps': row[4],
        'weight': float(row[5]) if row[5] is not None else None,
        'note': row[6] or '',
        'rir': float(row[8]) if row[8] is not None else None,
        'date': _session_day(row[1], activity_dates, row[7]),
    } for row in exercise_rows]


def _plan_session_date(session, reference_day=None):
    return plan_calendar.session_date(session['week'], session['dow'])


PLAN_SESSION_TYPES = ('run', 'easy', 'lift', 'race', 'rest')


def _valid_session_type(value):
    value = str(value or '').strip().lower()
    return value if value in PLAN_SESSION_TYPES else None


def _enrich_strength_plan(sessions, user_id, history=None):
    """Attach calculated prescriptions without mutating the saved plan text."""
    history = history if history is not None else _strength_progression_history(user_id)
    for session in sessions:
        session['strength_recommendations'] = []
        session['strength_recommendation_text'] = ''
        if session.get('type') != 'lift':
            continue
        try:
            session_day = _plan_session_date(session).isoformat()
            recommendations = build_strength_recommendations(
                session.get('detail', ''), history, before_date=session_day
            )
            if not recommendations:
                # Gympass utan igenkända övningar i detaljtexten (t.ex. ett löppass
                # som coachen gjort om till "Gympass · helkropp") får ändå vikter
                # utifrån användarens egen träningshistorik.
                recommendations = build_default_recommendations(
                    history, before_date=session_day, limit=6
                )
            session['strength_recommendations'] = recommendations
            session['strength_recommendation_text'] = recommendation_summary(recommendations)
        except (TypeError, ValueError) as exc:
            print(f"Strength progression skipped for plan session {session.get('id')}: {exc}")
    return sessions

@app.get('/api/strength/analysis')
def strength_analysis():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, raw FROM activities WHERE type = ANY(%s) AND user_id=%s",
                        (list(STRENGTH_TYPES), uid()))
            activity_rows = cur.fetchall()
            cur.execute('''
                SELECT id, session_id, exercise, sets, reps, weight, note, created_at
                FROM strength_exercises
                WHERE user_id=%s
                ORDER BY created_at ASC, id ASC
            ''', (uid(),))
            exercise_rows = cur.fetchall()

    activity_dates = {}
    for aid, raw in activity_rows:
        raw = raw or {}
        start = raw.get('startTimeLocal') or raw.get('date')
        if start:
            activity_dates[str(aid)] = str(start)[:10]

    entries = []
    sessions = set()
    weekly_volume = {}
    by_exercise = {}
    now_day = datetime.now(LOCAL_TZ).date()
    cutoff_28 = now_day - timedelta(days=28)

    for ex_id, session_id, exercise, sets, reps, weight, note, created_at in exercise_rows:
        name = (exercise or '').strip()
        if not name:
            continue
        day = _session_day(session_id, activity_dates, created_at)
        try:
            day_obj = datetime.fromisoformat(day[:10]).date()
        except Exception:
            day_obj = now_day
            day = day_obj.isoformat()

        set_count = int(sets or 1)
        rep_count = _first_rep_count(reps)
        kg = float(weight) if weight is not None else None
        volume = round(set_count * rep_count * kg, 1) if rep_count and kg else 0
        e1rm = round(kg * (1 + rep_count / 30), 1) if rep_count and kg else None
        key = name.lower()
        entry = {
            'id': ex_id,
            'sessionId': str(session_id),
            'date': day,
            'exercise': name,
            'sets': set_count,
            'reps': reps,
            'repCount': rep_count,
            'weight': kg,
            'volume': volume,
            'e1rm': e1rm,
            'note': note or '',
        }
        entries.append(entry)
        sessions.add((str(session_id), day))
        monday = (day_obj - timedelta(days=day_obj.weekday())).isoformat()
        weekly_volume[monday] = weekly_volume.get(monday, 0) + volume
        by_exercise.setdefault(key, {'name': name, 'entries': []})['entries'].append(entry)

    exercises = []
    prs = []
    for item in by_exercise.values():
        ex_entries = sorted(item['entries'], key=lambda e: (e['date'], e['id']))
        weighted = [e for e in ex_entries if e['weight']]
        e1rms = [e for e in ex_entries if e['e1rm']]
        latest = ex_entries[-1]
        best = max(e1rms, key=lambda e: e['e1rm']) if e1rms else None
        latest_e1rm = next((e for e in reversed(ex_entries) if e['e1rm']), None)
        previous_e1rm = next((e for e in reversed(ex_entries[:-1]) if e['e1rm']), None)
        delta = round(latest_e1rm['e1rm'] - previous_e1rm['e1rm'], 1) if latest_e1rm and previous_e1rm else None
        total_volume = round(sum(e['volume'] for e in ex_entries), 1)
        trend = 'flat'
        if delta is not None:
            trend = 'up' if delta > 0.2 else 'down' if delta < -0.2 else 'flat'
        if best and latest_e1rm and best['id'] == latest_e1rm['id']:
            prs.append({
                'exercise': item['name'],
                'date': best['date'],
                'e1rm': best['e1rm'],
                'weight': best['weight'],
                'reps': best['reps'],
            })
        exercises.append({
            'exercise': item['name'],
            'sessions': len({e['sessionId'] for e in ex_entries}),
            'sets': sum(e['sets'] for e in ex_entries),
            'totalVolume': total_volume,
            'lastDate': latest['date'],
            'lastWeight': latest['weight'],
            'lastReps': latest['reps'],
            'bestWeight': max((e['weight'] or 0) for e in weighted) if weighted else None,
            'bestE1rm': best['e1rm'] if best else None,
            'currentE1rm': latest_e1rm['e1rm'] if latest_e1rm else None,
            'deltaE1rm': delta,
            'trend': trend,
        })

    exercises.sort(key=lambda e: (e['lastDate'], e['totalVolume']), reverse=True)
    weeks = [{'weekStart': k, 'volume': round(v, 1)} for k, v in sorted(weekly_volume.items())[-8:]]
    recent_sessions = len({s for s in sessions if datetime.fromisoformat(s[1]).date() >= cutoff_28})
    total_volume = round(sum(e['volume'] for e in entries), 1)
    latest_date = max((e['date'] for e in entries), default=None)
    best_lifts = sorted([e for e in exercises if e['bestE1rm']], key=lambda e: e['bestE1rm'], reverse=True)[:5]
    improvements = sorted([e for e in exercises if e['deltaE1rm'] is not None], key=lambda e: e['deltaE1rm'], reverse=True)[:5]

    return jsonify({
        'summary': {
            'exerciseLogs': len(entries),
            'sessions': len(sessions),
            'recentSessions28d': recent_sessions,
            'uniqueExercises': len(exercises),
            'totalVolume': total_volume,
            'latestDate': latest_date,
        },
        'weeks': weeks,
        'exercises': exercises[:30],
        'bestLifts': best_lifts,
        'improvements': improvements,
        'recentPrs': sorted(prs, key=lambda p: p['date'], reverse=True)[:6],
    })

@app.post('/api/strength/<session_id>/exercises')
def add_exercise(session_id):
    data = request.get_json(force=True, silent=True) or {}
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('INSERT INTO strength_exercises (session_id,exercise,sets,reps,weight,note,created_at,user_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',
                        (session_id, data.get('exercise',''), data.get('sets'), data.get('reps',''),
                         data.get('weight'), data.get('note',''), time.time(), uid()))
            new_id = cur.fetchone()[0]
        conn.commit()
    return jsonify({'ok': True, 'id': new_id})

@app.delete('/api/strength/exercises/<int:ex_id>')
def delete_exercise(ex_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM strength_exercises WHERE id=%s AND user_id=%s', (ex_id, uid()))
        conn.commit()
    return jsonify({'ok': True})

# --- Styrkesidan: progress och loggning set för set ---
STRENGTH_SESSION_ID = re.compile(r'^(\d{4}-\d{2}-\d{2}|\d{1,20})$')


def _strength_rows(user_id):
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT id, session_id, exercise, sets, reps, weight, note, created_at, rir
                FROM strength_exercises WHERE user_id=%s ORDER BY created_at, id''', (user_id,))
            rows = [dict(r) for r in cur.fetchall()]
            cur.execute('SELECT id, raw FROM activities WHERE type = ANY(%s) AND user_id=%s',
                        (list(STRENGTH_TYPES), user_id))
            activities = [(r['id'], r['raw']) for r in cur.fetchall()]
    return rows, activities


@app.get('/api/strength/overview')
def strength_overview_view():
    days = request.args.get('days', 90, type=int)
    if days not in (30, 90, 180):
        days = 90
    try:
        try:
            link_manual_exercises_to_activities(uid())
        except Exception as exc:
            print('Strength-länkning fel:', exc)
        rows, activities = _strength_rows(uid())
        today = datetime.now(LOCAL_TZ).date()
        dates, titles, today_activity = {}, {}, None
        for aid, raw in activities:
            raw = raw or {}
            local = _activity_local_date(raw)
            if not local:
                continue
            dates[str(aid)] = local
            name = str(raw.get('activityName') or '').strip()
            if name and name.lower() not in ('strength', 'styrka', 'strength training'):
                titles[str(aid)] = name
            if local == today.isoformat() and (today_activity is None or int(aid) > int(today_activity['id'])):
                today_activity = {'id': str(aid), 'name': name or 'Styrka'}
        entries = strength_overview.normalize_rows(rows, dates, today)
        payload = strength_overview.overview(entries, today, days, titles)
        session_id = today_activity['id'] if today_activity else today.isoformat()
        payload['todaySession'] = {
            'sessionId': session_id,
            'activity': today_activity,
            'rows': [{'id': e['id'], 'exercise': e['exercise'], 'sets': e['sets'], 'reps': e['reps'],
                      'weight': e['weight'], 'note': e['note'], 'rir': e['rir']}
                     for e in entries if e['sessionId'] in (session_id, today.isoformat())],
        }
        return jsonify(payload)
    except Exception as exc:
        return _server_error(exc, 'strength.overview_failed', message='Styrkedatan kunde inte hämtas.')


def _strength_set_input(data, partial=False):
    """Validerar ett set från telefonen. Returnerar (fält, felmeddelande)."""
    fields = {}
    if not partial or 'exercise' in data:
        exercise = re.sub(r'\s+', ' ', str(data.get('exercise') or '')).strip()
        if not exercise or len(exercise) > 80:
            return None, 'Ange övningens namn (högst 80 tecken).'
        # Kända övningar sparas med katalogens namn, så att "Bench press" och
        # "Bänkpress" blir samma kurva.
        fields['exercise'] = strength_overview.display_name(exercise)
    if 'rir' in data:
        rir = data.get('rir')
        if rir in (None, ''):
            fields['rir'] = None
        else:
            try:
                rir = float(rir)
            except (TypeError, ValueError):
                return None, 'Reps kvar måste vara ett tal.'
            if not 0 <= rir <= 10:
                return None, 'Reps kvar måste vara 0–10.'
            fields['rir'] = rir
    if not partial or 'reps' in data:
        try:
            reps = int(data.get('reps'))
        except (TypeError, ValueError):
            return None, 'Ange antal reps.'
        if not 1 <= reps <= 200:
            return None, 'Reps måste vara mellan 1 och 200.'
        fields['reps'] = str(reps)
    if not partial or 'weight' in data:
        weight = data.get('weight')
        if weight in (None, ''):
            fields['weight'] = None
        else:
            try:
                weight = round(float(weight), 2)
            except (TypeError, ValueError):
                return None, 'Vikten måste vara ett tal.'
            if not 0 <= weight <= 1000:
                return None, 'Vikten måste vara mellan 0 och 1000 kg.'
            fields['weight'] = weight or None
    if partial and 'sets' in data:
        try:
            sets = int(data.get('sets'))
        except (TypeError, ValueError):
            return None, 'Antal set måste vara ett heltal.'
        if not 1 <= sets <= 50:
            return None, 'Antal set måste vara mellan 1 och 50.'
        fields['sets'] = sets
    return fields, None


@app.post('/api/strength/<session_id>/sets')
def strength_log_set(session_id):
    """Ett set i taget. Likadant set direkt efter förra slås ihop (sets + 1)."""
    if not STRENGTH_SESSION_ID.match(session_id):
        return _api_error('invalid_session', 'Okänt pass.', 400)
    fields, error = _strength_set_input(request.get_json(silent=True) or {})
    if error:
        return _api_error('invalid_set', error, 400)
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute('''SELECT id, exercise, sets, reps, weight, rir, created_at FROM strength_exercises
                    WHERE session_id=%s AND user_id=%s FOR UPDATE''', (session_id, uid()))
                target = strength_overview.merge_target(
                    [dict(r) for r in cur.fetchall()], fields['exercise'], fields['reps'], fields['weight'],
                    fields.get('rir'))
                if target:
                    cur.execute('''UPDATE strength_exercises SET sets=coalesce(sets, 1) + 1, created_at=%s
                        WHERE id=%s AND user_id=%s
                        RETURNING id, exercise, sets, reps, weight, note, rir''', (time.time(), target['id'], uid()))
                else:
                    cur.execute('''INSERT INTO strength_exercises
                        (session_id, exercise, sets, reps, weight, note, created_at, user_id, rir)
                        VALUES (%s, %s, 1, %s, %s, '', %s, %s, %s)
                        RETURNING id, exercise, sets, reps, weight, note, rir''',
                                (session_id, fields['exercise'], fields['reps'], fields['weight'],
                                 time.time(), uid(), fields.get('rir')))
                row = dict(cur.fetchone())
            conn.commit()
        return jsonify({'ok': True, 'row': row, 'merged': bool(target)})
    except Exception as exc:
        return _server_error(exc, 'strength.log_set_failed', message='Setet kunde inte sparas.')


@app.patch('/api/strength/exercises/<int:ex_id>')
def strength_update_row(ex_id):
    fields, error = _strength_set_input(request.get_json(silent=True) or {}, partial=True)
    if error:
        return _api_error('invalid_set', error, 400)
    if not fields:
        return _api_error('invalid_set', 'Inget att ändra.', 400)
    try:
        with db() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Kolumnnamnen kommer från _strength_set_input, aldrig från klienten.
                assignments = ', '.join(f'{name}=%s' for name in fields)
                cur.execute(f'''UPDATE strength_exercises SET {assignments}
                    WHERE id=%s AND user_id=%s RETURNING id, exercise, sets, reps, weight, note, rir''',
                            (*fields.values(), ex_id, uid()))
                row = cur.fetchone()
            conn.commit()
        if not row:
            return _api_error('not_found', 'Raden finns inte.', 404)
        return jsonify({'ok': True, 'row': dict(row)})
    except Exception as exc:
        return _server_error(exc, 'strength.update_failed', message='Ändringen kunde inte sparas.')


# --- Statiska filer ---
# Planen fylls aldrig på av sig själv: pass skapas bara när användaren planerar
# en vecka, bygger om schemat från målet eller ber coachen ändra planen.


# ─────────────────────────────────────────────
# PLAN API
# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
# MÅLTEMPON — härledda ur mätt tröskel, godkänns av användaren
# ─────────────────────────────────────────────

def _pace_context(user_id):
    """Tröskelankare, tempoband och målets rimlighet för en användare."""
    lt_pace = None
    executions = []
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT lactate_pace FROM metric_history
                    WHERE user_id=%s AND lactate_pace IS NOT NULL
                    ORDER BY date DESC LIMIT 1''', (user_id,))
                row = cur.fetchone()
                lt_pace = row[0] if row else None
                cur.execute('''SELECT execution FROM plan_sessions
                    WHERE user_id=%s AND execution IS NOT NULL
                    ORDER BY week DESC, dow DESC LIMIT 10''', (user_id,))
                executions = [r[0] for r in cur.fetchall() if r[0]]
    except Exception as e:
        print('Tempokontext kunde inte läsas:', e)

    anchor = pace_progression.derive_anchor(lt_pace_sec=lt_pace, executions=executions)

    goal_pace = None
    feasibility = None
    try:
        goal = get_user_goal(user_id)
        if goal:
            goal_pace = pace_progression.parse_goal_pace(
                goal.get('goal_title'), goal.get('secondary_goal'))
    except Exception as e:
        print('Målets tempo kunde inte tolkas:', e)

    vdot_info = _vdot_context(user_id, lt_pace, goal_pace)
    vdot = vdot_info.get('vdot') if vdot_info.get('available') else None

    if goal_pace and (anchor.get('ltPaceSec') or vdot):
        feasibility = pace_progression.goal_feasibility(
            goal_pace['paceSec'], anchor.get('ltPaceSec'), vdot=vdot)

    bands = {}
    if anchor.get('ltPaceSec') or vdot:
        for kind in ('interval', 'threshold', 'race', 'long', 'easy'):
            band = pace_progression.target_band(kind, anchor.get('ltPaceSec'), vdot)
            if band:
                bands[kind] = band

    return {'anchor': anchor, 'bands': bands, 'goalPace': goal_pace, 'goalFeasibility': feasibility,
            'vdot': vdot_info}


# VDOT (Daniels) är grunden för alla löptempon när det finns ett: användarens
# eget värde, annars Trainyzes prognos, ett färskt lopp eller Garmins tröskelfart.
# Läser bara sparad data — en prompt ska inte vänta på Garmin.
VDOT_KEY = 'vdot:v1'


def _manual_vdot(user_id):
    try:
        row = get_cache(VDOT_KEY, user_id)
    except Exception as exc:
        print('vdot manual:', exc)
        return None
    value = (row[0] or {}).get('vdot') if row and isinstance(row[0], dict) else None
    return value if isinstance(value, (int, float)) else None


def _parse_clock(text):
    try:
        parts = [int(p) for p in str(text).split(':')]
    except (TypeError, ValueError):
        return None
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return None


def _vdot_context(user_id, lt_pace=None, goal_pace=None):
    today = datetime.now(LOCAL_TZ).date()
    prediction = None
    races = []
    try:
        row = get_cache(RACE_PREDICTION_CACHE_KEY, user_id)
        stored = row[0] if row and isinstance(row[0], dict) else {}
        prediction = stored.get('payload') if isinstance(stored.get('payload'), dict) else None
        for check in (prediction or {}).get('checks') or []:
            seconds = _parse_clock(check.get('gapTime') or check.get('time'))
            if seconds and check.get('date'):
                races.append({'date': date.fromisoformat(check['date']), 'km': check.get('km'),
                              'seconds': seconds, 'name': check.get('name')})
    except Exception as exc:
        print('vdot prediction:', exc)
    lab = _latest_lab_test(user_id)
    lab_pace = {'paceSec': lab['lt2PaceSec'], 'date': lab['date']} if lab and lab.get('lt2PaceSec') else None
    info = vdot_model.current(prediction, races, lt_pace_sec=lt_pace,
                              manual=_manual_vdot(user_id), today=today, lab=lab_pace)
    # Målet: race predictorns måltid går först, annars målets text ("Halvmara 1:22").
    goal = None
    target = _race_target(user_id)
    if target and target.get('distance') in race_predictor.KM and target.get('seconds'):
        goal = {'label': f"{race_predictor.LABELS[target['distance']]} "
                         f"{race_predictor._fmt(target['seconds'])}",
                'vdot': vdot_model.goal_vdot(race_predictor.KM[target['distance']], target['seconds'])}
    elif goal_pace and goal_pace.get('timeSec'):
        goal = {'label': f"{goal_pace['distanceKm']:g} km {race_predictor._fmt(goal_pace['timeSec'])}",
                'vdot': vdot_model.goal_vdot(goal_pace['distanceKm'], goal_pace['timeSec'])}
    if goal and goal.get('vdot'):
        info['goal'] = goal
        goal['paces'] = vdot_model.paces(goal['vdot'])
    if info.get('paces'):
        # Egna tempozoner (Mål och profil → Fartzoner) går före VDOT-tempona,
        # så att planen, passen och fysiologin bygger på dem.
        info['paces'], info['pacesSource'] = runner_profile.apply_pace_zones(
            info['paces'], _training_profile(user_id))
    return info


def _vdot_prompt_block(user_id):
    """VDOT-zonerna för planerande prompter; tomt när inget VDOT finns."""
    try:
        info = _pace_context(user_id).get('vdot') or {}
        return vdot_model.describe(info, info.get('goal'))
    except Exception as exc:
        print('vdot prompt block:', exc)
        return ''


# ─────────────────────────────────────────────
# VECKORAPPORT (weekly_report.py)
# ─────────────────────────────────────────────
WEEKLY_REPORT_SENT_KEY = 'weekly_report_sent'


def _weekly_report(user_id, week):
    monday = plan_calendar.plan_monday(week)
    sunday = monday + timedelta(days=6)
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, type, distance, name, raw FROM activities
                WHERE user_id=%s AND date >= %s AND date < %s ORDER BY date''',
                        (user_id, monday.isoformat(), (sunday + timedelta(days=1)).isoformat()))
            activities = [dict(r) for r in cur.fetchall()]
            cur.execute('''SELECT dow, type, km, title, status, execution FROM plan_sessions
                WHERE user_id=%s AND week=%s ORDER BY dow''', (user_id, week))
            sessions = [dict(r) for r in cur.fetchall()]
    strength_days = {e['date'] for e in _strength_progression_history(user_id)
                     if monday.isoformat() <= (e.get('date') or '') <= sunday.isoformat()}
    frame = next_frame = None
    try:
        weeks, _ = _season_weeks(user_id)
        frame = next((w for w in weeks or [] if w['week'] == week), None)
        next_frame = next((w for w in weeks or [] if w['week'] == week + 1), None)
    except Exception as exc:
        print('weekly report season:', exc)
    report = weekly_report.build(frame, next_frame, activities, sessions,
                                 _niggle_status(user_id), strength_days)
    report.update({'week': week, 'isoWeek': plan_calendar.iso_week_label(week),
                   'from': monday.isoformat(), 'to': sunday.isoformat(),
                   'phase': frame['phaseLabel'] if frame else None})
    return report


@app.get('/api/weekly-report')
def weekly_report_view():
    """Veckan som gick: på söndagar den pågående, annars förra veckan."""
    today = datetime.now(LOCAL_TZ).date()
    week = request.args.get('week', type=int)
    if not week:
        week = plan_calendar.plan_week(today) - (0 if today.weekday() == 6 else 1)
    try:
        return jsonify(_weekly_report(uid(), week))
    except Exception as exc:
        return _server_error(exc, 'weekly_report.failed', message='Veckorapporten kunde inte räknas.')


def weekly_report_job():
    """Söndag kväll: veckorapporten som push till alla som har notiser på."""
    today = datetime.now(LOCAL_TZ).date()
    week = plan_calendar.plan_week(today)
    for username, rec in list(USERS.items()):
        user_id = rec['id']
        try:
            sent = get_cache(WEEKLY_REPORT_SENT_KEY, user_id)
            if sent and (sent[0] or {}).get('week') == week:
                continue
            report = _weekly_report(user_id, week)
            delivered = send_push(user_id, report['push']['title'], report['push']['body'],
                                  url='/#upcoming', tag='weekly-report')
            # Markeras även när ingen enhet tog emot: rapporten finns på sidan,
            # och en omstart ska inte skicka samma rapport två gånger.
            set_cache(WEEKLY_REPORT_SENT_KEY, {'week': week, 'delivered': delivered}, user_id)
            logger.info('Weekly report sent', extra={'event': 'weekly_report.sent',
                                                     'user_id': user_id, 'devices': delivered})
        except Exception:
            logger.exception('Weekly report failed', extra={'event': 'weekly_report.failed',
                                                           'user_id': user_id})


# ─────────────────────────────────────────────
# KÄNNINGAR (niggles.py) OCH STYRKEPROGRAM (strength_program.py)
# ─────────────────────────────────────────────
NIGGLES_KEY = 'niggles:v1'


def _niggle_entries(user_id):
    try:
        row = get_cache(NIGGLES_KEY, user_id)
    except Exception as exc:
        print('niggles:', exc)
        return []
    entries = (row[0] or {}).get('entries') if row and isinstance(row[0], dict) else None
    return entries if isinstance(entries, list) else []


def _niggle_status(user_id):
    return niggles.status(_niggle_entries(user_id), datetime.now(LOCAL_TZ).date())


def _niggles_prompt_block(user_id):
    try:
        return niggles.describe(_niggle_status(user_id))
    except Exception as exc:
        print('niggles prompt block:', exc)
        return ''


def _niggles_payload(user_id):
    rows = _niggle_status(user_id)
    return {'niggles': rows, 'active': [r for r in rows if r['active']],
            'areas': [{'key': k, 'label': v} for k, v in niggles.AREAS.items()]}


@app.get('/api/niggles')
def niggles_view():
    try:
        return jsonify(_niggles_payload(uid()))
    except Exception as exc:
        return _server_error(exc, 'niggles.failed', message='Känningarna kunde inte läsas.')


@app.post('/api/niggles')
def niggles_log():
    """En avläsning: område, sida och 0–10. 0 betyder att det är borta."""
    try:
        entry = niggles.normalize(request.get_json(silent=True) or {}, datetime.now(LOCAL_TZ).date())
    except ValueError as exc:
        return _api_error('invalid_niggle', str(exc), 400)
    try:
        entries = niggles.add(_niggle_entries(uid()), entry, time.time())
        set_cache(NIGGLES_KEY, {'entries': entries}, uid())
        return jsonify(_niggles_payload(uid()))
    except Exception as exc:
        return _server_error(exc, 'niggles.save_failed', message='Känningen kunde inte sparas.')


def _strength_program_for_week(user_id, week=None):
    """Veckans styrkeprogram: belastningen följer säsongens fas, vikterna loggen."""
    today = datetime.now(LOCAL_TZ).date()
    week = week or plan_calendar.plan_week(today)
    load, phase_label = 'heavy', None
    try:
        weeks, _ = _season_weeks(user_id)
        frame = next((w for w in weeks or [] if w['week'] == week), None)
        if frame:
            load = frame['strength']['load']
            phase_label = frame['phaseLabel'] + (' · avlastning' if frame['recovery'] else '')
    except Exception as exc:
        print('strength program season:', exc)
    areas = niggles.active_areas(_niggle_status(user_id))
    prog = strength_program.program(load, _strength_progression_history(user_id), today, areas)
    prog['phase'] = phase_label
    prog['week'] = week
    prog['isoWeek'] = plan_calendar.iso_week_label(week)
    prog['niggleAreas'] = [niggles.AREAS[a] for a in areas]
    return prog


def _strength_program_prompt_block(user_id):
    try:
        return strength_program.describe(_strength_program_for_week(user_id))
    except Exception as exc:
        print('strength program prompt block:', exc)
        return ''


@app.get('/api/strength/program')
def strength_program_view():
    try:
        return jsonify(_strength_program_for_week(uid()))
    except Exception as exc:
        return _server_error(exc, 'strength.program_failed', message='Styrkeprogrammet kunde inte räknas.')


# ─────────────────────────────────────────────
# LABBTEST (lab_tests.py)
# ─────────────────────────────────────────────
# Ett labbtest mäter det klockan bara uppskattar: tröskelpulsen (LT2) ersätter
# Garmins i prognosen och tröskelfarten blir en VDOT-källa före Garmins.
LAB_TESTS_KEY = 'lab-tests:v1'


def _lab_tests(user_id):
    try:
        row = get_cache(LAB_TESTS_KEY, user_id)
    except Exception as exc:
        print('lab tests:', exc)
        return []
    tests = (row[0] or {}).get('tests') if row and isinstance(row[0], dict) else None
    return tests if isinstance(tests, list) else []


def _latest_lab_test(user_id):
    tests = _lab_tests(user_id)
    return tests[0] if tests else None


def _lab_prompt_block(user_id):
    try:
        return lab_tests.describe(_latest_lab_test(user_id))
    except Exception as exc:
        print('lab prompt block:', exc)
        return ''


def _lab_payload(user_id):
    tests = _lab_tests(user_id)
    latest = tests[0] if tests else None
    garmin_lthr = None
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT lactate_hr, lactate_pace, vo2max FROM metric_history
                    WHERE user_id=%s AND lactate_hr IS NOT NULL ORDER BY date DESC LIMIT 1''', (user_id,))
                row = cur.fetchone()
                if row:
                    garmin_lthr = {'hr': row[0], 'paceSec': row[1], 'vo2max': row[2]}
    except Exception as exc:
        print('lab garmin compare:', exc)
    view = []
    for t in tests:
        item = dict(t)
        item['lt1Pace'] = lab_tests.fmt_pace(t.get('lt1PaceSec'))
        item['lt2Pace'] = lab_tests.fmt_pace(t.get('lt2PaceSec'))
        item['zones'] = lab_tests.hr_zones(t)
        item['vdotFromPace'] = vdot_model.from_threshold_pace(t.get('lt2PaceSec'))
        view.append(item)
    vdot_info = _pace_context(user_id).get('vdot') or {}
    return {'tests': view, 'latest': view[0] if view else None,
            'garmin': garmin_lthr, 'thresholdHr': _threshold_hr(user_id),
            'thresholdHrSource': _manual_lthr_source(user_id) if _threshold_hr(user_id) else 'garmin',
            'vdot': vdot_info.get('vdot'), 'vdotSource': vdot_info.get('sourceLabel'),
            'latestIsActive': bool(latest)}


@app.get('/api/lab-tests')
def lab_tests_view():
    try:
        return jsonify(_lab_payload(uid()))
    except Exception as exc:
        return _server_error(exc, 'lab_tests.failed', message='Labbtesten kunde inte läsas.')


@app.post('/api/lab-tests')
def lab_tests_save():
    data = request.get_json(silent=True) or {}
    try:
        test = lab_tests.normalize(data, today=datetime.now(LOCAL_TZ).date())
    except ValueError as exc:
        return _api_error('invalid_lab_test', str(exc), 400)
    user_id = uid()
    try:
        tests = lab_tests.add(_lab_tests(user_id), test)
        set_cache(LAB_TESTS_KEY, {'tests': tests}, user_id)
        if tests[0]['date'] == test['date'] and test.get('lt2Hr'):
            set_cache(THRESHOLD_HR_KEY, {'hr': test['lt2Hr'], 'source': 'lab',
                                         'date': test['date']}, user_id)
        # Prognosen läses vid tröskelpulsen, så den räknas om direkt.
        try:
            _store_race_prediction(user_id, uname())
        except Exception:
            logger.exception('Race prediction after lab test failed',
                             extra={'event': 'lab_tests.prediction_failed'})
        return jsonify(_lab_payload(user_id))
    except Exception as exc:
        return _server_error(exc, 'lab_tests.save_failed', message='Labbtestet kunde inte sparas.')


@app.delete('/api/lab-tests/<test_date>')
def lab_tests_delete(test_date):
    user_id = uid()
    try:
        tests = [t for t in _lab_tests(user_id) if t.get('date') != test_date]
        set_cache(LAB_TESTS_KEY, {'tests': tests}, user_id)
        entry = _threshold_hr_entry(user_id)
        if entry.get('source') == 'lab':
            latest = tests[0] if tests else None
            set_cache(THRESHOLD_HR_KEY, {'hr': latest['lt2Hr'], 'source': 'lab', 'date': latest['date']}
                      if latest and latest.get('lt2Hr') else {'hr': None}, user_id)
        try:
            _store_race_prediction(user_id, uname())
        except Exception:
            logger.exception('Race prediction after lab delete failed',
                             extra={'event': 'lab_tests.prediction_failed'})
        return jsonify(_lab_payload(user_id))
    except Exception as exc:
        return _server_error(exc, 'lab_tests.delete_failed', message='Labbtestet kunde inte tas bort.')


# ─────────────────────────────────────────────
# SÄSONGSPLAN (season_plan.py)
# ─────────────────────────────────────────────
# Ramen för varje vecka fram till målloppet. Utgångsvolymen fryses när
# säsongen skapas (annars flyttar varje missat pass målen) och byggs bara om
# när loppet ändras eller användaren ber om det. Tempona läses från dagens
# VDOT varje gång, så nyckelpassen följer formen.
SEASON_KEY = 'season-plan:v1'
SEASON_RUN_TYPES = ('running', 'track_running', 'treadmill_running', 'trail_running')


def _running_km_by_week(user_id, since_day):
    """Löpkilometer och längsta pass per planvecka sedan `since_day`."""
    km, longest = {}, {}
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT date, distance FROM activities
                WHERE user_id=%s AND date >= %s AND type = ANY(%s)''',
                        (user_id, since_day.isoformat(), list(SEASON_RUN_TYPES)))
            for raw_date, distance in cur.fetchall():
                try:
                    day = datetime.fromisoformat(str(raw_date)[:10]).date()
                except ValueError:
                    continue
                w = plan_calendar.plan_week(day)
                dist = (distance or 0) / 1000
                km[w] = km.get(w, 0) + dist
                longest[w] = max(longest.get(w, 0), dist)
    return km, longest


def _planned_km_by_week(user_id, first_week):
    out = {}
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT week, COALESCE(SUM(km), 0) FROM plan_sessions
                WHERE user_id=%s AND week >= %s AND type IN ('run','easy','race')
                  AND status IN ('planned','completed','rescheduled')
                GROUP BY week""", (user_id, first_week))
            for week, total in cur.fetchall():
                out[int(week)] = float(total or 0)
    return out


def _season_target(user_id):
    target = _race_target(user_id) or {}
    distance = target.get('distance')
    try:
        race_day = date.fromisoformat(str(target.get('deadline') or '')[:10])
    except ValueError:
        race_day = None
    if distance not in season_plan.RACE_KM or not race_day:
        return None
    return {'distance': distance, 'raceDate': race_day, 'seconds': target.get('seconds')}


def _season_base(user_id, today):
    """Utgångsläget: snittvolym de fyra senaste hela veckorna, längsta pass på sex."""
    current = plan_calendar.plan_week(today)
    km, longest = _running_km_by_week(user_id, plan_calendar.plan_monday(current - 6))
    weeks = [km.get(w, 0) for w in range(current - 4, current)]
    base_km = round(sum(weeks) / 4, 1) if any(weeks) else 30.0
    base_long = round(max(longest.get(w, 0) for w in range(current - 6, current)), 1)
    return base_km, base_long


def _season_params(user_id, rebuild=False, peak_km=None):
    target = _season_target(user_id)
    if not target:
        return None, None
    today = datetime.now(LOCAL_TZ).date()
    row = get_cache(SEASON_KEY, user_id)
    stored = row[0] if row and isinstance(row[0], dict) else None
    same_race = bool(stored and stored.get('raceDate') == target['raceDate'].isoformat()
                     and stored.get('distance') == target['distance'])
    if rebuild or not same_race:
        base_km, base_long = _season_base(user_id, today)
        stored = {'raceDate': target['raceDate'].isoformat(), 'distance': target['distance'],
                  'baseKm': base_km, 'baseLongKm': base_long,
                  'startWeek': plan_calendar.plan_week(today), 'createdAt': time.time(),
                  'peakKm': peak_km if rebuild else None}
        set_cache(SEASON_KEY, stored, user_id)
    return stored, target


def _season_weeks(user_id, rebuild=False, peak_km=None):
    params, target = _season_params(user_id, rebuild=rebuild, peak_km=peak_km)
    if not params:
        return None, None
    info = _pace_context(user_id).get('vdot') or {}
    zones = info.get('paces') if info.get('available') else None
    goal_zones = (info.get('goal') or {}).get('paces')
    name = (_plan_setup(user_id) or {}).get('raceName') or None
    try:
        goal = None if name else get_user_goal(user_id)
        if goal and goal.get('goal_title'):
            # "Málaga halvmaraton 7 mars 2027 under 1:22:00" → "Málaga halvmaraton"
            name = re.split(r'\s+(?:under|på|\d)', goal['goal_title'], maxsplit=1)[0].strip()[:40] or None
    except Exception as exc:
        print('season goal:', exc)
    weeks = season_plan.build(target['raceDate'], params['distance'], params['baseKm'],
                              params['baseLongKm'], int(params['startWeek']),
                              zones=zones, goal_zones=goal_zones,
                              goal_seconds=target.get('seconds'), race_name=name,
                              peak_override=params.get('peakKm'))
    current = plan_calendar.plan_week(datetime.now(LOCAL_TZ).date())
    if weeks and any(w['recovery'] and current <= w['week'] <= current + 1 for w in weeks):
        actual, _ = _running_km_by_week(user_id, plan_calendar.plan_monday(current - 3))
        season_plan.fit_recovery(weeks, actual, current)
    if weeks:
        # Belastningen just nu justerar innevarande och nästa vecka.
        try:
            status = _training_status(user_id, datetime.now(LOCAL_TZ).date())
            actual, _ = _running_km_by_week(user_id, plan_calendar.plan_monday(current - 3))
            season_plan.fit_load(weeks, status, actual, current)
        except Exception as exc:
            print('season load fit:', exc)
    return weeks, {'params': params, 'target': target, 'vdot': info.get('vdot'), 'raceName': name}


def _season_prompt_block(user_id, from_week=None, horizon=3):
    try:
        weeks, _ = _season_weeks(user_id)
    except Exception as exc:
        print('season prompt block:', exc)
        return ''
    if not weeks:
        return ''
    current = plan_calendar.plan_week(datetime.now(LOCAL_TZ).date())
    return season_plan.describe(weeks, from_week or current, horizon=horizon, today_week=current)


def _season_payload(user_id, rebuild=False, peak_km=None):
    weeks, meta = _season_weeks(user_id, rebuild=rebuild, peak_km=peak_km)
    if not weeks:
        return {'available': False,
                'reason': 'Sätt ett mållopp med datum (Översikt → Ändra mål) så byggs säsongsplanen.'}
    today = datetime.now(LOCAL_TZ).date()
    current = plan_calendar.plan_week(today)
    first = weeks[0]['week']
    actual, longest = _running_km_by_week(user_id, plan_calendar.plan_monday(first))
    planned = _planned_km_by_week(user_id, first)
    for w in weeks:
        w['actualKm'] = round(actual.get(w['week'], 0), 1)
        w['actualLongKm'] = round(longest.get(w['week'], 0), 1)
        w['plannedKm'] = round(planned.get(w['week'], 0), 1)
        w['current'] = w['week'] == current
        w['past'] = w['week'] < current
        w['status'] = season_plan.week_status(w['targetKm'], w['actualKm'], w['plannedKm'],
                                              w['past'], w['current'])
    params, target = meta['params'], meta['target']
    return {
        'available': True,
        'race': {'date': target['raceDate'].isoformat(), 'distance': params['distance'],
                 'label': meta['raceName'] or season_plan.RACE_LABELS[params['distance']],
                 'goalSeconds': target.get('seconds'),
                 'weeksLeft': weeks[-1]['week'] - current},
        'baseKm': params['baseKm'], 'baseLongKm': params['baseLongKm'],
        'peakKm': max(w['targetKm'] for w in weeks),
        'peakOverride': params.get('peakKm'),
        'vdot': meta['vdot'],
        'currentWeek': current,
        'weeks': weeks,
    }


@app.get('/api/season-plan')
def season_plan_view():
    try:
        return jsonify(_season_payload(uid()))
    except Exception as exc:
        return _server_error(exc, 'season_plan.failed', message='Säsongsplanen kunde inte räknas.')


@app.post('/api/season-plan/rebuild')
def season_plan_rebuild():
    """Räkna om utgångsvolymen från de fyra senaste veckorna, t.ex. efter en skada.
    Valfritt `peakKm`: egen toppvolym per vecka (tomt = räknas fram)."""
    data = request.get_json(silent=True) or {}
    peak = data.get('peakKm')
    if peak in (None, ''):
        peak = None
    else:
        try:
            peak = float(str(peak).replace(',', '.'))
        except (TypeError, ValueError):
            peak = -1
        if not 10 <= peak <= 250:
            return _api_error('invalid_peak', 'Toppvolymen måste vara 10–250 km per vecka.', 400)
    try:
        return jsonify(_season_payload(uid(), rebuild=True, peak_km=peak))
    except Exception as exc:
        return _server_error(exc, 'season_plan.rebuild_failed', message='Säsongsplanen kunde inte byggas om.')


# Regelbaserad planmotor och fysiologi. Alla underlag är lokalt sparade;
# inga LLM-anrop eller hämtningar från Garmin/Strava görs här.
_TRAINING_VDOT_REASON = 'VDOT behövs för att räkna träningstempon (Profil → Din fysiologi).'
_TRAINING_SEASON_REASON = 'Sätt ett mållopp med datum (Översikt → Ändra mål) så byggs säsongsplanen.'


def _training_activities(user_id, since, today):
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, type, raw FROM activities
                WHERE user_id=%s AND date >= %s AND date < %s ORDER BY date''',
                        (user_id, since.isoformat(), (today + timedelta(days=1)).isoformat()))
            return [dict(row) for row in cur.fetchall()]


def _training_lthr(user_id, today):
    value = _threshold_hr(user_id)
    if value:
        return {'value': value, 'source': _manual_lthr_source(user_id)}
    value = _latest_lactate_hr(user_id)
    if value:
        return {'value': value, 'source': 'garmin'}
    estimate = race_predictor.estimate_lthr(
        _training_activities(user_id, today - timedelta(days=180), today), today)
    return {'value': estimate['lthr'] if estimate else None,
            'source': 'estimated' if estimate else None}


def _training_hr(user_id, today):
    """Pulsen planmotorn använder: egna pulszoner om de finns, annars tröskelpulsen."""
    custom = runner_profile.hr_map(_training_profile(user_id))
    lthr = _training_lthr(user_id, today)
    return (custom or lthr['value']), lthr, ('manual' if custom else lthr['source'])


def _training_profile(user_id):
    row = get_cache(runner_profile.CACHE_KEY, user_id)
    try:
        return runner_profile.normalize(row[0] if row and isinstance(row[0], dict) else {})
    except ValueError:
        # En gammal eller trasig sparad profil får inte stoppa planen.
        return runner_profile.normalize({})


def _training_options(data, maximum=4, default=4):
    if not isinstance(data, dict) and not hasattr(data, 'get'):
        raise ValueError('Ange ett JSON-objekt med weeks och from.')
    value = data.get('weeks', default)
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]+', str(value)):
        raise ValueError(f'weeks måste vara ett heltal mellan 1 och {maximum}.')
    count = int(value)
    if not 1 <= count <= maximum:
        raise ValueError(f'weeks måste vara ett heltal mellan 1 och {maximum}.')
    start = data.get('from', 'next')
    if start not in ('next', 'current'):
        raise ValueError('from måste vara next eller current.')
    return count, start


def _plan_setup(user_id):
    """Löparens val från planbyggaren (plan_builder), eller None."""
    try:
        row = get_cache(plan_builder.CACHE_KEY, user_id)
    except Exception as exc:
        print('plan setup:', exc)
        return None
    value = row[0] if row and isinstance(row[0], dict) else None
    return value if value and value.get('days') else None


def _plan_style(user_id):
    """Det upplägg löparen valt (plan_styles), eller None = efter löparprofilen."""
    row = get_cache(plan_styles.CACHE_KEY, user_id)
    key = (row[0] or {}).get('style') if row and isinstance(row[0], dict) else None
    return key if plan_styles.valid(key) else None


def _recent_quality_rows(user_id, today, since=None):
    """Planerade pass med sin bedömning (pace_adapt): sedan `since`, annars de senaste veckorna."""
    current = plan_calendar.plan_week(today)
    first = plan_calendar.plan_week(since) if since else current - 3
    rows = []
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT week, dow, title, status, execution FROM plan_sessions
                WHERE user_id=%s AND week BETWEEN %s AND %s AND execution IS NOT NULL
                  AND status IN ('completed', 'missed')''', (user_id, first, current))
            for week, dow, title, status, execution in cur.fetchall():
                day = plan_calendar.plan_monday(int(week)) + timedelta(days=int(dow))
                rows.append({'date': day, 'title': title, 'status': status,
                             'execution': execution if isinstance(execution, dict) else None})
    return rows


def _plan_start_day(user_id):
    """Dagen planbyggarens plan byggdes, eller None (progressionen räknas därifrån)."""
    row = get_cache(plan_builder.CACHE_KEY, user_id)
    created = (row[0] or {}).get('createdAt') if row and isinstance(row[0], dict) else None
    if not created:
        return None
    return datetime.fromtimestamp(float(created), LOCAL_TZ).date()


def _adapted_zones(user_id, info, today):
    """Tempona och volymen för kommande kvalitetspass: dagens VDOT plus
    progressionen pass för pass sedan planen byggdes (pace_adapt)."""
    zones = info.get('paces')
    base = info.get('vdot')
    if not zones or not base:
        return zones, None
    since = _plan_start_day(user_id)
    try:
        rows = _recent_quality_rows(user_id, today, since)
    except Exception as exc:
        print('pace adapt rows:', exc)
        rows = []
    adapted = pace_adapt.adapt(base, rows, today, (info.get('goal') or {}).get('vdot'), since=since)
    if adapted and adapted['step']:
        # Egna tempozoner går fortfarande före, precis som i _vdot_context.
        zones, _ = runner_profile.apply_pace_zones(vdot_model.paces(adapted['vdot']),
                                                    _training_profile(user_id))
    return zones, adapted


def _skeleton_session(s):
    """Ett pass i en kommande vecka: dag, typ och längd, inga tempon."""
    return {key: s.get(key) for key in ('dow', 'day', 'date', 'kind', 'type', 'title', 'km', 'zone', 'slot')}


def _training_preview(user_id, count, start, today, style=None, skeleton=False):
    frames, meta = _season_weeks(user_id)
    if not frames:
        return {'available': False, 'reason': _TRAINING_SEASON_REASON}
    style = style if plan_styles.valid(style) else _plan_style(user_id)
    athlete = _training_profile(user_id)
    setup = _plan_setup(user_id)
    profile = plan_builder.profile_for(setup, athlete) if setup else plan_styles.profile_for(style, athlete)
    info = _pace_context(user_id).get('vdot') or {}
    zones, adapted = _adapted_zones(user_id, info, today)
    if not zones:
        return {'available': False, 'reason': _TRAINING_VDOT_REASON}
    hr, lthr, _ = _training_hr(user_id, today)
    target = meta['target']
    distance, race_day = target['distance'], target['raceDate']
    label = meta.get('raceName') or season_plan.RACE_LABELS[distance]
    current = plan_calendar.plan_week(today)
    first = current + (start == 'next')
    phase_counts, phase_indices, selected = {}, {}, []
    for frame in frames:
        phase = frame['phase']
        phase_counts[phase] = phase_counts.get(phase, 0) + 1
    for frame in sorted(frames, key=lambda frame: frame['week']):
        phase, week = frame['phase'], frame['week']
        index = phase_indices.get(phase, 0)
        phase_indices[phase] = index + 1
        if not first <= week < first + count:
            continue
        frame = {**frame, 'indexInPhase': index}
        from_dow = today.weekday() if week == current else 0
        goal_zones = (info.get('goal') or {}).get('paces') if phase in ('sharpen', 'taper', 'race') else None
        options = (plan_builder.engine_options(setup, frame) if setup
                   else plan_styles.engine_options(style, frame))
        if frame.get('qualityCap') is not None:
            options['quality'] = min(options.get('quality') or frame['qualityCap'], frame['qualityCap'])
        built = training_engine.build_week(frame, zones, profile, distance, hr,
                                            goal_zones, from_dow, race_day.weekday(), label,
                                            overload=(adapted or {}).get('volume') or 0, **options)
        monday = plan_calendar.plan_monday(week)
        sessions = [{**s, 'date': (monday + timedelta(days=s['dow'])).isoformat()}
                    for s in built['sessions']]
        if skeleton and week != current:
            sessions = [_skeleton_session(s) for s in sessions]
        selected.append({
            'week': week, 'isoWeek': plan_calendar.iso_week_label(week), 'monday': monday.isoformat(),
            'phase': phase, 'phaseLabel': frame['phaseLabel'], 'aim': frame['aim'],
            'indexInPhase': index, 'phaseWeeks': phase_counts[phase], 'phaseWeekNumber': index + 1,
            'recovery': frame.get('recovery', False), 'targetKm': frame['targetKm'],
            'longRunKm': frame['longRunKm'], 'sessions': sessions,
            'loadNote': frame.get('loadNote'), 'loadAdjust': frame.get('loadAdjust'),
            'summary': built['summary'], 'checks': built['checks'],
            'existing': {'planned': 0, 'kept': 0},
        })
    if not selected:
        return {'available': False, 'reason': 'Säsongsplanen har inga veckor i det valda intervallet.'}
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT week, status, COUNT(*) FROM plan_sessions
                WHERE user_id=%s AND week = ANY(%s) GROUP BY week, status''',
                        (user_id, [w['week'] for w in selected]))
            counts = cur.fetchall()
    by_week = {w['week']: w for w in selected}
    for week, status, total in counts:
        if status == 'planned':
            by_week[week]['existing']['planned'] += total
        elif status in ('completed', 'missed', 'skipped'):
            by_week[week]['existing']['kept'] += total
    return {
        'available': True,
        'race': {'date': race_day.isoformat(), 'distance': distance, 'label': label,
                 'daysLeft': (race_day - today).days, 'goalSeconds': target.get('seconds')},
        'vdot': adapted['vdot'] if adapted else info.get('vdot'), 'lthr': lthr,
        'adapt': adapted,
        'style': plan_styles.catalogue(style, athlete['experience']),
        'profile': {'experience': profile['experience'], 'days': profile['preferredDays'],
                    'longRunDay': profile['longRunDay'], 'sessionsPerWeek': profile['sessionsPerWeek']},
        'from': start, 'skeleton': skeleton, 'weeks': selected, 'setup': setup,
    }


def _style_option(data):
    value = data.get('style') or None
    if value is not None and not plan_styles.valid(value):
        raise ValueError('style måste vara ett av: ' + ', '.join(plan_styles.ORDER) + '.')
    return value


@app.get('/api/training-plan/preview')
def training_plan_preview():
    try:
        count, start = _training_options(request.args)
        style = _style_option(request.args)
    except ValueError as exc:
        return _api_error('invalid_training_options', str(exc), 400)
    try:
        return jsonify(_training_preview(uid(), count, start, datetime.now(LOCAL_TZ).date(), style))
    except Exception as exc:
        return _server_error(exc, 'training_plan.preview_failed', message='Planen kunde inte räknas.')


@app.get('/api/training-plan/skeleton')
def training_plan_skeleton():
    """Varje vecka fram till loppet: fas, km och passen, men tempon bara för
    veckan man är i. De kommande veckornas tempon sätts när de börjar, utifrån
    formen då och hur passen innan gick (pace_adapt)."""
    try:
        style = _style_option(request.args)
    except ValueError as exc:
        return _api_error('invalid_training_options', str(exc), 400)
    try:
        return jsonify(_training_preview(uid(), 120, 'current', datetime.now(LOCAL_TZ).date(),
                                         style, skeleton=True))
    except Exception as exc:
        return _server_error(exc, 'training_plan.skeleton_failed', message='Planen kunde inte räknas.')


@app.put('/api/plan-style')
def plan_style_save():
    data = request.get_json(silent=True) or {}
    try:
        style = _style_option(data)
    except ValueError as exc:
        return _api_error('invalid_plan_style', str(exc), 400)
    try:
        set_cache(plan_styles.CACHE_KEY, {'style': style}, uid())
        return jsonify(plan_styles.catalogue(style, _training_profile(uid())['experience']))
    except Exception as exc:
        return _server_error(exc, 'plan_style.save_failed', message='Upplägget kunde inte sparas.')


def _write_training_weeks(user_id, preview, today, clear_future=False):
    """Skriv planmotorns veckor i plan_sessions. Genomförda pass ligger kvar.

    `clear_future` tar först bort alla planerade pass från i dag och framåt
    (planbyggaren ersätter hela planen, inte bara veckorna den skriver)."""
    current = plan_calendar.plan_week(today)
    applied = removed = 0
    # One transaction for all weeks: a failed insert rolls back every deletion.
    with db() as conn:
        with conn.cursor() as cur:
            if clear_future:
                removed += _delete_future_plan(cur, user_id, today)
            for week in preview['weeks']:
                number = week['week']
                start_day = today.weekday() if number == current else 0
                cur.execute('''SELECT dow, type FROM plan_sessions
                    WHERE user_id=%s AND week=%s AND status='completed' ''', (user_id, number))
                completed = set(cur.fetchall())
                cur.execute('''DELETE FROM plan_sessions
                    WHERE user_id=%s AND week=%s AND status='planned' AND dow >= %s''',
                            (user_id, number, start_day))
                removed += cur.rowcount
                for s in week['sessions']:
                    if s['dow'] < start_day or (s['dow'], s['type']) in completed:
                        continue
                    cur.execute('''INSERT INTO plan_sessions
                        (user_id, week, dow, type, km, title, detail, status, ai_note, modified_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,'planned',%s,%s)''',
                                (user_id, number, s['dow'], s['type'], s['km'], s['title'],
                                 s['detail'] + ' · Syfte: ' + s['purpose'],
                                 'Trainyze planmotor', time.time()))
                    applied += 1
    return applied, removed


def _progress_upcoming(user_id, today):
    """Progressiv överbelastning: efter ett bedömt kvalitetspass skrivs de
    kommande kvalitetspassen från planmotorn om med nytt tempo och ny volym
    (pace_adapt). Bara titel, beskrivning och km ändras; ett pass som löparen
    flyttat ligger kvar på sin dag. Pass i samma vecka paras ihop per sort i
    dagsordning. Returnerar antalet pass som ändrades."""
    current = plan_calendar.plan_week(today)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT id, week, dow, title, detail, km FROM plan_sessions
                WHERE user_id=%s AND status='planned' AND ai_note='Trainyze planmotor'
                  AND (week > %s OR (week = %s AND dow >= %s))
                ORDER BY week, dow, id''', (user_id, current, current, today.weekday()))
            rows = [r for r in cur.fetchall() if training_engine.quality_family(r[3])]
    if not rows:
        return 0
    count = min(8, max(r[1] for r in rows) - current + 1)
    preview = _training_preview(user_id, count, 'current', today)
    if not preview.get('available'):
        return 0
    fresh = {}
    for week in preview['weeks']:
        fresh[week['week']] = [s for s in sorted(week['sessions'], key=lambda s: s['dow'])
                               if training_engine.quality_family(s['title'])]
    changed = 0
    with db() as conn:
        with conn.cursor() as cur:
            for sid, week, dow, title, detail, km in rows:
                family = training_engine.quality_family(title)
                pool = fresh.get(int(week)) or []
                match = next((s for s in pool if training_engine.quality_family(s['title']) == family), None)
                if not match:
                    continue
                pool.remove(match)
                new_detail = match['detail'] + ' · Syfte: ' + match['purpose']
                if (match['title'], new_detail, float(match['km'])) == (title, detail, float(km or 0)):
                    continue
                cur.execute('''UPDATE plan_sessions SET title=%s, detail=%s, km=%s, modified_at=%s
                    WHERE id=%s AND user_id=%s AND status = 'planned' ''',
                            (match['title'], new_detail, match['km'], time.time(), sid, user_id))
                changed += cur.rowcount
        conn.commit()
    if changed:
        logger.info('Upcoming quality sessions progressed', extra={
            'event': 'training_plan.progressed', 'user_id': user_id, 'changed': changed,
            'vdot': preview.get('vdot'), 'volume': (preview.get('adapt') or {}).get('volume')})
    return changed


def _progress_upcoming_safe(user_id):
    try:
        _progress_upcoming(user_id, datetime.now(LOCAL_TZ).date())
    except Exception as exc:
        print('plan progression:', exc)


def _delete_future_plan(cur, user_id, today):
    """Ta bort alla planerade pass från i dag och framåt. Historiken ligger kvar."""
    current = plan_calendar.plan_week(today)
    cur.execute('''DELETE FROM plan_sessions WHERE user_id=%s AND status='planned'
        AND (week > %s OR (week = %s AND dow >= %s))''', (user_id, current, current, today.weekday()))
    return cur.rowcount


@app.post('/api/training-plan/apply')
def training_plan_apply():
    data = request.get_json(silent=True)
    try:
        count, start = _training_options({} if data is None else data)
        style = _style_option({} if data is None else data)
    except ValueError as exc:
        return _api_error('invalid_training_options', str(exc), 400)
    try:
        user_id, today = uid(), datetime.now(LOCAL_TZ).date()
        if style:
            # Upplägget man lägger in planen med blir det som gäller framåt.
            set_cache(plan_styles.CACHE_KEY, {'style': style}, user_id)
        preview = _training_preview(user_id, count, start, today, style)
        if not preview['available']:
            return jsonify(preview), 400
        applied, removed = _write_training_weeks(user_id, preview, today)
        numbers = [w['week'] for w in preview['weeks']]
        logger.info('Rule-based training plan applied', extra={
            'event': 'training_plan.applied', 'user_id': user_id, 'weeks': numbers,
            'applied': applied, 'removed': removed, 'from': start})
        return jsonify({'applied': applied, 'removed': removed, 'weeks': numbers})
    except Exception as exc:
        return _server_error(exc, 'training_plan.apply_failed', message='Planen kunde inte sparas.')



# ─── Planbyggaren (plan_builder.py) ───────────────────────────────────
# Löparen väljer mål, löpdagar, långpassdag och kvalitetsdagar; Trainyze säger
# vad målet kräver och bygger säsongen och de första fyra veckorna med
# planmotorn. Regelbaserat, inga AI-anrop.

PLAN_BUILDER_WEEKS = 4


def _future_plan_count(user_id, today):
    current = plan_calendar.plan_week(today)
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT COUNT(*) FROM plan_sessions WHERE user_id=%s AND status='planned'
                AND (week > %s OR (week = %s AND dow >= %s))''', (user_id, current, current, today.weekday()))
            return cur.fetchone()[0]


def _builder_context(user_id, today):
    athlete = _training_profile(user_id)
    base_km, base_long = _season_base(user_id, today)
    info = _pace_context(user_id).get('vdot') or {}
    return athlete, base_km, base_long, info.get('vdot')


@app.get('/api/plan-builder')
def plan_builder_view():
    """Det planbyggaren behöver för att fylla i förslagen."""
    try:
        user_id, today = uid(), datetime.now(LOCAL_TZ).date()
        athlete, base_km, base_long, current_vdot = _builder_context(user_id, today)
        setup = _plan_setup(user_id)
        target = _race_target(user_id) or {}
        requirements = None
        try:
            race_day = date.fromisoformat(str(target.get('deadline') or '')[:10])
        except ValueError:
            race_day = None
        if target.get('distance') in season_plan.RACE_KM and race_day and race_day > today:
            requirements = plan_builder.requirements(
                target['distance'], target.get('seconds'), race_day, today, base_km,
                current_vdot, athlete['experience'])
        return jsonify({
            'setup': setup, 'hasPlan': bool(setup) or _future_plan_count(user_id, today) > 0,
            'plannedSessions': _future_plan_count(user_id, today),
            'target': {'distance': target.get('distance'), 'goalSeconds': target.get('seconds'),
                       'raceDate': target.get('deadline')} if target else None,
            'profile': {'days': athlete['preferredDays'], 'longRunDay': athlete['longRunDay'],
                        'experience': athlete['experience']},
            'baseKm': round(base_km), 'baseLongKm': round(base_long), 'vdot': current_vdot,
            'requirements': requirements,
        })
    except Exception as exc:
        return _server_error(exc, 'plan_builder.view_failed', message='Planbyggaren kunde inte laddas.')


@app.post('/api/plan-builder/check')
def plan_builder_check():
    """Vad målet kräver, utan att något sparas."""
    data = request.get_json(silent=True) or {}
    today = datetime.now(LOCAL_TZ).date()
    try:
        distance = data.get('distance')
        if distance not in season_plan.RACE_KM:
            raise ValueError('Välj en distans.')
        seconds = int(data.get('goalSeconds') or 0) or None
        if seconds is not None and not 600 <= seconds <= 43200:
            raise ValueError('Måltiden ser inte rimlig ut.')
        race_day = date.fromisoformat(str(data.get('raceDate') or '')[:10])
        if race_day <= today:
            raise ValueError('Loppet måste ligga framåt i tiden.')
    except (TypeError, ValueError) as exc:
        return _api_error('invalid_plan_setup', str(exc) if str(exc) else 'Ange distans, mål och datum.', 400)
    try:
        user_id = uid()
        athlete, base_km, _, current_vdot = _builder_context(user_id, today)
        return jsonify(plan_builder.requirements(distance, seconds, race_day, today, base_km,
                                                 current_vdot, athlete['experience']))
    except Exception as exc:
        return _server_error(exc, 'plan_builder.check_failed', message='Kraven kunde inte räknas.')


@app.post('/api/plan-builder/build')
def plan_builder_build():
    """Spara valen och bygg planen: säsongen till loppet och de första veckorna."""
    today = datetime.now(LOCAL_TZ).date()
    try:
        setup = plan_builder.normalize(request.get_json(silent=True), today)
    except ValueError as exc:
        return _api_error('invalid_plan_setup', str(exc), 400)
    try:
        user_id = uid()
        athlete, base_km, _, current_vdot = _builder_context(user_id, today)
        if not current_vdot:
            return _api_error('vdot_missing', _TRAINING_VDOT_REASON, 400)
        race_day = date.fromisoformat(setup['raceDate'])
        req = plan_builder.requirements(setup['distance'], setup['goalSeconds'], race_day, today,
                                        base_km, current_vdot, athlete['experience'])
        setup['peakKm'] = setup['peakKm'] or req['suggestedPeakKm']
        set_cache(RACE_TARGET_KEY, {'distance': setup['distance'], 'seconds': setup['goalSeconds'],
                                    'deadline': setup['raceDate']}, user_id)
        set_cache(plan_builder.CACHE_KEY, {**setup, 'createdAt': time.time()}, user_id)
        set_cache(plan_styles.CACHE_KEY, {'style': plan_builder.style_for(setup)}, user_id)
        _season_params(user_id, rebuild=True, peak_km=setup['peakKm'])
        preview = _training_preview(user_id, PLAN_BUILDER_WEEKS, 'current', today)
        if not preview['available']:
            return _api_error('plan_unavailable', preview.get('reason') or 'Planen kunde inte räknas.', 400)
        applied, removed = _write_training_weeks(user_id, preview, today, clear_future=True)
        numbers = [w['week'] for w in preview['weeks']]
        logger.info('Plan built with the plan builder', extra={
            'event': 'plan_builder.built', 'user_id': user_id, 'weeks': numbers,
            'applied': applied, 'removed': removed, 'distance': setup['distance']})
        try:
            # Målet styr prognosens jämförelse; samma omräkning som när målet sparas.
            _store_race_prediction(user_id, uname())
        except Exception as exc:
            print('plan builder prediction:', exc)
        return jsonify({'applied': applied, 'removed': removed, 'weeks': numbers,
                        'setup': setup, 'requirements': req})
    except Exception as exc:
        return _server_error(exc, 'plan_builder.build_failed', message='Planen kunde inte byggas.')


@app.delete('/api/plan-builder')
def plan_builder_delete():
    """Ta bort planen: alla planerade pass från i dag och framåt och valen.
    Genomförda pass, målet och säsongsramen ligger kvar."""
    try:
        user_id, today = uid(), datetime.now(LOCAL_TZ).date()
        with db() as conn:
            with conn.cursor() as cur:
                removed = _delete_future_plan(cur, user_id, today)
        clear_cache(plan_builder.CACHE_KEY, user_id=user_id)
        logger.info('Plan removed', extra={'event': 'plan_builder.removed', 'user_id': user_id,
                                           'removed': removed})
        return jsonify({'removed': removed})
    except Exception as exc:
        return _server_error(exc, 'plan_builder.delete_failed', message='Planen kunde inte tas bort.')

def _physiology_zones(zones, lthr):
    heart = (training_engine.hr_zones(lthr) or {}).get('zones', {})
    result = {key: {**zones[key], 'hr': heart.get(key)} for key in ('E', 'M', 'T', 'I', 'R', 'HM')}
    threshold = zones['T']['paceSec']
    fast, slow = threshold + 4, threshold + 10
    result['SUBT'] = {'key': 'SUBT', 'label': 'Sub-tröskel', 'paceSec': threshold + 7,
                      'lowSec': fast, 'highSec': slow,
                      'pace': vdot_model.format_pace(threshold + 7),
                      'text': f'{fast // 60}:{fast % 60:02d}–{slow // 60}:{slow % 60:02d}/km',
                      'hr': heart.get('SUBT')}
    return result


def _compute_trainyze_fitness(user_id, today=None):
    """Beräkna Trainyzes klockoberoende VO₂max och tröskelfart från lokalt sparad data."""
    today = today or datetime.now(LOCAL_TZ).date()
    since = today - timedelta(days=222)

    cached_rp = get_cache(RACE_PREDICTION_CACHE_KEY, user_id)
    rp_payload = (cached_rp[0] or {}).get('payload') if cached_rp and isinstance(cached_rp[0], dict) else None

    activities = []
    health_rows = []
    if not APP_TESTING:
        try:
            activities = _training_activities(user_id, since, today)
        except Exception:
            activities = []
        if not activities:
            try:
                activities = [
                    {'date': row.get('startTimeLocal'), 'raw': row}
                    for row in _strava_history(_username_for(user_id), allow_fetch=False)
                ]
            except Exception:
                activities = []
        try:
            health_since = (today - timedelta(days=35)).isoformat()
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        '''SELECT date, resting_hr FROM health_history
                           WHERE user_id=%s AND date >= %s AND resting_hr IS NOT NULL
                           ORDER BY date''',
                        (user_id, health_since),
                    )
                    health_rows = [{'date': r[0], 'resting_hr': r[1]} for r in cur.fetchall()]
        except Exception:
            health_rows = []

    profile = _training_profile(user_id)
    lthr_override = _threshold_hr(user_id)
    return fitness_metrics.compute(
        activities,
        health_rows,
        today,
        race_prediction=rp_payload,
        lthr_override=lthr_override,
        max_hr_override=profile.get('maxHr'),
        rhr_override=profile.get('restingHr'),
    )


@app.get('/api/fitness-metrics')
def fitness_metrics_view():
    try:
        return jsonify(_compute_trainyze_fitness(uid()))
    except Exception as exc:
        return _server_error(exc, 'fitness_metrics.failed',
                             message='VO₂max och tröskelfart kunde inte räknas.')


def _compute_trainyze_endurance(user_id, today=None, fitness=None):
    """Beräkna Trainyzes klockoberoende Uthållighetspoäng från universell aktivitetsdata."""
    today = today or datetime.now(LOCAL_TZ).date()
    since = today - timedelta(days=180)
    activities = []
    if not APP_TESTING:
        try:
            activities = _training_activities(user_id, since, today)
        except Exception:
            activities = []
        if not activities:
            try:
                activities = [
                    {'date': row.get('startTimeLocal'), 'raw': row}
                    for row in _strava_history(_username_for(user_id), allow_fetch=False)
                ]
            except Exception:
                activities = []

    fit = fitness if isinstance(fitness, dict) else _compute_trainyze_fitness(user_id, today)
    inputs = fit.get('inputs') or {}
    vo2max = (fit.get('vo2max') or {}).get('value') if fit.get('available') else None
    vo2_by_date = {
        h['date']: h['vo2max']
        for h in (fit.get('history') or [])
        if h.get('date') and h.get('vo2max') is not None
    }
    return endurance_score.compute(
        activities,
        today,
        vo2max=vo2max,
        rhr=inputs.get('rhr') or 50.0,
        max_hr=inputs.get('maxHr'),
        vo2_by_date=vo2_by_date or None,
    )


@app.get('/api/endurance-score')
def endurance_score_view():
    try:
        return jsonify(_compute_trainyze_endurance(uid()))
    except Exception as exc:
        return _server_error(exc, 'endurance_score.failed',
                             message='Uthållighetspoängen kunde inte räknas.')


@app.get('/api/physiology')
def physiology_view():
    try:
        user_id, today = uid(), datetime.now(LOCAL_TZ).date()
        trainyze_fitness = _compute_trainyze_fitness(user_id, today)
        endurance = _compute_trainyze_endurance(user_id, today, fitness=trainyze_fitness)
        info = _pace_context(user_id).get('vdot') or {}
        if not info.get('paces'):
            return jsonify({'available': False, 'reason': _TRAINING_VDOT_REASON,
                            'trainyzeFitness': trainyze_fitness,
                            'enduranceScore': endurance})
        hr, lthr, hr_source = _training_hr(user_id, today)
        goal = None
        target = _season_target(user_id)
        goal_info = info.get('goal') or {}
        if goal_info.get('vdot') is not None:
            gap = goal_info['vdot'] - info['vdot']
            weeks_left = max(0, (target['raceDate'] - today).days / 7) if target else None
            rate = gap / weeks_left if weeks_left else None
            if gap <= 0:
                realistic = {'level': 'realistic', 'text': 'Din nuvarande form räcker redan till målet. Nu gäller det att hålla den till loppet.'}
            elif rate is None:
                realistic = {'level': 'ambitious', 'text': 'Kan inte bedömas utan ett framtida loppdatum.'}
            elif rate <= 0.15:
                realistic = {'level': 'realistic', 'text': f'Rimligt: {rate:.2f} VDOT per vecka (tumregel: högst 0,15 för en vältränad löpare).'.replace('.', ',', 1)}
            elif rate <= 0.3:
                realistic = {'level': 'ambitious', 'text': f'Ambitiöst: {rate:.2f} VDOT per vecka kräver att allt går bra.'.replace('.', ',', 1)}
            else:
                realistic = {'level': 'unrealistic', 'text': f'Orealistiskt: {rate:.2f} VDOT per vecka. Justera måltiden eller välj ett senare lopp.'.replace('.', ',', 1)}
            goal = {'label': goal_info.get('label'), 'vdot': goal_info['vdot'],
                    'gap': round(gap, 2), 'weeksLeft': round(weeks_left, 2) if weeks_left is not None else None,
                    'perWeek': round(rate, 3) if rate is not None else None, 'realistic': realistic}
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT date, lactate_pace FROM metric_history
                    WHERE user_id=%s AND date >= %s AND date <= %s
                      AND lactate_pace IS NOT NULL ORDER BY date''',
                            (user_id, (today - timedelta(days=179)).isoformat(), today.isoformat()))
                rows = cur.fetchall()
        trend = {}
        for raw_date, pace in rows:
            day = date.fromisoformat(str(raw_date)[:10])
            value = vdot_model.from_threshold_pace(pace)
            if value is not None:
                trend[plan_calendar.plan_week(day)] = {'date': day.isoformat(), 'vdot': value}
        return jsonify({
            'available': True,
            'vdot': {'vdot': info['vdot'], 'value': info['vdot'], 'source': info.get('source'),
                     'sourceLabel': info.get('sourceLabel'), 'date': info.get('date')},
            'zones': _physiology_zones(info['paces'], hr), 'lthr': lthr,
            'paceSource': info.get('pacesSource', 'vdot'), 'hrSource': hr_source,
            'equivalents': load_model.race_equivalents(info['vdot']),
            'goal': goal, 'trend': [trend[w] for w in sorted(trend)],
            'trainyzeFitness': trainyze_fitness,
            'enduranceScore': endurance,
        })
    except Exception as exc:
        return _server_error(exc, 'physiology.failed', message='Fysiologin kunde inte räknas.')


def _training_status(user_id, today):
    """Trainyzes träningsstatus (training_status.assess) från lagrad historik."""
    since = today - timedelta(days=41)
    activities = _training_activities(user_id, since, today)
    if not activities:
        activities = [{'date': row.get('startTimeLocal'), 'raw': row}
                      for row in _strava_history(_username_for(user_id), allow_fetch=False)]
    bounds = (user_id, since.isoformat(), today.isoformat())
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT date, lactate_pace, vo2max FROM metric_history
                WHERE user_id=%s AND date BETWEEN %s AND %s''', bounds)
            metrics = cur.fetchall()
            cur.execute('''SELECT date, hrv_avg, resting_hr FROM health_history
                WHERE user_id=%s AND date BETWEEN %s AND %s''',
                        (user_id, (today - timedelta(days=training_status.RESPONSE_HISTORY_DAYS - 1)).isoformat(),
                         today.isoformat()))
            health = cur.fetchall()
    target = _season_target(user_id)
    taper = False
    if target and target['raceDate'] >= today:
        weeks_left = plan_calendar.plan_week(target['raceDate']) - plan_calendar.plan_week(today)
        taper = weeks_left <= season_plan.PHASE_LENGTHS[target['distance']]['taper']
    cached = get_cache(RACE_PREDICTION_CACHE_KEY, user_id)
    stored = cached[0] if cached and isinstance(cached[0], dict) else {}
    payload = stored.get('payload')
    forecast = (payload or {}).get('history') or []
    if not forecast:
        fit = _compute_trainyze_fitness(user_id, today)
        fit_rows = [
            {'date': h['date'], 'lactate_pace': h['thresholdPaceSec'], 'vo2max': h['vo2max']}
            for h in (fit.get('history') or [])
        ]
        if fit_rows:
            metrics = fit_rows + list(metrics)
    return training_status.assess(activities, metrics, health, today, taper=taper, forecast=forecast)


@app.get('/api/training-status')
def training_status_view():
    try:
        return jsonify(_training_status(uid(), datetime.now(LOCAL_TZ).date()))
    except Exception as exc:
        return _server_error(exc, 'training_status.failed', message='Träningsstatusen kunde inte räknas.')


@app.get('/api/intensity')
def intensity_view():
    try:
        weeks, _ = _training_options(request.args, maximum=26, default=12)
    except ValueError as exc:
        return _api_error('invalid_training_options', str(exc), 400)
    try:
        today = datetime.now(LOCAL_TZ).date()
        # Include the complete EWMA warmup, plus 42 days of spare history.
        activities = _training_activities(uid(), today - timedelta(days=weeks * 7 + 90 + 42), today)
        if not activities:
            activities = [{'date': row.get('startTimeLocal'), 'raw': row}
                          for row in _strava_history(_username_for(uid()), allow_fetch=False)]
        return jsonify({'weeks': load_model.weekly_intensity(activities, weeks, today),
                        'load': load_model.load_series(activities, weeks * 7, today),
                        'assumptions': load_model.ASSUMPTIONS, 'target': {'low': 0.8}})
    except Exception as exc:
        return _server_error(exc, 'intensity.failed', message='Intensiteten kunde inte räknas.')


@app.get('/api/training-library')
def training_library_view():
    try:
        user_id, today = uid(), datetime.now(LOCAL_TZ).date()
        info = _pace_context(user_id).get('vdot') or {}
        zones = info.get('paces')
        if not zones:
            return jsonify({'available': False, 'reason': _TRAINING_VDOT_REASON})
        profile = _training_profile(user_id)
        frames, meta = _season_weeks(user_id)
        current = plan_calendar.plan_week(today)
        frame = next((f for f in frames or [] if f['week'] == current), None)
        weekly_km = frame['targetKm'] if frame else profile.get('weeklyKm') or 50
        distance = meta['target']['distance'] if meta else 'half'
        hr, lthr, _ = _training_hr(user_id, today)
        return jsonify({'available': True, 'groups': training_engine.library(zones, hr, weekly_km, distance),
                        'research': training_engine.RESEARCH, 'zones': zones})
    except Exception as exc:
        return _server_error(exc, 'training_library.failed', message='Passbanken kunde inte byggas.')


@app.get('/api/training-paces')
def training_paces_view():
    """Deterministic reference paces; never generate or load AI proposals."""
    try:
        return jsonify(_pace_context(uid()))
    except Exception as exc:
        return _server_error(exc, 'training_paces.failed', message='Beräknade tempon kunde inte läsas.')


@app.get('/api/vdot')
def vdot_view():
    try:
        return jsonify(_pace_context(uid())['vdot'])
    except Exception as exc:
        return _server_error(exc, 'vdot.failed', message='VDOT kunde inte räknas.')


@app.put('/api/vdot')
def vdot_save():
    """Eget VDOT (t.ex. från ett färskt lopp); tomt = räkna fram det igen."""
    data = request.get_json(silent=True) or {}
    value = data.get('vdot')
    if value in (None, ''):
        value = None
    else:
        try:
            value = round(float(str(value).replace(',', '.')), 1)
        except (TypeError, ValueError):
            value = 0
        if not vdot_model.MIN_VDOT <= value <= vdot_model.MAX_VDOT:
            return _api_error('invalid_vdot', 'VDOT måste vara mellan 25 och 85.', 400)
    try:
        set_cache(VDOT_KEY, {'vdot': value}, uid())
        return jsonify(_pace_context(uid())['vdot'])
    except Exception as exc:
        return _server_error(exc, 'vdot.save_failed', message='VDOT kunde inte sparas.')


def _upcoming_run_sessions(user_id, days=14):
    """Planerade löppass framåt som kan få ett nytt måltempo."""
    today = date.today()
    wanted = set()
    for offset in range(0, days + 1):
        day = today + timedelta(days=offset)
        wanted.add(_iso_week_dow(day))
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT id, week, dow, type, km, title, detail
                FROM plan_sessions
                WHERE user_id=%s AND status='planned' AND type IN ('run','easy','race')
                ORDER BY week, dow''', (user_id,))
            rows = cur.fetchall()
    return [dict(r) for r in rows if (r['week'], r['dow']) in wanted]


def generate_pace_proposals(user_id):
    """Låt AI:n föreslå måltempo per pass och validera varje förslag.

    Inget skrivs till planen här — förslagen sparas som väntande och kräver
    ett uttryckligt godkännande.
    """
    context = _pace_context(user_id)
    anchor_sec = (context['anchor'] or {}).get('ltPaceSec')
    vdot_info = context.get('vdot') or {}
    vdot = vdot_info.get('vdot') if vdot_info.get('available') else None
    if not anchor_sec and not vdot:
        return {'proposals': 0, 'error': 'no_anchor',
                'message': 'Ingen tröskeldata att räkna på ännu.'}

    sessions = _upcoming_run_sessions(user_id)
    if not sessions:
        return {'proposals': 0, 'message': 'Inga planerade löppass framåt.'}
    if not llm_available():
        return {'proposals': 0, 'error': 'ai_unavailable',
                'message': 'AI-tjänsten är inte konfigurerad.'}

    session_lines = []
    for item in sessions:
        current = session_analysis.parse_pace_target(item['detail'])
        kind = session_analysis.classify_session(item)
        session_lines.append({
            'id': item['id'],
            'title': item['title'],
            'detail': item['detail'],
            'km': float(item['km'] or 0),
            'kind': kind,
            'currentTargetPace': current['text'] if current else None,
        })

    prompt = f"""{pace_progression.describe_anchor(context['anchor'], context['goalFeasibility'], context.get('vdot'))}

{_recent_execution_block(user_id)}

UPCOMING SESSIONS THAT NEED A TARGET PACE:
{json.dumps(session_lines, ensure_ascii=False, indent=2)}

Propose the pace each session should actually be run at, given the athlete's
measured threshold and how recent sessions were executed. Stay inside the band
for that session's kind. Where the current target is already right, propose the
same value.

Respond ONLY with JSON:
{{"proposals": [{{"id": <session id>, "paceSec": <seconds per km as an integer>, "rationale": "one short sentence in Swedish"}}]}}"""

    try:
        raw = call_llm(prompt, max_tokens=1500, json_mode=True).strip().replace('```json', '').replace('```', '').strip()
        proposed = (json.loads(raw) or {}).get('proposals') or []
    except Exception as e:
        print('Tempoförslag misslyckades:', e)
        return {'proposals': 0, 'error': 'ai_failed',
                'message': 'AI-tjänsten kunde inte svara.'}

    by_id = {item['id']: item for item in sessions}
    kinds = {item['id']: item['kind'] for item in session_lines}
    stored = 0
    now = time.time()

    with db() as conn:
        with conn.cursor() as cur:
            # Tidigare obeslutade förslag ersätts — annars staplas de på varandra.
            cur.execute("DELETE FROM plan_proposals WHERE user_id=%s AND status='pending'", (user_id,))
            for item in proposed:
                session = by_id.get(item.get('id'))
                if not session:
                    continue
                kind = kinds.get(session['id'], 'run')
                verdict = pace_progression.validate_proposal(kind, item.get('paceSec'), anchor_sec, vdot)
                if not verdict.get('paceSec'):
                    continue
                band = context['bands'].get(kind) or {}
                old_target = session_analysis.parse_pace_target(session['detail'])
                old_pace = old_target['lowSec'] if old_target else None
                if old_pace and abs(old_pace - verdict['paceSec']) < 3:
                    continue  # redan rätt — inget att godkänna
                new_detail = session_analysis.replace_pace(
                    session['detail'], verdict['paceSec'],
                    band.get('highSec') if old_target and old_target['lowSec'] != old_target['highSec'] else None)
                cur.execute('''INSERT INTO plan_proposals
                    (user_id, session_id, status, kind, old_detail, new_detail,
                     old_pace_sec, new_pace_sec, validation, reason, rationale, anchor, created_at)
                    VALUES (%s,%s,'pending',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (user_id, session['id'], kind, session['detail'], new_detail,
                     old_pace, verdict['paceSec'], verdict['status'], verdict['reason'],
                     str(item.get('rationale') or '')[:400],
                     psycopg2.extras.Json({**(context['anchor'] or {}), 'vdot': vdot}), now))
                stored += 1
        conn.commit()
    return {'proposals': stored, 'anchor': context['anchor'], 'vdot': vdot_info}


@app.get('/api/plan/pace-proposals')
def list_pace_proposals():
    context = _pace_context(uid())
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT p.*, s.title, s.week, s.dow
                FROM plan_proposals p JOIN plan_sessions s ON s.id = p.session_id
                WHERE p.user_id=%s AND p.status='pending'
                ORDER BY s.week, s.dow''', (uid(),))
            rows = [dict(r) for r in cur.fetchall()]
    for row in rows:
        row['oldPace'] = session_analysis.format_pace(row['old_pace_sec'])
        row['newPace'] = session_analysis.format_pace(row['new_pace_sec'])
    return jsonify({'proposals': rows, **context})


@app.post('/api/plan/pace-proposals/generate')
def create_pace_proposals():
    try:
        return jsonify(generate_pace_proposals(uid()))
    except Exception as e:
        return _server_error(e, 'pace.generate_failed',
                             message='Tempoförslagen kunde inte tas fram.')


@app.post('/api/plan/pace-proposals/decide')
def decide_pace_proposals():
    """Godkänn eller avfärda förslag. Först vid godkännande ändras planen."""
    data = request.json or {}
    decision = 'approved' if data.get('decision') == 'approve' else 'rejected'
    ids = data.get('ids')
    now = time.time()
    applied = 0

    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if ids:
                cur.execute('''SELECT * FROM plan_proposals
                    WHERE user_id=%s AND status='pending' AND id = ANY(%s)''',
                    (uid(), [int(i) for i in ids]))
            else:
                cur.execute("""SELECT * FROM plan_proposals
                    WHERE user_id=%s AND status='pending'""", (uid(),))
            rows = cur.fetchall()

        with conn.cursor() as cur:
            for row in rows:
                if decision == 'approved':
                    # Originaltexten bevaras första gången den skrivs om.
                    cur.execute('''UPDATE plan_sessions
                        SET detail = %s,
                            detail_original = COALESCE(detail_original, detail),
                            modified_at = %s
                        WHERE id = %s AND user_id = %s''',
                        (row['new_detail'], now, row['session_id'], uid()))
                    applied += 1
                cur.execute('''UPDATE plan_proposals SET status=%s, decided_at=%s
                    WHERE id=%s AND user_id=%s''', (decision, now, row['id'], uid()))
        conn.commit()
    return jsonify({'ok': True, 'decision': decision, 'applied': applied, 'count': len(rows)})


@app.get('/api/plan')
def get_plan():
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM plan_sessions WHERE user_id=%s ORDER BY week, dow', (uid(),))
            rows = cur.fetchall()
    sessions = [dict(r) for r in rows]
    try:
        _enrich_strength_plan(sessions, uid())
    except Exception as exc:
        print('Strength progression enrichment error:', exc)
    return jsonify({'sessions': sessions})

@app.patch('/api/plan/<int:session_id>')
def update_session(session_id):
    data = request.json or {}
    allowed = {'status','week','dow','title','detail','km','ai_note','type'}
    fields = {k: v for k, v in data.items() if k in allowed}
    if 'type' in fields:
        session_type = _valid_session_type(fields['type'])
        if not session_type:
            return jsonify({'error': f"Ogiltig passtyp — tillåtna: {', '.join(PLAN_SESSION_TYPES)}"}), 400
        fields['type'] = session_type
    if not fields:
        return jsonify({'error': 'No valid fields'}), 400
    fields['modified_at'] = time.time()
    set_clause = ', '.join(f'{k} = %s' for k in fields)
    vals = list(fields.values()) + [session_id, uid()]
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(f'UPDATE plan_sessions SET {set_clause} WHERE id = %s AND user_id = %s', vals)
        conn.commit()
    return jsonify({'ok': True})


# Atleten tar bort ett pass ur planen. Ett genomfört planpass försvinner ur
# planen, men aktiviteten från klockan ligger kvar (den tas bort för sig, se
# DELETE /api/activities/<id>).
@app.delete('/api/plan/<int:session_id>')
def delete_plan_session(session_id):
    user_id = uid()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM plan_sessions WHERE id=%s AND user_id=%s', (session_id, user_id))
            if cur.rowcount != 1:
                return _api_error('session_not_found', 'Passet finns inte i planen.', 404)
        conn.commit()
    logger.info('Plan session deleted', extra={
        'event': 'plan.session_deleted', 'user_id': user_id, 'session_id': session_id})
    return jsonify({'ok': True, 'deleted': session_id})


# Atleten lägger själv till ett pass ("i morgon 8 km lugnt"), se plan_add.py.
# Ingår för alla. Ett pass läggs till bredvid det som redan finns den dagen.
@app.post('/api/plan/sessions')
def add_plan_session():
    user_id = uid()
    try:
        zones = (_pace_context(user_id).get('vdot') or {}).get('paces')
    except Exception:
        zones = None  # utan VDOT blir passet bara utan tempo
    try:
        session = plan_add.build(request.get_json(silent=True) or {},
                                 datetime.now(LOCAL_TZ).date(), zones)
    except ValueError as exc:
        return _api_error('invalid_session', str(exc), 400)
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''INSERT INTO plan_sessions
                    (week, dow, type, km, title, detail, status, original_week, original_dow,
                     ai_note, modified_at, user_id)
                    VALUES (%s,%s,%s,%s,%s,%s,'planned',%s,%s,NULL,%s,%s) RETURNING id''',
                    (session['week'], session['dow'], session['type'], session['km'],
                     session['title'], session['detail'], session['week'], session['dow'],
                     time.time(), user_id))
                session_id = cur.fetchone()[0]
            conn.commit()
    except Exception as exc:
        return _server_error(exc, 'plan.session_add_failed', message='Passet kunde inte läggas till.')
    logger.info('Plan session added by user', extra={
        'event': 'plan.session_added', 'user_id': user_id, 'session_id': session_id,
        'week': session['week'], 'dow': session['dow']})
    return jsonify({'ok': True, 'session': {**session, 'id': session_id, 'status': 'planned'}})


# ─────────────────────────────────────────────
# FLYTTA PASS (plan_adjust.py, premium)
# ─────────────────────────────────────────────
# Atleten flyttar ett pass och planen anpassar sig runt det: krockar byter
# plats, hårda pass får en lätt dag emellan, styrkan följer kvalitetspasset
# och en vecka som tar emot ett pass ökar högst 10 %. dryRun visar ändringarna
# utan att spara; utan dryRun sparas exakt samma ändringar i en transaktion.

def _premium_status(user_id):
    if PREMIUM_FOR_ALL:
        return {'active': True, 'source': 'beta', 'features': list(PREMIUM_FEATURES)}
    if user_id in PREMIUM_USERS:
        return {'active': True, 'source': 'account', 'features': list(PREMIUM_FEATURES)}
    return {'active': False, 'source': None, 'features': []}


def _premium_required():
    return _api_error('premium_required',
                      'Att flytta pass och låta planen anpassa sig ingår i Trainyze Premium.', 402)


@app.post('/api/plan/<int:session_id>/move')
def move_plan_session(session_id):
    user_id = uid()
    if not _premium_status(user_id)['active']:
        return _premium_required()
    data = request.get_json(silent=True) or {}
    try:
        target = date.fromisoformat(str(data.get('date') or '')[:10])
    except ValueError:
        return _api_error('invalid_date', 'Ange dagen som YYYY-MM-DD.', 400)
    dry_run = bool(data.get('dryRun'))
    today = datetime.now(LOCAL_TZ).date()
    to_week, to_dow = plan_calendar.plan_week_dow(target)
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT week FROM plan_sessions WHERE id=%s AND user_id=%s', (session_id, user_id))
            row = cur.fetchone()
            if not row:
                return _api_error('session_not_found', 'Passet finns inte i planen.', 404)
            low, high = min(row['week'], to_week) - 1, max(row['week'], to_week) + 1
            cur.execute("""SELECT id, week, dow, type, km, title, status FROM plan_sessions
                WHERE user_id=%s AND week BETWEEN %s AND %s""", (user_id, low, high))
            rows = [dict(r) for r in cur.fetchall()]
            try:
                result = plan_adjust.move(rows, session_id, to_week, to_dow, today,
                                          language=app_language(request.headers.get(LANGUAGE_HEADER, 'sv')))
            except plan_adjust.MoveError as exc:
                return _api_error('move_rejected', str(exc), 400)
            if dry_run:
                return jsonify({'dryRun': True, **result})
            now = time.time()
            for change in result['changes']:
                cur.execute("""UPDATE plan_sessions
                    SET week=%s, dow=%s, km=%s, modified_at=%s,
                        original_week=COALESCE(original_week, week),
                        original_dow=COALESCE(original_dow, dow)
                    WHERE id=%s AND user_id=%s AND status='planned'
                      AND week=%s AND dow=%s""",
                            (change['toWeek'], change['toDow'], change['toKm'], now, change['id'],
                             user_id, change['fromWeek'], change['fromDow']))
                if cur.rowcount != 1:
                    conn.rollback()
                    return _api_error('plan_changed', 'Planen ändrades under tiden. Försök igen.', 409)
        conn.commit()
    logger.info('Plan session moved', extra={
        'event': 'plan.session_moved', 'user_id': user_id, 'session_id': session_id,
        'changes': len(result['changes'])})
    return jsonify({'dryRun': False, **result})


# ─────────────────────────────────────────────
# PLANERA EN VECKA SJÄLV
# ─────────────────────────────────────────────
# plan_sessions.week är en planvecka (plan_calendar): ISO-veckan 2026 som
# räknar vidare efter nyår, så planeringen kan gå över årsskiftet.
PLAN_WEEK_MAX_AHEAD = 12


def _plannable_weeks(today=None):
    today = today or date.today()
    first = plan_calendar.plan_week(today)
    return first, first + PLAN_WEEK_MAX_AHEAD


def _sanitize_week_plan(week, raw_sessions, today=None):
    """Validera en egenplanerad vecka. Returnerar (pass, fel). Ett fel avvisar
    hela veckan — hellre ett tydligt besked än att tyst tappa ett pass."""
    today = today or date.today()
    first, last = _plannable_weeks(today)
    if not (first <= week <= last):
        return None, (f'Vecka {plan_calendar.iso_week_label(week)} går inte att planera — välj vecka '
                      f'{plan_calendar.iso_week_label(first)}–{plan_calendar.iso_week_label(last)}.')
    if not isinstance(raw_sessions, list):
        return None, 'sessions måste vara en lista.'
    first_dow = today.weekday() if week == first else 0
    out, seen = [], set()
    for s in raw_sessions:
        if not isinstance(s, dict):
            return None, 'Varje pass måste vara ett objekt.'
        try:
            dow = int(s.get('dow'))
        except (TypeError, ValueError):
            return None, 'Ogiltig veckodag.'
        if not 0 <= dow <= 6:
            return None, 'Ogiltig veckodag.'
        if dow < first_dow:
            return None, 'Dagar som redan passerat går inte att planera om.'
        if dow in seen:
            return None, 'Högst ett pass per dag.'
        seen.add(dow)
        session_type = _valid_session_type(s.get('type'))
        if not session_type:
            return None, f"Ogiltig passtyp — tillåtna: {', '.join(PLAN_SESSION_TYPES)}"
        title = str(s.get('title') or '').strip()[:80]
        if not title:
            return None, 'Varje pass behöver en rubrik.'
        try:
            km = float(s.get('km') or 0)
        except (TypeError, ValueError):
            return None, 'Ogiltig distans.'
        if km != km or km < 0:  # NaN eller negativt
            return None, 'Ogiltig distans.'
        out.append({
            'week': week, 'dow': dow, 'type': session_type,
            'km': round(min(km, 100.0), 1), 'title': title,
            'detail': str(s.get('detail') or '').strip()[:300],
        })
    return sorted(out, key=lambda s: s['dow']), None


WEEK_DRAFT_SCHEMA = {
    'type': 'object',
    'properties': {
        'notes': {'type': 'string'},
        'sessions': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {
                'dow': {'type': 'integer'},
                'type': {'type': 'string', 'enum': list(PLAN_SESSION_TYPES)},
                'km': {'type': 'number'},
                'title': {'type': 'string'},
                'detail': {'type': 'string'},
            },
            'required': ['dow', 'type', 'km', 'title', 'detail'],
            'additionalProperties': False,
        }},
    },
    'required': ['notes', 'sessions'],
    'additionalProperties': False,
}
WEEK_DRAFT_MAX_CHARS = 600
_DOW_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def _week_draft_locked_days(user_id, week, today):
    """Dagar coachen inte får planera: passerade dagar och dagar som redan har
    ett genomfört eller avbokat pass. Samma regel som när veckan sparas."""
    first_dow = today.weekday() if week == plan_calendar.plan_week(today) else 0
    locked = set(range(first_dow))
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('''SELECT DISTINCT dow FROM plan_sessions
                           WHERE user_id=%s AND week=%s AND dow >= %s
                             AND status NOT IN ('planned', 'rescheduled')''',
                        (user_id, week, first_dow))
            locked |= {row[0] for row in cur.fetchall()}
    return locked


def _week_draft_neighbours_block(user_id, week):
    """Veckan före och efter — ett hårt pass på söndag påverkar måndagen."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT week, dow, type, km, title, status FROM plan_sessions
                               WHERE user_id=%s AND week BETWEEN %s AND %s
                               ORDER BY week, dow''', (user_id, week - 1, week + 1))
                rows = cur.fetchall()
    except Exception as exc:
        print('week draft neighbours:', exc)
        return ''
    lines = [f'  W{w} {_DOW_NAMES[d][:3]}: {t} · {title}' + (f' {km:g} km' if km else '')
             + f' [{status}]' for w, d, t, km, title, status in rows]
    if not lines:
        return 'SURROUNDING PLAN: nothing planned in the weeks around it.'
    return 'SURROUNDING PLAN (the target week\'s current entries will be replaced):\n' + '\n'.join(lines)


def _week_draft_prompt(user_id, week, text, today, locked):
    monday = plan_calendar.plan_monday(week)
    fitness = _recent_training_summary(user_id)
    try:
        pace_ctx = _pace_context(user_id)
        pace_block = pace_progression.describe_anchor(pace_ctx['anchor'], pace_ctx['goalFeasibility'],
                                                      pace_ctx.get('vdot'))
    except Exception as exc:
        print('week draft pace block:', exc)
        pace_block = 'No measured pace anchor — describe intensity by effort and heart-rate zone.'
    days = '\n'.join(
        f"  {dow} = {_DOW_NAMES[dow]} {(monday + timedelta(days=dow)).isoformat()}"
        + (' — LOCKED (already passed or done), never put a session here' if dow in locked else '')
        for dow in range(7))
    return f"""You are a personal running and strength coach. The athlete has written how they want plan week {week} to look. Turn it into a concrete week plan that serves their goal and fits their current load and recovery. Respond ONLY with JSON. All text must be in Swedish.

ATHLETE'S WISHES FOR THE WEEK (their own words):
\"\"\"{text}\"\"\"

DAYS (dow):
{days}

{_goal_prompt_block(user_id)}

{_season_prompt_block(user_id, from_week=week, horizon=1) or 'No season plan (no dated goal race).'}

CURRENT FITNESS:
- Running volume per week, last 4 weeks: {fitness['weekly_km'] or 'no data'} km
- Activities per week: {fitness['sessions_per_week']} · Longest recent run: {fitness['longest_run_km']} km
- VO2max: {fitness['vo2max'] or 'unknown'}

MEASURED PACE CAPABILITY (anchor every pace to this):
{pace_block}

{_recovery_prompt_block(user_id)}

{_week_draft_neighbours_block(user_id, week)}

{_notes_prompt_block(user_id)}

{_recent_execution_block(user_id)}

RULES:
- The athlete's wishes decide WHICH day gets WHAT KIND of session. A day they call free/ledig/vila gets no training. Never move a requested session to another day.
- You decide the content: distance, paces, interval structure, exercises — sized to the goal, recent volume, load and recovery. If load or recovery argue for a softer version of a requested session (e.g. ACWR above 1.3, poor sleep, injury notes), keep the session type but make it lighter, and say so in "notes".
- Days the athlete did not mention: add a session only if the goal clearly needs it and the load allows it; otherwise leave them empty (empty = rest). Say in "notes" what you did with them.
- With a SEASON PLAN frame for this week: hold its target km (±10 %), its long run and its key sessions, placed on the days the athlete's wishes allow. Without one: max ~10% more running volume than the recent weekly average unless the athlete asks for more. No two hard days (intervals/tempo/race) back to back unless the athlete asked for it.
- At most one session per day. Use only unlocked days.
- Types: "run" = quality (intervals, tempo, threshold), "easy" = Z2/recovery/long run, "lift" = strength, "race" = race or test, "rest" = only when a rest day itself must be marked.
- "km" is planned running distance (0 for lift/rest). "title" max 60 chars, e.g. "Intervaller 6×1000 m". "detail" max 200 chars of concrete instructions with paces or zones; for lift name exercises with sets×reps, no kg.
- "notes": 2-4 Swedish sentences to the athlete on how the week fits the goal and their current load/recovery.

JSON shape:
{{"notes": "<Swedish>", "sessions": [{{"dow": <0-6>, "type": "<run|easy|lift|race|rest>", "km": <number>, "title": "<Swedish>", "detail": "<Swedish>"}}]}}"""


@app.post('/api/plan/week/<int:week>/draft')
def draft_week_plan(week):
    """Coachen gör ett veckoförslag av atletens egna ord. Ingenting sparas —
    förslaget fylls i veckoplaneraren, där atleten justerar och sparar själv."""
    data = request.get_json(silent=True) or {}
    text = str(data.get('text') or '').strip()
    if not text:
        return _api_error('text_required', 'Skriv hur du vill att veckan ska se ut.', 400)
    if len(text) > WEEK_DRAFT_MAX_CHARS:
        return _api_error('text_too_long', f'Håll beskrivningen under {WEEK_DRAFT_MAX_CHARS} tecken.', 400)
    today = date.today()
    first, last = _plannable_weeks(today)
    if not (first <= week <= last):
        return _api_error('invalid_week_plan', f'Vecka {plan_calendar.iso_week_label(week)} går inte att planera — välj vecka {plan_calendar.iso_week_label(first)}–{plan_calendar.iso_week_label(last)}.', 400)
    if not llm_available():
        return _api_error('ai_unavailable', 'AI-tjänsten är inte konfigurerad.', 503)
    try:
        locked = _week_draft_locked_days(uid(), week, today)
    except Exception as e:
        return _server_error(e, 'plan_week_draft.locked_failed', message='Planen kunde inte läsas.')
    if len(locked) >= 7:
        return _api_error('week_locked', f'Vecka {plan_calendar.iso_week_label(week)} har inga dagar kvar att planera.', 400)

    prompt = _week_draft_prompt(uid(), week, text, today, locked)
    try:
        raw = call_llm(prompt, max_tokens=3000, timeout=90, json_schema=WEEK_DRAFT_SCHEMA)
        result = json.loads(raw.strip().replace('```json', '').replace('```', '').strip())
    except Exception as e:
        return _server_error(e, 'plan_week_draft.llm_failed', status=502, code='ai_provider_error',
                             message='Coachen kunde inte göra ett förslag just nu. Försök igen.')

    # Låsta dagar och dubbletter sållas bort i stället för att fälla förslaget:
    # resten är fortfarande användbart, och inget sparas förrän atleten trycker spara.
    picked, dropped = {}, 0
    for s in result.get('sessions') or []:
        try:
            dow = int(s.get('dow'))
        except (AttributeError, TypeError, ValueError):
            dropped += 1
            continue
        if dow in locked or dow in picked or not 0 <= dow <= 6 or not _valid_session_type(s.get('type')):
            dropped += 1
            continue
        picked[dow] = {**s, 'dow': dow, 'title': str(s.get('title') or '').strip()
                       or str(s.get('type')).capitalize()}
    sessions, error = _sanitize_week_plan(week, list(picked.values()), today)
    if error:
        return _server_error(ValueError(error), 'plan_week_draft.invalid', status=502,
                             code='ai_plan_invalid', message='Coachen gav ett ogiltigt förslag. Försök igen.')
    logger.info('Week draft generated', extra={
        'event': 'plan.week_drafted', 'request_id': _request_id(), 'user_id': uid(),
        'week': week, 'sessions': len(sessions), 'dropped': dropped,
    })
    return jsonify({'ok': True, 'week': week, 'sessions': sessions,
                    'notes': str(result.get('notes') or '')[:1000]})


@app.put('/api/plan/week/<int:week>')
def save_week_plan(week):
    """Ersätt veckans planerade pass med användarens egna. Bara dagar från
    idag och framåt rörs, och bara pass som fortfarande är 'planned' —
    genomförda, missade och överhoppade pass är historik och står kvar."""
    data = request.get_json(silent=True) or {}
    today = date.today()
    sessions, error = _sanitize_week_plan(week, data.get('sessions'), today)
    if error:
        return _api_error('invalid_week_plan', error, 400)
    first_dow = today.weekday() if week == plan_calendar.plan_week(today) else 0
    try:
        with db() as conn:
            with conn.cursor() as cur:
                # Ett genomfört pass idag får inte få en planerad dubblett bredvid sig.
                cur.execute('''SELECT DISTINCT dow FROM plan_sessions
                               WHERE user_id=%s AND week=%s AND dow >= %s
                                 AND status NOT IN ('planned', 'rescheduled')''',
                            (uid(), week, first_dow))
                locked = {row[0] for row in cur.fetchall()}
                clash = [s for s in sessions if s['dow'] in locked]
                if clash:
                    conn.rollback()
                    return _api_error('day_locked',
                                      'En dag har redan ett genomfört eller avbokat pass.', 409,
                                      {'dows': sorted(s['dow'] for s in clash)})
                cur.execute('''DELETE FROM plan_sessions
                               WHERE user_id=%s AND week=%s AND dow >= %s
                                 AND status IN ('planned', 'rescheduled')''',
                            (uid(), week, first_dow))
                removed = cur.rowcount
                now = time.time()
                for s in sessions:
                    cur.execute('''INSERT INTO plan_sessions
                        (week, dow, type, km, title, detail, status, original_week, original_dow,
                         ai_note, modified_at, user_id)
                        VALUES (%s,%s,%s,%s,%s,%s,'planned',%s,%s,NULL,%s,%s)''',
                        (s['week'], s['dow'], s['type'], s['km'], s['title'], s['detail'],
                         s['week'], s['dow'], now, uid()))
            conn.commit()
    except Exception as e:
        return _server_error(e, 'plan_week.save_failed', message='Veckan kunde inte sparas.')

    logger.info('Week planned by user', extra={
        'event': 'plan.week_saved',
        'request_id': _request_id(),
        'user_id': uid(),
        'week': week,
        'sessions': len(sessions),
        'replaced': removed,
    })
    return jsonify({'ok': True, 'week': week, 'sessions': len(sessions), 'replaced': removed})


# ─────────────────────────────────────────────
# GENERERA NYTT SCHEMA FRÅN MÅLET
# ─────────────────────────────────────────────
def _sanitize_generated_sessions(raw_sessions, start_week, start_dow, end_week):
    """Validera AI-genererade pass: bara dagar från idag t.o.m. end_week,
    max ett pass per dag, kända typer och rimliga värden."""
    out = {}
    for s in raw_sessions or []:
        if not isinstance(s, dict):
            continue
        try:
            week = int(s.get('week'))
            dow = int(s.get('dow'))
        except (TypeError, ValueError):
            continue
        if not (1 <= week <= 53 and 0 <= dow <= 6):
            continue
        if week < start_week or (week == start_week and dow < start_dow) or week > end_week:
            continue
        session_type = _valid_session_type(s.get('type'))
        title = str(s.get('title') or '').strip()[:80]
        if not session_type or not title:
            continue
        try:
            km = max(0.0, min(60.0, float(s.get('km') or 0)))
        except (TypeError, ValueError):
            km = 0.0
        out.setdefault((week, dow), {
            'week': week, 'dow': dow, 'type': session_type, 'km': km,
            'title': title, 'detail': str(s.get('detail') or '').strip()[:200],
        })
    return [out[key] for key in sorted(out)]


def _recent_training_summary(user_id):
    """Volym och frekvens senaste 4 veckorna — tål saknad data (nya användare)."""
    summary = {'weekly_km': [], 'sessions_per_week': 0, 'longest_run_km': 0, 'vo2max': None}
    try:
        start = (date.today() - timedelta(days=28)).isoformat()
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT date, type, distance FROM activities
                               WHERE user_id=%s AND date >= %s''', (user_id, start))
                rows = cur.fetchall()
                cur.execute('''SELECT vo2max FROM metric_history
                               WHERE user_id=%s AND vo2max IS NOT NULL
                               ORDER BY date DESC LIMIT 1''', (user_id,))
                vo2 = cur.fetchone()
        run_types = {'running', 'track_running', 'treadmill_running', 'trail_running'}
        weeks = {}
        count = 0
        longest = 0.0
        for raw_date, act_type, distance in rows:
            count += 1
            if (act_type or '') not in run_types:
                continue
            km = (distance or 0) / 1000
            wk = plan_calendar.plan_week(datetime.fromisoformat(str(raw_date)[:10]).date())
            weeks[wk] = weeks.get(wk, 0) + km
            longest = max(longest, km)
        summary['weekly_km'] = [round(weeks[w], 1) for w in sorted(weeks)]
        summary['sessions_per_week'] = round(count / 4, 1)
        summary['longest_run_km'] = round(longest, 1)
        summary['vo2max'] = vo2[0] if vo2 else None
    except Exception as exc:
        print('plan generate: training summary unavailable', exc)
    return summary


@app.post('/api/plan/generate')
def generate_plan_from_goal():
    """Bygg om hela träningsschemat utifrån användarens mål. Historiken
    (completed/missed/skipped) behålls — endast planerade pass från idag
    och framåt ersätts."""
    if not llm_available():
        return _api_error('ai_unavailable', 'AI-tjänsten är inte konfigurerad.', 503)
    try:
        goal = get_user_goal(uid())
    except Exception as e:
        return _server_error(e, 'plan_generate.goal_failed', message='Målet kunde inte hämtas.')
    if not goal:
        return _api_error('goal_required', 'Sätt ditt träningsmål först — schemat byggs utifrån det.', 400)

    today = date.today()
    cur_week = plan_calendar.plan_week(today)
    cur_dow = today.weekday()
    deadline = None
    if goal.get('goal_deadline'):
        try:
            deadline = date.fromisoformat(str(goal['goal_deadline']))
        except ValueError:
            deadline = None
    if deadline and deadline > today:
        weeks_ahead = max(4, min(16, round((deadline - today).days / 7)))
    else:
        weeks_ahead = 10
    end_week = cur_week + weeks_ahead  # planveckor räknar vidare efter nyår

    fitness = _recent_training_summary(uid())
    try:
        library = build_default_recommendations(_strength_progression_history(uid()), limit=8)
    except Exception:
        library = []
    library_json = json.dumps([
        {'exercise': r.get('exercise'), 'prescription': r.get('prescription')}
        for r in library
    ], ensure_ascii=False)

    vdot_block = _vdot_prompt_block(uid())
    goal_line = goal['goal_title']
    if goal.get('goal_deadline'):
        goal_line += f" · deadline {goal['goal_deadline']}"
    if goal.get('current_best'):
        goal_line += f" · nuvarande bästa {goal['current_best']}"

    prompt = f"""You are a personal running and strength coach. Build a complete training plan as JSON. All text values must be in Swedish.

GOAL: {goal_line}
SECONDARY GOAL: {goal.get('secondary_goal') or 'none stated'}

TODAY: {today.isoformat()} · plan week {cur_week}, weekday {cur_dow} (0=Monday)
PLAN WINDOW: from today through plan week {end_week} (Monday {plan_calendar.plan_monday(end_week).isoformat()}, {end_week - cur_week} weeks ahead)

CURRENT FITNESS:
- Running volume per week, last 4 weeks: {fitness['weekly_km'] or 'no data'} km
- Activities per week: {fitness['sessions_per_week']} · Longest recent run: {fitness['longest_run_km']} km
- VO2max: {fitness['vo2max'] or 'unknown'}
- Strength exercises with verified working prescriptions: {library_json or 'none logged'}

TRAINING PACES (VDOT):
{vdot_block or 'No VDOT available — describe intensity by effort and heart-rate zone instead of exact paces.'}

RULES:
- "week" is the plan week number (it keeps counting past New Year: the week after plan week 53 is 54, not 1), "dow" is 0-6 (0=Monday). Use only weeks {cur_week}-{end_week}, and in week {cur_week} only days >= {cur_dow}.
- At most one session per day. Days without a session are rest days automatically — only add an explicit "rest" session when the rest itself matters (e.g. race week).
- Types: "run" (quality/intervals/tempo), "easy" (Z2/recovery), "lift" (strength), "race", "rest".
- Start from the athlete's CURRENT weekly volume and build gradually, max ~10% per week, with a lighter recovery week roughly every fourth week.
- If the goal is a race with a deadline, add a taper and place a "race" session on the goal date.
- Include about 2 "lift" sessions per week unless the goal clearly says otherwise. In their detail, name concrete exercises with sets×reps (e.g. "Knäböj 5×5 · Bänkpress 4×6") so the weight engine can attach loads. Do NOT write kg values.
- "detail" is concise workout instructions, max 140 characters, in Swedish.
- Every running session takes its pace from the VDOT zones above (zone letter + pace, e.g. "6×1000 m I 3:37/km, 3 min jogg"). Quality is threshold (T) and interval (I) work; easy and long runs stay in E. Never invent a pace outside the zones.

Return ONLY this JSON, no other text:
{{"coaching_notes": "<3-5 Swedish sentences about how the plan is structured>",
  "sessions": [{{"week": <int>, "dow": <int>, "type": "<run|easy|lift|race|rest>", "km": <float>, "title": "<Swedish>", "detail": "<Swedish>"}}]}}"""

    try:
        text = call_llm(prompt, max_tokens=8000, timeout=120, json_mode=True).strip().replace('```json', '').replace('```', '').strip()
        result = json.loads(text)
    except Exception as e:
        return _server_error(e, 'plan_generate.llm_failed', status=502, code='ai_provider_error',
                             message='Coachen kunde inte generera planen. Försök igen.')

    sessions = _sanitize_generated_sessions(result.get('sessions'), cur_week, cur_dow, end_week)
    if len(sessions) < 5:
        return _server_error(ValueError(f'only {len(sessions)} valid sessions'),
                             'plan_generate.invalid_plan', status=502, code='ai_plan_invalid',
                             message='Coachen gav en ogiltig plan. Försök igen.')

    coaching_notes = str(result.get('coaching_notes') or '')[:1000]
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''DELETE FROM plan_sessions
                               WHERE user_id=%s AND status='planned'
                                 AND (week > %s OR (week = %s AND dow >= %s))''',
                            (uid(), cur_week, cur_week, cur_dow))
                removed = cur.rowcount
                for s in sessions:
                    cur.execute('''INSERT INTO plan_sessions
                        (week, dow, type, km, title, detail, status, original_week, original_dow, ai_note, modified_at, user_id)
                        VALUES (%s,%s,%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s)''',
                        (s['week'], s['dow'], s['type'], s['km'], s['title'], s['detail'],
                         s['week'], s['dow'], 'Genererad från ditt mål', time.time(), uid()))
            conn.commit()
    except Exception as e:
        return _server_error(e, 'plan_generate.apply_failed', message='Planen kunde inte sparas.')

    logger.info('Plan generated from goal', extra={
        'event': 'plan.generated',
        'request_id': _request_id(),
        'user_id': uid(),
        'sessions': len(sessions),
        'replaced': removed,
    })
    return jsonify({'ok': True, 'sessions': len(sessions), 'replaced': removed,
                    'coachingNotes': coaching_notes, 'endWeek': end_week})


# ─────────────────────────────────────────────
# AKTIVITETSMATCHNING
# ─────────────────────────────────────────────
def _iso_week_dow(d):
    """Returnera (planvecka, dow_0mon) för ett date-objekt."""
    return plan_calendar.plan_week_dow(d)

def _latest_lactate_hr(user_id):
    """Senast kända tröskelpuls — används för att fånga för hårda lugna pass."""
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT lactate_hr FROM metric_history
                    WHERE user_id=%s AND lactate_hr IS NOT NULL
                    ORDER BY date DESC LIMIT 1''', (user_id,))
                row = cur.fetchone()
        return int(row[0]) if row and row[0] else None
    except Exception:
        return None


def _run_activity_laps(activity, username):
    """Hämta varvdata för ett löppass. Nätverksanrop — bara när det behövs."""
    activity_id = activity.get('activityId') or activity.get('id')
    if not activity_id or not username:
        return []
    try:
        client = get_garmin(username)
        return session_analysis.normalize_laps(client.get_activity_splits(activity_id))
    except Exception as e:
        print('Varvhämtning misslyckades:', e)
        return []


def _treadmill_speeds(activity_id, user_id):
    """Bandets fart per varv som användaren angett: {varvposition: km/h}."""
    if not activity_id or not user_id:
        return {}
    row = get_cache(treadmill.CACHE_KEY.format(activity_id), user_id)
    return treadmill.lap_speeds(row[0]) if row else {}


def _run_analysis_inputs(activity, kind, username, user_id):
    """Varv och aktivitet för analyze_run; på löpband med bandets fart i stället för klockans."""
    speeds = _treadmill_speeds(activity.get('activityId') or activity.get('id'), user_id) \
        if treadmill.is_treadmill(activity) else {}
    # Varvdata kostar ett extra API-anrop, så den hämtas bara när den faktiskt
    # tillför något (intervaller, pulsdrift på långpass) eller bär bandets fart.
    if kind not in ('interval', 'long', 'threshold') and not speeds:
        return activity, []
    laps = _run_activity_laps(activity, username)
    if speeds:
        laps = treadmill.apply_to_laps(laps, speeds)
        distance = treadmill.corrected_distance_m(laps)
        if distance:
            activity = dict(activity, distance=distance)
    return activity, laps


def _build_session_execution(planned, acts, day, user_id, username=None,
                             strength_history=None, lactate_hr=None):
    """Analysera HUR ett genomfört pass kördes, inte bara ATT det gjordes.

    Returnerar ett dict som sparas i plan_sessions.execution och matas både
    till AI-prompterna och till gränssnittet.
    """
    run_types  = {'running', 'track_running', 'treadmill_running', 'trail_running', 'virtual_run', 'street_running', 'obstacle_course_racing'}
    bike_types = {'cycling', 'road_biking', 'gravel_cycling', 'indoor_cycling', 'mountain_biking', 'virtual_ride', 'e_biking', 'cyclocross', 'bmx'}
    lift_types = {'strength_training', 'fitness_equipment', 'weight_training'}

    if planned['type'] in ('run', 'easy', 'race', 'interval', 'threshold', 'long'):
        runs = [a for a in acts
                if (a.get('activityType') or {}).get('typeKey', '') in run_types]
        if not runs:
            return None
        # Dagens huvudpass = det längsta; uppvärmningsjoggar ska inte vinna.
        activity = max(runs, key=lambda a: a.get('distance') or 0)
        kind = session_analysis.classify_session(planned, activity)
        activity, laps = _run_analysis_inputs(activity, kind, username, user_id)
        analysis = session_analysis.analyze_run(activity, laps, planned, lactate_hr=lactate_hr)
        analysis['activityId'] = activity.get('activityId') or activity.get('id')
        analysis['activityName'] = activity.get('activityName')
        analysis['discipline'] = 'run'
        analysis['headline'] = session_analysis.headline_for(analysis)
        return analysis

    if planned['type'] in ('bike', 'cycling'):
        bikes = [a for a in acts
                 if (a.get('activityType') or {}).get('typeKey', '') in bike_types]
        if not bikes:
            return None
        activity = max(bikes, key=lambda a: a.get('distance') or 0)
        dist_km = round((activity.get('distance') or 0) / 1000, 1)
        dur_min = round((activity.get('duration') or 0) / 60)
        analysis = {
            'discipline': 'bike',
            'activityId': activity.get('activityId') or activity.get('id'),
            'activityName': activity.get('activityName') or 'Cykelpass',
            'distanceKm': dist_km,
            'durationMin': dur_min,
            'avgHr': activity.get('averageHR'),
            'headline': f"Cykelpass {dist_km} km genomfört",
        }
        return analysis

    if planned['type'] in ('lift', 'strength'):
        history = strength_history or []
        day_str = day.isoformat()
        logged = [entry for entry in history if entry.get('date') == day_str]
        if logged:
            try:
                recommendations = build_strength_recommendations(
                    planned.get('detail', ''), history, before_date=day_str)
                if not recommendations:
                    recommendations = build_default_recommendations(
                        history, before_date=day_str, limit=6)
            except (TypeError, ValueError):
                recommendations = []
            analysis = session_analysis.analyze_strength(logged, recommendations)
            analysis['discipline'] = 'strength'
            analysis['headline'] = session_analysis.headline_for(analysis)
            return analysis

        lifts = [a for a in acts
                 if (a.get('activityType') or {}).get('typeKey', '') in lift_types]
        if lifts:
            act = lifts[0]
            dur_min = round((act.get('duration') or 0) / 60)
            return {
                'discipline': 'strength',
                'activityId': act.get('activityId') or act.get('id'),
                'activityName': act.get('activityName') or 'Styrketräning',
                'durationMin': dur_min,
                'avgHr': act.get('averageHR'),
                'headline': f"Styrkepass {dur_min} min genomfört",
            }
        return None

    return None


def match_activities_to_plan(days_back=7, user_id=1, username=None):
    """
    Jämför Garmin-aktiviteter mot planerade pass de senaste N dagarna.
    Markerar pass som completed eller missed. Re-utvärderar även 'missed'
    (om en aktivitet synkats i efterhand) men rör aldrig skipped/rescheduled.
    Idag hoppas över eftersom dagen inte är slut. Körs efter varje synk.

    Endast löppass och cykelpass (samt styrka för styrkepass) räknas som
    att ett schemalagt pass är genomfört. Promenader, simning, vardagsmotion
    räknas inte mot planerade löp-/cykelpass.
    """
    today = date.today()
    run_types  = {'running', 'track_running', 'treadmill_running', 'trail_running', 'virtual_run', 'street_running', 'obstacle_course_racing'}
    bike_types = {'cycling', 'road_biking', 'gravel_cycling', 'indoor_cycling', 'mountain_biking', 'virtual_ride', 'e_biking', 'cyclocross', 'bmx'}
    lift_types = {'strength_training', 'fitness_equipment', 'weight_training'}

    lactate_hr = _latest_lactate_hr(user_id)
    judged_new = False
    try:
        strength_history = _strength_progression_history(user_id)
    except Exception as e:
        print('Styrkehistorik kunde inte läsas:', e)
        strength_history = []

    with db() as conn:
        for i in range(0, days_back + 1):
            day = today - timedelta(days=i)
            wk, dw = _iso_week_dow(day)
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Redan genomförda pass tas med när de saknar utvärdering, så
                # att analysen kan fyllas i i efterhand. Statusen rörs inte.
                cur.execute('''SELECT * FROM plan_sessions
                    WHERE week = %s AND dow = %s AND user_id = %s
                      AND (status IN ('planned','missed','skipped')
                           OR (status = 'completed' AND execution IS NULL))''',
                    (wk, dw, user_id))
                planned = cur.fetchall()
                if not planned:
                    continue
                cur.execute('''SELECT raw FROM activities
                    WHERE date >= %s AND date < %s AND user_id = %s''',
                    (day.isoformat(), (day + timedelta(days=1)).isoformat(), user_id))
                acts = [r['raw'] for r in cur.fetchall()]

            did_run  = any((a.get('activityType') or {}).get('typeKey', '') in run_types for a in acts)
            did_bike = any((a.get('activityType') or {}).get('typeKey', '') in bike_types for a in acts)
            did_lift = any((a.get('activityType') or {}).get('typeKey', '') in lift_types for a in acts) or any(entry.get('date') == day.isoformat() for entry in strength_history)

            with conn.cursor() as cur:
                for p in planned:
                    if p['status'] == 'completed':
                        new_status = 'completed'
                    else:
                        p_type = str(p.get('type') or '').lower()
                        if p_type in ('run', 'easy', 'race', 'interval', 'threshold', 'long'):
                            completed = did_run
                        elif p_type in ('bike', 'cycling'):
                            completed = did_bike
                        elif p_type in ('lift', 'strength'):
                            completed = did_lift
                        elif p_type == 'rest':
                            completed = True  # vilodag räknas alltid som genomförd
                        else:
                            completed = False

                        if completed:
                            new_status = 'completed'
                        elif i == 0:
                            continue
                        elif p['status'] == 'skipped':
                            continue
                        else:
                            new_status = 'missed'
                    if new_status != p['status']:
                        cur.execute('''UPDATE plan_sessions SET status = %s, modified_at = %s
                            WHERE id = %s AND user_id = %s''', (new_status, time.time(), p['id'], user_id))

                    if new_status == 'completed' and not p.get('execution'):
                        try:
                            execution = _build_session_execution(
                                p, acts, day, user_id, username=username,
                                strength_history=strength_history, lactate_hr=lactate_hr)
                        except Exception as e:
                            print(f"Passutvärdering misslyckades för pass {p['id']}:", e)
                            execution = None
                        if execution:
                            cur.execute('''UPDATE plan_sessions SET execution = %s
                                WHERE id = %s AND user_id = %s''',
                                (psycopg2.extras.Json(execution), p['id'], user_id))
                            judged_new = judged_new or bool(pace_adapt.judge(execution))
        conn.commit()
    if judged_new:
        # Passet är bedömt: nästa kvalitetspass skärps eller lättas (pace_adapt).
        _progress_upcoming_safe(user_id)
    print(f'Activity matching complete (last {days_back} days)')


def _parse_garmin_epoch(value, assume_utc=False):
    """Return epoch seconds for Garmin timestamps in numeric or string form."""
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        # Garmin payloads can use either seconds or milliseconds.
        return float(value) / 1000.0 if value > 100000000000 else float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.replace('.', '', 1).isdigit():
            return _parse_garmin_epoch(float(text), assume_utc=assume_utc)
        try:
            normalized = text.replace('Z', '+00:00')
            dt = datetime.fromisoformat(normalized)
            if dt.tzinfo is None and assume_utc:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def _activity_local_date(raw):
    for key in ('startTimeLocal', 'startTimeGMT', 'calendarDate'):
        val = raw.get(key)
        if val:
            return str(val)[:10]
    return None


def _activity_start_epoch(raw):
    return (
        _parse_garmin_epoch(raw.get('startTimeLocal')) or
        _parse_garmin_epoch(raw.get('beginTimestamp'), assume_utc=True) or
        _parse_garmin_epoch(raw.get('startTimeGMT'), assume_utc=True)
    )


def link_manual_exercises_to_activity(session_id, user_id):
    """Attach date-keyed exercises to one concrete Garmin strength activity.
    Strikt per användare — både aktiviteten och övningarna måste ägas av user_id."""
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT raw FROM activities WHERE id=%s AND type = ANY(%s) AND user_id=%s",
                        (session_id, list(STRENGTH_TYPES), user_id))
            row = cur.fetchone()
            if not row:
                return 0
            local = _activity_local_date(row[0])
            if not local:
                return 0
            cur.execute("UPDATE strength_exercises SET session_id=%s WHERE session_id=%s AND user_id=%s",
                        (str(session_id), local, user_id))
            linked = cur.rowcount
        conn.commit()
    if linked:
        print(f'Strength: länkade {linked} manuella övningar till Garmin-pass {session_id}')
    return linked


def link_manual_exercises_to_activities(user_id):
    """Koppla manuellt loggade övningar (sparade under datum-nyckel 'YYYY-MM-DD' i
    Today's workout) till Garmin-styrkepasset som laddats upp samma dag, så de hamnar
    på rätt aktivitet i historiken. Vid flera pass samma dag väljs det som ligger
    närmast övningarnas loggtid. Idempotent — när raderna fått aktivitets-id rörs de ej.
    Strikt per användare så att en användares loggar aldrig länkas till en annans pass."""
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(r"""
                SELECT session_id, avg(created_at)
                FROM strength_exercises
                WHERE session_id ~ '^\d{4}-\d{2}-\d{2}$' AND user_id = %s
                GROUP BY session_id
            """, (user_id,))
            date_rows = cur.fetchall()
            date_keys = [r[0] for r in date_rows]
            if not date_keys:
                return
            cur.execute("SELECT id, raw FROM activities WHERE type = ANY(%s) AND user_id=%s",
                        (list(STRENGTH_TYPES), user_id))
            strength = cur.fetchall()
    if not strength:
        return
    by_date = {}
    for aid, raw in strength:
        local = _activity_local_date(raw)
        if not local:
            continue
        by_date.setdefault(local, []).append((str(aid), _activity_start_epoch(raw)))

    linked = 0
    with db() as conn:
        with conn.cursor() as cur:
            for dk, avg_created in date_rows:
                cands = by_date.get(dk)
                if not cands:
                    continue  # inget Garmin-pass den dagen än → vänta
                if any(c[1] is not None for c in cands) and avg_created is not None:
                    best = min(cands, key=lambda c: abs((c[1] or 0) - float(avg_created)) if c[1] else float('inf'))
                else:
                    best = cands[0]
                cur.execute("UPDATE strength_exercises SET session_id=%s WHERE session_id=%s AND user_id=%s",
                            (best[0], dk, user_id))
                linked += cur.rowcount
        conn.commit()
    if linked:
        print(f'Strength: länkade {linked} manuella övningar till Garmin-pass')


# ─────────────────────────────────────────────
# BELASTNING (STRAIN) OCH PASSOMDÖMEN
# ─────────────────────────────────────────────
# Garmins råa träningsbelastning säger ingenting i sig — 180 är en hård dag för
# en löpare och en tisdag för en annan. Allt här vägs därför mot personens egen
# kroniska belastning. Se strain_analysis.py för själva matten.

def _recent_activities(user_id, days=30):
    """Aktiviteter från de senaste dygnen, i det format strain_analysis vill ha."""
    start = (date.today() - timedelta(days=days)).isoformat()
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT id, name, date, type, distance, raw
                FROM activities WHERE date >= %s AND user_id=%s ORDER BY date''',
                        (start, user_id))
            return [dict(row) for row in cur.fetchall()]


def _load_context(user_id):
    """Kronisk belastning och ACWR från cachen — ingen extra Garmin-runda i synken."""
    row = get_cache('training_load', user_id)
    payload = (row[0] if row else None) or {}
    return payload.get('chronic'), payload.get('ratio')


def _current_health(user_id):
    """Dagens hälsopayload: cachen, annars färskt från Garmin, sist historiken.

    Synken tömmer cachen var 15:e minut. Utan det live-steget föll allt som
    läser beredskapen i bakgrunden tillbaka på health_history medan sidan
    själv hämtade färskt — två olika underlag och två olika CNS samma dag.
    Den live-hämtade payloaden cachas, så nästa läsare slipper Garmin-rundan."""
    row = get_cache('health', user_id)
    health = (row[0] if row else None) or {}
    if has_health_payload(health):
        return health
    username = _strava_username_for_user_id(user_id)
    if username and _garmin_connected(username):
        try:
            health = _fetch_live_health(user_id, username) or {}
            if has_health_payload(health):
                return health
        except Exception as e:
            print('Kunde inte hämta färsk hälsodata:', e)
    return latest_health_snapshot(user_id, date.today().isoformat()) or {}


def _recent_recovery(user_id):
    """CNS-beredskapen, sömnlängden och natten siffrorna kommer från.

    Samma underlag som sidan via _current_health(): hälsocachen, annars färskt
    från Garmin, sist den senaste sparade natten. health_history.readiness och
    hrv_component fylls bara när dagens rad skrivs från den live-hämtade
    payloaden — collect_health_history lämnar dem NULL för äldre dagar.

    Datumet följer med eftersom Garmin publicerar dagens sömn först en stund
    efter uppvaknandet. Fram till dess är siffrorna gårdagens, och den som
    presenterar dem som 'i natt' talar osanning."""
    try:
        health = _current_health(user_id)
        if not health:
            return None, None, None
        sleep_sec = (health.get('sleep') or {}).get('totalSec')
        return (_cns_score_from_health(health),
                round(sleep_sec / 3600, 2) if sleep_sec else None,
                health_sleep_source_date(health))
    except Exception as e:
        print('Kunde inte läsa återhämtningsdata:', e)
        return None, None, None


def _adaptive_health_context(user_id):
    """Färska dagsvärden plus en robust personlig 28-dagarsbaslinje."""
    today = date.today()
    health = _current_health(user_id)

    sleep = health.get('sleep') or {}
    hrv = health.get('hrv') or {}
    resting_hr = health.get('restingHR') or {}
    sleep_sec = sleep.get('totalSec')
    baseline = {'hrv': None, 'resting_hr': None, 'sleep_hours': None}
    try:
        with db() as conn:
            with conn.cursor() as cur:
                # health_history.date är TEXT (ISO-datum), inte DATE. Ett
                # date-objekt här ger "operator does not exist: text >= date"
                # och baslinjen faller tyst bort ur coachens underlag.
                cur.execute('''SELECT AVG(hrv_avg), AVG(resting_hr), AVG(sleep_hours)
                    FROM health_history
                    WHERE user_id=%s AND date >= %s AND date < %s''',
                    (user_id, (today - timedelta(days=28)).isoformat(), today.isoformat()))
                values = cur.fetchone() or (None, None, None)
        baseline = {
            'hrv': float(values[0]) if values[0] is not None else None,
            'resting_hr': float(values[1]) if values[1] is not None else None,
            'sleep_hours': float(values[2]) if values[2] is not None else None,
        }
    except Exception:
        logger.exception('Adaptive health baseline failed', extra={
            'event': 'adaptive.baseline_failed', 'user_id': user_id})

    return {
        'sleep_hours': round(float(sleep_sec) / 3600, 2) if sleep_sec else None,
        'sleep_stale': health_sleep_is_fallback(health),
        'sleep_source_date': health_sleep_source_date(health),
        'readiness': (health.get('readiness') or {}).get('score'),
        'hrv': hrv.get('lastNightAvg'),
        'hrv_baseline': hrv.get('weeklyAvg') or baseline['hrv'],
        'resting_hr': resting_hr.get('value'),
        'resting_hr_baseline': resting_hr.get('sevenDayAvg') or baseline['resting_hr'],
        'baseline_days': 28,
    }


def _adaptive_today_session(user_id):
    today = date.today()
    week, dow = _iso_week_dow(today)
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT id,week,dow,type,km,title,detail,status
                FROM plan_sessions
                WHERE user_id=%s AND week=%s AND dow=%s AND status='planned'
                ORDER BY id DESC LIMIT 1''', (user_id, week, dow))
            row = cur.fetchone()
    if not row:
        return None
    result = dict(row)
    result['km'] = float(result['km']) if result.get('km') is not None else None
    result['kind'] = session_analysis.classify_session(result)
    result['is_quality'] = result['kind'] in ('threshold', 'interval', 'race')
    if result.get('km'):
        pace_minutes = 7 if result['kind'] in ('easy', 'long') else 6
        result['estimated_minutes'] = max(20, round(result['km'] * pace_minutes))
    elif result.get('type') in ('lift', 'strength'):
        result['estimated_minutes'] = 60
    else:
        result['estimated_minutes'] = 45
    return result


def build_adaptive_snapshot(user_id):
    """Bygg samma strukturerade underlag varje gång, så beslut kan spelas om."""
    today = date.today()
    activities = _recent_activities(user_id, days=30)
    chronic, ratio = _load_context(user_id)
    reference = strain_analysis.reference_load(activities, today=today, chronic=chronic)
    series = strain_analysis.strain_series(activities, today=today, days=4, reference=reference)
    past_three = series[:-1]
    hard_days = sum(1 for point in past_three if point.get('strain', 0) >= strain_analysis.HIGH_STRAIN)
    return {
        'date': today.isoformat(),
        'session': _adaptive_today_session(user_id),
        'health': _adaptive_health_context(user_id),
        'checkin': ADAPTIVE_PLAN_STORE.get_checkin(user_id, today),
        # Gårdagens val sparas som förklarande kontext. Motorn dubbelräknar dem
        # inte mot dagens HRV/sömn innan personens egna samband har validerats.
        'lifestyle': LIFESTYLE_STORE.get(user_id, today - timedelta(days=1)),
        'recent_feedback': _recent_activity_feedback(user_id, days=14, limit=5),
        'load': {
            'hard_days_last_3': hard_days,
            'chronic': chronic,
            # Kvoten visas bara som kontext; beslutsmotorn använder den inte som
            # en fristående skaderisk eftersom det saknar vetenskapligt stöd.
            'acute_chronic_ratio': ratio,
            'reference_load': reference,
        },
    }


def generate_adaptive_decision(user_id):
    snapshot = build_adaptive_snapshot(user_id)
    decision = evaluate_adaptive_plan(snapshot)
    stored = ADAPTIVE_PLAN_STORE.save_decision(
        user_id, snapshot['date'], snapshot, decision)
    return {
        'mode': 'live',
        'decisionId': stored['id'],
        'decision': decision,
        'checkin': snapshot['checkin'],
        'lastEvaluatedAt': stored['created_at'],
    }


def generate_coach_briefing(session, health=None, readiness=None, pace_anchor=None):
    """Genererar en strukturerad, handfast och motiverande coachningsbriefing inför dagens pass."""
    if not session:
        return {
            'purpose': 'Aktiv återhämtning och vila för muskeluppbyggnad och nervsystem.',
            'execution': 'Ingen schemalagd träning idag. Njut av vilodagen eller ta en lugn promenad och stretcha lätt.',
            'rpe': 'RPE 1–2/10 (vila)',
            'tips': 'Prioritera bra näring, god sömn och hydrering inför kommande träningspass.',
            'fueling': 'Normal näringsrik kost och ordentligt med vätska.',
        }

    name = session.get('name') or session.get('title') or 'Dagens pass'
    detail = (session.get('detail') or session.get('description') or '').strip()
    km = session.get('km') or session.get('distance')
    kind = str(session.get('kind') or session.get('type') or '').lower()
    full_text = f"{name} {detail}".lower()

    # Hämta måltempon från ankare om de inte redan står i passets detalj
    anchor = (pace_anchor or {}).get('anchor') or {}
    lt_sec = anchor.get('ltPaceSec')
    easy_sec = anchor.get('easyPaceSec')

    def _fmt(s):
        if not s: return None
        m, sec = divmod(int(round(s)), 60)
        return f"{m}:{sec:02d}/km"

    lt_str = _fmt(lt_sec) or "3:55–4:05/km"
    easy_str = _fmt(easy_sec) or "4:50–5:15/km"
    # Med VDOT kommer tempona från Daniels zoner i stället för fasta gissningar.
    zones = ((pace_anchor or {}).get('vdot') or {}).get('paces') or {}
    if zones.get('T'):
        lt_str = zones['T']['text']
    if zones.get('E'):
        easy_str = zones['E']['text']

    # Analysera passets karaktär
    is_short_intervals = any(x in full_text for x in ('200m', '300m', '400m', '500m', '600m', '800m'))
    is_long_intervals = any(x in full_text for x in ('1000m', '1500m', '2000m', '3000m', 'tusingar', 'tröskel', 'threshold', 'tempo'))
    is_interval = is_short_intervals or is_long_intervals or 'intervall' in full_text or 'fartlek' in full_text or kind in ('interval', 'threshold')
    is_long_run = 'långpass' in full_text or (km and km >= 14) or kind == 'long'
    is_strength = 'styrka' in full_text or 'gym' in full_text or 'lift' in full_text or kind in ('lift', 'strength')
    is_recovery = 'återhämtning' in full_text or 'vila' in full_text or 'lätt' in full_text or kind in ('easy', 'rest')

    # 1. Utförande & Fart: Synka 100% med passets faktiska detaljer och planerade tempon
    if detail:
        execution = detail
        if not execution.endswith('.'):
            execution += '.'
    elif is_interval:
        execution = f"15 min uppvärmning (Zon 1–2) + 3 korta stegringslopp. Huvuddel i tröskeltempo ({lt_str}). 10 min lugn nedjogg."
    elif is_long_run:
        execution = f"Löpning i lugnt och kontrollerat Zon 2-tempo ({easy_str}). Jämn ansträngning hela vägen."
    elif is_strength:
        execution = "Styrketräning med fokus på knäböj, utfall, enbens marklyft, tåhävningar och core-planka. 3–4 set med god form."
    else:
        execution = f"Genomför passet med kontrollerad ansträngning i behagligt distanstempo ({easy_str})."

    # 2. Syfte, RPE och Coachtips
    if is_short_intervals:
        purpose = "Maximal syreupptagningsförmåga (VO2max), snabbhet, anaerob kapacitet och löpekonomi i hög fart."
        rpe = "RPE 8–9/10 (mycket ansträngande – hög hastighet)"
        tips = "Gå inte ut för hårt på de första repetitionerna. Håll jämn fart genom alla repetitioner och utnyttja vilan för att återhämta pulsen."
        fueling = "Lätt kolhydratmellanmål (t.ex. banan/havregrynsgröt) 1.5–2h innan passet. Drick 4–5 dl vatten."
    elif is_long_intervals:
        purpose = "Höja din laktattröskel (LT2) och träna kroppen på att transportera bort mjölksyra i tävlingsfart."
        rpe = "RPE 7.5–8.5/10 (kontrollerat ansträngande – inte maxning)"
        tips = "Fokusera på avslappnad överkropp och hög stegfrekvens (175–182 spm). Sista repet ska gå minst lika snabbt som det första."
        fueling = "Lätt kolhydratmellanmål 1.5–2h innan passet. Drick 4–5 dl vätska med elektrolyter."
    elif is_long_run:
        purpose = "Utveckla aerob bas, mitokondrietäthet och fettförbränningseffektivitet under längre duration."
        rpe = "RPE 5–6/10 (konversationstempo – obehindrad andning)"
        tips = "Var disciplinerad i backar och motlut så att pulsen inte rusar in i tröskelzon. Sänk farten vid behov."
        fueling = "Ta med vätska och 1 gel per 40–45 min om passet överstiger 75 minuter. Drick regelbundet."
    elif is_strength:
        purpose = "Stärka höftstabilitet, sätesmuskulatur, bål och fotleder för explosivt frånskjut och skadefrihet."
        rpe = "RPE 7/10 (kvalitet och kontroll, undvik failure)"
        tips = "Styrketräning för löpare handlar om kraftöverföring och ledstabilitet. Prioritera teknik framför tunga vikter."
        fueling = "Inta protein (20–30g) och kolhydrater inom 45 min efter passet för snabb återhämtning."
    elif is_recovery:
        purpose = "Aktiv återhämtning, öka kapillärblodflödet till musklerna och rensa slaggprodukter i Zon 1–2."
        rpe = "RPE 3–4/10 (mycket lätt)"
        tips = "Släpp alla krav på fart – låt pulsen och känslan styra helt. Känns det tungt, sakta ner ytterligare."
        fueling = "Bra hydrering under dagen och näringsrik mat."
    else:
        purpose = "Upprätthålla träningskontinuitet och bygga grundläggande aerob kapacitet."
        rpe = "RPE 5–6/10 (medelansträngande)"
        tips = "Tänk på stolt hållning och att landa med foten under kroppens tyngdpunkt."
        fueling = "Vanlig måltidsordning och bra vätskebalans."

    return {
        'purpose': purpose,
        'execution': execution,
        'rpe': rpe,
        'tips': tips,
        'fueling': fueling,
    }


# Rubriker per åtgärd. Motorn skriver redan en mening själv, men den är
# formulerad som ett förslag ("Flytta kvalitetspasset"). När motorn är dagens
# enda domare ska rubriken vara ett besked, inte ett förslag bland flera.
_TODAY_TONE = {
    'keep':       ('Kör dagens pass', 'good'),
    'reduce':     ('Lätta på dagens pass', 'warn'),
    'reschedule': ('Flytta dagens kvalitetspass', 'warn'),
    'rest':       ('Vila i dag', 'bad'),
    'no_session': ('Ingen träning planerad', 'neutral'),
}


@app.get('/api/today')
def today_view():
    """Dagens enda besked.

    Hela Idag-vyn läser det här svaret. Det är själva poängen: så länge varje
    kort räknade fram sin egen bedömning kunde de säga emot varandra, och det
    gjorde de. Beredskapstalet, beslutet och skälen kommer nu ur samma
    utvärdering, så det finns inget sätt för dem att glida isär.
    """
    try:
        adaptive = generate_adaptive_decision(uid())
    except Exception as exc:
        return _server_error(exc, 'today.evaluate_failed',
                             message='Dagens besked kunde inte räknas ut.')

    decision = adaptive.get('decision') or {}
    action = decision.get('action') or 'no_session'
    fallback_headline, tone = _TODAY_TONE.get(action, (decision.get('headline'), 'neutral'))

    readiness = None
    health = None
    try:
        today_str = date.today().isoformat()
        cached = get_cache('health', uid())
        if cached and isinstance(cached[0], dict) and (cached[0].get('cns') or {}).get('source') == 'trainyze':
            health = cached[0]
        else:
            health = latest_health_snapshot(uid(), today_str) or {}
            if not APP_TESTING and health:
                sl = health.get('sleep') or {}
                sh = round(sl['totalSec'] / 3600, 2) if sl.get('totalSec') else None
                _, t_cns = _compute_trainyze_sleep_and_cns(
                    uid(),
                    today_str,
                    sleep_hours=sh,
                    deep_pct=sl.get('deepPct') if sh else None,
                    rem_pct=sl.get('remPct') if sh else None,
                    hrv_avg=(health.get('hrv') or {}).get('lastNightAvg'),
                    resting_hr=(health.get('restingHR') or {}).get('value'),
                )
                if t_cns.get('score') is not None:
                    health['cns'] = t_cns
        readiness = _cns_score_from_health(health)
    except Exception:
        logger.warning('today: beredskap kunde inte läsas',
                       extra={'event': 'today.readiness_failed'})

    pace_ctx = None
    try:
        pace_ctx = _pace_context(uid())
    except Exception:
        pass

    session = decision.get('session')
    briefing = generate_coach_briefing(session, health, readiness, pace_ctx)

    return jsonify({
        'date': decision.get('date'),
        'mode': adaptive.get('mode'),
        'action': action,
        'tone': tone,
        'headline': decision.get('headline') or fallback_headline,
        'summary': fallback_headline,
        'detail': decision.get('detail'),
        'reasons': decision.get('reasons') or [],
        'signals': decision.get('signals') or [],
        'warnings': decision.get('warnings') or [],
        'confidence': decision.get('confidence'),
        'dataQuality': decision.get('dataQuality'),
        'session': decision.get('session'),
        'proposedChange': decision.get('proposedChange'),
        'option': decision.get('option'),
        'readiness': readiness,
        'checkin': adaptive.get('checkin') or {},
        'decisionId': adaptive.get('decisionId'),
        'lastEvaluatedAt': adaptive.get('lastEvaluatedAt'),
        'coachBriefing': briefing,
    })


@app.get('/api/adaptive-plan/today')
def adaptive_plan_today():
    try:
        return jsonify(generate_adaptive_decision(uid()))
    except Exception as exc:
        return _server_error(exc, 'adaptive.evaluate_failed',
                             message='Dagens anpassning kunde inte räknas ut.')


@app.post('/api/adaptive-plan/checkin')
def adaptive_plan_checkin():
    try:
        ADAPTIVE_PLAN_STORE.save_checkin(uid(), date.today(), request.json or {})
        return jsonify({'ok': True, **generate_adaptive_decision(uid())})
    except (TypeError, ValueError) as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return _server_error(exc, 'adaptive.checkin_failed',
                             message='Incheckningen kunde inte sparas.')


def _lifestyle_date(raw=None):
    if not raw:
        return date.today() - timedelta(days=1)
    try:
        value = date.fromisoformat(str(raw))
    except ValueError as exc:
        raise ValueError('Ogiltigt datum.') from exc
    if value > date.today() or value < date.today() - timedelta(days=365):
        raise ValueError('Datumet måste ligga inom de senaste 365 dagarna.')
    return value


def _lifestyle_insights(user_id):
    since = date.today() - timedelta(days=90)
    return analyze_impacts(LIFESTYLE_STORE.rows_with_outcomes(user_id, since))


@app.get('/api/lifestyle')
def lifestyle_get():
    try:
        log_date = _lifestyle_date(request.args.get('date'))
        return jsonify({'date': log_date.isoformat(),
                        'entry': LIFESTYLE_STORE.get(uid(), log_date),
                        'insights': _lifestyle_insights(uid())})
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return _server_error(exc, 'lifestyle.load_failed',
                             message='Livsstilsloggen kunde inte laddas.')


@app.post('/api/lifestyle')
def lifestyle_save():
    try:
        payload = request.json or {}
        log_date = _lifestyle_date(payload.get('date'))
        entry = LIFESTYLE_STORE.save(uid(), log_date, payload)
        return jsonify({'ok': True, 'date': log_date.isoformat(), 'entry': entry,
                        'insights': _lifestyle_insights(uid())})
    except (TypeError, ValueError) as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return _server_error(exc, 'lifestyle.save_failed',
                             message='Livsstilsloggen kunde inte sparas.')


def _deleted_activity_ids(user_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT activity_id FROM deleted_activities WHERE user_id=%s', (user_id,))
            return {row[0] for row in cur.fetchall()}


def _without_deleted(activities, user_id):
    """Passen utan dem atleten har tagit bort. Går databasen inte att läsa
    visas allt hellre än inget."""
    if not activities:
        return activities
    try:
        deleted = _deleted_activity_ids(user_id)
    except Exception:
        logger.exception('Deleted activities unavailable', extra={
            'event': 'activity.deleted_lookup_failed', 'user_id': user_id})
        return activities
    if not deleted:
        return activities
    deleted = {str(i) for i in deleted}
    return [a for a in activities if str(a.get('activityId') or a.get('id')) not in deleted]


def _unseen_activity_ids(activities, user_id):
    """Vilka av de hämtade passen vi inte har sett förut."""
    ids = [a.get('activityId') for a in activities or [] if a.get('activityId')]
    if not ids:
        return set()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT id FROM activities WHERE user_id=%s AND id = ANY(%s)',
                        (user_id, ids))
            known = {row[0] for row in cur.fetchall()}
    return {i for i in ids if i not in known}


def ingest_activities(activities, user_id=1, announce=True):
    """Spara Garmin-pass och behandla nya pass i samma atomära arbetsflöde.

    Tidigare sparade flera vyer aktiviteter direkt. Då hann nästa synk se dem
    som gamla och notifieringen försvann. All Garmin-import går nu genom denna
    enda ingång, oavsett om den startades av schemat eller av användaren.
    """
    activities = _without_deleted(activities or [], user_id)
    try:
        fresh_ids = _unseen_activity_ids(activities, user_id)
    except Exception as exc:
        logger.exception('Could not identify new activities', extra={
            'event': 'activity.ingest_detection_failed', 'user_id': user_id})
        fresh_ids = set()
    save_activities(activities, user_id)
    if not fresh_ids:
        return fresh_ids
    if not APP_TESTING and any('run' in str((a.get('activityType') or {}).get('typeKey') or '')
                               for a in activities if a.get('activityId') in fresh_ids):
        try:
            refresh_race_prediction_async(user_id)
        except Exception:
            logger.exception('Race prediction refresh could not start', extra={
                'event': 'race_predictor.refresh_start_failed', 'user_id': user_id})
    try:
        record_session_verdicts(fresh_ids, user_id)
    except Exception:
        logger.exception('Activity verdict failed', extra={
            'event': 'activity.verdict_failed', 'user_id': user_id})
    if announce:
        try:
            delivered = notify_new_activities(fresh_ids, user_id)
            logger.info('New activity notification handled', extra={
                'event': 'push.activity_synced', 'user_id': user_id,
                'activities': len(fresh_ids), 'delivered': delivered})
        except Exception:
            logger.exception('Activity notification failed', extra={
                'event': 'push.activity_failed', 'user_id': user_id})
    return fresh_ids


# Ett pass som dyker upp tre dagar sent behover ingen notis - da har du redan
# levt vidare. Fonstret ar snavare an for omdomena av just den anledningen.
ACTIVITY_PUSH_MAX_AGE_HOURS = float(config.get('ACTIVITY_PUSH_MAX_AGE_HOURS', '30'))
ACTIVITY_PUSH_MAX_INDIVIDUAL = 2
GARMIN_SYNC_MINUTES = min(max(int(config.get('GARMIN_SYNC_MINUTES', '15')), 5), 180)


def _activity_started_at(activity):
    """Starttiden som datetime, eller None. Kolumnen ar text ('2026-08-02 17:18:32')."""
    raw = str(activity.get('date') or '')[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _activity_push_line(activity):
    """Kort beskrivning av ett pass: distans och tid, tempo nar det ar en lopning."""
    bits = []
    distance = (activity.get('distance') or 0) / 1000
    raw = activity.get('raw') or {}
    duration = activity.get('duration') or raw.get('duration') or 0
    if distance >= 0.1:
        bits.append(f'{distance:.1f} km'.replace('.', ','))
    if duration:
        minutes = int(duration / 60)
        bits.append(f'{minutes // 60} h {minutes % 60} min' if minutes >= 60
                    else f'{minutes} min')
    if distance >= 0.5 and duration:
        pace = (duration / 60) / distance
        bits.append(f'{int(pace)}:{int((pace % 1) * 60):02d}/km')
    return ' · '.join(bits)


def notify_new_activities(activity_ids, user_id=1):
    """Notis om pass som just synkats in.

    Bara riktigt farska pass, och bara nagra stycken: en backfill eller en
    forsta synk hittar hela historiken, och femtio notiser pa en gang ar ett
    battre satt att fa nagon att sla av notiser an att sla pa dem."""
    if not push_available() or not activity_ids:
        return 0
    wanted = set(activity_ids)
    # Garmin's local timestamps are stored without an offset. Compare them in
    # the same timezone instead of the server's system timezone.
    cutoff = datetime.now(LOCAL_TZ).replace(tzinfo=None) - timedelta(hours=ACTIVITY_PUSH_MAX_AGE_HOURS)
    try:
        candidates = []
        for activity in _recent_activities(user_id, days=3):
            if activity.get('id') not in wanted:
                continue
            started = _activity_started_at(activity)
            if started and started < cutoff:
                continue
            candidates.append(activity)
    except Exception as exc:
        print('passnotis: kunde inte lasa aktiviteter:', exc)
        return 0
    if not candidates:
        return 0

    if len(candidates) > ACTIVITY_PUSH_MAX_INDIVIDUAL:
        total = sum((a.get('distance') or 0) for a in candidates) / 1000
        body = f'{len(candidates)} pass'
        if total >= 0.1:
            body += f', {total:.1f} km totalt'.replace('.', ',')
        send_push(user_id, 'Nya pass synkade', body, url='/', tag='activity-synced')
        return len(candidates)

    sent = 0
    for activity in candidates:
        title = activity.get('name') or 'Nytt pass'
        body = _activity_push_line(activity)
        try:
            verdict = strain_analysis.session_verdict(activity)
            if verdict.get('headline'):
                body = f"{body} · {verdict['headline']}" if body else verdict['headline']
        except Exception as exc:
            print('passnotis: omdome saknas:', exc)
        if not body:
            body = 'Passet finns nu i Trainyze.'
        # Egen tagg per pass sa att tva pass samma dag inte ersatter varandra.
        sent += 1 if send_push(user_id, title, body,
                               url=f'/?activity={activity.get("id")}&source=garmin',
                               tag=f"activity-{activity.get('id')}") else 0
    return sent


def record_session_verdicts(activity_ids, user_id=1, max_age_days=3):
    """Skriv ett omdöme för varje nytt pass från de senaste dygnen.

    Äldre pass som dyker upp vid en första synk hoppas över — ett omdöme om ett
    tre veckor gammalt pass har ingenting att informera. Befintliga omdömen
    skrivs aldrig över; det första skrevs i den kontext som gällde då.
    """
    if not activity_ids:
        return 0
    cutoff = (date.today() - timedelta(days=max_age_days)).isoformat()
    wanted = set(activity_ids)
    activities = [a for a in _recent_activities(user_id, days=max_age_days)
                  if a.get('id') in wanted and str(a.get('date') or '')[:10] >= cutoff
                  and strain_analysis.is_judgeable(a)]
    if not activities:
        return 0

    chronic, acwr = _load_context(user_id)
    readiness, sleep_hours, _ = _recent_recovery(user_id)
    reference = strain_analysis.reference_load(_recent_activities(user_id), chronic=chronic)

    written = 0
    with db() as conn:
        with conn.cursor() as cur:
            for activity in activities:
                try:
                    verdict = strain_analysis.session_verdict(
                        activity, reference=reference, acwr=acwr,
                        readiness=readiness, sleep_hours=sleep_hours)
                    # Hela starttiden sparas, inte bara datumet — annars avgör
                    # insättningsordningen vilket av dagens pass som visas.
                    cur.execute('''INSERT INTO session_verdicts
                        (activity_id, user_id, activity_date, verdict, created_at)
                        VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT (activity_id, user_id) DO NOTHING''',
                        (activity['id'], user_id, str(activity.get('date') or verdict['date'])[:19],
                         json.dumps(verdict), time.time()))
                    written += cur.rowcount
                except Exception as e:
                    print('Passomdöme fel:', e)
        conn.commit()
    if written:
        print(f'Passomdöme: skrev {written} nya')
    return written


@app.get('/api/strain')
def strain_today():
    """Dagens belastning vägd mot vad kroppen normalt tål."""
    try:
        chronic, _ = _load_context(uid())
        readiness, _, _ = _recent_recovery(uid())
        summary = strain_analysis.strain_summary(
            _recent_activities(uid()), readiness=readiness, chronic=chronic)
        return jsonify(summary)
    except Exception as e:
        return _server_error(e, 'strain.failed', message='Belastningen kunde inte beräknas.')


@app.get('/api/session-verdict')
def session_verdicts():
    """De senast bedömda passen, nyast först."""
    try:
        limit = max(1, min(int(request.args.get('limit', 5)), 20))
    except (TypeError, ValueError):
        limit = 5
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT verdict FROM session_verdicts
                    WHERE user_id=%s ORDER BY activity_date DESC, created_at DESC
                    LIMIT %s''', (uid(), limit))
                verdicts = [row[0] for row in cur.fetchall()]
        return jsonify({'verdicts': verdicts, 'latest': verdicts[0] if verdicts else None})
    except Exception as e:
        return _server_error(e, 'session_verdict.failed',
                             message='Passomdömena kunde inte hämtas.')


def run_sync(count=50, username=None, user_id=1):
    """Hämta senaste aktiviteter, spara, rensa cache och matcha mot planen.
    Används av både /api/sync och den återkommande autosynken."""
    if username is None:
        username = list(USERS.keys())[0] if USERS else 'hugo'
    client = get_garmin(username)
    acts = client.get_activities(0, count)
    ingest_activities(acts, user_id)
    try:
        link_manual_exercises_to_activities(user_id)
    except Exception as e:
        print('Strength-länkning fel:', e)
    clear_cache('health', 'analysis', 'training_review', user_id=user_id)
    try:
        match_activities_to_plan(user_id=user_id, username=username)
    except Exception as e:
        print('Matchning efter synk fel:', e)
    try:
        maybe_run_daily_routine(username)
    except Exception as e:
        print('Daglig rutin fel:', e)
    return len(acts)


# ─────────────────────────────────────────────
# AI-JUSTERARE
# ─────────────────────────────────────────────
def _change_to_pin_on_today(changes):
    """Vilken enda ändring som ska tvingas till idag när användaren bett om det.

    Coachen vägrade annars lägga det efterfrågade passet på idag och sköt det
    till en lugnare dag, så begäran behöver en garanti. Men garantin gällde
    tidigare varje ändring i svaret: bad man om ett pass idag flyttades även
    lördagens och söndagens pass hit, hela veckan hamnade på en och samma dag
    och tömdes sedan på 'missed' dagen efter. Det är ett pass användaren ber
    om — resten av omplaneringen är coachens jobb och ska stå kvar som den
    planerats."""
    candidates = [
        change for change in changes or []
        if change.get('action') in ('add', 'modify', 'reschedule')
        and (not change.get('session_id') or change.get('new_title')
             or change.get('new_detail') or change.get('new_km') is not None)
    ]
    if not candidates:
        return None
    # Ett tillagt pass är per definition det som efterfrågades; annars är det
    # coachens första ändring, som prompten ber den lägga först.
    return next((c for c in candidates if c.get('action') == 'add'), candidates[0])


def _requested_rest_offsets(text):
    """Only force rest when the rest instruction and date share a clause."""
    offsets = set()
    for clause in re.split(r'[,;.!?]|\b(?:och|men|sedan)\b', text.lower()):
        if re.search(r'\binte\s+(?:vila|vilar|ha vilodag)\b', clause):
            continue
        if not re.search(r'\b(?:vila|vilodag|vilar|hoppa över|skippa|ingen träning|inte köra)\b', clause):
            continue
        if re.search(r'\b(?:idag|i dag|ikväll|i kväll|dagens)\b', clause):
            offsets.add(0)
        if re.search(r'\b(?:imorgon|i morgon)\b', clause):
            offsets.add(1)
    return offsets


def ai_adjust_plan(user_request=None, history=None):
    """
    Kärnan i planjusteringen som användaren startar via träningsassistenten.
    user_request: valfri fritext från användaren (t.ex. "jag vill gymma idag
    istället för att springa") som prioriteras högt i coachens beslut.
    history: tidigare samtalskontext.
    """
    if not llm_available():
        raise LLMUnavailableError('Ingen AI-leverantör är konfigurerad.')

    today     = date.today()
    iso_week  = plan_calendar.plan_week(today)
    today_dow = today.weekday()
    req_text = (user_request or '').strip()
    history_tail = None
    if not history and '\n\nEarlier in the same conversation' in req_text:
        parts = req_text.split('\n\nEarlier in the same conversation', 1)
        req_text = parts[0].strip()
        history_tail = parts[1].strip()

    req_lower = req_text.lower()
    today_request_text = re.sub(r'\b(?:idag|i dag)\s+är\s+\w+\b', '', req_lower)
    has_today = bool(re.search(r'\b(idag|i dag|ikväll|i kväll|today|tonight)\b', today_request_text))
    has_negation = bool(re.search(r'\b(inte|aldrig|ingen|inget|inga|slipper|vill inte|ska inte|bör inte|skulle inte|not|no|don\'t|dont)\b', req_lower))
    has_rest_intent = bool(re.search(r'\b(vila|vilodag|vilar|vilo|rest|återhämtning|återhämta|återhämrning|semester|börja om|starta om|fram tills måndag|till måndag|pausa|hoppa över)\b', req_lower))
    has_move_away = bool(re.search(r'\b(flytta|skjut|senare|imorgon|tisdag|onsdag|torsdag|fredag|lördag|söndag|måndag)\b', req_lower)) and bool(re.search(r'\b(till|fram till|till på)\b', req_lower))
    has_workout_word = bool(re.search(r'\b(pass|springa|springer|löpning|löpa|styrka|gymma|gym|köra|trän|intervall|intervaller|cykla|passet|milen|z2|zon 2)\b', req_lower))

    explicit_today_request = has_today and has_workout_word and not has_negation and not has_rest_intent and not has_move_away
    requested_rest_offsets = _requested_rest_offsets(req_lower)

    tomorrow = today + timedelta(days=1)
    tomorrow_week = plan_calendar.plan_week(tomorrow)
    tomorrow_dow = tomorrow.weekday()

    try:
        first_uid = uid()
        first_user = uname()
    except Exception:
        first_user = list(USERS.keys())[0] if USERS else 'hugo'
        first_uid  = USERS.get(first_user, {}).get('id', 1)

    # 1. Synka Garmin och hälsodata
    try:
        client = get_garmin(first_user)
        acts = client.get_activities(0, 20)
        ingest_activities(acts, first_uid)
        # Rensa hälso-cache så färsk sömndata hämtas
        clear_cache('health', 'training_load', user_id=first_uid)
    except Exception as e:
        print('AI adjustment: Garmin error', e)

    # 2. Hämta hälsodata
    try:
        client = get_garmin(first_user)
        today_str = today.isoformat()
        sleep     = client.get_sleep_data(today_str)
        readiness = client.get_training_readiness(today_str)
        hrv       = client.get_hrv_data(today_str)
        tl_status = client.get_training_status(today_str)

        s         = sleep.get('dailySleepDTO', {})
        sleep_score = (s.get('sleepScores') or {}).get('overall', {}).get('value')
        deep_pct  = round(s.get('deepSleepSeconds',0) / s.get('sleepTimeSeconds',1) * 100) if s.get('sleepTimeSeconds') else 0
        rem_pct   = round(s.get('remSleepSeconds',0)  / s.get('sleepTimeSeconds',1) * 100) if s.get('sleepTimeSeconds') else 0
        total_h   = round(s.get('sleepTimeSeconds',0) / 3600, 1)
        ready_score = (readiness[0] if readiness else {}).get('score')
        hrv_sum   = hrv.get('hrvSummary', {})
        hrv_avg   = hrv_sum.get('lastNightAvg')
        hrv_weekly = hrv_sum.get('weeklyAvg')
        hrv_pct   = round((hrv_avg / hrv_weekly) * 100) if hrv_weekly and hrv_avg else None

        dev_map   = tl_status.get('mostRecentTrainingStatus',{}).get('latestTrainingStatusData',{})
        dev       = next(iter(dev_map.values()), {})
        acwr_dto  = dev.get('acuteTrainingLoadDTO', {})
        acute     = acwr_dto.get('dailyTrainingLoadAcute')
        chronic   = acwr_dto.get('dailyTrainingLoadChronic')
        acwr      = acwr_dto.get('dailyAcuteChronicWorkloadRatio')
    except Exception as e:
        print('AI adjustment: health data error', e)
        sleep_score = deep_pct = rem_pct = total_h = None
        ready_score = hrv_avg = hrv_weekly = hrv_pct = None
        acute = chronic = acwr = None

    # 3. Hämta missade pass + kommande 14 dagar
    with db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''SELECT * FROM plan_sessions
                WHERE status = 'missed' AND week >= %s AND user_id = %s
                ORDER BY week, dow''', (iso_week - 1, first_uid))
            missed = [dict(r) for r in cur.fetchall()]

            cur.execute('''SELECT * FROM plan_sessions
                WHERE status = 'planned' AND week >= %s AND user_id = %s
                ORDER BY week, dow''', (iso_week, first_uid))
            upcoming = [dict(r) for r in cur.fetchall()]
            upcoming = [s for s in upcoming
                        if today <= _plan_session_date(s, today) <= today + timedelta(days=14)]

            # Genomförd km och load denna vecka
            cur.execute('''SELECT raw FROM activities WHERE date >= %s AND user_id = %s''',
                ((today - timedelta(days=today.weekday())).isoformat(), first_uid))
            week_acts = [r['raw'] for r in cur.fetchall()]

    completed_km   = sum((a.get('distance',0) or 0)/1000 for a in week_acts
                         if any(t in (a.get('activityType',{}).get('typeKey',''))
                                for t in ('running','track_running','treadmill_running','trail_running')))
    completed_load = sum(a.get('activityTrainingLoad',0) or 0 for a in week_acts)

    planned_km = completed_km + sum(float(s.get('km') or 0) for s in upcoming
                                     if s['week'] == iso_week and s['type'] in ('run', 'easy', 'race'))

    # 4. Google Calendar — hämta från cache
    cal_row = get_cache('gcal_events', first_uid)
    gcal_str = ''
    if cal_row:
        upcoming_evs = []
        for ev in (cal_row[0] or []):
            try:
                ev_date = datetime.fromisoformat(ev.get('start','')[:10]).date()
                if today <= ev_date <= today + timedelta(days=14):
                    desc = _plain_calendar_text(ev.get('desc', ''))
                    desc_part = f" — description: {desc}" if desc else ''
                    signals = _calendar_description_signals(ev)
                    signal_part = f" — training impact: {'; '.join(signals)}" if signals else ''
                    upcoming_evs.append(f"- {ev_date}: {ev.get('title','')}{desc_part}{signal_part}")
            except Exception:
                continue
        gcal_str = '\n'.join(upcoming_evs)

    # 5. Bygg AI-prompt
    weekday_sv = ['måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag', 'söndag']

    def _date_for_session(s):
        return plan_calendar.session_date(s['week'], s['dow'])

    def _sess(s):
        session_date = _date_for_session(s)
        return {'id': s['id'], 'date': session_date.isoformat(),
                'weekday_sv': weekday_sv[session_date.weekday()],
                'week': s['week'], 'day': s['dow'], 'type': s['type'],
                'km': s['km'], 'title': s['title'], 'detail': s['detail']}
    missed_json   = json.dumps([_sess(s) for s in missed],   ensure_ascii=False, indent=2) if missed else '(no missed sessions)'
    upcoming_json = json.dumps([_sess(s) for s in upcoming], ensure_ascii=False, indent=2)

    def _compact_strength_recommendation(item):
        previous = None
        if item.get('lastWeight') is not None:
            previous = {
                'date': item.get('lastDate'),
                'sets': item.get('lastSets'),
                'reps': item.get('lastReps'),
                'reps_max': item.get('lastRepsMax'),
                'weight_kg': item.get('lastWeight'),
            }
        return {
            'exercise': item.get('exercise'),
            'prescription': item.get('prescription'),
            'weight_kg': item.get('weight'),
            'confidence': item.get('confidence'),
            'previous': previous,
            'reason': item.get('reason'),
        }

    strength_planner_context = {'upcoming_lift_sessions': [], 'exercise_library_for_new_sessions': []}
    try:
        strength_history = _strength_progression_history(first_uid)
        for session in upcoming:
            if session.get('type') != 'lift':
                continue
            session_day = _plan_session_date(session, today).isoformat()
            recommendations = build_strength_recommendations(
                session.get('detail', ''), strength_history, before_date=session_day
            )
            strength_planner_context['upcoming_lift_sessions'].append({
                'session_id': session['id'],
                'date': session_day,
                'recommendations': [_compact_strength_recommendation(item) for item in recommendations],
            })
        default_recommendations = build_default_recommendations(
            strength_history, before_date=tomorrow.isoformat()
        )
        strength_planner_context['exercise_library_for_new_sessions'] = [
            _compact_strength_recommendation(item) for item in default_recommendations
        ]
    except Exception as exc:
        print('AI adjustment: strength progression context error', exc)
    strength_planner_json = json.dumps(strength_planner_context, ensure_ascii=False, indent=2)

    request_block = ''
    if req_text:
        request_block += f"""

=== RUNNER'S CURRENT REQUEST (HIGH PRIORITY) ===
"{req_text}"
"""
    if history:
        history_lines = []
        for msg in history[-6:]:
            role_label = 'Runner: ' if msg['role'] == 'user' else 'Coach: '
            history_lines.append(role_label + msg['content'][:600].replace('"', "'"))
        request_block += f"""
=== EARLIER CONVERSATION CONTEXT (what the request refers to) ===
""" + "\n".join(history_lines) + "\n"
    elif history_tail:
        request_block += f"""
=== EARLIER CONVERSATION CONTEXT (what the request refers to) ===
{history_tail}
"""

    user_goal_text = _goal_prompt_block(first_uid)
    vdot_block = _vdot_prompt_block(first_uid)
    if vdot_block:
        user_goal_text += ('\nTRAINING PACES (VDOT) — any session you add or rewrite takes its pace '
                           'from these zones:\n' + vdot_block)
    prompt = f"""You are an experienced running coach with deep knowledge of physiology and training planning.
{user_goal_text}
Use the current goal, recent activity and the actual sessions below. Do not assume a fixed season or restart at an old training volume after a break. Always respond in Swedish (svenska). All JSON text fields must be written in Swedish.

TODAY: {today} (week {iso_week}, day {today_dow}, {weekday_sv[today_dow]})
{request_block}
=== RUNNER STATUS ===

Sleep today:
- Score: {sleep_score or 'missing'}/100
- Total: {total_h or 'missing'} h · Deep sleep: {deep_pct or 'missing'}% · REM: {rem_pct or 'missing'}%

Recovery:
- Garmin readiness: {ready_score or 'missing'}/100
- Night HRV: {hrv_avg or 'missing'} ms · Weekly average: {hrv_weekly or 'missing'} ms · Difference: {(str(hrv_pct - 100) + '%') if hrv_pct else 'missing'}

Training load (ACWR):
- Acute: {acute or 'missing'} · Chronic: {chronic or 'missing'} · Ratio: {acwr or 'missing'}
- Reference: <0.8 undertrained, 0.8-1.3 optimal, >1.3 injury risk

Week status W{iso_week}:
- Completed running: {completed_km:.1f} km · Currently scheduled weekly total: {planned_km:.1f} km
- The scheduled total is context, not a target to catch up to after a break. Reduce it when appropriate.
- Completed total load: {round(completed_load)}
{_recent_execution_block(first_uid)}

Execution rules:
- A session marked completed is not automatically a session done well. When easy days were run faster than their target band, the aerobic base is not being built and the next quality session will suffer — consider protecting it by making the following easy day explicitly slower.
- Reps landing under target pace, or fading across the session, mean the prescribed pace is currently too ambitious or recovery is lacking. Adjust the pace target rather than silently repeating it.
- Lifts logged below the calculated target weight mean the progression stalled; note it in coaching_notes.

=== VERIFIED STRENGTH PROGRESSION ===

The prescriptions below are calculated deterministically from completed exercise logs before each session date. Swedish and English aliases for the same exercise have already been merged. Treat these values as the source of truth; do not invent a different weight or percentage.
{strength_planner_json}

Strength rules:
- For an existing lift session, preserve the supplied sets, reps and exact weight recommendation for recognized exercises.
- For a newly added lift session, choose exercises from exercise_library_for_new_sessions when suitable and use those prescriptions.
- When you convert an existing session into a different kind of workout (e.g. a run day becomes a strength day), you MUST set "type" accordingly ("lift" for strength) — the weight recommendation engine only attaches weights to sessions with type "lift". Leave "type" null when the kind of workout is unchanged.
- A null weight means there is no comparable history, a pain warning, or no external weight is needed. Never replace null with a guessed number.
- The dashboard renders these prescriptions in a separate compact block, so do not repeat a long strength history in summary, coaching_notes or reason.

=== SESSIONS THAT NEED A DECISION ===

Missed sessions:
{missed_json}

Upcoming planned sessions, next 14 days:
{upcoming_json}

Google Calendar, next 14 days, affecting recovery and timing:
{gcal_str or '(no events)'}

=== YOUR TASK ===

Analyze the situation as a coach and make the best decisions for the runner's long-term development. You may:

- Add a new session: use this for explicit requests to add training on an empty day, create an extra session, or schedule restart workouts (e.g. starting fresh on Monday)
- Reschedule sessions: provide the new week and day
- Skip sessions: when they do not add value given fatigue, illness, vacation, or requested rest periods
- Modify session content: change distance, pace, type, or structure
- For strength sessions, name each exercise with explicit sets and reps so the progression engine can attach the verified weight
- Combine logic: to both move and rewrite a session, use ONE change with action="reschedule" and the new title/detail/km on it — never two changes for the same session
- Keep sessions unchanged: when that is the right decision

Guidelines for fulfilling the runner's request:
- If the runner asks to apply or schedule a plan discussed in the conversation (e.g. resting/vacation until a specific day like Monday, and restarting training from Monday), apply those exact decisions to the schedule.
- For recovery / vacation / fatigue / travel days: mark scheduled quality/hard sessions on those days with action="skip", or modify them to light Z2/recovery if the runner requested light activity.
- For restart days (e.g. starting fresh on Monday): schedule/add/modify sessions from that day onward as agreed (e.g. 6 km Z2, strength with 2 sets per exercise at 70% load, gradual volume buildup).
- If the runner explicitly asks to train TODAY (and does NOT ask for rest or say 'inte idag'), place the requested workout on today (week {iso_week}, day {today_dow}).
- If the runner says "inte idag", "inga intervaller idag", "vila", or refers to future days (e.g. Monday), do NOT place an intense workout today.
- Avoid stacking more than two hard sessions in a row, including run quality or high-load strength work.
- Keep sessions with status completed or skipped unchanged.

Grounding rules:
- Treat the "Upcoming planned sessions" JSON as the only source of truth for planned workouts. Do not assume a strength/run/rest day exists unless it appears there with its session_id.
- Use the provided date and weekday_sv fields when referring to today, tomorrow, or any moved session. If you are unsure, write the exact date instead of a relative day.
- Every change must reference a real session_id from the JSON, except action="add". Never say a session was moved, shortened, or skipped unless that exact change is present in the changes array.
- Each session_id may appear at most once in changes. A request that touches the same session twice (move it and rewrite it) is still one change.
- A request can span several days at once ("intervals today, move Wednesday's intervals to Friday, easy runs Wednesday and Thursday"). Carry out every part of it: add what is missing, move what was named, and rewrite the days the runner described.
- Never write a strength weight or percentage that conflicts with VERIFIED STRENGTH PROGRESSION. If no verified kg exists, omit kg.
- The summary must describe only applied changes from the changes array. Do not mention "tomorrow", "styrkepass", or "vilodag" unless those exact sessions/dates are affected by a change.

When to ask instead of guessing:
- If the request has more than one reasonable reading, or you would have to invent a detail the runner did not give, set "question" to one short Swedish question and leave "changes" empty. Examples: the runner asks for an easy run on a day that already holds a strength session (replace it or add to it?), names a session that does not exist in the JSON, or asks for two things that cannot both be true for the same session.
- Ask about what is actually unclear, in one sentence, and suggest the most likely alternative so it can be answered with a word. Never ask when the request is clear — then just carry it out.
- Never both ask and change: a question means nothing is written this turn.

Write a concise explanation in coaching_notes before the decisions.

Return ONLY this JSON, with no comments outside it:
{{
  "coaching_notes": "<2-4 Swedish sentences explaining how you interpret the situation and why you chose this approach>",
  "changes": [
    {{
      "session_id": <int or null for add>,
      "action": "add|reschedule|skip|keep|modify",
      "new_week": <int or null>,
      "new_dow": <int 0-6 or null>,
      "type": "<run|easy|race|lift|rest, or null when the kind of workout is unchanged>",
      "new_km": <float or null>,
      "new_title": "<Swedish string or null>",
      "new_detail": "<concise workout instructions only, max 140 characters; for lift sessions include exercise + sets x reps but omit unverified kg; put reasoning in coaching_notes/reason, or null if unchanged>",
      "reason": "<one Swedish sentence explaining this decision>"
    }}
  ],
  "summary": "<one Swedish sentence summarizing today's adjustments>",
  "question": "<one Swedish follow-up question when the request is ambiguous, otherwise null>"
}}"""

    # 6. Validate the complete response before writing anything. Never serve an
    # earlier adjustment as if it were the result of this request.
    #
    # Går förslaget inte igenom får coachen se exakt vad som bröt och svara en
    # gång till. Ett formfel i en i övrigt rimlig omplanering ska inte kosta
    # löparen hela begäran — och det är billigare att låta modellen rätta sig
    # själv än att skicka tillbaka ett felmeddelande till någon som bara bad om
    # att flytta ett pass. Kontrollen är kvar; det är bara antalet försök som
    # ändras, och ingenting skrivs förrän ett förslag faktiskt håller.
    def _propose(correction=None):
        attempt_prompt = prompt if not correction else (
            f"""{prompt}

=== YOUR PREVIOUS ANSWER WAS REJECTED ===
{correction}
Fix exactly that and return the complete JSON again. Keep every decision the
runner asked for; do not fall back to an empty changes array. If the rejection
shows that the request itself has no single right reading, ask instead: set
"question" to one short Swedish question and leave "changes" empty.""")
        raw = call_llm(attempt_prompt, max_tokens=6000, json_mode=True,
                       json_schema=PLAN_CHANGE_SCHEMA).strip()
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw).strip()
        try:
            proposal = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise InvalidPlanChange('AI-svaret kunde inte läsas. Inga pass ändrades.',
                                    reason='svaret var inte JSON') from exc
        validate_proposal(proposal, missed + upcoming, today)
        return proposal

    try:
        result = _propose()
    except InvalidPlanChange as first_attempt:
        reason = str(getattr(first_attempt, 'reason', first_attempt))
        logger.info('Retrying plan change with the rejection explained', extra={
            'event': 'plan.retry_after_rejection', 'detail': reason[:300]})
        result = _propose(reason)

    # Coachen behövde veta mer innan den rör schemat. En fråga och en ändring i
    # samma svar vore motsägelsefullt — löparen skulle få frågan efter att
    # passen redan flyttats — så frågan gäller och ingenting skrivs.
    question = (result.get('question') or '').strip()
    if question:
        if result.get('changes'):
            logger.info('Coach asked before changing the plan', extra={
                'event': 'plan.question_instead_of_change',
                'dropped_changes': len(result['changes'])})
        return {'date': today.isoformat(), 'changes': 0, 'summary': '',
                'coaching_notes': result.get('coaching_notes', ''),
                'question': question, 'user_request': user_request or None}

    # A rest request must also win over a model's "keep" for that day, without
    # throwing away the rest of a multi-day replanning request.
    rest_days = set()
    if 1 in requested_rest_offsets:
        rest_days.add((tomorrow_week, tomorrow_dow))
    if 0 in requested_rest_offsets:
        rest_days.add((iso_week, today_dow))
    for session in upcoming:
        if (session['week'], session['dow']) not in rest_days or session['type'] == 'rest':
            continue
        existing = next((c for c in result['changes'] if c.get('session_id') == session['id']), None)
        if existing and existing['action'] in ('reschedule', 'modify') and (
                existing.get('new_week') is not None and
                (existing['new_week'], existing['new_dow']) not in rest_days):
            continue
        if existing:
            result['changes'].remove(existing)
        result['changes'].append({'session_id': session['id'], 'action': 'skip',
                                  'reason': 'Användaren bad om vila denna dag.'})
    for change in result['changes']:
        if (change['action'] in ('add', 'reschedule', 'modify')
                and (change.get('new_week'), change.get('new_dow')) in rest_days
                and change.get('type') != 'rest'):
            raise InvalidPlanChange('AI-förslaget lade träning på en begärd vilodag. Inga pass ändrades.')

    # 7. Applicera ändringarna på DB
    changes_applied = 0
    applied_actions = []
    pinned_change = _change_to_pin_on_today(result.get('changes', [])) if explicit_today_request else None
    if pinned_change:
        pinned_change['new_week'] = iso_week
        pinned_change['new_dow'] = today_dow
    validate_proposal(result, missed + upcoming, today)
    with db() as conn:
        with conn.cursor() as cur:
            for change in result.get('changes', []):
                sid    = change.get('session_id')
                action = change.get('action')
                if change is pinned_change:
                    change['new_week'] = iso_week
                    change['new_dow'] = today_dow
                    reason = change.get('reason') or ''
                    guard_note = 'Användaren bad uttryckligen om passet idag; därför läggs det på idag trots belastningsvarning.'
                    change['reason'] = (reason + ' ' + guard_note).strip()
                if action == 'keep':
                    continue
                if action == 'add':
                    new_week = change.get('new_week')
                    new_dow  = change.get('new_dow')
                    title    = change.get('new_title')
                    detail   = change.get('new_detail')
                    typ      = change.get('type') or 'easy'
                    km       = change.get('new_km') if change.get('new_km') is not None else 0
                    if new_week and new_dow is not None and title and detail:
                        cur.execute('''INSERT INTO plan_sessions
                            (week, dow, type, km, title, detail, status, original_week, original_dow, ai_note, modified_at, user_id)
                            VALUES (%s,%s,%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s)''',
                            (new_week, new_dow, typ, km, title, detail, new_week, new_dow,
                             change.get('reason',''), time.time(), first_uid))
                        if cur.rowcount != 1:
                            raise InvalidPlanChange('Schemat ändrades under tiden. Försök igen; inga AI-ändringar sparades.')
                        changes_applied += 1
                        applied_actions.append('lades till')
                    continue
                if not sid:
                    continue
                if action == 'skip':
                    cur.execute('''UPDATE plan_sessions
                        SET status='skipped', ai_note=%s, modified_at=%s WHERE id=%s AND status IN ('planned','missed') AND user_id=%s''',
                        (change.get('reason',''), time.time(), sid, first_uid))
                    if cur.rowcount != 1:
                        raise InvalidPlanChange('Schemat ändrades under tiden. Försök igen; inga AI-ändringar sparades.')
                    changes_applied += 1
                    applied_actions.append('markerades som skippat')
                elif action == 'reschedule':
                    new_week = change.get('new_week')
                    new_dow  = change.get('new_dow')
                    if new_week and new_dow is not None:
                        # Tillåt även innehållsuppdatering vid ombokning
                        extra_sets = []
                        extra_vals = []
                        if change.get('new_km') is not None:
                            extra_sets.append('km=%s'); extra_vals.append(change['new_km'])
                        if change.get('new_title'):
                            extra_sets.append('title=%s'); extra_vals.append(change['new_title'])
                        if change.get('new_detail'):
                            extra_sets.append('detail=%s'); extra_vals.append(change['new_detail'])
                        new_type = _valid_session_type(change.get('type'))
                        if new_type:
                            extra_sets.append('type=%s'); extra_vals.append(new_type)
                        extra_sql = (',' + ','.join(extra_sets)) if extra_sets else ''
                        cur.execute(f'''UPDATE plan_sessions
                            SET status='planned', week=%s, dow=%s,
                                ai_note=%s, modified_at=%s{extra_sql} WHERE id=%s AND status IN ('planned','missed') AND user_id=%s''',
                            [new_week, new_dow, change.get('reason',''), time.time()] + extra_vals + [sid, first_uid])
                        if cur.rowcount != 1:
                            raise InvalidPlanChange('Schemat ändrades under tiden. Försök igen; inga AI-ändringar sparades.')
                        changes_applied += 1
                        applied_actions.append('flyttades')
                elif action == 'modify':
                    # Ändra passinnehåll utan att flytta det
                    mod_sets = ['ai_note=%s', 'modified_at=%s']
                    mod_vals = [change.get('reason',''), time.time()]
                    if change.get('new_km') is not None:
                        mod_sets.append('km=%s'); mod_vals.append(change['new_km'])
                    if change.get('new_title'):
                        mod_sets.append('title=%s'); mod_vals.append(change['new_title'])
                    if change.get('new_detail'):
                        mod_sets.append('detail=%s'); mod_vals.append(change['new_detail'])
                    new_type = _valid_session_type(change.get('type'))
                    if new_type:
                        mod_sets.append('type=%s'); mod_vals.append(new_type)
                    if change.get('new_week') is not None and change.get('new_dow') is not None:
                        mod_sets.append('week=%s'); mod_vals.append(change['new_week'])
                        mod_sets.append('dow=%s'); mod_vals.append(change['new_dow'])
                    mod_vals.extend([sid, first_uid])
                    cur.execute(f'''UPDATE plan_sessions
                        SET {','.join(mod_sets)} WHERE id=%s AND status='planned' AND user_id=%s''',
                        mod_vals)
                    if cur.rowcount != 1:
                        raise InvalidPlanChange('Schemat ändrades under tiden. Försök igen; inga AI-ändringar sparades.')
                    changes_applied += 1
                    applied_actions.append('justerades')
        conn.commit()

    if changes_applied:
        action_counts = ', '.join(f"{applied_actions.count(a)} {a}" for a in sorted(set(applied_actions)))
        summary = f"Planen justerad: {action_counts}."
    else:
        summary = 'Inga planändringar gjordes.'
    coaching_notes = result.get('coaching_notes', '')
    print(f'AI adjustment complete: {changes_applied} changes. {summary}')
    if coaching_notes:
        print(f'Coach: {coaching_notes}')
    res_dict = {
        'date': today.isoformat(),
        'changes': changes_applied,
        'summary': summary,
        'coaching_notes': coaching_notes,
        'user_request': user_request or None
    }
    try:
        set_cache('last_plan_adjustment', res_dict, first_uid)
        clear_cache('training_review', 'analysis', user_id=first_uid)
    except Exception as exc:
        logger.warning('Plan saved but cache refresh failed', extra={
            'event': 'plan.cache_failed', 'detail': str(exc)[:200]})
    return res_dict


def manual_adjust_disabled():
    """Trigga AI-justeringen manuellt (t.ex. för testning)."""
    return jsonify({'error': 'Automatic plan coach is disabled'}), 410

def _apply_plan_request(text, history=None):
    """Apply a user-requested plan adjustment for the unified assistant."""
    try:
        user_id = uid()
        username = uname()
    except Exception:
        first_user = list(USERS.keys())[0] if USERS else 'hugo'
        user_id = USERS.get(first_user, {}).get('id', 1)
        username = first_user
    try:
        match_activities_to_plan(user_id=user_id, username=username)
    except Exception as exc:
        logger.warning('Activity matching unavailable before plan change', extra={
            'event': 'plan.match_failed', 'detail': str(exc)[:200]})
    result = ai_adjust_plan(user_request=text, history=history)
    if not isinstance(result, dict) or type(result.get('changes')) is not int:
        raise InvalidPlanChange('Planändringen kunde inte genomföras. Försök igen.')
    return result

@app.get('/api/plan/status')
def plan_status():
    """Senaste AI-justeringens status."""
    return jsonify({'date': None, 'changes': 0, 'summary': '', 'coaching_notes': ''})


# ─────────────────────────────────────────────
# SCHEDULER — synkar Garmin var tredje timme
# ─────────────────────────────────────────────
def _morning_report_text(user_id):
    """Bygg morgonrapportens rubrik och text, eller (None, None) om det saknas underlag.

    Medvetet räknad ur data i stället för genererad av AI: den här körs i
    bakgrundsjobbet, och en notis som ibland uteblir för att kvoten är slut är
    sämre än en som alltid kommer. En låsskärm rymmer heller inte mer än ett par
    rader, så det finns inget utrymme för resonemang — det står kvar i appen."""
    parts = []

    # Sömn och beredskap: hela anledningen till att rapporten väntar på synken.
    sleep_bit = None
    try:
        cns, sleep_h, sleep_date = _recent_recovery(user_id)
        # Rapporten handlar om natten som var. Har den inte synkat är gårdagens
        # siffror inget att skicka till en låsskärm som "sov 3,9 h".
        if sleep_h and sleep_date == date.today().isoformat():
            sleep_bit = f'Sov {sleep_h:.1f} h'.replace('.', ',')
        if cns is not None:
            sleep_bit = (sleep_bit + f', beredskap {cns}/100') if sleep_bit \
                        else f'Beredskap {cns}/100'
    except Exception as exc:
        print('morgonrapport: återhämtning saknas:', exc)
    if sleep_bit:
        parts.append(sleep_bit)

    # Dagens planerade pass.
    today = date.today()
    week, dow = _iso_week_dow(today)
    session_title = None
    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT title, km, type FROM plan_sessions
                    WHERE week=%s AND dow=%s AND user_id=%s ORDER BY id LIMIT 1''',
                    (week, dow, user_id))
                row = cur.fetchone()
        if row:
            title, km, kind = row
            session_title = title
            # Passtitlarna innehåller ofta distansen redan ("Tröskelpass · 10 km").
            # Lägg bara till den när den saknas, annars står den dubbelt.
            if km and 'km' not in title.lower():
                session_title += f' {km:.0f} km'
        else:
            session_title = 'Vilodag'
    except Exception as exc:
        print('morgonrapport: kunde inte läsa planen:', exc)

    # En varning väger tyngre än allt annat och ska stå först.
    warning = None
    try:
        cns_for_strain, _, _ = _recent_recovery(user_id)
        chronic, _ = _load_context(user_id)
        summary = strain_analysis.strain_summary(
            _recent_activities(user_id, days=30), readiness=cns_for_strain, chronic=chronic)
        if summary.get('tone') == 'warn' and summary.get('headline'):
            warning = summary['headline']
    except Exception as exc:
        print('morgonrapport: strain saknas:', exc)

    if warning:
        parts.append(warning)
    if not parts and not session_title:
        return None, None

    headline = session_title or 'God morgon'
    parts.append('Checka in')
    return headline, ' · '.join(parts)


MORNING_REPORT_URL = '/?vy=morgon'


def maybe_send_morning_report(user_id):
    """Skicka dagens morgonrapport en gång, när sömndatan väl finns.

    Kroken sitter i den dagliga rutinen, som redan väntar på att dagens
    hälsodata synkat — därför behövs inget gissat klockslag. Tidsfönstret finns
    ändå: synkar klockan inte förrän på kvällen är en 'morgonrapport' bara
    störande, och då är det bättre att hoppa över dagen."""
    if not push_available():
        return False
    today = date.today().isoformat()
    row = get_cache('morning_report_sent', user_id)
    if row and row[0].get('date') == today:
        return False

    hour = datetime.now(LOCAL_TZ).hour
    if not (MORNING_REPORT_HOURS[0] <= hour < MORNING_REPORT_HOURS[1]):
        # Markera dagen som avklarad ändå, annars smäller den vid nästa synk
        # som råkar hamna innanför fönstret — dagen efter är en ny chans.
        set_cache('morning_report_sent', {'date': today, 'skipped': 'outside_window'}, user_id)
        return False

    # Hälsocachen kan fortfarande ligga kvar på gårdagens natt även när Garmin
    # har dagens. Då är det bättre att låta nästa synk skicka rapporten än att
    # skicka gårdagens siffror — dagen markeras medvetet inte som avklarad.
    _, _, sleep_date = _recent_recovery(user_id)
    if sleep_date and sleep_date != today:
        print('Morgonrapport: hälsodatan är från', sleep_date, '— väntar på i natt')
        return False

    headline, body = _morning_report_text(user_id)
    if not headline:
        return False

    # Appen öppnar dagssammanfattningen (/app/?vy=morgon); webbsidan ignorerar parametern.
    sent = send_push(user_id, headline, body, url=MORNING_REPORT_URL, tag='morning-report')
    set_cache('morning_report_sent', {'date': today, 'devices': sent}, user_id)
    logger.info('Morning report sent', extra={
        'event': 'push.morning_report', 'user_id': user_id, 'devices': sent})
    return bool(sent)


def maybe_run_daily_routine(username=None):
    """Den dagliga rutinen körs EN gång per dag — men först när dagens hälsodata
    faktiskt har synkat. Ingen gissad klockslag, inget 'recovery unavailable'.
    Drivs av autosynken + varje manuell synk, per användare: varje användare med
    Garmin får sin egen historik och sin egen morgonnotis när sömnen är inne."""
    first_user = username or (list(USERS.keys())[0] if USERS else 'hugo')
    first_uid  = USERS.get(first_user, {}).get('id', 1)
    today = date.today().isoformat()
    history_row = get_cache('last_daily_history', first_uid)
    history_done = bool(history_row and history_row[0].get('date') == today)
    report_row = get_cache('morning_report_sent', first_uid)
    report_done = bool(report_row and report_row[0].get('date') == today)
    if history_done and report_done:
        return  # redan klart för idag
    try:
        client = get_garmin(first_user)
        readiness = client.get_training_readiness(today)
        sleep = client.get_sleep_data(today)
    except Exception as e:
        print('Daglig rutin: kunde inte kolla hälsodata', e)
        return
    sleep_ok = bool((sleep.get('dailySleepDTO', {}) or {}).get('sleepTimeSeconds'))
    ready_ok = bool(readiness and (readiness[0] or {}).get('score'))
    if not (sleep_ok or ready_ok):
        print('Daglig rutin: dagens hälsodata inte synkad än — väntar till nästa synk')
        return
    if not history_done:
        print('Daglig rutin: dagens data finns → matchning + historik')
        collect_health_history(username=first_user)
        collect_metric_history(username=first_user)
        clear_cache('insights', user_id=first_uid)
        set_cache('last_daily_history', {'date': today}, first_uid)
    # Historiken maste vara insamlad forst - rapporten laser samma siffror.
    # Beredskapspoängen publiceras före sömnen, så en rapport som skickas på
    # enbart den rapporterar gårdagens natt som i natt. Rapporten får vänta på
    # sömnen; nästa synk inom morgonfönstret tar den istället.
    if report_done:
        return
    if not sleep_ok:
        print('Daglig rutin: dagens sömn har inte synkat än — morgonrapporten väntar')
        return
    try:
        maybe_send_morning_report(first_uid)
    except Exception as e:
        print('Daglig rutin: morgonrapport misslyckades', e)

def auto_sync_job():
    first = next(iter(USERS), None)
    for username, rec in list(USERS.items()):
        if not _garmin_connected(username):
            if _intervals_connected(username):
                try:
                    activities_out = _intervals_activities(username, 120, True)
                    wellness_days = _sync_intervals_wellness(username, 3)
                    print(f'[{datetime.now().strftime("%H:%M")}] Intervals-sync klar '
                          f'({username}): {len(activities_out)} aktiviteter, {wellness_days} hälsodagar')
                except Exception as e:
                    print(f'Intervals-sync fel ({username}):', e)
                continue
            if _strava_connected(username):
                try:
                    activities_out = _strava_activities(username, 120, True)
                    print(f'[{datetime.now().strftime("%H:%M")}] Strava-sync klar '
                          f'({username}): {len(activities_out)} aktiviteter')
                    # Varven hämtas i omgångar; fortsätt tills alla löppass har dem.
                    since = (datetime.now(LOCAL_TZ).date() - timedelta(days=RACE_HISTORY_DAYS)).isoformat()
                    if any(r.get('laps') is None and r.get('avg_hr') and 'treadmill' not in r['type']
                           for r in _strava_race_runs(rec['id'], username, since)):
                        refresh_race_prediction_async(rec['id'], username)
                except Exception as e:
                    print(f'Strava-sync fel ({username}):', e)
            continue
        try:
            n = run_sync(username=username, user_id=rec['id'])
            print(f'[{datetime.now().strftime("%H:%M")}] Auto-sync klar ({username}): {n} aktiviteter')
        except Exception as e:
            print(f'Auto-sync fel ({username}):', e)
        if username != first:
            # Ägarens historik sköts av den dagliga rutinen; övriga backfillas här.
            try:
                collect_health_history(3, username=username)
                collect_metric_history(3, username=username)
            except Exception as e:
                print(f'Auto-sync historik-fel ({username}):', e)

scheduler = None
if BACKGROUND_JOBS:
    scheduler = BackgroundScheduler(timezone='Europe/Stockholm')
    scheduler.add_job(auto_sync_job, 'interval', minutes=GARMIN_SYNC_MINUTES,
                      # APScheduler interprets a naive datetime in its own
                      # timezone. G3's system timezone differs from Stockholm,
                      # so an aware value is required to avoid an hours-long
                      # delay after restart.
                      next_run_time=datetime.now(LOCAL_TZ) + timedelta(seconds=30),
                      coalesce=True, max_instances=1)
    scheduler.add_job(purge_old_sensor_readings, 'interval', hours=24)
    # Söndag kväll, efter helgens pass. Missas den av en omstart tas den
    # igen inom tre timmar; rapporten markeras per vecka och skickas en gång.
    scheduler.add_job(weekly_report_job, 'cron', day_of_week='sun', hour=19, minute=0,
                      misfire_grace_time=3 * 3600, coalesce=True)
    scheduler.start()
    logger.info('Scheduler started', extra={'event': 'scheduler.started'})

# Bootstrappa hälsohistorik + fitness-mätare i bakgrunden (blockerar inte serverstarten)
def _bootstrap_history():
    first_user = list(USERS.keys())[0] if USERS else 'hugo'
    collect_health_history(14, username=first_user)
    collect_metric_history(45, username=first_user)


if BACKGROUND_JOBS:
    threading.Thread(target=_bootstrap_history, daemon=True).start()


# --- Vattensensor (ESP32) ---
# Senast rapporterade tillstånd, för dashboard/felsökning.
_water_state = {'level': None, 'ts': None, 'ac_disabled': False}

@app.post('/api/water')
def water_alert():
    """ESP32 anropar denna. När dunken är FULL aktiveras översvämningsskyddet:
    keepern tvingar AC:n AV varje cykel tills låset släpps manuellt (av/på-knappen).
    Skriver water_lockout=1 + control_enabled=0 (så dashboard-knappen visar AV) och
    ber keepern verkställa direkt så AC:n stängs av med en gång, inte vid nästa poll."""
    token = request.headers.get('x-water-token', '')
    if not token or not WATER_TOKEN or not hmac.compare_digest(token, WATER_TOKEN):
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    level = data.get('level', '')
    _water_state['level'] = level
    _water_state['ts'] = datetime.now(LOCAL_TZ).isoformat()
    if level == 'full':
        try:
            os.makedirs(os.path.dirname(WATER_LOCKOUT_FLAG), exist_ok=True)
            with open(WATER_LOCKOUT_FLAG, 'w') as f:
                f.write('1')
            with open(AC_CONTROL_FLAG, 'w') as f:
                f.write('0')
            _water_state['ac_disabled'] = True
        except Exception as e:
            return _server_error(e, 'water.lockout_failed', extra={'ok': False})
        # Verkställ direkt — vänta inte på keeperns nästa pollcykel.
        try:
            requests.post(f'{AC_KEEPER_URL}/api/control/once', timeout=6)
        except Exception:
            pass  # keepern fångar låset ändå vid nästa cykel
    return jsonify({'ok': True, 'level': level, 'ac_disabled': _water_state['ac_disabled']})

@app.get('/api/water')
def water_status():
    """Visar senaste vattenrapporten (för dashboard/felsökning)."""
    if uid() != 1:
        return jsonify({'available': False, 'error': 'Endast ägaren'}), 403
    return jsonify({'available': True, **_water_state})


PUBLIC_DIR = Path(__file__).resolve().parent / 'public'


def _asset_version():
    """Innehållshash av de statiska filerna, som cache-buster i HTML-sidorna.

    Versionen stod tidigare hårdkodad (`?v=push-1`) och skulle bumpas för hand vid
    varje frontend-ändring. Den 2026-08-04 glömdes det bort: HTML:en är no-cache och
    uppdaterades, men Cloudflare cachar .js/.css på filändelse, så webbläsaren körde
    ny HTML mot gammal app.js och halva klimatsidan stod bara och laddade. En hash
    kan inte glömmas bort.
    """
    digest = hashlib.sha256()
    for name in ('app.js', 'styles.css', 'landing.css', 'landing.js', 'ambient-fibers.js',
                 'app/app.js', 'app/styles.css', 'app/ambient-fibers.js',
                 'app/language.js', 'app/locales/en.json',
                 'app/runner-profile.js', 'app/runner-profile.css',
                 'app/kropp.js', 'app/kropp.css', 'app/traning.js', 'app/traning.css', 'app/morgon.js', 'app/morgon.css', 'app/morgon-besked.js', 'app/morgon-besked.css',
                 'app/start.js', 'app/start.css', 'app/start-detalj.js', 'app/start-detalj.css', 'app/prognos.js', 'app/prognos.css', 'app/training-status.js', 'app/training-status.css',
                 'app/integrations.js', 'app/integrations.css', 'app/start-endurance.js', 'app/start-endurance.css',
                 'app/intro.css', 'app/manifest.json', 'app/halsa.js', 'app/halsa.css', 'app/lopning.js', 'app/lopning.css', 'app/plan-rum.js', 'app/plan-rum.css', 'app/planbyggare.js', 'app/planbyggare.css', 'app/skal.js', 'app/skal.css', 'app/kalender.js', 'app/kalender.css', 'app/planflytt.js', 'app/planflytt.css', 'app/tabort.js', 'app/tabort.css', 'app/snabbdata.js', 'app/varv.js', 'app/varv.css', 'app/halsa-rum.js', 'app/halsa-rum.css', 'app/nutrition.js', 'app/nutrition.css', 'app/chatt.js', 'app/chatt.css', 'app/styrka.js', 'app/styrka.css', 'app/installningar.js', 'app/installningar.css', 'app/min-sida.js', 'app/min-sida.css', 'app/profil.js', 'app/profil.css', 'app/passnamn.js', 'app/passnamn.css', 'app/nytt-pass.js', 'app/nytt-pass.css'):
        try:
            digest.update((PUBLIC_DIR / name).read_bytes())
        except OSError:
            continue
    return digest.hexdigest()[:12]


ASSET_VERSION = _asset_version()


def _render_page(filename):
    """Serverar en HTML-sida med __ASSETV__ utbytt mot aktuell assetversion."""
    html = (PUBLIC_DIR / filename).read_text(encoding='utf-8')
    return app.response_class(html.replace('__ASSETV__', ASSET_VERSION), mimetype='text/html')


@app.get('/')
def index():
    return _render_page('landing.html')


# Mobilappen (PWA) under /app/ utgår från exakt samma kod som webbsidan
# (public/app/ kopierades från public/ 2026-11-28, commit f737d5f) men har eget
# manifest med scope /app/ och utvecklas vidare för sig. Den visar själv
# inloggning, så sidan serveras alltid; skyddet ligger i API:t.
@app.get('/app')
def mobile_app_redirect():
    return app.redirect('/app/', code=301)


@app.get('/app/')
@app.get('/app/index.html')
def mobile_app():
    language = app_language(request.cookies.get(LANGUAGE_COOKIE))
    html = (PUBLIC_DIR / 'app/index.html').read_text(encoding='utf-8')
    rendered = render_app_html(html.replace('__ASSETV__', ASSET_VERSION), language)
    return app.response_class(rendered, mimetype='text/html', headers={
        'Cache-Control': 'private, no-store',
        'Content-Language': language,
        'Vary': 'Cookie',
    })


@app.get('/app/locale-catalog.js')
def mobile_locale_catalog():
    return app.response_class(catalog_script(), mimetype='application/javascript')


@app.get('/app/manifest.json')
def mobile_manifest():
    language = app_language(request.cookies.get(LANGUAGE_COOKIE))
    manifest = (PUBLIC_DIR / 'app/manifest.json').read_text(encoding='utf-8')
    return app.response_class(render_manifest(manifest, language), mimetype='application/manifest+json', headers={
        'Cache-Control': 'private, no-store',
        'Content-Language': language,
        'Vary': 'Cookie',
    })


@app.get('/ai')
def ai_control_page():
    _, user = _configured_session_user()
    if not user or user['id'] != 1 or not user.get('is_admin'):
        return send_from_directory('public', 'landing.html'), 403
    return send_from_directory('public', 'ai.html')

@app.get('/<path:path>')
def static_files(path):
    if path == 'ai.html':
        _, user = _configured_session_user()
        if not user or user['id'] != 1 or not user.get('is_admin'):
            return 'Not Found', 404
    return send_from_directory('public', path)

if __name__ == '__main__':
    bind_host = config.get('BIND_HOST', '0.0.0.0')
    bind_port = int(config.get('PORT', '3000'))
    logger.info('Dashboard starting', extra={'event': 'server.starting'})
    app.run(host=bind_host, port=bind_port, debug=False)
