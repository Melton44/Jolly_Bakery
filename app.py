import os

from flask import Flask, Response, abort, jsonify, redirect, send_from_directory
from sqlalchemy import text

from auth import current_login, init_auth
from biometrics import bio_bp, get_device_key
from models import db, seed_defaults
from perf import install_timing
from routes import admin_bp, api_bp, sales_bp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# The login helper script (header buttons, Logins screen). It is added to the main page automatically,
# so index.html does not need to change. Save it next to this file with this name.
AUTH_SCRIPT = 'auth.js'

app = Flask(__name__, static_folder=None)

# PostgreSQL connection - set DATABASE_URL in your environment instead of hardcoding the password
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv(
    'DATABASE_URL',
    'postgresql://postgres:1041@localhost:5432/jolly_bakery'
)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

app.register_blueprint(api_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(sales_bp)
app.register_blueprint(bio_bp)    # biometric scanner (Hikvision push, sync, web hook) + live feed
install_timing(app)               # Server-Timing / X-DB-Queries headers and a console line for slow requests
init_auth(app)                    # /api/auth/*, the session settings and the login guard (auth.py)

with app.app_context():
    # Lightweight migrations for existing databases (each runs in its own transaction)
    for statement in (
        "ALTER TABLE employees DROP COLUMN IF EXISTS status;",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS pay_type VARCHAR(20) NOT NULL DEFAULT 'daily';",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS route VARCHAR(100);",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS sales_role VARCHAR(20);",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS commission_rate NUMERIC(6,3) NOT NULL DEFAULT 0;",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS biometric_id VARCHAR(50);",
        # Fix rates that were stored as fractions (0.02) instead of percents (2). Safe to run every startup.
        "UPDATE employees SET commission_rate = commission_rate * 100 WHERE pay_type = 'commission' AND commission_rate > 0 AND commission_rate < 0.1;",
        # Scanner sign-in / sign-out times
        "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS sign_in_time TIMESTAMP WITHOUT TIME ZONE;",
        "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS sign_out_time TIMESTAMP WITHOUT TIME ZONE;",
        # Indexes for the date lookups (scan feed, route returns)
        "CREATE INDEX IF NOT EXISTS ix_attendance_date ON attendance (year, month, day);",
        "CREATE INDEX IF NOT EXISTS ix_route_returns_period ON route_daily_returns (year, month);",
    ):
        try:
            with db.engine.begin() as conn:
                conn.execute(text(statement))
        except Exception as e:
            print("Schema note:", e)

    db.create_all()   # also creates the auth_logins table the first time
    seed_defaults()

# Only these file types are served to the browser (keeps app.py, models.py etc. private)
ALLOWED_STATIC_EXTENSIONS = {
    '.html', '.js', '.css', '.map', '.png', '.jpg', '.jpeg', '.gif', '.svg',
    '.ico', '.webp', '.woff', '.woff2', '.ttf',
}


def index_page():
    """index.html with the login helper script added (the login guard has already checked who is asking)."""
    with open(os.path.join(BASE_DIR, 'index.html'), encoding='utf-8') as f:
        html = f.read()
    if os.path.exists(os.path.join(BASE_DIR, AUTH_SCRIPT)) and AUTH_SCRIPT not in html:
        tag = f'<script src="{AUTH_SCRIPT}"></script>'
        html = html.replace('</body>', tag + '\n</body>', 1) if '</body>' in html else html + tag
    return Response(html, mimetype='text/html')


@app.route('/')
def serve_index():
    return index_page()


@app.route('/login')
def serve_login():
    if current_login():
        return redirect('/')
    return send_from_directory('.', 'login.html')


@app.route('/<path:path>')
def serve_static(path):
    if path.startswith('api/'):
        abort(404)
    if os.path.splitext(path)[1].lower() not in ALLOWED_STATIC_EXTENSIONS:
        abort(404)
    if path.lower() == 'index.html':
        return index_page()
    return send_from_directory('.', path)


@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({"status": "healthy", "database": "PostgreSQL connected"})


if __name__ == '__main__':
    print(f"[biometric] Hikvision 'HTTP Listening' URL path: /api/biometric/hikvision/{get_device_key()}")
    # host 0.0.0.0 lets the biometric scanner (and other computers) on your network reach the system
    app.run(debug=True, host='0.0.0.0', port=5000)