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

# ТОКЕН (не забудь сменить пароль после тестов!)
USER_TOKEN = 'vk1.a.rVIsfLJmMiu32VkjlQk4ef9nsf4Uqm7nFjJ5OOhDnFW49yTKa6JGESJgxdzfBOZqBaylWiVbAPYzQPP-RoR93GDjbZQeL6PSBwzChjTu7T39P_WJZrMi882TeFg60zY9_3Okv5XaF4QQSE_J4SJNJci3HYSyE5942x8Gc8zQoRRVxOSsbyy3rZrWB1U8CpC63EEQBdDgzpCgfKETptrltw'

VIP_POST_LINK = "https://vk.com/wall-233786967_123" 
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
ADMIN_LINK = "https://vk.ru/id1120837312"

# =====================================================================
# БАЗА ДАННЫХ И КЕШ
# =====================================================================
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}
_STEP1_MSG_IDS = {} 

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
    db_exec('CREATE TABLE IF NOT EXISTS vip_links (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
    db_exec('CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)')
    db_exec('CREATE TABLE IF NOT EXISTS bans (user_id INTEGER PRIMARY KEY)')
    db_exec('CREATE TABLE IF NOT EXISTS verify_temp (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
    print("=== БАЗА ДАННЫХ ИНИЦИАЛИЗИРОВАНА ===", flush=True)

init_db()

# =====================================================================
# ПРОВЕРКА ЛАЙКОВ (API VK)
# =====================================================================
def check_like(user_id, obj_type, owner_id, item_id):
    if not USER_TOKEN: return None 
    
    # ВК требует разные типы для постов, клипов и видео
    # Если у нас в базе записан 'post', но это клип, ВК может выдать ошибку.
    # Мы определяем тип по ID (если owner_id отрицательный и это клип, передаем 'clip')
    vk_type = 'post'
    if obj_type == 'clip' or obj_type == 'video':
        vk_type = obj_type
    elif obj_type == 'wall':
        vk_type = 'post'
        
    url = 'https://api.vk.com/method/likes.isLiked'
    params = {
        'user_id': user_id, 
        'type': vk_type, # Передаем правильный тип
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
                # Логируем точную ошибку ВК в консоль Amvera
                print(f"VK API Error: {res['error'].get('error_code')} - {res['error'].get('error_msg')}", flush=True)
                return None
            return res.get('response', {}).get('liked', 0) == 1
    except Exception as e:
        print(f"Сетевая ошибка check_like: {e}", flush=True)
        return None

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================================
def check_is_admin(user_id):
    if str(user_id) == str(ADMIN_ID): return True
    row = db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True)
    return bool(row)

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

def delete_msg_after_delay(vk, peer_id, msg_id, delay=360):
    def _delete():
        time.sleep(delay)
        try: vk.messages.delete(message_ids=msg_id, delete_for_all=True)
        except: pass
    threading.Thread(target=_delete, daemon=True).start()

def send_msg(vk, peer_id, text, keyboard=None, attachment=None, delete_after=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard
        if attachment: kwargs['attachment'] = attachment
        res = vk.messages.send(**kwargs)
        msg_id = res if isinstance(res, int) else res.get('message_id')
        
        if delete_after and msg_id:
            delete_msg_after_delay(vk, peer_id, msg_id, delete_after)
        return msg_id
    except Exception as e:
        print(f"Ошибка отправки: {e}", flush=True)

def get_inline_keyboard(action_type="step1"):
    if action_type == "step1":
        buttons = [[{"action": {"type": "text", "label": "✅ Я выполнил VIP", "payload": json.dumps({"cmd": "step1_done"})}}]]
    elif action_type == "step2":
        buttons = [[{"action": {"type": "text", "label": "✅ Я выполнил Очередь", "payload": json.dumps({"cmd": "step2_done"})}}]]
    return json.dumps({"inline": True, "buttons": buttons}, ensure_ascii=False)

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

def start_step1(vk, peer_id, user_id, link_text, owner_id, item_id, msg_id):
    try: vk.messages.delete(message_ids=msg_id, delete_for_all=True)
    except: pass

    db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
    db_exec("INSERT INTO verify_temp (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, link_text, owner_id, item_id))

    vip_row = db_exec("SELECT link, owner_id, item_id FROM vip_links ORDER BY id DESC LIMIT 1", fetch=True)
    current_vip = vip_row[0][0] if vip_row else VIP_POST_LINK

    task_text = (
        f"📌 **Шаг 1:** Поставьте лайк на наш обязательный VIP-пост:\n"
        f"👉 {current_vip}\n\n"
        f"⏳ **На выполнение дается 6 минут.**\n"
        f"После выполнения нажмите кнопку ниже."
    )
    
    msg_id_step1 = send_msg(vk, peer_id, task_text, get_inline_keyboard("step1"), delete_after=360)
    if msg_id_step1:
        _STEP1_MSG_IDS[user_id] = msg_id_step1

def start_step2(vk, peer_id, user_id):
    if user_id in _STEP1_MSG_IDS:
        try: vk.messages.delete(message_ids=_STEP1_MSG_IDS[user_id], delete_for_all=True)
        except: pass
        del _STEP1_MSG_IDS[user_id]

    queue_items = db_exec("SELECT link, user_id FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
    
    if queue_items:
        q_text = "🔍 **Шаг 2:** Поставьте лайки по последним 15 ссылкам из очереди:\n\n"
        for i, item in enumerate(queue_items, 1):
            user_name = get_user_name(vk, item[1])
            q_text += f"{i}. [{user_name}] {item[0]}\n"
            
        task_text = (
            f"{q_text}\n"
            f"⏳ **На выполнение дается 6 минут.**\n"
            f"После выполнения нажмите кнопку ниже."
        )
        send_msg(vk, peer_id, task_text, get_inline_keyboard("step2"), delete_after=360)
    else:
        row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
        if row:
            link, owner_id, item_id = row[0]
            db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
            add_to_queue(vk, peer_id, user_id, link, owner_id, item_id)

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
        
        is_admin = check_is_admin(user_id)

        if not text: return
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        # --- ОБРАБОТКА ТЕКСТА КНОПОК ---
        if '✅ я выполнил vip' in text.lower():
            vip_row = db_exec("SELECT owner_id, item_id FROM vip_links ORDER BY id DESC LIMIT 1", fetch=True)
            if vip_row and USER_TOKEN:
                v_owner, v_item = vip_row[0]
                is_liked = check_like(user_id, 'post', v_owner, v_item)
                
                if is_liked is False:
                    send_msg(vk, peer_id, "❌ Вы не поставили лайк на VIP-пост!", delete_after=60)
                    return
                elif is_liked is None:
                    send_msg(vk, peer_id, "⚠️ Ошибка проверки лайка. Попробуйте позже.", delete_after=60)
                    return
            
            start_step2(vk, peer_id, user_id)
            return

        if '✅ я выполнил очередь' in text.lower():
            queue_items = db_exec("SELECT owner_id, item_id FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
            
            if queue_items and USER_TOKEN:
                send_msg(vk, peer_id, "⏳ Проверяю лайки в очереди...")
                failed_links = []
                
                for q_owner, q_item in queue_items:
                    res = check_like(user_id, 'post', q_owner, q_item)
                    if res is False:
                        failed_links.append(f"vk.com/wall{q_owner}_{q_item}")
                    elif res is None:
                        send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=60)
                        return
                    
                    time.sleep(0.3) # Увеличили паузу, чтобы ВК не блокировал

                if failed_links:
                    links_text = "\n".join(failed_links)
                    send_msg(vk, peer_id, f"❌ Вы пропустили лайки на эти посты:\n{links_text}\n\nПоставьте лайки и нажмите кнопку снова.", delete_after=120)
                    return

            row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
            if row:
                link, owner_id, item_id = row[0]
                db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
                add_to_queue(vk, peer_id, user_id, link, owner_id, item_id)
            else:
                send_msg(vk, peer_id, "⚠️ Сессия истекла. Отправьте ссылку заново.", delete_after=60)
            return

        # --- АДМИНКА ---
        if is_admin:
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

        # --- ПОИСК ССЫЛКИ ---
        m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
        if m:
            owner_id, item_id = int(m.group(2)), int(m.group(3))
            start_step1(vk, peer_id, user_id, text, owner_id, item_id, msg_id)
            return

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)

# =====================================================================
# ОБРАБОТКА НАЖАТИЙ (ПРОВЕРКА ЛАЙКОВ)
# =====================================================================
def process_message_event(vk, event):
    try:
        obj = event.obj
        user_id = obj.user_id
        peer_id = obj.peer_id
        event_id = obj.event_id
        payload = json.loads(obj.payload)
        cmd = payload.get('cmd')

        try: vk.messages.sendMessageEventAnswer(event_id=event_id, user_id=user_id, peer_id=peer_id)
        except: pass

        if cmd == 'step1_done':
            vip_row = db_exec("SELECT owner_id, item_id FROM vip_links ORDER BY id DESC LIMIT 1", fetch=True)
            if vip_row and USER_TOKEN:
                v_owner, v_item = vip_row[0]
                is_liked = check_like(user_id, 'post', v_owner, v_item)
                
                if is_liked is False:
                    send_msg(vk, peer_id, "❌ Вы не поставили лайк на VIP-пост!", delete_after=60)
                    return
                elif is_liked is None:
                    send_msg(vk, peer_id, "⚠️ Ошибка проверки лайка. Попробуйте позже.", delete_after=60)
                    return
            
            start_step2(vk, peer_id, user_id)

        elif cmd == 'step2_done':
            queue_items = db_exec("SELECT owner_id, item_id FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
            
            if queue_items and USER_TOKEN:
                send_msg(vk, peer_id, "⏳ Проверяю лайки в очереди...")
                failed_links = []
                
                for q_owner, q_item in queue_items:
                    res = check_like(user_id, 'post', q_owner, q_item)
                    if res is False:
                        failed_links.append(f"vk.com/wall{q_owner}_{q_item}")
                    elif res is None:
                        send_msg(vk, peer_id, "⚠️ Ошибка связи с API ВК. Попробуйте позже.", delete_after=60)
                        return
                    
                    time.sleep(0.3) # Пауза 0.3 секунды между проверками

                if failed_links:
                    links_text = "\n".join(failed_links)
                    send_msg(vk, peer_id, f"❌ Вы пропустили лайки на эти посты:\n{links_text}\n\nПоставьте лайки и нажмите кнопку снова.", delete_after=120)
                    return

            row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
            if row:
                link, owner_id, item_id = row[0]
                db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
                add_to_queue(vk, peer_id, user_id, link, owner_id, item_id)
            else:
                send_msg(vk, peer_id, "⚠️ Сессия истекла. Отправьте ссылку заново.", delete_after=60)

    except Exception as e:
        print(f"ОШИБКА EVENT: {e}", flush=True)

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
                elif event.type == VkBotEventType.MESSAGE_EVENT:
                    process_message_event(vk, event)
        except Exception as e:
            print(f"!!! ОШИБКА: {e}. Переподключение...", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
