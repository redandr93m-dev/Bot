import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
import logging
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
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 
ADMIN_LINK = "https://vk.com/id1120837312"

FAKE_CHECK = False 

CHAT_NAMES = {
    'like': 'Лайки 15/5 |Хаген',
    'repost': 'Репосты 15/5| Хаген',
    'comment': 'Комментарии 15/5| Хаген',
    'subscribe': 'Подписки 15/5| Хаген',
    'friend': 'Друзья 15/5| Хаген'
}

# ID ЧАТОВ
CHATS_CONFIG = {
    2000000006: 'like',      # Лайки
    2000000009: 'repost',    # Репосты
    2000000007: 'comment',   # Комментарии
    2000000008: 'subscribe', # Подписки
    2000000010: 'friend'     # Друзья (примерный ID, нужно будет поменять!)
}

CHAT_LINKS = {
    'like': ['https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU='],
    'repost': ['https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7'],
    'comment': ['https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk'],
    'subscribe': ['https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb'],
    'friend': ['ССЫЛКА_НА_ЧАТ_ДРУЗЬЯ'] # Не забудьте поменять!
}

USER_TOKENS = []
env_token_1 = os.environ.get('USER_TOKEN_1')
env_token_2 = os.environ.get('USER_TOKEN_2')
if env_token_1: USER_TOKENS.append(env_token_1)
if env_token_2: USER_TOKENS.append(env_token_2)

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}

def init_db():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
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
        logger.error(f"ОШИБКА ОТПРАВКИ (peer_id: {peer_id}): {e}")

# =====================================================================
# ФУНКЦИИ ПРОВЕРКИ (ЧЕРЕЗ USER TOKEN)
# =====================================================================
def get_random_user_api():
    if not USER_TOKENS: return None
    token = random.choice(USER_TOKENS)
    try: return vk_api.VkApi(token=token).get_api()
    except: return None

def check_like(user_id, owner_id, item_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.likes.isLiked(type='post', owner_id=owner_id, item_id=item_id, user_id=user_id)
        return res.get('liked', 0) == 1
    except Exception as e:
        logger.error(f"[CHECK_LIKE] Ошибка: {e}")
        return False

def check_repost(user_id, owner_id, item_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.wall.get(owner_id=user_id, count=20, filter='reposts')
        for item in res.get('items', []):
            if 'copy_history' in item:
                for copy in item['copy_history']:
                    if copy['owner_id'] == owner_id and copy['id'] == item_id:
                        return True
        return False
    except Exception as e:
        logger.error(f"[CHECK_REPOST] Ошибка: {e}")
        return False

def check_subscribe(user_id, group_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.groups.isMember(group_id=abs(group_id), user_id=user_id)
        return res == 1
    except Exception as e:
        logger.error(f"[CHECK_SUB] Ошибка: {e}")
        return False

def check_comment(user_id, owner_id, item_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.wall.getComments(owner_id=owner_id, post_id=item_id, count=100, need_likes=0)
        for comment in res.get('items', []):
            if comment['from_id'] == user_id:
                text = re.sub(r'\[.*?\]', '', comment['text'])
                text = re.sub(r'[^\w\s]', '', text)
                words = text.split()
                if len(words) >= 4: return True
        return False
    except Exception as e:
        logger.error(f"[CHECK_COMMENT] Ошибка: {e}")
        return False

def check_friend(user_id, target_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.friends.areFriends(user_ids=target_id, user_id=user_id)
        return res[0].get('friend_status') == 3 # 3 - это "друг"
    except Exception as e:
        logger.error(f"[CHECK_FRIEND] Ошибка: {e}")
        return False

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

def get_admin_kb():
    kb = VkKeyboard(inline=True)
    kb.add_button('📊 Статистика', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats'}))
    kb.add_button('➕ Добавить VIP', color=VkKeyboardColor.POSITIVE, payload=json.dumps({'cmd': 'admin_add_help'}))
    kb.add_line()
    kb.add_button('🗑️ Удалить VIP', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_del_help'}))
    kb.add_button('🧹 Очистить все', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'admin_clear'}))
    return kb

def get_user_kb(chat_type):
    kb = VkKeyboard(inline=True)
    kb.add_button('📜 Правила', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'rules', 'type': chat_type}))
    return kb

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ И ПРОВЕРКИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    table_q = f"queue_{chat_type}"
    if db_exec(f"SELECT id FROM {table_q} WHERE user_id = ?", (user_id,), fetch=True):
        send_msg(vk, peer_id, "❌ Вы уже находитесь в очереди.")
        return
    count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    if count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
    db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
    
    text = (
        f"✅ Ваша ссылка добавлена в очередь!\n"
        f"📌 Чат: {CHAT_NAMES.get(chat_type)}\n\n"
        f"👇 Ссылка:\n{link}\n\n"
        f"💬 По всем вопросам: {ADMIN_LINK}"
    )
    send_msg(vk, peer_id, text, keyboard=get_user_kb(chat_type))

def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        time.sleep(90)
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
            m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', target_link)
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
            send_msg(vk, peer_id, f"❌ Проверка не пройдена!\nНе выполнено условие для:\n{failed_target}\nПопробуйте снова.")
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка у {user_id}: {e}")
        send_msg(vk, peer_id, "❌ Ошибка при проверке.")
        db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))

# ... (функция build_stats_message и handle_message_event остаются без изменений, как в прошлом коде) ...
# Я упущу их здесь для краткости, но в полном коде они есть. (Вставь их из предыдущего сообщения)

def get_rules_text(chat_type):
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    return (
        f"📜 ПРАВИЛА ЧАТА «{chat_name}»\n\n"
        f"👋 Здесь мы друг другу ставим лайки на посты.\n"
        f"Участие в ленте чата — Бесплатное ✌️\n\n"
        f"🤝 Взамен мы просим поставить лайки на обязательные VIP-посты.\n\n"
        f"📌 ПРАВИЛА:\n"
        f"• Работаем 15 через 5 + отработка VIP.\n"
        f"• В чате работает бот и контролирует все процессы.\n\n"
        f"💎 По услуге VIP писать в личку админу:\n"
        f"{ADMIN_LINK}"
    )

def send_rules(vk, peer_id, chat_type, with_keyboard=True):
    text = get_rules_text(chat_type)
    kb = get_main_reply_kb() if with_keyboard else None
    send_msg(vk, peer_id, text, keyboard=kb)

# =====================================================================
# ОСНОВНОЙ ОБРАБОТЧИК
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()
        
        if str(user_id) != str(ADMIN_ID) and user_id != -GROUP_ID:
            is_link = bool(re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', text)) or \
                      bool(re.search(r'vk\.(?:com|ru)/[a-zA-Z0-9_]+', text))
            is_button = any(kw in text.lower() for kw in ['наши чаты', 'правила', 'заказать vip'])
            is_admin_button = any(kw in text.lower() for kw in ['статистика', 'vip-очередь', 'к админке', 'добавить vip', 'удалить vip', 'очистить все'])
            
            if not is_link and not is_button and not is_admin_button:
                send_msg(vk, peer_id, f"⚠️ {get_user_name(vk, user_id)}, здесь можно отправлять только ссылки!")
                return

        if not text: return
        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        # АДМИН-КОМАНДЫ (сокращенно)
        if str(user_id) == str(ADMIN_ID):
            if text.lower() == '/admin':
                help_text = f"👑 АДМИН-ПАНЕЛЬ\n/addvip ССЫЛКА [дней]\n/clearvip"
                send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())
                return
            if text.lower().startswith('/addvip '):
                parts = text.split()
                if len(parts) >= 2:
                    link = parts[1]
                    days = int(parts[2]) if len(parts) > 2 else 0
                    m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', link)
                    if m:
                        expires = int(time.time()) + (days * 86400) if days > 0 else 0
                        db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
                        send_msg(vk, peer_id, f"✅ VIP добавлен в {CHAT_NAMES.get(chat_type)} на {days} дн.\nСсылка: {link}")
                    else:
                        send_msg(vk, peer_id, "❌ Неверный формат ссылки.")
                return
            if text.lower() == '/clearvip':
                db_exec(f"DELETE FROM vip_{chat_type}")
                send_msg(vk, peer_id, f"🧹 Все VIP чата {CHAT_NAMES.get(chat_type)} удалены.")
                return

        # КОМАНДЫ ПОЛЬЗОВАТЕЛЕЙ
        clean_text = text.replace('💬', '').replace('💎', '').replace('📜', '').strip().lower()
        if 'наши чаты' in clean_text:
            kb = VkKeyboard(inline=True)
            for c_type, links in CHAT_LINKS.items():
                if c_type != chat_type and links and links[0] != 'ССЫЛКА_НА_ЧАТ_ДРУЗЬЯ':
                    kb.add_openlink_button(f'Чат {CHAT_NAMES.get(c_type, c_type)}', link=links[0])
            send_msg(vk, peer_id, "👇 Выберите нужный чат:", keyboard=kb)
            return
        elif 'заказать vip' in clean_text:
            send_msg(vk, peer_id, f"💎 Для заказа VIP-услуг напишите админу:\n{ADMIN_LINK}")
            return
        elif 'правила' in clean_text or '/start' in clean_text:
            send_rules(vk, peer_id, chat_type)
            return

        # ОТПРАВКА ССЫЛКИ
        if chat_type != 'private':
            if db_exec(f"SELECT id FROM queue_{chat_type} WHERE user_id = ?", (user_id,), fetch=True):
                send_msg(vk, peer_id, "❌ Вы уже в очереди!")
                return

            m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', text)
            short_link_match = re.search(r'vk\.(?:com|ru)/([a-zA-Z0-9_]+)', text)
            
            if m or (short_link_match and short_link_match.group(1).lower() not in ['wall', 'video', 'clip', 'club', 'public', 'id']):
                if chat_type == 'subscribe' and m and m.group(1) not in ['club', 'public']:
                    send_msg(vk, peer_id, "❌ Для чата Подписки пришлите ссылку на группу (club...).")
                    return
                if chat_type == 'friend' and m and m.group(1) in ['wall', 'video']:
                    send_msg(vk, peer_id, "❌ Для чата Друзья пришлите ссылку на профиль (vk.com/id...).")
                    return

                db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, text, int(time.time())))
                send_msg(vk, peer_id, "⏳ Принято! Проверяю через 1.5 минуты...")
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return
            else:
                send_msg(vk, peer_id, "❌ Не удалось распознать ссылку. Пришлите ссылку на пост (wall), видео (video) или группу (club).")

    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# ... (Код функции main() остается без изменений) ...

if __name__ == '__main__':
    main()
