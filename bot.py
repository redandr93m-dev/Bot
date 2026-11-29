import os
import json
import sqlite3
import time
import threading
import random
import vk_api
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

# ==========================================
# ВАШИ ДАННЫЕ
# ==========================================
TOKEN = 'vk1.a.-miXnjXvLayTUbyyM0kvOUIkYzMihnrxROQVugARKmQm4UbcsijhZvgdulN0bGUbkat-ctjXqK8Ii5CTpBpMtqKHOgwxO02O_JMu_Sa3LwVpVfltVYMkX9-8xxApn4SLWAT1JrsMDv9Bjba4OswnhA8fy_VxDdxXw6rctXXMIHJS9tURyExDkrwYJUsJjLjLVhuzYAI8zwaiETNXLO5rFw'
GROUP_ID = 243802986
ADMIN_ID = 0 

DB_PATH = '/tmp/bot.db'

ADMIN_LINK = "https://vk.ru/id1120837312"
CHAT_LINKS = {
    'repost':    'https://vk.me/join/evWhAZ9AdOeigGaos2k8fA3AztQDN2GOmH0=',
    'like':      'https://vk.me/join/Dd64k8A5XX5T_MqqGyKt5sKGObREt1bkFcU=',
    'comment':   'https://vk.me/join/gdzLngTPEUkoJm7Uh8YWrAOIgKw7n3oNOIw=',
    'subscribe': 'https://vk.me/join/4zbXtPN51HAI5D3esLz7U3cgikuWoTQ6W74=',
}

def get_keyboard():
    buttons = [
        [{"action": {"type": "text", "label": "💬 Наши чаты"}, "color": "primary"}],
        [{"action": {"type": "text", "label": "💎 Заказать VIP"}, "color": "positive"}],
        [{"action": {"type": "text", "label": "📜 Правила чата"}, "color": "secondary"}]
    ]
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

def send_message(vk, peer_id, text, keyboard=None):
    rid = random.randint(1, 2147483647)
    try:
        if keyboard:
            vk.messages.send(peer_id=peer_id, message=text, keyboard=keyboard, random_id=rid)
        else:
            vk.messages.send(peer_id=peer_id, message=text, random_id=rid)
    except Exception as e:
        print(f"ОШИБКА ОТПРАВКИ: {e}", flush=True)

def process_message(vk, event):
    try:
        message = event.obj.message
        peer_id = message['peer_id']
        text = message.get('text', '').strip()
        
        print(f"ПОЛУЧЕНО: '{text}'", flush=True)
        
        if not text: return

        if text.lower() in ['/start', 'начать', 'привет']:
            help_text = "🪷 **Привет!**\n\nОтправьте ссылку на пост ВК."
            send_message(vk, peer_id, help_text, get_keyboard())
            time.sleep(0.3)
            send_message(vk, peer_id, "👇 Наши чаты:", get_inline_keyboard())
            return
        
        elif text.lower() in ['💬 наши чаты', 'чаты']:
            send_message(vk, peer_id, "👇 Нажмите на кнопку ниже:", get_keyboard())
            time.sleep(0.3)
            send_message(vk, peer_id, "Наши чаты:", get_inline_keyboard())
            return

        elif text.lower() in ['💎 заказать vip', 'заказать vip']:
            send_message(vk, peer_id, f"💎 Пишите админу:\n👉 {ADMIN_LINK}", get_keyboard())
            return

        send_message(vk, peer_id, "Используйте кнопки внизу экрана.", get_keyboard())

    except Exception as e:
        print(f"ОШИБКА ПРИ ОБРАБОТКЕ: {e}", flush=True)

def main():
    print("=== ЗАПУСК БОТА ===", flush=True)
    
    try:
        vk_session = vk_api.VkApi(token=TOKEN)
        vk = vk_session.get_api()
        longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
        print("=== УСПЕШНО ПОДКЛЮЧЕНО К LONG POLL ===", flush=True)
    except Exception as e:
        print(f"!!! ОШИБКА ПОДКЛЮЧЕНИЯ: {e} !!!", flush=True)
        return

    print("Бот слушает сообщения...", flush=True)
    for event in longpoll.listen():
        if event.type == VkBotEventType.MESSAGE_NEW:
            threading.Thread(target=process_message, args=(vk, event), daemon=True).start()

if __name__ == '__main__':
    main()
