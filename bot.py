import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 

# Сюда бот сам будет записывать последний добавленный VIP-пост
VIP_POST_LINK = "https://vk.com/wall-233786967_123" 

DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
ADMIN_LINK = "https://vk.ru/id1120837312"

CHAT_LINKS = {
    'repost':    'https://vk.me/join/evWhAZ9AdOeigGaos2k8fA3AztQDN2GOmH0=',
    'like':      'https://vk.me/join/UW35v3jCs6dasYzmlrFa_GEdose/J1husB8=',
    'comment':   'https://vk.me/join/sVMYfpIqBtVw93yOPcNI5gGryRGonXBELAs=',
    'subscribe': 'https://vk.me/join/DkSp0OI6bsELNmstK_UBibN10KGmbGrSaio=',
}

RULES_TEXTS = {
    'repost': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐏𝐄𝝥𝐎𝐂𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно репостим посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим репостнуть обязательные VIP─посты.\n\nОт количества репостов Ваших постов зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'like': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐋𝐀𝐘𝐊-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно лайкаем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим поставить лайк на обязательные VIP─посты.\n\nОт количества лайков на Ваших постах зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'comment': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐂𝐎𝐌𝐌𝐄𝐍𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно комментируем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим прокомментировать обязательные VIP─посты.\n\nОт количества комментариев под Вашими постами зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'subscribe': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐒𝐔𝐁𝐒𝐂𝐑𝐈𝐁𝐄-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно подписываемся на сообщества друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим подписаться на обязательные VIP─сообщества.\n\nОт количества подписчиков Вашего сообщества зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
}

WELCOME_TEXT = """🚨 В беседе работает Бот, он контролирует все процессы.

⬇️ У нас можно заказать ⬇️

🇷🇺 Продвижение страницы/сообщества.
👥 Друзей на вашу страницу.
🟨 Чат под ключ, как у нас.

💬 По всем вопросам: https://vk.com/id1120837312"""

# =====================================================================
# БАЗА ДАННЫХ И КЕШ
# =====================================================================
DB_LOCK = threading.Lock()
_PHOTO_CACHE = None
_USER_NAME_CACHE = {}
_STEP1_MSG_IDS = {} # Запоминаем ID сообщений первого шага для удаления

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
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================================
def check_is_admin(user_id):
    if str(user_id) == str(ADMIN_ID): return True
    row = db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True)
    return bool(row)

def check_is_banned(user_id):
    row = db_exec("SELECT 1 FROM bans WHERE user_id = ?", (user_id,), fetch=True)
    return bool(row)

def get_keyboard(is_admin=False):
    buttons = [
        [{"action": {"type": "text", "label": "💬 Наши чаты"}, "color": "primary"}],
        [{"action": {"type": "text", "label": "💎 Заказать VIP"}, "color": "positive"}],
        [{"action": {"type": "text", "label": "📜 Правила чата"}, "color": "secondary"}]
    ]
    if is_admin:
        buttons.insert(0, [{"action": {"type": "text", "label": "👑 Панель админа"}, "color": "negative"}])
    return json.dumps({"one_time": False, "buttons": buttons}, ensure_ascii=False)

def get_user_name(vk, user_id):
    global _USER_NAME_CACHE
    if user_id in _USER_NAME_CACHE:
        return _USER_NAME_CACHE[user_id]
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

def get_inline_keyboard(action_type="chats"):
    if action_type == "chats":
        buttons = [
            [{"action": {"type": "open_link", "link": CHAT_LINKS['repost'],    "label": "Репосты 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['like'],      "label": "Лайки 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['comment'],   "label": "Комментарии 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['subscribe'], "label": "Подписки 15/5"}}]
        ]
    elif action_type == "step1":
        buttons = [
            [{"action": {"type": "text", "label": "✅ Я выполнил VIP", "payload": json.dumps({"cmd": "step1_done"})}}]
        ]
    elif action_type == "step2":
        buttons = [
            [{"action": {"type": "text", "label": "✅ Я выполнил Очередь", "payload": json.dumps({"cmd": "step2_done"})}}]
        ]
    return json.dumps({"inline": True, "buttons": buttons}, ensure_ascii=False)

def get_photo_attachment(vk):
    global _PHOTO_CACHE
    if _PHOTO_CACHE is not None: return _PHOTO_CACHE
    try:
        res = vk.wall.getById(posts=f"-243802986_1")
        if res and 'items' in res:
            post = res['items'][0]
            if 'attachments' in post:
                for att in post['attachments']:
                    if att['type'] == 'photo':
                        photo = att['photo']
                        attach_str = f"photo{photo['owner_id']}_{photo['id']}"
                        if 'access_key' in photo: attach_str += f"_{photo['access_key']}"
                        _PHOTO_CACHE = attach_str
                        return attach_str
    except: pass
    return None

# =====================================================================
# ЛОГИКА ПРОВЕРКИ (3 ШАГА)
# =====================================================================
def start_step1(vk, peer_id, user_id, link_text, owner_id, item_id, msg_id):
    try: vk.messages.delete(message_ids=msg_id, delete_for_all=True)
    except: pass

    db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
    db_exec("INSERT INTO verify_temp (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, link_text, owner_id, item_id))

    # Получаем актуальный VIP-пост (последний добавленный)
    vip_row = db_exec("SELECT link FROM vip_links ORDER BY id DESC LIMIT 1", fetch=True)
    current_vip = vip_row[0][0] if vip_row else VIP_POST_LINK

    task_text = (
        f"📌 **Шаг 1:** Поставьте лайк на наш обязательный VIP-пост:\n"
        f"👉 {current_vip}\n\n"
        f"⏳ **На выполнение дается 6 минут.**\n"
        f"После выполнения нажмите кнопку ниже."
    )
    
    # Отправляем 1 шаг и удаляем через 6 минут
    msg_id_step1 = send_msg(vk, peer_id, task_text, get_inline_keyboard("step1"), delete_after=360)
    if msg_id_step1:
        _STEP1_MSG_IDS[user_id] = msg_id_step1

def start_step2(vk, peer_id, user_id, event_id):
    # Удаляем кнопку первого шага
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
    else:
        q_text = "🔍 **Шаг 2:** Очередь пока пуста, пропускаем этот шаг.\n"

    task_text = (
        f"{q_text}\n"
        f"⏳ **На выполнение дается 6 минут.**\n"
        f"После выполнения нажмите кнопку ниже."
    )
    
    send_msg(vk, peer_id, task_text, get_inline_keyboard("step2"), delete_after=360)

# =====================================================================
# ОБРАБОТКА СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    global VIP_POST_LINK
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        msg_id = msg['id']
        text = msg.get('text', '').strip()
        
        is_admin = check_is_admin(user_id)
        is_banned = check_is_banned(user_id)

        if not text: return
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        if is_banned and not is_admin: return

        is_chat = peer_id > 2000000000
        kb_user = None if is_chat else get_keyboard(is_admin)

        # --- АДМИНКА ---
        if is_admin:
            if text.lower() in ['/admin', '👑 панель админа', 'админка']:
                admin_text = "👑 **Панель администратора**\n\n`/clear` `/queue` `/del ID`\n`/add_admin ID` `/del_admin ID`\n`/ban ID` `/unban ID`\n`/addvip ССЫЛКА`"
                send_msg(vk, peer_id, admin_text, kb_user)
                return
            
            # Команда добавления VIP
            if text.lower().startswith('/addvip '):
                m = re.search(r'wall(-?\d+)_(\d+)', text)
                if not m:
                    send_msg(vk, peer_id, "❌ Ошибка формата. Пример: `/addvip https://vk.com/wall-123_456`", kb_user)
                    return
                v_owner, v_item = int(m.group(1)), int(m.group(2))
                vip_link = text.split(maxsplit=1)[1].strip()
                db_exec("INSERT INTO vip_links (link, type, owner_id, item_id) VALUES (?, 'post', ?, ?)", (vip_link, v_owner, v_item))
                send_msg(vk, peer_id, f"✅ VIP-пост успешно обновлен!\nТеперь бот выдает его пользователям.", kb_user)
                return

        # --- ПОИСК ССЫЛКИ НА ПОСТ / ВИДЕО / КЛИП ---
        m = re.search(r'(wall|video|clip)(-?\d+)_(\d+)', text)
        if m:
            owner_id, item_id = int(m.group(2)), int(m.group(3))
            
            count_queue = db_exec("SELECT COUNT(*) FROM queue", fetch=True)[0][0]
            if count_queue >= 15:
                send_msg(vk, peer_id, "❌ Очередь переполнена (макс 15).", delete_after=60); return
                
            count_user = db_exec("SELECT COUNT(*) FROM queue WHERE user_id = ?", (user_id,), fetch=True)[0][0]
            if count_user > 0:
                send_msg(vk, peer_id, "❌ Вы уже добавляли ссылку. Дождитесь, пока её удалят.", delete_after=60); return

            # Запускаем 1 шаг
            start_step1(vk, peer_id, user_id, text, owner_id, item_id, msg_id)
            return

        # --- НЕВЕРНАЯ ССЫЛКА (ПРОФИЛИ) ---
        if 'vk.com/' in text or 'vk.ru/' in text:
            try: vk.messages.delete(message_ids=msg_id, delete_for_all=True)
            except: pass
            send_msg(vk, peer_id, "❌ Нужна ссылка на конкретный пост, видео или клип (например, vk.com/wall-123_456), а не на профиль.", delete_after=60)
            return

        # --- ОСТАЛЬНЫЕ КОМАНДЫ ---
        if text.lower() in ['/start', 'привет']:
            send_msg(vk, peer_id, WELCOME_TEXT, kb_user, get_photo_attachment(vk))
            send_msg(vk, peer_id, "👇 Меню чатов:", get_inline_keyboard("chats"), delete_after=120)
            return

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)


# =====================================================================
# ОБРАБОТКА НАЖАТИЙ НА INLINE-КНОПКИ (ЛОГИКА 3 ШАГОВ)
# =====================================================================
def process_message_event(vk, event):
    try:
        obj = event.obj
        user_id = obj.user_id
        peer_id = obj.peer_id
        event_id = obj.event_id
        payload = json.loads(obj.payload)

        try:
            vk.messages.sendMessageEventAnswer(event_id=event_id, user_id=user_id, peer_id=peer_id)
        except: pass

        cmd = payload.get('cmd')

        if cmd == 'step1_done':
            # Пользователь нажал кнопку на 1 шаге. Отправляем 2 шаг.
            start_step2(vk, peer_id, user_id, event_id)

        elif cmd == 'step2_done':
            # Пользователь нажал кнопку на 2 шаге. Добавляем в очередь и пишем успех.
            row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
            if row:
                link, owner_id, item_id = row[0]
                
                db_exec("INSERT INTO queue (user_id, link, type, owner_id, item_id) VALUES (?, ?, 'post', ?, ?)", (user_id, link, owner_id, item_id))
                db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
                
                user_name = get_user_name(vk, user_id)
                success_text = (
                    f"👤 **{user_name}**, всё выполнено.\n"
                    f"⏳ Ждём вас через **5 публикаций**.\n"
                    f"🙏 Спасибо за Вашу активность.\n\n"
                    f"─────────────────────\n"
                    f"👇 Ваша ссылка добавлена в очередь:\n{link}"
                )
                send_msg(vk, peer_id, success_text, delete_after=360)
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
