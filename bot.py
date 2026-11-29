import vk_api
import random
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

# Ваши данные
TOKEN = 'vk1.a.-miXnjXvLayTUbyyM0kvOUIkYzMihnrxROQVugARKmQm4UbcsijhZvgdulN0bGUbkat-ctjXqK8Ii5CTpBpMtqKHOgwxO02O_JMu_Sa3LwVpVfltVYMkX9-8xxApn4SLWAT1JrsMDv9Bjba4OswnhA8fy_VxDdxXw6rctXXMIHJS9tURyExDkrwYJUsJjLjLVhuzYAI8zwaiETNXLO5rFw'
GROUP_ID = 243802986

def main():
    print("=== ЗАПУСК БОТА ===", flush=True)
    
    try:
        vk_session = vk_api.VkApi(token=TOKEN)
        longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)
        vk = vk_session.get_api()
        print("=== УСПЕШНО ПОДКЛЮЧЕНО К LONG POLL ===", flush=True)
    except Exception as e:
        print(f"!!! ОШИБКА ПОДКЛЮЧЕНИЯ: {e} !!!", flush=True)
        return

    print("Бот слушает сообщения...", flush=True)

    # Основной цикл
    for event in longpoll.listen():
        # Печатаем ЛЮБОЕ событие, чтобы знать, что связь есть
        print(f"ПРИШЛО СОБЫТИЕ: {event.type}", flush=True)
        
        if event.type == VkBotEventType.MESSAGE_NEW:
            try:
                peer_id = event.obj.message['peer_id']
                text = event.obj.message['text']
                print(f"ПОЛУЧЕНО СООБЩЕНИЕ: '{text}'", flush=True)
                
                # Отправляем ответ с уникальным random_id
                vk.messages.send(
                    peer_id=peer_id,
                    message=f"Эхо: {text}",
                    random_id=random.randint(1, 2147483647)
                )
                print("ОТВЕТ ОТПРАВЛЕН!", flush=True)
            except Exception as e:
                print(f"ОШИБКА ПРИ ОТПРАВКЕ: {e}", flush=True)

if __name__ == '__main__':
    main()
