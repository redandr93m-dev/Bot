import os
import vk_api
import time

# =====================================================================
# НАСТРОЙКИ (берем из переменных окружения Amvera)
# =====================================================================
USER_TOKEN = os.environ.get('USER_TOKEN_1') # Личный токен админа
BOT_ID = -243802986 # ID вашего сообщества (со знаком минус)

def main():
    if not USER_TOKEN:
        print("❌ ОШИБКА: Нет USER_TOKEN_1 в переменных окружения!", flush=True)
        return

    try:
        # Подключаемся от имени ЛИЧНОГО аккаунта (User Token)
        vk_session = vk_api.VkApi(token=USER_TOKEN)
        vk = vk_session.get_api()
        
        print("=== СКРИПТ СОЗДАНИЯ БЕСЕДЫ ===", flush=True)
        
        # Создаем беседу. В название пишем "Тестовая беседа"
        # Сразу добавляем туда бота (BOT_ID)
        response = vk.messages.createChat(
            title="Лайки 15/5 |Хаген (Новая)",
            user_ids=[BOT_ID]
        )
        
        # Получаем ID созданной беседы
        chat_id = response.get('chat_id')
        print(f"✅ БЕСЕДА СОЗДАНА!", flush=True)
        print(f"ID БЕСЕДЫ (peer_id): 200000000{chat_id}", flush=True)
        print(f"Скопируйте этот ID и пришлите его разработчику.", flush=True)
        
    except Exception as e:
        print(f"❌ ОШИБКА: {e}", flush=True)
        print("Возможно, User Token устарел или у бота нет прав.", flush=True)

if __name__ == '__main__':
    main()
