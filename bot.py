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

# БЕЛЫЙ СПИСОК (тестовые аккаунты)
WHITELIST_IDS = [
    1120837312,     # krasnii007
    200008025199    # id200008025199
]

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
    2000000006: 'like',
    2000000009: 'repost',
    2000000007: 'comment',
    2000000008: 'subscribe',
    2000000010: 'friend' 
}

# ССЫЛКИ НА ЧАТЫ (не забудь вставить ссылку для Друзей)
CHAT_LINKS = {
    'like': ['https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU='],
    'repost': ['https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7'],
    'comment': ['https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk'],
    'subscribe': ['https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb'],
    'friend': ['ССЫЛКА_НА_ЧАТ_ДРУЗЬЯ'] 
}

# ПУЛ ТОКЕНОВ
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
    except: return False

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
    except: return False

def check_subscribe(user_id, group_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.groups.isMember(group_id=abs(group_id), user_id=user_id)
        return res == 1
    except: return False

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
    except: return False

def check_friend(user_id, target_id):
    api = get_random_user_api()
    if not api: return False
    try:
        res = api.friends.areFriends(user_ids=target_id, user_id=user_id)
        return res[0].get('friend_status') == 3 
    except: return False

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
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link):
    table_q = f"queue_{chat_type}"
    user_count = db_exec(f"SELECT COUNT(*) FROM {table_q} WHERE user_id = ?", (user_id,), fetch=True)[0][0]
    
    if user_id in WHITELIST_IDS:
        if user_count >= 7:
            send_msg(vk, peer_id, "❌ Вы достигли лимита в 7 ссылок в очереди (тестовый режим).")
            return
    else:
        if user_count >= 1:
            send_msg(vk, peer_id, "❌ Вы уже находитесь в очереди. Дождитесь своей очереди.")
            return

    total_count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    if total_count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest: db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
        
    db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
    send_msg(vk, peer_id, f"✅ Ваша ссылка добавлена в очередь!\n📌 Чат: {CHAT_NAMES.get(chat_type)}\n\n👇 Ссылка:\n{link}\n\n💬 По всем вопросам: {ADMIN_LINK}", keyboard=get_user_kb(chat_type))

def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        # 30 секунд для белого списка, 90 для остальных
        if user_id in WHITELIST_IDS:
            time.sleep(30) 
        else:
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
            send_msg(vk, peer_id, f"❌ Проверка не пройдена!\nНе выполнено условие для:\n{failed_target}\nПопробуйте снова.")
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка у {user_id}: {e}")
        send_msg(vk, peer_id, "❌ Ошибка при проверке.")
        db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))

def build_stats_message(vk, chat_type, offset=0, show_vip=False):
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    kb = VkKeyboard(inline=True)
    limit = 5
    if not show_vip:
        total = db_exec(f"SELECT COUNT(*) FROM queue_{chat_type}", fetch=True)[0][0]
        items = db_exec(f"SELECT id, link FROM queue_{chat_type} ORDER BY id ASC LIMIT ? OFFSET ?", (limit, offset), fetch=True)
        text = f"📊 ОЧЕРЕДЬ ({chat_name})\nВсего в очереди: {total}\n\n"
        if not items: text += "Очередь пуста."
        else:
            for idx, (q_id, link) in enumerate(items, start=1):
                text += f"{offset + idx}. {link}\n\n"
                kb.add_button(f'❌ Удалить {offset + idx}', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_del_q', 'id': q_id}))
                if idx % 2 == 0: kb.add_line()
            if total > limit:
                kb.add_line()
                if offset > 0: kb.add_button('⬅️ Назад', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': max(0, offset - limit), 'vip': 0}))
                if offset + limit < total: kb.add_button('Вперед ➡️', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': offset + limit, 'vip': 0}))
        kb.add_line()
        kb.add_button('💎 VIP-очередь', color=VkKeyboardColor.POSITIVE, payload=json.dumps({'cmd': 'admin_stats', 'offset': 0, 'vip': 1}))
        kb.add_button('🔙 К админке', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'admin_back'}))
    else:
        total = db_exec(f"SELECT COUNT(*) FROM vip_{chat_type}", fetch=True)[0][0]
        items = db_exec(f"SELECT id, link, expires_at FROM vip_{chat_type} ORDER BY id ASC LIMIT ? OFFSET ?", (limit, offset), fetch=True)
        text = f"💎 VIP-ОЧЕРЕДЬ ({chat_name})\nВсего VIP-постов: {total}\n\n"
        if not items: text += "VIP-постов нет."
        else:
            for idx, (v_id, link, exp) in enumerate(items, start=1):
                exp_str = "навсегда" if exp == 0 else time.strftime("%d.%m.%Y %H:%M", time.localtime(exp))
                text += f"{offset + idx}. {link}\n⏳ До: {exp_str}\n\n"
                kb.add_button(f'❌ Удалить {offset + idx}', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_del_v', 'id': v_id}))
                if idx % 2 == 0: kb.add_line()
            if total > limit:
                kb.add_line()
                if offset > 0: kb.add_button('⬅️ Назад', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': max(0, offset - limit), 'vip': 1}))
                if offset + limit < total: kb.add_button('Вперед ➡️', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': offset + limit, 'vip': 1}))
        kb.add_line()
        kb.add_button('📋 Обычная очередь', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': 0, 'vip': 0}))
        kb.add_button('🔙 К админке', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'admin_back'}))
    return text, kb

def handle_message_event(vk, event):
    payload = event.obj.payload
    if isinstance(payload, str): payload = json.loads(payload)
    cmd = payload.get('cmd')
    try: vk.messages.sendMessageEventAnswer(event_id=event.obj.event_id, user_id=event.obj.user_id, peer_id=event.obj.peer_id)
    except: pass
    peer_id = event.obj.peer_id
    chat_type = CHATS_CONFIG.get(peer_id, 'private')
    chat_name = CHAT_NAMES.get(chat_type, 'Личные сообщения')

    if cmd == 'rules':
        send_rules(vk, peer_id, payload.get('type'))
    elif cmd in ['admin_back', 'admin_panel']:
        help_text = f"👑 АДМИН-ПАНЕЛЬ (чат: {chat_name})\n\n/addvip ССЫЛКА [дней] — добавить VIP\n/clearvip — удалить все VIP"
        send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())
    elif cmd in ['admin_stats', 'stats']:
        text, kb = build_stats_message(vk, chat_type, payload.get('offset', 0), bool(payload.get('vip', 0)))
        send_msg(vk, peer_id, text, keyboard=kb)
    elif cmd == 'admin_del_q':
        q_id = payload.get('id')
        row = db_exec(f"SELECT link FROM queue_{chat_type} WHERE id = ?", (q_id,), fetch=True)
        deleted_link = row[0][0] if row else "Неизвестно"
        db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (q_id,))
        send_msg(vk, peer_id, f"✅ Ссылка удалена из очереди:\n{deleted_link}")
        text, kb = build_stats_message(vk, chat_type, 0, False)
        send_msg(vk, peer_id, text, keyboard=kb)
    elif cmd == 'admin_del_v':
        v_id = payload.get('id')
        row = db_exec(f"SELECT link FROM vip_{chat_type} WHERE id = ?", (v_id,), fetch=True)
        deleted_link = row[0][0] if row else "Неизвестно"
        db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (v_id,))
        send_msg(vk, peer_id, f"✅ VIP-пост удален:\n{deleted_link}")
        text, kb = build_stats_message(vk, chat_type, 0, True)
        send_msg(vk, peer_id, text, keyboard=kb)
    elif cmd in ['admin_add_help', 'addvip_help']:
        send_msg(vk, peer_id, "➕ Чтобы добавить VIP, напишите в чат команду:\n/addvip ССЫЛКА [дней]\n(0 дней = навсегда)")
    elif cmd in ['admin_del_help', 'delvip_help']:
        send_msg(vk, peer_id, "🗑️ Чтобы удалить VIP, нажмите на кнопку Статистика и выберите VIP-очередь.")
    elif cmd in ['admin_clear', 'clearvip']:
        db_exec(f"DELETE FROM vip_{chat_type}")
        send_msg(vk, peer_id, f"🧹 Все VIP чата {chat_name} успешно удалены.")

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
        
        if not text: return
        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        if str(user_id) == str(ADMIN_ID):
            if 'статистика' in text.lower():
                text_out, kb = build_stats_message(vk, chat_type, 0, False)
                send_msg(vk, peer_id, text_out, keyboard=kb)
                return
            if 'vip-очередь' in text.lower():
                text_out, kb = build_stats_message(vk, chat_type, 0, True)
                send_msg(vk, peer_id, text_out, keyboard=kb)
                return
            if 'обычная очередь' in text.lower():
                text_out, kb = build_stats_message(vk, chat_type, 0, False)
                send_msg(vk, peer_id, text_out, keyboard=kb)
                return
            if 'к админке' in text.lower() or 'админ-панель' in text.lower():
                help_text = f"👑 АДМИН-ПАНЕЛЬ (чат: {CHAT_NAMES.get(chat_type)})\n\n/addvip ССЫЛКА [дней] — добавить VIP\n/clearvip — удалить все VIP"
                send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())
                return
            if text.lower() == '/admin':
                help_text = f"👑 АДМИН-ПАНЕЛЬ (чат: {CHAT_NAMES.get(chat_type)})\n\n/addvip ССЫЛКА [дней] — добавить VIP\n/clearvip — удалить все VIP"
                send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())
                return
            if text.lower().startswith('/addvip '):
                parts = text.split()
                if len(parts) >= 2:
                    link = parts[1]
                    days = int(parts[2]) if len(parts) > 2 else 0
                    m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', link)
                    if m:
                        expires = int(time.time()) + (days * 86400) if days > 0 else 0
                        db_exec(f"INSERT INTO vip_{chat_type} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
                        send_msg(vk, peer_id, f"✅ VIP добавлен в {CHAT_NAMES.get(chat_type)} на {days} дн.\nСсылка: {link}")
                    else:
                        send_msg(vk, peer_id, "❌ Неверный формат ссылки. Используйте wall, club, public или id.")
                return
            if text.lower() == '/clearvip':
                db_exec(f"DELETE FROM vip_{chat_type}")
                send_msg(vk, peer_id, f"🧹 Все VIP чата {CHAT_NAMES.get(chat_type)} удалены.")
                return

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

        is_link = bool(re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', text)) or bool(re.search(r'vk\.(?:com|ru)/[a-zA-Z0-9_]+', text))
        
        if not is_link and str(user_id) != str(ADMIN_ID) and user_id != -GROUP_ID:
            send_msg(vk, peer_id, f"⚠️ {get_user_name(vk, user_id)}, здесь можно отправлять только ссылки!")
            return

        if chat_type != 'private':
            m = re.search(r'(wall|video|clip|club|public|id)(-?\d+)_?(\d*)', text)
            short_link_match = re.search(r'vk\.(?:com|ru)/([a-zA-Z0-9_]+)', text)
            
            if m or (short_link_match and short_link_match.group(1).lower() not in ['wall', 'video', 'clip', 'club', 'public', 'id']):
                if chat_type == 'subscribe' and m and m.group(1) not in ['club', 'public']:
                    send_msg(vk, peer_id, "❌ Для чата Подписки пришлите ссылку на группу (club...).")
                    return
                if chat_type == 'friend' and m and m.group(1) not in ['id', 'wall']:
                    send_msg(vk, peer_id, "❌ Для чата Друзья пришлите ссылку на профиль.")
                    return

                db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, text, int(time.time())))
                
                if user_id in WHITELIST_IDS:
                    send_msg(vk, peer_id, "⏳ Принято! Вы в белом списке, проверяю (30 сек)...")
                else:
                    send_msg(vk, peer_id, "⏳ Принято! Проверяю через 1.5 минуты...")
                    
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return
            else:
                send_msg(vk, peer_id, "❌ Не удалось распознать ссылку. Пришлите ссылку на пост (wall), видео (video), группу (club) или профиль (id).")

    except Exception as e:
        logger.critical(f"КРИТИЧЕСКАЯ ОШИБКА: {e}", exc_info=True)

# =====================================================================
# ЗАПУСК
# =====================================================================
def main():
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
                elif event.type == VkBotEventType.MESSAGE_EVENT:
                    handle_message_event(vk, event)
        except Exception as e:
            logger.error(f"ОШИБКА LONGPOLL: {e}. Ждем 5 сек...")
            time.sleep(5)

if __name__ == '__main__':
    main()
