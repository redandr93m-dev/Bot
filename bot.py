import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 
ADMIN_LINK = "https://vk.ru/id1120837312"

FAKE_CHECK = True 

CHAT_NAMES = {
    'like': 'Лайки | Хаген',
    'repost': 'Репосты | Хаген',
    'comment': 'Комментарии | Хаген',
    'subscribe': 'Подписки 15/5| Хаген'
}

CHATS_CONFIG = {
    2000000001: 'like',
    2000000002: 'repost',
    2000000003: 'comment',
    2000000004: 'subscribe'
}

CHAT_LINKS = {
    'like': ['https://vk.me/join/Dd64k8A5XX5T_MqqGyKt5sKGObREt1bkFcU='],
    'repost': ['https://vk.me/join/evWhAZ9AdOeigGaos2k8fA3AztQDN2GOmH0='],
    'comment': ['https://vk.me/join/gdzLngTPEUkoJm7Uh8YWrAOIgKw7n3oNOIw='],
    'subscribe': ['https://vk.me/join/4zbXtPN51HAI5D3esLz7U3cgikuWoTQ6W74=']
}

USER_TOKENS = []
env_token_1 = os.environ.get('USER_TOKEN_1')
if env_token_1: USER_TOKENS.append(env_token_1)

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
_VERIFY_IN_PROGRESS = set()
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}

def init_db():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
            c.execute(f'CREATE TABLE IF NOT EXISTS verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
        conn.commit()
        conn.close()
    print("=== БАЗА ДАННЫХ ГОТОВА ===", flush=True)

init_db()
_VERIFY_IN_PROGRESS.clear()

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

def get_user_name(vk, user_id):
    if user_id in _USER_NAME_CACHE: return _USER_NAME_CACHE[user_id]
    try:
        res = vk.users.get(user_ids=user_id)
        if res and len(res) > 0:
            name = f"{res[0].get('first_name', '')} {res[0].get('last_name', '')}".strip()
            if name:
                _USER_NAME_CACHE[user_id] = name
                return name
    except: pass
    return f"id{user_id}"

def send_msg(vk, peer_id, text, keyboard=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
        return vk.messages.send(**kwargs)
    except Exception as e: 
        print(f"ОШИБКА ОТПРАВКИ: {e}", flush=True)

# =====================================================================
# КЛАВИАТУРЫ
# =====================================================================
def get_main_reply_kb():
    kb = VkKeyboard(one_time=False)
    kb.add_button('💬 Наши чаты', color=VkKeyboardColor.PRIMARY)
    kb.add_button('💎 Заказать VIP', color=VkKeyboardColor.POSITIVE)
    kb.add_line()
    kb.add_button('📜 Правила чата', color=VkKeyboardColor.SECONDARY)
    return kb

def get_user_kb(chat_type):
    kb = VkKeyboard(inline=True)
    kb.add_button('📜 Правила', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'rules', 'type': chat_type}))
    return kb

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ И ПРОВЕРКИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id):
    table_q = f"queue_{chat_type}"
    count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    
    if count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
            
    db_exec(f"INSERT INTO {table_q} (user_id, link, type, owner_id, item_id) VALUES (?, ?, ?, ?, ?)", (user_id, link, chat_type, owner_id, item_id))
    
    user_name = get_user_name(vk, user_id)
    kb = get_user_kb(chat_type)
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    
    text = (
        f"✅ {user_name}, всё выполнено!\n"
        f"⏳ Ждём вас через 5 публикаций.\n\n"
        f"👇 Ваша ссылка добавлена в чат ({chat_name}):\n"
        f"{link}\n\n"
        f"💬 По всем вопросам обращайтесь к админу:\n"
        f"{ADMIN_LINK}\n\n"
        f"💎 Хотите получать больше просмотров? Закажите VIP!"
    )
    send_msg(vk, peer_id, text, keyboard=kb)

def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        time.sleep(0.5) 
        
        row = db_exec(f"SELECT link, owner_id, item_id FROM verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
        if not row: 
            return

        link, owner_id, item_id = row[0]
        db_exec(f"DELETE FROM verify_{chat_type} WHERE user_id = ?", (user_id,))
        add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id)
        
    except Exception as e:
        print(f"ОШИБКА В ПОТОКЕ ПРОВЕРКИ: {e}", flush=True)
        send_msg(vk, peer_id, "❌ Произошла ошибка при проверке. Попробуйте еще раз.")
    finally:
        _VERIFY_IN_PROGRESS.discard(user_id)

def handle_message_event(vk, event):
    payload = event.obj.payload
    if isinstance(payload, str):
        payload = json.loads(payload)
    
    try:
        vk.messages.sendMessageEventAnswer(
            event_id=event.obj.event_id,
            user_id=event.obj.user_id,
            peer_id=event.obj.peer_id
        )
    except Exception:
        pass

    if payload.get('cmd') == 'rules':
        c_type = payload.get('type')
        chat_name = CHAT_NAMES.get(c_type, c_type)
        rules_text = (
            f"📜 ПРАВИЛА ЧАТА {chat_name.upper()}\n\n"
            f"👋 Добро пожаловать! Здесь мы помогаем друг другу.\n\n"
            f"📌 КАК ЭТО РАБОТАЕТ:\n"
            f"1️⃣ Добавьте админа в друзья: {ADMIN_LINK}\n"
            f"2️⃣ Выполните задание (лайк/репост/подписку).\n"
            f"3️⃣ Отправьте ссылку на ваш пост/группу в чат.\n"
            f"4️⃣ Бот добавит вас в очередь и покажет другим участникам.\n\n"
            f"⏱️ ОТРАБОТКА:\n"
            f"Вам нужно выполнить 5 заданий других участников, чтобы ваша ссылка вышла из очереди.\n\n"
            f"🎁 БОНУСЫ:\n"
            f"Пригласите 10 друзей и получите VIP на 1 день бесплатно!\n\n"
            f"💎 Хотите вне очереди? Закажите VIP у админа: {ADMIN_LINK}"
        )
        send_msg(vk, event.obj.peer_id, rules_text)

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
        
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()
        
        chat_type = CHATS_CONFIG.get(peer_id, 'private')
        chat_name = CHAT_NAMES.get(chat_type, 'Личные сообщения')

        # --- КОМАНДЫ АДМИНА ---
        if str(user_id) == str(ADMIN_ID):
            if text.lower().startswith('/addvip '):
                parts = text.split()
                if len(parts) >= 2:
                    link = parts[1]
                    days = int(parts[2]) if len(parts) > 2 else 0
                    
                    m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', link)
                    if m:
                        owner = int(m.group(2))
                        if not owner < 0: owner = -owner
                        item = int(m.group(3)) if m.group(3) else 0
                        
                        expires = int(time.time()) + (days * 86400) if days > 0 else 0
                        table_v = f"vip_{chat_type}"
                        db_exec(f"INSERT INTO {table_v} (link, type, owner_id, item_id, expires_at) VALUES (?, ?, ?, ?, ?)", 
                                (link, chat_type, owner, item, expires))
                        send_msg(vk, peer_id, f"✅ VIP добавлен в чат {chat_name} на {days} дн. (0 = навсегда)", keyboard=get_main_reply_kb())
                    else:
                        send_msg(vk, peer_id, "❌ Неверный формат ссылки. Пример: /addvip https://vk.com/wall-123_456 0", keyboard=get_main_reply_kb())
                else:
                    send_msg(vk, peer_id, "❌ Формат: /addvip https://vk.com/wall-123_456 0", keyboard=get_main_reply_kb())
                return
            
            elif text.lower() == '/clearvip':
                db_exec(f"DELETE FROM vip_{chat_type}")
                send_msg(vk, peer_id, f"🧹 Все VIP чата {chat_name} удалены.", keyboard=get_main_reply_kb())
                return

        # --- КОМАНДЫ ПОЛЬЗОВАТЕЛЕЙ ---
        clean_text = text.replace('💬', '').replace('💎', '').replace('📜', '').strip().lower()
        clean_text = re.sub(r'\s+', ' ', clean_text)

        if 'наши чаты' in clean_text:
            kb = VkKeyboard(inline=True)
            for c_type, links in CHAT_LINKS.items():
                if c_type != chat_type and links:
                    kb.add_openlink_button(f'Чат {CHAT_NAMES.get(c_type, c_type)}', link=links[0])
            send_msg(vk, peer_id, "👇 Выберите нужный чат:", keyboard=kb)
            return

        elif 'заказать vip' in clean_text:
            send_msg(vk, peer_id, f"💎 Для заказа VIP-услуг (вне очереди) напишите админу:\n{ADMIN_LINK}", keyboard=get_main_reply_kb())
            return

        elif 'правила' in clean_text or '/start' in clean_text:
            rules_text = (
                f"📜 ПРАВИЛА ЧАТА {chat_name.upper()}\n\n"
                f"👋 Добро пожаловать! Здесь мы помогаем друг другу.\n\n"
                f"📌 КАК ЭТО РАБОТАЕТ:\n"
                f"1️⃣ Добавьте админа в друзья: {ADMIN_LINK}\n"
                f"2️⃣ Выполните задание (лайк/репост/подписку).\n"
                f"3️⃣ Отправьте ссылку на ваш пост/группу в чат.\n"
                f"4️⃣ Бот добавит вас в очередь и покажет другим участникам.\n\n"
                f"⏱️ ОТРАБОТКА:\n"
                f"Вам нужно выполнить 5 заданий других участников, чтобы ваша ссылка вышла из очереди.\n\n"
                f"🎁 БОНУСЫ:\n"
                f"Пригласите 10 друзей и получите VIP на 1 день бесплатно!\n\n"
                f"💎 Хотите вне очереди? Закажите VIP у админа: {ADMIN_LINK}"
            )
            send_msg(vk, peer_id, rules_text, keyboard=get_main_reply_kb())
            return

        elif text.lower() == '/admin':
            help_text = (
                f"👑 АДМИН-ПАНЕЛЬ (чат: {chat_name})\n\n"
                "/addvip ССЫЛКА [дней] — добавить VIP (0 - навсегда)\n"
                "/clearvip — удалить все VIP\n\n"
                "Пример: /addvip https://vk.com/wall-123_456 7"
            )
            send_msg(vk, peer_id, help_text, keyboard=get_main_reply_kb())
            return

        # --- ОТПРАВКА ССЫЛКИ ПОЛЬЗОВАТЕЛЕМ ---
        if chat_type != 'private':
            m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', text)
            short_link_match = re.search(r'vk\.(?:com|ru)/([a-zA-Z0-9_]+)', text)
            
            if m:
                if user_id in _VERIFY_IN_PROGRESS:
                    send_msg(vk, peer_id, "⏳ Подождите, ваша предыдущая ссылка еще проверяется.")
                    return
                
                owner = int(m.group(2))
                item = int(m.group(3)) if m.group(3) else 0
                
                db_exec(f"INSERT OR REPLACE INTO verify_{chat_type} (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, text, owner, item))
                send_msg(vk, peer_id, "⏳ Проверяю ваши условия...")
                _VERIFY_IN_PROGRESS.add(user_id)
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return
                
            elif short_link_match and short_link_match.group(1).lower() not in ['wall', 'video', 'clip', 'club', 'public', 'id']:
                if user_id in _VERIFY_IN_PROGRESS:
                    send_msg(vk, peer_id, "⏳ Подождите, ваша предыдущая ссылка еще проверяется.")
                    return
                
                db_exec(f"INSERT OR REPLACE INTO verify_{chat_type} (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, text, 0, 0))
                send_msg(vk, peer_id, "⏳ Проверяю ваши условия...")
                _VERIFY_IN_PROGRESS.add(user_id)
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return
                
            else:
                if 'vk.com' in text or 'vk.ru' in text:
                    send_msg(vk, peer_id, "❌ Не удалось распознать ссылку. Пришлите ссылку на пост (wall), видео (video) или группу (club).")
                else:
                    send_msg(vk, peer_id, "❌ Пожалуйста, отправьте ссылку на ваш пост или группу для выполнения задания.")

    except Exception as e:
        print(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", flush=True)

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
    if VK_TOKEN == 'ТОКЕН_БОТА': return
    vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
    vk = vk_session.get_api()
    
    while True:
        try:
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
            print("=== БОТ ЗАПУЩЕН ===", flush=True)
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    process_message(vk, event)
                elif event.type == VkBotEventType.MESSAGE_EVENT:
                    handle_message_event(vk, event)
        except Exception as e:
            print(f"ОШИБКА: {e}. Ждем 5 сек...", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
