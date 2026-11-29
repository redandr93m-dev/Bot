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

VIP_GROUP_ID = -233786967
PHOTO_OWNER_ID = -243802986
PHOTO_POST_ID = 1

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
# БАЗА ДАННЫХ
# =====================================================================
DB_LOCK = threading.Lock()
_PHOTO_CACHE = None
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
    db_exec('CREATE TABLE IF NOT EXISTS vip_links (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
    db_exec('CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)')
    db_exec('CREATE TABLE IF NOT EXISTS bans (user_id INTEGER PRIMARY KEY)')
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

def get_user_name(vk, user_id):
    """Получает ФИО пользователя по его ID (кеширует результат)"""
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
    except Exception as e:
        print(f"Ошибка получения имени {user_id}: {e}", flush=True)
    return f"id{user_id}"

def delete_msg(vk, peer_id, msg_id):
    """Удаляет сообщение по его ID"""
    try:
        vk.messages.delete(message_ids=msg_id, delete_for_all=True)
    except Exception as e:
        print(f"Ошибка удаления: {e}", flush=True)

def get_keyboard(is_admin=False):
    buttons = [
        [{"action": {"type": "text", "label": "💬 Наши чаты"}, "color": "primary"}],
        [{"action": {"type": "text", "label": "💎 Заказать VIP"}, "color": "positive"}],
        [{"action": {"type": "text", "label": "📜 Правила чата"}, "color": "secondary"}]
    ]
    if is_admin:
        buttons.insert(0, [{"action": {"type": "text", "label": "👑 Панель админа"}, "color": "negative"}])
    return json.dumps({"one_time": False, "buttons": buttons}, ensure_ascii=False)

def get_inline_keyboard(action_type="chats"):
    if action_type == "chats":
        buttons = [
            [{"action": {"type": "open_link", "link": CHAT_LINKS['repost'],    "label": "Репосты 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['like'],      "label": "Лайки 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['comment'],   "label": "Комментарии 15/5"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['subscribe'], "label": "Подписки 15/5"}}]
        ]
    elif action_type == "verify":
        buttons = [
            [{"action": {"type": "text", "label": "✅ Я всё выполнил(а)", "payload": json.dumps({"cmd": "verify_done"})}}]
        ]
    elif action_type == "admin":
        buttons = [
            [{"action": {"type": "text", "label": "Очистить очередь", "payload": json.dumps({"cmd": "clear_queue"})}}],
            [{"action": {"type": "open_link", "link": ADMIN_LINK, "label": "Связь с админом"}}]
        ]
    return json.dumps({"inline": True, "buttons": buttons}, ensure_ascii=False)

def get_photo_attachment(vk):
    global _PHOTO_CACHE
    if _PHOTO_CACHE is not None: return _PHOTO_CACHE
    try:
        res = vk.wall.getById(posts=f"{PHOTO_OWNER_ID}_{PHOTO_POST_ID}")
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
    except Exception as e:
        pass
    return None

def send_msg(vk, peer_id, text, keyboard=None, attachment=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard
        if attachment: kwargs['attachment'] = attachment
        return vk.messages.send(**kwargs)
    except Exception as e:
        print(f"Ошибка отправки сообщения: {e}", flush=True)

# =====================================================================
# ЛОГИКА ПРОВЕРКИ ССЫЛКИ (ЦЕПОЧКА)
# =====================================================================
def start_verification(vk, peer_id, user_id, link_text, owner_id, item_id, msg_id=None):
    """Запускает процесс проверки (имитация, так как API лайков закрыто)"""
    
    # 1. Удаляем сообщение пользователя с неверной ссылкой (если нужно)
    if msg_id:
        delete_msg(vk, peer_id, msg_id)

    # 2. Присылаем VIP-пост
    send_msg(vk, peer_id, "📌 **Шаг 1 из 2:** Поставьте лайк на наш обязательный VIP-пост ниже 👇")
    time.sleep(0.5)
    
    # Вставь сюда ссылку на твой VIP пост
    vip_post_link = "https://vk.com/wall-233786967_123" # ЗАМЕНИ НА СВОЙ
    send_msg(vk, peer_id, f"👉 {vip_post_link}")
    time.sleep(1)

    # 3. Просим проверить очередь (лайки подписчиков)
    queue_items = db_exec("SELECT link FROM queue ORDER BY id DESC LIMIT 5", fetch=True)
    if queue_items:
        send_msg(vk, peer_id, "📌 **Шаг 2 из 2:** Поставьте лайки на последние 5 постов из очереди:")
        time.sleep(0.5)
        q_text = ""
        for i, item in enumerate(queue_items, 1):
            q_text += f"{i}. {item[0]}\n"
        send_msg(vk, peer_id, q_text)
    else:
        send_msg(vk, peer_id, "📌 **Шаг 2 из 2:** Очередь пока пуста, пропускаем этот шаг.")
    
    time.sleep(1)
    
    # 4. Присылаем кнопку "Я всё выполнил"
    send_msg(vk, peer_id, "После того как поставите лайки, нажмите кнопку ниже, чтобы добавить вашу ссылку в очередь.", get_inline_keyboard("verify"))
    
    # Сохраняем данные в БД, чтобы потом добавить в очередь, когда нажмут кнопку
    db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,)) # Очищаем старое
    db_exec("CREATE TABLE IF NOT EXISTS verify_temp (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)")
    db_exec("INSERT INTO verify_temp (user_id, link, owner_id, item_id) VALUES (?, ?, ?, ?)", (user_id, link_text, owner_id, item_id))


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
        is_banned = check_is_banned(user_id)

        if not text: return

        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        if is_banned and not is_admin:
            send_msg(vk, peer_id, "⛔ Вы заблокированы в этом боте.")
            return

        is_chat = peer_id > 2000000000
        kb_user = None if is_chat else get_keyboard(is_admin)

        # --- КОНСОЛЬ АДМИНА ---
        if is_admin:
            if text.lower() in ['/admin', '👑 панель админа', 'админка']:
                admin_text = "👑 **Панель администратора**\n\n`/clear` `/queue` `/del ID` `/vip ссылка`\n`/add_admin ID` `/del_admin ID`\n`/ban ID` `/unban ID`"
                if is_chat: send_msg(vk, peer_id, admin_text)
                else: send_msg(vk, peer_id, admin_text, get_keyboard(True))
                return

            # ... (стандартные команды админа как в прошлом коде) ...
            elif text.lower() == '/queue':
                rows = db_exec("SELECT id, user_id, link FROM queue ORDER BY id DESC LIMIT 15", fetch=True)
                if not rows: send_msg(vk, peer_id, "Очередь пуста.", kb_user)
                else:
                    q_text = "📋 **Последние 15 ссылок:**\n\n"
                    for r in rows:
                        user_name = get_user_name(vk, r[1])
                        q_text += f"ID {r[0]} | {user_name}: {r[2][:30]}...\n"
                    send_msg(vk, peer_id, q_text, kb_user)
                return
            elif text.lower() == '/clear':
                db_exec("DELETE FROM queue")
                send_msg(vk, peer_id, "🧹 Очередь очищена!", kb_user); return
            elif text.lower().startswith('/del '):
                try:
                    q_id = int(text.split()[1])
                    db_exec("DELETE FROM queue WHERE id = ?", (q_id,))
                    send_msg(vk, peer_id, f"🗑️ Ссылка {q_id} удалена!", kb_user)
                except: send_msg(vk, peer_id, "Формат: /del 1", kb_user)
                return
            # ... и так далее для остальных админ команд ...

        # --- ПОЛЬЗОВАТЕЛЬСКИЕ КОМАНДЫ ---
        if text.lower() in ['/start', 'начать', 'привет']:
            photo = get_photo_attachment(vk)
            send_msg(vk, peer_id, WELCOME_TEXT, kb_user, photo)
            time.sleep(0.3)
            send_msg(vk, peer_id, "👇 Меню чатов:", get_inline_keyboard("chats"))
            return
        
        elif text.lower() in ['💬 наши чаты', 'чаты']:
            send_msg(vk, peer_id, "👇 Нажмите на кнопку ниже:", kb_user)
            time.sleep(0.3)
            send_msg(vk, peer_id, "Наши чаты:", get_inline_keyboard("chats"))
            return

        elif text.lower() in ['💎 заказать vip', 'заказать vip']:
            send_msg(vk, peer_id, f"💎 Пишите админу:\n👉 {ADMIN_LINK}", kb_user)
            return

        # --- ДОБАВЛЕНИЕ ССЫЛКИ (ЗАПУСК ПРОВЕРКИ) ---
        m = re.search(r'wall(-?\d+)_(\d+)', text)
        if m:
            owner_id, item_id = int(m.group(1)), int(m.group(2))
            
            # Проверка, не превышен ли лимит очереди (15)
            count_queue = db_exec("SELECT COUNT(*) FROM queue", fetch=True)[0][0]
            if count_queue >= 15:
                send_msg(vk, peer_id, "❌ Очередь переполнена (макс 15).", kb_user); return
                
            count_user = db_exec("SELECT COUNT(*) FROM queue WHERE user_id = ?", (user_id,), fetch=True)[0][0]
            if count_user > 0:
                send_msg(vk, peer_id, "❌ Вы уже добавляли ссылку. Дождитесь, пока её удалят.", kb_user); return

            # Запускаем красивую цепочку проверки
            start_verification(vk, peer_id, user_id, text, owner_id, item_id, msg_id)
            return

        # --- ЕСЛИ ССЫЛКА НЕВЕРНАЯ ---
        if 'vk.com/' in text or 'vk.ru/' in text:
            delete_msg(vk, peer_id, msg_id) # Удаляем сообщение с плохой ссылкой
            send_msg(vk, peer_id, "❌ Нужна ссылка на конкретный пост (например, vk.com/wall-123_456), а не на профиль.", kb_user)
            return

        send_msg(vk, peer_id, "Хаген вас не понял. Напишите /start.", kb_user)

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)


# =====================================================================
# ОБРАБОТКА НАЖАТИЙ НА INLINE-КНОПКИ (Я ВЫПОЛНИЛ)
# =====================================================================
def process_message_event(vk, event):
    try:
        obj = event.obj
        user_id = obj.user_id
        peer_id = obj.peer_id
        event_id = obj.event_id
        payload_str = obj.payload
        
        payload = json.loads(payload_str)
        cmd = payload.get('cmd')

        # Подтверждаем нажатие кнопки (чтобы убрать часики)
        try:
            vk.messages.sendMessageEventAnswer(event_id=event_id, user_id=user_id, peer_id=peer_id)
        except: pass

        if cmd == 'verify_done':
            # Достаем ссылку из временного хранилища
            row = db_exec("SELECT link, owner_id, item_id FROM verify_temp WHERE user_id = ?", (user_id,), fetch=True)
            if row:
                link, owner_id, item_id = row[0]
                
                # Добавляем в очередь
                db_exec("INSERT INTO queue (user_id, link, type, owner_id, item_id) VALUES (?, ?, 'post', ?, ?)", (user_id, link, owner_id, item_id))
                db_exec("DELETE FROM verify_temp WHERE user_id = ?", (user_id,))
                
                # Красивое сообщение
                user_name = get_user_name(vk, user_id)
                success_text = (
                    f"✨ **Задание выполнено, {user_name}!** ✨\n"
                    "─────────────────────\n\n"
                    "✅ Ваша ссылка успешно добавлена в очередь.\n\n"
                    f"📅 Ожидайте свою публикацию через **5 ссылок**.\n\n"
                    "👇 Ждем вашу публикацию по ссылке ниже:"
                )
                send_msg(vk, peer_id, success_text)
                time.sleep(0.5)
                send_msg(vk, peer_id, link)
            else:
                send_msg(vk, peer_id, "⚠️ Сессия истекла или ссылка не найдена. Пожалуйста, отправьте ссылку заново.")

    except Exception as e:
        print(f"ОШИБКА EVENT: {e}", flush=True)

def main():
    print("=== ЗАПУСК БОТА ===", flush=True)
    if VK_TOKEN == 'ТОКЕН_БОТА':
        return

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
            print(f"!!! ОШИБКА LONG POLL: {e}. Переподключение через 5 сек... !!!", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
