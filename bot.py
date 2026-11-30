import os
import vk_api
import time
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))

def main():
    if not VK_TOKEN:
        print("❌ ОШИБКА: Нет VK_TOKEN в переменных окружения!", flush=True)
        return

    vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
    vk = vk_session.get_api()
    
    print("=== БЕЗОПАСНЫЙ РЕЖИМ: СЛУШАЮ ВСЕ ЧАТЫ ===", flush=True)
    print("Инструкция: Напишите любое сообщение в НОВОЙ беседе, где есть бот.", flush=True)
    
    while True:
        try:
            longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    msg = event.obj.message
                    peer_id = msg['peer_id']
                    text = msg.get('text', '')
                    from_id = msg['from_id']
                    
                    # Выводим ID в логи
                    print(f"========================================", flush=True)
                    print(f"!!! ПОЙМАНО СООБЩЕНИЕ !!!", flush=True)
                    print(f"PEER_ID (ID Беседы): {peer_id}", flush=True)
                    print(f"ОТ КОГО: {from_id}", flush=True)
                    print(f"ТЕКСТ: {text}", flush=True)
                    print(f"========================================", flush=True)
                    
        except Exception as e:
            print(f"ОШИБКА LONGPOLL: {e}", flush=True)
            time.sleep(5)

if __name__ == '__main__':
    main()
