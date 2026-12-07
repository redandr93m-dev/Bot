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
# ЛОГИ
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s [%(threadName)s]: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("vkbot")

def log_thread_exception(args):
    logger.critical(
        "Аварийно завершился поток %s",
        args.thread.name if args.thread else "unknown",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )

threading.excepthook = log_thread_exception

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

SERVICE_TOKENS = [
    os.environ.get("USER_TOKEN_1", "").strip(),
    os.environ.get("USER_TOKEN_2", "").strip(),
]
SERVICE_TOKENS = [t for t in SERVICE_TOKENS if t]
SERVICE_TOKEN_INDEX = 0
SERVICE_TOKEN_LOCK = threading.Lock()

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

DB_LOCK = threading.RLock()
API_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()
LAST_API_CALL = 0.0
last_message_ids = {}
last_command_times = {}
tracked_messages = {}
http_local = threading.local()
cipher = None

CHAT_NAMES = {
    "like": "Лайки 15/5 | Хаген",
    "repost": "Репосты 15/5 | Хаген",
    "comment": "Комментарии 15/5 | Хаген",
    "subscribe": "Подписки 15/5 | Хаген",
    "friend": "Друзья 15/5 | Хаген",
}
CHAT_TYPES = frozenset(CHAT_NAMES)
CHATS_CONFIG = {
    2000000006: "like",
    2000000009: "repost",
    2000000007: "comment",
    2000000008: "subscribe",
    2000000010: "friend",
}

CHAT_LINKS = {
    "like": ["https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU="],
    "repost": ["https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7"],
    "comment": ["https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk"],
    "subscribe": ["https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb"],
    "friend": ["https://vk.me/join/AZQ1d_l1ZCr87F1TsepJuxEl"],
}

PHOTO_IDS = {
    "like": "photo-243802986_456239029",
    "repost": "photo-243802986_456239027",
    "subscribe": "photo-243802986_456239025",
    "comment": "photo-243802986_456239023",
    "friend": "photo-243802986_456239031",
}

ALLOWED_LINK_TYPES = {
    "like": {"wall"},
    "repost": {"wall"},
    "comment": {"wall", "video", "clip"},
    "subscribe": {"club", "public"},
    "friend": {"id"},
}

def validate_settings():
    global cipher
    missing = [name for name, value in (("VK_TOKEN", VK_TOKEN), ("VK_CLIENT_ID", CLIENT_ID), ("TOKEN_ENCRYPTION_KEY", ENCRYPTION_KEY)) if not value]
    if missing: raise RuntimeError("Не заданы переменные: " + ", ".join(missing))
    if GROUP_ID <= 0 or ADMIN_ID <= 0: raise RuntimeError("VK_GROUP_ID и ADMIN_ID должны быть > 0.")
    if not 1 <= PORT <= 65535: raise RuntimeError("PORT должен быть от 1 до 65535.")
    parsed = urlparse(REDIRECT_URI)
    if parsed.scheme != "https" or not parsed.netloc: raise RuntimeError("VK_REDIRECT_URI должен быть полным HTTPS-адресом.")
    try: cipher = Fernet(ENCRYPTION_KEY.encode("ascii"))
    except Exception: raise RuntimeError("Некорректный TOKEN_ENCRYPTION_KEY.") from None

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
@contextmanager
def database(write=False, lock_timeout=None):
    acquired = DB_LOCK.acquire(timeout=lock_timeout) if lock_timeout else DB_LOCK.acquire()
    if not acquired: raise TimeoutError("База занята.")
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        if write: conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write: conn.commit()
    except Exception:
        if conn: conn.rollback()
        raise
    finally:
        if conn: conn.close()
        DB_LOCK.release()

def db_exec(query, params=(), fetch=False):
    with database(write=not fetch) as conn:
        cursor = conn.execute(query, params)
        if fetch: return cursor.fetchall()
        return cursor.lastrowid

def ensure_column(conn, table, column, definition):
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

def encrypt_token(token): return "fernet:" + cipher.encrypt(token.encode("utf-8")).decode("ascii")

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
                CREATE TABLE IF NOT EXISTS applied_tasks (task_id INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL);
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
            rows = conn.execute("SELECT user_id, access_token FROM user_tokens").fetchall()
            for user_id, value in rows:
                if value and not value.startswith("fernet:"):
                    conn.execute("UPDATE user_tokens SET access_token = ? WHERE user_id = ?", (encrypt_token(value), user_id))
            conn.execute("DELETE FROM task_queue WHERE id IN (SELECT task_id FROM applied_tasks)")
            conn.execute("UPDATE task_queue SET status = 'pending', started_at = 0 WHERE status = 'processing'")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    logger.info("База данных готова")

def load_user_token(user_id):
    rows = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not rows or not rows[0][0]: return None
    value = rows[0][0]
    try:
        if not value.startswith("fernet:"): return None
        return cipher.decrypt(value[7:].encode("ascii")).decode("utf-8")
    except Exception:
        return None

def is_admin(user_id): return bool(db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True))
def is_banned(user_id): return bool(db_exec("SELECT 1 FROM banned_users WHERE user_id = ?", (user_id,), fetch=True))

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

def close_http_session():
    session = getattr(http_local, "session", None)
    if session: session.close(); del http_local.session

def create_vk_api(token=None):
    return vk_api.VkApi(token=token or VK_TOKEN, api_version="5.199", session=get_http_session())

def get_service_api():
    global SERVICE_TOKEN_INDEX
    if not SERVICE_TOKENS: return None
    with SERVICE_TOKEN_LOCK:
        SERVICE_TOKEN_INDEX = (SERVICE_TOKEN_INDEX + 1) % len(SERVICE_TOKENS)
        token = SERVICE_TOKENS[SERVICE_TOKEN_INDEX]
    return create_vk_api(token).get_api()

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
    try:
        while not STOP_EVENT.is_set():
            with delete_condition:
                while not delete_heap and not STOP_EVENT.is_set():
                    delete_condition.wait(timeout=1)
                if STOP_EVENT.is_set(): break
                delay = delete_heap[0][0] - time.monotonic()
                if delay > 0:
                    delete_condition.wait(timeout=delay)
                    continue
                _, _, peer_id, cmid = heapq.heappop(delete_heap)
            try:
                if STOP_EVENT.wait(0.1): break
                vk.messages.delete(peer_id=peer_id, cmids=str(cmid), delete_for_all=1)
            except ApiError as e:
                logger.error(f"[DELETE] Ошибка ВК: {e}")
            except Exception as e:
                logger.error(f"[DELETE] Ошибка: {e}")
    finally:
        close_http_session()

def send_msg(vk, peer_id, text, keyboard=None, attachment=None, track_user_id=None, delete_after=None):
    kwargs = {"peer_id": peer_id, "message": text, "random_id": random.randint(1, 2147483647)}
    if keyboard: kwargs["keyboard"] = keyboard.get_keyboard()
    if attachment: kwargs["attachment"] = attachment
    
    result = None
    for attempt in range(3):
        try:
            result = vk.messages.send(**kwargs)
            break
        except ApiError as exc:
            if getattr(exc, "code", None) not in {6, 9, 10} or attempt == 2: return None
            time.sleep(2)
        except Exception:
            if attempt == 2: return None
            time.sleep(2)
            
    if not result: return None

    cmid = None
    if isinstance(result, dict):
        cmid = result.get("conversation_message_id")
    elif isinstance(result, int):
        try:
            response = vk.messages.getById(message_ids=str(result))
            items = response.get("items", [])
            if items:
                for item in items:
                    if item.get("peer_id") == peer_id:
                        cmid = item.get("conversation_message_id")
                        break
            else:
                logger.error(f"[SEND] Не удалось получить cmid для сообщения {result}")
        except Exception as e:
            logger.error(f"[SEND] Ошибка getById: {e}")

    if cmid and track_user_id:
        with STATE_LOCK:
            key = (peer_id, track_user_id)
            entries = tracked_messages.setdefault(key, [])
            entries.append((cmid, time.time()))
            tracked_messages[key] = entries[-10:]
            
    if cmid and delete_after is not None: 
        schedule_delete(peer_id, cmid, delete_after)
        
    return result

def clear_user_messages(vk, peer_id, user_id):
    with STATE_LOCK:
        entries = tracked_messages.pop((peer_id, user_id), [])
    for cmid, _ in entries: schedule_delete(peer_id, cmid, 0)

def get_user_name(user_id):
    try:
        vk = create_vk_api().get_api()
        res = vk.users.get(user_ids=user_id)
        if res and len(res) > 0: return res[0].get("first_name", "Пользователь")
    except Exception: pass
    return "Пользователь"

# =====================================================================
# АВТОРИЗАЦИЯ И ВИЗУАЛ
# =====================================================================
def get_auth_url(user_id):
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(32)
    db_exec("INSERT OR REPLACE INTO auth_sessions (user_id, code_verifier, device_id, state, created_at) VALUES (?, ?, '', ?, ?)", (user_id, verifier, state, int(time.time())))
    params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "scope": "wall,friends,groups,likes,offline", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return "https://id.vk.ru/authorize?" + urlencode(params)

def ask_authorization(vk, peer_id, user_id, chat_type="subscribe"):
    kb = VkKeyboard(inline=True)
    kb.add_openlink_button("🔐 Авторизоваться", link=get_auth_url(user_id))
    user_name = get_user_name(user_id)
    text = (
        f"🎉 [id{user_id}|{user_name}], добро пожаловать в чат!\n\n"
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
    photo = PHOTO_IDS.get(chat_type)
    send_msg(vk, peer_id, text, keyboard=kb, attachment=photo, track_user_id=user_id, delete_after=MESSAGE_TTL)

def get_welcome_text(chat_type, user_id):
    if chat_type == "subscribe":
        return (
            f"👋 [id{user_id}|Привет]!\n\n"
            "🎉 Добро пожаловать в чат Подписки 15/5!\n\n"
            "Здесь мы помогаем друг другу набрать живых подписчиков в сообщества абсолютно бесплатно. 🤝\n\n"
            "📌 Как добавить свою группу?\n"
            "1️⃣ Авторизуйся в боте (1 раз).\n"
            "2️⃣ Подпишись на все VIP-сообщества (они обязательны).\n"
            "3️⃣ Подпишись на 15 последних групп из очереди.\n"
            "4️⃣ Отправь боту ссылку на свою группу.\n\n"
            "👇 Нажми на кнопку ниже, чтобы посмотреть очередь или правила."
        )
    
    return (
        f"👋 [id{user_id}|Привет]!\n\n"
        "🧪 Добро пожаловать в нашу тестовую лабораторию!\n\n"
        "Этот чат пока работает в тестовом режиме. Иногда бот может «задуматься» или выдать ошибку.\n\n"
        f"Если что-то сломалось — не пугайтесь! Просто сообщите нам: [id{ADMIN_ID}|написать админу].\n\n"
        "🎁 Бонус: За нахождение 3-х реальных багов или ошибок мы подарим вам VIP на неделю бесплатно!\n\n"
        "Спасибо, что помогаете нам становиться лучше!"
    )

def get_main_keyboard():
    kb = VkKeyboard(one_time=False)
    kb.add_button("⭐ ЗАКАЗАТЬ ВИП ⭐", color=VkKeyboardColor.POSITIVE, payload={"cmd": "vip_info"})
    kb.add_line()
    # kb.add_button("НАШИ ЧАТЫ", color=VkKeyboardColor.PRIMARY, payload={"cmd": "our_chats"})
    # kb.add_button("ПРАВИЛА ЧАТА", color=VkKeyboardColor.PRIMARY, payload={"cmd": "rules"})
    kb.add_button("ПРАВИЛА ЧАТА", color=VkKeyboardColor.PRIMARY, payload={"cmd": "rules"})
    return kb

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

@app.teardown_appcontext
def close_request_http_session(exception=None): close_http_session()

@app.route("/")
def index(): return "Bot is running!"

@app.route("/health")
def health():
    if STOP_EVENT.is_set(): return "Stopping", 503
    if not REQUIRED_THREADS: return "Starting", 503
    if not all(thread.is_alive() for thread in REQUIRED_THREADS): return "Degraded", 503
    try:
        with database(lock_timeout=0.5) as conn: conn.execute("SELECT 1").fetchone()
    except Exception: return "Database error", 503
    return "OK", 200

@app.route("/callback", methods=["GET", "POST"])
def callback():
    if STOP_EVENT.is_set(): return "Сервис останавливается", 503
    params = request.args if request.method == "GET" else request.form
    if params.get("error"): return "Авторизация отменена.", 400
    code, state, device_id = params.get("code", ""), params.get("state", ""), params.get("device_id", "")
    if not code or not state or len(code) > 8192 or len(state) > 256: return "Ошибка параметров", 400
    with database(write=True) as conn:
        session = conn.execute("SELECT user_id, code_verifier FROM auth_sessions WHERE state = ? AND created_at >= ?", (state, int(time.time()) - AUTH_SESSION_TTL)).fetchone()
        if session: conn.execute("DELETE FROM auth_sessions WHERE state = ?", (state,))
    if not session: return "Сессия истекла", 400
    user_id, verifier = session
    payload = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "code_verifier": verifier, "device_id": device_id, "state": state}
    if CLIENT_SECRET: payload["client_secret"] = CLIENT_SECRET
    try:
        response = requests.post("https://id.vk.ru/oauth2/auth", data=payload, timeout=(10, 20))
        if response.status_code != 200: return "Ошибка сервера", 502
        data = response.json()
    except Exception: return "Сетевая ошибка", 502
    token = data.get("access_token")
    if not token or str(data.get("user_id")) != str(user_id): return "Отказ VK ID", 403
    db_exec("INSERT OR REPLACE INTO user_tokens (user_id, access_token) VALUES (?, ?)", (user_id, encrypt_token(token)))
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
LINK_PATTERN = re.compile(r"(https?://[^\s]+|www\.[^\s]+)", re.IGNORECASE)
OBJECT_PATTERN = re.compile(r"^(wall|video|clip|club|public|id)(-?\d+)(?:_(\d+))?$", re.IGNORECASE)

def normalize_link(text, vk):
    match = LINK_PATTERN.search(text)
    if not match: return None
    raw = match.group(0).rstrip(".,;!)]}")
    if not raw.lower().startswith(("http://", "https://")): raw = "https://" + raw
    parsed = urlparse(raw)
    
    if "vk.com" not in parsed.netloc and "vk.ru" not in parsed.netloc:
        return raw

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
    if not resolved: return None
    if resolved.get("type") == "user": return f"https://vk.com/id{resolved['object_id']}"
    if resolved.get("type") in {"group", "page"}: return f"https://vk.com/club{resolved['object_id']}"
    return None

def parse_link(link):
    if not link.startswith(("http://", "https://")): link = "https://" + link
    match = OBJECT_PATTERN.fullmatch(urlparse(link).path.strip("/"))
    if not match: return None
    return match.group(1).lower(), int(match.group(2)), int(match.group(3) or 0)

def link_allowed(chat_type, link):
    parsed = parse_link(link)
    if not parsed: return False
    kind, _, _ = parsed
    return kind in ALLOWED_LINK_TYPES.get(chat_type, set())

def link_type_description(chat_type):
    return {"like": "ссылку на запись", "repost": "ссылку на запись", "comment": "ссылку на запись или видео", "subscribe": "ссылку на сообщество", "friend": "ссылку на профиль"}.get(chat_type, "ссылку")

# =====================================================================
# ПРОВЕРКА ДЕЙСТВИЙ
# =====================================================================
def comment_has_enough_words(text):
    text = re.sub(r"\[[^|\]]+\|([^\]]+)\]", r"\1", text or "")
    words = re.findall(r"[^\W_]+(?:[-'][^\W_]+)*", text, flags=re.UNICODE)
    return len(words) >= 4

def comments_contain_action(api, kind, owner, item, user_id):
    has_nested = False
    for page in range(MAX_COMMENT_PAGES):
        params = {"owner_id": owner, "count": 100, "offset": page * 100, "sort": "desc"}
        if kind == "wall":
            params["post_id"] = item
            response = api_call(api.wall.getComments, **params)
        else:
            params["video_id"] = item
            response = api_call(api.video.getComments, **params)
        items = response.get("items", [])
        for comment in items:
            if comment.get("from_id") == user_id and comment_has_enough_words(comment.get("text", "")): return CheckResult.DONE
            thread = comment.get("thread") or {}
            for reply in thread.get("items") or []:
                if reply.get("from_id") == user_id and comment_has_enough_words(reply.get("text", "")): return CheckResult.DONE
            if thread.get("count", 0) > 0: has_nested = True
        total = response.get("count")
        if not items: return CheckResult.UNKNOWN if has_nested else CheckResult.NOT_DONE
        if total is None: return CheckResult.UNKNOWN
        if (page + 1) * 100 >= total: return CheckResult.UNKNOWN if has_nested else CheckResult.NOT_DONE
    return CheckResult.UNKNOWN

def check_profile_subscription(api, user_id, target_user_id):
    if user_id == target_user_id: return CheckResult.NOT_DONE
    for page in range(10):
        response = api_call(api.users.getFollowers, user_id=target_user_id, offset=page * 1000, count=1000)
        if not isinstance(response, dict): return CheckResult.UNKNOWN
        items = response.get("items")
        total = response.get("count")
        if not isinstance(items, list) or not isinstance(total, int): return CheckResult.UNKNOWN
        for follower in items:
            follower_id = follower.get("id") if isinstance(follower, dict) else follower
            if str(follower_id) == str(user_id): return CheckResult.DONE
        if page * 1000 + len(items) >= total: return CheckResult.NOT_DONE
        if not items: return CheckResult.UNKNOWN
    return CheckResult.UNKNOWN

def check_repost(api, user_id, owner_id, post_id):
    for page in range(MAX_REPOST_PAGES):
        response = api_call(api.wall.get, owner_id=user_id, count=100, offset=page * 100, filter="owner")
        if not isinstance(response, dict): return CheckResult.UNKNOWN
        items = response.get("items")
        total = response.get("count")
        if not isinstance(items, list) or not isinstance(total, int): return CheckResult.UNKNOWN
        for post in items:
            originals = list(post.get("copy_history") or [])
            while originals:
                original = originals.pop()
                if original.get("owner_id") == owner_id and original.get("id") == post_id: return CheckResult.DONE
                originals.extend(original.get("copy_history") or [])
        if page * 100 + len(items) >= total: return CheckResult.NOT_DONE
        if not items: return CheckResult.UNKNOWN
    return CheckResult.UNKNOWN

def check_action(api, user_id, chat_type, target_link):
    parsed = parse_link(target_link)
    if not parsed or not link_allowed(chat_type, target_link): return CheckResult.UNKNOWN
    kind, owner, item = parsed
    try:
        if chat_type == "like":
            donor_api = get_service_api()
            if not donor_api: return CheckResult.UNKNOWN
            response = api_call(donor_api.likes.getList, type="post", owner_id=owner, item_id=item, count=1000)
            if not isinstance(response, dict): return CheckResult.UNKNOWN
            return CheckResult.DONE if user_id in response.get("items", []) else CheckResult.NOT_DONE

        if chat_type == "repost": return check_repost(api, user_id, owner, item)
        if chat_type == "comment": return comments_contain_action(api, kind, owner, item, user_id)

        if chat_type == "subscribe":
            if kind in {"club", "public"}:
                response = api_call(api.groups.isMember, group_id=abs(owner), user_id=user_id)
                if isinstance(response, dict): response = response.get("member")
                if response not in (0, 1): return CheckResult.UNKNOWN
                return CheckResult.DONE if response == 1 else CheckResult.NOT_DONE
            if kind == "id": return check_profile_subscription(api, user_id, owner)
            return CheckResult.UNKNOWN

        if chat_type == "friend":
            if owner == user_id: return CheckResult.NOT_DONE
            response = api_call(api.friends.areFriends, user_ids=str(owner))
            if not isinstance(response, list) or not response: return CheckResult.UNKNOWN
            status = response[0].get("friend_status")
            if status in {1, 3}: return CheckResult.DONE
            if status in {0, 2}: return CheckResult.NOT_DONE
            return CheckResult.UNKNOWN

    except AuthenticationRequired: return CheckResult.AUTH_REQUIRED
    except VerificationUnavailable: return CheckResult.UNKNOWN
    except ApiError: return CheckResult.UNKNOWN
    except requests.RequestException: return CheckResult.UNKNOWN
    return CheckResult.UNKNOWN

# =====================================================================
# ОЧЕРЕДЬ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link, task_id=None):
    if chat_type not in CHAT_TYPES: return False
    admin = is_admin(user_id)
    error, position, already = None, None, False

    with database(write=True) as conn:
        if task_id is not None:
            already = bool(conn.execute("SELECT 1 FROM applied_tasks WHERE task_id = ?", (task_id,)).fetchone())
        
        if not already:
            if not admin:
                total_queue = conn.execute(f"SELECT COUNT(*) FROM queue_{chat_type} WHERE user_id != ?", (user_id,)).fetchone()[0]
                
                if total_queue < QUEUE_LIMIT:
                    last_event = conn.execute("SELECT id FROM queue_events WHERE chat_type = ? AND user_id = ? ORDER BY id DESC LIMIT 1", (chat_type, user_id)).fetchone()
                    if last_event:
                        newer = conn.execute("SELECT COUNT(*) FROM queue_events WHERE chat_type = ? AND id > ? AND user_id != ?", (chat_type, last_event[0], user_id)).fetchone()[0]
                        remaining = NEW_FOREIGN_LINKS_REQUIRED - newer
                        if remaining > 0: 
                            error = f"Снова прислать ссылку вы сможете после {NEW_FOREIGN_LINKS_REQUIRED} чужих публикаций (осталось: {remaining})."
            
            if not error:
                conn.execute(f"DELETE FROM queue_{chat_type} WHERE link = ? AND user_id = ?", (link, user_id))
                conn.execute(f"INSERT INTO queue_{chat_type} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
                conn.execute("INSERT INTO queue_events (chat_type, user_id, created_at) VALUES (?, ?, ?)", (chat_type, user_id, int(time.time())))
                conn.execute(f"DELETE FROM queue_{chat_type} WHERE id NOT IN (SELECT id FROM queue_{chat_type} ORDER BY id DESC LIMIT ?)", (QUEUE_LIMIT,))
                position = conn.execute(f"SELECT COUNT(*) FROM queue_{chat_type} WHERE user_id != ?", (user_id,)).fetchone()[0]
                if task_id is not None:
                    conn.execute("INSERT INTO applied_tasks(task_id, applied_at) VALUES (?, ?)", (task_id, int(time.time())))

    if already: return True
    if error:
        user_name = get_user_name(user_id)
        send_msg(vk, peer_id, f"⚠️ [id{user_id}|{user_name}], {error}", track_user_id=user_id, delete_after=MESSAGE_TTL)
        return False

    photo = PHOTO_IDS.get(chat_type)
    user_name = get_user_name(user_id)
    msg = (
        f"✅ [id{user_id}|{user_name}], всё выполнено.\n"
        f"✅ Ждём, через {NEW_FOREIGN_LINKS_REQUIRED} публикаций.\n"
        f"✅ Спасибо, за Вашу активность.\n\n"
        f"🔗 Ваша ссылка: {link}\n"
        f"📊 Ваша позиция в очереди: {position} из {QUEUE_LIMIT}"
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
    return None

def take_task():
    with database(write=True) as conn:
        task = conn.execute("SELECT id, user_id, peer_id, chat_type, link FROM task_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1").fetchone()
        if task: conn.execute("UPDATE task_queue SET status = 'processing', started_at = ? WHERE id = ?", (int(time.time()), task[0]))
    return task

def process_task(vk, task_id, user_id, peer_id, chat_type, link):
    if chat_type not in CHAT_TYPES: return
    if task_already_applied(task_id): return

    if is_admin(user_id):
        add_to_queue(vk, peer_id, chat_type, user_id, link, task_id=task_id)
        return

    token = load_user_token(user_id)
    if not token:
        ask_authorization(vk, peer_id, user_id, chat_type)
        return

    api = create_vk_api(token).get_api()

    if chat_type in {"like", "repost", "comment"}:
        try:
            user_info = api_call(api.users.get, user_ids=str(user_id), fields="is_closed")
            if user_info and user_info[0].get("is_closed"):
                user_name = get_user_name(user_id)
                send_msg(vk, peer_id, f"⚠️ [id{user_id}|{user_name}], у вас закрытый профиль.", track_user_id=user_id, delete_after=MESSAGE_TTL)
                return
        except Exception: pass

    time.sleep(20)

    user_name = get_user_name(user_id)
    send_msg(vk, peer_id, f"⏳ [id{user_id}|{user_name}], начинаю проверку ваших заданий, ожидайте...", track_user_id=user_id, delete_after=30)

    vip_rows = db_exec(f"SELECT link FROM vip_{chat_type} WHERE expires_at = 0 OR expires_at > ? ORDER BY id ASC", (int(time.time()),), fetch=True)
    failed_vip = []

    for row in vip_rows:
        target = row[0]
        result = check_action(api, user_id, chat_type, target)
        if result == CheckResult.AUTH_REQUIRED:
            ask_authorization(vk, peer_id, user_id, chat_type)
            return
        elif result == CheckResult.NOT_DONE:
            failed_vip.append(target)

    if failed_vip:
        parts = [f"⚠️ [id{user_id}|{user_name}], к сожалению, вы пока не выполнили все VIP-условия.\n", "👇 Пожалуйста, подпишитесь на эти сообщества/профили и пришлите ссылку заново:\n"]
        for i, target in enumerate(failed_vip, start=1): parts.append(f"{i}. {target}")
        parts.append(f"\n💡 Если вы уверены, что подписались, подождите 2-3 минуты (ВК обновляет кэш) и попробуйте снова.")
        parts.append(f"👑 Вопросы и VIP: [id{ADMIN_ID}|Написать админу]")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        return

    queue_rows = db_exec(f"SELECT link FROM queue_{chat_type} WHERE user_id != ? ORDER BY id DESC LIMIT ?", (user_id, CHECK_LINKS_COUNT), fetch=True)
    failed_queue = []

    for row in queue_rows:
        target = row[0]
        result = check_action(api, user_id, chat_type, target)
        if result == CheckResult.AUTH_REQUIRED:
            ask_authorization(vk, peer_id, user_id, chat_type)
            return
        elif result == CheckResult.NOT_DONE:
            failed_queue.append(target)

    if failed_queue:
        parts = [f"⚠️ [id{user_id}|{user_name}], осталось выполнить несколько условий из очереди.\n", "👇 Подпишитесь на эти ссылки и пришлите свою ссылку снова:\n"]
        for i, target in enumerate(failed_queue, start=1): parts.append(f"{i}. {target}")
        parts.append(f"\n💡 Если вы уже подписались, подождите пару минут и попробуйте снова.")
        parts.append(f"👑 Вопросы и VIP: [id{ADMIN_ID}|Написать админу]")
        clear_user_messages(vk, peer_id, user_id)
        send_msg(vk, peer_id, "\n".join(parts), track_user_id=user_id, delete_after=MESSAGE_TTL)
        return

    add_to_queue(vk, peer_id, chat_type, user_id, link, task_id=task_id)

def task_already_applied(task_id):
    if task_id is None: return False
    return bool(db_exec("SELECT 1 FROM applied_tasks WHERE task_id = ?", (task_id,), fetch=True))

def worker_loop(worker_id):
    try:
        while not STOP_EVENT.is_set():
            task = None
            try:
                task = take_task()
                if not task:
                    STOP_EVENT.wait(2)
                    continue
                task_id, user_id, peer_id, chat_type, link = task
                vk = create_vk_api().get_api()
                process_task(vk, task_id, user_id, peer_id, chat_type, link)
            except Exception:
                logger.exception(f"Ошибка воркера {worker_id}")
                if not task: STOP_EVENT.wait(5)
            finally:
                if task:
                    try: db_exec("DELETE FROM task_queue WHERE id = ?", (task[0],))
                    except Exception: pass
    finally:
        close_http_session()

# =====================================================================
# ОБРАБОТКА СООБЩЕНИЙ
# =====================================================================
def get_payload_command(message):
    payload = message.get("payload")
    if not payload: return None
    try:
        if isinstance(payload, str): payload = json.loads(payload)
        if isinstance(payload, dict): return payload.get("command")
    except Exception: pass
    return None

def process_message(vk, event):
    try:
        message = event.obj.message
        if message.get("out"): return
        if message.get("action"): return

        peer_id, user_id = message["peer_id"], message["from_id"]
        if user_id <= 0: return
        if user_id != ADMIN_ID and is_banned(user_id): return

        text = message.get("text", "").strip()
        cmid = message.get("conversation_message_id")
        message_id = cmid or message.get("id")
        now = time.time()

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
            send_msg(vk, peer_id, get_welcome_text(chat_type, user_id), keyboard=get_main_keyboard(), attachment=PHOTO_IDS.get(chat_type), track_user_id=user_id)
            return

        if command == "our_chats" or "наши чаты" in lower:
            clear_user_messages(vk, peer_id, user_id)
            msg = ("💬 Наши чаты:\n\n⚠️ Внимание! Чат находится в процессе тестирования.\nВозможны небольшие задержки при проверке ссылок. Спасибо за ваше терпение и понимание! ❤️\n\n")
            for kind, links in CHAT_LINKS.items():
                if links: msg += f"👉 {CHAT_NAMES[kind]}:\n{links[0]}\n\n"
            msg += f"📜 Ознакомьтесь с правилами чата или напишите админу: {ADMIN_LINK}"
            send_msg(vk, peer_id, msg, keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if command == "vip_info" or "заказать vip" in lower:
            clear_user_messages(vk, peer_id, user_id)
            text = ("⬇️ У нас можно заказать ⬇️\n\n📈 Продвижение страницы/сообщества.\n👥 Друзей на вашу страницу.\n🟨 Чат под ключ, как у нас.\n🌐 Бот ИИ - создает посты за вас.\n🎁 Бот Автомат - работает в чатах за вас.\n\n" f"💬 По всем вопросам: [id{ADMIN_ID}|Написать админу]")
            send_msg(vk, peer_id, text, keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if command == "rules" or "правила чата" in lower:
            clear_user_messages(vk, peer_id, user_id)
            send_msg(vk, peer_id, rules_text(), keyboard=get_main_keyboard(), track_user_id=user_id, delete_after=300)
            return

        if text.startswith("/") and is_admin(user_id):
            handle_admin_command(vk, peer_id, user_id, text, chat_type)
            return

        if chat_type == "private": return

        has_link = bool(LINK_PATTERN.search(text))
        if has_link and cmid: schedule_delete(peer_id, cmid, 0)
        clear_user_messages(vk, peer_id, user_id)

        if not has_link:
            send_msg(vk, peer_id, "Пожалуйста, отправьте ссылку.", track_user_id=user_id, delete_after=30)
            return

        with STATE_LOCK:
            previous = last_command_times.get((peer_id, user_id), 0)
            too_fast = now - previous < COMMAND_COOLDOWN
            if not too_fast: last_command_times[(peer_id, user_id)] = now
        if too_fast: return

        link = normalize_link(text, vk)
        if not link or not link_allowed(chat_type, link):
            send_msg(vk, peer_id, f"Отправьте {link_type_description(chat_type)}.", track_user_id=user_id, delete_after=30)
            return

        if is_admin(user_id):
            add_to_queue(vk, peer_id, chat_type, user_id, link)
            return

        if not load_user_token(user_id):
            ask_authorization(vk, peer_id, user_id, chat_type)
            return

        error = enqueue_task(user_id, peer_id, chat_type, link)
        if error: send_msg(vk, peer_id, error, track_user_id=user_id, delete_after=30)

    except Exception:
        logger.exception("Ошибка обработки сообщения")

# =====================================================================
# АДМИНКА
# =====================================================================
def handle_admin_command(vk, peer_id, user_id, text, chat_type):
    if not is_admin(user_id): return
    parts = text.strip().split()
    if not parts: return
    cmd = parts[0].lower()

    def reply(msg): return send_msg(vk, peer_id, msg)

    chat_commands = {"/queue", "/vip", "/del", "/addvip", "/delvip", "/clear"}
    if cmd in chat_commands and chat_type not in CHAT_TYPES:
        reply("Только в настроенных чатах.")
        return

    try:
        if cmd in {"/ban", "/unban", "/addadmin", "/deladmin"}:
            if cmd in {"/addadmin", "/deladmin"} and user_id != ADMIN_ID:
                return reply("Только владелец.")
            if len(parts) != 2: return reply(f"Формат: {cmd} ID")
            target_id = int(parts[1])
            if target_id <= 0: return reply("Укажите положительный ID.")
            if cmd == "/ban":
                if target_id == ADMIN_ID: return reply("Владельца заблокировать нельзя.")
                db_exec("INSERT OR IGNORE INTO banned_users(user_id) VALUES (?)", (target_id,))
                reply(f"Пользователь {target_id} забанен.")
            elif cmd == "/unban":
                db_exec("DELETE FROM banned_users WHERE user_id = ?", (target_id,))
                reply(f"Пользователь {target_id} разбанен.")
            elif cmd == "/addadmin":
                db_exec("INSERT OR IGNORE INTO admins(user_id) VALUES (?)", (target_id,))
                reply(f"Админ {target_id} добавлен.")
            else:
                if target_id == ADMIN_ID: return reply("Владельца удалить нельзя.")
                db_exec("DELETE FROM admins WHERE user_id = ?", (target_id,))
                reply(f"Админ {target_id} удалён.")

        elif cmd in {"/queue", "/vip"}:
            table = f"queue_{chat_type}" if cmd == "/queue" else f"vip_{chat_type}"
            rows = db_exec(f"SELECT id, link FROM {table} ORDER BY id ASC", fetch=True)
            if not rows: return reply("Список пуст.")
            
            lines = []
            for index, r in enumerate(rows, start=1):
                lines.append(f"{index}. {r[1]} (ID: {r[0]})")
                
            reply("\n".join(lines))

        elif cmd in {"/del", "/delvip"}:
            if len(parts) != 2: return reply(f"Формат: {cmd} ID")
            row_id = int(parts[1])
            table = f"queue_{chat_type}" if cmd == "/del" else f"vip_{chat_type}"
            db_exec(f"DELETE FROM {table} WHERE id = ?", (row_id,))
            reply("Запись удалена.")

        elif cmd == "/addvip":
            if len(parts) not in {2, 3}: return reply("Формат: /addvip ССЫЛКА [ДНИ]")
            days = int(parts[2]) if len(parts) == 3 else 0
            if days < 0: return reply("Дни не могут быть отрицательными.")
            link = normalize_link(parts[1], vk)
            if not link or not link_allowed(chat_type, link): return reply("Неверная ссылка.")
            expires_at = int(time.time()) + days * 86400 if days else 0
            db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires_at))
            reply("VIP добавлен.")

        elif cmd == "/clear":
            with database(write=True) as conn:
                conn.execute(f"DELETE FROM queue_{chat_type}")
                conn.execute("DELETE FROM queue_events WHERE chat_type = ?", (chat_type,))
            reply("Очередь и история очищены.")

        else:
            reply("Неизвестная команда.")
    except ValueError:
        reply("ID и дни должны быть числами.")
    except Exception:
        logger.exception("Ошибка админки")
        reply("Ошибка выполнения.")

# =====================================================================
# ОЧИСТКА И ЗАПУСК
# =====================================================================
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

def cleanup_database():
    now = int(time.time())
    with database(write=True) as conn:
        conn.execute("DELETE FROM auth_sessions WHERE created_at < ?", (now - AUTH_SESSION_TTL,))
        conn.execute("DELETE FROM task_queue WHERE status = 'pending' AND created_at < ?", (now - TASK_TTL,))
        conn.execute("DELETE FROM queue_events WHERE created_at < ?", (now - 7 * 86400,))
        for chat_type in CHAT_TYPES:
            conn.execute(f"DELETE FROM vip_{chat_type} WHERE expires_at > 0 AND expires_at <= ?", (now,))
            conn.execute("DELETE FROM queue_events WHERE chat_type = ? AND id NOT IN (SELECT id FROM queue_events WHERE chat_type = ? ORDER BY id DESC LIMIT ?)", (chat_type, chat_type, NEW_FOREIGN_LINKS_REQUIRED + 1))
        conn.execute("DELETE FROM applied_tasks WHERE applied_at < ? AND NOT EXISTS (SELECT 1 FROM task_queue WHERE task_queue.id = applied_tasks.task_id)", (now - 7 * 86400,))

def maintenance_loop():
    try:
        while not STOP_EVENT.is_set():
            try:
                cleanup_memory()
                cleanup_database()
            except Exception: logger.exception("Ошибка фоновой очистки")
            STOP_EVENT.wait(60)
    finally:
        close_http_session()

def handle_sigterm(signum, frame): STOP_EVENT.set()

def start_required_thread(name, target, args=()):
    thread = threading.Thread(name=name, target=target, args=args, daemon=True)
    REQUIRED_THREADS.append(thread)
    thread.start()
    return thread

def main():
    validate_settings()
    init_db()
    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigterm)

    start_required_thread("message-deletion", deletion_loop)
    start_required_thread("maintenance", maintenance_loop)
    for worker_id in range(WORKER_COUNT):
        start_required_thread(f"worker-{worker_id}", worker_loop, args=(worker_id,))
    start_required_thread("flask", run_flask)

    logger.info("Бот запущен")
    backoff = 5

    try:
        while not STOP_EVENT.is_set():
            connection_started = time.monotonic()
            try:
                vk_session = create_vk_api()
                vk = vk_session.get_api()
                longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID, wait=25)
                while not STOP_EVENT.is_set():
                    events = longpoll.check()
                    if STOP_EVENT.is_set(): break
                    if time.monotonic() - connection_started >= 60: backoff = 5
                    for event in events:
                        if STOP_EVENT.is_set(): break
                        if event.type == VkBotEventType.MESSAGE_NEW: process_message(vk, event)
            except Exception:
                if STOP_EVENT.is_set(): break
                if time.monotonic() - connection_started >= 60: backoff = 5
                logger.exception("Ошибка Long Poll. Повтор через %s сек.", backoff)
                STOP_EVENT.wait(backoff)
                backoff = min(backoff * 2, 60)
    finally:
        STOP_EVENT.set()
        with delete_condition: delete_condition.notify_all()
        close_http_session()
        deadline = time.monotonic() + 20
        for thread in REQUIRED_THREADS:
            if thread.name == "flask": continue
            remaining = deadline - time.monotonic()
            if remaining <= 0: break
            thread.join(timeout=remaining)
        logger.info("Основной цикл бота остановлен")

if __name__ == "__main__":
    main()
