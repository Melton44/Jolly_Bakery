"""Login system for the Jolly Bakery payroll app.

* At most MAX_LOGINS (5) accounts can exist - enforced on the server.
* Passwords are stored hashed (never in plain text).
* Sessions are signed, HttpOnly cookies that expire after SESSION_HOURS.
* Repeated wrong passwords temporarily lock the account/IP out.
* Everything except the login page and /api/auth/* needs a logged-in session.
* The Admin Panel endpoints (/api/admin/*) are Administrator-only.
"""
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, jsonify, redirect, request, session
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import db

MAX_LOGINS = 5
LOGIN_ROLES = ("Administrator", "Payroll Staff", "Management")
MIN_PASSWORD_LENGTH = 8
SESSION_HOURS = 12

# Brute-force protection
MAX_FAILS_PER_USER = 5      # wrong passwords per username+IP ...
MAX_FAILS_PER_IP = 20       # ... or per IP overall ...
LOCKOUT_SECONDS = 15 * 60   # ... within this window locks further attempts

USERNAME_RE = re.compile(r'^[a-z0-9._-]{3,30}$')

auth_bp = Blueprint('auth', __name__, url_prefix='/api/auth')

# Public = reachable without logging in
PUBLIC_PATHS = {
    '/login', '/login.html', '/api/health',
    '/api/auth/status', '/api/auth/login', '/api/auth/setup', '/api/auth/logout',
    # The biometric scanner cannot log in. It proves itself with the secret device key instead.
    '/api/biometric/punch',
}
# The Hikvision terminal posts to /api/biometric/hikvision/<device key>; the key is part of the address
PUBLIC_PREFIXES = ('/api/biometric/hikvision/',)


class AuthLogin(db.Model):
    __tablename__ = 'auth_logins'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default='Payroll Staff')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, nullable=True)


# Used so a wrong username takes as long to reject as a wrong password
_DUMMY_HASH = generate_password_hash('not-a-real-password')


# ==========================================
# VALIDATION HELPERS
# ==========================================
def validate_username(raw):
    username = (raw or '').strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError('Username must be 3-30 characters: letters, numbers, dot, dash or underscore')
    return username


def validate_password(raw):
    if not isinstance(raw, str) or len(raw) < MIN_PASSWORD_LENGTH:
        raise ValueError(f'Password must be at least {MIN_PASSWORD_LENGTH} characters')
    if len(raw) > 128:
        raise ValueError('Password is too long (max 128 characters)')
    return raw


def _user_json(user):
    return {'id': user.id, 'username': user.username, 'role': user.role}


def _is_local_request():
    return request.remote_addr in ('127.0.0.1', '::1')


# ==========================================
# SESSIONS
# ==========================================
def _session_token(user):
    # Changes whenever the password changes, which ends that user's other sessions
    return user.password_hash[-16:]


def start_session(user):
    session.clear()
    session['uid'] = user.id
    session['tok'] = _session_token(user)
    session.permanent = True


def current_login():
    uid = session.get('uid')
    if not uid:
        return None
    user = db.session.get(AuthLogin, uid)
    if not user or session.get('tok') != _session_token(user):
        session.clear()
        return None
    return user


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_login()
        if not user:
            return jsonify({'error': 'Please log in'}), 401
        if user.role != 'Administrator':
            return jsonify({'error': 'Administrator access required'}), 403
        return fn(*args, **kwargs)
    return wrapper


# ==========================================
# LOCKOUT AFTER REPEATED FAILURES (kept in memory; resets when the server restarts)
# ==========================================
_failures = {}


def _recent(key):
    now = time.time()
    stamps = [t for t in _failures.get(key, []) if now - t < LOCKOUT_SECONDS]
    if stamps:
        _failures[key] = stamps
    else:
        _failures.pop(key, None)
    return stamps


def _keys(username):
    ip = request.remote_addr or '?'
    return ((f'u|{ip}|{username}', MAX_FAILS_PER_USER), (f'ip|{ip}', MAX_FAILS_PER_IP))


def _lockout_seconds_left(username):
    for key, limit in _keys(username):
        stamps = _recent(key)
        if len(stamps) >= limit:
            return int(LOCKOUT_SECONDS - (time.time() - stamps[0]))
    return 0


def _record_failure(username):
    now = time.time()
    for key, _limit in _keys(username):
        _failures.setdefault(key, []).append(now)


def _clear_failures(username):
    _failures.pop(_keys(username)[0][0], None)


# ==========================================
# PUBLIC ENDPOINTS
# ==========================================
@auth_bp.route('/status', methods=['GET'])
def status():
    user = current_login()
    count = AuthLogin.query.count()
    return jsonify({
        'authenticated': bool(user),
        'user': _user_json(user) if user else None,
        'setup_required': count == 0,
        'setup_allowed_here': count == 0 and _is_local_request(),
        'max_logins': MAX_LOGINS,
    })


@auth_bp.route('/login', methods=['POST'])
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip().lower()
    password = data.get('password')
    password = password if isinstance(password, str) else ''

    wait = _lockout_seconds_left(username)
    if wait > 0:
        minutes = max(1, -(-wait // 60))
        return jsonify({'error': f'Too many failed attempts. Try again in {minutes} minute(s).'}), 429

    user = AuthLogin.query.filter_by(username=username).first() if username else None
    password_ok = check_password_hash(user.password_hash if user else _DUMMY_HASH, password)

    if not (user and password_ok):
        _record_failure(username)
        return jsonify({'error': 'Invalid username or password'}), 401

    _clear_failures(username)
    user.last_login = datetime.utcnow()
    db.session.commit()
    start_session(user)
    return jsonify({'success': True, 'user': _user_json(user)}), 200


@auth_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'success': True}), 200


@auth_bp.route('/setup', methods=['POST'])
def setup():
    """Creates the very first login (an Administrator). Only works while no logins exist,
    and only from the computer that runs the server."""
    if AuthLogin.query.count() > 0:
        return jsonify({'error': 'Setup has already been completed'}), 403
    if not _is_local_request():
        return jsonify({'error': 'The first login must be created on the computer running the server '
                                 '(or with: python manage_logins.py add <username>)'}), 403

    data = request.get_json(silent=True) or {}
    try:
        username = validate_username(data.get('username'))
        password = validate_password(data.get('password'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    user = AuthLogin(username=username, password_hash=generate_password_hash(password), role='Administrator')
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': 'Setup has already been completed'}), 403
    start_session(user)
    return jsonify({'success': True, 'user': _user_json(user)}), 200


# ==========================================
# LOGGED-IN ENDPOINTS
# ==========================================
@auth_bp.route('/password', methods=['POST'])
def change_own_password():
    user = current_login()
    if not user:
        return jsonify({'error': 'Please log in'}), 401

    data = request.get_json(silent=True) or {}
    current = data.get('current_password')
    if not isinstance(current, str) or not check_password_hash(user.password_hash, current):
        return jsonify({'error': 'Your current password is incorrect'}), 400
    try:
        new_password = validate_password(data.get('new_password'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    start_session(user)  # keep this browser logged in; other sessions end
    return jsonify({'success': True, 'message': 'Password changed'}), 200


# ==========================================
# ADMINISTRATOR: MANAGE THE (MAX 5) LOGINS
# ==========================================
def _administrator_count():
    return AuthLogin.query.filter_by(role='Administrator').count()


@auth_bp.route('/logins', methods=['GET'])
@admin_required
def list_logins():
    users = AuthLogin.query.order_by(AuthLogin.username.asc()).all()
    return jsonify({
        'logins': [{
            **_user_json(u),
            'last_login': u.last_login.isoformat(sep=' ', timespec='minutes') if u.last_login else None,
        } for u in users],
        'max_logins': MAX_LOGINS,
        'slots_left': max(0, MAX_LOGINS - len(users)),
    }), 200


@auth_bp.route('/logins', methods=['POST'])
@admin_required
def create_login():
    data = request.get_json(silent=True) or {}

    if AuthLogin.query.count() >= MAX_LOGINS:
        return jsonify({'error': f'The maximum of {MAX_LOGINS} logins has been reached. Delete one first.'}), 400

    role = data.get('role', 'Payroll Staff')
    if role not in LOGIN_ROLES:
        return jsonify({'error': f'Role must be one of {list(LOGIN_ROLES)}'}), 400
    try:
        username = validate_username(data.get('username'))
        password = validate_password(data.get('password'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    if AuthLogin.query.filter_by(username=username).first():
        return jsonify({'error': f'The username "{username}" is already taken'}), 400

    db.session.add(AuthLogin(username=username, password_hash=generate_password_hash(password), role=role))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': f'The username "{username}" is already taken'}), 400
    return jsonify({'success': True, 'message': f'Login "{username}" created'}), 200


@auth_bp.route('/logins/<int:login_id>', methods=['PUT'])
@admin_required
def update_login(login_id):
    user = db.session.get(AuthLogin, login_id)
    if not user:
        return jsonify({'error': 'Login not found'}), 404

    data = request.get_json(silent=True) or {}
    changed = []

    if 'role' in data:
        role = data['role']
        if role not in LOGIN_ROLES:
            return jsonify({'error': f'Role must be one of {list(LOGIN_ROLES)}'}), 400
        if user.role == 'Administrator' and role != 'Administrator' and _administrator_count() <= 1:
            return jsonify({'error': 'There must always be at least one Administrator'}), 400
        user.role = role
        changed.append('role')

    if data.get('password'):
        try:
            user.password_hash = generate_password_hash(validate_password(data['password']))
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        changed.append('password')

    if not changed:
        return jsonify({'error': 'Nothing to update'}), 400

    db.session.commit()
    me = current_login()
    if me and me.id == user.id:
        start_session(user)  # an admin editing themselves should not be logged out
    return jsonify({'success': True, 'message': f'Updated {" and ".join(changed)} for "{user.username}"'}), 200


@auth_bp.route('/logins/<int:login_id>', methods=['DELETE'])
@admin_required
def delete_login(login_id):
    user = db.session.get(AuthLogin, login_id)
    if not user:
        return jsonify({'error': 'Login not found'}), 404

    me = current_login()
    if me and me.id == user.id:
        return jsonify({'error': 'You cannot delete the login you are using'}), 400
    if user.role == 'Administrator' and _administrator_count() <= 1:
        return jsonify({'error': 'There must always be at least one Administrator'}), 400

    name = user.username
    db.session.delete(user)
    db.session.commit()
    return jsonify({'success': True, 'message': f'Login "{name}" deleted'}), 200


# ==========================================
# APP-WIDE GUARD
# ==========================================
def _require_login():
    path = request.path
    if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
        return None

    user = current_login()
    if not user:
        if path.startswith('/api/'):
            return jsonify({'error': 'Please log in'}), 401
        return redirect('/login')

    # Admin Panel (users, backups, statutory rates): Administrator only.
    # Everyone may READ the statutory rates because the payroll tables use them.
    if path.startswith('/api/admin/') and user.role != 'Administrator':
        if not (path == '/api/admin/statutory' and request.method == 'GET'):
            return jsonify({'error': 'Administrator access required'}), 403
    return None


def _no_cache(response):
    # Stops the browser showing private pages from cache after logging out (Back button)
    if request.path.startswith('/api/') or request.path in ('/', '/login', '/index.html', '/login.html'):
        response.headers['Cache-Control'] = 'no-store'
    return response


def _load_secret_key(app):
    key = os.getenv('SECRET_KEY')
    if key:
        return key

    path = os.path.join(app.root_path, '.secret_key')
    try:
        with open(path, encoding='utf-8') as f:
            key = f.read().strip()
            if key:
                return key
    except FileNotFoundError:
        pass

    key = secrets.token_hex(32)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def init_auth(app):
    """Call once after creating the Flask app."""
    app.config['SECRET_KEY'] = _load_secret_key(app)
    app.config.update(
        SESSION_COOKIE_NAME='jb_session',
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=os.getenv('HTTPS_ONLY') == '1',  # set HTTPS_ONLY=1 when served over https
        PERMANENT_SESSION_LIFETIME=timedelta(hours=SESSION_HOURS),
    )
    app.register_blueprint(auth_bp)
    app.before_request(_require_login)
    app.after_request(_no_cache)