import os
import sys
import logging
import time
import re
import json
import requests
import threading
import random
import html
from datetime import datetime, timedelta
from telebot import TeleBot, types
from telebot.storage import StateMemoryStorage
from telebot.apihelper import ApiException
from telebot import apihelper
from collections import defaultdict
import sqlite3
from contextlib import contextmanager

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Конфигурация
TOKEN = "8089583675:AAHBacyoWBpnikkubT_HXiYdbJcxtZpv0k0"
TRUSTED_ADMINS = {
    1587763074,  # Основной владелец
    8136415101, 7168061507, 6408489478, 6908579269, 7121344050,
    7113928316, 7195710479, 7542074086, 6665286186, 7862743843,
    7062754926, 7295520582, 7177194043, 7692289650, 7800391060,
    7125920470, 7847244749,7922381858, 8185515836, 7752056935, 
    8005713008, 7024216702, 7825313951
}
NOTIFICATION_GROUP_ID = "-1002427413162"
VEXBOOST_API_URL = "https://vexboost.ru/api/v2"
VEXBOOST_API_KEY = "6vB1Oez8HzjqFwTOQUZtPIqrrvNKKUkL08d8wApwU0elYQirdmoCwi2UHMKL"

# Настройки услуг для рефилла
SERVICE_SETTINGS = {
    2323: {"days": 3, "refill_interval": 3},   # 3 дня, рефилл каждые 3 часа
    2324: {"days": 20, "refill_interval": 3},
    2379: {"days": 90, "refill_interval": 3}
}

# Соответствие дней и ID услуг
DAYS_TO_SERVICE = {
    "3": 2323,
    "20": 2324,
    "90": 2379
}

# Настройки API
API_TIMEOUT = 30
apihelper.TIMEOUT = API_TIMEOUT
API_RETRY_DELAY = 2
MAX_RETRIES = 3
SUBSCRIPTION_ATTEMPTS = {}

# Используем хранилище состояний
state_storage = StateMemoryStorage()
bot = TeleBot(TOKEN, state_storage=state_storage, threaded=True, num_threads=10)

# Файлы данных
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CHANNELS_FILE = os.path.join(SCRIPT_DIR, 'channels.txt')
SUBSCRIPTIONS_FILE = os.path.join(SCRIPT_DIR, 'subscriptions.txt')
REFILL_FILE = os.path.join(SCRIPT_DIR, 'refill.json')
REFILL_ORDERS_FILE = os.path.join(SCRIPT_DIR, 'refill_orders.json')
BOOST_LINKS_DIR = os.path.join(SCRIPT_DIR, 'boost_links')  # Для накрутки
BUYER_LINKS_DIR = os.path.join(SCRIPT_DIR, 'buyer_links')  # Для покупателей
FOTO_DIR = os.path.join(SCRIPT_DIR, 'foto')  # Для смены фото

# Создаем директории
os.makedirs(BOOST_LINKS_DIR, exist_ok=True)
os.makedirs(BUYER_LINKS_DIR, exist_ok=True)
os.makedirs(FOTO_DIR, exist_ok=True)

# ======== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ======== #

class BoostLinksDB:
    def __init__(self, db_path=os.path.join(SCRIPT_DIR, 'boost_links.db')):
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id TEXT UNIQUE,
                    channel_name TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS boost_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id TEXT,
                    link TEXT UNIQUE,
                    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (channel_id) REFERENCES channels (channel_id)
                )
            ''')
            conn.commit()

    def add_channel(self, channel_id, channel_name):
        with self._get_connection() as conn:
            try:
                conn.execute(
                    'INSERT INTO channels (channel_id, channel_name) VALUES (?, ?)',
                    (channel_id, channel_name)
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def add_link(self, channel_id, link):
        with self._get_connection() as conn:
            try:
                conn.execute(
                    'INSERT INTO boost_links (channel_id, link) VALUES (?, ?)',
                    (channel_id, link)
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def link_exists(self, link):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT 1 FROM boost_links WHERE link = ? LIMIT 1',
                (link,)
            )
            return cursor.fetchone() is not None

    def get_channel_links(self, channel_id):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT link FROM boost_links WHERE channel_id = ?',
                (channel_id,)
            )
            return [row[0] for row in cursor.fetchall()]

    def get_channel_links_by_name(self, channel_name):
        """Новый метод: получает все ссылки всех каналов с указанным именем"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT bl.link 
                FROM boost_links bl
                JOIN channels c ON bl.channel_id = c.channel_id
                WHERE c.channel_name = ?
            ''', (channel_name,))
            return [row[0] for row in cursor.fetchall()]

    def save_to_file(self, channel_name):
        """Сохраняет все ссылки канала в файл по названию канала"""
        links = self.get_channel_links_by_name(channel_name)
        if not links:
            return False
        
        safe_name = clean_filename(channel_name)
        file_path = os.path.join(BOOST_LINKS_DIR, f"{safe_name}.txt")
        
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write("\n".join(links))
            return True
        except Exception as e:
            logger.error(f"Ошибка сохранения в файл: {str(e)}")
            return False

def clean_filename(name):
    """Очищает имя файла от недопустимых символов"""
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()

def vexboost_api_request(action, params=None):
    """Выполняет запрос к API VexBoost"""
    if not VEXBOOST_API_KEY:
        return None, "API ключ не установлен"
    
    if params is None:
        params = {}
    
    params.update({
        'key': VEXBOOST_API_KEY,
        'action': action
    })
    
    for attempt in range(MAX_RETRIES):
        try:
            response = requests.get(
                VEXBOOST_API_URL,
                params=params,
                timeout=API_TIMEOUT
            )
            
            if response.status_code == 200:
                return response.json(), None
            else:
                logger.warning(f"Ошибка API VexBoost (попытка {attempt + 1}/{MAX_RETRIES}): {response.status_code} - {response.text}")
                time.sleep(API_RETRY_DELAY * (attempt + 1))
                
        except Exception as e:
            logger.warning(f"Ошибка подключения к VexBoost API (попытка {attempt + 1}/{MAX_RETRIES}): {str(e)}")
            time.sleep(API_RETRY_DELAY * (attempt + 1))
    
    return None, "Не удалось выполнить запрос после нескольких попыток"

def clean_link(raw_link):
    """Очищает ссылку от параметров в скобках"""
    return re.sub(r'\s*\(.*?\)$', '', raw_link).strip()

def is_valid_link(link):
    """Проверяет, является ли строка валидной ссылкой"""
    return re.match(r'https?://t\.me/[\w-]+', link) is not None

def safe_telegram_request(method, *args, **kwargs):
    """Безопасный обертка для запросов к Telegram API с улучшенной обработкой ограничений"""
    last_error = None
    retry_delay = API_RETRY_DELAY
    
    for attempt in range(MAX_RETRIES):
        try:
            # Добавляем случайную задержку перед запросом
            time.sleep(random.uniform(0.1, 0.5))
            
            result = method(*args, **kwargs)
            
            # Если это запрос с пагинацией, проверяем есть ли еще данные
            if isinstance(result, list) and len(result) > 0:
                time.sleep(0.5)  # Дополнительная задержка для пагинационных запросов
                
            return result
            
        except ApiException as e:
            last_error = e
            if e.error_code == 429:  # Too Many Requests
                retry_after = int(e.result_json.get('parameters', {}).get('retry_after', retry_delay))
                logger.warning(f"API ограничение. Попытка {attempt + 1}/{MAX_RETRIES}. Ждем {retry_after} сек.")
                time.sleep(retry_after)
                retry_delay = min(retry_delay * 2, 60)  # Увеличиваем задержку, но не более 60 сек
            elif e.error_code in (400, 403):  # Bad Request, Forbidden
                logger.error(f"Критическая ошибка API: {e}")
                raise
            else:
                logger.warning(f"Ошибка API (попытка {attempt + 1}/{MAX_RETRIES}): {e}")
                time.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60)
                
        except requests.exceptions.RequestException as e:
            last_error = e
            logger.warning(f"Ошибка соединения (попытка {attempt + 1}/{MAX_RETRIES}): {e}")
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 60)
            
        except Exception as e:
            last_error = e
            logger.error(f"Неизвестная ошибка (попытка {attempt + 1}/{MAX_RETRIES}): {e}")
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 60)
    
    raise last_error if last_error else Exception("Неизвестная ошибка после нескольких попыток")

def remove_invalid_channel(channel_id):
    """Удаляет невалидный канал из всех систем"""
    try:
        # Удаление из основного списка каналов
        channels = load_channels()
        if channel_id in channels:
            del channels[channel_id]
            save_channels(channels)
            logger.info(f"Удален невалидный канал из списка: {channel_id}")
        
        # Удаление из подписок
        subscriptions = load_subscriptions()
        if channel_id in subscriptions:
            del subscriptions[channel_id]
            save_subscriptions(subscriptions)
            logger.info(f"Удален невалидный канал из подписок: {channel_id}")
        
        # Удаление из рефилла
        refill_data = load_refill_data()
        if channel_id in refill_data.get('channels', {}):
            del refill_data['channels'][channel_id]
            save_refill_data(refill_data)
            logger.info(f"Удален невалидный канал из рефилла: {channel_id}")
        
        return True
    except Exception as e:
        logger.error(f"Ошибка при удалении канала {channel_id}: {e}")
        return False

def check_bot_permissions(channel_id):
    """Проверяет права бота в канале"""
    try:
        # Получаем информацию о правах бота
        bot_id = bot.get_me().id
        admins = safe_telegram_request(bot.get_chat_administrators, channel_id)
        
        # Ищем бота в списке администраторов
        bot_admin = next((a for a in admins if a.user.id == bot_id), None)
        
        if not bot_admin:
            return False, "Бот не является администратором канала"
        
        # Проверяем необходимые права
        required_permissions = [
            'can_invite_users',    # Для создания ссылок
            'can_promote_members',  # Для назначения администраторов
            'can_restrict_members'  # Для управления участниками
        ]
        
        missing_perms = [perm for perm in required_permissions if not getattr(bot_admin, perm, False)]
        
        if missing_perms:
            return False, f"Недостаточно прав: отсутствуют {', '.join(missing_perms)}"
        
        return True, "Все права в порядке"
    
    except ApiException as e:
        error_description = e.result_json.get('description', '').lower()
        if 'bot is not a member' in error_description:
            return False, "Бот не является участником канала"
        elif 'chat not found' in error_description:
            return False, "Канал не существует или недоступен"
        else:
            return False, f"Ошибка API: {error_description}"
    except Exception as e:
        return False, f"Неизвестная ошибка: {str(e)}"

def get_channel_link(channel_id):
    """Получает или создает постоянную инвайт-ссылку без ограничений"""
    try:
        # 1. Проверяем наличие username
        chat = safe_telegram_request(bot.get_chat, channel_id)
        if hasattr(chat, 'username') and chat.username:
            return f"https://t.me/{chat.username}"
        
        # 2. Пытаемся получить существующую ссылку
        if hasattr(chat, 'invite_link') and chat.invite_link:
            return chat.invite_link
        
        # 3. Если ссылки нет - создаем новую без ограничений
        invite = safe_telegram_request(
            bot.create_chat_invite_link,
            chat_id=channel_id,
            name="Auto-generated by bot",
            expire_date=None,
            member_limit=None,
            creates_join_request=False
        )
        return invite.invite_link
    
    except Exception as e:
        logger.error(f"Error getting link for {channel_id}: {str(e)}")
        return None

def get_channel_member_count(channel_id):
    """Получает количество участников канала"""
    try:
        # Для каналов и больших групп
        chat = safe_telegram_request(bot.get_chat, channel_id)
        return chat.members_count
    except:
        try:
            # Альтернативный метод
            return safe_telegram_request(bot.get_chat_members_count, channel_id)
        except Exception as e:
            logger.error(f"Ошибка получения количества участников для {channel_id}: {e}")
            return 0

def is_user_member(user_id, channel_id):
    """Проверяет, является ли пользователь участником канала"""
    try:
        member = safe_telegram_request(bot.get_chat_member, channel_id, user_id)
        return member.status not in ['left', 'kicked']
    except ApiException as e:
        if 'user not found' in e.result_json.get('description', '').lower():
            return False
        logger.error(f"Ошибка проверки участника {user_id} в {channel_id}: {e}")
        return False
    except Exception as e:
        logger.error(f"Неизвестная ошибка при проверке участника: {e}")
        return False

def is_user_admin_in_channel(user_id, channel_id):
    """Проверяет, является ли пользователь администратором канала"""
    try:
        admins = safe_telegram_request(bot.get_chat_administrators, channel_id)
        return any(admin.user.id == user_id for admin in admins)
    except ApiException as e:
        error_description = e.result_json.get('description', '').lower()
        if 'chat not found' in error_description or 'bot is not a member' in error_description:
            return False
        logger.error(f"Ошибка проверки администратора {user_id} в {channel_id}: {e}")
        return False
    except Exception as e:
        logger.error(f"Неизвестная ошибка при проверке администратора: {e}")
        return False

def get_channel_owner(channel_id):
    """Получает владельца канала с улучшенной обработкой ошибок"""
    try:
        # Попробуем получить информацию о чате сначала
        chat = safe_telegram_request(bot.get_chat, channel_id)
        if chat is None:
            return None
    except Exception as e:
        logger.error(f"Ошибка получения информации о чате: {e}")
        return None

    try:
        # Проверим, является ли чат каналом или супергруппой
        if chat.type not in ['channel', 'supergroup']:
            logger.warning(f"Чат {channel_id} не является каналом или супергруппой. Тип: {chat.type}")
            remove_invalid_channel(channel_id)
            return None
            
        # Получаем администраторов
        admins = safe_telegram_request(bot.get_chat_administrators, channel_id)
        for admin in admins:
            if admin.status == 'creator':
                return admin.user
        
        # Если дошли до сюда - владелец не найден
        logger.warning(f"Владелец канала {channel_id} не найден. Удаляю канал.")
        remove_invalid_channel(channel_id)
        return None
        
    except ApiException as e:
        error_description = e.result_json.get('description', '').lower()
        if 'chat not found' in error_description:
            logger.warning(f"Канал {channel_id} не найден. Удаляю из списка.")
            remove_invalid_channel(channel_id)
            return None
        elif 'bot is not a member' in error_description or 'bot was kicked' in error_description:
            logger.warning(f"Бот не является участником канала {channel_id}. Удаляю из списка.")
            remove_invalid_channel(channel_id)
            return None
        else:
            logger.error(f"Ошибка получения владельца канала {channel_id}: {e}")
            return None
    except Exception as e:
        logger.error(f"Неизвестная ошибка при получении владельца канала {channel_id}: {e}")
        return None

def init_files():
    """Создает файлы данных, если они не существуют"""
    for file_path in [CHANNELS_FILE, SUBSCRIPTIONS_FILE, REFILL_FILE, REFILL_ORDERS_FILE]:
        if not os.path.exists(file_path):
            if file_path == REFILL_FILE:
                with open(file_path, 'w', encoding='utf-8') as f:
                    json.dump({"channels": {}, "settings": {"refill_interval": 24, "link_lifetime": 30}}, f)
            elif file_path == REFILL_ORDERS_FILE:
                with open(file_path, 'w', encoding='utf-8') as f:
                    json.dump({"orders": {}}, f)
            else:
                with open(file_path, 'w', encoding='utf-8') as f:
                    pass

def load_channels():
    """Загрузка списка каналов с основной ссылкой"""
    channels = {}
    if os.path.exists(CHANNELS_FILE):
        try:
            with open(CHANNELS_FILE, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and ':' in line:
                        channel_id, data = line.split(':', 1)
                        if '|' in data:
                            channel_name, main_link = data.split('|', 1)
                            channels[channel_id] = f"{channel_name}|{main_link}"
                        else:
                            # Для обратной совместимости
                            channels[channel_id] = f"{data}|"
        except Exception as e:
            logger.error(f"Ошибка загрузки каналов: {e}")
    return channels

def save_channels(channels):
    """Сохранение списка каналов с основной ссылкой"""
    try:
        with open(CHANNELS_FILE, 'w', encoding='utf-8') as f:
            for channel_id, data in channels.items():
                f.write(f"{channel_id}:{data}\n")
    except Exception as e:
        logger.error(f"Ошибка сохранения каналов: {e}")

def delete_channel(channel_id):
    """Полностью удаляет канал из системы"""
    try:
        # Удаление из основного списка каналов
        channels = load_channels()
        if channel_id in channels:
            # Получаем название канала для удаления файлов
            channel_data = channels[channel_id].split('|')
            channel_name = channel_data[0] if channel_data else ""
            del channels[channel_id]
            save_channels(channels)
            logger.info(f"Удален канал из списка: {channel_id}")
        else:
            channel_name = ""
        
        # Удаление из базы данных
        with db._get_connection() as conn:
            conn.execute('DELETE FROM channels WHERE channel_id = ?', (channel_id,))
            conn.execute('DELETE FROM boost_links WHERE channel_id = ?', (channel_id,))
            conn.commit()
        
        # Удаление файлов
        if channel_name:
            safe_name = clean_filename(channel_name)
            boost_file_path = os.path.join(BOOST_LINKS_DIR, f"{safe_name}.txt")
            buyer_file_path = os.path.join(BUYER_LINKS_DIR, f"{safe_name}.txt")
            
            if os.path.exists(boost_file_path):
                os.remove(boost_file_path)
            if os.path.exists(buyer_file_path):
                os.remove(buyer_file_path)
        
        return True
    except Exception as e:
        logger.error(f"Ошибка при удалении канала {channel_id}: {e}")
        return False


def load_subscriptions():
    """Загрузка обязательных подписок"""
    subscriptions = {}
    if os.path.exists(SUBSCRIPTIONS_FILE):
        try:
            with open(SUBSCRIPTIONS_FILE, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and '|' in line:
                        parts = line.split('|')
                        if len(parts) >= 3:
                            channel_id = parts[0]
                            channel_name = parts[1]
                            expiry_timestamp = float(parts[2])
                            if expiry_timestamp == 0 or time.time() < expiry_timestamp:
                                subscriptions[channel_id] = {
                                    'name': channel_name,
                                    'expiry': expiry_timestamp
                                }
        except Exception as e:
            logger.error(f"Ошибка загрузки подписок: {e}")
    save_subscriptions(subscriptions)
    return subscriptions

def save_subscriptions(subscriptions):
    """Сохранение подписок"""
    try:
        with open(SUBSCRIPTIONS_FILE, 'w', encoding='utf-8') as f:
            for channel_id, data in subscriptions.items():
                f.write(f"{channel_id}|{data['name']}|{data['expiry']}\n")
    except Exception as e:
        logger.error(f"Ошибка сохранения подписок: {e}")

def get_user_menu(user_id):
    """Возвращает меню пользователя"""
    if user_id in TRUSTED_ADMINS:
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
        buttons = [
            'Список каналов',
            'Удалить канал',
            'Стать администратором',
            'Управление подписками',
            'Добавить канал',
            'Ссылки',
        ]
        
        if user_id == 1587763074:  # Только для основного владельца
            buttons.append('Рефилл')
            
        markup.add(*buttons)
        return markup
    
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add('Стать администратором')
    return markup

def invite_links_menu():
    """Создает меню для управления ссылками"""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = [
        'Ссылки для накрутки',
        'Ссылки для покупателей',
        'Назад'
    ]
    markup.add(*buttons)
    return markup

def send_long_message(chat_id, text, max_length=4096):
    """Разбивает длинное сообщение на части"""
    if len(text) <= max_length:
        bot.send_message(chat_id, text)
        return
    
    parts = []
    while text:
        if len(text) > max_length:
            part = text[:max_length]
            first_newline = part.rfind('\n')
            if first_newline != -1:
                part = text[:first_newline]
            parts.append(part)
            text = text[len(part):].lstrip()
        else:
            parts.append(text)
            text = ''
    
    for part in parts:
        bot.send_message(chat_id, part)

def get_link_files(link_type):
    """Получает список файлов со ссылками"""
    base_dir = BOOST_LINKS_DIR if link_type == "boost" else BUYER_LINKS_DIR
    files = []
    if os.path.exists(base_dir):
        for file in os.listdir(base_dir):
            if file.endswith('.txt'):
                files.append(file)
    return files, base_dir

def get_links_from_file(file_path):
    """Загружает ссылки из файла"""
    links = []
    if os.path.exists(file_path):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                links = [line.strip() for line in f if line.strip()]
        except Exception as e:
            logger.error(f"Ошибка загрузки ссылок из {file_path}: {e}")
    return links

def save_links_to_file(file_path, links):
    """Сохраняет ссылки в файл"""
    try:
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write("\n".join(links))
        return True
    except Exception as e:
        logger.error(f"Ошибка сохранения ссылок в {file_path}: {e}")
        return False

def change_bot_photo():
    """Меняет фото бота на следующее из папки"""
    try:
        # Получаем список файлов в папке foto
        foto_files = [f for f in os.listdir(FOTO_DIR) if f.lower().endswith(('.jpg', '.jpeg', '.png'))]
        if not foto_files:
            logger.info("Нет фото для смены")
            return
            
        # Сортируем файлы по имени
        foto_files.sort()
        
        # Определяем текущий индекс
        current_index_file = os.path.join(FOTO_DIR, "current_index.txt")
        current_index = 0
        if os.path.exists(current_index_file):
            try:
                with open(current_index_file, 'r') as f:
                    current_index = int(f.read().strip())
            except:
                pass
        
        # Выбираем следующее фото
        next_index = (current_index + 1) % len(foto_files)
        photo_path = os.path.join(FOTO_DIR, foto_files[next_index])
        
        # Меняем фото
        with open(photo_path, 'rb') as photo:
            response = requests.post(
                f"https://api.telegram.org/bot{TOKEN}/setMyProfilePhoto",
                files={'photo': photo}
            )
            
            if response.status_code == 200:
                logger.info(f"Фото бота изменено на: {foto_files[next_index]}")
                # Сохраняем новый индекс
                with open(current_index_file, 'w') as f:
                    f.write(str(next_index))
            else:
                logger.error(f"Ошибка смены фото: {response.status_code} - {response.text}")
                
    except Exception as e:
        logger.error(f"Ошибка в функции смены фото: {e}")

def foto_scheduler():
    """Планировщик для ежедневной смены фото"""
    while True:
        try:
            now = datetime.now()
            # Вычисляем время до следующей полуночи
            next_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            wait_seconds = (next_midnight - now).total_seconds()
            
            logger.info(f"Следующая смена фото через {wait_seconds} секунд")
            time.sleep(wait_seconds)
            
            change_bot_photo()
        except Exception as e:
            logger.error(f"Ошибка в планировщике фото: {e}")
            time.sleep(3600)  # Ждем час перед повторной попыткой

# ======== ФУНКЦИИ ДЛЯ РЕФИЛЛА ======== #
def load_refill_data():
    """Загрузка данных рефилла"""
    if not os.path.exists(REFILL_FILE):
        return {"channels": {}, "settings": {"refill_interval": 24, "link_lifetime": 30}}
    try:
        with open(REFILL_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка загрузки refill_data: {e}")
        return {"channels": {}, "settings": {"refill_interval": 24, "link_lifetime": 30}}

def save_refill_data(data):
    """Сохранение данных рефилла"""
    try:
        with open(REFILL_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception as e:
        logger.error(f"Ошибка сохранения refill_data: {e}")

def load_refill_orders():
    """Загрузка заказов рефилла"""
    if not os.path.exists(REFILL_ORDERS_FILE):
        return {"orders": {}}
    try:
        with open(REFILL_ORDERS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка загрузки refill_orders: {e}")
        return {"orders": {}}

def save_refill_orders(data):
    """Сохранение заказов рефилла"""
    try:
        with open(REFILL_ORDERS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception as e:
        logger.error(f"Ошибка сохранения refill_orders: {e}")

# ======== ОБРАБОТЧИКИ СООБЩЕНИЙ ======== #

@bot.message_handler(func=lambda m: m.text == 'Ссылки' and m.from_user.id in TRUSTED_ADMINS)
def handle_invite_links(message):
    """Обработка кнопки 'Ссылки'"""
    bot.send_message(message.chat.id, "Управление пригласительными ссылками:", reply_markup=invite_links_menu())

@bot.message_handler(func=lambda m: m.text == 'Ссылки для накрутки' and m.from_user.id in TRUSTED_ADMINS)
def handle_boost_links(message):
    """Обработка кнопки 'Ссылки для накрутки'"""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = [
        'Количество ссылок',
        'Выбрать количество',
        'Удалить ссылки',
        'Назад'
    ]
    markup.add(*buttons)
    bot.send_message(message.chat.id, "Управление ссылками для накрутки:", reply_markup=markup)

@bot.message_handler(func=lambda m: m.text == 'Ссылки для покупателей' and m.from_user.id in TRUSTED_ADMINS)
def handle_buyer_links(message):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = [
        'Количество ссылок (покупатели)',
        'Выбрать количество (покупатели)',
        'Удалить ссылки (покупатели)',
        'Назад'
    ]
    markup.add(*buttons)
    bot.send_message(message.chat.id, "Управление ссылками для покупателей:", reply_markup=markup)

@bot.message_handler(func=lambda m: m.text in ['Количество ссылок', 'Количество ссылок (покупатели)'] and m.from_user.id in TRUSTED_ADMINS)
def handle_links_count(message):
    """Показывает количество доступных ссылок"""
    link_type = "boost" if message.text == 'Количество ссылок' else "buyer"
    files, base_dir = get_link_files(link_type)
    
    if not files:
        bot.send_message(message.chat.id, f"ℹ️ Нет файлов со ссылками ({link_type})!")
        return
    
    total_links = 0
    file_info = []
    
    for file in files:
        file_path = os.path.join(base_dir, file)
        links = get_links_from_file(file_path)
        total_links += len(links)
        file_info.append(f"{file}: {len(links)} ссылок")
    
    response = f"📊 Всего ссылок доступно ({link_type}): {total_links}\n\nПо файлам:\n" + "\n".join(file_info)
    bot.send_message(message.chat.id, response)

@bot.message_handler(func=lambda m: m.text in ['Выбрать количество', 'Выбрать количество (покупатели)'] and m.from_user.id in TRUSTED_ADMINS)
def handle_select_links_count(message):
    """Запрашивает файл для выбора ссылок"""
    link_type = "boost" if message.text == 'Выбрать количество' else "buyer"
    files, base_dir = get_link_files(link_type)
    
    if not files:
        bot.send_message(message.chat.id, f"ℹ️ Нет файлов со ссылками ({link_type})!")
        return
        
    markup = types.InlineKeyboardMarkup(row_width=2)
    for file in files:
        callback_data = f"file_select:{link_type}:{file}"
        markup.add(types.InlineKeyboardButton(file, callback_data=callback_data))
    markup.add(types.InlineKeyboardButton('Отмена', callback_data="file_cancel"))
    
    bot.send_message(
        message.chat.id, 
        f"Выберите файл для получения ссылок ({link_type}):", 
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith('file_select:'))
def handle_file_selection(call):
    """Обработка выбора файла"""
    data_parts = call.data.split(':')
    link_type = data_parts[1]
    filename = data_parts[2]
    base_dir = BOOST_LINKS_DIR if link_type == "boost" else BUYER_LINKS_DIR
    file_path = os.path.join(base_dir, filename)
    
    if not os.path.exists(file_path):
        bot.answer_callback_query(call.id, "❌ Файл не найден!")
        return
        
    links = get_links_from_file(file_path)
    if not links:
        bot.answer_callback_query(call.id, "ℹ️ В этом файле нет ссылок!")
        return
    
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id, 
        f"Файл: {filename}\nДоступно ссылок: {len(links)}\nВведите количество для получения:"
    )
    bot.register_next_step_handler(msg, process_links_request, link_type, file_path, links)

@bot.callback_query_handler(func=lambda call: call.data == "file_cancel")
def handle_file_cancel(call):
    """Отмена выбора файла"""
    bot.answer_callback_query(call.id, "Действие отменено")
    bot.send_message(call.message.chat.id, "Отменено.", reply_markup=get_user_menu(call.from_user.id))

def process_links_request(message, link_type, file_path, links):
    """Обрабатывает запрос на получение ссылок с очисткой базы"""
    try:
        count = int(message.text)
        if count <= 0:
            bot.send_message(message.chat.id, "❌ Число должно быть больше 0!")
            return
            
        if count > len(links):
            bot.send_message(message.chat.id, f"❌ Запрошено {count}, доступно {len(links)}")
            return
        
        # Отправляем ссылки пользователю
        links_text = "\n".join(links[:count])
        bot.send_message(message.chat.id, links_text)
        
        # Сохраняем оставшиеся ссылки
        save_links_to_file(file_path, links[count:])
        
        bot.send_message(message.chat.id, f"✅ Отправлено {count} ссылок. Осталось: {len(links)-count}")
        
    except ValueError:
        bot.send_message(message.chat.id, "❌ Введите число!")

@bot.message_handler(func=lambda m: m.text in ['Удалить ссылки', 'Удалить ссылки (покупатели)'] and m.from_user.id in TRUSTED_ADMINS)
def handle_delete_links_menu(message):
    """Меню для удаления ссылок"""
    link_type = "boost" if message.text == 'Удалить ссылки' else "buyer"
    files, base_dir = get_link_files(link_type)
    
    if not files:
        bot.send_message(message.chat.id, f"ℹ️ Нет файлов со ссылками ({link_type}) для удаления")
        return
        
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    for file in files:
        markup.add(file)
    markup.add('Отмена')
    
    msg = bot.send_message(
        message.chat.id, 
        f"Выберите файл для удаления ссылок ({link_type}):", 
        reply_markup=markup
    )
    bot.register_next_step_handler(msg, process_delete_file_selection, link_type, base_dir)

def process_delete_file_selection(message, link_type, base_dir):
    """Обрабатывает выбор файла для удаления"""
    if message.text == 'Отмена':
        bot.send_message(message.chat.id, "Отменено.", reply_markup=get_user_menu(message.from_user.id))
        return
        
    file_path = os.path.join(base_dir, message.text)
    
    if not os.path.exists(file_path):
        bot.send_message(message.chat.id, "❌ Файл не найден!")
        return
        
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    markup.add('Удалить выборочные', 'Удалить все')
    markup.add('Отмена')
    
    msg = bot.send_message(
        message.chat.id, 
        f"Файл: {message.text}\nВыберите тип удаления:", 
        reply_markup=markup
    )
    bot.register_next_step_handler(msg, process_delete_type_selection, link_type, file_path)

def process_delete_type_selection(message, link_type, file_path):
    """Обрабатывает выбор типа удаления"""
    if message.text == 'Отмена':
        bot.send_message(message.chat.id, "Отменено.", reply_markup=get_user_menu(message.from_user.id))
        return
        
    links = get_links_from_file(file_path)
    if not links:
        bot.send_message(message.chat.id, "ℹ️ В этом файле нет ссылок для удаления!")
        return
        
    if message.text == 'Удалить выборочные':
        # Создаем нумерованный список ссылок
        links_list = [f"{i+1}. {link}" for i, link in enumerate(links)]
        msg = bot.send_message(
            message.chat.id,
            f"Список ссылок:\n\n" + "\n".join(links_list[:50]) + 
            "\n\nВведите номера ссылок для удаления (через запятую, например: 1,3,5):"
        )
        bot.register_next_step_handler(msg, process_delete_selected_links, link_type, file_path, links)
        
    elif message.text == 'Удалить все':
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
        markup.add('Да, удалить все', 'Отмена')
        msg = bot.send_message(
            message.chat.id,
            "⚠️ Вы уверены, что хотите удалить ВСЕ ссылки из этого файла?",
            reply_markup=markup
        )
        bot.register_next_step_handler(msg, process_confirm_delete_all, link_type, file_path)

def process_confirm_delete_all(message, link_type, file_path):
    """Подтверждение удаления всех ссылок"""
    if message.text == 'Да, удалить все':
        # Удаляем все ссылки
        save_links_to_file(file_path, [])
        bot.send_message(message.chat.id, "✅ Все ссылки из файла успешно удалены!")
    else:
        bot.send_message(message.chat.id, "Удаление отменено.")

def process_delete_selected_links(message, link_type, file_path, links):
    """Обрабатывает удаление выбранных ссылок с очисткой базы"""
    try:
        selected_indices = [int(idx.strip()) - 1 for idx in message.text.split(',') if idx.strip().isdigit()]
        selected_indices = [idx for idx in selected_indices if 0 <= idx < len(links)]
        
        if not selected_indices:
            bot.send_message(message.chat.id, "❌ Не выбрано ни одной ссылки для удаления")
            return
        
        # Сохраняем оставшиеся ссылки
        remaining_links = [link for i, link in enumerate(links) if i not in selected_indices]
        save_links_to_file(file_path, remaining_links)
        
        bot.send_message(message.chat.id, f"✅ Удалено {len(selected_indices)} ссылок")
        
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {str(e)}")

@bot.message_handler(func=lambda m: m.text == 'Назад' and m.from_user.id in TRUSTED_ADMINS)
def handle_back(message):
    """Возврат в главное меню"""
    bot.send_message(message.chat.id, "Главное меню", reply_markup=get_user_menu(message.from_user.id))

@bot.message_handler(commands=['start'])
def handle_start(message):
    """Обработчик команды /start"""
    user_id = message.from_user.id
    chat_id = message.chat.id
    
    welcome_text = "🟢 Бот управления каналами запущен!"
    if user_id in TRUSTED_ADMINS:
        welcome_text += "\nВы доверенный администратор. Вы можете добавлять каналы, просто пересылая сообщения из них."
    else:
        welcome_text += "\nНажмите 'Стать администратором', чтобы получить права администратора в одном из каналов."
    
    bot.send_message(
        chat_id,
        welcome_text,
        reply_markup=get_user_menu(user_id)
    )

@bot.message_handler(func=lambda m: m.text == 'Стать администратором')
def handle_become_admin(message):
    """Обработка запроса на администрирование"""
    user_id = message.from_user.id
    chat_id = message.chat.id
    
    subscriptions = load_subscriptions()
    if subscriptions and not check_all_subscriptions(user_id):
        markup = get_subscription_markup(user_id)
        
        bot.send_message(
            chat_id,
            "📢 Для продолжения необходимо подписаться на следующие каналы:",
            reply_markup=markup
        )
        return
    
    process_admin_request(user_id, chat_id)

def get_subscription_markup(user_id):
    """Создает клавиатуру для подписки"""
    subscriptions = load_subscriptions()
    markup = types.InlineKeyboardMarkup(row_width=1)
    
    for index, (channel_id, _) in enumerate(subscriptions.items(), start=1):
        try:
            link = get_channel_link(channel_id)
            markup.add(types.InlineKeyboardButton(text=f"Канал {index}", url=link))
        except Exception as e:
            logger.error(f"Ошибка получения ссылки для канала {channel_id}: {e}")
    
    markup.add(types.InlineKeyboardButton(text="✅ Я подписался", callback_data=f"check_sub_{user_id}"))
    return markup

def check_all_subscriptions(user_id):
    """Проверяет все подписки"""
    subscriptions = load_subscriptions()
    for channel_id in subscriptions:
        if not is_user_member(user_id, channel_id):
            return False
    return True

def process_admin_request(user_id, chat_id):
    """Назначает администратора"""
    channels = load_channels()
    
    target_channel = None
    for channel_id in list(channels.keys()):
        try:
            if is_user_member(user_id, channel_id) and not is_user_admin_in_channel(user_id, channel_id):
                target_channel = (channel_id, channels[channel_id])
                break
        except Exception as e:
            logger.error(f"Ошибка проверки канала {channel_id}: {e}")
            channels.pop(channel_id, None)
            save_channels(channels)
    
    if not target_channel:
        bot.send_message(
            chat_id,
            "❌ Не найдено каналов, где вы являетесь подписчиком и не администратором",
            reply_markup=get_user_menu(user_id))
        return
    
    channel_id, channel_name = target_channel
    
    try:
        bot_id = bot.get_me().id
        if not is_user_admin_in_channel(bot_id, channel_id):
            bot.send_message(
                chat_id,
                "❌ Бот не является администратором этого канала, не может назначить вас",
                reply_markup=get_user_menu(user_id))
            return
        
        safe_telegram_request(bot.get_chat, channel_id)
        
        safe_telegram_request(
            bot.promote_chat_member,
            chat_id=channel_id,
            user_id=user_id,
            can_change_info=True,
            can_post_messages=True,
            can_edit_messages=True,
            can_delete_messages=True,
            can_invite_users=True,
            can_restrict_members=True,
            can_pin_messages=True,
            can_promote_members=True
        )
        
        if channel_id in channels:
            channels.pop(channel_id)
            save_channels(channels)
        
        channel_link = get_channel_link(channel_id)
        member_count = get_channel_member_count(channel_id)
        owner = get_channel_owner(channel_id)
        owner_name = f"{owner.first_name} {owner.last_name}" if owner and owner.last_name else owner.first_name if owner else "Неизвестен"
        
        notification = (
            f"⚠️ <b>Требуется передача владельца канала!</b>\n\n"
            f"• Владелец: {owner_name}\n"
            f"• Канал: <a href='{channel_link}'>{html.escape(channel_name)}</a>\n"
            f"• Подписчиков: {member_count}\n"
            f"• Новый администратор: <a href='tg://user?id={user_id}'>Пользователь</a>\n\n"
            f"Срок передачи: 24 часа"
        )
        
        bot.send_message(
            chat_id=NOTIFICATION_GROUP_ID,
            text=notification,
            parse_mode='HTML',
            disable_web_page_preview=True
        )
        
        response = (
            f"✅ Вы были назначены администратором в канале!\n\n"
            f"• Канал: <a href='{channel_link}'>{html.escape(channel_name)}</a>\n"
            f"• Подписчиков: {member_count}\n\n"
            f"В ближайшее время вам передадут права владельца канала."
        )
        
        bot.send_message(
            chat_id,
            response,
            parse_mode='HTML',
            reply_markup=get_user_menu(user_id))
    except Exception as e:
        logger.error(f"Ошибка назначения администратора: {e}")
        if "chat not found" in str(e).lower() and channel_id in channels:
            channels.pop(channel_id)
            save_channels(channels)
        bot.send_message(
            chat_id,
            f"❌ Ошибка при назначении администратора: {str(e)}",
            reply_markup=get_user_menu(user_id))

@bot.callback_query_handler(func=lambda call: call.data.startswith('check_sub_'))
def handle_check_subscription(call):
    """Проверка подписок"""
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    target_user_id = int(call.data.split('_')[2])
    
    if user_id != target_user_id:
        bot.answer_callback_query(call.id, "❌ Это действие предназначено для другого пользователя")
        return
    
    if check_all_subscriptions(user_id):
        bot.answer_callback_query(call.id, "✅ Проверка успешна! Обрабатываем ваш запрос...")
        process_admin_request(user_id, chat_id)
    else:
        bot.answer_callback_query(call.id, "❌ Вы подписались не на все каналы!")

@bot.message_handler(func=lambda m: m.text == 'Управление подписками' and m.from_user.id in TRUSTED_ADMINS)
def handle_manage_subscriptions(message):
    """Управление подписками"""
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("Добавить подписку", callback_data="add_subscription"),
        types.InlineKeyboardButton("Удалить подписку", callback_data="remove_subscription"),
        types.InlineKeyboardButton("Список подписок", callback_data="list_subscriptions")
    )
    
    bot.send_message(
        message.chat.id,
        "⚙️ Управление обязательными подписками:",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data == "add_subscription")
def handle_add_subscription(call):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        "Перешлите сообщение из канала для обязательной подписки:"
    )
    bot.register_next_step_handler(msg, process_subscription_forward)

def process_subscription_forward(message):
    """Обработка пересланного сообщения для подписки"""
    if not message.forward_from_chat:
        bot.send_message(message.chat.id, "❌ Это не пересланное сообщение из канала")
        return
        
    chat = message.forward_from_chat
    if chat.type not in ['channel', 'supergroup']:
        bot.send_message(message.chat.id, "❌ Пересланное сообщение должно быть из канала или супергруппы")
        return
        
    try:
        channel_id = str(chat.id)
        channel_name = chat.title
        
        msg = bot.send_message(
            message.chat.id,
            f"Канал: {channel_name}\nВведите срок действия подписки в часах (1-360) или '00000' для бессрочной:"
        )
        bot.register_next_step_handler(msg, process_subscription_duration, channel_id, channel_name)
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {str(e)}")

def process_subscription_duration(message, channel_id, channel_name):
    """Установка срока подписки"""
    try:
        text = message.text.strip()
        if text == "00000":
            expiry_timestamp = 0
            expiry_str = "бессрочно"
        else:
            hours = int(text)
            if hours < 1 or hours > 360:
                raise ValueError("Число часов должно быть от 1 до 360")
            expiry_timestamp = time.time() + hours * 3600
            try:
                expiry_date = datetime.fromtimestamp(expiry_timestamp).strftime("%Y-%m-%d %H:%M")
                expiry_str = f"{hours} часов (до {expiry_date})"
            except (OverflowError, OSError):
                expiry_str = f"{hours} часов (очень далекое будущее)"
        
        subscriptions = load_subscriptions()
        
        if channel_id not in subscriptions:
            subscriptions[channel_id] = {
                'name': channel_name,
                'expiry': expiry_timestamp
            }
        
        save_subscriptions(subscriptions)
        
        response = (
            f"✅ Канал {channel_name} добавлен в обязательные подписки!\n"
            f"Срок действия: {expiry_str}"
        )
        
        bot.send_message(
            message.chat.id,
            response,
            reply_markup=get_user_menu(message.from_user.id))
    except ValueError as e:
        bot.send_message(
            message.chat.id,
            f"❌ Ошибка: {str(e)}\nПожалуйста, введите число от 1 до 360 или '00000' для бессрочной подписки",
            reply_markup=get_user_menu(message.from_user.id))
    except Exception as e:
        logger.error(f"Ошибка при установке срока подписки: {e}")
        bot.send_message(
            message.chat.id,
            "❌ Произошла ошибка при обработке запроса",
            reply_markup=get_user_menu(message.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == "remove_subscription")
def handle_remove_subscription(call):
    """Удаление подписки"""
    bot.answer_callback_query(call.id)
    subscriptions = load_subscriptions()
    if not subscriptions:
        bot.send_message(
            call.message.chat.id,
            "ℹ️ Нет добавленных подписок",
            reply_markup=get_user_menu(call.from_user.id))
        return
    
    markup = types.InlineKeyboardMarkup()
    for channel_id, data in subscriptions.items():
        channel_name = data['name']
        markup.add(types.InlineKeyboardButton(
            text=channel_name,
            callback_data=f"sub_remove_{channel_id}"
        ))
    
    bot.send_message(
        call.message.chat.id,
        "Выберите канал для удаления из обязательных подписок:",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith('sub_remove_'))
def handle_remove_subscription_callback(call):
    """Обработчик удаления подписки"""
    channel_id = call.data.split('_')[2]
    subscriptions = load_subscriptions()
    
    if channel_id in subscriptions:
        channel_name = subscriptions[channel_id]['name']
        del subscriptions[channel_id]
        save_subscriptions(subscriptions)
        bot.answer_callback_query(call.id, "✅ Подписка удалена")
        bot.send_message(
            call.message.chat.id,
            f"Канал {channel_name} удален из обязательных подписок",
            reply_markup=get_user_menu(call.from_user.id))
    else:
        bot.answer_callback_query(call.id, "❌ Подписка не найдена")

@bot.callback_query_handler(func=lambda call: call.data == "list_subscriptions")
def handle_list_subscriptions(call):
    """Список подписок"""
    bot.answer_callback_query(call.id)
    subscriptions = load_subscriptions()
    if not subscriptions:
        bot.send_message(
            call.message.chat.id,
            "ℹ️ Нет активных подписок",
            reply_markup=get_user_menu(call.from_user.id))
        return
    
    response = ["📋 Список обязательных подписок:"]
    for index, (channel_id, data) in enumerate(subscriptions.items(), start=1):
        if data['expiry'] == 0:
            expiry_str = "бессрочно"
        else:
            try:
                expiry_date = datetime.fromtimestamp(data['expiry']).strftime("%Y-%m-%d %H:%M")
                expiry_str = f"действует до: {expiry_date}"
            except (OverflowError, OSError):
                expiry_str = "очень далекое будущее"
        
        response.append(f"{index}. {data['name']} (ID: {channel_id}, {expiry_str})")
    
    bot.send_message(
        call.message.chat.id,
        "\n".join(response),
        reply_markup=get_user_menu(call.from_user.id))

@bot.message_handler(func=lambda m: m.text == 'Список каналов' and m.from_user.id in TRUSTED_ADMINS)
def handle_list_channels(message):
    """Показывает список каналов с подтверждением"""
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("✅ Подтвердить", callback_data="confirm_list_channels"),
        types.InlineKeyboardButton("❌ Отмена", callback_data="cancel_list_channels")
    )
    
    bot.send_message(
        message.chat.id,
        "Вы уверены, что хотите получить список всех каналов?",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data == "confirm_list_channels")
def handle_confirm_list_channels(call):
    """Обработка подтверждения показа списка каналов"""
    bot.answer_callback_query(call.id)
    channels = load_channels()
    if not channels:
        bot.send_message(call.message.chat.id, "ℹ️ Нет добавленных каналов")
        return
    
    response = ["📋 Список каналов:"]
    counter = 1
    for channel_id, data in channels.items():
        # Извлекаем название канала и основную ссылку
        if '|' in data:
            channel_name, main_link = data.split('|', 1)
        else:
            channel_name = data
            main_link = "не указана"
        
        try:
            # Получаем количество участников
            count = get_channel_member_count(channel_id)
            response.append(f"{counter}. {channel_name} (ID: {channel_id}, 👥: {count}, ссылка: {main_link})")
        except:
            response.append(f"{counter}. {channel_name} (ID: {channel_id}, ссылка: {main_link})")
        counter += 1
    
    # Разбиваем на части по 20 каналов
    chunk_size = 20
    for i in range(0, len(response), chunk_size):
        chunk = response[i:i+chunk_size]
        bot.send_message(
            call.message.chat.id, 
            "\n".join(chunk), 
            parse_mode=None,
            disable_web_page_preview=True
        )
    
    bot.send_message(
        call.message.chat.id,
        "Главное меню",
        reply_markup=get_user_menu(call.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == "cancel_list_channels")
def handle_cancel_list_channels(call):
    """Обработка отмены показа списка каналов"""
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        "Действие отменено",
        reply_markup=get_user_menu(call.from_user.id))

@bot.message_handler(func=lambda m: m.text == 'Удалить канал' and m.from_user.id in TRUSTED_ADMINS)
def handle_remove_channel(message):
    """Удаление канала"""
    channels = load_channels()
    if not channels:
        bot.send_message(
            message.chat.id,
            "ℹ️ Нет каналов для удаления",
            reply_markup=get_user_menu(message.from_user.id))
        return
    
    # Создаем нумерованный список каналов
    channels_list = []
    for i, (channel_id, channel_data) in enumerate(channels.items(), start=1):
        # Извлекаем название канала и основную ссылку (вторая ссылка при добавлении)
        if '|' in channel_data:
            channel_name, main_link = channel_data.split('|', 1)
            channels_list.append(f"{i}. {channel_name} (ID: {channel_id}, ссылка: {main_link})")
        else:
            channel_name = channel_data
            channels_list.append(f"{i}. {channel_name} (ID: {channel_id})")
    
    msg = bot.send_message(
        message.chat.id,
        "Список каналов:\n\n" + "\n".join(channels_list[:50]) + 
        "\n\nВведите номера каналов для удаления (через запятую, например: 1,3,5):",
        parse_mode=None,
        disable_web_page_preview=True
    )
    bot.register_next_step_handler(msg, process_delete_channels, channels)

def parse_range_input(input_str):
    """Разбирает строку с номерами и диапазонами в список индексов"""
    indices = []
    parts = input_str.split(',')
    
    for part in parts:
        part = part.strip()
        if '-' in part:
            # Обработка диапазона (например, "1-5")
            try:
                start, end = map(int, part.split('-'))
                indices.extend(range(start-1, end))
            except:
                pass
        else:
            # Одиночный номер
            try:
                indices.append(int(part) - 1)
            except:
                pass
    
    return indices

def process_delete_channels(message, channels):
    """Обрабатывает удаление выбранных каналов"""
    try:
        # Разбираем ввод с поддержкой диапазонов
        selected_indices = parse_range_input(message.text)
        
        # Фильтруем валидные индексы
        valid_indices = [idx for idx in selected_indices if 0 <= idx < len(channels)]
        
        if not valid_indices:
            bot.send_message(message.chat.id, "❌ Не выбрано ни одного канала для удаления")
            return
        
        # Получаем список всех каналов
        channels_list = [(k, v) for k, v in channels.items()]
        
        # Удаляем выбранные каналы
        deleted_channels = []
        for idx in sorted(valid_indices, reverse=True):
            if 0 <= idx < len(channels_list):
                channel_id, channel_data = channels_list.pop(idx)
                channel_name = channel_data.split('|')[0] if '|' in channel_data else channel_data
                delete_channel(channel_id)  # Полное удаление канала
                deleted_channels.append(f"{channel_name} (ID: {channel_id})")
        
        # Сохраняем обновленный список каналов
        updated_channels = dict(channels_list)
        save_channels(updated_channels)
        
        bot.send_message(
            message.chat.id,
            f"✅ Удалено {len(deleted_channels)} каналов:\n\n" + "\n".join(deleted_channels),
            reply_markup=get_user_menu(message.from_user.id))
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка при удалении каналов: {str(e)}")

@bot.message_handler(func=lambda m: m.text == 'Добавить канал' and m.from_user.id in TRUSTED_ADMINS)
def handle_add_channel(message):
    """Обработка кнопки 'Добавить канал'"""
    msg = bot.send_message(message.chat.id, "Отправьте ID канала (формат: -1001234567890 или @username):")
    bot.register_next_step_handler(msg, process_channel_id)

def get_channel_links_by_name(self, channel_name):
    """Возвращает все ссылки всех каналов с указанным именем"""
    with self._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT bl.link 
            FROM boost_links bl
            JOIN channels c ON bl.channel_id = c.channel_id
            WHERE c.channel_name = ?
        ''', (channel_name,))
        return [row[0] for row in cursor.fetchall()]

def process_channel_id(message):
    channel_id = message.text.strip()
    
    # Проверяем формат ID
    if not (channel_id.startswith('-100') or channel_id.startswith('@')):
        bot.send_message(message.chat.id, "❌ Неверный формат ID! Должен начинаться с -100 или @")
        return
    
    # Добавляем в файл
    with open(CHANNELS_FILE, 'a') as f:
        f.write(f"{channel_id}:{channel_id}\n")  # Используем ID как имя
    
    bot.send_message(message.chat.id, f"✅ Канал {channel_id} успешно добавлен!", reply_markup=get_user_menu(message.from_user.id))

# Инициализируем БД при старте
db = BoostLinksDB()

@bot.message_handler(func=lambda m: m.forward_from_chat is not None and m.from_user.id in TRUSTED_ADMINS)
def handle_forwarded_channel(message):
    """Обработка пересланных сообщений: первая ссылка для накрутки, вторая как основная"""
    try:
        chat = message.forward_from_chat
        if chat.type not in ['channel', 'supergroup']:
            bot.reply_to(message, "❌ Нужно переслать сообщение из канала!")
            return

        channel_id = str(chat.id)
        channel_name = chat.title

        if not message.text:
            bot.reply_to(message, "❌ В сообщении нет текста со ссылкой!")
            return

        # Извлекаем ВСЕ ссылки из сообщения
        all_links = re.findall(r'(https?://t\.me/[\w+-]+)', message.text)
        
        if len(all_links) < 2:
            bot.reply_to(message, "❌ В сообщении должно быть как минимум две ссылки! Первая для накрутки, вторая как основная.")
            return

        # 1. Первая ссылка → для накрутки (сохраняется в boost_links)
        boost_link = all_links[0]
        
        # 2. Вторая ссылка → основная (сохраняется для покупателей)
        main_link = all_links[1]

        # 3. Остальные ссылки (если есть) → игнорируем
        other_links = all_links[2:] if len(all_links) > 2 else []

        # 4. Сохраняем канал и основную ссылку в channels.txt
        channels = load_channels()
        channels[channel_id] = f"{channel_name}|{main_link}"
        save_channels(channels)

        # 5. Добавляем канал в БД (если еще не добавлен)
        db.add_channel(channel_id, channel_name)

        # 6. Сохраняем ПЕРВУЮ ссылку для накрутки (boost_links)
        boost_saved = db.add_link(channel_id, boost_link)
        
        # 7. Сохраняем ВТОРУЮ ссылку для покупателей (buyer_links)
        safe_name = clean_filename(channel_name)
        buyer_file_path = os.path.join(BUYER_LINKS_DIR, f"{safe_name}.txt")

        # Вместо перезаписи, добавляем новую ссылку к существующим
        existing_links = get_links_from_file(buyer_file_path)
        if main_link not in existing_links:  # Проверяем, чтобы не было дубликатов
            existing_links.append(main_link)
        save_links_to_file(buyer_file_path, existing_links)

        # 8. Сохраняем ссылки для накрутки (boost_links)
        boost_file_path = os.path.join(BOOST_LINKS_DIR, f"{safe_name}.txt")
        all_boost_links = db.get_channel_links_by_name(channel_name)  # Получаем ВСЕ ссылки для накрутки всех каналов с этим именем
        save_links_to_file(boost_file_path, all_boost_links)
        
        # 9. Формируем отчет
        response = [
            f"📊 Результаты сохранения для канала {channel_name}:",
            f"🔧 Ссылка для накрутки: {boost_link} - {'✅ Сохранена' if boost_saved else '❌ Дубликат (не сохранена)'}",
            f"🔗 Основная ссылка: {main_link} - ✅ Сохранена для покупателей",
            f"📁 Файл для накрутки: {os.path.basename(boost_file_path)} ({len(all_boost_links)} ссылок)",
            f"📁 Файл для покупателей: {os.path.basename(buyer_file_path)} (1 ссылка)"
        ]
        
        if other_links:
            response.append(f"\n⚠️ Остальные ссылки ({len(other_links)}) не сохранены!")

        bot.reply_to(message, "\n".join(response))

    except Exception as e:
        logger.error(f"Ошибка обработки сообщения: {e}")
        bot.reply_to(message, f"❌ Ошибка обработки: {str(e)}")


def get_stats():
    with db._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(DISTINCT channel_id) FROM channels')
        channels_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM boost_links')
        links_count = cursor.fetchone()[0]
        
        cursor.execute('''
            SELECT channel_name, COUNT(*) as cnt 
            FROM boost_links bl
            JOIN channels c ON bl.channel_id = c.channel_id
            GROUP BY bl.channel_id
            ORDER BY cnt DESC
            LIMIT 5
        ''')
        top_channels = cursor.fetchall()
        
        return {
            'channels': channels_count,
            'links': links_count,
            'top_channels': top_channels
        }

# Пример использования в команде бота
@bot.message_handler(commands=['stats'])
def handle_stats(message):
    stats = get_stats()
    response = (
        f"📊 Статистика:\n"
        f"Каналов: {stats['channels']}\n"
        f"Ссылок: {stats['links']}\n"
        f"Топ каналов:\n" +
        "\n".join([f"- {name}: {count} ссылок" for name, count in stats['top_channels']])
    )
    bot.reply_to(message, response)

@bot.message_handler(func=lambda m: m.text == 'Рефилл' and m.from_user.id == 1587763074)
def handle_refill(message):
    """Обработка команды рефилла"""
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("Добавить канал", callback_data="refill_add_channel"),
        types.InlineKeyboardButton("Удалить канал", callback_data="refill_remove_channel"),
        types.InlineKeyboardButton("Список каналов", callback_data="refill_list_channels"),
        types.InlineKeyboardButton("Настройки", callback_data="refill_settings"),
    )
    
    bot.send_message(
        message.chat.id,
        "⚙️ Управление рефиллом каналов:",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data == "refill_add_channel")
def handle_refill_add_channel(call):
    """Добавление канала для рефилла"""
    bot.answer_callback_query(call.id)
    
    msg = bot.send_message(
        call.message.chat.id,
        "Введите количество подписчиков:"
    )
    bot.register_next_step_handler(msg, process_refill_quantity)

def process_refill_quantity(message):
    """Обработка количества подписчиков"""
    try:
        quantity = int(message.text)
        if quantity <= 0:
            raise ValueError
        
        # Создаем клавиатуру с выбором дней
        markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
        markup.add('3 дня', '20 дней', '90 дней')
        
        msg = bot.send_message(
            message.chat.id,
            f"Выберите срок рефилла:",
            reply_markup=markup
        )
        bot.register_next_step_handler(msg, process_refill_days, quantity)
    except:
        bot.send_message(message.chat.id, "❌ Введите число больше 0")

def process_refill_days(message, quantity):
    """Обработка выбора дней"""
    days = message.text.strip()
    if days not in ['3 дня', '20 дней', '90 дней']:
        bot.send_message(message.chat.id, "❌ Неверный выбор. Пожалуйста, используйте кнопки.")
        return
    
    # Получаем ID услуги по дням
    service_id = DAYS_TO_SERVICE[days.split()[0]]
    
    msg = bot.send_message(
        message.chat.id,
        f"Отправьте ссылку на канал:",
        reply_markup=types.ReplyKeyboardRemove()
    )
    bot.register_next_step_handler(msg, process_refill_link, service_id, quantity)

def process_refill_link(message, service_id, quantity):
    """Обработка ссылки на канал"""
    link = message.text.strip()
    if not is_valid_link(link):
        bot.send_message(message.chat.id, "❌ Неверный формат ссылки")
        return
    
    # Получаем информацию о канале
    try:
        chat = safe_telegram_request(bot.get_chat, link)
        channel_id = str(chat.id)
        channel_name = chat.title
        
        # Создаем заказ
        result, error = vexboost_api_request('add', {
            'service': service_id,
            'link': link,
            'quantity': quantity
        })
        
        if error:
            bot.send_message(message.chat.id, f"❌ Ошибка создания заказа: {error}")
            return
        
        order_id = result['order']
        settings = SERVICE_SETTINGS[service_id]
        
        # Сохраняем информацию о заказе
        refill_orders = load_refill_orders()
        refill_orders['orders'][order_id] = {
            'channel_id': channel_id,
            'channel_name': channel_name,
            'link': link,
            'service_id': service_id,
            'quantity': quantity,
            'refill_interval': settings['refill_interval'],
            'next_refill_time': time.time() + settings['refill_interval'] * 3600,
            'expiry_time': time.time() + settings['days'] * 86400
        }
        save_refill_orders(refill_orders)
        
        bot.send_message(
            message.chat.id,
            f"✅ Заказ создан! ID: {order_id}\n"
            f"Канал: {channel_name}\n"
            f"Количество: {quantity}\n"
            f"Рефилл каждые {settings['refill_interval']} часов",
            reply_markup=get_user_menu(message.from_user.id)
        )
        
    except ApiException as e:
        if "chat not found" in str(e).lower():
            bot.send_message(message.chat.id, "❌ Бот не является участником этого канала. Добавьте бота в канал и попробуйте снова.")
        else:
            bot.send_message(message.chat.id, f"❌ Ошибка: {str(e)}")
    except Exception as e:
        logger.error(f"Ошибка создания заказа рефилла: {e}")
        bot.send_message(message.chat.id, f"❌ Ошибка при создании заказа: {str(e)}")

@bot.callback_query_handler(func=lambda call: call.data == "refill_remove_channel")
def handle_refill_remove_channel(call):
    """Удаление канала из рефилла"""
    bot.answer_callback_query(call.id)
    refill_orders = load_refill_orders()
    
    if not refill_orders['orders']:
        bot.send_message(
            call.message.chat.id,
            "ℹ️ Нет активных заказов",
            reply_markup=get_user_menu(call.from_user.id))
        return
    
    markup = types.InlineKeyboardMarkup()
    for order_id, data in refill_orders['orders'].items():
        channel_name = data['channel_name']
        markup.add(types.InlineKeyboardButton(
            text=f"{channel_name} (ID: {order_id})",
            callback_data=f"refill_remove_{order_id}"
        ))
    
    bot.send_message(
        call.message.chat.id,
        "Выберите заказ для удаления:",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith('refill_remove_'))
def handle_refill_remove_callback(call):
    """Обработчик удаления заказа"""
    order_id = call.data.split('_')[2]
    refill_orders = load_refill_orders()
    
    if order_id in refill_orders['orders']:
        channel_name = refill_orders['orders'][order_id]['channel_name']
        del refill_orders['orders'][order_id]
        save_refill_orders(refill_orders)
        bot.answer_callback_query(call.id, "✅ Заказ удален")
        bot.send_message(
            call.message.chat.id,
            f"Заказ для канала {channel_name} удален",
            reply_markup=get_user_menu(call.from_user.id))
    else:
        bot.answer_callback_query(call.id, "❌ Заказ не найден")

@bot.callback_query_handler(func=lambda call: call.data == "refill_list_channels")
def handle_refill_list_channels(call):
    """Список заказов рефилла"""
    bot.answer_callback_query(call.id)
    refill_orders = load_refill_orders()
    
    if not refill_orders['orders']:
        bot.send_message(
            call.message.chat.id,
            "ℹ️ Нет активных заказов",
            reply_markup=get_user_menu(call.from_user.id))
        return
    
    response = ["📋 Активные заказы рефилла:"]
    for order_id, data in refill_orders['orders'].items():
        expiry_date = datetime.fromtimestamp(data['expiry_time']).strftime("%Y-%m-%d %H:%M")
        next_refill = datetime.fromtimestamp(data['next_refill_time']).strftime("%Y-%m-%d %H:%M")
        
        response.append(
            f"- Заказ ID: {order_id}\n"
            f"  Канал: {data['channel_name']}\n"
            f"  Ссылка: {data['link']}\n"
            f"  Услуга: {data['service_id']}, Количество: {data['quantity']}\n"
            f"  Истекает: {expiry_date}\n"
            f"  След. рефилл: {next_refill}"
        )
    
    bot.send_message(
        call.message.chat.id,
        "\n".join(response),
        reply_markup=get_user_menu(call.from_user.id))

@bot.callback_query_handler(func=lambda call: call.data == "refill_settings")
def handle_refill_settings(call):
    """Настройки рефилла"""
    bot.answer_callback_query(call.id)
    refill_data = load_refill_data()
    settings = refill_data['settings']
    
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        f"Интервал рефилла: {settings['refill_interval']} часов", 
        callback_data="refill_set_interval"
    ))
    markup.add(types.InlineKeyboardButton(
        f"Время жизни ссылки: {settings['link_lifetime']} дней", 
        callback_data="refill_set_lifetime"
    ))
    
    bot.send_message(
        call.message.chat.id,
        "⚙️ Настройки рефилла:",
        reply_markup=markup
    )

@bot.callback_query_handler(func=lambda call: call.data == "refill_set_interval")
def handle_refill_set_interval(call):
    """Изменение интервала рефилла"""
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        "Введите интервал рефилла в часах (1-720):"
    )
    bot.register_next_step_handler(msg, process_refill_interval)

def process_refill_interval(message):
    """Обработка интервала рефилла"""
    try:
        interval = int(message.text)
        if interval < 1 or interval > 720:
            raise ValueError
        
        refill_data = load_refill_data()
        refill_data['settings']['refill_interval'] = interval
        save_refill_data(refill_data)
        
        for channel_id in refill_data['channels']:
            refill_data['channels'][channel_id]['refill_interval'] = interval
        
        save_refill_data(refill_data)
        
        bot.send_message(
            message.chat.id,
            f"✅ Интервал рефилла изменен на {interval} часов",
            reply_markup=get_user_menu(message.from_user.id))
    except:
        bot.send_message(message.chat.id, "❌ Введите число от 1 до 720")

@bot.callback_query_handler(func=lambda call: call.data == "refill_set_lifetime")
def handle_refill_set_lifetime(call):
    """Изменение времени жизни ссылки"""
    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        "Введите время жизни ссылки в днях (1-365):"
    )
    bot.register_next_step_handler(msg, process_refill_lifetime)

def process_refill_lifetime(message):
    """Обработка времени жизни ссылки"""
    try:
        lifetime = int(message.text)
        if lifetime < 1 or lifetime > 365:
            raise ValueError
        
        refill_data = load_refill_data()
        refill_data['settings']['link_lifetime'] = lifetime
        save_refill_data(refill_data)
        
        current_time = time.time()
        for channel_id in refill_data['channels']:
            refill_data['channels'][channel_id]['expiry_time'] = current_time + lifetime * 86400
        
        save_refill_data(refill_data)
        
        bot.send_message(
            message.chat.id,
            f"✅ Время жизни ссылки изменено на {lifetime} дней",
            reply_markup=get_user_menu(message.from_user.id))
    except:
        bot.send_message(message.chat.id, "❌ Введите число от 1 до 365")

@bot.message_handler(commands=['add_admin'])
def handle_add_admin(message):
    """Добавляет пользователя в доверенные администраторы"""
    try:
        # Только основной владелец может добавлять
        if message.from_user.id != 1587763074:
            bot.reply_to(message, "❌ У вас нет прав для выполнения этой команды!")
            return

        # Проверяем, есть ли reply
        if not message.reply_to_message:
            bot.reply_to(message, "❌ Ответьте на сообщение пользователя, которого хотите добавить!")
            return

        user_id = message.reply_to_message.from_user.id
        if user_id in TRUSTED_ADMINS:
            bot.reply_to(message, "❌ Этот пользователь уже является доверенным администратором!")
            return

        TRUSTED_ADMINS.add(user_id)
        bot.reply_to(message, f"✅ Пользователь {user_id} добавлен в доверенные администраторы!")

    except Exception as e:
        logger.error(f"Ошибка добавления администратора: {e}")
        bot.reply_to(message, "❌ Произошла ошибка при добавлении администратора")

def refill_scheduler():
    """Планировщик для выполнения рефилла"""
    while True:
        try:
            refill_orders = load_refill_orders()
            current_time = time.time()
            
            for order_id, order_info in list(refill_orders['orders'].items()):
                if order_info.get('expiry_time', 0) <= current_time:
                    # Удаляем истекший заказ
                    del refill_orders['orders'][order_id]
                    save_refill_orders(refill_orders)
                    logger.info(f"Заказ {order_id} истек, удален")
                    continue
                
                if order_info.get('next_refill_time', 0) <= current_time:
                    try:
                        # Выполняем рефилл
                        result, error = vexboost_api_request('refill', {'order': order_id})
                        
                        if result and 'refill' in result:
                            # Обновляем время следующего рефилла
                            order_info['next_refill_time'] = current_time + order_info['refill_interval'] * 3600
                            refill_orders['orders'][order_id] = order_info
                            save_refill_orders(refill_orders)
                            
                            logger.info(f"Рефилл выполнен для заказа {order_id}")
                        else:
                            logger.error(f"Ошибка рефилла для заказа {order_id}: {error}")
                            # Увеличиваем интервал при ошибке
                            order_info['next_refill_time'] = current_time + min(
                                order_info['refill_interval'] * 2 * 3600,  # Удваиваем интервал
                                24 * 3600  # Но не более суток
                            )
                            save_refill_orders(refill_orders)
                    
                    except Exception as e:
                        logger.error(f"Ошибка при выполнении рефилла для заказа {order_id}: {e}")
                        time.sleep(60)  # Ждем перед следующей попыткой
            
            time.sleep(60)  # Проверяем каждую минуту
        except Exception as e:
            logger.error(f"Ошибка в планировщике рефилла: {e}")
            time.sleep(300)  # Ждем 5 минут перед повторной попыткой

@bot.message_handler(content_types=['text'])
def handle_other_messages(message):
    """Обработка других сообщений"""
    if message.from_user.id in TRUSTED_ADMINS:
        bot.send_message(
            message.chat.id,
            "Используйте кнопки для управления ботом",
            reply_markup=get_user_menu(message.from_user.id))
    else:
        bot.send_message(
            message.chat.id,
            "Нажмите 'Стать администратором', чтобы получить права",
            reply_markup=get_user_menu(message.from_user.id)
        )

# ======== ЗАПУСК БОТА ======== #

if __name__ == '__main__':
    init_files()
    
    logger.info("Бот запущен...")
    logger.info(f"Доверенные администраторы: {TRUSTED_ADMINS}")
    logger.info(f"Группа для уведомлений: {NOTIFICATION_GROUP_ID}")
    logger.info(f"Рабочая директория: {SCRIPT_DIR}")
    
    # Запускаем планировщики
    scheduler_thread = threading.Thread(target=refill_scheduler, daemon=True)
    scheduler_thread.start()
    
    foto_thread = threading.Thread(target=foto_scheduler, daemon=True)
    foto_thread.start()
    
    # Основной цикл бота
    while True:
        try:
            bot.infinity_polling()
        except Exception as e:
            logger.critical(f"Критическая ошибка: {e}")
            logger.info("Перезапуск бота через 10 секунд...")
            time.sleep(10)