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

# ГЛАВНЫЙ АДМИН (ТВОЙ ID)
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
    db_exec('CREATE TABLE IF NOT EXISTS bans (user_id INTEGER PRIMARY KEY)') # Таблица для банов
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
    # Если это админ, первая кнопка - Админка, иначе - Наши чаты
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
        print(f"Ошибка получения фото: {e}", flush=True)
    return None

def send_msg(vk, peer_id, text, keyboard=None, attachment=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard
        if attachment: kwargs['attachment'] = attachment
        vk.messages.send(**kwargs)
    except Exception as e:
        print(f"Ошибка отправки сообщения: {e}", flush=True)

def get_chat_type(vk, peer_id):
    try:
        res = vk.messages.getConversationsById(peer_ids=peer_id)
        if res and 'items' in res:
            title = res['items'][0].get('chat_settings', {}).get('title', '').lower()
            print(f"ЧАТ: {peer_id} | НАЗВАНИЕ: {title}", flush=True)
            if 'репост' in title: return 'repost'
            if 'лайк' in title: return 'like'
            if 'коммент' in title: return 'comment'
            if 'подписк' in title: return 'subscribe'
    except Exception as e:
        print(f"Ошибка получения названия чата {peer_id}: {e}", flush=True)
    return None

# =====================================================================
# ОБРАБОТКА СООБЩЕНИЙ
# =====================================================================
def process_message(vk, event):
    try:
        msg = event.obj.message
        peer_id = msg['peer_id']
        user_id = msg['from_id']
        text = msg.get('text', '').strip()
        
        is_admin = check_is_admin(user_id)
        is_banned = check_is_banned(user_id)

        if not text: return

        # Очистка от упоминаний
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        # Проверка на бан
        if is_banned and not is_admin:
            send_msg(vk, peer_id, "⛔ Вы заблокированы в этом боте.")
            return

        is_chat = peer_id > 2000000000
        
        # ВАЖНО: В чатах мы не отправляем обычную клавиатуру, только в личке
        kb_user = None if is_chat else get_keyboard(is_admin)

        # --- КОНСОЛЬ АДМИНА ---
        if is_admin:
            # Кнопка "Панель админа" или команда /admin
            if text.lower() in ['/admin', '👑 панель админа', 'админка']:
                admin_text = (
                    "👑 **Панель администратора**\n\n"
                    "**Управление очередью:**\n"
                    "`/clear` — Очистить очередь\n"
                    "`/del 1` — Удалить ссылку\n"
                    "`/vip ссылка` — Добавить VIP\n"
                    "`/queue` — Посмотреть очередь\n\n"
                    "**Управление админами:**\n"
                    "`/admins` — Список админов\n"
                    "`/add_admin ID` — Добавить админа\n"
                    "`/del_admin ID` — Удалить админа\n\n"
                    "**Управление блокировками:**\n"
                    "`/ban ID` — Забанить\n"
                    "`/unban ID` — Разбанить"
                )
                if is_chat:
                    send_msg(vk, peer_id, admin_text)
                    send_msg(vk, peer_id, "Действия:", get_inline_keyboard("admin"))
                else:
                    send_msg(vk, peer_id, admin_text, get_keyboard(True))
                return

            elif text.lower() == '/clear':
                db_exec("DELETE FROM queue")
                send_msg(vk, peer_id, "🧹 Очередь очищена!", kb_user); return
                
            elif text.lower() == '/queue':
                rows = db_exec("SELECT id, user_id, link FROM queue ORDER BY id DESC LIMIT 10", fetch=True)
                if not rows:
                    send_msg(vk, peer_id, "Очередь пуста.", kb_user)
                else:
                    q_text = "📋 **Последние 10 ссылок:**\n\n"
                    for r in rows:
                        q_text += f"ID {r[0]} | от id{r[1]}: {r[2][:30]}...\n"
                    send_msg(vk, peer_id, q_text, kb_user)
                return

            elif text.lower().startswith('/del '):
                try:
                    q_id = int(text.split()[1])
                    db_exec("DELETE FROM queue WHERE id = ?", (q_id,))
                    send_msg(vk, peer_id, f"🗑️ Ссылка {q_id} удалена!", kb_user)
                except: 
                    send_msg(vk, peer_id, "Ошибка. Формат: /del 1", kb_user)
                return

            elif text.lower().startswith('/vip '):
                m = re.search(r'wall(-?\d+)_(\d+)', text)
                if not m:
                    send_msg(vk, peer_id, "Ошибка. Формат: /vip https://vk.com/wall-123_456", kb_user); return
                v_owner, v_item = int(m.group(1)), int(m.group(2))
                db_exec("INSERT INTO vip_links (link, type, owner_id, item_id) VALUES (?, 'post', ?, ?)", (text.split(maxsplit=1)[1], v_owner, v_item))
                send_msg(vk, peer_id, f"✅ VIP добавлен: wall{v_owner}_{v_item}", kb_user)
                return

            # --- УПРАВЛЕНИЕ АДМИНАМИ ---
            elif text.lower() == '/admins':
                rows = db_exec("SELECT user_id FROM admins", fetch=True)
                admin_list = f"Главный: id{ADMIN_ID}\n"
                for r in rows:
                    admin_list += f"Админ: id{r[0]}\n"
                send_msg(vk, peer_id, f"👑 **Список админов:**\n\n{admin_list}", kb_user)
                return

            elif text.lower().startswith('/add_admin '):
                try:
                    new_admin = int(text.split()[1])
                    db_exec("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (new_admin,))
                    send_msg(vk, peer_id, f"✅ Пользователь id{new_admin} теперь админ!", kb_user)
                except: send_msg(vk, peer_id, "Ошибка. Формат: /add_admin 123456", kb_user)
                return

            elif text.lower().startswith('/del_admin '):
                try:
                    del_admin = int(text.split()[1])
                    db_exec("DELETE FROM admins WHERE user_id = ?", (del_admin,))
                    send_msg(vk, peer_id, f"❌ Пользователь id{del_admin} больше не админ!", kb_user)
                except: send_msg(vk, peer_id, "Ошибка. Формат: /del_admin 123456", kb_user)
                return

            # --- УПРАВЛЕНИЕ БАНАМИ ---
            elif text.lower().startswith('/ban '):
                try:
                    ban_id = int(text.split()[1])
                    db_exec("INSERT OR IGNORE INTO bans (user_id) VALUES (?)", (ban_id,))
                    send_msg(vk, peer_id, f"⛔ Пользователь id{ban_id} забанен!", kb_user)
                except: send_msg(vk, peer_id, "Ошибка. Формат: /ban 123456", kb_user)
                return

            elif text.lower().startswith('/unban '):
                try:
                    unban_id = int(text.split()[1])
                    db_exec("DELETE FROM bans WHERE user_id = ?", (unban_id,))
                    send_msg(vk, peer_id, f"✅ Пользователь id{unban_id} разбанен!", kb_user)
                except: send_msg(vk, peer_id, "Ошибка. Формат: /unban 123456", kb_user)
                return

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

        elif text.lower() in ['📜 правила чата', 'правила чата']:
            if not is_chat:
                for key in ('repost', 'like', 'comment', 'subscribe'):
                    send_msg(vk, peer_id, RULES_TEXTS[key], kb_user)
                    time.sleep(0.3)
            else:
                chat_type = get_chat_type(vk, peer_id)
                if chat_type:
                    send_msg(vk, peer_id, RULES_TEXTS[chat_type])
                else:
                    send_msg(vk, peer_id, "Не удалось определить тип этого чата.")
            return

        # --- ДОБАВЛЕНИЕ ССЫЛКИ ---
        m = re.search(r'wall(-?\d+)_(\d+)', text)
        if m:
            typ, owner_id, item_id = 'post', int(m.group(1)), int(m.group(2))
            
            count_queue = db_exec("SELECT COUNT(*) FROM queue", fetch=True)[0][0]
            if count_queue >= 20:
                send_msg(vk, peer_id, "❌ Очередь переполнена (макс 20).", kb_user); return
                
            count_user = db_exec("SELECT COUNT(*) FROM queue WHERE user_id = ?", (user_id,), fetch=True)[0][0]
            if count_user > 0:
                send_msg(vk, peer_id, "❌ Вы уже добавляли ссылку. Дождитесь, пока её удалят.", kb_user); return

            db_exec("INSERT INTO queue (user_id, link, type, owner_id, item_id) VALUES (?, ?, ?, ?, ?)", (user_id, text, typ, owner_id, item_id))
            send_msg(vk, peer_id, "✅ Ссылка успешно добавлена в очередь!", kb_user)
            return

        # Если бот не понял команду (и это не админ)
        send_msg(vk, peer_id, "Хаген вас не понял. Напишите /start.", kb_user)

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)

def main():
    print("=== ЗАПУСК БОТА ===", flush=True)
    if VK_TOKEN == 'ТОКЕН_БОТА':
        print("!!! ВНИМАНИЕ: Установите переменную окружения VK_TOKEN !!!", flush=True)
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
                    
        except Exception as e:
            print(f"!!! ОШИБКА LONG POLL: {e}. Переподключение через 5 сек... !!!", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
