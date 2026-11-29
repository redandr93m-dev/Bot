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
# НАСТРОЙКИ (Берутся из переменных окружения Amvera)
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = int(os.environ.get('ADMIN_ID', 1120837312))

VIP_GROUP_ID = -233786967
PHOTO_OWNER_ID = -243802986
PHOTO_POST_ID = 1

DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'

ADMIN_LINK = "https://vk.ru/id1120837312"

# ОБНОВЛЕННЫЕ ССЫЛКИ
CHAT_LINKS = {
    'repost':    'https://vk.me/join/evWhAZ9AdOeigGaos2k8fA3AztQDN2GOmH0=',
    'like':      'https://vk.me/join/UW35v3jCs6dasYzmlrFa_GEdose/J1husB8=',
    'comment':   'https://vk.me/join/sVMYfpIqBtVw93yOPcNI5gGryRGonXBELAs=',
    'subscribe': 'https://vk.me/join/DkSp0OI6bsELNmstK_UBibN10KGmbGrSaio=',
}

# =====================================================================
# ВАЖНО: ВПИШИ СЮДА ID БЕСЕД (peer_id)
# =====================================================================
# Чтобы узнать ID: напиши боту в чате команду /start и посмотри логи на Amvera.
# ID всегда начинается с 2000000...
CHAT_IDS = {
    'repost':    2000000001, # Вставь сюда реальный ID чата Репостов
    'like':      2000000002, # Вставь сюда реальный ID чата Лайков
    'comment':   2000000003, # Вставь сюда реальный ID чата Комментариев
    'subscribe': 2000000004, # Вставь сюда реальный ID чата Подписок
}

RULES_TEXTS = {
    'repost': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐏𝐄𝝥𝐎𝐂𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно репостим посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим репостнуть обязательные VIP─посты.\n\nОт количества репостов Ваших постов зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'like': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐋𝐀𝐘𝐊-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно лайкаем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим поставить лайк на обязательные VIP─посты.\n\nОт количества лайков на Ваших постах зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'comment': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐂𝐎𝐌𝐌𝐄𝐍𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно комментируем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим прокомментировать обязательные VIP─посты.\n\nОт количества комментариев под Вашими постами зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'subscribe': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐒𝐔𝐁𝐒𝐂𝐑𝐈𝐁𝐄-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно подписываемся на сообщества друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим подписаться на обязательные VIP─сообщества.\n\nОт количества подписчиков Вашего сообщества зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
}

# =====================================================================
# БАЗА ДАННЫХ И БЛОКИРОВКИ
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
    print("=== БАЗА ДАННЫХ ИНИЦИАЛИЗИРОВАНА ===", flush=True)

init_db()

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================================
def check_is_admin(user_id):
    if str(user_id) == str(ADMIN_ID): return True
    row = db_exec("SELECT 1 FROM admins WHERE user_id = ?", (user_id,), fetch=True)
    return bool(row)

def get_keyboard(is_admin=False):
    buttons = [
        [{"action": {"type": "text", "label": "💬 Наши чаты"}, "color": "primary"}],
        [{"action": {"type": "text", "label": "💎 Заказать VIP"}, "color": "positive"}],
        [{"action": {"type": "text", "label": "📜 Правила чата"}, "color": "secondary"}]
    ]
    if is_admin:
        buttons.append([{"action": {"type": "text", "label": "👑 Админка"}, "color": "negative"}])
    return json.dumps({"one_time": False, "buttons": buttons}, ensure_ascii=False)

def get_inline_keyboard():
    inline_kb = {
        "inline": True,
        "buttons": [
            [{"action": {"type": "open_link", "link": CHAT_LINKS['repost'],    "label": "Репосты 15/5 | Хаген"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['like'],      "label": "Лайки 15/5 | Хаген"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['comment'],   "label": "Комментарии 15/5 | Хаген"}}],
            [{"action": {"type": "open_link", "link": CHAT_LINKS['subscribe'], "label": "Подписки 15/5 | Хаген"}}]
        ]
    }
    return json.dumps(inline_kb, ensure_ascii=False)

def get_photo_attachment(vk):
    global _PHOTO_CACHE
    if _PHOTO_CACHE is not None:
        return _PHOTO_CACHE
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

        if not text: return

        # Очистка от упоминаний
        text = re.sub(r'^\[club\d+\|.*?\]\s*', '', text).strip()
        text = re.sub(r'^@club\d+\s*', '', text).strip()

        is_chat = peer_id > 2000000000
        kb_user = None if is_chat else get_keyboard(is_admin)
        kb_admin = None if is_chat else get_keyboard(True)

        # --- ЛОГИРОВАНИЕ ID ЧАТА (поможет тебе узнать ID бесед) ---
        if is_chat:
            print(f"CHAT_ID: {peer_id} | Текст: {text}", flush=True)

        # --- АДМИНКА ---
        if is_admin:
            if text.lower() == '/clear':
                db_exec("DELETE FROM queue")
                send_msg(vk, peer_id, "🧹 Очередь очищена!", kb_admin); return
            elif text.lower().startswith('/del '):
                try:
                    q_id = int(text.split()[1])
                    db_exec("DELETE FROM queue WHERE id = ?", (q_id,))
                    send_msg(vk, peer_id, f"🗑️ Ссылка {q_id} удалена!", kb_admin)
                except: send_msg(vk, peer_id, "Ошибка. Формат: /del 1", kb_admin)
                return
            elif text.lower().startswith('/vip '):
                m = re.search(r'wall(-?\d+)_(\d+)', text)
                if not m:
                    send_msg(vk, peer_id, "Ошибка. Формат: /vip https://vk.com/wall-123_456", kb_admin); return
                v_owner, v_item = int(m.group(1)), int(m.group(2))
                db_exec("INSERT INTO vip_links (link, type, owner_id, item_id) VALUES (?, 'post', ?, ?)", (text.split(maxsplit=1)[1], v_owner, v_item))
                send_msg(vk, peer_id, f"✅ VIP добавлен: wall{v_owner}_{v_item}", kb_admin)
                return
            elif text.lower() in ['👑 админка', '/admin']:
                help_text = "👑 **Админка**\n\n`/clear` - очистить\n`/del ID` - удалить\n`/vip ссылка` - добавить VIP\n`/queue` - очередь"
                send_msg(vk, peer_id, help_text, kb_admin); return

        # --- ПОЛЬЗОВАТЕЛЬСКИЕ КОМАНДЫ ---
        if text.lower() in ['/start', 'начать', 'привет']:
            help_text = "🪷 **Привет!**\n\nОтправьте боту ссылку на пост ВК, чтобы добавить её в очередь."
            photo = get_photo_attachment(vk)
            send_msg(vk, peer_id, help_text, kb_user, photo)
            time.sleep(0.3)
            send_msg(vk, peer_id, "👇 Наши чаты:", get_inline_keyboard())
            return
        
        elif text.lower() in ['💬 наши чаты', 'чаты']:
            send_msg(vk, peer_id, "👇 Нажмите на кнопку ниже:", kb_user)
            time.sleep(0.3)
            send_msg(vk, peer_id, "Наши чаты:", get_inline_keyboard())
            return

        elif text.lower() in ['💎 заказать vip', 'заказать vip']:
            send_msg(vk, peer_id, f"💎 Пишите админу:\n👉 {ADMIN_LINK}", kb_user)
            return

        # --- УМНЫЕ ПРАВИЛА ---
        elif text.lower() in ['📜 правила чата', 'правила чата']:
            kb_rules = None if is_chat else get_keyboard(is_admin)
            
            # Если пишут в личку — отправляем все 4 правила
            if not is_chat:
                for key in ('repost', 'like', 'comment', 'subscribe'):
                    send_msg(vk, peer_id, RULES_TEXTS[key], kb_rules)
                    time.sleep(0.3)
            else:
                # Если пишут в чат — определяем, в какой именно
                chat_type = None
                for c_type, c_id in CHAT_IDS.items():
                    if c_id == peer_id:
                        chat_type = c_type
                        break
                
                if chat_type:
                    # Нашли чат в списке — шлем только его правила
                    send_msg(vk, peer_id, RULES_TEXTS[chat_type], kb_rules)
                else:
                    # Если ID чата нет в списке CHAT_IDS — шлем сообщение с просьбой настроить
                    print(f"ВНИМАНИЕ: Пришло сообщение из неизвестного чата {peer_id}. Добавь его в CHAT_IDS.", flush=True)
                    send_msg(vk, peer_id, "Этот чат не настроен в боте. Добавьте ID в CHAT_IDS.", kb_rules)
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

        send_msg(vk, peer_id, "Хаген вас не понял. Используйте кнопки внизу экрана (если они есть) или напишите /start.", kb_user)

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
