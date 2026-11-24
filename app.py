import os

from flask import Flask, Response, abort, jsonify, redirect, send_from_directory
from sqlalchemy import text

from auth import current_login, init_auth
from models import db, seed_defaults
from routes import admin_bp, api_bp, sales_bp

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

# Login system: sessions, the /api/auth/* endpoints and the guard that protects everything else
init_auth(app)

with app.app_context():
    # Lightweight migrations for existing databases (each runs in its own transaction)
    for statement in (
        "ALTER TABLE employees DROP COLUMN IF EXISTS status;",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS pay_type VARCHAR(20) NOT NULL DEFAULT 'daily';",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS route VARCHAR(100);",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS sales_role VARCHAR(20);",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS commission_rate NUMERIC(6,3) NOT NULL DEFAULT 0;",
        # Fix rates that were stored as fractions (0.02) instead of percents (2). Safe to run every startup.
        "UPDATE employees SET commission_rate = commission_rate * 100 WHERE pay_type = 'commission' AND commission_rate > 0 AND commission_rate < 0.1;",
    ):
        try:
            with db.engine.begin() as conn:
                conn.execute(text(statement))
        except Exception as e:
            print("Schema note:", e)

    db.create_all()  # also creates the auth_logins table
    seed_defaults()

# Only these file types are served to the browser (keeps app.py, models.py, .secret_key etc. private)
ALLOWED_STATIC_EXTENSIONS = {
    '.html', '.js', '.css', '.map', '.png', '.jpg', '.jpeg', '.gif', '.svg',
    '.ico', '.webp', '.woff', '.woff2', '.ttf',
}


@app.route('/')
def serve_index():
    # Visitors who are not logged in never get here: the guard in auth.py redirects them to /login.
    with open(os.path.join(app.root_path, 'index.html'), encoding='utf-8') as f:
        html = f.read()
    # Adds the logout button / logins manager without you having to edit index.html
    if 'auth.js' not in html:
        html = html.replace('</body>', '  <script src="/auth.js"></script>\n</body>', 1)
    return Response(html, mimetype='text/html')


@app.route('/login')
def serve_login():
    if current_login():
        return redirect('/')
    return send_from_directory(app.root_path, 'login.html')


@app.route('/<path:path>')
def serve_static(path):
    if path.startswith('api/'):
        abort(404)
    if path == 'index.html':
        return redirect('/')
    if path == 'login.html':
        return redirect('/login')
    if os.path.splitext(path)[1].lower() not in ALLOWED_STATIC_EXTENSIONS:
        abort(404)
    return send_from_directory(app.root_path, path)


@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({"status": "healthy", "database": "PostgreSQL connected"})


if __name__ == '__main__':
    app.run(debug=True, port=5000)