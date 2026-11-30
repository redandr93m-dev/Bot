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

FAKE_CHECK = False # ВКЛЮЧЕНА РЕАЛЬНАЯ ПРОВЕРКА!

CHAT_NAMES = {
    'like': 'Лайки 15/5 |Хаген',
    'repost': 'Репосты 15/5| Хаген',
    'comment': 'Комментарии 15/5| Хаген',
    'subscribe': 'Подписки 15/5| Хаген'
}

CHATS_CONFIG = {
    2000000006: 'like',      # Лайки
    2000000009: 'repost',    # Репосты
    2000000007: 'comment',   # Комментарии
    2000000008: 'subscribe'  # Подписки
}

# НОВЫЕ ССЫЛКИ
CHAT_LINKS = {
    'like': ['https://vk.me/join/rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU='],
    'repost': ['https://vk.me/join/AZQ1dxJeLipXrs/3Re7J7/L7'],
    'comment': ['https://vk.me/join/AZQ1d3yOSCqp2juksaTVTsRk'],
    'subscribe': ['https://vk.me/join/AZQ1d3ZmCyrkdBtTwskaYHAb']
}

# СБОР ТОКЕНОВ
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
    if not USER_TOKENS:
        return None
    token = random.choice(USER_TOKENS)
    try:
        return vk_api.VkApi(token=token).get_api()
    except:
        return None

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
        # Ищем репост на стене пользователя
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
        # Берем последние 100 комментариев
        res = api.wall.getComments(owner_id=owner_id, post_id=item_id, count=100, need_likes=0)
        for comment in res.get('items', []):
            if comment['from_id'] == user_id:
                # Очищаем от смайликов (удаляем [id|...] и просто смайлики)
                text = re.sub(r'\[.*?\]', '', comment['text'])
                text = re.sub(r'[^\w\s]', '', text) # убираем пунктуацию
                words = text.split()
                if len(words) >= 4:
                    return True
        return False
    except Exception as e:
        logger.error(f"[CHECK_COMMENT] Ошибка: {e}")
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
        send_msg(vk, peer_id, "❌ Вы уже находитесь в очереди. Дождитесь своей очереди.")
        return

    count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    
    if count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest: 
            db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
            logger.info(f"[ОЧЕРЕДЬ] Удалена самая старая ссылка из {chat_type}")
            
    db_exec(f"INSERT INTO {table_q} (user_id, link, type) VALUES (?, ?, ?)", (user_id, link, chat_type))
    
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    
    text = (
        f"✅ Ваша ссылка успешно добавлена в очередь!\n"
        f"📌 Чат: {chat_name}\n\n"
        f"👇 Ссылка:\n{link}\n\n"
        f"💎 Хотите получать больше просмотров? Закажите VIP!\n"
        f"💬 По всем вопросам: {ADMIN_LINK}"
    )
    send_msg(vk, peer_id, text, keyboard=get_user_kb(chat_type))
    logger.info(f"[ОЧЕРЕДЬ] Пользователь {user_id} добавлен в {chat_type}")

def check_verify_background(vk, peer_id, chat_type, user_id):
    try:
        time.sleep(90) # Ждем 1.5 минуты
        
        # Получаем ссылку пользователя
        link_row = db_exec(f"SELECT link FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,), fetch=True)
        if not link_row: return
        user_link = link_row[0][0]
        
        # Получаем список всех ссылок из очереди для проверки
        queue_items = db_exec(f"SELECT link FROM queue_{chat_type}", fetch=True)
        
        if not queue_items:
            # Если очередь пуста, просто добавляем
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
            return

        all_passed = True
        failed_target = ""

        for (target_link,) in queue_items:
            # Парсим ссылку цели
            m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', target_link)
            if not m: continue
            
            o_type = m.group(1)
            owner = int(m.group(2))
            item = int(m.group(3)) if m.group(3) else 0
            
            # В зависимости от типа чата проверяем
            passed = False
            if chat_type == 'like':
                if o_type == 'wall': passed = check_like(user_id, owner, item)
            elif chat_type == 'repost':
                if o_type == 'wall': passed = check_repost(user_id, owner, item)
            elif chat_type == 'comment':
                if o_type == 'wall': passed = check_comment(user_id, owner, item)
            elif chat_type == 'subscribe':
                if owner < 0: passed = check_subscribe(user_id, owner)
                else: passed = True # Если ссылка на пост юзера, пропускаем
            
            if not passed:
                all_passed = False
                failed_target = target_link
                break
            
            time.sleep(1) # Пауза между запросами к API

        if all_passed:
            add_to_queue(vk, peer_id, chat_type, user_id, user_link)
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))
        else:
            send_msg(vk, peer_id, f"❌ Проверка не пройдена!\nВы не выполнили условие для ссылки:\n{failed_target}\n\nУбедитесь, что вы выполнили все задания из очереди и попробуйте снова.")
            db_exec(f"DELETE FROM pending_verify_{chat_type} WHERE user_id = ?", (user_id,))

    except Exception as e:
        logger.error(f"[ПРОВЕРКА] Ошибка у {user_id}: {e}")
        send_msg(vk, peer_id, "❌ Произошла ошибка при проверке. Попробуйте еще раз.")

def build_stats_message(vk, chat_type, offset=0, show_vip=False):
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    kb = VkKeyboard(inline=True)
    limit = 5
    
    if not show_vip:
        total = db_exec(f"SELECT COUNT(*) FROM queue_{chat_type}", fetch=True)[0][0]
        items = db_exec(f"SELECT id, link FROM queue_{chat_type} ORDER BY id ASC LIMIT ? OFFSET ?", (limit, offset), fetch=True)
        
        text = f"📊 ОЧЕРЕДЬ ({chat_name})\nВсего в очереди: {total}\n\n"
        
        if not items:
            text += "Очередь пуста."
        else:
            for idx, (q_id, link) in enumerate(items, start=1):
                text += f"{offset + idx}. {link}\n\n"
                kb.add_button(f'❌ Удалить {offset + idx}', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_del_q', 'id': q_id}))
                if idx % 2 == 0: kb.add_line()
                
            if total > limit:
                kb.add_line()
                if offset > 0:
                    kb.add_button('⬅️ Назад', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': max(0, offset - limit), 'vip': 0}))
                if offset + limit < total:
                    kb.add_button('Вперед ➡️', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': offset + limit, 'vip': 0}))
        
        kb.add_line()
        kb.add_button('💎 VIP-очередь', color=VkKeyboardColor.POSITIVE, payload=json.dumps({'cmd': 'admin_stats', 'offset': 0, 'vip': 1}))
        kb.add_button('🔙 К админке', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'admin_back'}))
        
    else:
        total = db_exec(f"SELECT COUNT(*) FROM vip_{chat_type}", fetch=True)[0][0]
        items = db_exec(f"SELECT id, link, expires_at FROM vip_{chat_type} ORDER BY id ASC LIMIT ? OFFSET ?", (limit, offset), fetch=True)
        
        text = f"💎 VIP-ОЧЕРЕДЬ ({chat_name})\nВсего VIP-постов: {total}\n\n"
        
        if not items:
            text += "VIP-постов нет."
        else:
            for idx, (v_id, link, exp) in enumerate(items, start=1):
                if exp == 0:
                    exp_str = "навсегда"
                else:
                    exp_str = time.strftime("%d.%m.%Y %H:%M", time.localtime(exp))
                
                text += f"{offset + idx}. {link}\n⏳ До: {exp_str}\n\n"
                kb.add_button(f'❌ Удалить {offset + idx}', color=VkKeyboardColor.NEGATIVE, payload=json.dumps({'cmd': 'admin_del_v', 'id': v_id}))
                if idx % 2 == 0: kb.add_line()
                
            if total > limit:
                kb.add_line()
                if offset > 0:
                    kb.add_button('⬅️ Назад', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': max(0, offset - limit), 'vip': 1}))
                if offset + limit < total:
                    kb.add_button('Вперед ➡️', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': offset + limit, 'vip': 1}))
                    
        kb.add_line()
        kb.add_button('📋 Обычная очередь', color=VkKeyboardColor.PRIMARY, payload=json.dumps({'cmd': 'admin_stats', 'offset': 0, 'vip': 0}))
        kb.add_button('🔙 К админке', color=VkKeyboardColor.SECONDARY, payload=json.dumps({'cmd': 'admin_back'}))

    return text, kb

def handle_message_event(vk, event):
    payload = event.obj.payload
    if isinstance(payload, str):
        payload = json.loads(payload)
    
    cmd = payload.get('cmd')
    logger.info(f"[PAYLOAD] Событие от {event.obj.user_id}. Команда: {cmd}, Данные: {payload}")

    try:
        vk.messages.sendMessageEventAnswer(
            event_id=event.obj.event_id,
            user_id=event.obj.user_id,
            peer_id=event.obj.peer_id
        )
    except Exception as e:
        logger.error(f"Ошибка sendMessageEventAnswer: {e}")

    peer_id = event.obj.peer_id
    chat_type = CHATS_CONFIG.get(peer_id, 'private')
    chat_name = CHAT_NAMES.get(chat_type, 'Личные сообщения')

    if cmd == 'rules':
        c_type = payload.get('type')
        send_rules(vk, peer_id, c_type)
        
    elif cmd in ['admin_back', 'admin_panel']:
        help_text = (
            f"👑 АДМИН-ПАНЕЛЬ (чат: {chat_name})\n\n"
            "Выберите действие на клавиатуре ниже или используйте команды:\n"
            "/addvip ССЫЛКА [дней] — добавить VIP\n"
            "/clearvip — удалить все VIP"
        )
        send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())

    elif cmd in ['admin_stats', 'stats']:
        offset = payload.get('offset', 0)
        show_vip = payload.get('vip', 0)
        text, kb = build_stats_message(vk, chat_type, offset, bool(show_vip))
        send_msg(vk, peer_id, text, keyboard=kb)

    elif cmd == 'admin_del_q':
        q_id = payload.get('id')
        row = db_exec(f"SELECT link FROM queue_{chat_type} WHERE id = ?", (q_id,), fetch=True)
        deleted_link = row[0][0] if row else "Неизвестно"
        db_exec(f"DELETE FROM queue_{chat_type} WHERE id = ?", (q_id,))
        logger.info(f"[УДАЛЕНИЕ] Удалена запись {q_id} из очереди {chat_type}")
        send_msg(vk, peer_id, f"✅ Ссылка удалена из очереди:\n{deleted_link}")
        text, kb = build_stats_message(vk, chat_type, 0, False)
        send_msg(vk, peer_id, text, keyboard=kb)

    elif cmd == 'admin_del_v':
        v_id = payload.get('id')
        row = db_exec(f"SELECT link FROM vip_{chat_type} WHERE id = ?", (v_id,), fetch=True)
        deleted_link = row[0][0] if row else "Неизвестно"
        db_exec(f"DELETE FROM vip_{chat_type} WHERE id = ?", (v_id,))
        logger.info(f"[УДАЛЕНИЕ] Удален VIP {v_id} из {chat_type}")
        send_msg(vk, peer_id, f"✅ VIP-пост удален:\n{deleted_link}")
        text, kb = build_stats_message(vk, chat_type, 0, True)
        send_msg(vk, peer_id, text, keyboard=kb)

    elif cmd in ['admin_add_help', 'addvip_help']:
        text = "➕ Чтобы добавить VIP, напишите в чат команду:\n/addvip ССЫЛКА [дней]\n\nПример:\n/addvip https://vk.com/wall-123_456 7\n(0 дней = навсегда)"
        send_msg(vk, peer_id, text)
        
    elif cmd in ['admin_del_help', 'delvip_help']:
        text = "🗑️ Чтобы удалить VIP, нажмите на кнопку Статистика и выберите VIP-очередь, там будут кнопки удаления."
        send_msg(vk, peer_id, text)
        
    elif cmd in ['admin_clear', 'clearvip']:
        db_exec(f"DELETE FROM vip_{chat_type}")
        logger.info(f"[ОЧИСТКА] Все VIP удалены в {chat_type}")
        send_msg(vk, peer_id, f"🧹 Все VIP чата {chat_name} успешно удалены.")

def get_rules_text(chat_type):
    chat_name = CHAT_NAMES.get(chat_type, chat_type)
    return (
        f"📜 ПРАВИЛА ЧАТА «{chat_name}»\n\n"
        f"👋 Здесь мы друг другу ставим лайки на посты.\n"
        f"Участие в ленте чата — Бесплатное ✌️\n\n"
        f"🤝 Взамен мы просим поставить лайки на обязательные VIP-посты.\n\n"
        f"📈 От количества лайков на Ваших постах зависит охват поста и показы его в 'Умной' ленте новостей, и как следствие — популярность и активность под постом.\n\n"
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
        
        # ОЧИСТКА ОТ УПОМИНАНИЙ (для всех!)
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()
        
        # МЯГКАЯ МОДЕРАЦИЯ
        if str(user_id) != str(ADMIN_ID) and user_id != -GROUP_ID:
            is_link = bool(re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', text)) or \
                      bool(re.search(r'vk\.(?:com|ru)/[a-zA-Z0-9_]+', text))
            
            is_button = any(kw in text.lower() for kw in ['наши чаты', 'правила', 'заказать vip'])
            is_admin_button = any(kw in text.lower() for kw in ['статистика', 'vip-очередь', 'к админке', 'добавить vip', 'удалить vip', 'очистить все'])
            
            if not is_link and not is_button and not is_admin_button:
                send_msg(vk, peer_id, f"⚠️ {get_user_name(vk, user_id)}, здесь можно отправлять только ссылки!")
                logger.info(f"[МОДЕРАЦИЯ] Предупреждение выдано {user_id} за текст: {text}")
                return

        if not text: return
        
        chat_type = CHATS_CONFIG.get(peer_id, 'private')
        logger.info(f"[СООБЩЕНИЕ] От {user_id} в {chat_type}: '{text}'")

        # =========================================================
        # АДМИН-КОМАНДЫ
        # =========================================================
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
                help_text = (
                    f"👑 АДМИН-ПАНЕЛЬ (чат: {CHAT_NAMES.get(chat_type)})\n\n"
                    "Выберите действие на клавиатуре ниже или используйте команды:\n"
                    "/addvip ССЫЛКА [дней] — добавить VIP\n"
                    "/clearvip — удалить все VIP"
                )
                send_msg(vk, peer_id, help_text, keyboard=get_admin_kb())
                return
                
            if 'добавить vip' in text.lower():
                text_out = "➕ Чтобы добавить VIP, напишите в чат команду:\n/addvip ССЫЛКА [дней]\n\nПример:\n/addvip https://vk.com/wall-123_456 7\n(0 дней = навсегда)"
                send_msg(vk, peer_id, text_out)
                return

            if 'удалить vip' in text.lower():
                text_out = "🗑️ Чтобы удалить VIP, нажмите на кнопку Статистика и выберите VIP-очередь, там будут кнопки удаления."
                send_msg(vk, peer_id, text_out)
                return

            if 'очистить все' in text.lower():
                db_exec(f"DELETE FROM vip_{chat_type}")
                logger.info(f"[ОЧИСТКА] Все VIP удалены в {chat_type}")
                send_msg(vk, peer_id, f"🧹 Все VIP чата {CHAT_NAMES.get(chat_type)} успешно удалены.")
                return

            if text.lower() == '/admin':
                help_text = (
                    f"👑 АДМИН-ПАНЕЛЬ (чат: {CHAT_NAMES.get(chat_type)})\n\n"
                    "Выберите действие на клавиатуре ниже или используйте команды:\n"
                    "/addvip ССЫЛКА [дней] — добавить VIP\n"
                    "/clearvip — удалить все VIP"
                )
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
                        table_v = f"vip_{chat_type}"
                        db_exec(f"INSERT INTO {table_v} (link, type, expires_at) VALUES (?, ?, ?)", (link, chat_type, expires))
                        logger.info(f"[АДМИН] Добавлен VIP {link} в {chat_type} на {days} дн.")
                        send_msg(vk, peer_id, f"✅ VIP успешно добавлен в чат {CHAT_NAMES.get(chat_type)} на {days} дн. (0 = навсегда)\nСсылка: {link}", keyboard=get_main_reply_kb())
                    else:
                        send_msg(vk, peer_id, "❌ Неверный формат ссылки. Пример: /addvip https://vk.com/wall-123_456 0", keyboard=get_main_reply_kb())
                else:
                    send_msg(vk, peer_id, "❌ Формат: /addvip https://vk.com/wall-123_456 0", keyboard=get_main_reply_kb())
                return
            
            if text.lower() == '/clearvip':
                db_exec(f"DELETE FROM vip_{chat_type}")
                logger.info(f"[АДМИН] Очищены все VIP в {chat_type}")
                send_msg(vk, peer_id, f"🧹 Все VIP чата {CHAT_NAMES.get(chat_type)} удалены.", keyboard=get_main_reply_kb())
                return

        # =========================================================
        # КОМАНДЫ ПОЛЬЗОВАТЕЛЕЙ
        # =========================================================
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
            send_rules(vk, peer_id, chat_type)
            return

        # --- ОТПРАВКА ССЫЛКИ ПОЛЬЗОВАТЕЛЕМ ---
        if chat_type != 'private':
            if db_exec(f"SELECT id FROM queue_{chat_type} WHERE user_id = ?", (user_id,), fetch=True):
                send_msg(vk, peer_id, "❌ Вы уже находитесь в очереди!")
                return

            m = re.search(r'(wall|video|clip|club|public)(-?\d+)_?(\d*)', text)
            short_link_match = re.search(r'vk\.(?:com|ru)/([a-zA-Z0-9_]+)', text)
            
            if m or (short_link_match and short_link_match.group(1).lower() not in ['wall', 'video', 'clip', 'club', 'public', 'id']):
                
                db_exec(f"INSERT OR REPLACE INTO pending_verify_{chat_type} (user_id, link, start_time) VALUES (?, ?, ?)", (user_id, text, int(time.time())))
                
                send_msg(vk, peer_id, "⏳ Принято! У вас есть 1.5 минуты, чтобы пролайкать/прокомментировать все посты из очереди.\nПроверяю...")
                logger.info(f"[ССЫЛКА] Пользователь {user_id} отправил {text} в {chat_type}. Ожидание 1.5 мин.")
                
                threading.Thread(target=check_verify_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()
                return
                
            else:
                if 'vk.com' in text or 'vk.ru' in text:
                    send_msg(vk, peer_id, "❌ Не удалось распознать ссылку. Пришлите ссылку на пост (wall),
