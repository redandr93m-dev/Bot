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

USER_TOKEN = 'vk1.a.rVIsfLJmMiu32VkjlQk4ef9nsf4Uqm7nFjJ5OOhDnFW49yTKa6JGESJgxdzfBOZqBaylWiVbAPYzQPP-RoR93GDjbZQeL6PSBwzChjTu7T39P_WJZrMi882TeFg60zY9_3Okv5XaF4QQSE_J4SJNJci3HYSyE5942x8Gc8zQoRRVxOSsbyy3rZrWB1U8CpC63EEQBdDgzpCgfKETptrltw'

DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'

# Защита от параллельных проверок
_VERIFY_IN_PROGRESS = set()

# =====================================================================
# БАЗА ДАННЫХ И КЕШ
# =====================================================================
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}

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

def init_db():
    db_exec('CREATE TABLE IF NOT EXISTS queue (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
    db_exec('CREATE TABLE IF NOT EXISTS vip_links (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
    db_exec('CREATE TABLE IF NOT EXISTS verify_temp (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
    print("=== БАЗА ДАННЫХ ИНИЦИАЛИЗИРОВАНА ===", flush=True)

init_db()

# =====================================================================
# ПРОВЕРКА ЛАЙКОВ (API VK)
# =====================================================================
def check_like(user_id, obj_type, owner_id, item_id):
    if not USER_TOKEN: return None 
    
    vk_type = 'post'
    if obj_type == 'clip' or obj_type == 'video':
        vk_type = obj_type
    elif obj_type == 'wall':
        vk_type = 'post'
        
    url = 'https://api.vk.com/method/likes.isLiked'
    params = {
        'user_id': user_id, 
        'type': vk_type,
        'owner_id': owner_id, 
        'item_id': item_id, 
        'access_token': USER_TOKEN, 
        'v': '5.199'
    }
    data = urllib.parse.urlencode(params).encode('utf-8')
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=5) as response:
            res = json.loads(response.read().decode('utf-8'))
            if 'error' in res:
                print(f"VK API Error: {res['error'].get('error_code')} - {res['error'].get('error_msg')}", flush=True)
                return None
            return res.get('response', {}).get('liked', 0) == 1
    except Exception as e:
        print(f"Сетевая ошибка check_like: {e}", flush=True)
        return None

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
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
    except Exception as e:
        print(f"Ошибка отправки: {e}", flush=True)

# =====================================================================
# ЛОГИКА ОЧЕРЕДИ
# =====================================================================
def add_to_queue(vk, peer_id, user_id, link, owner_id, item_id):
    count = db_exec("SELECT COUNT(*) FROM queue", fetch=True)[0][0]
    if count >= 15:
        oldest = db_exec("SELECT id FROM queue ORDER BY id ASC LIMIT 1", fetch=True)
        if oldest:
            db_exec("DELETE FROM queue WHERE id = ?", (oldest[0][0],))
            db_exec("DELETE FROM sqlite_sequence WHERE name='queue'")
            rows = db_exec("SELECT user_id, link, type, owner_id, item_id FROM queue ORDER BY id ASC", fetch=True)
            db_exec("DELETE FROM queue")
            for r in rows:
                db_exec("INSERT INTO queue (user_id, link, type, owner_id, item_id) VALUES (?, ?, ?, ?, ?)", r)

    db_exec("INSERT INTO queue (user_id, link, type, owner_id, item_id) VALUES (?, ?, 'post', ?, ?)", (user_id, link, owner_id, item_id))
    
    user_name = get_user_name(vk, user_id)
    success_text = (
        f"👤 **{user_name}**, всё выполнено.\n"
        f"⏳ Ждём вас через **5 публикаций**.\n"
        f"🙏 Спасибо за Вашу активность.\n\n"
        f"─────────────────────\n"
        f"👇 Ваша ссылка добавлена в очередь:\n{link}"
    )
    send_msg(vk, peer_id, success_text, delete_after=360)

# =====================================================================
# ФОНОВАЯ ПРОВЕРКА (ТАЙМЕРЫ)
# =====================================================================
def check_vip_background(vk, peer_id, user_id, wait_time=90):
    time.sleep(wait_time) 
    
    row = db_exec("SELECT link FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
    if not row: 
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    vips = db_exec("SELECT owner_id, item_id FROM vip_links", fetch=True)
    
    if vips and USER_TOKEN:
        failed_vips = []
        api_error = False
        
        for v_owner, v_item in vips:
            is_liked = check_like(user_id, 'post', v_owner, v_item)
            
            if is_liked is None:
                api_error = True
                break
            if is_liked is False:
                failed_vips.append(f"vk.com/wall{v_owner}_{v_item}")
            
            time.sleep(0.4) 

        if api_error:
            send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=120)
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

        if failed_vips:
            vips_text = "\n".join(failed_vips)
            send_msg(vk, peer_id, f"❌ Вы пропустили лайки на VIP-посты:\n{vips_text}\n\nОтправьте ссылку заново.", delete_after=120)
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

    start_step2(vk, peer_id, user_id, wait_time=wait_time)

def check_queue_background(vk, peer_id, user_id, wait_time=90):
    time.sleep(wait_time) 
    
    row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
    if not row: 
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    link, owner_id, item_id = row[0]
    queue_items = db_exec("SELECT owner_id, item_id FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
    
    if queue_items and USER_TOKEN:
        failed_links = []
        api_error = False
        
        for q_owner, q_item in queue_items:
            res = check_like(user_id, 'post', q_owner, q_item)
            if res is False:
                failed_links.append(f"vk.com/wall{q_owner}_{q_item}")
            elif res is None:
                api_error = True
                break 
            time.sleep(0.4) 

        if api_error:
            send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=120)
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

        if failed_links:
            links_text = "\n".join(failed_links)
            send_msg(vk, peer_id, f"❌ Вы пропустили лайки на эти посты:\n{links_text}\n\nОтправьте ссылку заново.", delete_after=120)
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            _VERIFY_IN_PROGRESS.discard(user_id)
            return

    db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
    add_to_queue(vk, peer_id, user_id, link, owner_id, item_id)
    _VERIFY_IN_PROGRESS.discard(user_id)

def start_step1(vk, peer_id, user_id, link_text, owner_id, item_id, msg_id):
    db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
    db_exec("INSERT INTO verify_temp (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, link_text, owner_id, item_id))

    vips = db_exec("SELECT link FROM vip_links", fetch=True)
    if not vips:
        send_msg(vk, peer_id, "⚠️ Админ еще не добавил VIP-посты.")
        _VERIFY_IN_PROGRESS.discard(user_id)
        return

    task_text = "📌 **Шаг 1:** Поставьте лайки на наши обязательные VIP-посты:\n\n"
    for i, v in enumerate(vips, 1):
        task_text += f"{i}. {v[0]}\n"
        
    task_text += (
        f"\n⏳ **У вас есть 1.5 минуты.** Бот сам проверит лайки.\n"
        f"Пожалуйста, подождите."
    )
    
    send_msg(vk, peer_id, task_text, delete_after=360)
    _VERIFY_IN_PROGRESS.add(user_id)
    threading.Thread(target=check_vip_background, args=(vk, peer_id, user_id), daemon=True).start()

def start_step2(vk, peer_id, user_id, wait_time=90):
    queue_items = db_exec("SELECT link, user_id FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
    
    if queue_items:
        q_text = "🔍 **Шаг 2:** Поставьте лайки по последним 15 ссылкам из очереди:\n\n"
        for i, item in enumerate(queue_items, 1):
            user_name = get_user_name(vk, item[1])
            q_text += f"{i}. [{user_name}] {item[0]}\n"
            
        task_text = (
            f"{q_text}\n"
            f"⏳ **У вас есть 1.5 минуты.** Бот сам проверит лайки.\n"
            f"Пожалуйста, подождите."
        )
        send_msg(vk, peer_id, task_text, delete_after=360)
        threading.Thread(target=check_queue_background, args=(vk, peer_id, user_id, wait_time), daemon=True).start()
    else:
        row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
        if row:
            link, owner_id, item_id = row[0]
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            add_to_queue(vk, peer_id, user_id, link, owner_id, item_id)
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

        # --- АДМИНКА ---
        if str(user_id) == str(ADMIN_ID):
            if text.lower() == '/queue':
                rows = db_exec("SELECT id, user_id, link FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
                if not rows: send_msg(vk, peer_id, "Очередь пуста.")
                else:
                    q_text = "📋 **Последние 15 ссылок:**\n\n"
                    for r in rows:
                        user_name = get_user_name(vk, r[1])
                        q_text += f"ID {r[0]} | {user_name}: {r[2]}\n"
                    send_msg(vk, peer_id, q_text)
                return
            
            if text.lower().startswith('/addvip '):
                m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
                if not m:
                    send_msg(vk, peer_id, "❌ Ошибка формата. Пример: `/addvip https://vk.com/wall-123_456`")
                    return
                v_owner, v_item = int(m.group(2)), int(m.group(3))
                vip_link = text.split(maxsplit=1)[1].strip()
                
                # ПРОВЕРКА НА ДУБЛИКАТ В VIP
                exists = db_exec("SELECT 1 FROM vip_links WHERE owner_id = ? AND item_id = ?", (v_owner, v_item), fetch=True)
                if exists:
                    send_msg(vk, peer_id, "⚠️ Этот VIP-пост уже добавлен в базу!")
                    return

                db_exec("INSERT INTO vip_links (link, type, owner_id, item_id) VALUES (?, 'post', ?, ?)", (vip_link, v_owner, v_item))
                count = db_exec("SELECT COUNT(*) FROM vip_links", fetch=True)[0][0]
                send_msg(vk, peer_id, f"✅ VIP-пост добавлен!\nВсего VIP-постов в базе: {count}")
                return
                
            if text.lower() == '/clearvip':
                db_exec("DELETE FROM vip_links")
                send_msg(vk, peer_id, "🧹 Список VIP-постов очищен!")
                return

        # --- ПОИСК ССЫЛКИ (ДЛЯ ЮЗЕРОВ) ---
        m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
        if m:
            if user_id in _VERIFY_IN_PROGRESS:
                send_msg(vk, peer_id, "⏳ Вы уже в процессе добавления ссылки. Подождите.", delete_after=30)
                return
            
            owner_id, item_id = int(m.group(2)), int(m.group(3))
            
            # ПРОВЕРКА НА ДУБЛИКАТ В ОЧЕРЕДИ
            in_queue = db_exec("SELECT 1 FROM queue WHERE owner_id = ? AND item_id = ?", (owner_id, item_id), fetch=True)
            if in_queue:
                send_msg(vk, peer_id, "⚠️ Эта ссылка уже находится в очереди!", delete_after=60)
                return
                
            # ПРОВЕРКА НА СОВПАДЕНИЕ С VIP
            in_vip = db_exec("SELECT 1 FROM vip_links WHERE owner_id = ? AND item_id = ?", (owner_id, item_id), fetch=True)
            if in_vip:
                send_msg(vk, peer_id, "⚠️ Эта ссылка уже есть в списке VIP-постов! Выберите другую.", delete_after=60)
                return

            start_step1(vk, peer_id, user_id, text, owner_id, item_id, msg_id)
            return

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)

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
