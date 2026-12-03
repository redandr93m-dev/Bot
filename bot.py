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
import os
from urllib.parse import urlencode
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

WELCOME_PHOTOS = {
    'like': '-243802986_5',
    'repost': '-243802986_4',
    'subscribe': '-243802986_3',
    'friend': '-243802986_6',
    'comment': '-243802986_2'
}
photo_cache = {}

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
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
DB_LOCK = threading.RLock()

def init_db():
    logger.info("--- ПРОВЕРКА БАЗЫ ДАННЫХ ---")
    os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else '.', exist_ok=True)
    
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS user_tokens (user_id INTEGER PRIMARY KEY, access_token TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auth_sessions (user_id INTEGER PRIMARY KEY, code_verifier TEXT, device_id TEXT, state TEXT, created_at INTEGER DEFAULT 0)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)''')
        c.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (ADMIN_ID,))
        
        c.execute('''CREATE TABLE IF NOT EXISTS task_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, peer_id INTEGER, chat_type TEXT, link TEXT, status TEXT DEFAULT 'pending')''')
        
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, expires_at INTEGER DEFAULT 0)')
            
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
# HTTP-СЕССИЯ И ОТПРАВКА
# =====================================================================
def create_vk_api(token=None, api_version='5.199'):
    session = requests.Session()
    retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=10)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    vk = vk_api.VkApi(token=token or VK_TOKEN, api_version=api_version, session=session)
    return vk

# Словарь для отслеживания сообщений бота: {(peer_id, user_id): [cmid1, cmid2]}
bot_messages_to_delete = {}
bot_msg_lock = threading.Lock()

def send_msg(vk, peer_id, text, keyboard=None, attachment=None, retries=3, track_user_id=None):
    rid = random.randint(1, 2147483647)
    for attempt in range(retries):
        try:
            kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
            if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
            if attachment: kwargs['attachment'] = attachment
            res = vk.messages.send(**kwargs)
            
            if res and track_user_id:
                cmid = res.get('conversation_message_id')
                if cmid:
                    with bot_msg_lock:
                        key = (peer_id, track_user_id)
                        if key not in bot_messages_to_delete:
                            bot_messages_to_delete[key] = []
                        bot_messages_to_delete[key].append(cmid)
            return res
        except Exception as e:
            err_str = str(e)
            logger.error(f"[ОШИБКА ОТПРАВКИ] {err_str}")
            if getattr(e, "code", None) in (6, 9) or "Too many" in err_str:
                time.sleep((attempt + 1) * 2)
                continue
            return None
    return None

def delete_msg(vk, peer_id, cmid):
    if not cmid: return
    try:
        vk.messages.delete(peer_id=peer_id, cmids=cmid, delete_for_all=1)
    except Exception as e:
        logger.warning(f"[ОШИБКА УДАЛЕНИЯ] {e}")

def schedule_delete(vk, peer_id, cmid, delay_seconds=300):
    if not cmid: return
    def delete_later():
        time.sleep(delay_seconds)
        delete_msg(vk, peer_id, cmid)
    threading.Thread(target=delete_later, daemon=True).start()

def clear_user_messages(vk, peer_id, user_id):
    """Удаляет все ранее отправленные сообщения бота этому пользователю в этом чате"""
    with bot_msg_lock:
        key = (peer_id, user_id)
        if key in bot_messages_to_delete:
            cmids = bot_messages_to_delete[key]
            del bot_messages_to_delete[key]
        else:
            cmids = []
            
    for cmid in cmids:
        delete_msg(vk, peer_id, cmid)

# =====================================================================
# ПОЛУЧЕНИЕ КАРТИНОК ДЛЯ ПРИВЕТСТВИЯ
# =====================================================================
def get_welcome_photo(vk_bot, chat_type):
    post_id = WELCOME_PHOTOS.get(chat_type)
    if not post_id: return None
    if post_id in photo_cache: return photo_cache[post_id]
    
    try:
        res = vk_bot.wall.getById(posts=post_id)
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
    except Exception as e:
        logger.error(f"Ошибка загрузки фото для {chat_type}: {e}")
    return None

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
        "response_type": "code", 
        "client_id": CLIENT_ID, 
        "redirect_uri": REDIRECT_URI,
        "scope": "wall,friends,groups,likes,offline", 
        "state": state,
        "code_challenge": challenge, 
        "code_challenge_method": "S256"
    })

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
    
    if not code or not state:
        return "Ошибка: неполный ответ авторизации", 400
        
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
        'device_id': device_id or '',
        'state': state
    }
    
    try:
        response = requests.post(token_url, data=payload, timeout=10)
        res_data = response.json()
        
        if 'access_token' in res_data:
            if str(res_data.get('user_id')) != str(user_id):
                return 'Ошибка: аккаунт VK не совпадает', 403
            token = res_data['access_token']
            db_exec("INSERT OR REPLACE INTO user_tokens (user_id, access_token) VALUES (?, ?)", (user_id, token))
            logger.info(f"[CALLBACK] Токен сохранен для {user_id}")
            
            vk_bot = create_vk_api().get_api()
            send_msg(vk_bot, user_id, "✅ Авторизация успешна!\n\nПришлите вашу ссылку еще раз.")
            
            return "✅ Авторизация прошла успешно! Вернитесь в ВК."
        else:
            return f"Ошибка VK ID: {res_data.get('error_description', 'Неизвестно')}", 400
    except Exception as e:
        logger.error(f"[CALLBACK] Ошибка сервера: {e}")
        return "Ошибка сервера", 500

def run_flask():
    port = int(os.environ.get("PORT", 80))
    app.run(host='0.0.0.0', port=port, threaded=True)

# =====================================================================
# ПРОВЕРКА «МЕРТВЫХ» ССЫЛОК И БЕЗОПАСНЫЕ ЗАПРОСЫ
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
            if "1051" in str(e): return "ERROR_1051"
            return None
        finally:
            LAST_API_CALL_TIME = time.time()

def is_link_alive(link):
    vk_bot = create_vk_api().get_api()
    m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', link)
    if not m: return False
    o_type, owner, item = m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else 0
    
    try:
        if o_type == 'wall':
            res = safe_api_call(vk_bot.wall.getById, posts=f"{owner}_{item}")
            return res and isinstance(res, list) and len(res) > 0
        elif o_type in ['club', 'public']:
            res = safe_api_call(vk_bot.groups.getById, group_id=abs(owner))
            return res and len(res) > 0
        elif o_type == 'id':
            res = safe_api_call(vk_bot.users.get, user_ids=abs(owner))
            return res and len(res) > 0
        return True
    except: return False

def get_api(user_id):
    token_row = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not token_row: return None
    try: 
        return create_vk_api(token=token_row[0][0]).get_api()
    except: return None

# =====================================================================
# ПРОВЕРКА УСЛОВИЙ
# =====================================================================
def check_action(user_id, chat_type, target_link):
    api = get_api(user_id)
    if not api: return "NO_TOKEN"

    m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', target_link)
    if not m: return False
    o_type, owner, item = m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else 0

    try:
        if chat_type == 'like' and o_type == 'wall':
            time.sleep(3) 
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

        elif chat_type == 'comment':
            if o_type == 'wall':
                res = safe_api_call(api.wall.getComments, owner_id=owner, post_id=item, count=100)
            elif o_type in ['video', 'clip']:
                res = safe_api_call(api.video.getComments, owner_id=owner, video_id=item, count=100)
            else:
                return False

            if res == "ERROR_1051": return "ERROR_1051"
            if res:
                for comment in res.get('items', []):
                    if comment.get('from_id') == user_id:
                        text = re.sub(r'\[.*?\]', '', comment.get('text', ''))
                        if len(re.sub(r'[^\w\s]', '', text).split()) >= 4: return True
            return False

        elif chat_type == 'subscribe':
            if o_type in ['club', 'public'] or owner < 0:
                res = safe_api_call(api.groups.isMember, group_id=abs(owner), user_id=user_id)
                if res == "ERROR_1051": return "ERROR_1051"
                return res == 1
            return False

        elif chat_type == 'friend':
            target_id = abs(owner) if o_type in ['id', 'public'] else owner
            if target_id == user_id: return True
            if target_id > 0:
                res = safe_api_call(api.friends.areFriends, user_ids=target_id, user_id=user_id)
                if res == "ERROR_1051": return "ERROR_1051"
                return res and res[0].get('friend_status') in [1, 2, 3]
            return False
    except Exception as e:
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
                    if new_links_count < 15:
                        msg = f"❌ Вы сможете добавить новую ссылку только после того, как выйдут 15 чужих (осталось: {15 - new_links_count})."
                        send_msg(vk, peer_id, msg, keyboard=get_main_keyboard(), track_user_id=user_id)
                        return False

        count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
        if count >= 20:
            oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
            if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))

        db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
        queue_pos = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    
    display_link = link if link.startswith('http') else f"https://{link}"
    msg = f"✅ Ваша ссылка добавлена в очередь!\n{display_link}\n\nВаша позиция: {queue_pos}"
    
    res = send_msg(vk, peer_id, msg, keyboard=get_main_keyboard(), track_user_id=user_id)
    if res and 'conversation_message_id' in res:
        schedule_delete(vk, peer_id, res['conversation_message_id'], 300)
    return True

def process_task(vk, task_id, user_id, peer_id, chat_type, user_link):
    try:
        if is_admin(user_id):
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        send_msg(vk, peer_id, "⏳ Принято! Проверяю ваши подписки, ожидайте (это займет около 5-10 секунд)...", track_user_id=user_id)
        
        api = get_api(user_id)
        if not api: 
            auth_url = get_auth_url(user_id)
            kb = VkKeyboard(inline=True)
            kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
            text = "🔄 Требуется обновление\n\nСессия доступа истекла.\nНажмите кнопку ниже и отправьте ссылку повторно."
            send_msg(vk, peer_id, text, keyboard=kb, track_user_id=user_id)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        # Проверка VIP
        vip_items = db_exec(f"SELECT id, link FROM vip_{chat_type} WHERE expires_at = 0 OR expires_at > ?", (int(time.time()),), fetch=True)
        failed_vip = []
        if vip_items:
            for item in vip_items:
                result = check_action(user_id, chat_type, item[1])
                
                if result is None or result == "NO_TOKEN":
                    auth_url = get_auth_url(user_id)
                    kb = VkKeyboard(inline=True)
                    kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
                    send_msg(vk, peer_id, "🔄 Требуется обновление\n\nНажмите кнопку ниже и отправьте ссылку повторно.", keyboard=kb, track_user_id=user_id)
                    db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
                    return
                elif result in ["ERROR_1051", False]:
                    failed_vip.append(item[1])

        if failed_vip:
            error_text = f"👤 [id{user_id}|Вы], Вы не выполнили условия VIP:\n\n"
            for idx, fail_link in enumerate(failed_vip, start=1):
                clean_name = fail_link if fail_link.startswith('http') else f"https://{fail_link}"
                error_text += f"{idx}. {clean_name}\n"
            
            error_text += "\n⏳ На выполнение: 7 мин.\n\n" + "="*35 + "\n\n"
            error_text += f"✔ По услуге VIP, или ХОЧЕШЬ в свой чат такого же БОТА ({BOT_NAME}), писать в личку админу:\n👉 {ADMIN_LINK}"
            
            res = send_msg(vk, peer_id, error_text, track_user_id=user_id)
            if res and 'conversation_message_id' in res:
                schedule_delete(vk, peer_id, res['conversation_message_id'], 300)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        # Проверка ОЧЕРЕДИ
        queue_items = db_exec(f"SELECT id, link FROM queue_{chat_type} WHERE user_id != ? ORDER BY id ASC LIMIT 15", (user_id,), fetch=True)
        failed_queue = []
        if queue_items:
            for item in queue_items:
                result = check_action(user_id, chat_type, item[1])
                
                if result is None or result == "NO_TOKEN":
                    auth_url = get_auth_url(user_id)
                    kb = VkKeyboard(inline=True)
                    kb.add_openlink_button('🔄 Авторизоваться заново', link=auth_url)
                    send_msg(vk, peer_id, "🔄 Требуется обновление\n\nНажмите кнопку ниже и отправьте ссылку повторно.", keyboard=kb, track_user_id=user_id)
                    db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
                    return
                elif result in ["ERROR_1051", False]:
                    failed_queue.append(item[1])

        if failed_queue:
            error_text = f"👤 [id{user_id}|Вы], Вы не выполнили взаимные условия:\n\n"
            for idx, fail_link in enumerate(failed_queue, start=1):
                clean_name = fail_link if fail_link.startswith('http') else f"https://{fail_link}"
                error_text += f"{idx}. {clean_name}\n"
            
            error_text += "\n⏳ На выполнение: 7 мин.\n\n" + "="*35 + "\n\n"
            
            if chat_type == 'comment':
                error_text += "💡 Напоминаем: ваш комментарий должен содержать минимум 4 слова (смайлы не считаются).\n\n"
                
            error_text += f"✔ По услуге VIP, или ХОЧЕШЬ в свой чат такого же БОТА ({BOT_NAME}), писать в личку админу:\n👉 {ADMIN_LINK}"
            
            res = send_msg(vk, peer_id, error_text, track_user_id=user_id)
            if res and 'conversation_message_id' in res:
                schedule_delete(vk, peer_id, res['conversation_message_id'], 300)
            db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))
            return

        # Все проверки пройдены
        add_to_queue(vk, peer_id, chat_type, user_id, user_link)
        db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))

    except Exception as e:
        logger.error(f"[ВОРКЕР] Ошибка задачи {task_id}: {e}", exc_info=True)
        db_exec("DELETE FROM task_queue WHERE id = ?", (task_id,))

def worker_loop(worker_id):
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
            logger.error(f"[ВОРКЕР {worker_id}] Ошибка: {e}")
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
            
            msg = "📋 Очередь:\n"
            for item in items:
                clean_link = item[1] if item[1].startswith('http') else f"https://{item[1]}"
                msg += f"{item[0]}. {clean_link}\n"
            send_msg(vk, peer_id, msg)

        elif cmd == '/del':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /del ID")
            q_id = int(parts[1])
            db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (q_id,))
            send_msg(vk, peer_id, f"✅ Успешно. Ссылка {q_id} удалена из очереди.")
            
        elif cmd == '/vip':
            if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
            items = db_exec(f"SELECT id, link FROM vip_{chat_type} ORDER BY id ASC", fetch=True)
            if not items: return send_msg(vk, peer_id, "💎 Список VIP-ссылок пуст.")
            
            msg = "💎 VIP:\n"
            for item in items:
                clean_link = item[1] if item[1].startswith('http') else f"https://{item[1]}"
                msg += f"{item[0]}. {clean_link}\n"
            send_msg(vk, peer_id, msg)

        elif cmd == '/addvip':
            if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /addvip ССЫЛКА ДНИ")
            link = parts[1]
            days = 0
            if len(parts) > 2:
                try: days = int(parts[2])
                except ValueError: pass 
                    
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
        send_msg(vk, peer_id, f"❌ Ошибка в команде: {e}.")

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК
# =====================================================================
last_msg_ids = {}
last_cmd_time = {}

def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        msg_id = msg.get('conversation_message_id') or msg.get('id')
        cmid = msg.get('conversation_message_id')
        
        if msg_id and (peer_id, msg_id) in last_msg_ids: return
        if msg_id: last_msg_ids[(peer_id, msg_id)] = True

        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        if not text: 
            if chat_type != 'private' and cmid: delete_msg(vk, peer_id, cmid)
            return

        if text.lower() in ['/start', 'привет', 'начать']:
            clear_user_messages(vk, peer_id, user_id) # Очистка старых сообщений бота
            kb = get_main_keyboard()
            photo = get_welcome_photo(vk, chat_type)
            
            if chat_type == 'comment':
                welcome_text = "👋 Привет! Я бот для взаимного пиара.\n\n💡 Напоминаем: ваш комментарий должен содержать минимум 4 слова (смайлы не считаются).\n\nОтправь мне ссылку на пост, и я проверю условия."
            else:
                welcome_text = "👋 Привет! Я бот для взаимного пиара.\n\nОтправь мне ссылку, и я проверю, выполнил ли ты условия."
                
            send_msg(vk, peer_id, welcome_text, keyboard=kb, attachment=photo, track_user_id=user_id)
            return

        if 'наши чаты' in text.lower():
            clear_user_messages(vk, peer_id, user_id)
            msg_text = "👇 Ваши чаты:\n\n"
            for c_type, links in CHAT_LINKS.items():
                if links: msg_text += f"🔗 {CHAT_NAMES.get(c_type, c_type)}: {links[0]}\n"
            send_msg(vk, peer_id, msg_text, track_user_id=user_id)
            return

        if is_admin(user_id) and text.startswith('/'):
            handle_admin_command(vk, peer_id, user_id, text, chat_type)
            return

        if chat_type != 'private':
            link_match = re.search(r'(https?://)?(vk\.(com|ru)/\S+)', text)
            
            # Очищаем старые сообщения бота при попытке отправить новую ссылку или мусор
            clear_user_messages(vk, peer_id, user_id)

            if not link_match:
                if cmid: delete_msg(vk, peer_id, cmid)
                msg = "🤖 Внимание!\nВ этом чате можно отправлять только ссылки."
                send_msg(vk, peer_id, msg, track_user_id=user_id)
                return
            
            clean_link = link_match.group(2)

            m_type = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', clean_link)
            if m_type:
                link_kind = m_type.group(1)
                if chat_type == 'subscribe' and link_kind in ['wall', 'video', 'clip']:
                    if cmid: delete_msg(vk, peer_id, cmid)
                    send_msg(vk, peer_id, "⚠️ В этот чат нужно присылать только ссылки на сообщества.", track_user_id=user_id)
                    return
                if chat_type != 'subscribe' and link_kind in ['club', 'public']:
                    if cmid: delete_msg(vk, peer_id, cmid)
                    send_msg(vk, peer_id, "⚠️ В этот чат нужно присылать только ссылки на посты.", track_user_id=user_id)
                    return
            
            if not is_link_alive(clean_link):
                if cmid: delete_msg(vk, peer_id, cmid)
                send_msg(vk, peer_id, "❌ Эта ссылка не работает (удалена, скрыта или недоступна). Пожалуйста, пришлите рабочую ссылку.", track_user_id=user_id)
                return

            now = time.time()
            if user_id in last_cmd_time and now - last_cmd_time[user_id] < 5:
                if cmid: delete_msg(vk, peer_id, cmid)
                send_msg(vk, peer_id, "❌ Не так быстро! Подождите 5 секунд.", track_user_id=user_id)
                return
            last_cmd_time[user_id] = now

            if is_admin(user_id):
                if cmid: delete_msg(vk, peer_id, cmid)
                add_to_queue(vk, peer_id, chat_type, user_id, clean_link)
                return

            task_count = db_exec("SELECT COUNT(*) FROM task_queue WHERE status = 'pending'", fetch=True)[0][0]
            if task_count > 100:
                if cmid: delete_msg(vk, peer_id, cmid)
                send_msg(vk, peer_id, "⚠️ Очень много заявок. Попробуйте через 2 минуты.", track_user_id=user_id)
                return

            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            if not has_token:
                if cmid: delete_msg(vk, peer_id, cmid)
                auth_url = get_auth_url(user_id)
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Вы первый раз кидаете ссылку. Нажмите кнопку ниже и пришлите ссылку еще раз.", keyboard=kb, track_user_id=user_id)
                return

            db_exec("INSERT INTO task_queue (user_id, peer_id, chat_type, link) VALUES (?, ?, ?, ?)", (user_id, peer_id, chat_type, clean_link))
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
                                send_msg(vk_bot, peer_id, f"⚠️ VIP-ссылка истекла и была удалена.")
                                break
            time.sleep(3600)
        except Exception as e:
            logger.error(f"Ошибка в фоновом чекере: {e}")
            time.sleep(60)

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
    if VK_TOKEN == 'ТОКЕН_БОТА': 
        logger.error("❌ Токен не указан!")
        return
        
    db_exec("UPDATE task_queue SET status = 'pending' WHERE status = 'processing'")
    
    threading.Thread(target=cleanup_and_vip_checker, daemon=True).start()
    for i in range(3):
        threading.Thread(target=worker_loop, args=(i,), daemon=True).start()
    threading.Thread(target=run_flask, daemon=True).start()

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
                logger.error(f"[LISTEN] Ошибка: {e}")
        
        listener_thread = threading.Thread(target=listen_events, daemon=True)
        listener_thread.start()
        
        start_time = time.time()
        while listener_thread.is_alive():
            time.sleep(1)
            if time.time() - start_time > 3600: break
        
        try: vk_session._session.close()
        except: pass
        
        time.sleep(2)

if __name__ == '__main__':
    main()
