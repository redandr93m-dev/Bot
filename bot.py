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

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 

# ВКЛЮЧИТЬ ИМИТАЦИЮ (True - для тестов, False - реальная проверка)
FAKE_CHECK = True 

# ID ЧАТОВ (ВПИШИ СВОИ ID!)
CHATS_CONFIG = {
    2000000001: 'repost',
    2000000002: 'like',
    2000000003: 'comment',
    2000000004: 'subscribe' # <-- ID чата подписок
}

# ТОКЕНЫ
USER_TOKENS = []
env_token_1 = os.environ.get('USER_TOKEN_1')
if env_token_1: USER_TOKENS.append(env_token_1)
env_token_2 = os.environ.get('USER_TOKEN_2')
if env_token_2: USER_TOKENS.append(env_token_2)
env_token_3 = os.environ.get('USER_TOKEN_3')
if env_token_3: USER_TOKENS.append(env_token_3)

RESERVE_TOKENS = [
    'vk1.a.rVIsfLJmMiu32VkjlQk4ef9nsf4Uqm7nFjJ5OOhDnFW49yTKa6JGESJgxdzfBOZqBaylWiVbAPYzQPP-RoR93GDjbZQeL6PSBwzChjTu7T39P_WJZrMi882TeFg60zY9_3Okv5XaF4QQSE_J4SJNJci3HYSyE5942x8Gc8zQoRRVxOSsbyy3rZrWB1U8CpC63EEQBdDgzpCgfKETptrltw',
]
for t in RESERVE_TOKENS:
    if t not in USER_TOKENS: USER_TOKENS.append(t)

print(f"=== ЗАГРУЖЕНО ТОКЕНОВ: {len(USER_TOKENS)} ===", flush=True)
print(f"=== РЕЖИМ ПРОВЕРКИ: {'ИМИТАЦИЯ' if FAKE_CHECK else 'РЕАЛЬНАЯ'} ===", flush=True)

_token_bans = {}
_token_lock = threading.Lock()

DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'

_VERIFY_IN_PROGRESS = set()
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
def init_db():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        for chat_id, chat_type in CHATS_CONFIG.items():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
            c.execute(f'CREATE TABLE IF NOT EXISTS verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
        
        c.execute('CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)')
        conn.commit()
        conn.close()
    print("=== БАЗА ДАННЫХ ИНИЦИАЛИЗИРОВАНА ===", flush=True)

init_db()

def db_exec(query, params=(), fetch=False):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        try:
            c = conn.cursor()
            c.execute(query, params)
            if fetch:
                return c.fetchall()
            conn.commit()
        finally:
            conn.close()

# =====================================================================
# ПРОВЕРКА (ЛАЙКИ И ПОДПИСКИ)
# =====================================================================
def get_available_token():
    now = time.time()
    with _token_lock:
        for token in USER_TOKENS:
            if now > _token_bans.get(token, 0):
                return token
    return None

def check_like_or_sub(user_id, obj_type, owner_id, item_id):
    if FAKE_CHECK:
        time.sleep(10.0) 
        return True 

    token = get_available_token()
    if not token: return None
    
    # Если это подписка
    if obj_type == 'subscribe':
        url = 'https://api.vk.com/method/groups.isMember'
        params = {'group_id': abs(owner_id), 'user_id': user_id, 'access_token': token, 'v': '5.199'}
    else:
        # Если лайк
        vk_type = 'post'
        if obj_type == 'clip' or obj_type == 'video': vk_type = obj_type
        elif obj_type == 'wall': vk_type = 'post'
            
        url = 'https://api.vk.com/method/likes.isLiked'
        params = {'user_id': user_id, 'type': vk_type, 'owner_id': owner_id, 'item_id': item_id, 'access_token': token, 'v': '5.199'}
        
    data = urllib.parse.urlencode(params).encode('utf-8')
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=5) as response:
            res = json.loads(response.read().decode('utf-8'))
            if 'error' in res:
                err_code = res['error'].get('error_code')
                if err_code == 9:
                    with _token_lock: _token_bans[token] = time.time() + 900
                return None
            
            if obj_type == 'subscribe':
                return res.get('response', 0) == 1
            else:
                return res.get('response', {}).get('liked', 0) == 1
    except: return None

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ
# =====================================================================
def get_user_name(vk, user_id):
    global _USER_NAME_CACHE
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

def send_msg(vk, peer_id, text, delete_after=None):
    rid = random.randint(1, 2147483647)
    try:
        res = vk.messages.send(peer_id=peer_id, message=text, random_id=rid)
        msg_id = res if isinstance(res, int) else res.get('message_id')
        if delete_after and msg_id:
            def _delete():
                time.sleep(delete_after)
                try: vk.messages.delete(message_ids=msg_id, delete_for_all=True)
                except: pass
            threading.Thread(target=_delete, daemon=True).start()
        return msg_id
    except: pass

# =====================================================================
# ЛОГИКА
# =====================================================================
def add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id):
    table_q = f"queue_{chat_type}"
    count = db_exec(f"SELECT COUNT(*) FROM {table_q}", fetch=True)[0][0]
    if count >= 15:
        oldest = db_exec(f"SELECT id FROM {table_q} ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest:
            db_exec(f"DELETE FROM {table_q} WHERE id = ?", (oldest[0][0],))
            db_exec(f"DELETE FROM sqlite_sequence WHERE name='{table_q}'")
            rows = db_exec(f"SELECT user_id, link, type, owner_id, item_id FROM {table_q} ORDER BY id ASC", fetch=True)
            db_exec(f"DELETE FROM {table_q}")
            for r in rows:
                db_exec(f"INSERT INTO {table_q} (user_id, link, type, owner_id, item_id) VALUES (?, ?, ?, ?, ?)", r)

    item_type = 'subscribe' if chat_type == 'subscribe' else 'post'
    db_exec(f"INSERT INTO {table_q} (user_id, link, type, owner_id, item_id) VALUES (?, ?, ?, ?, ?)", (user_id, link, item_type, owner_id, item_id))
    
    user_name = get_user_name(vk, user_id)
    send_msg(vk, peer_id, f"👤 **{user_name}**, всё выполнено.\n⏳ Ждём вас через **5 публикаций**.\n\n👇 Ваша ссылка добавлена в очередь (Чат: {chat_type}):\n{link}", delete_after=360)

def check_vip_background(vk, peer_id, chat_type, user_id, wait_time=60):
    time.sleep(wait_time) 
    table_v = f"vip_{chat_type}"
    table_t = f"verify_{chat_type}"
    
    row = db_exec(f"SELECT link FROM {table_t} WHERE user_id = ?", (user_id,), fetch=True)
    if not row: 
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    vips = db_exec(f"SELECT owner_id, item_id, type FROM {table_v}", fetch=True)
    
    if vips:
        failed_vips = []
        api_error = False
        for v_owner, v_item, v_type in vips:
            is_done = check_like_or_sub(user_id, v_type, v_owner, v_item)
            if is_done is None:
                api_error = True
                break
            if is_done is False:
                failed_vips.append(f"vk.com/wall{v_owner}_{v_item}" if v_type != 'subscribe' else f"vk.com/club{abs(v_owner)}")
            
            if not FAKE_CHECK: time.sleep(10.0) 

        if api_error:
            send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=120)
            db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return
        if failed_vips:
            send_msg(vk, peer_id, f"❌ Вы пропустили подписки/лайки на VIP (Чат: {chat_type}):\n" + "\n".join(failed_vips), delete_after=120)
            db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

    start_step2(vk, peer_id, chat_type, user_id, wait_time=wait_time)

def check_queue_background(vk, peer_id, chat_type, user_id, wait_time=60):
    time.sleep(wait_time) 
    table_q = f"queue_{chat_type}"
    table_t = f"verify_{chat_type}"
    
    row = db_exec(f"SELECT link, owner_id, item_id FROM {table_t} WHERE user_id = ?", (user_id,), fetch=True)
    if not row: 
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    link, owner_id, item_id = row[0]
    queue_items = db_exec(f"SELECT owner_id, item_id, type FROM {table_q} ORDER BY id DESC LIMIT 15", fetch=True)
    
    if queue_items:
        failed_links = []
        api_error = False
        for q_owner, q_item, q_type in queue_items:
            res = check_like_or_sub(user_id, q_type, q_owner, q_item)
            if res is False:
                failed_links.append(f"vk.com/wall{q_owner}_{q_item}" if q_type != 'subscribe' else f"vk.com/club{abs(q_owner)}")
            elif res is None:
                api_error = True
                break 
            
            if not FAKE_CHECK: time.sleep(10.0) 

        if api_error:
            send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=120)
            db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return
        if failed_links:
            send_msg(vk, peer_id, f"❌ Вы пропустили подписки/лайки в очереди (Чат: {chat_type}):\n" + "\n".join(failed_links), delete_after=120)
            db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

    db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
    add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id)
    _VERIFY_IN_PROGRESS.discard(user_id)

def start_step1(vk, peer_id, chat_type, user_id, link_text, owner_id, item_id, msg_id):
    table_v = f"vip_{chat_type}"
    table_t = f"verify_{chat_type}"
    
    db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
    db_exec(f"INSERT INTO {table_t} (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, link_text, owner_id, item_id))

    vips = db_exec(f"SELECT link FROM {table_v}", fetch=True)
    if not vips:
        send_msg(vk, peer_id, f"⚠️ Админ еще не добавил VIP-посты для чата **{chat_type}**.")
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    action_text = "подписаться на сообщества" if chat_type == 'subscribe' else "поставить лайки на посты"
    task_text = f"📌 **Шаг 1 (Чат: {chat_type}):** Нужно {action_text}:\n\n"
    for i, v in enumerate(vips, 1):
        task_text += f"{i}. {v[0]}\n"
    task_text += f"\n⏳ **Проверка занимает время, подождите...**"
    
    send_msg(vk, peer_id, task_text, delete_after=360)
    _VERIFY_IN_PROGRESS.add(user_id)
    threading.Thread(target=check_vip_background, args=(vk, peer_id, chat_type, user_id), daemon=True).start()

def start_step2(vk, peer_id, chat_type, user_id, wait_time=60):
    table_q = f"queue_{chat_type}"
    table_t = f"verify_{chat_type}"
    
    queue_items = db_exec(f"SELECT link, user_id FROM {table_q} ORDER BY id DESC LIMIT 15", fetch=True)
    
    if queue_items:
        action_text = "Подпишитесь на сообщества" if chat_type == 'subscribe' else "Поставьте лайки на посты"
        q_text = f"🔍 **Шаг 2 (Чат: {chat_type}):** {action_text} из очереди:\n\n"
        for i, item in enumerate(queue_items, 1):
            user_name = get_user_name(vk, item[1])
            q_text += f"{i}. [{user_name}] {item[0]}\n"
        send_msg(vk, peer_id, f"{q_text}\n⏳ **Проверка занимает время, подождите...**", delete_after=360)
        threading.Thread(target=check_queue_background, args=(vk, peer_id, chat_type, user_id, wait_time), daemon=True).start()
    else:
        row = db_exec(f"SELECT link, owner_id, item_id FROM {table_t} WHERE user_id = ?", (user_id,), fetch=True)
        if row:
            link, owner_id, item_id = row[0]
            db_exec(f"DELETE FROM {table_t} WHERE user_id = ?", (user_id,))
            add_to_queue(vk, peer_id, chat_type, user_id, link, owner_id, item_id)
        _VERIFY_IN_PROGRESS.discard(user_id)

# =====================================================================
# ОБРАБОТКА СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        msg_id = msg['id']
        text = msg.get('text', '').strip()

        if not text: return
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        chat_type = CHATS_CONFIG.get(peer_id, 'private')

        if text.lower() == '/chatid':
            send_msg(vk, peer_id, f"ID этого чата: `{peer_id}`\nТип в конфиге: `{chat_type}`")
            return

        if str(user_id) == str(ADMIN_ID):
            table_v = f"vip_{chat_type}"
            
            if text.lower() == '/queue':
                if chat_type == 'private': return
                table_q = f"queue_{chat_type}"
                rows = db_exec(f"SELECT id, user_id, link FROM {table_q} ORDER BY id DESC LIMIT 15", fetch=True)
                if not rows: send_msg(vk, peer_id, f"Очередь чата {chat_type} пуста.")
                else:
                    q_text = f"📋 **Очередь чата {chat_type}:**\n\n"
                    for r in rows:
                        user_name = get_user_name(vk, r[1])
                        q_text += f"ID {r[0]} | {user_name}: {r[2]}\n"
                    send_msg(vk, peer_id, q_text)
                return
            
            if text.lower().startswith('/addvip '):
                if chat_type == 'private':
                    send_msg(vk, peer_id, "❌ Эту команду нужно писать в самом чате.")
                    return
                    
                # Ищем ссылку на пост ИЛИ на группу (для подписок)
                if chat_type == 'subscribe':
                    m = re.search(r'(?:vk\.(?:com|ru)/)?(club|public)?(\d+)', text)
                    if not m:
                        send_msg(vk, peer_id, "❌ Ошибка. Пришли ссылку на сообщество (например, vk.com/club123).")
                        return
                    v_owner = -int(m.group(2)) # Делаем ID отрицательным для группы
                    v_item = 0
                else:
                    m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
                    if not m:
                        send_msg(vk, peer_id, "❌ Ошибка формата. Пример: `/addvip https://vk.com/wall-123_456`")
                        return
                    v_owner, v_item = int(m.group(2)), int(m.group(3))
                
                vip_link = text.split(maxsplit=1)[1].strip()
                item_type = 'subscribe' if chat_type == 'subscribe' else 'post'
                
                exists = db_exec(f"SELECT 1 FROM {table_v} WHERE owner_id = ? AND item_id = ?", (v_owner, v_item), fetch=True)
                if exists:
                    send_msg(vk, peer_id, f"⚠️ Эта ссылка уже добавлена в VIP чата {chat_type}!")
                    return
                
                count = db_exec(f"SELECT COUNT(*) FROM {table_v}", fetch=True)[0][0]
                if count >= 10:
                    send_msg(vk, peer_id, f"⚠️ Достигнут лимит в 10 VIP-ссылок для чата {chat_type}!")
                    return

                db_exec(f"INSERT INTO {table_v} (link, type, owner_id, item_id) VALUES (?, ?, ?, ?)", (vip_link, item_type, v_owner, v_item))
                send_msg(vk, peer_id, f"✅ VIP добавлен для чата **{chat_type}**!\nВсего: {count + 1}/10")
                return
                
            if text.lower() == '/clearvip':
                if chat_type == 'private': return
                db_exec(f"DELETE FROM {table_v}")
                send_msg(vk, peer_id, f"🧹 VIP чата **{chat_type}** очищен!")
                return

        # --- ОБРАБОТКА ССЫЛОК ОТ ЮЗЕРОВ ---
        if chat_type == 'subscribe':
            # Для чата подписок ищем ссылку на группу
            m = re.search(r'(?:vk\.(?:com|ru)/)?(club|public)?(\d+)', text)
            if m:
                if user_id in _VERIFY_IN_PROGRESS:
                    send_msg(vk, peer_id, "⏳ Подождите, идет проверка.", delete_after=30)
                    return
                owner_id = -int(m.group(2))
                item_id = 0
                start_step1(vk, peer_id, chat_type, user_id, text, owner_id, item_id, msg_id)
                return
        else:
            # Для остальных чатов ищем ссылку на пост
            m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
            if m:
                if user_id in _VERIFY_IN_PROGRESS:
                    send_msg(vk, peer_id, "⏳ Подождите, идет проверка.", delete_after=30)
                    return
                owner_id, item_id = int(m.group(2)), int(m.group(3))
                
                table_q = f"queue_{chat_type}"
                table_v = f"vip_{chat_type}"
                
                in_queue = db_exec(f"SELECT 1 FROM {table_q} WHERE owner_id = ? AND item_id = ?", (owner_id, item_id), fetch=True)
                if in_queue:
                    send_msg(vk, peer_id, "⚠️ Эта ссылка уже в очереди!", delete_after=60)
                    return
                in_vip = db_exec(f"SELECT 1 FROM {table_v} WHERE owner_id = ? AND item_id = ?", (owner_id, item_id), fetch=True)
                if in_vip:
                    send_msg(vk, peer_id, "⚠️ Эта ссылка в VIP!", delete_after=60)
                    return

                start_step1(vk, peer_id, chat_type, user_id, text, owner_id, item_id, msg_id)
                return

    except Exception as e:
        print(f"ОШИБКА: {e}", flush=True)

def main():
    if VK_TOKEN == 'ТОКЕН_БОТА': return
    vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
    vk = vk_session.get_api()
    
    while True:
        try:
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
            print("=== УСПЕШНО ПОДКЛЮЧЕНО К LONG POLL ===", flush=True)
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    process_message(vk, event)
        except Exception as e:
            print(f"!!! ОШИБКА: {e}. Переподключение...", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
