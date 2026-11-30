import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
import logging
from flask import Flask, request
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# НАСТРОЙКА ЛОГИРОВАНИЯ
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

# =====================================================================
# НАСТРОЙКИ (ЗАПОЛНИ ИХ!)
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 
ADMIN_LINK = "https://vk.com/id1120837312"

# НАСТРОЙКИ ДЛЯ АВТОРИЗАЦИИ
CLIENT_ID = os.environ.get('VK_CLIENT_ID', 'ТВОЙ_CLIENT_ID')
CLIENT_SECRET = os.environ.get('VK_CLIENT_SECRET', 'ТВОЙ_CLIENT_SECRET')
# Укажи свой домен Amvera!
REDIRECT_URI = os.environ.get('REDIRECT_URI', 'https://твой-проект.amvera.io/callback')

WHITELIST_IDS = [1120837312, 200008025199]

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
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        # ТАБЛИЦА ДЛЯ ТОКЕНОВ
        c.execute('''CREATE TABLE IF NOT EXISTS user_tokens 
                     (user_id INTEGER PRIMARY KEY, access_token TEXT)''')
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
# ФУНКЦИИ ПРОВЕРКИ
# =====================================================================
def check_like(user_id, owner_id, item_id):
    token_row = db_exec("SELECT access_token FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
    if not token_row:
        return False # Токена нет
    
    user_token = token_row[0][0]
    try:
        api = vk_api.VkApi(token=user_token).get_api()
        res = api.likes.isLiked(type='post', owner_id=owner_id, item_id=item_id, user_id=user_id)
        return res.get('liked', 0) == 1
    except Exception as e:
        logger.error(f"Ошибка проверки лайка у {user_id}: {e}")
        return False

# Заглушки для других проверок (репост, подписка и т.д.)
def check_repost(user_id, owner_id, item_id): return True # Заглушка
def check_subscribe(user_id, group_id): return True # Заглушка
def check_comment(user_id, owner_id, item_id): return True # Заглушка
def check_friend(user_id, target_id): return True # Заглушка

# =====================================================================
# ВЕБ-СЕРВЕР ДЛЯ АВТОРИЗАЦИИ (FLASK)
# =====================================================================
app = Flask(__name__)

@app.route('/callback')
def callback():
    code = request.args.get('code')
    user_id = request.args.get('state') # Сюда мы передали ID пользователя
    
    if not code or not user_id:
        return "Ошибка: нет кода или ID пользователя", 400
        
    # Меняем код на токен
    vk_session = vk_api.VkApi(app_id=CLIENT_ID, client_secret=CLIENT_SECRET)
    try:
        vk_session.auth(token_only=True, code=code, redirect_uri=REDIRECT_URI)
        token = vk_session.token['access_token']
        
        # Сохраняем в базу
        db_exec("INSERT OR REPLACE INTO user_tokens (user_id, access_token) VALUES (?, ?)", (user_id, token))
        
        # Отправляем сообщение пользователю через бота
        vk_bot = vk_api.VkApi(token=VK_TOKEN).get_api()
        send_msg(vk_bot, user_id, "✅ Авторизация прошла успешно! Теперь я могу проверять твои лайки. Пришли ссылку еще раз.")
        
        return "✅ Авторизация прошла успешно! Вернитесь в ВК и проверьте личные сообщения."
    except Exception as e:
        logger.error(f"Ошибка OAuth: {e}")
        return f"Ошибка авторизации: {e}", 400

def run_flask():
    # Amvera обычно требует слушать порт из переменной окружения PORT
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        if user_id in WHITELIST_IDS: time.sleep(10)
        else: time.sleep(30) # Даем время на авторизацию
            
        link_row = db_exec(f"SELECT link FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
        if not link_row: return
        user_link = link_row[0][0]
        
        queue_items = db_exec(f"SELECT link FROM queue_{chat_type}", fetch=True)
        if not queue_items:
            db_exec(f"INSERT INTO queue_{chat_type} (user_id, link, type) VALUES (?, ?, ?)", (user_id, user_link, chat_type))
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            send_msg(vk, peer_id, f"✅ Ваша ссылка добавлена в очередь!\n{user_link}")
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
            # ... (остальные проверки)
            
            if not passed:
                all_passed = False
                failed_target = target_link
                break
            time.sleep(1)

        if all_passed:
            db_exec(f"INSERT INTO queue_{chat_type} (user_id, link, type) VALUES (?, ?, ?)", (user_id, user_link, chat_type))
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            send_msg(vk, peer_id, f"✅ Все лайки проверены! Ссылка добавлена:\n{user_link}")
        else:
            # Если токена нет в базе - просим авторизоваться
            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            if not has_token:
                auth_url = f"https://oauth.vk.com/authorize?client_id={CLIENT_ID}&display=page&redirect_uri={REDIRECT_URI}&scope=wall,offline&response_type=code&state={user_id}"
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Для проверки лайков нужно 1 раз авторизоваться. Нажмите кнопку ниже:", keyboard=kb)
            else:
                send_msg(vk, peer_id, f"❌ Проверка не пройдена!\nНе выполнено условие для:\n{failed_target}\nПопробуйте снова.")
            
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка: {e}")

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        
        if not text: return
        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        # Упрощенная проверка на ссылку
        is_link = bool(re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', text))
        
        if chat_type != 'private' and is_link:
            # Проверяем, есть ли токен у пользователя
            has_token = db_exec("SELECT 1 FROM user_tokens WHERE user_id = ?", (user_id,), fetch=True)
            
            db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, text, int(time.time())))
            
            if not has_token:
                auth_url = f"https://oauth.vk.com/authorize?client_id={CLIENT_ID}&display=page&redirect_uri={REDIRECT_URI}&scope=wall,offline&response_type=code&state={user_id}"
                kb = VkKeyboard(inline=True)
                kb.add_openlink_button('🔐 Авторизоваться', link=auth_url)
                send_msg(vk, peer_id, "⚠️ Вы первый раз кидаете ссылку. Мне нужно ваше разрешение, чтобы проверять лайки.\n\n1. Нажмите кнопку ниже\n2. Разрешите доступ\n3. Пришлите ссылку еще раз (или подождите)", keyboard=kb)
                return

            send_msg(vk, peer_id, "⏳ Принято! Проверяю лайки...")
            threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
            return
            
    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
    # Запускаем Flask в отдельном потоке
    threading.Thread(target=run_flask, daemon=True).start()
    logger.info("=== ВЕБ-СЕРВЕР ЗАПУЩЕН ===")

    if VK_TOKEN == 'ТОКЕН_БОТА': 
        logger.error("Токен не указан!")
        return
        
    vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
    vk = vk_session.get_api()
    
    while True:
        try:
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
            logger.info("=== БОТ ЗАПУЩЕН ===")
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    process_message(vk, event)
        except Exception as e:
            logger.error(f"ОШИБКА LONGPOLL: {e}. Ждем 5 сек...")
            time.sleep(5)

if __name__ == '__main__':
    main()
