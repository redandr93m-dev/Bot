import base64
import hashlib
import heapq
import itertools
import json
import logging
import os
import random
import re
import secrets
import signal
import sqlite3
import sys
import threading
import time
import faulthandler
from contextlib import contextmanager
from enum import Enum
from urllib.parse import urlencode, urlparse

import requests
import vk_api
from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, request
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.exceptions import ApiError
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# ЛОГИ И ДИАГНОСТИКА
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("vkbot")
faulthandler.enable()

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get("VK_TOKEN", "").strip()
GROUP_ID = int(os.environ.get("VK_GROUP_ID", "243802986"))
CLIENT_ID = os.environ.get("VK_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("VK_CLIENT_SECRET", "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID", "1120837312"))
ADMIN_LINK = f"https://vk.com/id{ADMIN_ID}"
BOT_NAME = "Взаимный пиар Хаген"

REDIRECT_URI = os.environ.get("VK_REDIRECT_URI", "https://vkbot-xagen-redandr93.msk1.amvera.tech/callback").strip()
PORT = int(os.environ.get("PORT", "80"))
DB_PATH = os.environ.get("DB_PATH", "/data/bot.db" if os.path.isdir("/data") else "bot.db")
ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip()

# Сервисные токены для запасного канала проверки друзей
SERVICE_TOKENS = [
    os.environ.get("USER_TOKEN_1", "").strip(),
    os.environ.get("USER_TOKEN_2", "").strip(),
]
SERVICE_TOKENS = [t for t in SERVICE_TOKENS if t]
SERVICE_TOKEN_INDEX = 0
SERVICE_TOKEN_LOCK = threading.Lock()

if not ENCRYPTION_KEY:
    logger.critical("КРИТИЧЕСКАЯ ОШИБКА: Переменная TOKEN_ENCRYPTION_KEY не задана! Бот остановлен.")
    raise RuntimeError("TOKEN_ENCRYPTION_KEY is missing.")

try:
    cipher = Fernet(ENCRYPTION_KEY.encode("ascii"))
except Exception:
    raise RuntimeError("Некорректный TOKEN_ENCRYPTION_KEY") from None

WORKER_COUNT = 3
QUEUE_LIMIT = 15
CHECK_LINKS_COUNT = 15
NEW_FOREIGN_LINKS_REQUIRED = 5
AUTH_SESSION_TTL = 900
TASK_TTL = 1800
MESSAGE_TTL = 180
COMMAND_COOLDOWN = 3
MAX_COMMENT_PAGES = 5
MAX_REPOST_PAGES = 5
API_MIN_INTERVAL = 0.4

STOP_EVENT = threading.Event()
REQUIRED_THREADS = []

FLOOD_WINDOW = 5
FLOOD_LIMIT = 3
user_message_times = {}

# =====================================================================
# КЕШ РЕЗУЛЬТАТОВ ПРОВЕРОК И СПИСКА ДРУЗЕЙ
# =====================================================================
CHECK_CACHE_TTL_DONE = 600      # подтверждённое действие живёт в кеше 10 минут
CHECK_CACHE_TTL_UNKNOWN = 120   # «ВК не отдаёт данные» кешируется на 2 минуты
CHECK_CACHE_TTL_NOT_DONE = 0    # провалы не кешируем — пусть перепроверяется

FRIENDS_CACHE_TTL = 600         # список друзей пользователя кешируется на 10 минут

CHECK_CACHE_LOCK = threading.Lock()
CHECK_CACHE = {}                # (chat_type, user_id, link) -> (result_name, timestamp)
FRIENDS_CACHE = {}              # user_id -> (set_of_friend_ids, timestamp)

def cache_get(chat_type, user_id, link):
    with CHECK_CACHE_LOCK:
        entry = CHECK_CACHE.get((chat_type, user_id, link))
        if not entry:
            return None
        result_name, ts = entry
        ttl = CHECK_CACHE_TTL_DONE if result_name == "done" else CHECK_CACHE_TTL_UNKNOWN
        if ttl and time.time() - ts < ttl:
            return CheckResult(result_name)
        CHECK_CACHE.pop((chat_type, user_id, link), None)
        return None

def cache_set(chat_type, user_id, link, result):
    if result == CheckResult.DONE:
        ttl = CHECK_CACHE_TTL_DONE
    elif result == CheckResult.UNKNOWN:
        ttl = CHECK_CACHE_TTL_UNKNOWN
    else:
        return
    with CHECK_CACHE_LOCK:
        CHECK_CACHE[(chat_type, user_id, link)] = (result.value, time.time())
        if len(CHECK_CACHE) > 5000:
            now = time.time()
            for key in list(CHECK_CACHE):
                name, ts = CHECK_CACHE[key]
                live_ttl = CHECK_CACHE_TTL_DONE if name == "done" else CHECK_CACHE_TTL_UNKNOWN
                if now - ts >= live_ttl:
                    CHECK_CACHE.pop(key, None)
            if len(CHECK_CACHE) > 5000:
                for key in list(CHECK_CACHE)[: len(CHECK_CACHE) // 2]:
                    CHECK_CACHE.pop(key, None)

def parse_friend_items(response):
    items = (response or {}).get("items") or []
    ids = set()
    for item in items:
        uid = item.get("id") if isinstance(item, dict) else item
        if isinstance(uid, int):
            ids.add(uid)
    return ids

def store_friends_cache(user_id, ids):
    now = time.time()
    with CHECK_CACHE_LOCK:
        FRIENDS_CACHE[user_id] = (ids, now)
        if len(FRIENDS_CACHE) > 2000:
            for key in list(FRIENDS_CACHE)[: len(FRIENDS_CACHE) // 2]:
                FRIENDS_CACHE.pop(key, None)

def get_user_friends_set(api, user_id):
    """Список друзей пользователя через его собственный токен. None — ВК не отдал данные."""
    now = time.time()
    with CHECK_CACHE_LOCK:
        entry = FRIENDS_CACHE.get(user_id)
        if entry and now - entry[1] < FRIENDS_CACHE_TTL:
            return entry[0]

    try:
        # Токен принадлежит самому пользователю, поэтому user_id не передаём —
        # ВК вернёт друзей владельца токена.
        response = api_call(api.friends.get, count=5000, offset=0)
    except AuthenticationRequired:
        raise
    except VerificationUnavailable as exc:
        logger.warning(f"[FRIENDS] friends.get не удался для user_id={user_id}: {exc}")
        return None
    except Exception:
        logger.exception(f"[FRIENDS] Неожиданная ошибка friends.get user_id={user_id}")
        return None

    ids = parse_friend_items(response)
    store_friends_cache(user_id, ids)
    logger.info(f"[FRIENDS] Загружено {len(ids)} друзей для user_id={user_id}")
    return ids

def get_user_friends_via_service(user_id):
    """Запасной канал: список друзей через сервисные токены (по кругу)."""
    if not SERVICE_TOKENS:
        return None
    for _ in range(len(SERVICE_TOKENS)):
        api = get_service_api()
        if api is None:
            break
        try:
            response = api_call(api.friends.get, user_id=user_id, count=5000, offset=0)
            ids = parse_friend_items(response)
            store_friends_cache(user_id, ids)
            logger.info(f"[FRIENDS] Друзья получены через сервисный токен user_id={user_id} ({len(ids)} шт.)")
            return ids
        except AuthenticationRequired:
            logger.warning("[FRIENDS] Сервисный токен недействителен (ошибка авторизации)")
            continue
        except Exception as exc:
            logger.warning(f"[FRIENDS] friends.get (сервисный) не удался user_id={user_id}: {exc}")
            continue
    return None

def get_service_api():
    """Очередной сервисный токен по кругу. None — токенов нет."""
    global SERVICE_TOKEN_INDEX
    if not SERVICE_TOKENS:
        return None
    with SERVICE_TOKEN_LOCK:
        SERVICE_TOKEN_INDEX = (SERVICE_TOKEN_INDEX + 1) % len(SERVICE_TOKENS)
        token = SERVICE_TOKENS[SERVICE_TOKEN_INDEX]
    return create_vk_api(token).get_api()

CHAT_NAMES = {
    "like": "Лайки 15/5 | Хаген",
    "repost": "Репосты 15/5 | Хаген",
    "comment": "Комментарии 15/5 | Хаген",
    "subscribe": "Подписки 15/5 | Хаген",
    "friend": "Друзья 15/5 | Хаген",
}

CHATS_CONFIG = {
    2000000006: "like",
    2000000009: "repost",
    2000000007: "comment",
    2000000008: "subscribe",
    2000000010: "friend",
}
CHAT_TYPES = frozenset(CHAT_NAMES)

CHAT_LINKS = {
    "like": ["https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU="],
    "repost": ["https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7"],
    "comment": ["https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk"],
    "subscribe": ["https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb"],
    "friend": ["https://vk.me/join/AZQ1d_l1ZCr87F1TsepJuxEl"],
}

WELCOME_PHOTOS = {
    'like': '-243802986_5',
    'repost': '-243802986_4',
    'subscribe': '-243802986_3',
    'friend': '-243802986_6',
    'comment': '-243802986_2'
}
photo_cache = {}

DB_LOCK = threading.RLock()
API_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()
LAST_API_CALL = 0.0
last_message_ids = {}
last_command_times = {}
tracked_messages = {}
http_local = threading.local()

def get_link_label(chat_type):
    return {
        "like": "Пост",
        "repost": "Пост",
        "comment": "Пост/Видео",
        "subscribe": "Группа",
        "friend": "Профиль"
    }.get(chat_type, "Ссылка")

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
@contextmanager
def database(write=False):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            if write: conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write: conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

def db_exec(query, params=(), fetch=False):
    with database(write=not fetch) as conn:
        cursor = conn.execute(query, params)
        if fetch: return cursor.fetchall()
        return cursor.lastrowid

def ensure_column(conn, table, column, definition):
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

def init_db():
    directory = os.path.dirname(os.path.abspath(DB_PATH))
    os.makedirs(directory, exist_ok=True)
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS user_tokens (user_id INTEGER PRIMARY KEY, access_token TEXT);
                CREATE TABLE IF NOT EXISTS auth_sessions (user_id INTEGER PRIMARY KEY, code_verifier TEXT, device_id TEXT, state TEXT, created_at INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS banned_users (user_id INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS task_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, peer_id INTEGER, chat_type TEXT, link TEXT, status TEXT DEFAULT 'pending', created_at INTEGER DEFAULT 0, started_at INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS queue_events (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_type TEXT NOT NULL, user_id INTEGER NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS app_meta (name TEXT PRIMARY KEY, value TEXT);
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON task_queue(status, id);
                CREATE INDEX IF NOT EXISTS idx_tasks_user_chat ON task_queue(user_id, chat_type, status);
                CREATE INDEX IF NOT EXISTS idx_queue_events_chat ON queue_events(chat_type, id);
                CREATE INDEX IF NOT EXISTS idx_auth_state ON auth_sessions(state);
            """)
            ensure_column(conn, "auth_sessions", "created_at", "INTEGER DEFAULT 0")
            ensure_column(conn, "task_queue", "created_at", "INTEGER DEFAULT 0")
            ensure_column(conn, "task_queue", "started_at", "INTEGER DEFAULT 0")
            conn.execute("INSERT OR IGNORE INTO admins(user_id) VALUES (?)", (ADMIN_ID,))
            for chat_type in CHAT_TYPES:
                conn.execute(f"CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT)")
                conn.execute(f"CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, expires_at INTEGER DEFAULT 0)")
                ensure_column(conn, f"vip_{chat_type}", "expires_at", "INTEGER DEFAULT 0")

            conn.execute("UPDATE task_queue SET status = 'pending', started_at = 0 WHERE status = 'processing'")

            rows = conn.execute("SELECT user_id, access_token FROM user_tokens").fetchall()
            for user_id, value in rows:
                if value and not value.startswith("fernet:"):
                    conn.execute("UPDATE user_tokens SET access_token = ? WHERE user_id = ?", (encrypt_token(value), user_id))
            conn.commit()
        finally:
            conn.close()
    logger.info("База данных готова")

def encrypt_token(token):
    return "fernet:" + cipher.encrypt(token.encode("utf-8")).decode("ascii")

def load_user_token(user_id):
    rows = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not rows or not rows[0][0]: return None
    value = rows[0][0]
    try:
        if not value.startswith("fernet:"): return None
        return cipher.decrypt(value[7:].encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None

def is_admin(user_id):
    return bool(db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True))

def is_banned(user_id):
    return bool(db_exec("SELECT 1 FROM banned_users WHERE user_id = ?", (user_id,), fetch=True))

# =====================================================================
# VK API
# =====================================================================
class CheckResult(Enum):
    DONE = "done"
    NOT_DONE = "not_done"
    AUTH_REQUIRED = "auth_required"
    UNKNOWN = "unknown"

class AuthenticationRequired(Exception): pass
class VerificationUnavailable(Exception): pass

class TimeoutSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", (10, 40))
        return super().request(method, url, **kwargs)

def get_http_session():
    if not hasattr(http_local, "session"):
        session = TimeoutSession()
        retry = Retry(total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504], allowed_methods=frozenset({"GET", "HEAD"}))
        adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        http_local.session = session
    return http_local.session

def create_vk_api(token=None):
    return vk_api.VkApi(token=token or VK_TOKEN, api_version="5.199", session=get_http_session())

def api_call(method, **kwargs):
    global LAST_API_CALL
    for attempt in range(3):
        try:
            with API_LOCK:
                delay = API_MIN_INTERVAL - (time.monotonic() - LAST_API_CALL)
                if delay > 0: time.sleep(delay)
                try: return method(**kwargs)
                finally: LAST_API_CALL = time.monotonic()
        except ApiError as exc:
            code = getattr(exc, "code", None)
            if code in {5, 27, 28}: raise AuthenticationRequired() from None
            if code in {6, 9, 10} and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise VerificationUnavailable() from None
        except requests.RequestException:
            if attempt < 2:
                time.sleep(attempt + 1)
                continue
            raise VerificationUnavailable() from None

# =====================================================================
# ОТПРАВКА И УДАЛЕНИЕ
# =====================================================================
delete_condition = threading.Condition()
delete_heap = []
delete_sequence = itertools.count()

def schedule_delete(peer_id, cmid, delay_seconds=MESSAGE_TTL):
    if not cmid: return
    with delete_condition:
        heapq.heappush(delete_heap, (time.monotonic() + delay_seconds, next(delete_sequence), peer_id, cmid))
        delete_condition.notify()

def deletion_loop():
    vk = create_vk_api().get_api()
    while not STOP_EVENT.is_set():
        with delete_condition:
            while not delete_heap and not STOP_EVENT.is_set():
                delete_condition.wait(timeout=1)
            if STOP_EVENT.is_set(): break
            if not delete_heap: continue

            delay = delete_heap[0][0] - time.monotonic()
            if delay > 0:
                delete_condition.wait(timeout=delay)
                continue
            _, _, peer_id, cmid = heapq.heappop(delete_heap)

        try:
            time.sleep(0.1)
            vk.messages.delete(peer_id=peer_id, cmids=str(cmid), delete_for_all=1)
        except ApiError: pass
        except Exception: pass

def send_msg(vk, peer_id, text, keyboard=None, attachment=None, track_user_id=None, delete_after=None):
    kwargs_base = {"peer_id": peer_id, "message": text}
    if keyboard: kwargs_base["keyboard"] = keyboard.get_keyboard()
    if attachment: kwargs_base["attachment"] = attachment

    result = None
    for attempt in range(3):
        kwargs = dict(kwargs_base)
        kwargs["random_id"] = random.randint(1, 2147483647)
        try:
            global LAST_API_CALL
            with API_LOCK:
                delay = API_MIN_INTERVAL - (time.monotonic() - LAST_API_CALL)
                if delay > 0: time.sleep(delay)
                result = vk.messages.send(**kwargs)
                LAST_API_CALL = time.monotonic()
            break
        except ApiError as e:
            code = getattr(e, "code", None)
            if code in {901, 902, 7}: return None
            if attempt < 2: time.sleep(2)
            else: return None
        except Exception:
            if attempt < 2: time.sleep(2)
            else: return None

    if not result: return None

    cmid = None
    if isinstance(result, int):
        if track_user_id or delete_after:
            try:
                with API_LOCK:
                    delay = API_MIN_INTERVAL - (time.monotonic() - LAST_API_CALL)
                    if delay > 0: time.sleep(delay)
                    response = vk.messages.getById(message_ids=str(result))
                    LAST_API_CALL = time.monotonic()

                items = response.get("items", [])
                if items:
                    cmid = items[0].get("conversation_message_id")
            except Exception: pass
    elif isinstance(result, dict):
        cmid = result.get("conversation_message_id")

    if cmid and track_user_id:
        with STATE_LOCK:
            key = (peer_id, track_user_id)
            entries = tracked_messages.setdefault(key, [])
            entries.append((cmid, time.time()))
            tracked_messages[key] = entries[-10:]

    if cmid and delete_after:
        schedule_delete(peer_id, cmid, delete_after)

    return result

def clear_user_messages(vk, peer_id, user_id):
    with STATE_LOCK:
        entries = tracked_messages.pop((peer_id, user_id), [])
    for cmid, _ in entries:
        schedule_delete(peer_id, cmid, 0)

# =====================================================================
# АВТОРИЗАЦИЯ И ПРИВЕТСТВИЕ
# =====================================================================
def get_auth_url(user_id):
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(32)
    db_exec("INSERT OR REPLACE INTO auth_sessions (user_id, code_verifier, device_id, state, created_at) VALUES (?, ?, '', ?, ?)", (user_id, verifier, state, int(time.time())))

    params = {
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI,
        "scope": "wall,friends,groups,likes,offline", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    }
    return "https://id.vk.ru/authorize?" + urlencode(params)

def ask_authorization(vk, peer_id, user_id, chat_type="subscribe"):
    logger.info(f"[AUTH] Запрос авторизации для user_id={user_id}")
    kb = VkKeyboard(inline=True)
    kb.add_openlink_button("🔐 Авторизоваться", link=get_auth_url(user_id))

    text = (
        "🎉 Добро пожаловать в чат!\n\n"
        "Здесь мы помогаем друг другу набирать аудиторию абсолютно бесплатно. 🤝\n\n"
        "📌 Как добавить свою ссылку?\n"
        "1️⃣ Авторизуйся в боте (1 раз).\n"
        "2️⃣ Подпишись на все VIP-сообщества/профили (они обязательны).\n"
        "3️⃣ Выполни 15 последних заданий из очереди.\n"
        "4️⃣ Отправь боту ссылку на свой объект.\n\n"
        "🛡 Зачем нужна авторизация?\n"
        "Чтобы я мог честно проверить, выполнил ли ты условия.\n\n"
        "👇 Нажми кнопку ниже, разреши доступ и пришли свою ссылку еще раз!"
    )

    photo = get_welcome_photo(vk, chat_type)

    send_msg(
        vk, peer_id, text,
        keyboard=kb,
        attachment=photo,
        track_user_id=user_id,
        delete_after=MESSAGE_TTL
    )

app = Flask(__name__)
app.url_map.strict_slashes = False
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

@app.after_request
def set_response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers.pop("X-Frame-Options", None)
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors *"
    return response

@app.route("/")
def index(): return "Bot is running!"

@app.route("/health")
def health():
    if STOP_EVENT.is_set(): return "Stopping", 503
    if not REQUIRED_THREADS: return "Starting", 503
    if not all(thread.is_alive() for thread in REQUIRED_THREADS): return "Degraded", 503
    try: db_exec("SELECT 1", fetch=True)
    except Exception: return "Database error", 503
    return "OK", 200

@app.route("/callback", methods=["GET", "POST"])
def callback():
    params = request.args if request.method == "GET" else request.form
    code, state, device_id = params.get("code", ""), params.get("state", ""), params.get("device_id", "")
    if not code or not state or len(code) > 1000 or len(state) > 1000:
        return "Ошибка: неполный или слишком длинный ответ", 400

    with database(write=True) as conn:
        session = conn.execute("SELECT user_id, code_verifier FROM auth_sessions WHERE state = ? AND created_at >= ?", (state, int(time.time()) - AUTH_SESSION_TTL)).fetchone()
        if session: conn.execute("DELETE FROM auth_sessions WHERE state = ?", (state,))

    if not session: return "Сессия истекла", 400
    user_id, verifier = session

    payload = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "code_verifier": verifier, "device_id": device_id, "state": state}
    if CLIENT_SECRET: payload["client_secret"] = CLIENT_SECRET

    try:
        response = requests.post("https://id.vk.ru/oauth2/auth", data=payload, timeout=(10, 20))
        if response.status_code != 200: return "Ошибка сервера авторизации", 502
        data = response.json()
        if not isinstance(data, dict): return "Некорректный ответ", 502
    except Exception: return "Не удалось связаться с VK ID", 502

    if not data.get("access_token"): return "VK ID отклонил авторизацию", 400
    if str(data.get("user_id")) != str(user_id): return "Другой аккаунт", 403

    db_exec("INSERT OR REPLACE INTO user_tokens(user_id, access_token) VALUES (?, ?)", (user_id, encrypt_token(data["access_token"])))
    logger.info(f"[AUTH] Успешная авторизация user_id={user_id}")

    # После успешной авторизации сбрасываем кеш проверок этого пользователя
    with CHECK_CACHE_LOCK:
        for key in [k for k in CHECK_CACHE if k[1] == user_id]:
            CHECK_CACHE.pop(key, None)
        FRIENDS_CACHE.pop(user_id, None)

    try:
        vk = create_vk_api().get_api()
        send_msg(vk, user_id, "✅ Авторизация успешна! Пришлите вашу ссылку еще раз.")
    except Exception: pass
    return "Авторизация прошла успешно. Вернитесь в VK."

def run_flask():
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app.run(host="0.0.0.0", port=PORT, threaded=True, use_reloader=False, debug=False)

# =====================================================================
# ССЫЛКИ
# =====================================================================
LINK_PATTERN = re.compile(r"(?:(?:https?://)?(?:m\.)?vk\.(?:com|ru)/)[^\s<>]+", re.IGNORECASE)
OBJECT_PATTERN = re.compile(r"^(wall|video|clip|club|public|id)(-?\d+)(?:_(\d+))?$", re.IGNORECASE)

def normalize_link(text, vk):
    match = LINK_PATTERN.search(text)
    if not match: return None
    raw = match.group(0).rstrip(".,;!)]}")
    if not raw.lower().startswith(("http://", "https://")): raw = "https://" + raw
    parsed = urlparse(raw)
    path = parsed.path.strip("/")
    match = OBJECT_PATTERN.fullmatch(path)

    if match:
        kind, owner, item = match.group(1).lower(), int(match.group(2)), int(match.group(3) or 0)
        if kind in {"wall", "video", "clip"} and not item: return None
        if kind in {"club", "public", "id"} and owner <= 0: return None
        canonical = f"https://vk.com/{kind}{owner}"
        if kind in {"wall", "video", "clip"}: canonical += f"_{item}"
        return canonical

    if not re.fullmatch(r"[A-Za-z0-9_.]+", path): return None
    resolved = api_call(vk.utils.resolveScreenName, screen_name=path)
    if resolved:
        if resolved.get("type") == "user": return f"https://vk.com/id{resolved['object_id']}"
        if resolved.get("type") in {"group", "page"}: return f"https://vk.com/club{resolved['object_id']}"

    try:
        session = get_http_session()
        response = session.get(f"https://vk.com/{path}", allow_redirects=True, timeout=5)
        final_url = response.url
        final_path = urlparse(final_url).path.strip("/")

        redirect_match = OBJECT_PATTERN.fullmatch(final_path)
        if redirect_match:
            kind, owner, item = redirect_match.group(1).lower(), int(redirect_match.group(2)), int(redirect_match.group(3) or 0)
            if kind in {"club", "public", "id"} and owner <= 0: return None
            canonical = f"https://vk.com/{kind}{owner}"
            return canonical
    except Exception: pass
    return None

def parse_link(link):
    if not link.startswith(("http://", "https://")): link = "https://" + link
    match = OBJECT_PATTERN.fullmatch(urlparse(link).path.strip("/"))
    if not match: return None
    return match.group(1).lower(), int(match.group(2)), int(match.group(3) or 0)

def link_allowed(chat_type, link):
    parsed = parse_link(link)
    if not parsed: return False
    kind, owner, item = parsed
    if kind == "id" and owner <= 0: return False
    allowed = {"like": {"wall"}, "repost": {"wall"}, "comment": {"wall", "video", "clip"}, "subscribe": {"club", "public", "id"}, "friend": {"id"}}
    return kind in allowed.get(chat_type, set())

def link_type_description(chat_type):
    return {"like": "ссылку на запись", "repost": "ссылку на запись", "comment": "ссылку на запись или видео", "subscribe": "ссылку на сообщество", "friend": "ссылку на профиль"}.get(chat_type, "ссылку")

# =====================================================================
# ПРОВЕРКА ДЕЙСТВИЙ (с кешированием)
# =====================================================================
def comment_has_enough_words(text):
    text = re.sub(r"\[[^|]+\|([^\]]+)\]", r"\1", text or "")
    words = re.findall(r"[^\W_]+(?:[-'][^\W_]+)*", text, flags=re.UNICODE)
    return len(words) >= 4

def comments_contain_action(api, kind, owner, item, user_id):
    has_nested_replies = False
    for page in range(MAX_COMMENT_PAGES):
        params = {"owner_id": owner, "count": 100, "offset": page * 100, "sort": "desc"}
        if kind == "wall":
            params["post_id"] = item
            try: response = api_call(api.wall.getComments, **params)
            except VerificationUnavailable: return CheckResult.UNKNOWN
        else:
            params["video_id"] = item
            try: response = api_call(api.video.getComments, **params)
            except VerificationUnavailable: return CheckResult.UNKNOWN
        items = response.get("items", [])
        for comment in items:
            if comment.get("from_id") == user_id and comment_has_enough_words(comment.get("text", "")): return CheckResult.DONE
            thread = comment.get("thread") or {}
            for reply in thread.get("items") or []:
                if reply.get("from_id") == user_id and comment_has_enough_words(reply.get("text", "")): return CheckResult.DONE
            if thread.get("count", 0) > 0: has_nested_replies = True
        total = response.get("count")
        if not items: return CheckResult.UNKNOWN if has_nested_replies else CheckResult.NOT_DONE
        if total is None: return CheckResult.UNKNOWN
        if (page + 1) * 100 >= total: return CheckResult.UNKNOWN if has_nested_replies else CheckResult.NOT_DONE
    return CheckResult.UNKNOWN

def _check_action_impl(api, user_id, chat_type, target_link):
    """Непосредственно проверка без кеша."""
    parsed = parse_link(target_link)
    if not parsed: return CheckResult.UNKNOWN
    kind, owner, item = parsed

    if not link_allowed(chat_type, target_link):
        return CheckResult.UNKNOWN

    try:
        if chat_type == "like":
            return CheckResult.DONE

        if chat_type == "repost":
            for page in range(MAX_REPOST_PAGES):
                try: response = api_call(api.wall.get, owner_id=user_id, count=100, offset=page * 100, filter="owner")
                except VerificationUnavailable: return CheckResult.UNKNOWN
                items = response.get("items", [])
                for post in items:
                    for original in post.get("copy_history", []):
                        if original.get("owner_id") == owner and original.get("id") == item: return CheckResult.DONE
                total = response.get("count")
                if not items: return CheckResult.NOT_DONE
                if total is None: return CheckResult.UNKNOWN
                if (page + 1) * 100 >= total: return CheckResult.NOT_DONE
            return CheckResult.UNKNOWN

        if chat_type == "comment": return comments_contain_action(api, kind, owner, item, user_id)

        if chat_type == "subscribe":
            try:
                if kind not in ["club", "public"]:
                    resolved = api_call(api.utils.resolveScreenName, screen_name=target_link.split("/")[-1])
                    if resolved and resolved.get("type") == "group": owner = resolved["object_id"]
                response = api_call(api.groups.isMember, group_id=abs(owner), user_id=user_id)
                return CheckResult.DONE if response == 1 else CheckResult.NOT_DONE
            except ApiError as e:
                if getattr(e, "code", None) == 15: return CheckResult.UNKNOWN
                raise

        if chat_type == "friend":
            # Уровень 1: список друзей через токен самого пользователя
            if owner == user_id: return CheckResult.UNKNOWN
            friends_set = get_user_friends_set(api, user_id)
            if friends_set is not None:
                return CheckResult.DONE if owner in friends_set else CheckResult.NOT_DONE
            # Уровень 2: список друзей через сервисные токены
            friends_set = get_user_friends_via_service(user_id)
            if friends_set is not None:
                return CheckResult.DONE if owner in friends_set else CheckResult.NOT_DONE
            # Уровень 3: точечная проверка через токен пользователя
            try:
                response = api_call(api.friends.areFriends, user_ids=str(owner))
                if response and response[0].get("friend_status") in {1, 2, 3}:
                    return CheckResult.DONE
                if response:
                    return CheckResult.NOT_DONE
            except AuthenticationRequired:
                return CheckResult.AUTH_REQUIRED
            except VerificationUnavailable as exc:
                logger.warning(f"[FRIENDS] areFriends не удался user_id={user_id} target={owner}: {exc}")
            return CheckResult.UNKNOWN
    except AuthenticationRequired: return CheckResult.AUTH_REQUIRED
    except VerificationUnavailable: return CheckResult.UNKNOWN
    return CheckResult.UNKNOWN

def check_action(api, user_id, chat_type, target_link):
    """Обёртка с кешем результатов."""
    cached = cache_get(chat_type, user_id, target_link)
    if cached is not None:
        return cached

    result = _check_action_impl(api, user_id, chat_type, target_link)
    cache_set(chat_type, user_id, target_link, result)
    return result

# =====================================================================
# КЛАВИАТУРЫ И ТЕКСТЫ
# =====================================================================
def get_main_keyboard():
    kb = VkKeyboard(one_time=False)
    kb.add_button("⭐ ЗАКАЗАТЬ ВИП ⭐", color=VkKeyboardColor.POSITIVE, payload={"cmd": "vip_info"})
    kb.add_line()
    kb.add_button("НАШИ ЧАТЫ", color=VkKeyboardColor.PRIMARY, payload={"cmd": "our_chats"})
    kb.add_button("ПРАВИЛА ЧАТА", color=VkKeyboardColor.PRIMARY, payload={"cmd": "rules"})
    return kb

def get_welcome_text(chat_type):
    if chat_type == "subscribe":
        return (
            "🎉 Добро пожаловать в чат Подписки 15/5!\n\n"
            "Здесь мы помогаем друг другу набрать живых подписчиков в сообщества абсолютно бесплатно. 🤝\n\n"
            "📌 Как добавить свою группу?\n"
            "1️⃣ Авторизуйся в боте (1 раз).\n"
            "2️⃣ Подпишись на все VIP-сообщества (они обязательны).\n"
            "3️⃣ Подпишись на 15 последних групп из очереди.\n"
            "4️⃣ Отправь боту ссылку на свою группу.\n\n"
            "👇 Нажми на кнопку ниже, чтобы посмотреть очередь или правила."
        )

    name = CHAT_NAMES.get(chat_type, "нашем чате")
    return (
        f"🚀 Добро пожаловать в {name}!\n\n"
        "Чтобы добавить свою ссылку, выполните обязательные условия.\n"
        "📜 Ознакомьтесь с правилами и отправьте ссылку!"
    )

def get_how_it_works_text():
    return "Как это работает:\n1. Отправьте ссылку.\n2. Бот проверит ваши подписки.\n3. Ссылка встанет в очередь."

def rules_text():
    return (
        "📜 ПРАВИЛА ЧАТА\n\n"
        "1. 🛡 Авторизация: Нажми кнопку «Авторизоваться», чтобы бот мог проверить твои действия.\n"
        "2. 💎 VIP-условия: Выполни задания от админа (без этого ссылка не пройдет).\n"
        "3. 📋 Очередь: Выполни 15 последних заданий из очереди.\n"
        "4. ⏳ Лимиты: Следующую ссылку можно добавить только после 5 новых чужих ссылок.\n"
        "5. 🚫 Запрещено: Отписываться от участников (это бан) и присылать неверные ссылки.\n\n"
        f"👑 По всем вопросам и VIP: [id{ADMIN_ID}|Написать админу]"
    )

def get_payload_command(message):
    payload = message.get("payload")
    if not payload: return None
    try:
        data = json.loads(payload)
        return data.get("cmd")
    except Exception:
        return None

def get_welcome_photo(vk, chat_type):
    post_id = WELCOME_PHOTOS.get(chat_type)
    if not post_id: return None
    if post_id in photo_cache: return photo_cache[post_id]

    try:
        res = vk.wall.getById(posts=post_id)
        if res and isinstance(res, list) and len(res) > 0:
            post = res[0]
            if 'attachments' in post:
                for att in post['attachments']:
                    if att['type'] == 'photo':
                        photo = att['photo']
                        attach_str = f"photo{photo['owner_id']}_{photo['id']}"
                        if 'access_key' in photo: attach_str += f"_{photo['access_key']}"
                        photo_cache[post_id] = attach_str
                        return attach_str
    except Exception: pass
    return None

# Словоформы для сообщений очереди и VIP: родительный падеж для «Очередь ...»
# и множественное число для «Обязательные ...»
QUEUE_PLURALS = {
    "like": ("постов", "посты"),
    "repost": ("постов", "посты"),
    "comment": ("постов/видео", "посты/видео"),
    "subscribe": ("групп", "группы"),
    "friend": ("профилей", "профили"),
}

def handle_admin_command(vk, peer_id, user_id, text, chat_type):
    parts = text.split()
    cmd = parts[0].lower()

    def reply(msg): send_msg(vk, peer_id, msg, track_user_id=user_id, delete_after=30)

    gen_plural, nom_plural = QUEUE_PLURALS.get(chat_type, ("ссылок", "ссылки"))

    if cmd == "/addvip" and len(parts) >= 2:
        raw_link = parts[1]
        link = normalize_link(raw_link, vk)
        if not link: return reply("❌ Не удалось распознать ссылку.")
        if "clip" in link: reply("⚠️ ВК не позволяет проверять лайки на клипы. Лучше используйте посты (wall).")

        days = int(parts[2]) if len(parts) > 2 else 0
        expires = int(time.time()) + (days * 86400) if days > 0 else 0

        db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
        reply(f"✅ VIP добавлен: {link} (на {days} дн.)")
    elif cmd == "/clearvip":
        db_exec(f"DELETE FROM vip_{chat_type}")
        reply("🧹 Все VIP удалены.")
    elif cmd == "/queue":
        if chat_type not in CHAT_TYPES: return reply("Только в чатах.")
        rows = db_exec(f"SELECT id, link FROM queue_{chat_type} ORDER BY id ASC", fetch=True)
        if not rows: return reply("Очередь пуста.")

        # Выводим чистые ссылки. ВК сам сделает их кликабельными!
        links_list = "\n".join([f"{r[0]}. {r[1]}" for r in rows])
        reply(f"📋 Очередь {gen_plural}:\n\n{links_list}")
    elif cmd == "/vip":
        if chat_type not in CHAT_TYPES: return reply("Только в чатах.")
        rows = db_exec(f"SELECT id, link FROM vip_{chat_type} ORDER BY id ASC", fetch=True)
        if not rows: return reply("VIP пуст.")

        links_list = "\n".join([f"💎 VIP: {r[1]}" for r in rows])
        reply(f"Обязательные {nom_plural}:\n\n{links_list}")
    elif cmd == "/del":
        if len(parts) != 2: return reply("Формат: /del ID")
        db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (int(parts[1]),))
        reply("Удалено из очереди.")
    elif cmd == "/delvip":
        if len(parts) != 2: return reply("Формат: /delvip ID")
        db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (int(parts[1]),))
        reply("VIP удален.")
    elif cmd == "/resetcache":
        with CHECK_CACHE_LOCK:
            CHECK_CACHE.clear()
            FRIENDS_CACHE.clear()
        reply("🧹 Кеш проверок очищен.")

# =====================================================================
# ОЧЕРЕДЬ И ВОРКЕРЫ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    if chat_type not in CHAT_TYPES: return False
    admin = is_admin(user_id)
    error = None
    position = None

    with database(write=True) as conn:
        if not admin:
            last_event = conn.execute("SELECT id FROM queue_events WHERE chat_type = ? AND user_id = ? ORDER BY id DESC LIMIT 1", (chat_type, user_id)).fetchone()
            if last_event:
                newer = conn.execute("SELECT COUNT(*) FROM queue_events WHERE chat_type = ? AND id > ? AND user_id != ?", (chat_type, last_event[0], user_id)).fetchone()[0]
                remaining = NEW_FOREIGN_LINKS_REQUIRED - newer
                if remaining > 0: error = f"Снова прислать ссылку вы сможете после {remaining} чужих публикаций."

        if not error:
            conn.execute(f"DELETE FROM queue_{chat_type} WHERE link = ? AND user_id = ?", (link, user_id))
            conn.execute(f"INSERT INTO queue_{chat_type} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
            conn.execute("INSERT INTO queue_events (chat_type, user_id, created_at) VALUES (?, ?, ?)", (chat_type, user_id, int(time.time())))
            conn.execute(f"DELETE FROM queue_{chat_type} WHERE id NOT IN (SELECT id FROM queue_{chat_type} ORDER BY id DESC LIMIT ?)", (QUEUE_LIMIT,))
            position = conn.execute(f"SELECT COUNT(*) FROM queue_{chat_type} WHERE user_id != ?", (user_id,)).fetchone()[0]

        conn.commit()

    if error:
        send_msg(vk, peer_id, f"❌ {error}", track_user_id=user_id, delete_after=MESSAGE_TTL)
        return False

    photo = get_welcome_photo(vk, chat_type)

    msg = (
        f"✅ Успешно! Ваша ссылка в очереди.\n\n"
        f"🔗 Ваша ссылка: {link}\n"
        f"📍 Ваша позиция: {position} из {QUEUE_LIMIT}\n\n"
        f"⚠️ Не забудьте выполнить новые задания, которые будут появляться в очереди!\n"
        f"⏳ Снова прислать ссылку вы сможете после {NEW_FOREIGN_LINKS_REQUIRED} чужих публикаций."
    )
    send_msg(vk, peer_id, msg, keyboard=get_main_keyboard(), attachment=photo, track_user_id=user_id)
    return True

def enqueue_task(user_id, peer_id, chat_type, link):
    with database(write=True) as conn:
        active = conn.execute("SELECT id FROM task_queue WHERE user_id = ? AND chat_type = ? AND status IN ('pending', 'processing') LIMIT 1", (user_id, chat_type)).fetchone()
        if active: return "Ваша предыдущая заявка ещё проверяется."

        count = conn.execute("SELECT COUNT(*) FROM task_queue WHERE status IN ('pending', 'processing')").fetchone()[0]
        if count >= 100: return "Очередь проверок заполнена. Попробуйте позже."

        conn.execute("INSERT INTO task_queue (user_id, peer_id, chat_type, link, status, created_at, started_at) VALUES (?, ?, ?, ?, 'pending', ?, 0)", (user_id, peer_id, chat_type, link, int(time.time())))
        conn.commit()
    return None

def take_task():
    with database(write=True) as conn:
        task = conn.execute("SELECT id, user_id, peer_id, chat_type, link FROM task_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1").fetchone()
        if task:
            conn.execute("UPDATE task_queue SET status = 'processing', started_at = ? WHERE id = ?", (int(time.time()), task[0]))
        conn.commit()
    return task

def process_task(vk, task_id, user_id, peer_id, chat_type, link):
    if chat_type not in CHAT_TYPES:
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    if is_admin(user_id):
        add_to_queue(vk, peer_id, chat_type, user_id, link)
        db_exec("UPDATE task_queue SET status = 'done' WHERE id = ?", (task_id,))
        return

    token = load_user_token(user_id)
    if not token:
        ask_authorization(vk, peer_id, user_id, chat_type)
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    api = create_vk_api(token).get_api()

    if chat_type in {"like", "repost", "comment"}:
        try:
            user_info = api_call(api.users.get, user_ids=str(user_id), fields="is_closed")
            if user_info and user_info[0].get("is_closed"):
                send_msg(vk, peer_id, "❌ У вас закрытый профиль. Бот не сможет проверить ваши действия.", track_user_id=user_id, delete_after=MESSAGE_TTL)
                db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
                return
        except Exception: pass

    time.sleep(20)

    send_msg(vk, peer_id, "⏳ Начинаю проверку ваших заданий, ожидайте...", track_user_id=user_id, delete_after=30)

    # --- ПРОВЕРКА VIP ---
    vip_rows = db_exec(f"SELECT link FROM vip_{chat_type} WHERE expires_at = 0 OR expires_at > ? ORDER BY id ASC", (int(time.time()),), fetch=True)
    failed_vip = []
    unknown_vip = []

    for row in vip_rows:
        target = row[0]

        if chat_type in {"like", "repost"}:
            continue

        result = check_action(api, user_id, chat_type, target)

        if result == CheckResult.AUTH_REQUIRED:
            ask_authorization(vk, peer_id, user_id, chat_type)
            db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
            return
        elif result == CheckResult.NOT_DONE:
            failed_vip.append(target)
        elif result == CheckResult.UNKNOWN:
            unknown_vip.append(target)

    if failed_vip:
        parts = [f"❌ Вы не выполнили VIP-условия!\nПожалуйста, выполните задания и пришлите ссылку заново:\n"]
        for i, target in enumerate(failed_vip, start=1):
            parts.append(f"{i}. {target}")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    if unknown_vip:
        parts = ["⚠️ ВК не отдает данные (кэш). Пожалуйста, подождите 2-3 минуты и пришлите ссылку снова. Не удалось проверить:"]
        for i, target in enumerate(unknown_vip, start=1): parts.append(f"{i}. {target}")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    # --- ПРОВЕРКА ОЧЕРЕДИ ---
    queue_rows = db_exec(f"SELECT link FROM queue_{chat_type} WHERE user_id != ? ORDER BY id DESC LIMIT ?", (user_id, CHECK_LINKS_COUNT), fetch=True)
    failed_queue = []
    unknown_queue = []

    for row in queue_rows:
        target = row[0]
        result = check_action(api, user_id, chat_type, target)

        if result == CheckResult.AUTH_REQUIRED:
            ask_authorization(vk, peer_id, user_id, chat_type)
            db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
            return
        elif result == CheckResult.NOT_DONE:
            failed_queue.append(target)
        elif result == CheckResult.UNKNOWN:
            unknown_queue.append(target)

    if failed_queue:
        parts = [f"❌ Вы не выполнили задания из очереди!\nВыполните их и пришлите ссылку заново:\n"]
        for i, target in enumerate(failed_queue, start=1):
            parts.append(f"{i}. {target}")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    if unknown_queue:
        parts = ["⚠️ ВК не отдает данные по очереди. Пожалуйста, подождите 2-3 минуты и пришлите ссылку снова. Не удалось проверить:"]
        for i, target in enumerate(unknown_queue, start=1): parts.append(f"{i}. {target}")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))
        return

    add_to_queue(vk, peer_id, chat_type, user_id, link)
    db_exec("UPDATE task_queue SET status = 'done' WHERE id = ?", (task_id,))

def worker_loop(worker_id):
    logger.info(f"Воркер {worker_id} запущен")
    while not STOP_EVENT.is_set():
        task = take_task()
        if not task:
            STOP_EVENT.wait(1)
            continue
        task_id, user_id, peer_id, chat_type, link = task
        try:
            vk_session = create_vk_api()
            vk = vk_session.get_api()
            process_task(vk, task_id, user_id, peer_id, chat_type, link)
        except Exception:
            logger.exception(f"Ошибка в воркере {worker_id} при обработке задачи {task_id}")
            db_exec("UPDATE task_queue SET status = 'failed' WHERE id = ?", (task_id,))

# =====================================================================
# ОБРАБОТКА СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    try:
        message = event.obj.message
        if message.get("out"): return

        if message.get("action"): return

        peer_id, user_id = message["peer_id"], message["from_id"]
        if user_id <= 0: return

        if is_banned(user_id) and not is_admin(user_id): return

        text = message.get("text", "").strip()
        cmid = message.get("conversation_message_id")
        message_id = cmid or message.get("id")
        now = time.time()

        if not is_admin(user_id):
            with STATE_LOCK:
                times = user_message_times.get(user_id, [])
                times = [t for t in times if now - t < FLOOD_WINDOW]
                times.append(now)
                user_message_times[user_id] = times

                if len(times) > FLOOD_LIMIT:
                    return

        with STATE_LOCK:
            if message_id:
                key = (peer_id, message_id)
                if key in last_message_ids: return
                last_message_ids[key] = now

        chat_type = CHATS_CONFIG.get(peer_id, "private")
        command = get_payload_command(message)
        lower = text.lower()

        if lower in {"/start", "начать", "привет"}:
            clear_user_messages(vk, peer_id, user_id)
            photo = get_welcome_photo(vk, chat_type)
            send_msg(vk, peer_id, get_welcome_text(chat_type), keyboard=get_main_keyboard(), attachment=photo, track_user_id=user_id)
            return

        if command == "our_chats" or "наши чаты" in lower:
            clear_user_messages(vk, peer_id, user_id)
            lines = ["Наши чаты:\n"]
            for kind, links in CHAT_LINKS.items():
                if links: lines.append(f"{CHAT_NAMES[kind]}:\n{links[0]}\n")
            send_msg(vk, peer_id, "\n".join(lines), keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if command == "how_it_works" or "как это работает" in lower:
            clear_user_messages(vk, peer_id, user_id)
            send_msg(vk, peer_id, get_how_it_works_text(), keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if command == "vip_info" or "заказать vip" in lower:
            clear_user_messages(vk, peer_id, user_id)
            text = (
                "⬇️ У нас можно заказать ⬇️\n\n"
                "📈 Продвижение страницы/сообщества.\n"
                "👥 Друзей на вашу страницу.\n"
                "🟨 Чат под ключ, как у нас.\n"
                "🌐 Бот ИИ - создает посты за вас.\n"
                "🎁 Бот Автомат - работает в чатах за вас.\n\n"
                f"💬 По всем вопросам: [id{ADMIN_ID}|Написать админу]"
            )
            send_msg(vk, peer_id, text, keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if command == "rules" or "правила чата" in lower:
            clear_user_messages(vk, peer_id, user_id)
            send_msg(vk, peer_id, rules_text(), keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if text.startswith("/") and is_admin(user_id):
            if cmid: schedule_delete(peer_id, cmid, 0)
            handle_admin_command(vk, peer_id, user_id, text, chat_type)
            return

        if chat_type == "private":
            return

        if not LINK_PATTERN.search(text):
            send_msg(vk, peer_id, "Пожалуйста, отправьте ссылку.", track_user_id=user_id, delete_after=30)
            return
        if cmid:
            schedule_delete(peer_id, cmid, 0)

        clear_user_messages(vk, peer_id, user_id)

        with STATE_LOCK:
            previous = last_command_times.get((peer_id, user_id), 0)
            too_fast = now - previous < COMMAND_COOLDOWN
            last_command_times[(peer_id, user_id)] = now
        if too_fast: return

        link = normalize_link(text, vk)
        if not link or not link_allowed(chat_type, link):
            send_msg(vk, peer_id, f"Нужна {link_type_description(chat_type)}.", track_user_id=user_id, delete_after=30)
            return

        if is_admin(user_id):
            add_to_queue(vk, peer_id, chat_type, user_id, link)
            return

        if not load_user_token(user_id):
            ask_authorization(vk, peer_id, user_id, chat_type)
            return

        error = enqueue_task(user_id, peer_id, chat_type, link)
        if error:
            send_msg(vk, peer_id, error, track_user_id=user_id, delete_after=30)
            return

    except Exception:
        logger.exception("Ошибка обработки сообщения")

# =====================================================================
# ОЧИСТКА И БЭКАПЫ
# =====================================================================
def backup_database():
    backup_dir = os.path.join(os.path.dirname(DB_PATH), "backups")
    os.makedirs(backup_dir, exist_ok=True)

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(backup_dir, f"bot_backup_{timestamp}.db")

    try:
        with database() as source:
            target = sqlite3.connect(backup_path)
            source.backup(target)
            target.close()

        check_conn = sqlite3.connect(backup_path)
        check_conn.execute("SELECT 1")
        check_conn.close()
        logger.info(f"Резервная копия базы создана: {backup_path}")

        backups = sorted([f for f in os.listdir(backup_dir) if f.startswith("bot_backup_")])
        if len(backups) > 3:
            for old_file in backups[:-3]:
                os.remove(os.path.join(backup_dir, old_file))
    except Exception:
        logger.exception("Ошибка при создании резервной копии базы")

def cleanup_memory():
    cutoff = time.time() - 3600
    with STATE_LOCK:
        for k, t in list(last_message_ids.items()):
            if t < cutoff: last_message_ids.pop(k, None)
        for k, t in list(last_command_times.items()):
            if t < cutoff: last_command_times.pop(k, None)
        for k, entries in list(tracked_messages.items()):
            fresh = [e for e in entries if e[1] >= cutoff]
            if fresh: tracked_messages[k] = fresh
            else: tracked_messages.pop(k, None)

    # Чистим просроченный кеш проверок и списков друзей
    now = time.time()
    with CHECK_CACHE_LOCK:
        for k, (name, ts) in list(CHECK_CACHE.items()):
            live_ttl = CHECK_CACHE_TTL_DONE if name == "done" else CHECK_CACHE_TTL_UNKNOWN
            if not live_ttl or now - ts >= live_ttl:
                CHECK_CACHE.pop(k, None)
        for uid, (ids, ts) in list(FRIENDS_CACHE.items()):
            if now - ts >= FRIENDS_CACHE_TTL:
                FRIENDS_CACHE.pop(uid, None)

def cleanup_database():
    now = int(time.time())
    with database(write=True) as conn:
        conn.execute("DELETE FROM auth_sessions WHERE created_at < ?", (now - AUTH_SESSION_TTL,))
        conn.execute("DELETE FROM task_queue WHERE status IN ('pending', 'processing', 'done') AND created_at < ?", (now - TASK_TTL,))
        conn.execute("DELETE FROM queue_events WHERE created_at < ?", (now - 7 * 86400,))
        for chat_type in CHAT_TYPES:
            rows = conn.execute(
                "SELECT id FROM queue_events WHERE chat_type = ? ORDER BY id DESC LIMIT ?",
                (chat_type, NEW_FOREIGN_LINKS_REQUIRED + 1),
            ).fetchall()
            ids = [r[0] for r in rows]
            if ids:
                placeholders = ",".join("?" * len(ids))
                conn.execute(
                    f"DELETE FROM queue_events WHERE chat_type = ? AND id NOT IN ({placeholders})",
                    (chat_type, *ids),
                )
            conn.execute(f"DELETE FROM vip_{chat_type} WHERE expires_at > 0 AND expires_at <= ?", (now,))

def maintenance_loop():
    last_backup = time.time()
    last_db_check = 0
    while not STOP_EVENT.is_set():
        try:
            cleanup_memory()
            cleanup_database()

            if time.time() - last_backup > 86400:
                backup_database()
                last_backup = time.time()

            if time.time() - last_db_check > 3600:
                try:
                    with database() as conn:
                        conn.execute("PRAGMA quick_check")
                    last_db_check = time.time()
                except Exception: logger.exception("Ошибка проверки целостности базы")
        except Exception:
            logger.exception("Ошибка фонового обслуживания базы")

        STOP_EVENT.wait(60)

# =====================================================================
# ЗАПУСК
# =====================================================================
def handle_sigterm(signum, frame):
    logger.info("Получен сигнал остановки. Завершаю работу...")
    STOP_EVENT.set()
    with delete_condition:
        delete_condition.notify_all()

def validate_service_tokens():
    """Проверяем сервисные токены живым запросом и логируем результат."""
    if not SERVICE_TOKENS:
        logger.warning("[SERVICE] Сервисные токены не заданы (USER_TOKEN_1/USER_TOKEN_2). Запасной канал проверки друзей отключен.")
        return
    working = 0
    for i, token in enumerate(SERVICE_TOKENS, start=1):
        try:
            api = create_vk_api(token).get_api()
            info = api_call(api.users.get, user_ids="")
            if info:
                working += 1
            else:
                logger.warning(f"[SERVICE] Сервисный токен {i} вернул пустой ответ")
        except Exception as exc:
            logger.warning(f"[SERVICE] Сервисный токен {i} недействителен: {exc}")
    logger.info(f"[SERVICE] Инициализировано сервисных токенов: {working} из {len(SERVICE_TOKENS)}")

def validate_settings():
    missing = [name for name, value in (("VK_TOKEN", VK_TOKEN), ("VK_CLIENT_ID", CLIENT_ID)) if not value]
    if missing: raise RuntimeError("Не заданы обязательные переменные: " + ", ".join(missing))
    if GROUP_ID <= 0 or ADMIN_ID <= 0: raise RuntimeError("VK_GROUP_ID и ADMIN_ID должны быть положительными.")
    if not 1 <= PORT <= 65535: raise RuntimeError("PORT должен быть от 1 до 65535.")
    parsed = urlparse(REDIRECT_URI)
    if parsed.scheme != "https" or not parsed.netloc: raise RuntimeError("VK_REDIRECT_URI должен быть полным HTTPS-адресом.")

def main():
    validate_settings()
    init_db()
    validate_service_tokens()

    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigterm)

    REQUIRED_THREADS.append(threading.Thread(target=deletion_loop, daemon=True))
    REQUIRED_THREADS.append(threading.Thread(target=maintenance_loop, daemon=True))
    for i in range(WORKER_COUNT):
        REQUIRED_THREADS.append(threading.Thread(target=worker_loop, args=(i,), daemon=True))
    REQUIRED_THREADS.append(threading.Thread(target=run_flask, daemon=True))

    for t in REQUIRED_THREADS: t.start()

    logger.info("Бот успешно запущен (версия: кеш друзей v3)")

    backoff = 5
    while not STOP_EVENT.is_set():
        try:
            vk_session = create_vk_api()
            vk = vk_session.get_api()
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID, wait=25)
            backoff = 5

            for event in longpoll.listen():
                if STOP_EVENT.is_set(): break
                if event.type == VkBotEventType.MESSAGE_NEW: process_message(vk, event)

        except Exception:
            if STOP_EVENT.is_set(): break
            logger.exception(f"Ошибка LongPoll. Перезапуск через {backoff} сек.")
            STOP_EVENT.wait(backoff)
            backoff = min(backoff * 2, 60)

if __name__ == "__main__":
    main()
