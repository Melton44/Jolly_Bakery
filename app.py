import os
from datetime import timedelta

from flask import Flask, abort, jsonify, redirect, send_from_directory
from sqlalchemy import text

from auth import auth_bp, current_user, install_guard, load_secret_key
from biometric import adms_bp, bio_bp, get_device_key
from models import db, seed_defaults
from perf import install_timing
from routes import admin_bp, api_bp, sales_bp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__, static_folder=None)

# PostgreSQL connection - set DATABASE_URL in your environment instead of hardcoding the password
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv(
    'DATABASE_URL',
    'postgresql://postgres:1041@localhost:5432/jolly_bakery'
)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Login sessions
app.config['SECRET_KEY'] = load_secret_key(BASE_DIR)
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# Set SESSION_COOKIE_SECURE=1 in the environment when the site is only served over https
app.config['SESSION_COOKIE_SECURE'] = os.getenv('SESSION_COOKIE_SECURE') == '1'

db.init_app(app)

app.register_blueprint(auth_bp)
app.register_blueprint(api_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(sales_bp)
app.register_blueprint(bio_bp)    # fingerprint scanner webhook + live feed
app.register_blueprint(adms_bp)   # ZKTeco push protocol (/iclock/*)
install_timing(app)  # adds Server-Timing / X-DB-Queries headers and logs slow requests
install_guard(app)  # every /api call needs a logged-in user (except login/setup/status/health/scanner punch)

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
        # Fingerprint sign-in / sign-out times
        "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS sign_in_time TIMESTAMP WITHOUT TIME ZONE;",
        "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS sign_out_time TIMESTAMP WITHOUT TIME ZONE;",
        # Indexes for the date lookups (scan feed, route returns)
        "CREATE INDEX IF NOT EXISTS ix_attendance_date ON attendance (year, month, day);",
        "CREATE INDEX IF NOT EXISTS ix_route_returns_period ON route_daily_returns (year, month);",
        # Login passwords (stored hashed)
        "ALTER TABLE system_users ADD COLUMN IF NOT EXISTS password_hash VARCHAR(255);",
    ):
        try:
            with db.engine.begin() as conn:
                conn.execute(text(statement))
        except Exception as e:
            print("Schema note:", e)

    db.create_all()
    seed_defaults()

# Only these file types are served to the browser (keeps app.py, models.py etc. private)
ALLOWED_STATIC_EXTENSIONS = {
    '.html', '.js', '.css', '.map', '.png', '.jpg', '.jpeg', '.gif', '.svg',
    '.ico', '.webp', '.woff', '.woff2', '.ttf',
}


@app.route('/')
def serve_index():
    if not current_user():
        return redirect('/login')
    return send_from_directory('.', 'index.html')


@app.route('/login')
def serve_login():
    if current_user():
        return redirect('/')
    return send_from_directory('.', 'login.html')


@app.route('/<path:path>')
def serve_static(path):
    if path.startswith('api/'):
        abort(404)
    if os.path.splitext(path)[1].lower() not in ALLOWED_STATIC_EXTENSIONS:
        abort(404)
    # The app page itself is private; the login page, scripts and styles are public
    if path.lower() == 'index.html' and not current_user():
        return redirect('/login')
    return send_from_directory('.', path)


@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({"status": "healthy", "database": "PostgreSQL connected"})


if __name__ == '__main__':
    print(f"[biometric] Device key for the scanner webhook: {get_device_key()}")
    # host 0.0.0.0 lets the fingerprint scanner (and other computers) on your network reach the system
    app.run(debug=True, host='0.0.0.0', port=5000)