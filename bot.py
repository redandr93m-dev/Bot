import os
import vk_api
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

TOKEN = os.environ.get('VK_TOKEN')
GROUP_ID = os.environ.get('VK_GROUP_ID')

def main():
    if not TOKEN or not GROUP_ID:
        print("Ошибка: не заданы VK_TOKEN или VK_GROUP_ID")
        return

    vk_session = vk_api.VkApi(token=TOKEN)
    vk = vk_session.get_api()
    longpoll = VkBotLongPoll(vk_session, group_id=GROUP_ID)

    print("Бот-эхо запущен!")

    for event in longpoll.listen():
        if event.type == VkBotEventType.MESSAGE_NEW:
            msg_text = event.obj.message['text']
            peer_id = event.obj.message['peer_id']

            vk.messages.send(
                peer_id=peer_id,
                message=f"Ты написал: {msg_text}",
                random_id=0
            )

if __name__ == '__main__':
    main()
