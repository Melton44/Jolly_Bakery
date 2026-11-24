"""Manage logins from the command line - handy if the administrator forgets their password.

Usage (run from the project folder, with the same DATABASE_URL the app uses):
    python manage_logins.py list
    python manage_logins.py add <username> [role]     role: Administrator | Payroll Staff | Management
    python manage_logins.py reset <username>
    python manage_logins.py delete <username>
"""
import getpass
import sys

from werkzeug.security import generate_password_hash

from app import app
from auth import LOGIN_ROLES, MAX_LOGINS, AuthLogin, validate_password, validate_username
from models import db


def ask_password():
    while True:
        first = getpass.getpass('New password (at least 8 characters): ')
        try:
            validate_password(first)
        except ValueError as e:
            print(' ', e)
            continue
        if first != getpass.getpass('Confirm password: '):
            print('  The passwords do not match.')
            continue
        return first


def main(argv):
    if not argv or argv[0] not in ('list', 'add', 'reset', 'delete'):
        print(__doc__)
        return 1

    cmd = argv[0]
    with app.app_context():
        if cmd == 'list':
            users = AuthLogin.query.order_by(AuthLogin.username).all()
            print(f'{len(users)} of {MAX_LOGINS} logins in use')
            for u in users:
                print(f'  {u.username:<20} {u.role}')
            return 0

        if len(argv) < 2:
            print(__doc__)
            return 1
        try:
            username = validate_username(argv[1])
        except ValueError as e:
            print('Error:', e)
            return 1
        user = AuthLogin.query.filter_by(username=username).first()

        if cmd == 'add':
            role = argv[2] if len(argv) > 2 else ('Administrator' if AuthLogin.query.count() == 0 else 'Payroll Staff')
            if role not in LOGIN_ROLES:
                print(f'Error: role must be one of {list(LOGIN_ROLES)}')
                return 1
            if user:
                print(f'Error: "{username}" already exists (use reset to change the password).')
                return 1
            if AuthLogin.query.count() >= MAX_LOGINS:
                print(f'Error: the maximum of {MAX_LOGINS} logins has been reached. Delete one first.')
                return 1
            db.session.add(AuthLogin(username=username, password_hash=generate_password_hash(ask_password()), role=role))
            db.session.commit()
            print(f'Created login "{username}" ({role}).')

        elif cmd == 'reset':
            if not user:
                print(f'Error: no login named "{username}".')
                return 1
            user.password_hash = generate_password_hash(ask_password())
            db.session.commit()
            print(f'Password reset for "{username}". Any open sessions for them have ended.')

        elif cmd == 'delete':
            if not user:
                print(f'Error: no login named "{username}".')
                return 1
            if user.role == 'Administrator' and AuthLogin.query.filter_by(role='Administrator').count() <= 1:
                print('Error: that is the only Administrator. Make another one first.')
                return 1
            db.session.delete(user)
            db.session.commit()
            print(f'Deleted login "{username}".')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))