"""
Biometric scanner integration (built for the Hikvision DS-K1T342MFX face + fingerprint terminal).

When an employee verifies on the scanner (face, fingerprint or card):
  * the day is marked P (Present) automatically,
  * the FIRST scan of the day is saved as the sign-in time,
  * the LAST scan of the day (at least 2 minutes later) is saved as the sign-out time.

Ways in:

  1. PUSH (live).  The Hikvision terminal sends every access event to this server by itself:
        scanner web page -> Configuration -> Network -> Advanced Settings -> HTTP Listening
            Event Alarm IP / Domain : this computer's IP        Port : 5000        Protocol : HTTP
            URL                     : /api/biometric/hikvision/<device key>
     The device key is in Admin Panel -> Biometric Scanner -> Setup Details and acts as the password.

  2. PULL (catch up).  Admin Panel -> Biometric Scanner -> "Sync from scanner" asks the terminal for its stored
     events (ISAPI) and applies any that are missing, e.g. scans made while this computer was switched off.
     It needs HIK_DEVICE_IP and HIK_PASSWORD (optional: HIK_USERNAME=admin, HIK_DEVICE_PORT=80).

  3. Generic web hook for other brands:  POST /api/biometric/punch  with header  X-Device-Key.

Each person is matched by the "Employee ID" they were enrolled under on the scanner. Put that in the
employee's "Scanner ID" box in the Employee Register (or leave it empty if it equals the Employee ID Code).
"""
import hmac
import json
import os
import re
import secrets
import socket
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from auth import current_login as current_user
from models import Attendance, Employee, db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, '.biometric_key')

# Two scans closer together than this count as one (stops a double scan becoming a sign-out)
MIN_GAP = timedelta(minutes=2)

# A live push whose timestamp is further than this from this computer's clock means the scanner's clock is wrong.
# The scan is then stamped with this computer's time, so a wrong scanner clock cannot put a scan on the wrong day.
MAX_CLOCK_SKEW = timedelta(minutes=10)

# Hikvision "authentication failed" events (face not matched / fingerprint not matched)
HIK_FAIL_MINORS = {39, 76}

bio_bp = Blueprint('biometric', __name__, url_prefix='/api/biometric')

_recent = deque(maxlen=40)   # the last messages from the scanner, shown in Admin Panel for troubleshooting
_last_push = {'at': None, 'skew_seconds': None}


# ---------------------------------------------------------------- key
def get_device_key():
    """Secret the scanner must use. From BIOMETRIC_API_KEY, else generated once and saved."""
    env_key = os.getenv('BIOMETRIC_API_KEY')
    if env_key:
        return env_key
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE) as f:
            key = f.read().strip()
        if key:
            return key
    key = secrets.token_hex(16)
    with open(KEY_FILE, 'w') as f:
        f.write(key)
    return key


def key_matches(candidate):
    return hmac.compare_digest(str(candidate or '').encode(), get_device_key().encode())


def guess_lan_ip():
    """This computer's address on the local network (what the scanner should send to)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('8.8.8.8', 80))  # no traffic is sent; it only picks the right network card
            return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'


def _log(summary, ok=True):
    _recent.append({'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'summary': summary, 'ok': ok})


# ---------------------------------------------------------------- the punch itself
_TIME_RE = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$')


def parse_scan_time(value):
    """
    Accepts 'YYYY-MM-DD HH:MM:SS' or ISO format with an optional offset ('2026-11-25T08:50:12+03:00').
    A time with an offset is converted to THIS computer's local time; a time without one is taken as local.
    No timestamp = now.
    """
    if not value:
        return datetime.now()
    text = str(value).strip().replace('T', ' ')
    match = _TIME_RE.match(text)
    if not match:
        raise ValueError(f'Invalid timestamp "{value}". Use YYYY-MM-DD HH:MM:SS')
    base, offset = match.groups()
    moment = datetime.strptime(base, '%Y-%m-%d %H:%M:%S' if base.count(':') == 2 else '%Y-%m-%d %H:%M')
    if offset:
        if offset == 'Z':
            delta = timedelta(0)
        else:
            digits = offset[1:].replace(':', '')
            delta = timedelta(hours=int(digits[:2]), minutes=int(digits[2:])) * (1 if offset[0] == '+' else -1)
        moment = moment.replace(tzinfo=timezone(delta)).astimezone().replace(tzinfo=None)
    return moment


def find_employee(identifier):
    ident = str(identifier or '').strip()
    if not ident:
        return None
    return (
        Employee.query.filter_by(biometric_id=ident).first()
        or db.session.get(Employee, ident)
        or Employee.query.filter(db.func.lower(Employee.id) == ident.lower()).first()
    )


def record_punch(identifier, scan_time):
    """Apply one scan. Returns a dict describing what happened."""
    emp = find_employee(identifier)
    if not emp:
        return {'ok': False, 'error': f'No employee has scanner ID / code "{identifier}"'}
    if not emp.active:
        return {'ok': False, 'error': f'{emp.name} is inactive'}

    year, month, day = scan_time.year, scan_time.month, scan_time.day
    att = Attendance.query.filter_by(employee_id=emp.id, year=year, month=month, day=day).first()

    if not att:
        att = Attendance(employee_id=emp.id, year=year, month=month, day=day, code='P', sign_in_time=scan_time)
        db.session.add(att)
        action = 'sign_in'
    else:
        if att.code in (None, '', '-', 'A'):
            att.code = 'P'  # a paid Off ('O') day is left as it is; the times are still recorded

        old_in, old_out = att.sign_in_time, att.sign_out_time
        known = [t for t in (old_in, old_out) if t]

        if any(abs(scan_time - t) < MIN_GAP for t in known):
            action = 'duplicate'          # the same scan again (a double touch), so nothing changes
        else:
            times = sorted({t for t in (old_in, old_out, scan_time) if t})
            new_in = times[0]
            new_out = times[-1] if (times[-1] - times[0]) >= MIN_GAP else None
            if (new_in, new_out) == (old_in, old_out):
                action = 'duplicate'      # a scan between sign-in and sign-out changes nothing
            else:
                att.sign_in_time, att.sign_out_time = new_in, new_out
                if old_in is None:
                    action = 'sign_in'
                elif new_out == scan_time:
                    action = 'sign_out'
                else:
                    action = 'sign_in'    # an earlier scan arrived late and became the sign-in time

    db.session.commit()
    return {
        'ok': True,
        'action': action,
        'employee_id': emp.id,
        'name': emp.name,
        'sign_in': att.sign_in_time.strftime('%H:%M') if att.sign_in_time else None,
        'sign_out': att.sign_out_time.strftime('%H:%M') if att.sign_out_time else None,
    }


# ---------------------------------------------------------------- Hikvision events
def extract_event(raw_bytes):
    """
    Find the event inside what the terminal sent. It is either plain JSON, JSON inside a multipart body
    (JSON part + a photo part), or XML. Returns a dict, or None.
    """
    text = raw_bytes.decode('utf-8', errors='ignore')
    decoder = json.JSONDecoder()
    index = 0
    while True:
        start = text.find('{', index)
        if start == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(obj, dict) and ('AccessControllerEvent' in obj or 'eventType' in obj or 'AcsEvent' in obj):
            return obj
        index = end

    if '<EventNotificationAlert' in text:  # older firmware sends XML
        try:
            xml_start = text.index('<EventNotificationAlert')
            root = ET.fromstring(text[xml_start:text.index('</EventNotificationAlert>') + len('</EventNotificationAlert>')])
            flat = {re.sub(r'^\{.*\}', '', el.tag): (el.text or '').strip() for el in root.iter()}
            return {
                'eventType': flat.get('eventType'),
                'dateTime': flat.get('dateTime'),
                'AccessControllerEvent': {
                    'employeeNoString': flat.get('employeeNoString'),
                    'majorEventType': _to_int(flat.get('majorEventType')),
                    'subEventType': _to_int(flat.get('subEventType')),
                    'name': flat.get('name'),
                },
            }
        except (ET.ParseError, ValueError):
            return None
    return None


def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalise_hik_event(ev):
    """Pushed events and events fetched from the scanner look slightly different; make them the same shape."""
    ace = ev.get('AccessControllerEvent')
    if isinstance(ace, dict):  # pushed
        return {
            'employee': str(ace.get('employeeNoString') or ace.get('employeeNo') or '').strip(),
            'major': ace.get('majorEventType'),
            'minor': ace.get('subEventType'),
            'time': ev.get('dateTime'),
            'name': ace.get('name'),
        }
    return {  # fetched with the ISAPI event search
        'employee': str(ev.get('employeeNoString') or ev.get('employeeNo') or '').strip(),
        'major': ev.get('major'),
        'minor': ev.get('minor'),
        'time': ev.get('time'),
        'name': ev.get('name'),
    }


def is_attendance_event(n):
    """A successful identification: it names a person, is an access event, and is not a failed attempt."""
    return bool(n['employee']) and n['major'] in (5, None) and n['minor'] not in HIK_FAIL_MINORS


def _skew_text(delta):
    seconds = abs(int(delta.total_seconds()))
    hours, minutes = seconds // 3600, (seconds % 3600) // 60
    return f"{hours} h {minutes} min {'ahead of' if delta.total_seconds() > 0 else 'behind'} this computer"


@bio_bp.route('/hikvision/<key>', methods=['GET', 'POST'])
def hikvision_push(key):
    """The terminal's 'HTTP Listening' target. The key in the address is what keeps strangers out."""
    if not key_matches(key):
        return jsonify({'error': 'Invalid device key'}), 401
    if request.method == 'GET':
        return 'OK', 200

    ev = extract_event(request.get_data(cache=True))
    if ev is None:
        _log('Message received but it contained no readable event (ignored)', ok=False)
        return 'OK', 200

    if ev.get('eventType') not in (None, 'AccessControllerEvent'):
        return 'OK', 200  # heartbeats and other event kinds

    n = normalise_hik_event(ev)
    if not is_attendance_event(n):
        _log(f"Ignored event (major {n['major']}, minor {n['minor']}, no matched person)", ok=False)
        return 'OK', 200

    try:
        scan_time = parse_scan_time(n['time'])
    except ValueError as e:
        _log(str(e), ok=False)
        return 'OK', 200

    now = datetime.now()
    skew = scan_time - now
    _last_push.update(at=now, skew_seconds=skew.total_seconds())
    note = ''
    if abs(skew) > MAX_CLOCK_SKEW:
        note = f' [scanner clock is {_skew_text(skew)}, used this computer\'s time instead]'
        scan_time = now

    result = record_punch(n['employee'], scan_time)
    if result['ok']:
        _log(f"{result['name']} ({n['employee']}): {result['action'].replace('_', ' ')} "
             f"in {result['sign_in'] or '-'} out {result['sign_out'] or '-'}{note}")
    else:
        _log(f"{result['error']}{note}", ok=False)
    return 'OK', 200


# ---------------------------------------------------------------- pull: ask the terminal for stored events
def hik_config():
    return {
        'ip': os.getenv('HIK_DEVICE_IP', '').strip(),
        'port': os.getenv('HIK_DEVICE_PORT', '80').strip() or '80',
        'user': os.getenv('HIK_USERNAME', 'admin').strip() or 'admin',
        'password': os.getenv('HIK_PASSWORD', ''),
    }


def _local_offset_text():
    offset = datetime.now().astimezone().strftime('%z') or '+0000'
    return f'{offset[:3]}:{offset[3:]}'


def pull_hikvision_events(days=1, max_pages=100):
    """Fetch the last `days` days of events from the terminal (ISAPI) and apply the attendance ones."""
    cfg = hik_config()
    if not cfg['ip'] or not cfg['password']:
        raise RuntimeError('Set HIK_DEVICE_IP and HIK_PASSWORD (and HIK_USERNAME if it is not "admin") '
                           'before using Sync, then restart the server.')

    base = f"http://{cfg['ip']}:{cfg['port']}"
    manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    manager.add_password(None, base, cfg['user'], cfg['password'])
    opener = urllib.request.build_opener(
        urllib.request.HTTPDigestAuthHandler(manager), urllib.request.HTTPBasicAuthHandler(manager))

    now = datetime.now()
    start = (now - timedelta(days=max(days, 1) - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    offset = _local_offset_text()

    infos, position = [], 0
    for _ in range(max_pages):
        body = {'AcsEventCond': {
            'searchID': 'payroll', 'searchResultPosition': position, 'maxResults': 30, 'major': 0, 'minor': 0,
            'startTime': start.strftime('%Y-%m-%dT%H:%M:%S') + offset,
            'endTime': now.strftime('%Y-%m-%dT%H:%M:%S') + offset,
        }}
        request_obj = urllib.request.Request(
            f'{base}/ISAPI/AccessControl/AcsEvent?format=json', data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        with opener.open(request_obj, timeout=15) as response:
            data = json.loads(response.read().decode('utf-8', errors='ignore'))
        page = data.get('AcsEvent', {})
        batch = page.get('InfoList') or []
        infos.extend(batch)
        if page.get('responseStatusStrg') == 'MORE' and batch:
            position += len(batch)
        else:
            break

    summary = {'fetched': len(infos), 'applied': 0, 'duplicates': 0, 'skipped': 0, 'unknown': []}
    events = []
    for info in infos:
        n = normalise_hik_event(info)
        if not is_attendance_event(n):
            summary['skipped'] += 1
            continue
        try:
            events.append((parse_scan_time(n['time']), n))
        except ValueError:
            summary['skipped'] += 1
    for scan_time, n in sorted(events, key=lambda pair: pair[0]):
        result = record_punch(n['employee'], scan_time)
        if not result['ok']:
            if n['employee'] not in summary['unknown']:
                summary['unknown'].append(n['employee'])
        elif result['action'] == 'duplicate':
            summary['duplicates'] += 1
        else:
            summary['applied'] += 1
    _log(f"Sync: {summary['fetched']} events fetched, {summary['applied']} new, {summary['duplicates']} already recorded")
    return summary


@bio_bp.route('/sync', methods=['POST'])
def sync():
    user = current_user()
    if not user or user.role != 'Administrator':
        return jsonify({'error': 'Administrator access required'}), 403
    days = _to_int((request.get_json(silent=True) or {}).get('days')) or 1
    days = min(max(days, 1), 62)
    try:
        return jsonify(pull_hikvision_events(days)), 200
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 400
    except urllib.error.HTTPError as e:
        hint = ' (wrong scanner username or password?)' if e.code == 401 else ''
        return jsonify({'error': f'The scanner answered with an error: HTTP {e.code}{hint}'}), 502
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        return jsonify({'error': f'Could not reach the scanner at {hik_config()["ip"]}: {e}'}), 502


# ---------------------------------------------------------------- generic web hook (other brands)
@bio_bp.route('/punch', methods=['POST'])
def punch():
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    sent_key = request.headers.get('X-Device-Key') or data.get('api_key') or request.args.get('key') or ''
    if not key_matches(sent_key):
        return jsonify({'error': 'Invalid device key'}), 401

    identifier = data.get('employee_id') or data.get('biometric_id') or data.get('pin') or data.get('PIN')
    if not identifier:
        return jsonify({'error': 'Missing employee_id'}), 400
    try:
        scan_time = parse_scan_time(data.get('timestamp'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    result = record_punch(identifier, scan_time)
    return jsonify(result), (200 if result['ok'] else 404)


# ---------------------------------------------------------------- website: live feed + setup info
@bio_bp.route('/today', methods=['GET'])
def today():
    """Today's attendance with sign-in / sign-out times (the dashboard polls this)."""
    now = datetime.now()
    recs = Attendance.query.filter_by(year=now.year, month=now.month, day=now.day).all()
    ids = [a.employee_id for a in recs]
    emps = {e.id: e for e in Employee.query.filter(Employee.id.in_(ids), Employee.active.is_(True)).all()} if ids else {}

    rows, latest = [], None
    for a in recs:
        emp = emps.get(a.employee_id)
        if not emp or not (a.sign_in_time or a.code == 'P'):
            continue
        last_touch = a.sign_out_time or a.sign_in_time
        if last_touch and (latest is None or last_touch > latest):
            latest = last_touch
        rows.append({
            'employee_id': emp.id,
            'name': emp.name,
            'category': emp.category,
            'code': a.code,
            'sign_in': a.sign_in_time.strftime('%H:%M') if a.sign_in_time else None,
            'sign_out': a.sign_out_time.strftime('%H:%M') if a.sign_out_time else None,
            '_sort': (last_touch or datetime.min).isoformat(),
        })
    rows.sort(key=lambda r: r['_sort'], reverse=True)
    for r in rows:
        r.pop('_sort')

    return jsonify({
        'date': now.strftime('%Y-%m-%d'),
        'rows': rows,
        'latest': latest.isoformat() if latest else None,
    }), 200


@bio_bp.route('/setup-info', methods=['GET'])
def setup_info():
    user = current_user()
    if not user or user.role != 'Administrator':
        return jsonify({'error': 'Administrator access required'}), 403
    key = get_device_key()
    port = request.host.split(':')[-1] if ':' in request.host else '5000'
    cfg = hik_config()
    skew = _last_push['skew_seconds']
    return jsonify({
        'api_key': key,
        'lan_ip': guess_lan_ip(),
        'port': port,
        'hikvision_path': f'/api/biometric/hikvision/{key}',
        'pull_configured': bool(cfg['ip'] and cfg['password']),
        'pull_ip': cfg['ip'],
        'last_push': _last_push['at'].strftime('%Y-%m-%d %H:%M:%S') if _last_push['at'] else None,
        'clock_skew_minutes': round(skew / 60) if skew is not None and abs(skew) > MAX_CLOCK_SKEW.total_seconds() else None,
        'recent': list(_recent)[::-1][:20],
    }), 200