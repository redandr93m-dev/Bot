import os
import vk_api
import time

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN')
INVITE_LINK = "rJDuS4jvI3O1lL1W2Tj7fZ4tEdgDq4bHqjU=" # Ваша ссылка (без https://vk.me/join/)

def main():
    if not VK_TOKEN:
        print("❌ ОШИБКА: Нет VK_TOKEN в переменных!", flush=True)
        return

    print("=== ПОПЫТКА ВСТУПИТЬ В БЕСЕДУ ЧЕРЕЗ БОТА ===", flush=True)

    try:
        # Подключаемся от имени сообщества (бота)
        vk_session = vk_api.VkApi(token=VK_TOKEN, api_version='5.199')
        vk = vk_session.get_api()
        
        # Метод для вступления в чат по ссылке-приглашению
        # vk_api обертка, поэтому передаем link как есть
        response = vk.messages.joinChatByInviteLink(link=INVITE_LINK)
        
        print(f"✅ БОТ УСПЕШНО ВСТУПИЛ В БЕСЕДУ!", flush=True)
        print(f"ID БЕСЕДЫ (chat_id): {response}", flush=True)
        
        print("Теперь напишите любое сообщение в этой беседе, чтобы бот зафиксировал peer_id.", flush=True)
        
    except vk_api.exceptions.ApiError as e:
        if e.code == 9:
            print(f"❌ ОШИБКА ВК: Flood Control. ВК временно заблокировал действие. Подождите 10-15 минут.", flush=True)
        elif e.code == 103:
            print(f"❌ ОШИБКА ВК: Не удалось вступить. Возможно, ссылка устарела или бот не может вступать по ней.", flush=True)
        else:
            print(f"❌ ОШИБКА ВК: {e}", flush=True)
    except Exception as e:
        print(f"❌ ОБЩАЯ ОШИБКА: {e}", flush=True)

if __name__ == '__main__':
    main()
