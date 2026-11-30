import os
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
from flask import Flask, request
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# НАСТРОЙКА ЛОГИРОВАНИЯ (ВЫВОДИМ В КОНСОЛЬ, ЧТОБЫ ВИДЕТЬ В AMVERA)
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    stream=sys.stdout  # Явно указываем вывод в консоль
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

CLIENT_ID = os.environ.get('VK_CLIENT_ID', 'ТВОЙ_CLIENT_ID')
CLIENT_SECRET = os.environ.get('VK_CLIENT_SECRET', 'ТВОЙ_CLIENT_SECRET')
REDIRECT_URI = os.environ.get('REDIRECT_URI', 'https://vkkot-xagen-redandr93.msk1.amvera.tech/callback')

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
    'friend': ['ССЫЛКА_НА_ЧАТ_ДРУЗЬЯ'] 
}

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
DB_LOCK = threading.Lock()

def init_db():
    logger.info("--- ПРОВЕРКА БАЗЫ ДАННЫХ ---")
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS user_tokens 
                     (user_id INTEGER PRIMARY KEY, access_token TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auth_sessions 
                     (user_id INTEGER PRIMARY KEY, code_verifier TEXT)''')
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
    db_exec("INSERT OR REPLACE INTO auth_sessions (user_id, code_verifier) VALUES (?, ?)", (user_id, verifier))
    
    url = (
        f"https://id.vk.ru/authorize?"
        f"response_type=code&"
        f"client_id={CLIENT_ID}&"
        f"redirect_uri={REDIRECT_URI}&"
        f"scope=wall,offline&"
        f"state={user_id}&"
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

@app.route('/callback')
def callback():
    logger.info("=== ПОЛУЧЕН ЗАПРОС НА /CALLBACK ===")
    code = request.args.get('code')
    user_id = request.args.get('state')
    device_id = request.args.get('device_id')
    
    if not code or not user_id:
        return "Ошибка: нет кода или ID пользователя", 400
        
    session = db_exec("SELECT code_verifier FROM auth_sessions WHERE user_id = ?", (user_id,), fetch=True)
    if not session:
        return "Ошибка: сессия авторизации не найдена", 400
    code_verifier = session[0][0]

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
            send_msg(vk_bot, user_id, "✅ Авторизация прошла успешно! Теперь я могу проверять твои лайки. Пришли ссылку еще раз.")
            
            return "✅ Авторизация прошла успешно! Вернитесь в ВК."
        else:
            logger.error(f"Ошибка VK ID: {res_data}")
            return f"Ошибка VK ID: {res_data.get('error_description', 'Неизвестно')}", 400
            
    except Exception as e:
        logger.error(f"Ошибка OAuth: {e}")
        return f"Ошибка сервера: {e}", 500

def run_flask():
    port = 8080
    logger.info(f"=== ВЕБ-СЕРВЕР FLASK ЗАПУСКАЕТСЯ НА ПОРТУ {port} ===")
    try:
        app.run(host='0.0.0.0', port=port, threaded=True)
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА FLASK: {e}")

# =====================================================================
# ПРОВЕРКИ
# =====================================================================
def check_like(user_id, owner_id, item_id):
    token_row = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not token_row: return False
    try:
        api = vk_api.VkApi(token=token_row[0][0]).get_api()
        res = api.likes.isLiked(type='post', owner_id=owner_id, item_id=item_id, user_id=user_id)
        return res.get('liked', 0) == 1
    except: return False

def check_repost(user_id, owner_id, item_id): return True 
def check_subscribe(user_id, group_id): return True 
def check_comment(user_id, owner_id, item_id): return True 
def check_friend(user_id, target_id): return True 

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    table_q = f"queue_{chat_type}"
    user_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE user_id = ?", (user_id,), fetch=True)[0][0]
    
    if user_count >= 1:
        send_msg(vk, peer_id, "❌ Вы уже находитесь в очереди. Дождитесь своей очереди.")
        return
        
    total_count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    if total_count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
        
    db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
    send_msg(vk, peer_id, f"✅ Ваша ссылка добавлена в очередь!\n{link}")

def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        time.sleep(40)
        link_row = db_exec(f"SELECT link FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
        if not link_row: return
        user_link = link_row[0][0]
        queue_items = db_exec(f"SELECT link FROM queue_{chat_type}", fetch=True)
        if not queue_items:
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            return

        all_passed = True
        failed_target = ""

        for (target_link,) in queue_items:
            m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', target_link)
            if not m: continue
            o_type = m.group(1)
            owner = int(m.group(2))
            item = int(m.group(3)) if m.group(3) else 0
            
            passed = False
            if chat_type == 'like' and o_type == 'wall': passed = check_like(user_id, owner, item)
            elif chat_type == 'repost' and o_type == 'wall': passed = check_repost(user_id, owner, item)
            elif chat_type == 'comment' and o_type == 'wall': passed = check_comment(user_id, owner, item)
            elif chat_type == 'subscribe' and owner < 0: passed = check_subscribe(user_id, owner)
            elif chat_type == 'friend': passed = check_friend(user_id, ADMIN_ID)
            
            if not passed:
                all_passed = False
                failed_target = target_link
                break
            time.sleep(1)

        if all_passed:
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
        else:
            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            if not has_token:
                auth_url = get_auth_url(user_id)
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Для проверки нужно 1 раз авторизоваться. Нажмите кнопку ниже и пришлите ссылку заново:", keyboard=kb)
            else:
                send_msg(vk, peer_id, f"❌ Проверка не пройдена!\nВы не выполнили условие для:\n{failed_target}")
            
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка: {e}")

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        
        if not text: return
        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        if str(user_id) == str(ADMIN_ID):
            if text.lower() == '/admin':
                help_text = (
                    "👑 АДМИН-ПАНЕЛЬ\n\n"
                    "/reset_user [ID] — сбросить токен пользователя\n"
                    "/wipe_all — ОЧИСТИТЬ ВСЮ БАЗУ"
                )
                send_msg(vk, peer_id, help_text)
                return
                
            if text.lower().startswith('/reset_user'):
                parts = text.split()
                if len(parts) == 2 and parts[1].isdigit():
                    target_id = int(parts[1])
                    db_exec("DELETE FROM user_tokens WHERE user_id = ?", (target_id,))
                    db_exec("DELETE FROM auth_sessions WHERE user_id = ?", (target_id,))
                    for c_type in CHATS_CONFIG.values():
                        db_exec(f"DELETE FROM pending_verify_{c_type} WHERE user_id = ?", (target_id,))
                        db_exec(f"DELETE FROM queue_{c_type} WHERE user_id = ?", (target_id,))
                    send_msg(vk, peer_id, f"✅ Пользователь {target_id} сброшен.")
                else:
                    send_msg(vk, peer_id, "❌ Формат: /reset_user 1234567")
                return

            if text.lower() == '/wipe_all':
                db_exec("DELETE FROM user_tokens")
                db_exec("DELETE FROM auth_sessions")
                for c_type in CHATS_CONFIG.values():
                    db_exec(f"DELETE FROM pending_verify_{c_type}")
                    db_exec(f"DELETE FROM queue_{c_type}")
                    db_exec(f"DELETE FROM vip_{c_type}")
                send_msg(vk, peer_id, "🧹 ВСЯ БАЗА ДАННЫХ ПОЛНОСТЬЮ ОЧИЩЕНА.")
                return

        m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', text)
        if chat_type != 'private' and m:
            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, text, int(time.time())))
            
            if not has_token:
                auth_url = get_auth_url(user_id)
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Вы первый раз кидаете ссылку. Мне нужно ваше разрешение, чтобы проверять лайки.\n\n1. Нажмите кнопку ниже\n2. Разрешите доступ\n3. Пришлите ссылку еще раз", keyboard=kb)
                return

            send_msg(vk, peer_id, "⏳ Принято! Проверяю...")
            threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
            return
            
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
    logger.info("--- СТАРТ ФУНКЦИИ MAIN ---")
    
    # Запускаем Flask
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    if VK_TOKEN == 'ТОКЕН_БОТА': 
        logger.error("❌ Токен бота не указан в переменных!")
        return
        
    logger.info("--- ПОПЫТКА ПОДКЛЮЧЕНИЯ К ВК (LONGPOLL) ---")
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
            logger.info("Ждем 5 секунд и пробуем снова...")
            time.sleep(5)

if __name__ == '__main__':
    main()
