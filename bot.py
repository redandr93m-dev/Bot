import urllib.request
import urllib.parse
import json
import time

TOKEN = 'vk1.a.-miXnjXvLayTUbyyM0kvOUIkYzMihnrxROQVugARKmQm4UbcsijhZvgdulN0bGUbkat-ctjXqK8Ii5CTpBpMtqKHOgwxO02O_JMu_Sa3LwVpVfltVYMkX9-8xxApn4SLWAT1JrsMDv9Bjba4OswnhA8fy_VxDdxXw6rctXXMIHJS9tURyExDkrwYJUsJjLjLVhuzYAI8zwaiETNXLO5rFw'
GROUP_ID = 243802986

def api_request(method, params):
    params['access_token'] = TOKEN
    params['v'] = '5.199'
    url = f'https://api.vk.com/method/{method}'
    data = urllib.parse.urlencode(params).encode('utf-8')
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req) as response:
        return json.loads(response.read().decode('utf-8'))

def main():
    print("=== ЗАПУСК ЧИСТОГО ТЕСТА ===", flush=True)
    
    # 1. Получаем сервер Long Poll
    res = api_request('groups.getLongPollServer', {'group_id': GROUP_ID})
    if 'error' in res:
        print(f"ОШИБКА ПОЛУЧЕНИЯ СЕРВЕРА: {res['error']}", flush=True)
        return
    
    server = res['response']['server']
    key = res['response']['key']
    ts = res['response']['ts']
    print(f"=== ПОДКЛЮЧЕНО К СЕРВЕРУ ВК ===", flush=True)

    # 2. Слушаем бесконечно
    while True:
        try:
            url = f"{server}?act=a_check&key={key}&ts={ts}&wait=25"
            req = urllib.request.urlopen(url, timeout=30)
            data = json.loads(req.read().decode('utf-8'))
            
            if 'ts' in data:
                ts = data['ts']
                
            if 'updates' in data and len(data['updates']) > 0:
                print(f"!!! ВК ПРИСЛАЛ СОБЫТИЯ: {data['updates']} !!!", flush=True)
                
                for update in data['updates']:
                    if update['type'] == 'message_new':
                        msg = update['object']['message']
                        print(f"ПРИШЛО СООБЩЕНИЕ: '{msg['text']}'", flush=True)
                        
                        # Отвечаем
                        api_request('messages.send', {
                            'peer_id': msg['peer_id'],
                            'message': f"Эхо: {msg['text']}",
                            'random_id': int(time.time() * 1000)
                        })
                        print("ОТВЕТ ОТПРАВЛЕН", flush=True)
            elif 'failed' in data:
                print(f"ОШИБКА LONG POLL: {data['failed']}. Обновляем ключи...", flush=True)
                res = api_request('groups.getLongPollServer', {'group_id': GROUP_ID})
                server = res['response']['server']
                key = res['response']['key']
                ts = res['response']['ts']
                
        except Exception as e:
            print(f"ОШИБКА СЕТИ: {e}", flush=True)
            time.sleep(3)

if __name__ == '__main__':
    main()
