import vk_api
import json
import sqlite3
import re
import time
import random
import threading
import logging
import secrets
import hashlib
import base64
import requests
import sys
import uuid
from urllib.parse import urlencode
import os
from flask import Flask, request
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# =====================================================================
# НАСТРОЙКА ЛОГИРОВАНИЯ
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)
logger.info("--- ИНИЦИАЛИЗАЦИЯ ПРОГРАММЫ ---")

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('VK_GROUP_ID', 243802986))
ADMIN_ID = 1120837312 
ADMIN_LINK = "https://vk.com/id1120837312"
BOT_NAME = "Взаимный пиар Хаген"

CLIENT_ID = os.environ.get('VK_CLIENT_ID', 'ТВОЙ_CLIENT_ID')
CLIENT_SECRET = os.environ.get('VK_CLIENT_SECRET', 'ТВОЙ_CLIENT_SECRET')
REDIRECT_URI = "https://vkbot-xagen-redandr93.msk1.amvera.tech/callback"

CHAT_NAMES = {
    'like': 'Лайки 15/5 |Хаген',
    'repost': 'Репосты 15/5| Хаген',
    'comment': 'Комментарии 15/5| Хаген',
    'subscribe': 'Подписки 15/5| Хаген',
    'friend': 'Друзья 15/5| Хаген'
}

CHATS_CONFIG = {
    2000000006: 'like',
    2000000009: 'repost',
    2000000007: 'comment',
    2000000008: 'subscribe',
    2000000010: 'friend' 
}

CHAT_LINKS = {
    'like': ['https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU='],
    'repost': ['https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7'],
    'comment': ['https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk'],
    'subscribe': ['https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb'],
    'friend': ['https://vk.me/join/AZQ1d_l1ZCr87F1TsepJuxEl'] 
}

# =====================================================================
# КЛАВИАТУРА
# =====================================================================
def get_main_keyboard():
    kb = VkKeyboard(inline=False)
    kb.add_button('💬 Наши чаты', color=VkKeyboardColor.PRIMARY, payload={'command': 'our_chats'})
    kb.add_line()
    kb.add_button('💎 Заказать VIP', color=VkKeyboardColor.POSITIVE, payload={'command': 'vip_info'})
    kb.add_line()
    kb.add_button('📜 Правила чата', color=VkKeyboardColor.SECONDARY, payload={'command': 'rules'})
    return kb

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
DB_PATH = '/data/bot.db'
DB_LOCK = threading.RLock()

def init_db():
    logger.info("--- ПРОВЕРКА БАЗЫ ДАННЫХ ---")
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS user_tokens 
                     (user_id INTEGER PRIMARY KEY, access_token TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auth_sessions 
                     (user_id INTEGER PRIMARY KEY, code_verifier TEXT, device_id TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins 
                     (user_id INTEGER PRIMARY KEY)''')
        c.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (ADMIN_ID,))
        
        c.execute('''CREATE TABLE IF NOT EXISTS task_queue 
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, peer_id INTEGER, chat_type TEXT, link TEXT, status TEXT DEFAULT 'pending')''')
        
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, expires_at INTEGER DEFAULT 0)')
            c.execute(f'CREATE TABLE IF NOT EXISTS pending_verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, start_time INTEGER)')
            
        columns = {row[1] for row in c.execute("PRAGMA table_info(auth_sessions)")}
        if "state" not in columns:
            c.execute("ALTER TABLE auth_sessions ADD COLUMN state TEXT")
        if "created_at" not in columns:
            c.execute("ALTER TABLE auth_sessions ADD COLUMN created_at INTEGER DEFAULT 0")
        conn.commit()
        conn.close()
    logger.info("=== БАЗА ДАННЫХ ГОТОВА (WAL) ===")

init_db()

def db_exec(query, params=(), fetch=False):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        try:
            conn.execute("PRAGMA busy_timeout = 10000") 
            c = conn.cursor()
            c.execute(query, params)
            if fetch: 
                return c.fetchall()
            conn.commit()
        except Exception as e:
            logger.error(f"ОШИБКА БАЗЫ ДАННЫХ: {e}")
            raise
        finally:
            conn.close()

# =====================================================================
# HTTP-СЕССИЯ
# =====================================================================
def create_vk_api(token=None, api_version='5.199'):
    session = requests.Session()
    retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=10)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    
    vk = vk_api.VkApi(token=token or VK_TOKEN, api_version=api_version, session=session)
    
    if hasattr(vk, 'session'):
        vk.session.request_timeout = 10
    elif hasattr(vk, '_session'):
        vk._session.request_timeout = 10
    
    return vk

def send_msg(vk, peer_id, text, keyboard=None, retries=3):
    rid = random.randint(1, 2147483647)
    for attempt in range(retries):
        try:
            kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
            if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
            logger.info(f"[ОТПРАВКА] В {peer_id}: {text[:50]}...")
            return vk.messages.send(**kwargs)
        except Exception as e:
            err_str = str(e)
            logger.error(f"[ОШИБКА ОТПРАВКИ] {err_str}")
            if getattr(e, "code", None) in (6, 9) or "Too many" in err_str:
                wait = (attempt + 1) * 2
                logger.warning(f"Flood control на {peer_id}, ждем {wait} сек...")
                time.sleep(wait)
                continue
            return None
    return None

def delete_msg(vk, peer_id, cmid):
    if not cmid: return
    try:
        vk.messages.delete(peer_id=peer_id, cmids=cmid, delete_for_all=1)
        logger.info(f"[УДАЛЕНИЕ] Сообщение {cmid} удалено в {peer_id}")
    except Exception as e:
        logger.warning(f"[ОШИБКА УДАЛЕНИЯ] Не удалось удалить {cmid} в {peer_id}: {e}")

def schedule_delete(vk, peer_id, cmid, delay_seconds=420): # 7 минут
    if not cmid: return
    def delete_later():
        time.sleep(delay_seconds)
        delete_msg(vk, peer_id, cmid)
    threading.Thread(target=delete_later, daemon=True).start()

# =====================================================================
# VK ID АВТОРИЗАЦИЯ
# =====================================================================
def generate_pkce():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('utf-8').rstrip('=')
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('utf-8')).digest()).decode('utf-8').rstrip('=')
    return verifier, challenge

def get_auth_url(user_id):
    verifier, challenge = generate_pkce()
    state = secrets.token_urlsafe(32)
    db_exec("INSERT OR REPLACE INTO auth_sessions (user_id, code_verifier, device_id, state, created_at) VALUES (?, ?, ?, ?, ?)", (user_id, verifier, '', state, int(time.time())))
    return "https://id.vk.ru/authorize?" + urlencode({
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI,
        "scope": "wall,friends,groups,likes,offline", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})

app = Flask(__name__)
app.url_map.strict_slashes = False

@app.route('/')
def index():
    return "Bot is running!"

@app.route('/callback', methods=['GET', 'POST'])
def callback():
    code = request.args.get('code') or request.form.get('code')
    state = request.args.get('state') or request.form.get('state')
    device_id = request.args.get('device_id') or request.form.get('device_id')
    if not code or not state or not device_id:
        return "Ошибка: неполный ответ авторизации", 400
    with DB_LOCK:
        session = db_exec("SELECT user_id, code_verifier FROM auth_sessions WHERE state = ? AND created_at >= ?", (state, int(time.time()) - 900), fetch=True)
        if not session:
            return "Ошибка: сессия истекла или не найдена", 400
        user_id, code_verifier = session[0]
        db_exec("DELETE FROM auth_sessions WHERE state = ?", (state,))

    token_url = "https://id.vk.ru/oauth2/auth"
    payload = {
        'grant_type': 'authorization_code',
        'code': code,
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'redirect_uri': REDIRECT_URI,
        'code_verifier': code_verifier,
        'device_id': device_id,
        'state': state
    }
    
    try:
        response = requests.post(token_url, data=payload, timeout=10)
        res_data = response.json()
        
        if 'access_token' in res_data:
            if str(res_data.get('user_id')) != str(user_id):
                return 'Ошибка: аккаунт VK не совпадает с инициатором авторизации', 403
            token = res_data['access_token']
            db_exec("INSERT OR REPLACE INTO user_tokens (user_id, access_token) VALUES (?, ?)", (user_id, token))
            logger.info(f"[CALLBACK] Токен успешно сохранен для {user_id}")
            
            return "✅ Авторизация прошла успешно! Вернитесь в ВК и пришлите ссылку еще раз."
        else:
            logger.error("[CALLBACK] Ошибка VK ID")
            return f"Ошибка VK ID: {res_data.get('error_description', 'Неизвестно')}", 400
    except Exception as e:
        logger.error(f"[CALLBACK] Ошибка сервера: {e}")
        return "Ошибка сервера", 500

def run_flask():
    port = int(os.environ.get("PORT", 80))
    logger.info(f"[FLASK] Запуск на порту {port}")
    app.run(host='0.0.0.0', port=port, threaded=True)

# =====================================================================
# БЕЗОПАСНЫЕ ЗАПРОСЫ И ПРОВЕРКИ
# =====================================================================
API_LOCK = threading.Lock()
LAST_API_CALL_TIME = 0
MIN_INTERVAL = 0.5

def safe_api_call(api_method, **kwargs):
    global LAST_API_CALL_TIME
    with API_LOCK:
        elapsed = time.time() - LAST_API_CALL_TIME
        if elapsed < MIN_INTERVAL:
            time.sleep(MIN_INTERVAL - elapsed)
        try:
            return api_method(**kwargs)
        except Exception as e:
            logger.error(f"[API ERROR] {e}")
            if "1051" in str(e): return "ERROR_1051"
            return None
        finally:
            LAST_API_CALL_TIME = time.time()

def resolve_link(vk_api_instance, link):
    match = re.search(r'vk\.(com|ru)/([a-zA-Z0-9_]+)', link)
    if match:
        screen_name = match.group(2)
        try:
            res = safe_api_call(vk_api_instance.utils.resolveScreenName, screen_name=screen_name)
            if res and isinstance(res, dict) and 'object_id' in res:
                if res['type'] == 'group': return f"https://vk.com/club{res['object_id']}"
                elif res['type'] == 'user': return f"https://vk.com/id{res['object_id']}"
        except: pass
    return link

def get_api(user_id):
    token_row = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not token_row: return None
    try: 
        return create_vk_api(token=token_row[0][0]).get_api()
    except: return None

def check_action(user_id, chat_type, target_link):
    api = get_api(user_id)
    if not api: 
        logger.warning(f"[CHECK] Нет API для {user_id}")
        return "NO_TOKEN"

    m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', target_link)
    if not m: return False
    o_type, owner, item = m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else 0

    try:
        if chat_type == 'like' and o_type == 'wall':
            res = safe_api_call(api.likes.isLiked, type='post', owner_id=owner, item_id=item, user_id=user_id)
            if res == "ERROR_1051": return "ERROR_1051"
            return res and res.get('liked', 0) == 1
        elif chat_type == 'repost' and o_type == 'wall':
            res = safe_api_call(api.wall.get, owner_id=user_id, count=50, filter='reposts')
            if res == "ERROR_1051": return "ERROR_1051"
            if res:
                for item_wall in res.get('items', []):
                    if 'copy_history' in item_wall:
                        for copy in item_wall['copy_history']:
                            if copy['owner_id'] == owner and copy['id'] == item: return True
            return False
        elif chat_type == 'comment' and o_type == 'wall':
            res = safe_api_call(api.wall.getComments, owner_id=owner, post_id=item, count=100)
            if res == "ERROR_1051": return "ERROR_1051"
            if res:
                for comment in res.get('items', []):
                    if comment['from_id'] == user_id:
                        text = re.sub(r'\[.*?\]', '', comment['text'])
                        if len(re.sub(r'[^\w\s]', '', text).split()) >= 3: return True
            return False
        elif chat_type == 'subscribe':
            if o_type in ['club', 'public'] or owner < 0:
                logger.info(f"[CHECK] Проверяем подписку {user_id} на {abs(owner)}")
                res = safe_api_call(api.groups.isMember, group_id=abs(owner), user_id=user_id)
                logger.info(f"[CHECK] Ответ ВК: {res}")
                if res == "ERROR_1051": return "ERROR_1051"
                return res == 1
            return False
        elif chat_type == 'friend':
            target_id = abs(owner) if o_type in ['id', 'public'] else owner
            if target_id == user_id:
                return True # Себя не проверяем
            if target_id > 0:
                res = safe_api_call(api.friends.areFriends, user_ids=target_id, user_id=user_id)
                if res == "ERROR_1051": return "ERROR_1051"
                return res and res[0].get('friend_status') in [1, 2, 3]
            return False
    except Exception as e:
        logger.error(f"[CHECK] Исключение при проверке {target_link}: {e}")
        return False
    return False

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    table_q = f"queue_{chat_type}"
    
    with DB_LOCK:
        if not is_admin(user_id):
            user_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE user_id = ?", (user_id,), fetch=True)[0][0]
            if user_count >= 1:
                last_user_link = db_exec(f"SELECT id FROM {table_q} WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,), fetch=True)
                if last_user_link:
                    new_links_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE id > ?", (last_user_link[0][0],), fetch=True)[0][0]
                    if new_links_count < 5:
                        msg = f"❌ Вы сможете добавить новую ссылку только после того, как выйдут 5 чужих (осталось: {5 - new_links_count})."
                        send_msg(vk, peer_id, msg)
                        return False

        count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
        if count >= 15:
            oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
            if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))

        db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
        queue_pos = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    
    msg = f"✅ Ваша ссылка добавлена в очередь!\n{link}\n\nВаша позиция: {queue_pos}"
    res = send_msg(vk, peer_id, msg, keyboard=get_main_keyboard())
    
    if res and 'conversation_message_id' in res:
        schedule_delete(vk, peer_id, res['conversation_message_id'], 420)
        
    logger.info(f"[QUEUE] Ссылка от {user_id} добавлена в {chat_type}. Позиция: {queue_pos}")
    return True

def process_task(vk, task_id, user_id, peer_id, chat_type, user_link):
    try:
        if is_admin(user_id):
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        send_msg(vk, peer_id, "⏳ Принято! Проверяю ваши подписки, ожидайте (это займет около 5-10 секунд)...")
        
        api = get_api(user_id)
        if not api: 
            logger.warning(f"[TASK] Нет токена для {user_id}")
            auth_url = get_auth_url(user_id)
            kb = VkKeyboard(inline=True)
            kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
            text = "🔄 Требуется обновление\n\nДля вашей безопасности сессия доступа истекла.\nНажмите кнопку ниже, чтобы авторизоваться заново, и отправьте ссылку повторно."
            send_msg(vk, peer_id, text, keyboard=kb)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        logger.info(f"[TASK {task_id}] Начинаем проверку VIP")
        vip_items = db_exec(f"SELECT id, link FROM vip_{chat_type}", fetch=True)
        failed_vip = []
        if vip_items:
            for item in vip_items:
                result = check_action(user_id, chat_type, item[1])
                
                if result is None: 
                    logger.warning(f"[TASK {task_id}] Токен истек на VIP {item[1]}")
                    auth_url = get_auth_url(user_id)
                    kb = VkKeyboard(inline=True)
                    kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
                    text = "🔄 Требуется обновление\n\nДля вашей безопасности сессия доступа истекла.\nНажмите кнопку ниже, чтобы авторизоваться заново, и отправьте ссылку повторно."
                    send_msg(vk, peer_id, text, keyboard=kb)
                    db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
                    return
                elif result == "ERROR_1051":
                    logger.warning(f"[TASK {task_id}] ВК не может проверить VIP {item[1]} (1051). Считаем невыполненным.")
                    failed_vip.append(item[1])
                elif result == False: 
                    failed_vip.append(item[1])
                    logger.info(f"[TASK {task_id}] Не выполнена VIP {item[1]}")

        if failed_vip:
            action_name = "условия VIP"
            if chat_type == 'like': action_name = "условия VIP (Лайки)"
            elif chat_type == 'repost': action_name = "условия VIP (Репосты)"
            elif chat_type == 'comment': action_name = "условия VIP (Комментарии)"
            elif chat_type == 'friend': action_name = "условия VIP (Друзья)"
            elif chat_type == 'subscribe': action_name = "условия VIP (Подписки)"

            error_text = f"👤 [id{user_id}|Вы], Вы не выполнили {action_name}:\n\n"
            for idx, fail_link in enumerate(failed_vip, start=1):
                if 'wall' in fail_link or 'video' in fail_link:
                    clean_name = fail_link
                else:
                    clean_name = fail_link.replace("https://vk.com/", "@").replace("https://vk.ru/", "@")
                error_text += f"{idx}. {clean_name}\n"
            
            error_text += "\n⏳ На выполнение: - 7 мин.\n"
            if chat_type == 'friend':
                error_text += "⚠️ Важно: Ваш профиль должен быть открыт, а список друзей доступен для проверки!\n"
            error_text += "\n" + "="*35 + "\n\n"
            error_text += f"✔ По услуге VIP, или ХОЧЕШЬ в свой чат такого же БОТА ({BOT_NAME}), писать в личку админу:\n👉 {ADMIN_LINK}"
            
            res = send_msg(vk, peer_id, error_text)
            if res and 'conversation_message_id' in res:
                schedule_delete(vk, peer_id, res['conversation_message_id'], 420)
                
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        logger.info(f"[TASK {task_id}] Начинаем проверку ОЧЕРЕДИ")
        queue_items = db_exec(f"SELECT id, link FROM queue_{chat_type} WHERE user_id != ? ORDER BY id ASC LIMIT 15", (user_id,), fetch=True)
        failed_queue = []
        if queue_items:
            for item in queue_items:
                result = check_action(user_id, chat_type, item[1])
                
                if result is None:
                    logger.warning(f"[TASK {task_id}] Токен истек на очереди {item[1]}")
                    auth_url = get_auth_url(user_id)
                    kb = VkKeyboard(inline=True)
                    kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
                    text = "🔄 Требуется обновление\n\nДля вашей безопасности сессия доступа истекла.\nНажмите кнопку ниже, чтобы авторизоваться заново, и отправьте ссылку повторно."
                    send_msg(vk, peer_id, text, keyboard=kb)
                    db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
                    return
                elif result == "ERROR_1051":
                    logger.warning(f"[TASK {task_id}] ВК не может проверить профиль {item[1]} (1051). Считаем невыполненным.")
                    failed_queue.append(item[1])
                elif result == False: 
                    failed_queue.append(item[1])
                    logger.info(f"[TASK {task_id}] Не выполнена очередь {item[1]}")

        if failed_queue:
            action_name = "взаимные условия"
            if chat_type == 'like': action_name = "взаимные лайки"
            elif chat_type == 'repost': action_name = "взаимные репосты"
            elif chat_type == 'comment': action_name = "взаимные комментарии"
            elif chat_type == 'friend': action_name = "взаимные подписки (друзья)"
            elif chat_type == 'subscribe': action_name = "взаимные подписки"

            error_text = f"👤 [id{user_id}|Вы], Вы не выполнили {action_name}:\n\n"
            for idx, fail_link in enumerate(failed_queue, start=1):
                if 'wall' in fail_link or 'video' in fail_link:
                    clean_name = fail_link
                else:
                    clean_name = fail_link.replace("https://vk.com/", "@").replace("https://vk.ru/", "@")
                error_text += f"{idx}. {clean_name}\n"
            
            error_text += "\n⏳ На выполнение: - 7 мин.\nПосле выполнения опубликуйте ссылку на свою ГРУППУ.\n"
            if chat_type == 'friend':
                error_text += "⚠️ Важно: Ваш профиль должен быть открыт, а список друзей доступен для проверки!\n"
            error_text += "\n" + "="*35 + "\n\n"
            error_text += f"✔ По услуге VIP, или ХОЧЕШЬ в свой чат такого же БОТА ({BOT_NAME}), писать в личку админу:\n👉 {ADMIN_LINK}"
            
            res = send_msg(vk, peer_id, error_text)
            if res and 'conversation_message_id' in res:
                schedule_delete(vk, peer_id, res['conversation_message_id'], 420)
                
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        logger.info(f"[TASK {task_id}] Все проверки пройдены, добавляем в очередь")
        add_to_queue(vk, peer_id, chat_type, user_id, user_link)
        db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))

    except Exception as e:
        logger.error(f"[ВОРКЕР] Ошибка задачи {task_id}: {e}", exc_info=True)
        send_msg(vk, peer_id, "⚠️ Произошла ошибка при проверке. Попробуйте позже.")
        db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))

def worker_loop(worker_id):
    logger.info(f"--- ВОРКЕР {worker_id} ЗАПУЩЕН ---")
    vk = create_vk_api().get_api()
    
    while True:
        try:
            task = None
            with DB_LOCK:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                c = conn.cursor()
                c.execute("SELECT id, user_id, peer_id, chat_type, link FROM task_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1")
                task = c.fetchone()
                if task:
                    c.execute("UPDATE task_queue SET status = 'processing' WHERE id = ?", (task[0],))
                    conn.commit()
                conn.close()
            
            if task:
                t_id, user_id, peer_id, chat_type, link = task
                logger.info(f"[ВОРКЕР {worker_id}] Взял задачу {t_id} от {user_id}")
                process_task(vk, t_id, user_id, peer_id, chat_type, link)
            else:
                time.sleep(2)
                
        except Exception as e:
            logger.error(f"[ВОРКЕР {worker_id}] Критическая ошибка в цикле: {e}")
            time.sleep(5)

# =====================================================================
# АДМИН-ПАНЕЛЬ
# =====================================================================
def is_admin(user_id):
    res = db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True)
    return bool(res)

def handle_admin_command(vk, peer_id, user_id, text, chat_type):
    try:
        text = text.strip()
        parts = text.split()
        if not parts: return
        cmd = parts[0].lower()

        if cmd == '/addadmin':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /addadmin ID")
            target_id = int(parts[1])
            db_exec("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (target_id,))
            send_msg(vk, peer_id, f"✅ Успешно. {target_id} добавлен в админы.")
        
        elif cmd == '/deladmin':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /deladmin ID")
            target_id = int(parts[1])
            if target_id == ADMIN_ID:
                return send_msg(vk, peer_id, "❌ Главного админа удалить нельзя.")
            db_exec("DELETE FROM admins WHERE user_id = ?", (target_id,))
            send_msg(vk, peer_id, f"✅ Успешно. {target_id} удален из админов.")
            
        elif cmd == '/queue':
            if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
            items = db_exec(f"SELECT id, link FROM queue_{chat_type} ORDER BY id ASC LIMIT 15", fetch=True)
            if not items: return send_msg(vk, peer_id, "📋 Очередь пуста.")
            msg = "📋 Очередь:\n" + "\n".join([f"{item[0]}. {item[1]}" for item in items])
            send_msg(vk, peer_id, msg)

        elif cmd == '/del':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /del ID")
            q_id = int(parts[1])
            db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (q_id,))
            send_msg(vk, peer_id, f"✅ Успешно. Ссылка {q_id} удалена из очереди.")
            
        elif cmd == '/vip':
            if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
            items = db_exec(f"SELECT id, link FROM vip_{chat_type} ORDER BY id ASC", fetch=True)
            if not items:
                return send_msg(vk, peer_id, "💎 Список VIP-ссылок пуст. Админ еще ничего не добавил.")
            msg = "💎 VIP:\n" + "\n".join([f"{item[0]}. {item[1]}" for item in items])
            send_msg(vk, peer_id, msg)

        elif cmd == '/addvip':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /addvip ССЫЛКА ДНИ")
            link = parts[1]
            days = 0
            if len(parts) > 2:
                try:
                    days = int(parts[2])
                except ValueError:
                    pass 
                    
            expires = int(time.time()) + (days * 86400) if days > 0 else 0
            db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
            send_msg(vk, peer_id, f"💎 VIP-ссылка успешно добавлена!")
            logger.info(f"Админ {user_id} добавил VIP {link} в чат {chat_type}")

        elif cmd == '/delvip':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /delvip ID")
            v_id = int(parts[1])
            db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (v_id,))
            send_msg(vk, peer_id, f"✅ Успешно. VIP {v_id} удален.")

        elif cmd == '/clear':
            if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
            db_exec(f"DELETE FROM queue_{chat_type}")
            send_msg(vk, peer_id, "✅ Успешно. Очередь полностью очищена.")
            
        else:
            send_msg(vk, peer_id, f"❓ Неизвестная команда: {cmd}")
            
    except Exception as e:
        logger.error(f"Ошибка в админ-команде: {e}")
        send_msg(vk, peer_id, f"❌ Ошибка в команде: {e}. Проверьте формат ввода.")

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК
# =====================================================================
last_msg_ids = {}
last_cmd_time = {}
last_msg_cleanup_time = time.time()

def cleanup_memory_dicts():
    global last_msg_ids, last_cmd_time, last_msg_cleanup_time
    now = time.time()
    if now - last_msg_cleanup_time > 3600:
        last_msg_ids.clear()
        last_cmd_time = {k: v for k, v in last_cmd_time.items() if now - v < 3600}
        last_msg_cleanup_time = now

def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        msg_id = msg.get('conversation_message_id') or msg.get('id')
        cmid = msg.get('conversation_message_id')
        
        logger.info(f"[ВХОДЯЩЕЕ] От {user_id} в {peer_id}: '{text}'")

        if msg_id and (peer_id, msg_id) in last_msg_ids:
            logger.info(f"[ДУБЛЬ] Пропущено сообщение {msg_id}")
            return
        if msg_id:
            last_msg_ids[(peer_id, msg_id)] = True

        chat_type = CHATS_CONFIG.get(peer_id, 'private')
        cleanup_memory_dicts()

        if not text: 
            if chat_type != 'private' and cmid: delete_msg(vk, peer_id, cmid)
            return

        if text.lower() in ['/start', 'привет', 'начать']:
            kb = get_main_keyboard()
            send_msg(vk, peer_id, "👋 Привет! Я бот для взаимного пиара.\n\nОтправь мне ссылку, и я проверю, выполнил ли ты условия.", keyboard=kb)
            return

        if 'наши чаты' in text.lower():
            msg_text = "👇 Ваши чаты:\n\n"
            for c_type, links in CHAT_LINKS.items():
                if links:
                    msg_text += f"🔗 {CHAT_NAMES.get(c_type, c_type)}: {links[0]}\n"
            send_msg(vk, peer_id, msg_text)
            return

        if is_admin(user_id) and text.startswith('/'):
            logger.info(f"[АДМИН] Команда от {user_id}: {text}")
            handle_admin_command(vk, peer_id, user_id, text, chat_type)
            return

        if chat_type != 'private':
            link_match = re.search(r'(https?://)?(vk\.(com|ru)/\S+)', text)
            
            if not link_match:
                if cmid: delete_msg(vk, peer_id, cmid)
                msg = "🤖 Внимание!\nВ этом чате можно отправлять только ссылки на сообщества (например, vk.com/club123).\nПожалуйста, ознакомьтесь с правилами и попробуйте снова."
                send_msg(vk, peer_id, msg)
                logger.info(f"[ОТКАЗ] Не ссылка от {user_id}")
                return
            
            clean_link = link_match.group(2)

            m_type = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', clean_link)
            if m_type:
                link_kind = m_type.group(1)
                if chat_type == 'subscribe' and link_kind in ['wall', 'video', 'clip']:
                    if cmid: delete_msg(vk, peer_id, cmid)
                    msg = "⚠️ Внимание!\nВ этот чат нужно присылать только ссылки на сообщества (например, https://vk.com/club12345), а не на посты."
                    send_msg(vk, peer_id, msg)
                    return
                if chat_type != 'subscribe' and link_kind in ['club', 'public']:
                    if cmid: delete_msg(vk, peer_id, cmid)
                    msg = "⚠️ Внимание!\nВ этот чат нужно присылать только ссылки на посты (например, https://vk.com/wall-123_456)."
                    send_msg(vk, peer_id, msg)
                    return
            
            now = time.time()
            if user_id in last_cmd_time and now - last_cmd_time[user_id] < 5:
                if cmid: delete_msg(vk, peer_id, cmid)
                msg = "❌ Не так быстро! Подождите 5 секунд."
                send_msg(vk, peer_id, msg)
                return
            last_cmd_time[user_id] = now

            if is_admin(user_id):
                if cmid: delete_msg(vk, peer_id, cmid)
                add_to_queue(vk, peer_id, chat_type, user_id, clean_link)
                return

            task_count = db_exec("SELECT COUNT(*) FROM task_queue WHERE status = 'pending'", fetch=True)[0][0]
            if task_count > 100:
                if cmid: delete_msg(vk, peer_id, cmid)
                msg = "⚠️ Очень много заявок. Попробуйте через 2 минуты."
                send_msg(vk, peer_id, msg)
                return

            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            if not has_token:
                if cmid: delete_msg(vk, peer_id, cmid)
                auth_url = get_auth_url(user_id)
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                msg = "⚠️ Вы первый раз кидаете ссылку. Нажмите кнопку ниже и пришлите ссылку еще раз."
                send_msg(vk, peer_id, msg, keyboard=kb)
                logger.info(f"[АВТОРИЗАЦИЯ] Запрошена у {user_id}")
                return

            db_exec("INSERT INTO task_queue (user_id, peer_id, chat_type, link) VALUES (?, ?, ?, ?)", (user_id, peer_id, chat_type, clean_link))
            logger.info(f"[ОЧЕРЕДЬ] Задача добавлена от {user_id}: {clean_link}")
            
            if cmid: delete_msg(vk, peer_id, cmid)
            return
            
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# =====================================================================
# ФОНОВЫЕ ЗАДАЧИ
# =====================================================================
def cleanup_and_vip_checker():
    while True:
        try:
            with DB_LOCK:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                c = conn.cursor()
                c.execute("DELETE FROM auth_sessions WHERE created_at < ?", (int(time.time()) - 900,))
                conn.commit()
                conn.close()

            vk_bot = create_vk_api().get_api()
            now_ts = int(time.time())
            for chat_type in CHATS_CONFIG.values():
                expired = db_exec(f"SELECT id FROM vip_{chat_type} WHERE expires_at > 0 AND expires_at < ?", (now_ts,), fetch=True)
                if expired:
                    for item in expired:
                        db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (item[0],))
                        for peer_id, c_type in CHATS_CONFIG.items():
                            if c_type == chat_type:
                                send_msg(vk_bot, peer_id, f"⚠️ VIP-ссылка (ID {item[0]}) истекла и была удалена.")
                                break
            
            time.sleep(3600)
        except Exception as e:
            logger.error(f"Ошибка в фоновом чекере: {e}")
            time.sleep(60)

# =====================================================================
# ЗАПУСК С WATCHDOG
# =====================================================================
def main():
    logger.info("--- СТАРТ ФУНКЦИИ MAIN ---")
    if VK_TOKEN == 'ТОКЕН_БОТА': 
        logger.error("❌ Токен не указан!")
        return
        
    db_exec("UPDATE task_queue SET status = 'pending' WHERE status = 'processing'")
    
    threading.Thread(target=cleanup_and_vip_checker, daemon=True).start()
    
    for i in range(3):
        threading.Thread(target=worker_loop, args=(i,), daemon=True).start()
    
    threading.Thread(target=run_flask, daemon=True).start()

    logger.info("=== БОТ ЗАПУЩЕН И СЛУШАЕТ ЧАТЫ (АГРЕССИВНЫЙ WATCHDOG) ===")
    
    while True:
        vk_session = create_vk_api()
        vk = vk_session.get_api()
        longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
        
        def listen_events():
            try:
                for event in longpoll.listen():
                    if event.type == VkBotEventType.MESSAGE_NEW:
                        process_message(vk, event)
            except Exception as e:
                logger.error(f"[LISTEN] Ошибка в потоке: {e}")
        
        listener_thread = threading.Thread(target=listen_events, daemon=True)
        listener_thread.start()
        
        start_time = time.time()
        while listener_thread.is_alive():
            time.sleep(1)
            if time.time() - start_time > 3600: 
                logger.warning("⚠️ Плановая перезагрузка LongPoll (раз в час)...")
                break
        
        try:
            vk_session._session.close()
        except: pass
        
        logger.warning("⚠️ Перезапуск LongPoll соединения...")
        time.sleep(2)

if __name__ == '__main__':
    main()
