
import asyncio
import json
import uuid
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple, Set
from urllib.parse import quote
import logging
from logging.handlers import RotatingFileHandler
import requests
import urllib3
import subprocess
from aiogram import Bot, Dispatcher, F
import paramiko
from collections import Counter
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, FSInputFile, InlineKeyboardButton
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
BOT_TOKEN = '8434645869:AAFFuCtoNNrjpeNB6S5BKWvPIrctbS1hPlc'
USERS_DB_PATH = 'users.json'
PER_PAGE = 20
AUTHORIZED_USERS = [967438480]
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
session = requests.Session()
session.verify = False
session.headers.update({'User-Agent': 'tg-3xui-bot/1.6'})
_script_dir = os.path.dirname(os.path.abspath(__file__))
_logs_dir = os.environ.get('LOG_DIR') or os.path.join(_script_dir, 'logs')
try:
    os.makedirs(_logs_dir, exist_ok=True)
except Exception:
    _logs_dir = _script_dir
logger = logging.getLogger('tg-3xui-bot')
logger.setLevel(logging.DEBUG)
for _h in list(logger.handlers):
    logger.removeHandler(_h)
_fmt = logging.Formatter('%(asctime)s | %(levelname)s | %(name)s | %(message)s')
ch = logging.StreamHandler(sys.stdout)
ch.setLevel(logging.DEBUG)
ch.setFormatter(_fmt)
logger.addHandler(ch)
_log_file = os.path.join(_logs_dir, 'bot.log')
try:
    fh = RotatingFileHandler(_log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(_fmt)
    logger.addHandler(fh)
    logger.debug(f'Логирование в файл: {_log_file}')
except Exception as _e:
    logger.warning(f'Не удалось открыть файл лога: {_e!r}. Будут только консольные логи.')

def escape_markdown(text: str) -> str:
    """Escapes characters for Telegram's MarkdownV1."""
    if not isinstance(text, str):
        text = str(text)
    escape_chars = r'_*`['
    for char in escape_chars:
        text = text.replace(char, f'\\{char}')
    return text

def load_users() -> Dict[str, Any]:
    if not os.path.exists(USERS_DB_PATH):
        return {}
    try:
        with open(USERS_DB_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        logger.exception('load_users error')
        return {}

def save_users(data: Dict[str, Any]) -> None:
    try:
        with open(USERS_DB_PATH, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception:
        logger.exception('save_users error')

def ensure_user_struct(uid: str):
    users = load_users()
    if uid not in users:
        users[uid] = {'panels': {}}
        save_users(users)

def get_user_panels(uid: str) -> Dict[str, Dict[str, str]]:
    users = load_users()
    return users.get(uid, {}).get('panels', {})

def get_user_alerts(uid: str) -> Dict[str, Any]:
    users = load_users()
    return users.get(uid, {}).get('alerts', {})

def set_user_alerts(uid: str, panel_name: str, cfg: Dict[str, Any]):
    users = load_users()
    users.setdefault(uid, {}).setdefault('alerts', {})
    users[uid]['alerts'][panel_name] = cfg
    save_users(users)

def generate_uuid() -> str:
    return str(uuid.uuid4())

def generate_random_string(length: int=8) -> str:
    import secrets
    alphabet = '0123456789abcdef'
    return ''.join((secrets.choice(alphabet) for _ in range(length)))

def host_from_panel_url(panel_url: str) -> str:
    try:
        host_part = panel_url.split('//', 1)[1].split('/', 1)[0]
        base_host = host_part.split(':', 1)[0]
        return base_host
    except Exception as e:
        logger.warning('host_from_panel_url fallback for %s: %s', panel_url, e)
        return panel_url

def _to_dict(x):
    if isinstance(x, dict):
        return x
    if isinstance(x, str):
        try:
            return json.loads(x)
        except Exception:
            return {}
    return {}

def _deep_find_first(obj, candidate_keys: Set[str]):
    stack = [obj]
    seen = set()
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in candidate_keys:
                    return v
            for v in cur.values():
                stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                stack.append(v)
    return None

def _safe_quote(s: str) -> str:
    try:
        return quote(s, safe='')
    except Exception:
        return s

def now_ms() -> int:
    return int(time.time() * 1000)

class PanelRegistration(StatesGroup):
    waiting_for_panel_name = State()
    waiting_for_api_url = State()
    waiting_for_username = State()
    waiting_for_password = State()
    waiting_for_sub_path = State()
    waiting_for_json_path = State()
    waiting_for_sub_port = State()

class UserCreation(StatesGroup):
    waiting_for_email = State()

class UserDeletion(StatesGroup):
    waiting_for_email = State()

class UserEdit(StatesGroup):
    waiting_for_gb = State()
    waiting_for_ip = State()

class BigSub(StatesGroup):
    waiting_for_email = State()
BANLIST_PATHS = ['/usr/local/x-ui/data/banlist.json', '/usr/local/x-ui/banlist.json']

def _find_banlist_path() -> Optional[str]:
    for p in BANLIST_PATHS:
        if os.path.isfile(p):
            return p
    return None

def _load_banlist_file() -> tuple[list[str], str]:
    path = _find_banlist_path()
    if not path:
        return ([], '')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        banned = data.get('banned_ips', [])
        if not banned and isinstance(data, list):
            banned = data
        banned = [str(x).strip() for x in banned if str(x).strip()]
        return (banned, path)
    except Exception:
        logger.exception('Ошибка чтения banlist.json')
        return ([], path or '')

def _save_banlist_file(banned: list[str], path: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'banned_ips': sorted(set(banned))}, f, ensure_ascii=False, indent=2)
    except Exception:
        logger.exception('Ошибка записи banlist.json')
        raise

def _xui_restart_silent() -> None:
    try:
        subprocess.run(['x-ui', 'restart'], check=False)
    except Exception:
        subprocess.run(['systemctl', 'restart', 'x-ui'], check=False)

def api_login(panel: Dict[str, str]) -> bool:
    try:
        login_url = panel['url'].rstrip('/') + '/login/'
        data = {'username': panel['username'], 'password': panel['password']}
        resp = session.post(login_url, data=data, timeout=12)
        if resp.status_code == 200:
            j = {}
            try:
                j = resp.json() if resp.text else {}
            except Exception:
                pass
            if isinstance(j, dict) and j.get('success') or resp.cookies.get('3x-ui'):
                if '3x-ui' in resp.cookies:
                    session.cookies.set('3x-ui', resp.cookies.get('3x-ui'), path='/')
                else:
                    set_cookie = resp.headers.get('Set-Cookie', '')
                    if '3x-ui=' in set_cookie:
                        value = set_cookie.split('3x-ui=')[1].split(';', 1)[0]
                        session.cookies.set('3x-ui', value, path='/')
                return True
        logger.error('api_login failed: code=%s text=%s', resp.status_code, resp.text[:400])
        return False
    except Exception:
        logger.exception('api_login exception')
        return False

def api_inbounds_list(panel: Dict[str, str]) -> List[Dict[str, Any]]:
    try:
        url = panel['url'].rstrip('/') + '/panel/api/inbounds/list'
        resp = session.get(url, timeout=12)
        logger.debug('GET %s -> %s', url, resp.status_code)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            items = j.get('obj') or j.get('data') or (j if isinstance(j, list) else [])
            results = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                iid = it.get('id')
                remark = it.get('remark') or it.get('tag') or ''
                results.append({'id': iid, 'remark': remark, 'raw': it})
            return results
        logger.warning('api_inbounds_list HTTP %s: %.200r', resp.status_code, resp.text)
    except Exception:
        logger.exception('api_inbounds_list error')
    return []

def api_get_client_traffics(panel: Dict[str, str], email: str) -> Optional[Dict[str, Any]]:
    try:
        url = panel['url'].rstrip('/') + f'/panel/api/inbounds/getClientTraffics/{email}'
        resp = session.get(url, timeout=12)
        logger.debug('GET %s -> %s', url, resp.status_code)
        if resp.status_code != 200:
            return None
        j = resp.json() if resp.text else {}
        if not j.get('success'):
            return None
        return j.get('obj') or None
    except Exception:
        logger.exception('api_get_client_traffics error')
        return None

def api_inbound_get(panel: Dict[str, str], inbound_id: int) -> Optional[Dict[str, Any]]:
    try:
        url = panel['url'].rstrip('/') + f'/panel/api/inbounds/get/{inbound_id}'
        resp = session.get(url, timeout=12)
        logger.debug('GET %s -> %s', url, resp.status_code)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            if isinstance(j, dict):
                if isinstance(j.get('obj'), dict):
                    return j['obj']
                if isinstance(j.get('data'), dict):
                    return j['data']
                if j.get('id') == inbound_id:
                    return j
    except Exception:
        logger.exception('api_inbound_get error (primary)')
    try:
        url2 = panel['url'].rstrip('/') + '/panel/api/inbounds/list'
        resp2 = session.get(url2, timeout=12)
        logger.debug('FALLBACK GET %s -> %s', url2, resp2.status_code)
        if resp2.status_code == 200 and resp2.text:
            j2 = resp2.json()
            arr = j2.get('obj') or j2.get('data') or (j2 if isinstance(j2, list) else [])
            if isinstance(arr, list):
                for it in arr:
                    try:
                        if int(it.get('id')) == int(inbound_id):
                            return it
                    except Exception:
                        continue
    except Exception:
        logger.exception('api_inbound_get error (fallback)')
    return None

def api_get_inbound_clients(panel: Dict[str, str], inbound_id: int) -> List[Dict[str, Any]]:
    try:
        url = panel['url'].rstrip('/') + f'/panel/api/inbounds/get/{inbound_id}'
        resp = session.get(url, timeout=12)
        if resp.status_code != 200:
            logger.warning('api_get_inbound_clients HTTP %s', resp.status_code)
            return []
        j = resp.json() if resp.text else {}
        if not j.get('success'):
            return []
        obj = j.get('obj') or {}
        settings_raw = obj.get('settings')
        clients = []
        if isinstance(settings_raw, str) and settings_raw.strip():
            try:
                settings = json.loads(settings_raw)
                if isinstance(settings, dict) and isinstance(settings.get('clients'), list):
                    for c in settings['clients']:
                        if isinstance(c, dict):
                            clients.append(c)
            except Exception:
                pass
        return clients
    except Exception as e:
        logger.exception('api_get_inbound_clients error: %s', e)
        return []

def api_delete_user(panel: Dict[str, str], inbound_id: int, email: str) -> bool:
    try:
        uuid = ''
        clients = api_get_inbound_clients(panel, inbound_id)
        target_email = str(email).strip()
        for c in clients:
            if str(c.get('email', '')).strip() == target_email:
                uuid = str(c.get('id') or c.get('uuid') or '').strip()
                break
        if uuid:
            url_uuid = panel['url'].rstrip('/') + f'/panel/api/inbounds/{inbound_id}/delClient/{uuid}'
            resp = session.post(url_uuid, timeout=12)
            if resp.status_code == 200:
                j = resp.json() if resp.text else {}
                if j.get('success'):
                    return True
                else:
                    logger.warning('api_delete_user by uuid failed: %s', j)
            else:
                logger.warning('api_delete_user by uuid HTTP %s: %s', resp.status_code, resp.text[:200])
        url = panel['url'].rstrip('/') + f'/panel/api/inbounds/{inbound_id}/delClientByEmail/{email}'
        resp = session.get(url, timeout=12)
        if resp.status_code == 200:
            j = resp.json() if resp.text else {}
            if j.get('success'):
                return True
        else:
            logger.warning('api_delete_user delClientByEmail HTTP %s: %s', resp.status_code, resp.text[:200])
        url2 = panel['url'].rstrip('/') + '/panel/api/inbounds/delClient'
        payload = {'id': inbound_id, 'email': email}
        resp2 = session.post(url2, json=payload, timeout=12)
        if resp2.status_code == 200:
            j2 = resp2.json() if resp2.text else {}
            return bool(j2.get('success'))
        else:
            logger.warning('api_delete_user delClient HTTP %s: %s', resp2.status_code, resp2.text[:200])
        return False
    except Exception as e:
        logger.exception('api_delete_user error: %s', e)
        return False

def api_add_existing_client(panel: Dict[str, str], inbound_id: int, client: Dict[str, Any]) -> bool:
    try:
        url_add = panel['url'].rstrip('/') + '/panel/api/inbounds/addClient'
        payload = {'id': inbound_id, 'settings': json.dumps({'clients': [client]})}
        resp = session.post(url_add, json=payload, timeout=12)
        if resp.status_code != 200:
            logger.error('addClient http %s %s', resp.status_code, resp.text[:400])
            return False
        j = resp.json() if resp.text else {}
        return bool(j.get('success'))
    except Exception:
        logger.exception('api_add_existing_client error')
        return False

def _extract_stream_params(inbound: Dict[str, Any]) -> Tuple[str, str, str, str]:
    stream = inbound.get('streamSettings') or inbound.get('stream') or inbound.get('settings') or {}
    stream = _to_dict(stream)
    try:
        logger.debug('streamSettings raw: %s', json.dumps(stream, ensure_ascii=False)[:4000])
    except Exception:
        logger.debug('streamSettings raw: <unserializable>')
    pbk = _deep_find_first(stream, {'publicKey', 'public_key'}) or ''
    if isinstance(pbk, list):
        pbk = pbk[0] if pbk else ''
    pbk = str(pbk).strip()
    server_names = _deep_find_first(stream, {'serverNames', 'server_names'})
    if isinstance(server_names, list) and server_names:
        sni = str(server_names[0]).strip()
    else:
        sni = _deep_find_first(stream, {'serverName', 'server_name'}) or ''
        sni = str(sni).strip()
    if not sni:
        sni = 'google.com'
    sid = _deep_find_first(stream, {'shortId', 'short_id'})
    if not sid:
        alt = _deep_find_first(stream, {'shortIds', 'short_ids'})
        if isinstance(alt, list) and alt:
            sid = alt[0]
    sid = str(sid or '').strip()
    spx = _deep_find_first(stream, {'spiderX', 'spider_x'})
    spx = spx if isinstance(spx, str) else '/'
    return (pbk, sni, sid, spx)

def build_vless_link(panel: Dict[str, str], inbound: Dict[str, Any], client: Dict[str, Any]) -> Dict[str, str]:
    base_host = host_from_panel_url(panel['url'])
    user_uuid = client.get('id') or client.get('uuid') or ''
    sub_id = client.get('subId') or generate_random_string(8)
    remark = (inbound.get('remark') or '').strip() or sub_id
    frag_quoted = _safe_quote(remark)
    pbk, sni, sid, spx = _extract_stream_params(inbound)
    if not pbk:
        raise RuntimeError('reality publicKey (pbk) не найден в inbound')
    spx_encoded = _safe_quote(spx)
    sub_port = int(panel.get('sub_port', 2096))
    sub_path = (panel.get('sub_path') or '/sub/').rstrip('/') + '/'
    json_path = (panel.get('json_path') or '/json/').rstrip('/') + '/'
    sub_url = f'https://{base_host}:{sub_port}{sub_path}{sub_id}'
    json_url = f'https://{base_host}:{sub_port}{json_path}{sub_id}'
    vless_link = f'vless://{user_uuid}@{base_host}:443?type=tcp&encryption=none&security=reality&pbk={pbk}&fp=chrome&sni={sni}&sid={sid}&spx={spx_encoded}&flow=xtls-rprx-vision#{frag_quoted}'
    return {'vless': vless_link, 'sub': sub_url, 'json': json_url, 'id': user_uuid}

def api_create_user(panel: Dict[str, str], inbound_id: int, email: str) -> Optional[Dict[str, str]]:
    try:
        user_uuid = generate_uuid()
        sub_id = generate_random_string(8)
        new_client = {'id': user_uuid, 'email': email, 'enable': True, 'limitIp': 1, 'totalGB': 0, 'expiryTime': 0, 'tgId': '', 'subId': sub_id, 'reset': 0, 'flow': 'xtls-rprx-vision'}
        url_add = panel['url'].rstrip('/') + '/panel/api/inbounds/addClient'
        payload = {'id': inbound_id, 'settings': json.dumps({'clients': [new_client]})}
        resp = session.post(url_add, json=payload, timeout=12)
        if resp.status_code != 200:
            logger.error('addClient http %s %s', resp.status_code, resp.text[:400])
            return None
        j = resp.json() if resp.text else {}
        if not j.get('success'):
            logger.error('addClient api returned not success: %s', j)
            return None
        inbound = api_inbound_get(panel, inbound_id)
        if not inbound:
            logger.error('inbound %s not found for link generation', inbound_id)
            return None
        link = build_vless_link(panel, inbound, new_client)
        link['us_name'] = email
        return link
    except Exception:
        logger.exception('api_create_user exception')
        return None

def api_online_clients(panel: Dict[str, str]) -> List[str]:
    try:
        url = panel['url'].rstrip('/') + '/panel/api/inbounds/onlines'
        resp = session.post(url, timeout=12)
        logger.debug('POST %s -> %s', url, resp.status_code)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            obj = j.get('obj')
            if isinstance(obj, list):
                return [str(x) for x in obj if x]
        return []
    except Exception:
        logger.exception('api_online_clients error')
        return []

def api_last_online(panel: Dict[str, str]) -> Dict[str, int]:
    try:
        url = panel['url'].rstrip('/') + '/panel/api/inbounds/lastOnline'
        resp = session.post(url, timeout=12)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            obj = j.get('obj') or {}
            if isinstance(obj, dict):
                return obj
        return {}
    except Exception:
        logger.exception('api_last_online error')
        return {}

def api_server_status(panel: Dict[str, str]) -> Optional[Dict[str, Any]]:
    try:
        url = panel['url'].rstrip('/') + '/panel/api/server/status'
        resp = session.get(url, timeout=12)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            return j.get('obj') or {}
        return None
    except Exception:
        logger.exception('api_server_status error')
        return None

def api_restart_panel(panel: Dict[str, str]) -> bool:
    """Sends a restart command to the panel."""
    try:
        url = panel['url'].rstrip('/') + '/panel/api/server/restart'
        resp = session.post(url, timeout=15)  # Restart can be slow
        logger.debug('POST %s -> %s', url, resp.status_code)
        if resp.status_code == 200:
            j = resp.json() if resp.text else {}
            # A 200 OK is usually enough to signal success. Assume true if 'success' field is missing.
            return j.get('success', True)
        logger.error('api_restart_panel failed: code=%s text=%s', resp.status_code, resp.text[:400])
        return False
    except Exception:
        logger.exception('api_restart_panel exception')
        return False

def api_server_logs_bans(panel: Dict[str, str], count: int=800) -> List[str]:
    try:
        url = panel['url'].rstrip('/') + f'/panel/api/server/logs/{count}'
        resp = session.post(url, data={}, timeout=12)
        if resp.status_code == 200 and resp.text:
            j = resp.json()
            obj = j.get('obj')
            lines = []
            if isinstance(obj, list):
                for line in obj:
                    s = str(line)
                    ls = s.lower()
                    if 'ban' in ls or 'fail2ban' in ls or 'banned' in ls:
                        lines.append(s)
            return lines
        return []
    except Exception:
        logger.exception('api_server_logs_bans error')
        return []

def api_collect_all_clients(panel: Dict[str, str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    inbs = api_inbounds_list(panel)
    for it in inbs:
        inbound = it.get('raw') or api_inbound_get(panel, it.get('id'))
        if not inbound:
            continue
        settings = _to_dict(inbound.get('settings'))
        clients = settings.get('clients') or []
        for c in clients:
            out.append({'inboundId': inbound.get('id'), 'inboundRemark': inbound.get('remark') or inbound.get('tag') or '', 'email': c.get('email') or '', 'id': c.get('id') or c.get('uuid') or '', 'subId': c.get('subId') or '', 'enable': bool(c.get('enable', True)), 'expiryTime': int(c.get('expiryTime', 0)), 'limitIp': int(c.get('limitIp', 0)) if str(c.get('limitIp', '')).isdigit() else c.get('limitIp', 0), 'totalGB': int(c.get('totalGB', 0)), 'inboundRaw': inbound})
    return out

def replace_client(panel: Dict[str, str], inbound_id: int, client_old: Dict[str, Any], client_new: Dict[str, Any]) -> bool:
    email = client_old.get('email')
    if not email:
        return False
    if not api_delete_user(panel, inbound_id, email):
        logger.error('replace_client: delClient failed for %s', email)
        return False
    ok = api_add_existing_client(panel, inbound_id, client_new)
    if not ok:
        logger.error('replace_client: addClient failed for %s', email)
    return ok

def kb_panels(uid: str, action: str) -> Optional[InlineKeyboardBuilder]:
    panels = get_user_panels(uid)
    if not panels:
        return None
    kb = InlineKeyboardBuilder()
    for name in panels.keys():
        kb.button(text=name, callback_data=f'panel:{action}:{name}')
    kb.adjust(2)
    return kb

def kb_back_menu(back_callback: Optional[str] = None) -> InlineKeyboardBuilder:
    kb = InlineKeyboardBuilder()
    if back_callback:
        kb.button(text='⬅️ Назад', callback_data=back_callback)
    kb.button(text='🏠 Главное меню', callback_data='home:show_menu')
    kb.adjust(2)
    return kb

@dp.callback_query(F.data == 'panels:add')
async def panels_add_from_list(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    await cb.message.answer('Отправь имя панели (коротко, без пробелов):')
    await state.set_state(PanelRegistration.waiting_for_panel_name)
    await cb.answer()

def kb_inbounds(inbounds: List[Dict[str, Any]], action: str, panel_name: str) -> Optional[InlineKeyboardBuilder]:
    if not inbounds:
        return None
    kb = InlineKeyboardBuilder()
    for it in inbounds:
        iid = it.get('id')
        remark = (it.get('remark') or '').strip()
        title = f'{iid} | {remark}' if remark else f'{iid}'
        kb.button(text=title[:64], callback_data=f'inb:{action}:{panel_name}:{iid}')
    kb.adjust(1)
    return kb

def _safe_add_buttons(kb, buttons):
    if not buttons:
        return
    for b in buttons:
        if isinstance(b, dict):
            text = b.get('text', '')
            data = b.get('callback_data', 'noop')
        elif isinstance(b, (list, tuple)) and len(b) >= 2:
            text, data = (b[0], b[1])
        else:
            continue
        kb.button(text=str(text)[:64], callback_data=str(data))
    kb.adjust(2)

def kb_home(uid: str) -> InlineKeyboardBuilder:
    kb = InlineKeyboardBuilder()
    kb.button(text='🖥️ Сервер', callback_data='home:server')
    kb.button(text='⚙️ Панели', callback_data='home:panels')
    kb.button(text='👥 Пользователи', callback_data='home:users')
    kb.button(text='📊 Мониторинг', callback_data='home:monitor')
    kb.button(text='⚡ Управление', callback_data='home:manage')
    kb.button(text='🟢 Кто онлайн', callback_data='home:online')
    kb.button(text='⏰ Алерты', callback_data='home:alerts')
    kb.button(text='➕ Добавить панель', callback_data='panels:add')
    kb.button(text='👥➕ Создать клиента', callback_data='home:newuser')
    kb.button(text='➕ Большая подписка', callback_data='home:big_sub')
    kb.button(text='BANLIST LOCAL', callback_data='home:banlocal')
    kb.button(text='🗑 Удалить панель', callback_data='home:pdel')
    kb.button(text='👥➖ Удалить клиента', callback_data='home:deluser')
    kb.button(text='🖥 Другие сервера', callback_data='home:extsrv')
    kb.button(text='ℹ️ О БОТЕ', callback_data='home:about')
    kb.button(text='🔗 Telegram-канал', url='https://t.me/+Oz9foa9IFiQ0NzMy')
    kb.button(text='🌎 Онлайн ALL', callback_data='home:online_all')
    kb.adjust(3, 3, 3, 3, 4, 3, 2)
    return kb

def paginate(items: List[Any], page: int, per_page: int=PER_PAGE) -> Tuple[List[Any], int]:
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    start = (page - 1) * per_page
    end = start + per_page
    return (items[start:end], total_pages)

@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    users = load_users()
    if uid not in users or not users[uid].get('panels'):
        await message.answer('👋 Привет! Давай добавим первую панель.\nОтправь короткое имя панели (например: `main`):', parse_mode='Markdown')
        await state.set_state(PanelRegistration.waiting_for_panel_name)
    else:
        await message.answer('меню  много панельного 3x ui:', reply_markup=kb_home(uid).as_markup())

@dp.message(Command('menu'))
async def cmd_menu(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    await message.answer('меню  много панельного 3x ui:', reply_markup=kb_home(uid).as_markup())

@dp.message(Command('add_panel'))
async def cmd_add_panel(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    await message.answer('Отправь имя панели (коротко, без пробелов):')
    await state.set_state(PanelRegistration.waiting_for_panel_name)

@dp.message(PanelRegistration.waiting_for_panel_name)
async def reg_panel_name(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    name = message.text.strip()
    await state.update_data(panel_name=name)
    await message.answer('Теперь пришли URL панели в формате:\n`https://IP:PORT/IDENTIFIER`', parse_mode='Markdown')
    await state.set_state(PanelRegistration.waiting_for_api_url)

@dp.message(PanelRegistration.waiting_for_api_url)
async def reg_panel_url(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    url = message.text.strip()
    await state.update_data(api_url=url)
    await message.answer('Логин панели:')
    await state.set_state(PanelRegistration.waiting_for_username)

@dp.message(PanelRegistration.waiting_for_username)
async def reg_panel_username(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    username = message.text.strip()
    await state.update_data(username=username)
    await message.answer('Пароль панели:')
    await state.set_state(PanelRegistration.waiting_for_password)

@dp.message(PanelRegistration.waiting_for_password)
async def reg_panel_password(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    password = message.text.strip()
    await state.update_data(password=password)
    await message.answer('Укажи путь для страницы подписки (sub).\nНапример: `/sub/` или `/my-sub/`\nЕсли оставить пустым — будет `/sub/`.', parse_mode='Markdown')
    await state.set_state(PanelRegistration.waiting_for_sub_path)

@dp.message(Command('remove_panel'))
async def cmd_remove_panel(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    kb = kb_panels(uid, action='show')
    if not kb:
        await message.answer('Нет сохранённых панелей. Добавь через /add_panel.')
        return
    else:
        await message.answer('Выбери панель, которую хочешь удалить:', reply_markup=kb.as_markup())

@dp.message(PanelRegistration.waiting_for_sub_path)
async def reg_panel_subpath(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    raw = (message.text or '').strip()
    sub_path = raw if raw else '/sub/'
    if not sub_path.startswith('/'):
        sub_path = '/' + sub_path
    if not sub_path.endswith('/'):
        sub_path += '/'
    await state.update_data(sub_path=sub_path)
    await message.answer('Укажи путь для JSON-подписки.\nНапример: `/json/` или `/my-json/`\nЕсли оставить пустым — будет `/json/`.', parse_mode='Markdown')
    await state.set_state(PanelRegistration.waiting_for_json_path)

@dp.message(PanelRegistration.waiting_for_json_path)
async def reg_panel_jsonpath(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    raw = (message.text or '').strip()
    json_path = raw if raw else '/json/'
    if not json_path.startswith('/'):
        json_path = '/' + json_path
    if not json_path.endswith('/'):
        json_path += '/'
    await state.update_data(json_path=json_path)
    await message.answer('Укажи ПОРТ для выдачи подписок (sub/json).\nНапример: `2096` или `443`.\nЕсли оставить пустым — будет `2096`.', parse_mode='Markdown')
    await state.set_state(PanelRegistration.waiting_for_sub_port)

@dp.message(PanelRegistration.waiting_for_sub_port)
async def reg_panel_subport(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    raw = (message.text or '').strip()
    port_txt = raw if raw else '2096'
    try:
        sub_port = int(port_txt)
        if not 1 <= sub_port <= 65535:
            raise ValueError
    except Exception:
        await message.answer('Порт должен быть числом 1–65535. Попробуй ещё раз, например: `2096`.', parse_mode='Markdown')
        return
    data = await state.get_data()
    uid = str(message.from_user.id)
    ensure_user_struct(uid)
    users = load_users()
    users.setdefault(uid, {}).setdefault('panels', {})
    users[uid]['panels'][data['panel_name']] = {'url': data['api_url'], 'username': data['username'], 'password': data['password'], 'sub_path': data.get('sub_path', '/sub/'), 'json_path': data.get('json_path', '/json/'), 'sub_port': sub_port}
    save_users(users)
    panel = users[uid]['panels'][data['panel_name']]
    await message.answer('✅ Панель `{}` добавлена.\nsub: `{}`\njson: `{}`\nport: `{}`'.format(data['panel_name'], panel['sub_path'], panel['json_path'], panel['sub_port']), parse_mode='Markdown')
    await state.clear()
    await message.answer('меню  много панельного 3x ui:', reply_markup=kb_home(uid).as_markup())

@dp.message(Command('my_panels'))
async def cmd_my_panels(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    kb = kb_panels(uid, action='show')
    if not kb:
        await message.answer('Нет сохранённых панелей.')
        return
    await message.answer('Твои панели:', reply_markup=kb.as_markup())

@dp.message(Command('new_user'))
async def cmd_new_user(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    kb = kb_panels(uid, action='new')
    if not kb:
        await message.answer('Нет панелей. Добавь через /add_panel.')
        return
    await message.answer('Выбери панель для создания клиента:', reply_markup=kb.as_markup())

@dp.message(Command('delete_user'))
async def cmd_delete_user(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    uid = str(message.from_user.id)
    kb = kb_panels(uid, action='del')
    if not kb:
        await message.answer('Нет панелей. Добавь через /add_panel.')
        return
    await message.answer('Выбери панель для удаления клиента:', reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('home:'))
async def on_home(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        action = cb.data.split(':', 1)[1]
    except Exception:
        action = ''

    uid = str(cb.from_user.id)
    
    if action == 'show_menu':
        await cb.message.edit_text('🏠 Главное меню:', reply_markup=kb_home(uid).as_markup())
        await cb.answer()
        return

    if action == 'about':
        await cb.message.answer('Bot Neo 132 !')
        await cb.answer()
        return
    if action == 'banlocal':
        path = '/var/log/3xipl-banned.prev.log'
        try:
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                await cb.message.answer(f'✅ Локальный бан-лист пуст.\n📄 <code>{path}</code>', parse_mode='HTML')
                await cb.answer()
                return
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()
            total_lines = len(lines)
            last_lines = lines[-50:]
            header = f'🚫 **BANLIST LOCAL**\n📄 Путь: <code>{path}</code>\nВсего строк: {total_lines}'
            body = ''.join(last_lines)
            kb = InlineKeyboardBuilder()
            kb.button(text='🧹 Очистить бан-лист', callback_data='banlocal:clear')
            kb.adjust(1)
            if len(body) > 3500:
                tmp = os.path.join(_script_dir, 'BANLIST_LOCAL.txt')
                with open(tmp, 'w', encoding='utf-8') as f:
                    f.write(''.join(lines))
                await cb.message.answer_document(FSInputFile(tmp), caption=header, parse_mode='HTML', reply_markup=kb.as_markup())
                try:
                    os.remove(tmp)
                except Exception:
                    pass
            else:
                await cb.message.answer(f'{header}\n\n**Последние записи:**\n<code>{body}</code>', parse_mode='HTML', reply_markup=kb.as_markup())
        except Exception as e:
            await cb.message.answer(f'❌ Ошибка BANLIST LOCAL: <code>{e}</code>', parse_mode='HTML')
        finally:
            await cb.answer()
        return
    if action == 'extsrv':
        await cb.message.answer('🖥 Другие сервера\nВыберите действие:', reply_markup=kb_extsrv_main().as_markup())
        await cb.answer()
        return
    if action == 'online_all':
        await cb.message.edit_text('⏳ Собираю онлайн-статус со всех панелей...')
        panels = get_user_panels(uid)
        if not panels:
            await cb.message.edit_text('Нет сохранённых панелей. Добавьте панель через меню.')
            await cb.answer()
            return

        full_report_parts = []
        total_online_users = 0

        for panel_name, panel in panels.items():
            if not api_login(panel):
                full_report_parts.append(f"\n❌ **{escape_markdown(panel_name)}**: Ошибка авторизации.")
                continue

            online_clients = api_online_clients(panel)
            count = len(online_clients)
            total_online_users += count

            panel_report = f"\n✅ **{escape_markdown(panel_name)}** ({count} онлайн):"
            if online_clients:
                clients_str = "\n".join([f"  • `{escape_markdown(client)}`" for client in online_clients])
                panel_report += "\n" + clients_str
            else:
                panel_report += " нет"
            full_report_parts.append(panel_report)

        header = f"📊 **Общий онлайн на всех серверах: {total_online_users}**\n"
        message_text = header + "\n".join(full_report_parts)

        if len(message_text) > 4096:
            await cb.message.edit_text("Слишком много данных для одного сообщения. Отправляю файлом.")
            clean_text = message_text.replace('*', '').replace('`', '')
            tmp_path = os.path.join(_script_dir, 'ONLINE_ALL.txt')
            with open(tmp_path, 'w', encoding='utf-8') as f:
                f.write(clean_text)
            await cb.message.answer_document(FSInputFile(tmp_path), caption=f'Общий онлайн: {total_online_users}')
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        else:
            await cb.message.edit_text(message_text, parse_mode='Markdown')
        
        await cb.answer()
        return
    if action in {'users', 'online', 'banlist', 'server', 'newuser', 'deluser', 'manage', 'monitor', 'alerts', 'pdel', 'big_sub'}:
        kb_builder = kb_panels(uid, action=action)
        if not kb_builder:
            await cb.message.answer('Нет панелей. Добавь через /add_panel.')
            await cb.answer()
            return
        title = {'users': 'Выбери панель для просмотра пользователей:', 'online': 'Выбери панель для проверки, кто онлайн:', 'banlist': 'Выбери панель, чтобы показать бан-лист:', 'server': 'Выбери панель для статуса сервера:', 'newuser': 'Выбери панель для создания клиента:', 'deluser': 'Выбери панель для удаления клиента:', 'pdel': 'Выбери панель для удаления панели:', 'manage': 'Выбери панель для управления пользователями:', 'monitor': 'Выбери панель для мониторинга и аналитики:', 'alerts': 'Выбери панель для настройки алертов:', 'big_sub': 'Выбери панель для создания большой подписки:'}[action]
        
        kb_builder.attach(kb_back_menu())
        await cb.message.edit_text(title, reply_markup=kb_builder.as_markup())

    elif action == 'panels':
        kb_builder = kb_panels(uid, action='show')
        if not kb_builder:
            await cb.message.edit_text('Нет сохранённых панелей.')
        else:
            kb_builder.attach(kb_back_menu())
            await cb.message.edit_text('Твои панели:', reply_markup=kb_builder.as_markup())
    await cb.answer()

@dp.callback_query(F.data == 'banlocal:clear')
async def on_banlocal_clear(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    kb = InlineKeyboardBuilder()
    kb.button(text='✅ Да, очистить', callback_data='banlocal:clear_confirm')
    kb.button(text='❌ Отмена', callback_data='banlocal:clear_cancel')
    kb.adjust(2)
    await cb.message.edit_text('Вы уверены, что хотите полностью очистить локальный бан-лист (/var/log/3xipl-banned.prev.log)?', reply_markup=kb.as_markup())
    await cb.answer()

@dp.callback_query(F.data == 'banlocal:clear_cancel')
async def on_banlocal_clear_cancel(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    await cb.message.edit_text('Очистка отменена.')
    await cb.answer()

@dp.callback_query(F.data == 'banlocal:clear_confirm')
async def on_banlocal_clear_confirm(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    path = '/var/log/3xipl-banned.prev.log'
    try:
        with open(path, 'w') as f:
            pass
        await cb.message.edit_text(f'✅ Локальный бан-лист <code>{path}</code> успешно очищен.', parse_mode='HTML')
    except Exception as e:
        await cb.message.edit_text(f'❌ Не удалось очистить файл: <code>{e}</code>', parse_mode='HTML')
    await cb.answer()

@dp.callback_query(F.data.startswith('panel:'))
async def on_panel_click(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, action, panel_name = cb.data.split(':', 2)
    except ValueError:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    if action == 'pdel':
        kb = InlineKeyboardBuilder()
        kb.button(text='✅ Да', callback_data=f'panelrm:yes:{panel_name}')
        kb.button(text='❌ Нет', callback_data=f'panelrm:no:{panel_name}')
        kb.adjust(2)
        await cb.message.answer(f'Удалить панель `{panel_name}` и связанные алерты?', parse_mode='Markdown', reply_markup=kb.as_markup())
        await cb.answer()
        return
    if action != 'pdel' and (not api_login(panel)):
        await cb.message.answer(f'❌ Не удалось авторизоваться в панели `{panel_name}`. Проверь доступ.')
        await cb.answer()
        return
    if action == 'big_sub':
        await state.update_data(panel_name=panel_name)
        await cb.message.answer(f'Панель `{panel_name}`.\\nВведи email для большой подписки (будет добавлен во ВСЕ inbound-ы):', parse_mode='Markdown')
        await state.set_state(BigSub.waiting_for_email)
        await cb.answer()
        return
    if action in {'users', 'online', 'banlist', 'server', 'newuser', 'deluser', 'manage', 'monitor', 'alerts', 'pdel'}:
        await state.update_data(panel_name=panel_name)
        if action == 'online':
            emails = set(api_online_clients(panel))
            if emails:
                text = '🟢 Онлайн сейчас:\n' + '\n'.join((f'• {e}' for e in emails))
            else:
                lo = api_last_online(panel)
                hint = f'\n\n(Последний онлайн по данным lastOnline: {len(lo)} записей)' if lo else ''
                text = 'Пока никого онлайн не вижу.' + hint
            await cb.message.answer(text)
            await cb.answer()
            return
        if action == 'banlist':
            banned, path = _load_banlist_file()
            if not path:
                await cb.message.answer('❌ Файл бан-листа 3X-UI не найден.\nОжидался путь: /usr/local/x-ui/data/banlist.json')
                await cb.answer()
                return
            if not banned:
                await cb.message.answer(f'✅ Бан-лист пуст.\n📄 Путь: <code>{path}</code>', parse_mode='HTML')
                await cb.answer()
                return
            header = f'🚫 Забаненные IP ({len(banned)} шт.)\n📄 Путь: <code>{path}</code>'
            body = '\n'.join(banned)
            if len(body) > 3500:
                tmp = os.path.join(_script_dir, 'BANLIST.txt')
                with open(tmp, 'w', encoding='utf-8') as f:
                    f.write(body + '\n')
                await cb.message.answer(header, parse_mode='HTML')
                await cb.message.answer_document(FSInputFile(tmp), caption='BANLIST.txt')
                try:
                    os.remove(tmp)
                except Exception:
                    pass
            else:
                await cb.message.answer(f'{header}\n\n<code>{body}</code>', parse_mode='HTML')
            kb = InlineKeyboardBuilder()
            for ip in banned[:10]:
                kb.button(text=f'Unban {ip}', callback_data=f'ban:unban:{panel_name}:{ip}')
            kb.adjust(2)
            await cb.message.answer('Быстрый разбан:', reply_markup=kb.as_markup())
            await cb.answer()
            return
        if action == 'server':
            st = api_server_status(panel)
            if not st:
                await cb.message.answer('Не удалось получить статус сервера.')
            else:
                xray = st.get('xray') or {}
                public_ip = st.get('publicIP') or {}
                text = f"🖥️ **Статус сервера**\nCPU: ~{st.get('cpu')}% | RAM: {st.get('mem', {}).get('current', 0)}/{st.get('mem', {}).get('total', 0)}\nDisk: {st.get('disk', {}).get('current', 0)}/{st.get('disk', {}).get('total', 0)}\nUptime: {st.get('uptime')} сек | TCP: {st.get('tcpCount')} | UDP: {st.get('udpCount')}\nXray: {xray.get('state')} {xray.get('version')}\nPublic IP: IPv4 {public_ip.get('ipv4')} / IPv6 {public_ip.get('ipv6')}\n"
                kb_server_actions = InlineKeyboardBuilder()
                kb_server_actions.button(text='🔄 Перезагрузить панель', callback_data=f'panel:restart_confirm:{panel_name}')
                kb_server_actions.attach(kb_back_menu(back_callback='home:server'))
                await cb.message.answer(text, parse_mode='Markdown', reply_markup=kb_server_actions.as_markup())
            await cb.answer()
            return
        if action == 'newuser' or action == 'deluser':
            inbounds = api_inbounds_list(panel)
            if not inbounds:
                await cb.message.answer('Не удалось получить список inbound-ов или он пуст.')
                await cb.answer()
                return
            kb_inb = kb_inbounds(inbounds, action=action, panel_name=panel_name)
            back_callback = f'home:{action}'
            kb_inb.attach(kb_back_menu(back_callback=back_callback))
            await cb.message.edit_text(f'Панель: `{panel_name}`\nВыбери inbound (id | remark):', parse_mode='Markdown', reply_markup=kb_inb.as_markup())
            await cb.answer()
            return
        if action in {'users', 'manage'}:
            all_users = api_collect_all_clients(panel)
            if not all_users:
                await cb.message.answer('Клиенты не найдены.')
                await cb.answer()
                return
            onlines = set(api_online_clients(panel))
            for u in all_users:
                if u.get('email') in onlines:
                    u['online'] = True
            await state.update_data(users_cache=all_users, users_page=1, panel_name=panel_name, manage_mode=action == 'manage')
            await send_users_page(cb, page=1, state=state)
            await cb.answer()
            return
        if action == 'monitor':
            inbs = api_inbounds_list(panel)
            clients = api_collect_all_clients(panel)
            onlines = api_online_clients(panel)
            st = api_server_status(panel) or {}
            text = f"📊 **Мониторинг панели `{panel_name}`**\nИнбаундов: {len(inbs)} | Клиентов: {len(clients)} | Онлайн: {len(onlines)}\nCPU: ~{st.get('cpu', '?')}% | RAM: {st.get('mem', {}).get('current', '?')}/{st.get('mem', {}).get('total', '?')} | Disk: {st.get('disk', {}).get('current', '?')}/{st.get('disk', {}).get('total', '?')}\nTCP: {st.get('tcpCount', '?')} | UDP: {st.get('udpCount', '?')} | Uptime: {st.get('uptime', '?')} сек\n"
            kb = InlineKeyboardBuilder()
            kb.button(text='🔄 Обновить', callback_data=f'panel:monitor:{panel_name}')
            kb.adjust(1)
            await cb.message.answer(text, parse_mode='Markdown', reply_markup=kb.as_markup())
            try:
                total_bytes = int(u.get('totalGB', 0))
            except Exception:
                total_bytes = 0

            def _to_gb(x: int) -> str:
                return str(int(round(x / 1024 ** 3)))
            up = 0
            down = 0
            try:
                up = int(u.get('up', 0))
                down = int(u.get('down', 0))
            except Exception:
                up = 0
                down = 0
            if total_bytes > 0:
                if up or down:
                    remain = max(total_bytes - (up + down), 0)
                    traffic_line = f'Трафик: лимит {_to_gb(total_bytes)} ГБ · осталось {_to_gb(remain)} ГБ'
                else:
                    traffic_line = f'Трафик: лимит {_to_gb(total_bytes)} ГБ (остаток: нет данных)'
            else:
                traffic_line = 'Трафик: без лимита'
            await cb.message.answer(traffic_line)
            await cb.answer()
            return
            kb.button(text='🚫 Показать бан-лист', callback_data=f'sec:ban:{panel_name}')
            kb.button(text='🧹 Снять все баны', callback_data=f'sec:clearall:{panel_name}')
            kb.button(text='🔄 Обновить бан-лист', callback_data=f'sec:refresh:{panel_name}')
            kb.button(text='⬇️ Экспорт бан-логов', callback_data=f'sec:export_ban:{panel_name}')
            kb.adjust(1)
            await cb.message.answer(f'🛡 Безопасность для `{panel_name}`:', parse_mode='Markdown', reply_markup=kb.as_markup())
            await cb.answer()
            return
        if action == 'alerts':
            alerts_all = get_user_alerts(uid)
            cfg = alerts_all.get(panel_name, {'enabled': False, 'cpu_threshold': 90, 'expiry_days': 7})
            enabled = '🟢 Включены' if cfg.get('enabled') else '🔴 Выключены'
            text = f"⏰ **Алерты для `{panel_name}`**\nСостояние: {enabled}\nCPU порог: {cfg.get('cpu_threshold')}%\nПредупреждать за: {cfg.get('expiry_days')} дн. до истечения\n"
            kb = InlineKeyboardBuilder()
            kb.button(text='🟢/🔴 Вкл/Выкл', callback_data=f'alerts:toggle:{panel_name}')
            kb.button(text='CPU 85%', callback_data=f'alerts:cpu:{panel_name}:85')
            kb.button(text='CPU 90%', callback_data=f'alerts:cpu:{panel_name}:90')
            kb.button(text='CPU 95%', callback_data=f'alerts:cpu:{panel_name}:95')
            kb.button(text='Срок 3 дн.', callback_data=f'alerts:exp:{panel_name}:3')
            kb.button(text='Срок 7 дн.', callback_data=f'alerts:exp:{panel_name}:7')
            kb.button(text='Срок 14 дн.', callback_data=f'alerts:exp:{panel_name}:14')
            kb.button(text='', callback_data=f'alerts:exp:{panel_name}:365')
            kb.adjust(3, 3, 3)
            await cb.message.answer(text, parse_mode='Markdown', reply_markup=kb.as_markup())
            await cb.answer()
            return
    if action == 'show':
        url = panel['url']
        login = panel['username']
        kb = InlineKeyboardBuilder()
        kb.button(text='👥 Пользователи', callback_data=f'panel:users:{panel_name}')
        kb.button(text='🟢 Кто онлайн', callback_data=f'panel:online:{panel_name}')
        kb.button(text='🖥️ Сервер', callback_data=f'panel:server:{panel_name}')
        kb.button(text='➕ Создать клиента', callback_data=f'panel:new:{panel_name}')
        kb.button(text='➖ Удалить клиента', callback_data=f'panel:del:{panel_name}')
        kb.button(text='🗑 Удалить панель', callback_data=f'panelrm:{panel_name}')
        kb.adjust(2, 2, 2)
        await cb.message.answer(f'Панель `{panel_name}`\nURL: {url}\nЛогин: `{login}`', parse_mode='Markdown', reply_markup=kb.as_markup())
        await cb.answer()
        return
    inbounds = api_inbounds_list(panel)
    if not inbounds:
        await cb.message.answer('Не удалось получить список inbound-ов или он пуст.')
        await cb.answer()
        return
    kb_inb = kb_inbounds(inbounds, action=action, panel_name=panel_name)
    await cb.message.answer(f'Панель: `{panel_name}`\nВыбери inbound (id | remark):', parse_mode='Markdown', reply_markup=kb_inb.as_markup())
    await cb.answer()

@dp.callback_query(F.data.startswith('panel:restart_confirm:'))
async def on_panel_restart_confirm(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")

    try:
        _, _, panel_name = cb.data.split(':', 2)
    except ValueError:
        await cb.answer('Некорректные данные.', show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    kb.button(text='✅ Да, перезагрузить', callback_data=f'panel:restart_execute:{panel_name}')
    kb.button(text='❌ Отмена', callback_data=f'home:server') # Go back to panel selection
    kb.adjust(2)
    
    await cb.message.edit_text(
        f'Вы уверены, что хотите перезагрузить панель `{panel_name}`?\n'
        'Это может занять до минуты, в течение которой панель будет недоступна.',
        parse_mode='Markdown',
        reply_markup=kb.as_markup()
    )
    await cb.answer()

@dp.callback_query(F.data.startswith('panel:restart_execute:'))
async def on_panel_restart_execute(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")

    try:
        _, _, panel_name = cb.data.split(':', 2)
    except ValueError:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
        
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    
    await cb.message.edit_text(f'⏳ Перезагружаю панель `{panel_name}`...', parse_mode='Markdown')
    
    if not api_login(panel):
        await cb.message.edit_text(f'❌ Не удалось авторизоваться в панели `{panel_name}`. Перезагрузка отменена.')
        await cb.answer()
        return

    success = await asyncio.to_thread(api_restart_panel, panel)
    
    if success:
        await cb.message.edit_text(f'✅ Команда на перезагрузку панели `{panel_name}` отправлена. '
                                  'Пожалуйста, подождите 30-60 секунд, прежде чем продолжить работу с ней.',
                                  parse_mode='Markdown')
    else:
        await cb.message.edit_text(f'❌ Не удалось перезагрузить панель `{panel_name}`. '
                                  'Проверьте логи бота для получения подробной информации.',
                                  parse_mode='Markdown')
    await cb.answer()

async def send_users_page(cb: CallbackQuery, page: int, state: FSMContext):
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    manage_mode: bool = st.get('manage_mode', False)
    panel_name: str = st.get('panel_name', '')
    if not all_users:
        await cb.message.answer('Клиенты не найдены.')
        return
    chunk, total_pages = paginate(all_users, page, per_page=PER_PAGE)
    start_index = (page - 1) * PER_PAGE
    
    users_kb = InlineKeyboardBuilder()
    for i, u in enumerate(chunk):
        idx = start_index + i
        online_mark = ' 🟢' if u.get('online') else ''
        email = u.get('email') or '(без email)'
        title = f"{email}{online_mark} | inb:{u['inboundId']}"
        if manage_mode:
            users_kb.button(text=f'⚡ {title[:60]}', callback_data=f'user:actions:{idx}')
        else:
            users_kb.button(text=title[:64], callback_data=f'user:showi:{idx}')
    users_kb.adjust(1)
    
    nav_kb = InlineKeyboardBuilder()
    if page > 1:
        nav_kb.button(text='« Назад', callback_data=f'user:page:{page - 1}')
    if page < total_pages:
        nav_kb.button(text='Вперёд »', callback_data=f'user:page:{page + 1}')
    nav_kb.adjust(2)

    back_action = 'home:manage' if manage_mode else 'home:users'
    nav_kb.attach(kb_back_menu(back_callback=back_action))

    users_kb.attach(nav_kb)

    mode_title = 'Управление пользователями' if manage_mode else 'Пользователи'
    await cb.message.edit_text(f'👥 {mode_title} (панель `{panel_name}`, страница {page}/{total_pages}):', reply_markup=users_kb.as_markup(), parse_mode='Markdown')
    await state.update_data(users_page=page)


@dp.callback_query(F.data.startswith('user:page:'))
async def on_users_page(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, page = cb.data.split(':', 2)
    await send_users_page(cb, int(page), state=state)
    await cb.answer()

@dp.callback_query(F.data.startswith('user:showi:'))
async def on_user_show_by_index(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, idx_s = cb.data.split(':', 2)
        idx = int(idx_s)
    except Exception:
        await cb.answer('Некорректные данные пользователя.', show_alert=True)
        return
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Пользователь не найден.', show_alert=True)
        return
    u = all_users[idx]
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    if not api_login(panel):
        await cb.message.answer(f'❌ Авторизация в `{panel_name}` не удалась.')
        await cb.answer()
        return
    inbound_id = int(u['inboundId'])
    inbound = api_inbound_get(panel, inbound_id)
    if not inbound:
        await cb.message.answer('Inbound не найден.')
        await cb.answer()
        return
    email = str(u.get('email') or '')
    settings = _to_dict(inbound.get('settings'))
    clients = settings.get('clients') or []
    client = None
    for c in clients:
        if email and str(c.get('email')) == email:
            client = c
            break
    if client is None and u.get('id'):
        for c in clients:
            if str(c.get('id') or c.get('uuid')) == str(u['id']):
                client = c
                break
    if not client:
        await cb.message.answer('Пользователь не найден в этом inbound.')
        await cb.answer()
        return
    try:
        link = build_vless_link(panel, inbound, client)
        await cb.message.answer(f"🔑 Данные пользователя\n**Email:** `{email or '(нет)'}`\n**UUID:** `{link['id']}`\n\n**VLESS (текстовый ключ):**\n`{link['vless']}-{email}`\n\n**Sub (личная страница):** {link['sub']}\n**JSON (ключ как ссылка):** {link['json']}", parse_mode='Markdown')
    except Exception as e:
        await cb.message.answer(f'❌ Не удалось собрать ссылку: {e}')
    await cb.answer()

@dp.callback_query(F.data.startswith('user:actions:'))
async def on_user_actions(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, idx_s = cb.data.split(':', 2)
        idx = int(idx_s)
    except Exception:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Пользователь не найден.', show_alert=True)
        return
    u = all_users[idx]
    email = u.get('email') or '(без email)'
    traffic_line = 'Трафик: без лимита'
    try:
        total_gb_cfg = int(u.get('totalGB', 0))
    except Exception:
        total_gb_cfg = 0
    try:
        panel_name: str = (await state.get_data()).get('panel_name', '')
        uid = str(cb.from_user.id)
        panel = get_user_panels(uid).get(panel_name) if panel_name else None
    except Exception:
        panel = None
    stats = None
    if panel and u.get('email'):
        try:
            stats = api_get_client_traffics(panel, u.get('email'))
        except Exception:
            stats = None

    def _to_int(x, default=0):
        try:
            return int(x)
        except Exception:
            return default
    up = _to_int((stats or {}).get('up', u.get('up', 0)), 0)
    down = _to_int((stats or {}).get('down', u.get('down', 0)), 0)
    total_bytes = _to_int((stats or {}).get('total', 0), 0)
    if total_bytes <= 0 and total_gb_cfg > 0:
        total_bytes = total_gb_cfg * 1024 ** 3
    if total_bytes > 0:
        used = max(up + down, 0)
        remain = max(total_bytes - used, 0)

        def _gb(x):
            try:
                return int(round(x / 1024 ** 3))
            except Exception:
                return 0
        percent = int(round(used / total_bytes * 100)) if total_bytes > 0 else 0
        traffic_line = f'Трафик: {_gb(used)} / {_gb(total_bytes)} ГБ (ост: {_gb(remain)} ГБ) • {percent}%'
    status = '🟢 Включен' if u.get('enable', True) else '🔴 Выключен'
    exp_ms = int(u.get('expiryTime') or 0)
    if exp_ms > 0:
        dt = datetime.fromtimestamp(exp_ms / 1000, tz=timezone.utc)
        exp_str = dt.strftime('%Y-%m-%d %H:%M UTC')
    else:
        exp_str = 'без срока'
    text = f"⚡ Управление: `{email}` (inb:{u['inboundId']})\nСтатус: {status}\nСрок: {exp_str}\nLimit IP: {u.get('limitIp')}\n{traffic_line}\n"
    
    kb = InlineKeyboardBuilder()
    kb.button(text='🔁 Вкл/Выкл', callback_data=f'ua:toggle:{idx}')
    kb.button(text='➕ +7 дней', callback_data=f'ua:adddays:{idx}:7')
    kb.button(text='+30 дней', callback_data=f'ua:adddays:{idx}:30')
    kb.button(text='+365 дней', callback_data=f'ua:adddays:{idx}:365')
    kb.button(text='🗓 Снять лимит по дням', callback_data=f'ua:cleardays:{idx}')
    kb.button(text='📦 Лимит (ГБ)', callback_data=f'ua:setgb:{idx}')
    kb.button(text='🌐 limit IP', callback_data=f'ua:setip:{idx}')
    kb.button(text='🗑 Удалить', callback_data=f'ua:del:{idx}')
    kb.adjust(3, 3)

    page = st.get('users_page', 1)
    kb.attach(kb_back_menu(back_callback=f'user:page:{page}'))

    await cb.message.edit_text(text, parse_mode='Markdown', reply_markup=kb.as_markup())
    await cb.answer()

def _get_client_from_inbound(inbound: Dict[str, Any], u: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    email = str(u.get('email') or '')
    settings = _to_dict(inbound.get('settings'))
    clients = settings.get('clients') or []
    for c in clients:
        if email and str(c.get('email')) == email:
            return c
    if u.get('id'):
        for c in clients:
            if str(c.get('id') or c.get('uuid')) == str(u['id']):
                return c
    return None

async def _reload_user_cache_after_change(state: FSMContext, idx: int, updated_client: Dict[str, Any]):
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    if 0 <= idx < len(all_users):
        all_users[idx]['enable'] = bool(updated_client.get('enable', True))
        all_users[idx]['limitIp'] = int(updated_client.get('limitIp', 0)) if str(updated_client.get('limitIp', '')).isdigit() else updated_client.get('limitIp', 0)
        all_users[idx]['totalGB'] = int(updated_client.get('totalGB', 0))
        all_users[idx]['expiryTime'] = int(updated_client.get('expiryTime', 0))
        await state.update_data(users_cache=all_users)

@dp.callback_query(F.data.startswith('ua:toggle:'))
async def on_ua_toggle(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, idx_s = cb.data.split(':', 2)
    idx = int(idx_s)
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Некорректно.', show_alert=True)
        return
    u = all_users[idx]
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await cb.answer('Панель/логин ошибка.', show_alert=True)
        return
    inbound = api_inbound_get(panel, int(u['inboundId']))
    if not inbound:
        await cb.answer('Inbound не найден.', show_alert=True)
        return
    client = _get_client_from_inbound(inbound, u)
    if not client:
        await cb.answer('Клиент не найден.', show_alert=True)
        return
    new_client = dict(client)
    new_client['enable'] = not bool(client.get('enable', True))
    ok = replace_client(panel, int(u['inboundId']), client, new_client)
    if ok:
        await _reload_user_cache_after_change(state, idx, new_client)
        status = 'включён' if new_client['enable'] else 'выключен'
        await cb.message.answer(f"✅ Клиент `{u.get('email')}` {status}.", parse_mode='Markdown')
    else:
        await cb.message.answer('❌ Не удалось изменить статус клиента.')
    await cb.answer()

@dp.callback_query(F.data.startswith('ua:adddays:'))
async def on_ua_adddays(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, idx_s, days_s = cb.data.split(':', 3)
    idx = int(idx_s)
    days = int(days_s)
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Некорректно.', show_alert=True)
        return
    u = all_users[idx]
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await cb.answer('Панель/логин ошибка.', show_alert=True)
        return
    inbound = api_inbound_get(panel, int(u['inboundId']))
    if not inbound:
        await cb.answer('Inbound не найден.', show_alert=True)
        return
    client = _get_client_from_inbound(inbound, u)
    if not client:
        await cb.answer('Клиент не найден.', show_alert=True)
        return
    cur = int(client.get('expiryTime') or 0)
    base = cur if cur and cur > now_ms() else now_ms()
    new_exp = base + days * 24 * 3600 * 1000
    new_client = dict(client)
    new_client['expiryTime'] = new_exp
    ok = replace_client(panel, int(u['inboundId']), client, new_client)
    if ok:
        await _reload_user_cache_after_change(state, idx, new_client)
        dt = datetime.fromtimestamp(new_exp / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        await cb.message.answer(f"✅ Продлил `{u.get('email')}` на {days} дн. Новый срок: {dt}")
    else:
        await cb.message.answer('❌ Не удалось продлить.')
    await cb.answer()

@dp.callback_query(F.data.startswith('ua:setgb:'))
async def on_ua_setgb(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, idx_s = cb.data.split(':', 2)
    idx = int(idx_s)
    await state.update_data(edit_idx=idx)
    await cb.message.answer('Отправь **целое число** — лимит в ГБ (пример: `50`).', parse_mode='Markdown')
    await state.set_state(UserEdit.waiting_for_gb)
    await cb.answer()

@dp.message(UserEdit.waiting_for_gb)
async def on_set_gb_value(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    try:
        gb = float(message.text.strip().replace(',', '.'))
        if gb < 0:
            raise ValueError()
    except Exception:
        await message.answer('Нужно число (ГБ), например: 50')
        return
    st = await state.get_data()
    idx = int(st.get('edit_idx', -1))
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await message.answer('Пользователь не найден.')
        await state.clear()
        return
    u = all_users[idx]
    uid = str(message.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await message.answer('Панель/логин ошибка.')
        await state.clear()
        return
    inbound = api_inbound_get(panel, int(u['inboundId']))
    if not inbound:
        await message.answer('Inbound не найден.')
        await state.clear()
        return
    client = _get_client_from_inbound(inbound, u)
    if not client:
        await message.answer('Клиент не найден.')
        await state.clear()
        return
    total_bytes = int(gb * 1024 ** 3)
    new_client = dict(client)
    new_client['totalGB'] = total_bytes
    ok = replace_client(panel, int(u['inboundId']), client, new_client)
    if ok:
        await _reload_user_cache_after_change(state, idx, new_client)
        await message.answer(f"✅ Лимит для `{u.get('email')}` установлен: {int(gb)} ГБ")
    else:
        await message.answer('❌ Не удалось обновить лимит.')
    await state.clear()

@dp.callback_query(F.data.startswith('ua:setip:'))
async def on_ua_setip(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, idx_s = cb.data.split(':', 2)
    idx = int(idx_s)
    await state.update_data(edit_idx=idx)
    await cb.message.answer('Отправь целое число — `limitIp` (0 = без ограничения, обычно 1–3).')
    await state.set_state(UserEdit.waiting_for_ip)
    await cb.answer()

@dp.message(UserEdit.waiting_for_ip)
async def on_set_ip_value(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    try:
        val = int(message.text.strip())
        if val < 0:
            raise ValueError()
    except Exception:
        await message.answer('Нужно неотрицательное целое число (пример: 1).')
        return
    st = await state.get_data()
    idx = int(st.get('edit_idx', -1))
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await message.answer('Пользователь не найден.')
        await state.clear()
        return
    u = all_users[idx]
    uid = str(message.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await message.answer('Панель/логин ошибка.')
        await state.clear()
        return
    inbound = api_inbound_get(panel, int(u['inboundId']))
    if not inbound:
        await message.answer('Inbound не найден.')
        await state.clear()
        return
    client = _get_client_from_inbound(inbound, u)
    if not client:
        await message.answer('Клиент не найден.')
        await state.clear()
        return
    new_client = dict(client)
    new_client['limitIp'] = val
    ok = replace_client(panel, int(u['inboundId']), client, new_client)
    if ok:
        await _reload_user_cache_after_change(state, idx, new_client)
        await message.answer(f"✅ limitIp для `{u.get('email')}` = {val}")
    else:
        await message.answer('❌ Не удалось обновить limitIp.')
    await state.clear()

@dp.callback_query(F.data.startswith('ua:del:'))
async def on_ua_del(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, idx_s = cb.data.split(':', 2)
    idx = int(idx_s)
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Некорректно.', show_alert=True)
        return
    u = all_users[idx]
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await cb.answer('Панель/логин ошибка.', show_alert=True)
        return
    ok = api_delete_user(panel, int(u['inboundId']), str(u.get('email', '')))
    if ok:
        all_users.pop(idx)
        await state.update_data(users_cache=all_users)
        await cb.message.answer(f"✅ Клиент `{u.get('email')}` удалён.")
    else:
        await cb.message.answer('❌ Не удалось удалить клиента.')
    await cb.answer()

@dp.callback_query(F.data.startswith('panelrm:'))
async def on_panel_remove(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    data = cb.data.split(':')
    uid = str(cb.from_user.id)
    if len(data) == 2:
        _, panel_name = data
        kb = InlineKeyboardBuilder()
        kb.button(text='✅ Да', callback_data=f'panelrm:yes:{panel_name}')
        kb.button(text='❌ Нет', callback_data=f'panelrm:no:{panel_name}')
        kb.adjust(2)
        await cb.message.answer(f'Удалить панель `{panel_name}` и связанные алерты?', parse_mode='Markdown', reply_markup=kb.as_markup())
        await cb.answer()
        return
    if len(data) >= 3:
        _, ans, panel_name = (data[0], data[1], ':'.join(data[2:]))
        if ans == 'no':
            await cb.message.answer('Отмена удаления панели.')
            await cb.answer()
            return
        if ans == 'yes':
            users = load_users()
            changed = False
            if uid in users and 'panels' in users[uid] and (panel_name in users[uid]['panels']):
                del users[uid]['panels'][panel_name]
                changed = True
            if uid in users and 'alerts' in users[uid] and (panel_name in users[uid]['alerts']):
                del users[uid]['alerts'][panel_name]
                changed = True
            if changed:
                save_users(users)
                await cb.message.answer(f'✅ Панель `{panel_name}` и её алерты удалены.', parse_mode='Markdown')
            else:
                await cb.message.answer('Панель не найдена.')
            await cb.answer()
            return
    await cb.answer('Некорректные данные.', show_alert=True)

@dp.callback_query(F.data.startswith('inb:'))
async def on_inbound_click(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, action, panel_name, inbound_id = cb.data.split(':', 3)
        inbound_id = int(inbound_id)
    except Exception:
        await cb.answer('Некорректные данные inbound.', show_alert=True)
        return
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    if action == 'pdel':
        kb = InlineKeyboardBuilder()
        kb.button(text='✅ Да', callback_data=f'panelrm:yes:{panel_name}')
        kb.button(text='❌ Нет', callback_data=f'panelrm:no:{panel_name}')
        kb.adjust(2)
        await cb.message.answer(f'Удалить панель `{panel_name}` и связанные алерты?', parse_mode='Markdown', reply_markup=kb.as_markup())
        await cb.answer()
        return
    if not api_login(panel):
        await cb.message.answer(f'❌ Авторизация в `{panel_name}` не удалась.')
        await cb.answer()
        return
    await state.update_data(panel_name=panel_name, inbound_id=inbound_id)
    if action in ('new', 'newuser'):
        await cb.message.answer(f'Панель `{panel_name}`, inbound `{inbound_id}`.\nВведи строку (пойдёт как email клиента — **без проверок**):', parse_mode='Markdown')
        await state.set_state(UserCreation.waiting_for_email)
    elif action in ('del', 'deluser'):
        await cb.message.answer(f'Панель `{panel_name}`, inbound `{inbound_id}`.\nВведи email клиента для удаления:')
        await state.set_state(UserDeletion.waiting_for_email)
    else:
        await cb.message.answer('Неизвестное действие.')
        await state.clear()
    await cb.answer()

@dp.message(UserCreation.waiting_for_email)
async def create_user_email(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    email = message.text
    data = await state.get_data()
    panel_name = data.get('panel_name')
    inbound_id = data.get('inbound_id')
    uid = str(message.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await message.answer('Панель не найдена. Повтори /new_user.')
        await state.clear()
        return
    if not api_login(panel):
        await message.answer('❌ Авторизация в панели не удалась.')
        await state.clear()
        return
    result = api_create_user(panel, inbound_id, email)
    if result:
        await message.answer(f"✅ Клиент создан в панели `{panel_name}` (inbound `{inbound_id}`).\n\n**User UUID:** `{result['id']}`\n\n**VLESS (ключ, вставляем в программу):**\n`{result['vless']}-{email}`\n\n**Sub (личная страница):** {result['sub']}\n**JSON (ключ в виде ссылки):** {result['json']}", parse_mode='Markdown')
        await state.clear()
    else:
        await message.answer('❌ Ошибка при создании клиента. Подробности см. в логах и в логах панели.')
        await state.clear()

@dp.message(UserDeletion.waiting_for_email)
async def delete_user_email(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    email = message.text
    data = await state.get_data()
    panel_name = data.get('panel_name')
    inbound_id = data.get('inbound_id')
    uid = str(message.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await message.answer('Панель не найдена. Повтори /delete_user.')
        await state.clear()
        return
    if not api_login(panel):
        await message.answer('❌ Авторизация в панели не удалась.')
        await state.clear()
        return
    ok = api_delete_user(panel, inbound_id, email)
    if ok:
        await message.answer(f'✅ Клиент **{email}** удалён из `{panel_name}` (inbound `{inbound_id}`).', parse_mode='Markdown')
    else:
        await message.answer('❌ Ошибка при удалении клиента. Подробности см. в логах и в логах панели.')
    await state.clear()

@dp.message(BigSub.waiting_for_email)
async def create_big_sub(message: Message, state: FSMContext):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    
    email = message.text.strip()
    data = await state.get_data()
    panel_name = data.get('panel_name')
    uid = str(message.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    
    if not panel:
        await message.answer('Панель не найдена. Повтори /menu.')
        await state.clear()
        return
    
    if not api_login(panel):
        await message.answer('❌ Авторизация в панели не удалась.')
        await state.clear()
        return
    
    # Generate unique credentials
    user_uuid = generate_uuid()
    sub_id = generate_random_string(8)
    
    # Get all inbounds
    inbounds = api_inbounds_list(panel)
    if not inbounds:
        await message.answer('❌ Не удалось получить список inbound-ов или он пуст.')
        await state.clear()
        return
    
    await message.answer(f'⏳ Создаю большую подписку для `{email}`...\\nНайдено {len(inbounds)} inbound-ов.', parse_mode='Markdown')
    
    # Create client object
    new_client = {
        'id': user_uuid,
        'email': email,
        'enable': True,
        'limitIp': 1,
        'totalGB': 0,
        'expiryTime': 0,
        'tgId': '',
        'subId': sub_id,
        'reset': 0,
        'flow': 'xtls-rprx-vision'
    }
    
    success_count = 0
    failed_inbounds = []
    
    # Add to all inbounds
    for inb in inbounds:
        inbound_id = inb.get('id')
        remark = inb.get('remark') or f'ID:{inbound_id}'
        
        try:
            ok = api_add_existing_client(panel, inbound_id, new_client)
            if ok:
                success_count += 1
                logger.info(f'Big sub: added {email} to inbound {inbound_id} ({remark})')
            else:
                failed_inbounds.append(f'{inbound_id} ({remark})')
                logger.warning(f'Big sub: failed to add {email} to inbound {inbound_id} ({remark})')
        except Exception as e:
            failed_inbounds.append(f'{inbound_id} ({remark})')
            logger.exception(f'Big sub: exception adding {email} to inbound {inbound_id}: {e}')
    
    # Build subscription URLs
    base_host = host_from_panel_url(panel['url'])
    sub_port = int(panel.get('sub_port', 2096))
    sub_path = (panel.get('sub_path') or '/sub/').rstrip('/') + '/'
    json_path = (panel.get('json_path') or '/json/').rstrip('/') + '/'
    
    sub_url = f'https://{base_host}:{sub_port}{sub_path}{sub_id}'
    json_url = f'https://{base_host}:{sub_port}{json_path}{sub_id}'
    
    # Send result
    result_text = f'✅ **Большая подписка создана!**\\n\\n'
    result_text += f'**Email:** `{email}`\\n'
    result_text += f'**UUID:** `{user_uuid}`\\n'
    result_text += f'**SubID:** `{sub_id}`\\n\\n'
    result_text += f'**Добавлено в {success_count}/{len(inbounds)} inbound-ов**\\n\\n'
    
    if failed_inbounds:
        result_text += f'⚠️ Не удалось добавить в:\\n'
        for fb in failed_inbounds[:5]:  # Show first 5
            result_text += f'  • {fb}\\n'
        if len(failed_inbounds) > 5:
            result_text += f'  ... и ещё {len(failed_inbounds) - 5}\\n'
        result_text += '\\n'
    
    result_text += f'**Subscription URL:**\\n{sub_url}\\n\\n'
    result_text += f'**JSON URL:**\\n{json_url}'
    
    await message.answer(result_text, parse_mode='Markdown')
    await state.clear()


@dp.callback_query(F.data.startswith('sec:ban:'))
async def on_sec_ban(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, panel_name = cb.data.split(':', 2)
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await cb.answer('Панель/логин ошибка.', show_alert=True)
        return
    lines = api_server_logs_bans(panel, count=800)
    if not lines:
        await cb.message.answer('Бан-записей не найдено.')
    else:
        preview = '\n'.join((('• ' + ln)[:300] for ln in lines[:60]))
        more = f'\n\nПоказано {min(60, len(lines))} из {len(lines)} строк.' if len(lines) > 60 else ''
        await cb.message.answer('🚫 Баны:\n' + preview + more)
    await cb.answer()

@dp.callback_query(F.data.startswith('sec:export_ban:'))
async def on_sec_export(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, panel_name = cb.data.split(':', 2)
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel or not api_login(panel):
        await cb.answer('Панель/логин ошибка.', show_alert=True)
        return
    lines = api_server_logs_bans(panel, count=2000)
    if not lines:
        await cb.message.answer('Нет данных для экспорта.')
        await cb.answer()
        return
    path = os.path.join(_script_dir, f'banlog_{panel_name}.txt')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        await cb.message.answer_document(FSInputFile(path), caption=f'Бан-логи панели {panel_name}')
    except Exception as e:
        await cb.message.answer(f'Не удалось сохранить/отправить файл: {e}')
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    await cb.answer()

@dp.callback_query(F.data.startswith('alerts:toggle:'))
async def on_alerts_toggle(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, panel_name = cb.data.split(':', 2)
    uid = str(cb.from_user.id)
    users = load_users()
    users.setdefault(uid, {}).setdefault('alerts', {})
    cfg = users[uid]['alerts'].get(panel_name, {'enabled': False, 'cpu_threshold': 90, 'expiry_days': 7})
    cfg['enabled'] = not cfg.get('enabled', False)
    users[uid]['alerts'][panel_name] = cfg
    save_users(users)
    state_str = 'включены' if cfg['enabled'] else 'выключены'
    await cb.message.answer(f'⏰ Алерты для `{panel_name}` {state_str}.', parse_mode='Markdown')
    await cb.answer()

@dp.callback_query(F.data.startswith('alerts:cpu:'))
async def on_alerts_cpu(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, panel_name, val_s = cb.data.split(':', 3)
    val = int(val_s)
    uid = str(cb.from_user.id)
    users = load_users()
    users.setdefault(uid, {}).setdefault('alerts', {})
    cfg = users[uid]['alerts'].get(panel_name, {'enabled': False, 'cpu_threshold': 90, 'expiry_days': 7})
    cfg['cpu_threshold'] = val
    users[uid]['alerts'][panel_name] = cfg
    save_users(users)
    await cb.message.answer(f'Порог CPU для `{panel_name}`: {val}%')
    await cb.answer()

@dp.callback_query(F.data.startswith('alerts:exp:'))
async def on_alerts_exp(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    _, _, panel_name, days_s = cb.data.split(':', 3)
    days = int(days_s)
    uid = str(cb.from_user.id)
    users = load_users()
    users.setdefault(uid, {}).setdefault('alerts', {})
    cfg = users[uid]['alerts'].get(panel_name, {'enabled': False, 'cpu_threshold': 90, 'expiry_days': 7})
    cfg['expiry_days'] = days
    users[uid]['alerts'][panel_name] = cfg
    save_users(users)
    await cb.message.answer(f'Предупреждать за {days} дн. до истечения для `{panel_name}`.')
    await cb.answer()

@dp.message(Command('help'))
async def cmd_help(message: Message):
    if message.from_user.id not in AUTHORIZED_USERS:
        return await message.reply("You are not authorized to use this bot.")
    await message.answer('Команды:\n/start — главное меню\n/menu — главное меню\n/add_panel — добавить панель\n/remove_panel — удалить панель (через /my_panels)\n/my_panels — список панелей (inline)\n/new_user — создать клиента (inline выбор панели и inbound)\n/delete_user — удалить клиента (inline выбор панели и inbound)\n\nДополнительно: кнопки «⚡ Управление», «📊 Мониторинг», «⏰ Алерты», «🛡 Безопасность» в главном меню.')
_ALERT_TASK_STARTED = False
_last_cpu_alert: Dict[Tuple[str, str], float] = {}
_last_expiry_alert: Dict[Tuple[str, str, str], str] = {}

async def alerts_loop():
    while True:
        try:
            users = load_users()
            for uid, udata in users.items():
                if int(uid) not in AUTHORIZED_USERS:
                    continue
                panels = udata.get('panels', {})
                alerts = udata.get('alerts', {})
                for panel_name, panel in panels.items():
                    cfg = alerts.get(panel_name) or {}
                    if not cfg.get('enabled'):
                        continue
                    if not api_login(panel):
                        continue
                    try:
                        st = api_server_status(panel) or {}
                        cpu = float(st.get('cpu', 0))
                        thr = float(cfg.get('cpu_threshold', 90))
                        key = (uid, panel_name)
                        now_s = time.time()
                        if cpu >= thr:
                            last = _last_cpu_alert.get(key, 0)
                            if now_s - last > 30 * 60:
                                _last_cpu_alert[key] = now_s
                                try:
                                    await bot.send_message(int(uid), f'⚠️ `{panel_name}`: CPU {cpu:.0f}% (порог {thr}%).', parse_mode='Markdown')
                                except Exception:
                                    pass
                    except Exception:
                        pass
                    try:
                        days = int(cfg.get('expiry_days', 7))
                        edge_ms = now_ms() + days * 24 * 3600 * 1000
                        clients = api_collect_all_clients(panel)
                        for c in clients:
                            exp = int(c.get('expiryTime', 0))
                            if exp and exp <= edge_ms:
                                date_key = datetime.utcnow().strftime('%Y-%m-%d')
                                k = (uid, panel_name, c.get('email', ''))
                                if _last_expiry_alert.get(k) != date_key:
                                    _last_expiry_alert[k] = date_key
                                    try:
                                        dt = datetime.fromtimestamp(exp / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
                                        await bot.send_message(int(uid), f"⏳ `{panel_name}`: у `{c.get('email')}` истекает {dt} (≤ {days} дн.).", parse_mode='Markdown')
                                    except Exception:
                                        pass
                    except Exception:
                        pass
        except Exception:
            logger.exception('alerts_loop error')
        await asyncio.sleep(300)

@dp.callback_query(F.data.startswith('ban:unban:'))
async def on_ban_unban(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, panel_name, ip = cb.data.split(':', 3)
        ip = ip.strip()
    except Exception:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
    uid = str(cb.from_user.id)
    panels = get_user_panels(uid)
    panel = panels.get(panel_name) if isinstance(panels, dict) else None
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    banned, path = _load_banlist_file()
    if not path:
        await cb.message.answer('❌ Файл бан-листа не найден.')
        await cb.answer()
        return
    if ip not in banned:
        await cb.message.answer(f'ℹ️ IP <code>{ip}</code> уже отсутствует в бан-листе.', parse_mode='HTML')
        await cb.answer()
        return
    try:
        banned = [x for x in banned if x != ip]
        _save_banlist_file(banned, path)
        _xui_restart_silent()
        await cb.message.answer(f'✅ IP <code>{ip}</code> удалён из бан-листа и применён.', parse_mode='HTML')
    except Exception as e:
        await cb.message.answer(f'❌ Ошибка при обновлении бан-листа:\n<code>{e}</code>', parse_mode='HTML')
    await cb.answer()

@dp.callback_query(F.data.startswith('ua:cleardays:'))
async def on_ua_cleardays(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, idx_s = cb.data.split(':', 2)
        idx = int(idx_s)
    except Exception:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
    st = await state.get_data()
    all_users: List[Dict[str, Any]] = st.get('users_cache', [])
    panel_name: str = st.get('panel_name', '')
    if idx < 0 or idx >= len(all_users):
        await cb.answer('Пользователь не найден.', show_alert=True)
        return
    u = all_users[idx]
    uid = str(cb.from_user.id)
    panel = get_user_panels(uid).get(panel_name)
    if not panel:
        await cb.answer('Панель не найдена.', show_alert=True)
        return
    inbound = api_inbound_get(panel, int(u['inboundId']))
    if not inbound:
        await cb.answer('Inbound не найден.', show_alert=True)
        return
    client = _get_client_from_inbound(inbound, u)
    if not client:
        await cb.answer('Клиент не найден.', show_alert=True)
        return
    new_client = dict(client)
    new_client['expiryTime'] = 0
    ok = replace_client(panel, int(u['inboundId']), client, new_client)
    if ok:
        await _reload_user_cache_after_change(state, idx, new_client)
        await cb.message.answer(f"✅ Для `{u.get('email')}` срок отключён (без ограничения по дням).")
    else:
        await cb.message.answer('❌ Не удалось обновить срок.')
    await cb.answer()
from typing import Any, Dict, Optional, List, Callable
import json, urllib.parse

def _patch_api_base_url(panel: Dict[str, Any]) -> str:
    base = str(panel.get('url', '')).rstrip('/')
    return base if base.endswith('/panel') else base + '/panel'

def _patch_api_get_client_traffics(session, logger, panel: Dict[str, Any], email: str) -> Optional[Dict[str, Any]]:
    try:
        url = _patch_api_base_url(panel) + '/api/inbounds/getClientTraffics/' + urllib.parse.quote(email, safe='')
        resp = session.get(url, timeout=12)
        logger.debug('GET %s -> %s', url, getattr(resp, 'status_code', '?'))
        if resp.status_code != 200:
            return None
        j = resp.json() if resp.text else {}
        if not j.get('success'):
            return None
        return j.get('obj') or None
    except Exception:
        logger.exception('_patch_api_get_client_traffics error')
        return None

def _patch_api_update_client(session, logger, panel: Dict[str, Any], inbound_id: int, uuid: str, client_obj: Dict[str, Any]) -> bool:
    try:
        url = _patch_api_base_url(panel) + f'/api/inbounds/updateClient/{uuid}'
        body = {'id': int(inbound_id), 'settings': json.dumps({'clients': [client_obj]}, ensure_ascii=False)}
        resp = session.post(url, json=body, timeout=12)
        logger.debug('POST %s -> %s', url, getattr(resp, 'status_code', '?'))
        if resp.status_code != 200:
            return False
        j = resp.json() if resp.text else {}
        return bool(j.get('success'))
    except Exception:
        logger.exception('_patch_api_update_client error')
        return False

def _patch_traffic_line(session, logger, api_login: Callable, panel: Dict[str, Any], u: Dict[str, Any]) -> str:
    try:
        total_gb = int(u.get('totalGB', 0) or 0)
    except Exception:
        total_gb = 0
    cap = total_gb * 1024 ** 3
    if cap <= 0:
        return 'Трафик: без лимита'
    email = u.get('email') or ''
    if not email:
        return f'Трафик: лимит {total_gb} ГБ (email пуст)'
    if not api_login(panel):
        return f'Трафик: лимит {total_gb} ГБ (остаток: нет данных)'
    stats = _patch_api_get_client_traffics(session, logger, panel, email)
    if not stats:
        return f'Трафик: лимит {total_gb} ГБ (остаток: нет данных)'
    try:
        used = int(stats.get('up', 0)) + int(stats.get('down', 0))
    except Exception:
        used = 0
    remain = max(cap - used, 0)
    remain_gb = int(round(remain / 1024 ** 3))
    return f'Трафик: лимит {total_gb} ГБ · осталось {remain_gb} ГБ'

def setup_patch(dp, session, logger, api_login, api_inbound_get, get_user_panels, _get_client_from_inbound, _reload_user_cache_after_change):
    from aiogram import F
    from aiogram.types import CallbackQuery

    @dp.callback_query(F.data.startswith('ua:cleardays:'))
    async def _ua_cleardays(cb: CallbackQuery, state):
        if cb.from_user.id not in AUTHORIZED_USERS:
            return await cb.answer("You are not authorized to use this bot.")
        try:
            _, _, idx_s = cb.data.split(':', 2)
            idx = int(idx_s)
        except Exception:
            await cb.answer('Некорректные данные.', show_alert=True)
            return
        st = await state.get_data()
        all_users: List[Dict[str, Any]] = st.get('users_cache', [])
        panel_name: str = st.get('panel_name', '')
        if idx < 0 or idx >= len(all_users):
            await cb.answer('Пользователь не найден.', show_alert=True)
            return
        u = all_users[idx]
        uid = str(cb.from_user.id)
        panel = get_user_panels(uid).get(panel_name)
        if not panel:
            await cb.answer('Панель не найдена.', show_alert=True)
            return
        if not api_login(panel):
            await cb.message.answer(f'❌ Не удалось авторизоваться в панели `{panel_name}`.')
            await cb.answer()
            return
        inbound = api_inbound_get(panel, int(u['inboundId']))
        if not inbound:
            await cb.answer('Inbound не найден.', show_alert=True)
            return
        client = _get_client_from_inbound(inbound, u)
        if not client:
            await cb.answer('Клиент не найден.', show_alert=True)
            return
        new_client = dict(client)
        new_client['expiryTime'] = 0
        uuid = str(new_client.get('id') or new_client.get('uuid') or u.get('id') or u.get('uuid') or '')
        if not uuid:
            await cb.message.answer('❌ UUID клиента не найден для updateClient.')
            await cb.answer()
            return
        ok = _patch_api_update_client(session, logger, panel, int(u['inboundId']), uuid, new_client)
        if ok:
            await _reload_user_cache_after_change(state, idx, new_client)
            await cb.message.answer(f"✅ Для `{u.get('email')}` срок отключён (без ограничения по дням).")
        else:
            await cb.message.answer('❌ Не удалось обновить срок.')
        await cb.answer()

    @dp.callback_query(F.data.startswith('ua:showtraffic:'))
    async def _ua_showtraffic(cb: CallbackQuery, state):
        if cb.from_user.id not in AUTHORIZED_USERS:
            return await cb.answer("You are not authorized to use this bot.")
        try:
            _, _, idx_s = cb.data.split(':', 2)
            idx = int(idx_s)
        except Exception:
            await cb.answer('Некорректные данные.', show_alert=True)
            return
        st = await state.get_data()
        all_users: List[Dict[str, Any]] = st.get('users_cache', [])
        panel_name: str = st.get('panel_name', '')
        if idx < 0 or idx >= len(all_users):
            await cb.answer('Пользователь не найден.', show_alert=True)
            return
        u = all_users[idx]
        uid = str(cb.from_user.id)
        panel = get_user_panels(uid).get(panel_name)
        if not panel:
            await cb.answer('Панель не найдена.', show_alert=True)
            return
        line = _patch_traffic_line(session, logger, api_login, panel, u)
        await cb.message.answer(line)
        await cb.answer()
try:
    setup_patch(dp, session, logger, api_login, api_inbound_get, get_user_panels, _get_client_from_inbound, _reload_user_cache_after_change)
except Exception as _e:
    try:
        logger.exception('setup_patch failed: %s', _e)
    except Exception:
        print('setup_patch failed:', _e)
SEC_BL_BANLIST_PATHS = ['/var/log/3xipl-banned.prev.log', '/usr/local/x-ui/data/banlist.json', '/usr/local/x-ui/banlist.json']

def SEC_BL_find_path() -> Optional[str]:
    for p in SEC_BL_BANLIST_PATHS:
        if os.path.isfile(p):
            return p
    return None

def SEC_BL_is_json(path: str) -> bool:
    return path.endswith('.json')

def SEC_BL_load_entries() -> tuple[list[dict], str]:
    path = SEC_BL_find_path()
    if not path:
        return ([], '')
    entries: list[dict] = []
    try:
        if SEC_BL_is_json(path):
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                data = json.load(f)
            banned = data.get('banned_ips', [])
            if not banned and isinstance(data, list):
                banned = data
            for ip in banned:
                ip_s = str(ip).strip()
                if ip_s:
                    entries.append({'time': '', 'email': '', 'ip': ip_s})
        else:
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if 'LIMIT_IP' not in line or 'SRC =' not in line:
                        continue
                    parts = line.strip().split('||')
                    if len(parts) < 2:
                        continue
                    email_part = parts[0].split('Email =')[-1].strip()
                    ip_part = parts[1].split('SRC =')[-1].strip()
                    try:
                        t0, t1 = (line.split(' ')[0], line.split(' ')[1])
                        time_part = f'{t0} {t1}'
                    except Exception:
                        time_part = ''
                    entries.append({'time': time_part, 'email': email_part, 'ip': ip_part})
        return (entries, path)
    except Exception:
        logger.exception('SEC_BL: error reading banlist')
        return ([], path or '')

def SEC_BL_save_json(ips: list[str], path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'banned_ips': sorted(set(ips))}, f, ensure_ascii=False, indent=2)

def SEC_BL_xui_restart() -> None:
    try:
        subprocess.run(['x-ui', 'restart'], check=False)
    except Exception:
        try:
            subprocess.run(['systemctl', 'restart', 'x-ui'], check=False)
        except Exception:
            pass

def SEC_BL_unban_best_effort(ip: str) -> None:
    cmds = [(['iptables', '-D', 'INPUT', '-s', ip, '-j', 'DROP'], {}), (['ip6tables', '-D', 'INPUT', '-s', ip, '-j', 'DROP'], {}), (['iptables', '-D', 'INPUT', '-s', ip, '-j', 'REJECT'], {}), (['ipset', 'del', 'xui_banned', ip], {}), (['nft', 'delete', 'rule', 'inet', 'filter', 'input', 'ip', 'saddr', ip, 'drop'], {})]
    for cmd, kw in cmds:
        try:
            subprocess.run(cmd, check=False, **kw)
        except Exception:
            pass

def SEC_BL_clear_all() -> tuple[int, str, bool]:
    entries, path = SEC_BL_load_entries()
    if not path:
        return (0, '', False)
    if SEC_BL_is_json(path):
        ips = [e['ip'] for e in entries if e.get('ip')]
        SEC_BL_save_json([], path)
        SEC_BL_xui_restart()
        return (len(ips), path, True)
    ips = sorted({e['ip'] for e in entries if e.get('ip')})
    for ip in ips:
        SEC_BL_unban_best_effort(ip)
    try:
        open(path, 'w').close()
    except Exception:
        logger.exception('SEC_BL: cannot truncate log')
    SEC_BL_xui_restart()
    return (len(ips), path, False)

@dp.callback_query(F.data.startswith('sec:ban:'))
async def SEC_BL_on_banlist(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, panel_name = cb.data.split(':', 2)
    except Exception:
        panel_name = ''
    entries, path = SEC_BL_load_entries()
    if not path:
        await cb.message.answer('❌ Файл бан-листа 3X-UI не найден.\nПроверь пути: /var/log/3xipl-banned.prev.log или /usr/local/x-ui/data/banlist.json')
        await cb.answer()
        return
    if not entries:
        await cb.message.answer(f'✅ Бан-лист пуст.\n📄 Путь: <code>{path}</code>', parse_mode='HTML')
        await cb.answer()
        return
    lines = [f"[{e.get('time', '')}] {e.get('ip', '?')} — {e.get('email', '')}" for e in entries]
    header = f'🚫 Найдено {len(entries)} записей\n📄 Путь: <code>{path}</code>'
    body = '\n'.join(lines[:100])
    if len(body) > 3500:
        tmp = os.path.join(os.path.dirname(__file__), 'BANLIST.txt')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        await cb.message.answer(header, parse_mode='HTML')
        await cb.message.answer_document(FSInputFile(tmp), caption='BANLIST.txt')
        try:
            os.remove(tmp)
        except Exception:
            pass
    else:
        await cb.message.answer(f'{header}\n\n<code>{body}</code>', parse_mode='HTML')
    first_ips = sorted({e['ip'] for e in entries if e.get('ip')})[:10]
    if first_ips:
        kb = InlineKeyboardBuilder()
        for ip in first_ips:
            kb.button(text=f'Unban {ip}', callback_data=f'sec:unban:{panel_name}:{ip}')
        kb.button(text='🧹 Снять все баны', callback_data=f'sec:clearall:{panel_name}')
        kb.button(text='🔄 Обновить', callback_data=f'sec:refresh:{panel_name}')
        kb.adjust(2)
        await cb.message.answer('Быстрые действия:', reply_markup=kb.as_markup())
    await cb.answer()

@dp.callback_query(F.data.startswith('sec:unban:'))
async def SEC_BL_on_unban(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, panel_name, ip = cb.data.split(':', 3)
        ip = ip.strip()
    except Exception:
        await cb.answer('Некорректные данные.', show_alert=True)
        return
    entries, path = SEC_BL_load_entries()
    if not path:
        await cb.message.answer('❌ Файл бан-листа не найден.')
        await cb.answer()
        return
    if SEC_BL_is_json(path):
        ips = [e['ip'] for e in entries if e.get('ip')]
        if ip not in ips:
            await cb.message.answer(f'ℹ️ IP <code>{ip}</code> не найден.', parse_mode='HTML')
            await cb.answer()
            return
        ips = [x for x in ips if x != ip]
        try:
            SEC_BL_save_json(ips, path)
            SEC_BL_xui_restart()
            await cb.message.answer(f'✅ IP <code>{ip}</code> удалён из JSON бан-листа.', parse_mode='HTML')
        except Exception as e:
            await cb.message.answer(f'❌ Ошибка обновления JSON:\\n<code>{e}</code>', parse_mode='HTML')
    else:
        SEC_BL_unban_best_effort(ip)
        SEC_BL_xui_restart()
        await cb.message.answer(f'✅ Попытка снять бан для <code>{ip}</code> выполнена (best-effort).', parse_mode='HTML')
    await cb.answer()

@dp.callback_query(F.data.startswith('sec:clearall:'))
async def SEC_BL_on_clearall(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    count, path, is_json = SEC_BL_clear_all()
    if not path:
        await cb.message.answer('❌ Файл бан-листа не найден.')
        await cb.answer()
        return
    if is_json:
        await cb.message.answer(f'✅ Бан-лист очищен (JSON).\n📄 <code>{path}</code>', parse_mode='HTML')
    else:
        await cb.message.answer(f'✅ Сняты баны по {count} IP (best-effort), лог очищен.\n📄 <code>{path}</code>', parse_mode='HTML')
    await cb.answer()

@dp.callback_query(F.data.startswith('sec:refresh:'))
async def SEC_BL_on_refresh(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    try:
        _, _, panel_name = cb.data.split(':', 2)
    except Exception:
        panel_name = ''
    await SEC_BL_on_banlist(cb)
SERVERS_DB_PATH = 'servers.json'

def _servers_load() -> dict:
    try:
        with open(SERVERS_DB_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, dict):
                data.setdefault('servers', [])
                return data
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.exception('servers.json load error: %s', e)
    return {'servers': []}

def _servers_save(data: dict) -> None:
    tmp = SERVERS_DB_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SERVERS_DB_PATH)

def kb_extsrv_main():
    kb = InlineKeyboardBuilder()
    kb.button(text='➕ Добавить сервер', callback_data='extsrv:add')
    kb.button(text='📋 Проверить бан-лист', callback_data='extsrv:check')
    kb.adjust(1, 1)
    return kb

def kb_extsrv_servers():
    data = _servers_load()
    kb = InlineKeyboardBuilder()
    servers = data.get('servers', [])
    
    for srv in servers:
        # ИЗМЕНЕНИЕ: Отображаем имя сервера, если оно есть, иначе хост:порт
        title = srv.get('name') or f"{srv.get('host', '?')}:{srv.get('port', 22)}"
        kb.row(
            InlineKeyboardButton(text=title, callback_data=f"extsrv:check:{srv.get('id', '')}"),
            InlineKeyboardButton(text='🗑️', callback_data=f"extsrv:delete:{srv.get('id', '')}")
        )
    
    if not servers:
        kb.button(text='(нет сохранённых серверов)', callback_data='noop')
    
    kb.row(InlineKeyboardButton(text='✅ Проверить все', callback_data='extsrv:check_all'))
    return kb

# ИЗМЕНЕНИЕ: Добавлено состояние для ввода имени сервера
class ExtSrvAdd(StatesGroup):
    name = State()
    host = State()
    port = State()
    user = State()
    auth = State()
    secret = State()
    banlog = State()

@dp.callback_query(F.data == 'extsrv:add')
async def extsrv_add_start(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    await state.clear()
    # ИЗМЕНЕНИЕ: Первым шагом запрашиваем имя
    await state.set_state(ExtSrvAdd.name)
    await cb.message.answer('Придумайте имя для этого сервера (например, Сервер-Франкфурт):')
    await cb.answer()

# ИЗМЕНЕНИЕ: Новый обработчик для получения имени сервера
@dp.message(ExtSrvAdd.name)
async def extsrv_add_name(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    name = msg.text.strip()
    if not name:
        await msg.answer("Имя не может быть пустым. Пожалуйста, введите имя:")
        return
    await state.update_data(name=name)
    await state.set_state(ExtSrvAdd.host)
    await msg.answer('Теперь введи хост/IP сервера (например: vpn-2.example.com):')

@dp.message(ExtSrvAdd.host)
async def extsrv_add_host(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    host = msg.text.strip()
    await state.update_data(host=host)
    await state.set_state(ExtSrvAdd.port)
    await msg.answer('Порт SSH (по умолчанию 22):')

@dp.message(ExtSrvAdd.port)
async def extsrv_add_port(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    t = (msg.text or '').strip()
    port = 22
    try:
        if t:
            port = int(t)
    except:
        await msg.answer('Неверный порт. Введи число, например 22:')
        return
    await state.update_data(port=port)
    await state.set_state(ExtSrvAdd.user)
    await msg.answer('Логин (например root):')

@dp.message(ExtSrvAdd.user)
async def extsrv_add_user(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    user = msg.text.strip()
    await state.update_data(user=user)
    await state.set_state(ExtSrvAdd.auth)
    kb = InlineKeyboardBuilder()
    kb.button(text='🔑 Ключ', callback_data='extsrv:auth:key')
    kb.button(text='🔒 Пароль', callback_data='extsrv:auth:password')
    kb.adjust(2)
    await msg.answer('Выбери способ аутентификации:', reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('extsrv:auth:'))
async def extsrv_select_auth(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    method = cb.data.split(':')[-1]
    await state.update_data(auth=method)
    await state.set_state(ExtSrvAdd.secret)
    if method == 'password':
        await cb.message.answer('Введи пароль (он будет сохранён локально — лучше использовать ключ):')
    else:
        await cb.message.answer('Введи *путь* к приватному ключу **на этом сервере** (например: /root/.ssh/id_rsa).', parse_mode='Markdown')
    await cb.answer()

@dp.message(ExtSrvAdd.secret)
async def extsrv_add_secret(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    secret = msg.text.strip()
    await state.update_data(secret=secret)
    await state.set_state(ExtSrvAdd.banlog)
    await msg.answer('Путь к лог-файлу банлиста (по умолчанию `/var/log/3xipl-banned.prev.log`):')

@dp.message(ExtSrvAdd.banlog)
async def extsrv_add_banlog(msg: Message, state: FSMContext):
    if msg.from_user.id not in AUTHORIZED_USERS:
        return await msg.reply("You are not authorized to use this bot.")
    path = (msg.text or '').strip() or '/var/log/3xipl-banned.prev.log'
    data = await state.get_data()
    # ИЗМЕНЕНИЕ: Добавляем 'name' в словарь сервера при сохранении
    srv = {
        'id': 'srv_' + uuid.uuid4().hex[:8],
        'name': data.get('name'),
        'host': data.get('host'),
        'port': data.get('port', 22),
        'user': data.get('user'),
        'auth': {'type': data.get('auth'), 'value': data.get('secret')},
        'banlog': path
    }
    all_data = _servers_load()
    all_data['servers'].append(srv)
    _servers_save(all_data)
    await state.clear()
    # ИЗМЕНЕНИЕ: Улучшенное сообщение об успехе
    await msg.answer(f"✅ Сервер '{srv['name']}' ({srv['host']}:{srv['port']}) добавлен.\n"
                     f"Теперь можно проверить бан-лист через меню.")

@dp.callback_query(F.data == 'extsrv:check')
async def extsrv_check_menu(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    await cb.message.answer('Выбери сервер или запусти проверку на всех:', reply_markup=kb_extsrv_servers().as_markup())
    await cb.answer()

@dp.callback_query(F.data.startswith('extsrv:check:'))
async def extsrv_check_one(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    srv_id = cb.data.split(':')[-1]
    data = _servers_load()
    srv = next((s for s in data.get('servers', []) if s.get('id') == srv_id), None)
    if not srv:
        await cb.message.answer('❌ Сервер не найден.')
        await cb.answer()
        return
    # ИЗМЕНЕНИЕ: Используем имя для отображения
    display_name = srv.get('name') or f"{srv['host']}:{srv['port']}"
    await cb.message.edit_text(f"⏳ Проверяю {display_name}...")
    try:
        res = await asyncio.to_thread(_ssh_fetch_ban_details, srv)
        await _send_detailed_ban_report(cb.message, srv, res)
    except Exception as e:
        await cb.message.answer(f"❌ Ошибка при проверке {display_name}: <code>{e}</code>", parse_mode='HTML')
    await cb.answer()

@dp.callback_query(F.data == 'extsrv:check_all')
async def extsrv_check_all(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    data = _servers_load()
    srvs = data.get('servers', [])
    if not srvs:
        await cb.message.answer('Список серверов пуст.')
        await cb.answer()
        return
    await cb.message.edit_text(f'⏳ Проверяю все сервера ({len(srvs)})...')
    results = await asyncio.gather(*[asyncio.to_thread(_ssh_fetch_ban_summary, s) for s in srvs], return_exceptions=True)
    report_lines = []
    total_counter = Counter()
    for s, res in zip(srvs, results):
        # ИЗМЕНЕНИЕ: Используем имя для отображения в отчете
        display_name = s.get('name') or f"{s['host']}:{s['port']}"
        if isinstance(res, Exception):
            report_lines.append(f"❌ {display_name} — {res}")
            continue
        cnt_map, total_rows = res
        uniq = len(cnt_map)
        report_lines.append(f"✅ {display_name} — {uniq} уник. IP, {total_rows} строк")
        total_counter.update(cnt_map)
    top_all = total_counter.most_common(50)
    combined = '\n'.join([f'{ip} — {n}' for ip, n in top_all]) or '(пусто)'
    text = 'Готово.\n\n' + '\n'.join(report_lines) + '\n\n— Общий топ по всем —\n' + combined
    if len(text) > 4000:
        tmp = os.path.join(os.path.dirname(__file__), 'BANLIST_ALL.txt')
        with open(tmp, 'w', encoding='utf-8') as f:
            for ip, n in total_counter.items():
                f.write(f'{ip} — {n}\n')
        await cb.message.answer_document(FSInputFile(tmp), caption='BANLIST_ALL.txt')
        try:
            os.remove(tmp)
        except Exception:
            pass
    else:
        await cb.message.answer(text)
    await cb.answer()

def _get_ssh_client(srv: dict) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    auth = srv.get('auth', {})
    if auth.get('type') == 'password':
        client.connect(hostname=srv.get('host'), port=int(srv.get('port', 22)), username=srv.get('user'), password=auth.get('value'), timeout=20)
    else:
        key_path = auth.get('value') or '/root/.ssh/id_rsa'
        pkey = None
        try:
            pkey = paramiko.RSAKey.from_private_key_file(key_path)
        except Exception:
            pkey = paramiko.Ed25519Key.from_private_key_file(key_path)
        client.connect(hostname=srv.get('host'), port=int(srv.get('port', 22)), username=srv.get('user'), pkey=pkey, timeout=20)
    return client

def _ssh_fetch_ban_details(srv: dict) -> dict:
    path = srv.get('banlog') or '/var/log/3xipl-banned.prev.log'
    client = _get_ssh_client(srv)
    try:
        sftp = client.open_sftp()
        with sftp.file(path, 'r') as f:
            lines = f.readlines()
        return {'lines': lines, 'total': len(lines), 'path': path}
    except Exception:
        stdin, stdout, stderr = client.exec_command(f'cat {path}')
        raw_content = stdout.read().decode('utf-8', 'ignore')
        lines = raw_content.splitlines(True)
        return {'lines': lines, 'total': len(lines), 'path': path}
    finally:
        client.close()

def _ssh_fetch_ban_summary(srv: dict) -> Tuple[Counter, int]:
    details = _ssh_fetch_ban_details(srv)
    raw_text = ''.join(details['lines'])
    import re
    ips = re.findall('(?:\\d{1,3}\\.){3}\\d{1,3}', raw_text)
    return (Counter(ips), details['total'])

def _ssh_clear_ban_log(srv: dict) -> bool:
    path = srv.get('banlog') or '/var/log/3xipl-banned.prev.log'
    client = _get_ssh_client(srv)
    try:
        stdin, stdout, stderr = client.exec_command(f'truncate -s 0 {path}')
        exit_status = stdout.channel.recv_exit_status()
        if exit_status != 0:
            stdin, stdout, stderr = client.exec_command(f'> {path}')
            exit_status = stdout.channel.recv_exit_status()
        return exit_status == 0
    finally:
        client.close()

async def _send_detailed_ban_report(message: Message, srv: dict, result: dict):
    total_lines = result['total']
    path = result['path']
    # ИЗМЕНЕНИЕ: Используем имя для заголовка отчета
    display_name = srv.get('name') or f"{srv.get('host')}:{srv.get('port')}"
    header = f"**Бан-лист — {display_name}**\nФайл: `{path}`\nВсего строк: {total_lines}"
    kb = InlineKeyboardBuilder()
    srv_id = srv.get('id')
    kb.button(text='🧹 Очистить бан-лист', callback_data=f'extsrv:clear:{srv_id}')
    kb.button(text='🗑 Удалить сервер', callback_data=f'extsrv:delete:{srv_id}')
    kb.button(text='🔄 Обновить', callback_data=f'extsrv:check:{srv_id}')
    kb.adjust(2, 1)
    if total_lines == 0:
        await message.edit_text(f'{header}\n\n✅ Файл пуст.', parse_mode='Markdown', reply_markup=kb.as_markup())
        return
    last_lines_text = ''.join(result['lines'][-50:])
    body = f'**Последние {min(50, total_lines)} строк:**\n```{last_lines_text}```'
    full_message = f'{header}\n\n{body}'
    if len(full_message) > 4096:
        tmp_path = os.path.join(_script_dir, f"BANLIST_{srv.get('host')}.txt")
        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(''.join(result['lines']))
        await message.delete()
        await message.answer_document(FSInputFile(tmp_path), caption=header, parse_mode='Markdown', reply_markup=kb.as_markup())
        try:
            os.remove(tmp_path)
        except:
            pass
    else:
        await message.edit_text(full_message, parse_mode='Markdown', reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('extsrv:delete:'))
async def extsrv_delete_confirm(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    srv_id = cb.data.split(':')[-1]
    kb = InlineKeyboardBuilder()
    kb.button(text='✅ Да, удалить', callback_data=f'extsrv:delete_yes:{srv_id}')
    kb.button(text='❌ Отмена', callback_data='extsrv:check')
    await cb.message.edit_text('Вы уверены, что хотите удалить этот сервер из списка?', reply_markup=kb.as_markup())
    await cb.answer()

@dp.callback_query(F.data.startswith('extsrv:delete_yes:'))
async def extsrv_delete_execute(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    srv_id = cb.data.split(':')[-1]
    data = _servers_load()
    initial_count = len(data.get('servers', []))
    data['servers'] = [s for s in data.get('servers', []) if s.get('id') != srv_id]
    if len(data['servers']) < initial_count:
        _servers_save(data)
        await cb.message.edit_text('✅ Сервер успешно удален.')
    else:
        await cb.message.edit_text('❌ Сервер не найден для удаления.')
    await cb.answer()

@dp.callback_query(F.data.startswith('extsrv:clear:'))
async def extsrv_clear_confirm(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    srv_id = cb.data.split(':')[-1]
    kb = InlineKeyboardBuilder()
    kb.button(text='✅ Да, очистить', callback_data=f'extsrv:clear_yes:{srv_id}')
    kb.button(text='❌ Отмена', callback_data=f'extsrv:check:{srv_id}')
    await cb.message.edit_text('Вы уверены, что хотите очистить бан-лист на этом сервере?', reply_markup=kb.as_markup())
    await cb.answer()

@dp.callback_query(F.data.startswith('extsrv:clear_yes:'))
async def extsrv_clear_execute(cb: CallbackQuery):
    if cb.from_user.id not in AUTHORIZED_USERS:
        return await cb.answer("You are not authorized to use this bot.")
    srv_id = cb.data.split(':')[-1]
    data = _servers_load()
    srv = next((s for s in data.get('servers', []) if s.get('id') == srv_id), None)
    if not srv:
        await cb.message.edit_text('❌ Сервер не найден.')
        await cb.answer()
        return
    # ИЗМЕНЕНИЕ: Используем имя для отображения
    display_name = srv.get('name') or srv['host']
    await cb.message.edit_text(f"⏳ Очищаю бан-лист на {display_name}...")
    try:
        success = await asyncio.to_thread(_ssh_clear_ban_log, srv)
        if success:
            await cb.message.edit_text('✅ Бан-лист успешно очищен. Обновляю информацию...')
            # Имитируем нажатие кнопки "обновить" для этого сервера
            cb.data = f"extsrv:check:{srv_id}"
            await extsrv_check_one(cb, FSMContext(storage=dp.storage, key=cb.message.chat.id, bot=bot))
        else:
            await cb.message.answer('❌ Команда очистки не удалась (вернула ошибку).')
    except Exception as e:
        await cb.message.answer(f'❌ Ошибка при очистке: <code>{e}</code>', parse_mode='HTML')
    await cb.answer()

async def main():
    global _ALERT_TASK_STARTED
    logger.info('Bot is running.')
    if not _ALERT_TASK_STARTED:
        _ALERT_TASK_STARTED = True
        asyncio.create_task(alerts_loop())
    await dp.start_polling(bot)
if __name__ == '__main__':
    asyncio.run(main())