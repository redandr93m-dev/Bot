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
from flask import Flask, request
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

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

# VK ID
CLIENT_ID = os.environ.get('VK_CLIENT_ID', 'ТВОЙ_CLIENT_ID')
CLIENT_SECRET = os.environ.get('VK_CLIENT_SECRET', 'ТВОЙ_CLIENT_SECRET')

# Коллбэк
REDIRECT_URI = "https://vkbot-xagen-redandr93.msk1.amvera.tech/callback"

CHAT_NAMES = {
    'like': 'Лайки 15/5 |Хаген',
    'repost': 'Репосты 15/5| Хаген',
    'comment': 'Комментарии 15/5| Хаген',
    'subscribe': 'Подписки 15/5| Хаген',
    'friend': 'Друзья 15/5| Хаген'
}

# ID чатов сохранены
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
# БАЗА ДАННЫХ
# =====================================================================
DB_PATH = '/data/bot.db'
DB_LOCK = threading.Lock()

def init_db():
    logger.info("--- ПРОВЕРКА БАЗЫ ДАННЫХ ---")
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS user_tokens 
                     (user_id INTEGER PRIMARY KEY, access_token TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auth_sessions 
                     (user_id INTEGER PRIMARY KEY, code_verifier TEXT, device_id TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins 
                     (user_id INTEGER PRIMARY KEY)''')
        c.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (ADMIN_ID,))
        
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, expires_at INTEGER DEFAULT 0)')
            c.execute(f'CREATE TABLE IF NOT EXISTS pending_verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, start_time INTEGER)')
        conn.commit()
        conn.close()
    logger.info("=== БАЗА ДАННЫХ ГОТОВА ===")

init_db()

def db_exec(query, params=(), fetch=False):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        try:
            c = conn.cursor()
            c.execute(query, params)
            if fetch: return c.fetchall()
            conn.commit()
        except Exception as e:
            logger.error(f"ОШИБКА БАЗЫ ДАННЫХ: {e}")
        finally:
            conn.close()

def send_msg(vk, peer_id, text, keyboard=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
        return vk.messages.send(**kwargs)
    except Exception as e: 
        logger.error(f"ОШИБКА ОТПРАВКИ: {e}")

# =====================================================================
# ФУНКЦИИ PKCE И VK ID
# =====================================================================
def generate_pkce():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('utf-8').rstrip('=')
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('utf-8')).digest()).decode('utf-8').rstrip('=')
    return verifier, challenge

def get_auth_url(user_id):
    verifier, challenge = generate_pkce()
    device_id = str(uuid.uuid4())
    
    db_exec("INSERT OR REPLACE INTO auth_sessions (user_id, code_verifier, device_id) VALUES (?, ?, ?)", (user_id, verifier, device_id))
    
    url = (
        f"https://id.vk.ru/authorize?"
        f"response_type=code&"
        f"client_id={CLIENT_ID}&"
        f"redirect_uri={REDIRECT_URI}&"
        f"scope=wall,friends,groups,offline&"
        f"state={user_id}&"
        f"device_id={device_id}&"
        f"code_challenge={challenge}&"
        f"code_challenge_method=S256"
    )
    return url

# =====================================================================
# ВЕБ-СЕРВЕР FLASK
# =====================================================================
app = Flask(__name__)

@app.route('/')
def index():
    return "Bot is running!"

@app.route('/callback', methods=['GET', 'POST'])
def callback():
    logger.info("=== ПОЛУЧЕН ЗАПРОС НА /CALLBACK ===")
    code = request.args.get('code') or request.form.get('code')
    user_id = request.args.get('state') or request.form.get('state')
    device_id = request.args.get('device_id') or request.form.get('device_id')
    
    if not code or not user_id:
        logger.error(f"DEBUG ERROR: Нет кода ({code}) или ID ({user_id})")
        return "Ошибка: нет кода или ID пользователя", 400
        
    session = db_exec("SELECT code_verifier, device_id FROM auth_sessions WHERE user_id = ?", (user_id,), fetch=True)
    if not session:
        logger.error(f"DEBUG ERROR: Сессия для user_id {user_id} не найдена в базе!")
        return "Ошибка: сессия авторизации не найдена", 400
    
    code_verifier = session[0][0]
    saved_device_id = session[0][1]
    
    if not device_id:
        device_id = saved_device_id

    token_url = "https://id.vk.ru/oauth2/auth"
    payload = {
        'grant_type': 'authorization_code',
        'code': code,
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'redirect_uri': REDIRECT_URI,
        'code_verifier': code_verifier,
        'device_id': device_id
    }
    
    try:
        response = requests.post(token_url, data=payload, timeout=10)
        res_data = response.json()
        
        if 'access_token' in res_data:
            token = res_data['access_token']
            db_exec("INSERT OR REPLACE INTO user_tokens (user_id, access_token) VALUES (?, ?)", (user_id, token))
            db_exec("DELETE FROM auth_sessions WHERE user_id = ?", (user_id,))
            
            vk_bot = vk_api.VkApi(token=VK_TOKEN).get_api()
            
            welcome_text = (
                "✅ Авторизация успешна!\n\n"
                "⚠️ Важное условие: добавьте администратора в друзья для работы бота: "
                f"{ADMIN_LINK}\n\n"
                "Пришлите ссылку еще раз."
            )
            send_msg(vk_bot, user_id, welcome_text)
            
            return "✅ Авторизация прошла успешно! Вернитесь в ВК."
        else:
            logger.error(f"Ошибка VK ID: {res_data}")
            return f"Ошибка VK ID: {res_data.get('error_description', 'Неизвестно')}", 400
            
    except Exception as e:
        logger.error(f"Ошибка OAuth: {e}")
        return f"Ошибка сервера: {e}", 500

def run_flask():
    port = int(os.environ.get("PORT", 80))
    logger.info(f"=== FLASK ЗАПУЩЕН НА ПОРТУ {port} ===")
    try:
        app.run(host='0.0.0.0', port=port, threaded=True)
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА FLASK: {e}")

# =====================================================================
# ЗАЩИТА ОТ ЛИМИТОВ ВК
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
            result = api_method(**kwargs)
            return result
        except Exception as e:
            error_str = str(e)
            logger.error(f"Ошибка API: {error_str}")
            if "1051" in error_str:
                return "ERROR_1051"
            return None
        finally:
            LAST_API_CALL_TIME = time.time()

# =====================================================================
# ФУНКЦИИ ПРОВЕРКИ И ССЫЛОК
# =====================================================================
def resolve_link(vk_api_instance, link):
    match = re.search(r'vk\.(com|ru)/([a-zA-Z0-9_]+)', link)
    if match:
        screen_name = match.group(2)
        try:
            res = safe_api_call(vk_api_instance.utils.resolveScreenName, screen_name=screen_name)
            if res and isinstance(res, dict) and 'object_id' in res:
                if res['type'] == 'group':
                    return f"https://vk.com/club{res['object_id']}"
                elif res['type'] == 'user':
                    return f"https://vk.com/id{res['object_id']}"
        except Exception as e:
            logger.error(f"Ошибка resolveScreenName: {e}")
    return link

def get_api(user_id):
    token_row = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not token_row: 
        return None
    try: 
        return vk_api.VkApi(token=token_row[0][0]).get_api()
    except Exception as e: 
        return None

def check_action(user_id, chat_type, target_link):
    api = get_api(user_id)
    if not api: return None

    m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', target_link)
    if not m: return True
    o_type = m.group(1)
    owner = int(m.group(2))
    item = int(m.group(3)) if m.group(3) else 0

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
                            if copy['owner_id'] == owner and copy['id'] == item:
                                return True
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
        elif chat_type == 'subscribe' and owner < 0:
            res = safe_api_call(api.groups.isMember, group_id=abs(owner), user_id=user_id)
            if res == "ERROR_1051": return "ERROR_1051"
            return res == 1
        elif chat_type == 'friend':
            target_id = abs(owner) if o_type in ['id', 'public'] else owner
            if target_id > 0:
                res = safe_api_call(api.friends.areFriends, user_ids=target_id, user_id=user_id)
                if res == "ERROR_1051": return "ERROR_1051"
                return res and res[0].get('friend_status') in [2, 3]
            return True
    except Exception as e:
        logger.error(f"Ошибка проверки: {e}")
        return False
    return True

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    table_q = f"queue_{chat_type}"
    
    if not is_admin(user_id):
        user_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE user_id = ?", (user_id,), fetch=True)[0][0]
        
        if user_count >= 1:
            last_user_link = db_exec(f"SELECT id FROM {table_q} WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,), fetch=True)
            if last_user_link:
                new_links_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE id > ?", (last_user_link[0][0],), fetch=True)[0][0]
                if new_links_count < 5:
                    send_msg(vk, peer_id, f"❌ Вы сможете добавить новую ссылку только после того, как выйдут 5 чужих (осталось: {5 - new_links_count}).")
                    return False

    # Очередь максимум 15. Если 15, удаляем первую (сдвигаем)
    count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    if count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest:
            db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))

    db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
    
    # Пункт 4: Умные уведомления
    queue_pos = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    send_msg(vk, peer_id, f"✅ Ваша ссылка добавлена в очередь!\n{link}\n\nВаша позиция: {queue_pos}\nЖдем вашу активность через 5 публикаций.")
    return True

def check_verify_background(vk, peer_id, chat_type, user_id, is_retry=False):
    try:
        # ЕСЛИ АДМИН - ДОБАВЛЯЕМ СРАЗУ БЕЗ ЗАДЕРЖЕК И ПРОВЕРОК
        if is_admin(user_id):
            link_row = db_exec(f"SELECT link FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
            if link_row:
                user_link = link_row[0][0]
                if add_to_queue(vk, peer_id, chat_type, user_id, user_link):
                    db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            return

        # Пункт 5: Текст принято
        send_msg(vk, peer_id, "⏳ Проверяю подписки, подождите...")
        if not is_retry: time.sleep(30)
        
        link_row = db_exec(f"SELECT link FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
        if not link_row: return
        user_link = link_row[0][0]
        
        api = get_api(user_id)
        if not api: return

        # 1. СНАЧАЛА ПРОВЕРЯЕМ VIP
        vip_items = db_exec(f"SELECT id, link FROM vip_{chat_type}", fetch=True)
        failed_vip = []
        if vip_items:
            for item in vip_items:
                target = item[1]
                result = check_action(user_id, chat_type, target)
                
                # Пункт 1: Мертвые ссылки
                if result is None: 
                    # Проверяем на ошибку 100 (не существует)
                    m = re.search(r'(club|public|id)(-?\d+)', target)
                    if m:
                        test_res = safe_api_call(api.groups.getById, group_id=abs(int(m.group(2))))
                        if not test_res:
                            db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (item[0],))
                            logger.info(f"Удалена мертвая VIP ссылка: {target}")
                            continue
                    return
                elif result == "ERROR_1051": return
                elif result == False: failed_vip.append(target)

        if failed_vip:
            error_text = f"❌ [id{user_id}|Вы] не выполнили условия VIP:\n\n"
            for fail_link in failed_vip[:10]:
                error_text += f"— {fail_link}\n"
            error_text += "\nПодпишитесь и пришлите ссылку заново."
            send_msg(vk, peer_id, error_text)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            return

        # 2. ЗАТЕМ ПРОВЕРЯЕМ ОЧЕРЕДЬ
        queue_items = db_exec(f"SELECT id, link FROM queue_{chat_type} WHERE user_id != ? ORDER BY id ASC LIMIT 15", (user_id,), fetch=True)
        failed_queue = []
        if queue_items:
            for item in queue_items:
                target = item[1]
                result = check_action(user_id, chat_type, target)
                
                # Пункт 1: Мертвые ссылки в очереди
                if result is None:
                    m = re.search(r'(club|public|id)(-?\d+)', target)
                    if m:
                        test_res = safe_api_call(api.groups.getById, group_id=abs(int(m.group(2))))
                        if not test_res:
                            db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (item[0],))
                            logger.info(f"Удалена мертвая ссылка из очереди: {target}")
                            continue
                    return
                elif result == "ERROR_1051": return
                elif result == False: failed_queue.append(target)

        if failed_queue:
            error_text = f"❌ [id{user_id}|Вы] не выполнили условия очереди:\n\n"
            for fail_link in failed_queue[:10]:
                error_text += f"— {fail_link}\n"
            error_text += "\nПодпишитесь и пришлите ссылку заново."
            send_msg(vk, peer_id, error_text)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            return

        # ЕСЛИ ВСЕ ОК
        if add_to_queue(vk, peer_id, chat_type, user_id, user_link):
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))

    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка: {e}")

# =====================================================================
# АДМИН-ПАНЕЛЬ
# =====================================================================
def is_admin(user_id):
    res = db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True)
    return bool(res)

def handle_admin_command(vk, peer_id, user_id, text, chat_type):
    parts = text.split()
    cmd = parts[0].lower()

    if cmd == '/addadmin':
        try:
            target_id = int(parts[1])
            db_exec("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (target_id,))
            send_msg(vk, peer_id, f"✅ Успешно. {target_id} добавлен в админы.")
        except: send_msg(vk, peer_id, "❌ Формат: /addadmin ID")
    
    elif cmd == '/deladmin':
        try:
            target_id = int(parts[1])
            if target_id == ADMIN_ID:
                send_msg(vk, peer_id, "❌ Главного админа удалить нельзя.")
                return
            db_exec("DELETE FROM admins WHERE user_id = ?", (target_id,))
            send_msg(vk, peer_id, f"✅ Успешно. {target_id} удален из админов.")
        except: send_msg(vk, peer_id, "❌ Формат: /deladmin ID")
        
    elif cmd == '/queue':
        if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
        items = db_exec(f"SELECT id, link FROM queue_{chat_type} ORDER BY id ASC LIMIT 10", fetch=True)
        if not items: return send_msg(vk, peer_id, "Очередь пуста.")
        msg = "📋 Очередь:\n" + "\n".join([f"{item[0]}. {item[1]}" for item in items])
        send_msg(vk, peer_id, msg)

    elif cmd == '/del':
        if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /del ID")
        try:
            q_id = int(parts[1])
            db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (q_id,))
            send_msg(vk, peer_id, f"✅ Успешно. Ссылка {q_id} удалена из очереди.")
        except: send_msg(vk, peer_id, "❌ Формат: /del ID")
        
    elif cmd == '/vip':
        if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
        items = db_exec(f"SELECT id, link FROM vip_{chat_type} ORDER BY id ASC", fetch=True)
        if not items: return send_msg(vk, peer_id, "VIP пуст.")
        msg = "💎 VIP:\n" + "\n".join([f"{item[0]}. {item[1]}" for item in items])
        send_msg(vk, peer_id, msg)

    elif cmd == '/addvip':
        try:
            link = parts[1]
            days = int(parts[2]) if len(parts) > 2 else 0
            expires = int(time.time()) + (days * 86400) if days > 0 else 0
            db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
            send_msg(vk, peer_id, f"✅ Успешно. VIP добавлен.")
        except: send_msg(vk, peer_id, "❌ Формат: /addvip ССЫЛКА ДНИ")

    elif cmd == '/delvip':
        if len(parts) < 2: return send_msg(vk, peer_id, "❌ Формат: /delvip ID")
        try:
            v_id = int(parts[1])
            db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (v_id,))
            send_msg(vk, peer_id, f"✅ Успешно. VIP {v_id} удален.")
        except: send_msg(vk, peer_id, "❌ Формат: /delvip ID")

    elif cmd == '/clear':
        if chat_type == 'private': return send_msg(vk, peer_id, "❌ Только в чатах.")
        db_exec(f"DELETE FROM queue_{chat_type}")
        send_msg(vk, peer_id, "✅ Успешно. Очередь полностью очищена.")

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
        msg_id = msg['id']
        
        if peer_id in last_msg_ids and last_msg_ids[peer_id] == msg_id:
            return
        last_msg_ids[peer_id] = msg_id

        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        if not text: 
            if chat_type != 'private':
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
                except Exception as e: logger.error(f"Ошибка удаления пустого сообщения: {e}")
            return

        # --- ПРИВЕТСТВИЕ И МЕНЮ ---
        if text.lower() in ['/start', 'привет', 'начать']:
            welcome_text = "👋 Привет! Я бот для взаимного пиара.\n\nОтправь мне ссылку на свой пост (или профиль), и я проверю, выполнил ли ты условия."
            send_msg(vk, peer_id, welcome_text)
            return

        if 'наши чаты' in text.lower():
            kb = VkKeyboard(inline=True)
            for c_type, links in CHAT_LINKS.items():
                if links and links[0] != 'ССЫЛКА_НА_ЧАТ_ДРУЗЬЯ':
                    kb.add_openlink_button(f'Чат {c_type}', link=links[0])
                    kb.add_line()
            send_msg(vk, peer_id, "👇 Выберите нужный чат:", keyboard=kb)
            return

        # --- АДМИНКА ---
        if is_admin(user_id) and text.startswith('/'):
            handle_admin_command(vk, peer_id, user_id, text, chat_type)
            return

        # --- ОБРАБОТКА ССЫЛОК ---
        if chat_type != 'private':
            # Пункт 6: Очистка мусора (ищем ссылку внутри текста)
            link_match = re.search(r'(https?://)?(vk\.(com|ru)/\S+)', text)
            if not link_match:
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
                except Exception as e: logger.error(f"Ошибка удаления не-ссылки: {e}")
                return
            
            clean_link = link_match.group(2)

            # ЗАГЛУШКА ДЛЯ НЕРАБОЧИХ ЧАТОВ
            if chat_type != 'subscribe':
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
                except Exception as e: logger.error(f"Ошибка удаления в заглушке: {e}")
                send_msg(vk, peer_id, "🛠 Этот чат временно находится в разработке. Проверка лайков и репостов через VK ID недоступна. Пока работает только чат «Подписки».")
                return

            # Пункт 2: Ограничение частоты
            now = time.time()
            if user_id in last_cmd_time and now - last_cmd_time[user_id] < 30:
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
                except Exception as e: logger.error(f"Ошибка удаления при флуде: {e}")
                send_msg(vk, peer_id, "❌ Не так быстро! Подождите 30 секунд перед следующей проверкой.")
                return
            last_cmd_time[user_id] = now

            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)

            if not has_token:
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
                except Exception as e: logger.error(f"Ошибка удаления при запросе токена: {e}")
                auth_url = get_auth_url(user_id)
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Вы первый раз кидаете ссылку. Мне нужно ваше разрешение.\n\n1. Нажмите кнопку ниже\n2. Разрешите доступ\n3. Пришлите ссылку еще раз", keyboard=kb)
                return

            api = get_api(user_id)
            if api:
                resolved_link = resolve_link(api, clean_link)
                if resolved_link != clean_link:
                    clean_link = resolved_link
                    logger.info(f"Ссылка распознана как: {clean_link}")

            db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, clean_link, int(time.time())))

            try: vk.messages.delete(message_ids=msg_id, delete_for_all=1)
            except Exception as e: logger.error(f"Ошибка удаления перед проверкой: {e}")

            threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
            return
            
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# =====================================================================
# ФОНОВЫЕ ЗАДАЧИ
# =====================================================================
def cleanup_and_vip_checker():
    logger.info("--- СТАРТ ФОНОВОГО ЧЕКЕРА ---")
    while True:
        try:
            time.sleep(3600)  # Раз в час
            
            # Пункт 3: Очистка старых сессий (старше 1 часа)
            with DB_LOCK:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                c = conn.cursor()
                c.execute("DELETE FROM auth_sessions WHERE rowid IN (SELECT rowid FROM auth_sessions)") # Упрощенный вариант, так как нет поля времени
                conn.commit()
                conn.close()

            # Пункт 7: Проверка истечения VIP
            vk_bot = vk_api.VkApi(token=VK_TOKEN).get_api()
            now_ts = int(time.time())
            for chat_type in CHATS_CONFIG.values():
                expired = db_exec(f"SELECT id FROM vip_{chat_type} WHERE expires_at > 0 AND expires_at < ?", (now_ts,), fetch=True)
                if expired:
                    for item in expired:
                        db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (item[0],))
                        logger.info(f"Истек VIP ID {item[0]} в {chat_type}")
                        # Отправка уведомления админу
                        send_msg(vk_bot, ADMIN_ID, f"⚠️ Внимание! VIP-ссылка (ID {item[0]}) в чате «{CHAT_NAMES[chat_type]}» истекла и была удалена.")

        except Exception as e:
            logger.error(f"Ошибка в фоновом чекере: {e}")

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
    logger.info("--- СТАРТ ФУНКЦИИ MAIN ---")
    
    # Запуск фонового чекера
    threading.Thread(target=cleanup_and_vip_checker, daemon=True).start()
    
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    if VK_TOKEN == 'ТОКЕН_БОТА': 
        logger.error("❌ Токен не указан!")
        return
        
    vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
    vk = vk_session.get_api()
    
    while True:
        try:
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
            logger.info("=== БОТ ЗАПУЩЕН И СЛУШАЕТ ЧАТЫ ===")
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    process_message(vk, event)
        except Exception as e:
            logger.error(f"❌ ОШИБКА LONGPOLL: {e}")
            time.sleep(5)

if __name__ == '__main__':
    main()
