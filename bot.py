import os
import vk_api
import json
import sqlite3
import re
import time
import random
import threading
import urllib.request
import urllib.parse
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

# =====================================================================
# НАСТРОЙКИ
# =====================================================================
VK_TOKEN = os.environ.get('VK_TOKEN', 'ТОКЕН_БОТА')
GROUP_ID = int(os.environ.get('GROUP_ID', 243802986))
ADMIN_ID = 1120837312 

# Если True - проверки будут имитироваться (всегда успешно)
FAKE_CHECK = True 

# ID чатов (Замените на ваши реальные из логов)
CHATS_CONFIG = {
    2000000001: 'like',
    2000000002: 'repost',
    2000000003: 'comment',
    2000000004: 'subscribe'
}

# ССЫЛКИ НА ДРУГИЕ ЧАТЫ (Замените xxx1, yyy1 на ваши реальные ссылки)
CHAT_LINKS = {
    'like': ['https://vk.me/join/xxx1', 'https://vk.me/join/xxx2', 'https://vk.me/join/xxx3'],
    'repost': ['https://vk.me/join/yyy1', 'https://vk.me/join/yyy2', 'https://vk.me/join/yyy3'],
    'comment': ['https://vk.me/join/zzz1', 'https://vk.me/join/zzz2', 'https://vk.me/join/zzz3'],
    'subscribe': ['https://vk.me/join/www1', 'https://vk.me/join/www2', 'https://vk.me/join/www3']
}

USER_TOKENS = []
env_token_1 = os.environ.get('USER_TOKEN_1')
if env_token_1: USER_TOKENS.append(env_token_1)
env_token_2 = os.environ.get('USER_TOKEN_2')
if env_token_2: USER_TOKENS.append(env_token_2)
env_token_3 = os.environ.get('USER_TOKEN_3')
if env_token_3: USER_TOKENS.append(env_token_3)

RESERVE_TOKENS = [
    # Вставьте сюда ваши токены, если нужно
]
for t in RESERVE_TOKENS:
    if t not in USER_TOKENS: USER_TOKENS.append(t)

# =====================================================================
# БАЗА ДАННЫХ И УТИЛИТЫ
# =====================================================================
_token_bans = {}
_token_lock = threading.Lock()
DB_PATH = '/data/bot.db' if os.path.exists('/data') else 'bot.db'
_VERIFY_IN_PROGRESS = set()
DB_LOCK = threading.Lock()
_USER_NAME_CACHE = {}
ADMIN_STATES = {}

def init_db():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        c = conn.cursor()
        for chat_type in CHATS_CONFIG.values():
            c.execute(f'CREATE TABLE IF NOT EXISTS queue_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER)')
            c.execute(f'CREATE TABLE IF NOT EXISTS vip_{chat_type} (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, type TEXT, owner_id INTEGER, item_id INTEGER, expires_at INTEGER DEFAULT 0)')
            c.execute(f'CREATE TABLE IF NOT EXISTS verify_{chat_type} (user_id INTEGER PRIMARY KEY, link TEXT, owner_id INTEGER, item_id INTEGER)')
        
        c.execute('CREATE TABLE IF NOT EXISTS users_stats (user_id INTEGER PRIMARY KEY, invited_count INTEGER DEFAULT 0)')
        conn.commit()
        conn.close()
    print("=== БАЗА ДАННЫХ ГОТОВА ===", flush=True)

init_db()

def db_exec(query, params=(), fetch=False):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        try:
            c = conn.cursor()
            c.execute(query, params)
            if fetch: return c.fetchall()
            conn.commit()
        finally:
            conn.close()

def get_available_token():
    now = time.time()
    with _token_lock:
        for token in USER_TOKENS:
            if now > _token_bans.get(token, 0): return token
    return None

def get_user_name(vk, user_id):
    if user_id in _USER_NAME_CACHE: return _USER_NAME_CACHE[user_id]
    try:
        res = vk.users.get(user_ids=user_id)
        if res and len(res) > 0:
            name = f"{res[0].get('first_name', '')} {res[0].get('last_name', '')}".strip()
            if name:
                _USER_NAME_CACHE[user_id] = name
                return name
    except: pass
    return f"id{user_id}"

def send_msg(vk, peer_id, text, keyboard=None, delete_after=None):
    rid = random.randint(1, 2147483647)
    try:
        kwargs = {'peer_id': peer_id, 'message': text, 'random_id': rid}
        if keyboard: kwargs['keyboard'] = keyboard.get_keyboard()
        res = vk.messages.send(**kwargs)
        msg_id = res if isinstance(res, int) else res.get('message_id')
        if delete_after and msg_id:
            threading.Thread(target=lambda: (time.sleep(delete_after), vk.messages.delete(message_ids=msg_id, delete_for_all=True)), daemon=True).start()
        return msg_id
    except Exception as e: print(f"Ошибка отправки: {e}")

# =====================================================================
# ПРОВЕРКИ 
# =====================================================================
def check_action(user_id, obj_type, owner_id, item_id):
    if FAKE_CHECK: 
        time.sleep(1.5) # Имитация задержки
        return True

    token = get_available_token()
    if not token: return None
    
    data = {}
    url = ''

    if obj_type == 'subscribe':
        url = 'https://api.vk.com/method/groups.isMember'
        data = {'group_id': abs(owner_id), 'user_id': user_id, 'access_token': token, 'v': '5.199'}
    elif obj_type in ['like', 'post']:
        url = 'https://api.vk.com/method/likes.isLiked'
        data = {'user_id': user_id, 'type': 'post', 'owner_id': owner_id, 'item_id': item_id, 'access_token': token, 'v': '5.199'}
    elif obj_type == 'repost':
        url = 'https://api.vk.com/method/wall.getReposts'
        data = {'owner_id': owner_id, 'post_id': item_id, 'count': 100, 'access_token': token, 'v': '5.199'}
    elif obj_type == 'comment':
        url = 'https://api.vk.com/method/wall.getComments'
        data = {'owner_id': owner_id, 'post_id': item_id, 'count': 100, 'access_token': token, 'v': '5.199'}

    try:
        req_data = urllib.parse.urlencode(data).encode('utf-8')
        with urllib.request.urlopen(urllib.request.Request(url, data=req_data), timeout=5) as response:
            res = json.loads(response.read().decode('utf-8'))
            
            if 'error' in res:
                if res['error'].get('error_code') == 9:
                    with _token_lock: _token_bans[token] = time.time() + 900
                return None
            
            if obj_type == 'subscribe': return res.get('response', 0) == 1
            if obj_type in ['like', 'post']: return res.get('response', {}).get('liked', 0) == 1
            
            if obj_type in ['repost', 'comment']:
                items = res.get('response', {}).get('items', [])
                for item in items:
                    if item.get('from_id') == user_id or item.get('id') == user_id: return True
                return False
                
    except: return None

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ КЛАВИАТУР
