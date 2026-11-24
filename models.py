from datetime import datetime
from decimal import Decimal
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

VALID_ROLES = ["Administrator", "Payroll Staff", "Management"]

# 'daily' = fixed daily rate, 'commission' = paid from route commissions (Sales department only)
PAY_TYPES = ("daily", "commission")
COMMISSION_CATEGORY = "Sales"
SALES_ROLES = ("Driver", "Salesperson")

# Fallback / seed values for statutory settings (rates stored as fractions)
DEFAULT_RATES = {
    'sha': Decimal('0.0275'),
    'nssf': Decimal('0.0600'),
    'housing_fund': Decimal('0.0150'),
    'service_charge': Decimal('150.00'),
}


class Employee(db.Model):
    __tablename__ = 'employees'

    id = db.Column(db.String(50), primary_key=True)  # e.g. "JB-101"
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(50), nullable=False)  # Simba, Chui, Ndovu, Nyati, Tiger, Cheetah, Cakes, Oven, Others
    daily_rate = db.Column(db.Numeric(10, 2), nullable=False)  # Current daily rate
    active = db.Column(db.Boolean, default=True, nullable=False)
    pay_type = db.Column(db.String(20), nullable=False, default='daily', server_default='daily')
    # Sales commission staff: their route, role on it, and commission (percent of the route's daily returns)
    route = db.Column(db.String(100), nullable=True)
    sales_role = db.Column(db.String(20), nullable=True)  # 'Driver' or 'Salesperson'
    commission_rate = db.Column(db.Numeric(6, 3), nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Relationships
    attendance_records = db.relationship('Attendance', backref='employee', lazy=True, cascade='all, delete-orphan')
    payroll_records = db.relationship('MonthlyPayroll', backref='employee', lazy=True, cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Employee {self.name} ({self.id})>"


class Attendance(db.Model):
    __tablename__ = 'attendance'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    employee_id = db.Column(db.String(50), db.ForeignKey('employees.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    day = db.Column(db.Integer, nullable=False)
    code = db.Column(db.String(5), nullable=False, default='-')  # P, O, A, -

    # Business Rule: Prevent duplicate attendance records for the same employee on the same date
    __table_args__ = (
        db.UniqueConstraint('employee_id', 'year', 'month', 'day', name='uq_employee_date_attendance'),
    )


class MonthlyPayroll(db.Model):
    __tablename__ = 'monthly_payroll'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    employee_id = db.Column(db.String(50), db.ForeignKey('employees.id'), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)

    # Critical Rule: Daily rate snapshot for historical accuracy
    daily_rate_snapshot = db.Column(db.Numeric(10, 2), nullable=False)

    # Manual Monthly Inputs
    overtime = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)
    house_allowance = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)
    others = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)
    advance = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)
    uniform = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)
    paye = db.Column(db.Numeric(10, 2), default=0.00, nullable=False)

    # Payment Tracking
    received = db.Column(db.Boolean, default=False, nullable=False)
    received_date = db.Column(db.DateTime, nullable=True)

    # Business Rule: Exactly one payroll record per employee per month
    __table_args__ = (
        db.UniqueConstraint('employee_id', 'year', 'month', name='uq_employee_monthly_payroll'),
    )


# ==========================================
# SALES ROUTE RETURNS
# ==========================================
class RouteDailyReturn(db.Model):
    """Money a Sales route returned on one day. A route is simply the Route name set on its employees."""
    __tablename__ = 'route_daily_returns'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    route = db.Column(db.String(100), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    day = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('route', 'year', 'month', 'day', name='uq_route_daily_return'),
    )


# ==========================================
# ADMIN MODELS
# ==========================================
class SystemUser(db.Model):
    __tablename__ = 'system_users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    role = db.Column(db.String(50), nullable=False, default='Payroll Staff')


class StatutorySetting(db.Model):
    __tablename__ = 'statutory_settings'

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(50), unique=True, nullable=False)
    value = db.Column(db.Numeric(10, 4), nullable=False)


def get_statutory_rates():
    """Current statutory rates as Decimals, falling back to defaults for any missing key."""
    rates = dict(DEFAULT_RATES)
    for s in StatutorySetting.query.all():
        if s.key in rates:
            rates[s.key] = Decimal(str(s.value))
    return rates


def seed_defaults():
    """Insert any missing statutory rates and a first admin user. Safe to run on every startup."""
    existing = {s.key for s in StatutorySetting.query.all()}
    for key, value in DEFAULT_RATES.items():
        if key not in existing:
            db.session.add(StatutorySetting(key=key, value=value))

    if SystemUser.query.count() == 0:
        db.session.add(SystemUser(username='admin', role='Administrator'))

    db.session.commit()