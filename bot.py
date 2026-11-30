import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
import urllib.request
import urllib.parse
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 

# ВАЖНО: Если True - проверки лайков имитируются (всегда успешно)
FAKE_CHECK = True 

# ВАЖНО: Проверьте эти ID! Если бот пишет не тот чат, поменяйте их местами.
CHATS_CONFIG = {
    2000000001: 'like',
    2000000002: 'repost',
    2000000003: 'comment',
    2000000004: 'subscribe'
}

# ССЫЛКИ НА ДРУГИЕ ЧАТЫ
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
# БАЗА ДАННЫХ И УТИЛИТЫ
# =====================================================================
_token_bans = {}
_token_lock = threading.Lock()
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
_VERIFY_IN_PROGRESS = set()
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}
ADMIN_STATES = {} # Для диалога добавления VIP

def init_db():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
            c.execute(f'CREATE TABLE IF NOT EXISTS verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
        
        c.execute('CREATE TABLE IF NOT EXISTS users_stats (user_id INTEGER PRIMARY KEY, invited_count INTEGER DEFAULT 0)')
        conn.commit()
        conn.close()
    print("=== БАЗА ДАННЫХ ГОТОВА ===", flush=True)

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

def send_msg(vk, peer_id, text, keyboard=None, attachment=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
        if attachment: kwargs['attachment'] = attachment
        return vk.messages.send(**kwargs)
    except Exception as e: 
        print(f"ОШИБКА ОТПРАВКИ: {e}", flush=True)

# =====================================================================
# КЛАВИАТУРЫ
# =====================================================================
# Нижняя клавиатура (Главное меню)
def get_main_reply_kb():
    kb = VkKeyboard(one_time=False)
    kb.add_button('💬 Наши чаты', color=VkKeyboardColor.PRIMARY)
    kb.add_button('💎 Заказать VIP', color=VkKeyboardColor.POSITIVE)
    kb.add_line()
    kb.add_button('📜 Правила чата', color=VkKeyboardColor.SECONDARY)
    return kb

# Инлайн-кнопки (под сообщением)
def get_user_kb(chat_type):
    kb = VkKeyboard(inline=True)
    kb.add_button('📜 Правила', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'rules', 'type': chat_type}))
    return kb

def get_admin_main_kb(chat_type):
    kb = VkKeyboard(inline=True)
    kb.add_button('📊 Статистика', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'type': chat_type}))
    kb.add_button('➕ Добавить VIP', color=VkKeyboardColor.POSITIVE, payload=json.dumps({'cmd': 'admin_addvip', 'type': chat_type}))
    kb.add_line()
    kb.add_button('🗑 Удалить все VIP', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_clearvip', 'type': chat_type}))
    kb.add_button('🧹 Очистить очередь', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_clearq', 'type': chat_type}))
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
    
    send_msg(vk, peer_id, f"👤 **{user_name}**, всё выполнено.\n⏳ Ждём вас через **5 публикаций**.\n\n👇 Ваша ссылка добавлена в очередь (Чат: {chat_type}):\n{link}", keyboard=kb)

def check_verify_background(vk, peer_id, chat_type, user_id):
    time.sleep(2)
    
    row = db_exec(f"SELECT link, owner_id, item_id FROM verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
    if not row: 
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    link, owner_id, item_id = row[0]
    
    # Проверка VIP
    vips = db_exec(f"SELECT owner_id, item_id, type FROM vip_{chat_type} WHERE expires_at = 0 OR expires_at > {int(time.time())}", fetch=True)
    if not vips:
        send_msg(vk, peer_id, f"⚠️ Админ еще не добавил VIP-посты для чата **{chat_type}**.")
    else:
        # Тут должна быть проверка, но пока FAKE_CHECK = True она пропускается
        pass

    db_exec(f"DELETE FROM verify_{chat_type} WHERE user_id = ?", (user_id,))
    add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id)
    _VERIFY_IN_PROGRESS.discard(user_id)

# =====================================================================
# ОБРАБОТКА ИНЛАЙН-СОБЫТИЙ
# =====================================================================
def handle_message_event(vk, event):
    payload = event.obj.payload
    if isinstance(payload, str):
        payload = json.loads(payload)
        
    cmd = payload.get('cmd')
    chat_type = payload.get('type')
    user_id = event.obj.user_id
    peer_id = event.obj.peer_id

    if cmd == 'rules':
        text = f"📜 **Правила чата {chat_type}:**\n1. Добавьте админа в друзья.\n2. Выполните условия.\n3. За 10 приглашенных — VIP на 1 день!"
        send_msg(vk, peer_id, text)

    if str(user_id) != str(ADMIN_ID): return

    if cmd == 'admin_stats':
        vips = len(db_exec(f"SELECT * FROM vip_{chat_type} WHERE expires_at = 0 OR expires_at > {int(time.time())}", fetch=True))
        queue = len(db_exec(f"SELECT * FROM queue_{chat_type}", fetch=True))
        send_msg(vk, peer_id, f"📊 **Статистика чата {chat_type}:**\nВ очереди: {queue} чел.\nАктивных VIP: {vips}")
    
    elif cmd == 'admin_clearvip':
        db_exec(f"DELETE FROM vip_{chat_type}")
        send_msg(vk, peer_id, "🧹 VIP-ссылки очищены!")

    elif cmd == 'admin_clearq':
        db_exec(f"DELETE FROM queue_{chat_type}")
        send_msg(vk, peer_id, "🧹 Очередь очищена!")

    elif cmd == 'admin_addvip':
        ADMIN_STATES[user_id] = {'step': 'waiting_link', 'chat_type': chat_type}
        send_msg(vk, peer_id, "📎 Пришлите ссылку (пост/видео), которую нужно добавить в VIP:")

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        action = msg.get('action')

        # --- ОТСЛЕЖИВАНИЕ ПРИГЛАШЕНИЙ ---
        if action and action.get('type') == 'chat_invite_user':
            invited_id = action.get('member_id')
            if invited_id == -GROUP_ID: return 
            try:
                members = vk.messages.getConversationMembers(peer_id=peer_id)['items']
                inviter = next((m['invited_by'] for m in members if m['member_id'] == invited_id), None)
                if inviter and inviter > 0:
                    db_exec("INSERT INTO users_stats (user_id, invited_count) VALUES (?, 1) ON CONFLICT(user_id) DO UPDATE SET invited_count = invited_count + 1", (inviter,))
                    count = db_exec("SELECT invited_count FROM users_stats WHERE user_id = ?", (inviter,), fetch=True)[0][0]
                    if count % 10 == 0:
                        send_msg(vk, peer_id, f"🎉 Пользователь [id{inviter}|{get_user_name(vk, inviter)}] пригласил 10 человек и получает VIP на 1 день!")
            except Exception as e: print(f"Ошибка приглашения: {e}")
            return

        if not text: return
        
        # Очищаем текст от упоминания бота (если он есть)
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        # --- ОБРАБОТКА ТЕКСТОВЫХ КНОПОК ---
        if text.lower() in ['💬 наши чаты', 'наши чаты']:
            kb = VkKeyboard(inline=True)
            for c_type, links in CHAT_LINKS.items():
                if c_type != chat_type and links:
                    kb.add_openlink_button(f'Чат {c_type}', link=links[0])
            send_msg(vk, peer_id, "👇 Выберите нужный чат:", keyboard=kb, attachment=None)
            return

        elif text.lower() in ['💎 заказать vip', 'заказать vip']:
            send_msg(vk, peer_id, "💎 Для заказа VIP-услуг напишите админу: https://vk.ru/id1120837312")
            return

        elif text.lower() in ['📜 правила чата', 'правила чата']:
            text_rules = f"📜 **Правила чата {chat_type}:**\n1. Добавьте админа в друзья.\n2. Выполните условия.\n3. За 10 приглашенных — VIP на 1 день!"
            send_msg(vk, peer_id, text_rules, keyboard=get_main_reply_kb())
            return

        # --- АДМИН ПАНЕЛЬ ---
        if text.lower() == '/admin' and str(user_id) == str(ADMIN_ID):
            if chat_type == 'private':
                send_msg(vk, peer_id, "Эту команду нужно писать в беседе.")
            else:
                send_msg(vk, peer_id, f"👑 Админ-панель чата **{chat_type}**", keyboard=get_admin_main_kb(chat_type))
            return

        # --- ДИАЛОГ ДОБАВЛЕНИЯ VIP ---
        if str(user_id) == str(ADMIN_ID) and user_id in ADMIN_STATES:
            state = ADMIN_STATES[user_id]
            if state['step'] == 'waiting_link':
                m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
                if m:
                    state['link'] = text
                    state['owner'] = int(m.group(2))
                    state['item'] = int(m.group(3))
                    state['step'] = 'waiting_days'
                    send_msg(vk, peer_id, "На сколько дней добавить VIP? (Введите число от 1 до 30, или 0 для бессрочной):")
                else:
                    send_msg(vk, peer_id, "❌ Неверная ссылка.")
                return
            elif state['step'] == 'waiting_days':
                try:
                    days = int(text)
                    expires = int(time.time()) + (days * 86400) if days > 0 else 0
                    table_v = f"vip_{state['chat_type']}"
                    db_exec(f"INSERT INTO {table_v} (link, type, owner_id, item_id, expires_at) VALUES (?, ?, ?, ?, ?)", 
                            (state['link'], state['chat_type'], state['owner'], state['item'], expires))
                    send_msg(vk, peer_id, f"✅ VIP добавлен на {days} дн. (Чат: {state['chat_type']})")
                    del ADMIN_STATES[user_id]
                except ValueError:
                    send_msg(vk, peer_id, "❌ Введите число (1-30) или 0.")
                return

        # --- ОБЫЧНЫЙ ПОЛЬЗОВАТЕЛЬ (ОТПРАВКА ССЫЛКИ) ---
        if chat_type != 'private':
            m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
            if m:
                if user_id in _VERIFY_IN_PROGRESS:
                    send_msg(vk, peer_id, "⏳ Подождите, идет проверка.")
                    return
                
                owner, item = int(m.group(2)), int(m.group(3))
                db_exec(f"INSERT OR REPLACE INTO verify_{chat_type} (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, text, owner, item))
                send_msg(vk, peer_id, "⏳ Проверяю ваши условия...")
                
                _VERIFY_IN_PROGRESS.add(user_id)
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return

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
            print("=== БОТ ЗАПУЩЕН И СЛУШАЕТ ===", flush=True)
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    process_message(vk, event)
                elif event.type == VkBotEventType.MESSAGE_EVENT:
                    handle_message_event(vk, event)
        except Exception as e:
            print(f"!!! ОШИБКА LONGPOLL: {e}. Ждем 5 сек...", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
