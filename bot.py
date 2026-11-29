import os
import json
import sqlite3
import re
import time
import threading
import random
import vk_api
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

# === НАСТРОЙКИ ===
TOKEN = os.environ.get('VK_TOKEN')
GROUP_ID = os.environ.get('VK_GROUP_ID')
ADMIN_ID = os.environ.get('ADMIN_ID')

if not TOKEN: TOKEN = "ВАШ_ТОКЕН_СЮДА"
if not GROUP_ID: GROUP_ID = 243802986
if not ADMIN_ID: ADMIN_ID = 0

DB_PATH = 'bot.db'

ADMIN_LINK = "https://vk.ru/id1120837312"
CHAT_LINKS = {
    'repost':    'https://vk.me/join/evWhAZ9AdOeigGaos2k8fA3AztQDN2GOmH0=',
    'like':      'https://vk.me/join/Dd64k8A5XX5T_MqqGyKt5sKGObREt1bkFcU=',
    'comment':   'https://vk.me/join/gdzLngTPEUkoJm7Uh8YWrAOIgKw7n3oNOIw=',
    'subscribe': 'https://vk.me/join/4zbXtPN51HAI5D3esLz7U3cgikuWoTQ6W74=',
}

RULES_TEXTS = {
    'repost': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐏𝐄𝝥𝐎𝐂𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно репостим посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим репостнуть обязательные VIP─посты.\n\nОт количества репостов Ваших постов зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'like': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐋𝐀𝐘𝐊-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно лайкаем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим поставить лайк на обязательные VIP─посты.\n\nОт количества лайков на Ваших постах зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'comment': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐂𝐎𝐌𝐌𝐄𝐍𝐓-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно комментируем посты друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим прокомментировать обязательные VIP─посты.\n\nОт количества комментариев под Вашими постами зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
    'subscribe': f"ᅠᅠᅠᅠᅠᅠᅠ  Вы в 𝐒𝐔𝐁𝐒𝐂𝐑𝐈𝐁𝐄-Ч𝐀𝐓𝐄 ᅠᅠᅠᅠᅠᅠᅠ\n─────────────────────\n\nЗдесь мы взаимно подписываемся на сообщества друг друга.\nУчастие в ленте чата — Бесплатное✌\n\nВзамен мы просим подписаться на обязательные VIP─сообщества.\n\nОт количества подписчиков Вашего сообщества зависит охват поста и показы его в «Умной» ленте новостей, и как следствие — популярность и активность под постом.\n👇🏻👇🏻\n\nПРАВИЛА:\n───────\nРаботаем 15 через 5 + отработка VIP\nВ чате работает бот и контролирует все процессы.\nПо услуге VIP писать в личку админу: {ADMIN_LINK}",
}

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('CREATE TABLE IF NOT EXISTS queue (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS vip_links (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
    c.execute('CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

init_db()

def check_is_admin(user_id):
    if str(user_id) == str(ADMIN_ID): return True
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    c.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id,))
    row = c.fetchone(); conn.close()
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

def send_message(vk, peer_id, text, keyboard=None, is_inline=False):
    # Генерируем уникальный random_id для каждого сообщения
    rid = random.randint(1, 2147483647)
    try:
        if keyboard:
            vk.messages.send(peer_id=peer_id, message=text, keyboard=keyboard, random_id=rid)
        else:
            vk.messages.send(peer_id=peer_id, message=text, random_id=rid)
    except Exception as e:
        print(f"Ошибка отправки сообщения: {e}")

def process_message(vk, event):
    try:
        message = event.obj.message
        peer_id = message['peer_id']
        user_id = message['from_id']
        text = message.get('text', '').strip()
        is_admin = check_is_admin(user_id)
        
        print(f"DEBUG: Пришло сообщение: '{text}' от {user_id}")
        
        if not text: return

        # --- АДМИНКА ---
        if is_admin:
            if text.lower() == '/clear':
                conn = sqlite3.connect(DB_PATH); c = conn.cursor(); c.execute("DELETE FROM queue"); conn.commit(); conn.close()
                send_message(vk, peer_id, "🧹 Очередь очищена!", get_keyboard(True))
                return
            elif text.lower() in ['👑 админка', '/admin']:
                help_text = "👑 **Админка**\n\n`/clear` - очистить\n`/queue` - очередь"
                send_message(vk, peer_id, help_text, get_keyboard(True))
                return

        # --- ПОЛЬЗОВАТЕЛЬСКИЕ КОМАНДЫ ---
        if text.lower() in ['/start', 'начать', 'привет', '📜 правила']:
            help_text = "🪷 **Привет!**\n\nОтправьте ссылку на пост ВК. Чтобы добавить её, лайкните VIP-посты и последнюю ссылку в очереди."
            send_message(vk, peer_id, help_text, get_keyboard(is_admin))
            time.sleep(0.3)
            send_message(vk, peer_id, "👇 Наши чаты:", get_inline_keyboard())
            return
        
        elif text.lower() in ['💬 наши чаты', 'наши чаты', 'чаты']:
            send_message(vk, peer_id, "👇 Нажмите на кнопку ниже:", get_keyboard(is_admin))
            time.sleep(0.3)
            send_message(vk, peer_id, "Наши чаты:", get_inline_keyboard())
            return

        elif text.lower() in ['💎 заказать vip', 'заказать vip']:
            send_message(vk, peer_id, f"💎 Пишите админу:\n👉 {ADMIN_LINK}", get_keyboard(is_admin))
            return

        elif text.lower() in ['📜 правила чата', 'правила чата']:
            for key in ('repost', 'like', 'comment', 'subscribe'):
                send_message(vk, peer_id, RULES_TEXTS[key], get_keyboard(is_admin))
                time.sleep(0.3)
            return

        send_message(vk, peer_id, "Хаген вас не понял. Используйте кнопки.", get_keyboard(is_admin))

    except Exception as e:
        print(f"КРИТИЧЕСКАЯ ОШИБКА В ОБРАБОТКЕ: {e}")

def main():
    print("Запуск бота...")
    vk_session = vk_api.VkApi(token=TOKEN)
    vk = vk_session.get_api()
    longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
    
    print("Бот успешно запущен и слушает сообщения!")
    
    for event in longpoll.listen():
        if event.type == VkBotEventType.MESSAGE_NEW:
            threading.Thread(target=process_message, args=(vk, event), daemon=True).start()

if __name__ == '__main__':
    main()
