import calendar
import io
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, send_file, session
from sqlalchemy.exc import IntegrityError

from models import (
    Attendance, Employee, MonthlyPayroll, RouteDailyReturn, StatutorySetting, SystemUser,
    COMMISSION_CATEGORY, DEFAULT_RATES, MAX_SYSTEM_USERS, MIN_PASSWORD_LENGTH, PAY_TYPES, SALES_ROLES,
    VALID_ROLES, db, get_statutory_rates,
)

api_bp = Blueprint('api', __name__, url_prefix='/api')
admin_bp = Blueprint('admin', __name__, url_prefix='/api/admin')
sales_bp = Blueprint('sales', __name__, url_prefix='/api/sales')

VALID_CATEGORIES = ["Simba", "Chui", "Ndovu", "Nyati", "Tiger", "Cheetah", "Cakes", "Oven", "Sales", "Others"]


# ==========================================
# 1. EMPLOYEE MANAGEMENT ENDPOINTS
# ==========================================
@api_bp.route('/employees', methods=['GET'])
def get_employees():
    employees = Employee.query.order_by(Employee.name.asc()).all()
    result = [{
        'id': emp.id,
        'name': emp.name,
        'category': emp.category,
        'daily_rate': float(emp.daily_rate),
        'active': emp.active,
        'pay_type': emp.pay_type or 'daily',
        'route': emp.route,
        'sales_role': emp.sales_role,
        'commission_rate': float(emp.commission_rate or 0),
        'biometric_id': emp.biometric_id or ''
    } for emp in employees]
    return jsonify(result), 200


@api_bp.route('/employees/save', methods=['POST'])
def save_employee():
    data = request.get_json() or {}
    emp_id = data.get('id')
    name = data.get('name')
    category = data.get('category')
    daily_rate = data.get('daily_rate')
    active = data.get('active', True)
    pay_type = data.get('pay_type', 'daily')

    if not all([emp_id, name, category, daily_rate is not None]):
        return jsonify({'error': 'Missing required fields'}), 400

    if category not in VALID_CATEGORIES:
        return jsonify({'error': f'Invalid category. Must be one of {VALID_CATEGORIES}'}), 400

    if pay_type not in PAY_TYPES:
        return jsonify({'error': f'Pay type must be one of {list(PAY_TYPES)}'}), 400
    if pay_type == 'commission' and category != COMMISSION_CATEGORY:
        return jsonify({'error': 'Commission pay is only available in the Sales department'}), 400

    route = (data.get('route') or '').strip().upper() or None
    sales_role = data.get('sales_role') or None
    biometric_id = (str(data.get('biometric_id') or '')).strip() or None
    if biometric_id:
        clash = Employee.query.filter(Employee.biometric_id == biometric_id, Employee.id != emp_id).first()
        if clash:
            return jsonify({'error': f'Scanner ID {biometric_id} is already used by {clash.name}'}), 400
    try:
        commission_rate = _parse_rate(data.get('commission_rate'), default='0')
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    if pay_type == 'commission':
        if not route:
            return jsonify({'error': 'Route is required for commission staff'}), 400
        if sales_role not in SALES_ROLES:
            return jsonify({'error': f'Role on route must be one of {list(SALES_ROLES)}'}), 400
    else:
        sales_role = None
        if category == COMMISSION_CATEGORY:
            # Fixed-rate Sales staff keep their shop name (route column) and may also earn a commission %
            # of that shop's daily returns on top of their daily rate
            if not route:
                existing = db.session.get(Employee, emp_id)
                route = existing.route if existing else None
        else:
            route, commission_rate = None, Decimal('0')

    try:
        numeric_rate = Decimal(str(daily_rate))
    except InvalidOperation:
        return jsonify({'error': 'Daily rate must be a number'}), 400

    emp = db.session.get(Employee, emp_id)
    if emp:
        emp.name = name
        emp.category = category
        emp.daily_rate = numeric_rate
        emp.active = bool(active)
        emp.pay_type = pay_type
        emp.route = route
        emp.sales_role = sales_role
        emp.commission_rate = commission_rate
    else:
        emp = Employee(id=emp_id, name=name, category=category, daily_rate=numeric_rate,
                       active=bool(active), pay_type=pay_type, route=route,
                       sales_role=sales_role, commission_rate=commission_rate)
        db.session.add(emp)

    if 'biometric_id' in data:
        emp.biometric_id = biometric_id

    # Payroll uses a per-month snapshot of the daily rate, so keep the month being viewed in sync
    year, month = data.get('year'), data.get('month')
    if year and month and pay_type != 'commission':
        rec = MonthlyPayroll.query.filter_by(employee_id=emp.id, year=year, month=month).first()
        if rec:
            rec.daily_rate_snapshot = numeric_rate

    db.session.commit()
    return jsonify({
        'success': True,
        'message': f'Employee {name} saved successfully',
        'employee': {
            'id': emp.id,
            'name': emp.name,
            'category': emp.category,
            'daily_rate': float(emp.daily_rate),
            'active': emp.active,
            'pay_type': emp.pay_type,
            'route': emp.route,
            'sales_role': emp.sales_role,
            'commission_rate': float(emp.commission_rate or 0),
            'biometric_id': emp.biometric_id or ''
        }
    }), 200


@api_bp.route('/employees/rate', methods=['POST'])
def set_employee_rate():
    """
    Edit one person's rate from the payroll tables.
      field = 'commission' -> commission % (0-100) of the route/shop returns (any Sales staff, fixed-rate included)
      field = 'daily'      -> daily rate in KES (fixed-rate staff)
    With no field: commission staff get their %, everyone else their daily rate.
    """
    data = request.get_json() or {}
    emp = db.session.get(Employee, data.get('employee_id'))
    if not emp:
        return jsonify({'error': 'Employee not found'}), 404
    if data.get('rate') in (None, ''):
        return jsonify({'error': 'Rate is required'}), 400

    field = data.get('field') or ('commission' if emp.pay_type == 'commission' else 'daily')

    if field == 'commission':
        if emp.category != COMMISSION_CATEGORY:
            return jsonify({'error': 'Commission only applies to Sales staff'}), 400
        try:
            emp.commission_rate = _parse_rate(data.get('rate'))
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
    elif field == 'daily':
        if emp.pay_type == 'commission':
            return jsonify({'error': 'Commission-based staff have no daily rate'}), 400
        try:
            rate = Decimal(str(data.get('rate')))
        except InvalidOperation:
            return jsonify({'error': 'Rate must be a number'}), 400
        if rate < 0:
            return jsonify({'error': 'Rate cannot be negative'}), 400
        emp.daily_rate = rate
        # Payroll uses a per-month snapshot of the daily rate, so update the month being viewed
        year, month = data.get('year'), data.get('month')
        if year and month:
            rec = MonthlyPayroll.query.filter_by(employee_id=emp.id, year=year, month=month).first()
            if rec:
                rec.daily_rate_snapshot = rate
    else:
        return jsonify({'error': 'Unknown rate field'}), 400

    db.session.commit()
    return jsonify({'success': True}), 200


# ==========================================
# 2. ATTENDANCE TOGGLING & BIOMETRIC WEBHOOK
# ==========================================
def _resolve_biometric_employee(raw_id):
    """Match scanner ID against Employee.biometric_id first, then Employee.id."""
    if raw_id is None:
        return None
    token = str(raw_id).strip()
    if not token:
        return None
    emp = Employee.query.filter_by(biometric_id=token, active=True).first()
    if emp:
        return emp
    emp = db.session.get(Employee, token)
    return emp if (emp and emp.active) else None


def _parse_punch_datetime(raw_dt):
    """Parse Hikvision ISO timestamp into naive local datetime, defaulting to now."""
    if not raw_dt:
        return datetime.now()
    dt = datetime.fromisoformat(str(raw_dt).strip())
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _apply_punch_to_attendance(emp, punch_dt):
    """
    Set attendance code to 'P' and update sign_in_time (earliest scan of the day)
    and sign_out_time (latest scan of the day).
    """
    y, m, d = punch_dt.year, punch_dt.month, punch_dt.day
    att = Attendance.query.filter_by(employee_id=emp.id, year=y, month=m, day=d).first()

    if not att:
        att = Attendance(
            employee_id=emp.id,
            year=y,
            month=m,
            day=d,
            code='P',
            sign_in_time=punch_dt,
            sign_out_time=None,
        )
        db.session.add(att)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            att = Attendance.query.filter_by(employee_id=emp.id, year=y, month=m, day=d).first()

    if att:
        att.code = 'P'
        if att.sign_in_time is None:
            att.sign_in_time = punch_dt
        elif punch_dt < att.sign_in_time:
            if att.sign_out_time is None or att.sign_in_time > att.sign_out_time:
                att.sign_out_time = att.sign_in_time
            att.sign_in_time = punch_dt
        elif punch_dt > att.sign_in_time:
            if att.sign_out_time is None or punch_dt > att.sign_out_time:
                att.sign_out_time = punch_dt

    db.session.commit()
    return att


@api_bp.route('/biometric/punch', methods=['POST'])
def biometric_punch_webhook():
    """
    Receives Hikvision DS-K1T342MFX-E1 HTTP Listening events (multipart/form-data
    with 'event_log' or raw JSON) and records sign-in/sign-out + Present ('P').
    """
    raw_payload = (
        request.form.get('event_log')
        or request.form.get('Picture')
        or (request.data.decode('utf-8', errors='ignore') if request.data else '')
    ).strip()

    if not raw_payload:
        return jsonify({'status': 'ignored', 'reason': 'empty_payload'}), 200

    try:
        data = json.loads(raw_payload)
    except json.JSONDecodeError:
        return jsonify({'status': 'error', 'reason': 'invalid_json'}), 400

    event_type = str(data.get('eventType') or '').lower()
    if event_type in ('heartbeatevent', 'heartbeat'):
        return jsonify({'status': 'ignored', 'reason': 'heartbeat'}), 200

    access_event = data.get('AccessControllerEvent') or {}
    emp_code = access_event.get('employeeNoString') or data.get('employeeNoString')
    if not emp_code:
        return jsonify({'status': 'ignored', 'reason': 'no_employee_id'}), 200

    emp = _resolve_biometric_employee(emp_code)
    if not emp:
        return jsonify({'status': 'ignored', 'reason': 'unknown_or_inactive_employee', 'id': emp_code}), 200

    try:
        punch_dt = _parse_punch_datetime(data.get('dateTime'))
    except ValueError:
        punch_dt = datetime.now()

    att = _apply_punch_to_attendance(emp, punch_dt)
    return jsonify({
        'status': 'ok',
        'employee_id': emp.id,
        'name': emp.name,
        'date': f'{punch_dt.year:04d}-{punch_dt.month:02d}-{punch_dt.day:02d}',
        'code': att.code,
        'sign_in': att.sign_in_time.strftime('%H:%M') if att.sign_in_time else None,
        'sign_out': att.sign_out_time.strftime('%H:%M') if att.sign_out_time else None,
    }), 200


@api_bp.route('/attendance/toggle', methods=['POST'])
def toggle_attendance():
    data = request.get_json() or {}
    emp_id = data.get('employee_id')
    year = data.get('year')
    month = data.get('month')
    day = data.get('day')

    if not all([emp_id, year, month, day]):
        return jsonify({'error': 'Missing required fields'}), 400

    emp = db.session.get(Employee, emp_id)
    if not emp or not emp.active:
        return jsonify({'error': 'Employee not found or inactive'}), 404

    att = Attendance.query.filter_by(
        employee_id=emp_id, year=year, month=month, day=day
    ).first()

    current_code = att.code if att else '-'

    # Cycle sequence: - -> P -> A -> O -> -
    # Sales has no Off days: - -> P -> A -> - (any old 'O' clears to '-')
    if emp.category == COMMISSION_CATEGORY:
        code_sequence = {'-': 'P', 'P': 'A', 'A': '-', 'O': '-'}
    else:
        code_sequence = {'-': 'P', 'P': 'A', 'A': 'O', 'O': '-'}
    next_code = code_sequence.get(current_code, 'P')

    # BUSINESS RULE: Maximum ONE paid Off ('O') day per month per employee
    if next_code == 'O':
        existing_offs = (
            Attendance.query.filter_by(
                employee_id=emp_id, year=year, month=month, code='O'
            )
            .filter(Attendance.day != day)
            .count()
        )

        if existing_offs >= 1:
            return jsonify({
                'error': 'Business Rule Violation: Each employee is entitled to only ONE paid Off (O) day per month.'
            }), 400

    if att:
        if next_code == '-':
            db.session.delete(att)
        else:
            att.code = next_code
    else:
        if next_code != '-':
            att = Attendance(
                employee_id=emp_id, year=year, month=month, day=day, code=next_code
            )
            db.session.add(att)

    db.session.commit()
    return jsonify({
        'success': True,
        'employee_id': emp_id,
        'day': day,
        'code': next_code,
    })


# ==========================================
# 3. MONTHLY PAYROLL CALCULATION HELPER
# ==========================================
def punch_map(attendance_recs):
    """{day: {'in': 'HH:MM', 'out': 'HH:MM' or None}} for the days a fingerprint scan was recorded."""
    result = {}
    for a in attendance_recs:
        if a.sign_in_time:
            result[a.day] = {
                'in': a.sign_in_time.strftime('%H:%M'),
                'out': a.sign_out_time.strftime('%H:%M') if a.sign_out_time else None,
            }
    return result


def get_commission_context(year, month):
    """{route_name: {day: amount}} of money Sales routes returned, used for commission."""
    returns_by_route = {}
    for rec in RouteDailyReturn.query.filter_by(year=year, month=month).all():
        returns_by_route.setdefault(rec.route, {})[rec.day] = Decimal(str(rec.amount))
    return returns_by_route


def daily_commission(returns_map, rate_percent, att_map):
    """Commission per day = rate% of that day's returns, only on days the person was Present (P)."""
    rate = Decimal(str(rate_percent))
    earned = {}
    for day, amount in returns_map.items():
        if att_map.get(day) == 'P':
            earned[day] = round(amount * rate / Decimal('100'), 2)
    return earned


def employee_commission(emp, attendance_recs, returns_by_route):
    """Month total commission on the employee's route/shop (commission staff and fixed-rate staff alike)."""
    if not emp.route or not (emp.commission_rate or 0):
        return Decimal('0.00')
    att_map = {a.day: a.code for a in attendance_recs}
    earned = daily_commission(returns_by_route.get(emp.route, {}), emp.commission_rate or 0, att_map)
    return sum(earned.values(), Decimal('0.00'))


def compute_payroll_math(emp, payroll_rec, attendance_recs, rates, commission=Decimal('0.00')):
    present_days = sum(1 for a in attendance_recs if a.code == 'P')
    # Sales has no Off days, so any old 'O' marks are ignored there
    off_days = 0 if emp.category == COMMISSION_CATEGORY else sum(1 for a in attendance_recs if a.code == 'O')
    absent_days = sum(1 for a in attendance_recs if a.code == 'A')

    paid_days = present_days + off_days
    daily_rate = payroll_rec.daily_rate_snapshot if payroll_rec else emp.daily_rate

    # Basic Pay = Daily Rate x (Present Days + Paid Off Days); commission staff are paid by commission instead
    if emp.pay_type == 'commission':
        basic_pay = Decimal('0.00')
    else:
        basic_pay = Decimal(str(daily_rate)) * paid_days

    overtime = payroll_rec.overtime if payroll_rec else Decimal('0.00')
    house_allowance = payroll_rec.house_allowance if payroll_rec else Decimal('0.00')
    others = payroll_rec.others if payroll_rec else Decimal('0.00')

    gross_pay = basic_pay + commission + overtime + house_allowance + others

    # Statutory deductions come from the database (editable in Admin Panel)
    sha = round(gross_pay * rates['sha'], 2)
    nssf = round(gross_pay * rates['nssf'], 2)
    housing_fund = round(gross_pay * rates['housing_fund'], 2)
    service_charge = rates['service_charge']

    advance = payroll_rec.advance if payroll_rec else Decimal('0.00')
    uniform = payroll_rec.uniform if payroll_rec else Decimal('0.00')
    paye = payroll_rec.paye if payroll_rec else Decimal('0.00')

    total_deductions = round(
        sha + nssf + housing_fund + service_charge + advance + uniform + paye, 2
    )
    net_pay_due = round(gross_pay - total_deductions, 2)

    return {
        'present_days': present_days,
        'off_days': off_days,
        'absent_days': absent_days,
        'paid_days': paid_days,
        'daily_rate': float(daily_rate),
        'basic_pay': float(basic_pay),
        'commission': float(commission),
        'pay_type': emp.pay_type or 'daily',
        'overtime': float(overtime),
        'house_allowance': float(house_allowance),
        'others': float(others),
        'gross_pay': float(gross_pay),
        'sha': float(sha),
        'nssf': float(nssf),
        'housing_fund': float(housing_fund),
        'service_charge': float(service_charge),
        'advance': float(advance),
        'uniform': float(uniform),
        'paye': float(paye),
        'total_deductions': float(total_deductions),
        'net_pay_due': float(net_pay_due),
    }


# ==========================================
# 4. GET MONTHLY PAYROLL REGISTER ENDPOINT
# ==========================================
def load_month_data(employee_ids, year, month):
    """
    Everything the payroll maths needs for one month, in TWO queries (attendance, payroll records)
    instead of two queries per employee.
    Returns ({employee_id: [attendance rows]}, {employee_id: payroll record}).
    """
    attendance_by_emp, payroll_by_emp = {}, {}
    if not employee_ids:
        return attendance_by_emp, payroll_by_emp
    for a in Attendance.query.filter(
            Attendance.year == year, Attendance.month == month,
            Attendance.employee_id.in_(employee_ids)).all():
        attendance_by_emp.setdefault(a.employee_id, []).append(a)
    for p in MonthlyPayroll.query.filter(
            MonthlyPayroll.year == year, MonthlyPayroll.month == month,
            MonthlyPayroll.employee_id.in_(employee_ids)).all():
        payroll_by_emp[p.employee_id] = p
    return attendance_by_emp, payroll_by_emp


def new_payroll_record(emp, year, month):
    """A blank month record with every figure set explicitly, so it can be used before it is saved."""
    zero = Decimal('0.00')
    return MonthlyPayroll(
        employee_id=emp.id, year=year, month=month, daily_rate_snapshot=emp.daily_rate,
        overtime=zero, house_allowance=zero, others=zero, advance=zero, uniform=zero, paye=zero,
        received=False,
    )


def build_payroll_rows(employees, attendance_by_emp, payroll_by_emp, rates, commission_ctx):
    """The payroll register rows. Pure maths on data that is already loaded (no database access)."""
    rows = []
    for emp in employees:
        recs = attendance_by_emp.get(emp.id, [])
        payroll_rec = payroll_by_emp[emp.id]
        commission = (
            employee_commission(emp, recs, commission_ctx)
            if commission_ctx is not None else Decimal('0.00')
        )
        calc = compute_payroll_math(emp, payroll_rec, recs, rates, commission)
        rows.append({
            'employee_id': emp.id,
            'name': emp.name,
            'category': emp.category,
            'attendance': {a.day: a.code for a in recs},
            'punches': punch_map(recs),
            'calculations': calc,
            'received': bool(payroll_rec.received),
        })
    return rows


@api_bp.route('/payroll/<category>/<int:year>/<int:month>', methods=['GET'])
def get_monthly_payroll(category, year, month):
    rates = get_statutory_rates()
    employees = Employee.query.filter_by(category=category, active=True).all()
    attendance_by_emp, payroll_by_emp = load_month_data([e.id for e in employees], year, month)

    # First visit to a month: create every missing record and save them together (one commit, not one each)
    missing = [e for e in employees if e.id not in payroll_by_emp]
    for emp in missing:
        rec = new_payroll_record(emp, year, month)
        db.session.add(rec)
        payroll_by_emp[emp.id] = rec

    commission_ctx = get_commission_context(year, month) if category == COMMISSION_CATEGORY else None
    results = build_payroll_rows(employees, attendance_by_emp, payroll_by_emp, rates, commission_ctx)

    if missing:
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # another request created them first; the figures above are still right

    return jsonify({'category': category, 'year': year, 'month': month, 'payroll': results})


# ==========================================
# 5. UPDATE MANUAL PAYROLL INPUTS ENDPOINT
# ==========================================
@api_bp.route('/payroll/update', methods=['POST'])
def update_payroll_inputs():
    data = request.get_json() or {}
    emp_id = data.get('employee_id')
    year = data.get('year')
    month = data.get('month')

    if not all([emp_id, year, month]):
        return jsonify({'error': 'Missing employee_id, year, or month'}), 400

    emp = db.session.get(Employee, emp_id)
    if not emp:
        return jsonify({'error': 'Employee not found'}), 404

    payroll_rec = MonthlyPayroll.query.filter_by(
        employee_id=emp_id, year=year, month=month
    ).first()

    if not payroll_rec:
        payroll_rec = MonthlyPayroll(
            employee_id=emp_id, year=year, month=month, daily_rate_snapshot=emp.daily_rate
        )
        db.session.add(payroll_rec)

    editable_fields = ['overtime', 'house_allowance', 'others', 'advance', 'uniform', 'paye', 'received']
    try:
        for field in editable_fields:
            if field in data:
                if field == 'received':
                    payroll_rec.received = bool(data[field])
                    payroll_rec.received_date = datetime.utcnow() if data[field] else None
                else:
                    setattr(payroll_rec, field, Decimal(str(data[field])))
    except InvalidOperation:
        db.session.rollback()
        return jsonify({'error': 'Invalid number supplied'}), 400

    db.session.commit()

    attendance_recs = Attendance.query.filter_by(employee_id=emp_id, year=year, month=month).all()
    commission = Decimal('0.00')
    if emp.category == COMMISSION_CATEGORY:
        commission = employee_commission(emp, attendance_recs, get_commission_context(year, month))
    updated_calc = compute_payroll_math(emp, payroll_rec, attendance_recs, get_statutory_rates(), commission)

    return jsonify({
        'success': True,
        'employee_id': emp_id,
        'calculations': updated_calc,
        'received': payroll_rec.received,
    })


# ==========================================
# SALES: ROUTE RETURNS & COMMISSION SHEET
# ==========================================
def _parse_rate(value, default='0'):
    """Parse a commission percentage (0-100). Raises ValueError on bad input."""
    raw = default if value in (None, '') else value
    try:
        rate = Decimal(str(raw))
    except InvalidOperation:
        raise ValueError('Commission % must be a number')
    if not (Decimal('0') <= rate <= Decimal('100')):
        raise ValueError('Commission % must be between 0 and 100')
    return rate


def build_sales_sheet(staff, fixed_emps, attendance_by_emp, payroll_by_emp, returns_by_route, rates):
    """
    The Sales sheet. Pure maths on data that is already loaded (no database access), and every person
    is worked out exactly once (fixed-rate staff used to be calculated twice).
- commission staff earn their % of the route's returns on days marked P
- fixed-rate shop staff earn their daily rate on days marked P PLUS their commission % of the
        shop's returns on those days (set the % to 0 for no commission)
    Returns (routes, fixed_staff).
    """
    routes = {}
    for emp in list(staff) + list(fixed_emps):
        if emp.route:
            routes.setdefault(emp.route, []).append(emp)
    for route_name in returns_by_route:
        routes.setdefault(route_name, [])  # keep routes that have returns even if nobody is assigned now

    cache = {}

    def person_data(emp):
        if emp.id not in cache:
            recs = attendance_by_emp.get(emp.id, [])
            att_map = {a.day: a.code for a in recs}
            route_returns = returns_by_route.get(emp.route, {}) if emp.route else {}
            daily = daily_commission(route_returns, emp.commission_rate or 0, att_map)
            commission = sum(daily.values(), Decimal('0.00'))
            calc = compute_payroll_math(emp, payroll_by_emp.get(emp.id), recs, rates, commission)
            cache[emp.id] = (recs, att_map, daily, commission, calc)
        return cache[emp.id]

    result = []
    for route_name in sorted(routes, key=str.lower):
        route_returns = returns_by_route.get(route_name, {})
        people = []
        # Drivers first, then everyone else (sales people, fixed-rate staff), each alphabetical
        for emp in sorted(routes[route_name], key=lambda e: (e.sales_role != 'Driver', e.name.lower())):
            recs, att_map, daily, commission, calc = person_data(emp)
            fixed = emp.pay_type != 'commission'
            people.append({
                'employee_id': emp.id,
                'name': emp.name,
                'role': emp.sales_role or 'Fixed rate',
                'fixed': fixed,
                # commission staff: the commission %.  fixed-rate staff: the daily rate in KES
                'rate': calc['daily_rate'] if fixed else float(emp.commission_rate or 0),
                'commission_rate': float(emp.commission_rate or 0),
                'attendance': att_map,
                'punches': punch_map(recs),
                'daily': {day: float(v) for day, v in daily.items()},  # commission earned each day
                'total': float(commission),                            # month's commission
                'fixed_pay': calc['basic_pay'],                        # month's fixed pay (0 for commission staff)
                'deductions': calc['total_deductions'],
                'net_pay': calc['net_pay_due'],
            })
        result.append({
            'name': route_name,
            'returns': {day: float(a) for day, a in route_returns.items()},
            'total_returns': float(sum(route_returns.values(), Decimal('0.00'))),
            'people': people,
        })

    # Fixed-rate Sales staff (e.g. shop staff on KES 520/day), with their commission
    fixed_staff = []
    for emp in fixed_emps:  # already in name order from the query
        recs, att_map, daily, commission, calc = person_data(emp)
        fixed_staff.append({
            'employee_id': emp.id,
            'name': emp.name,
            'shop': emp.route,
            'daily_rate': calc['daily_rate'],
            'commission_rate': float(emp.commission_rate or 0),
            'paid_days': calc['paid_days'],
            'basic_pay': calc['basic_pay'],
            'commission': calc['commission'],
            'deductions': calc['total_deductions'],
            'net_pay': calc['net_pay_due'],
        })
    return result, fixed_staff


@sales_bp.route('/<int:year>/<int:month>', methods=['GET'])
def get_sales_sheet(year, month):
    """Every Sales route with its daily returns and each person's pay (6 queries in total, however many staff)."""
    if not 1 <= month <= 12:
        return jsonify({'error': 'Invalid month'}), 400

    returns_by_route = get_commission_context(year, month)
    rates = get_statutory_rates()
    staff = Employee.query.filter_by(category=COMMISSION_CATEGORY, active=True, pay_type='commission').all()
    fixed_emps = Employee.query.filter_by(category=COMMISSION_CATEGORY, active=True, pay_type='daily') \
                               .order_by(Employee.name.asc()).all()
    attendance_by_emp, payroll_by_emp = load_month_data([e.id for e in staff + fixed_emps], year, month)

    routes, fixed_staff = build_sales_sheet(
        staff, fixed_emps, attendance_by_emp, payroll_by_emp, returns_by_route, rates)
    return jsonify({'year': year, 'month': month, 'routes': routes, 'fixed_staff': fixed_staff}), 200


@sales_bp.route('/returns', methods=['POST'])
def save_route_return():
    """Set the money a route returned on one day (0 or empty clears it)."""
    data = request.get_json() or {}
    route_name = (data.get('route') or '').strip().upper()
    year = data.get('year')
    month = data.get('month')
    day = data.get('day')

    if not all([route_name, year, month, day]):
        return jsonify({'error': 'Missing route, year, month or day'}), 400

    if not Employee.query.filter_by(category=COMMISSION_CATEGORY, route=route_name).first():
        return jsonify({'error': f'Unknown route "{route_name}"'}), 404

    try:
        if not (1 <= int(month) <= 12) or not (1 <= int(day) <= calendar.monthrange(int(year), int(month))[1]):
            return jsonify({'error': 'Invalid date'}), 400
        amount = Decimal(str(data.get('amount') or 0))
    except (ValueError, InvalidOperation, calendar.IllegalMonthError):
        return jsonify({'error': 'Invalid date or amount'}), 400

    if amount < 0:
        return jsonify({'error': 'Amount cannot be negative'}), 400

    rec = RouteDailyReturn.query.filter_by(route=route_name, year=year, month=month, day=day).first()
    if amount == 0:
        if rec:
            db.session.delete(rec)
    elif rec:
        rec.amount = amount
    else:
        db.session.add(RouteDailyReturn(route=route_name, year=year, month=month, day=day, amount=amount))

    db.session.commit()
    return jsonify({'success': True}), 200


# ==========================================
# ADMIN: USER MANAGEMENT
# ==========================================
@admin_bp.route('/users', methods=['GET'])
def list_users():
    users = SystemUser.query.order_by(SystemUser.username.asc()).all()
    return jsonify([{
        'id': u.id, 'username': u.username, 'role': u.role, 'has_password': bool(u.password_hash)
    } for u in users]), 200


@admin_bp.route('/users', methods=['POST'])
def create_user():
    """Add a login. No more than MAX_SYSTEM_USERS accounts can exist."""
    data = request.get_json() or {}
    username = (data.get('username') or '').strip()
    role = data.get('role', 'Payroll Staff')
    password = data.get('password') or ''

    if SystemUser.query.count() >= MAX_SYSTEM_USERS:
        return jsonify({'error': f'Only {MAX_SYSTEM_USERS} user accounts are allowed. Delete one before adding another.'}), 400
    if not username:
        return jsonify({'error': 'Username is required'}), 400
    if role not in VALID_ROLES:
        return jsonify({'error': f'Role must be one of {VALID_ROLES}'}), 400
    if len(password) < MIN_PASSWORD_LENGTH:
        return jsonify({'error': f'Password must be at least {MIN_PASSWORD_LENGTH} characters'}), 400
    if SystemUser.query.filter(db.func.lower(SystemUser.username) == username.lower()).first():
        return jsonify({'error': f'Username "{username}" already exists'}), 400

    try:
        user = SystemUser(username=username, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return jsonify({'success': True, 'message': f'User {username} added successfully'}), 200
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': f'Username "{username}" already exists'}), 400


@admin_bp.route('/users/<int:user_id>', methods=['PUT'])
def update_user(user_id):
    """Change a user's role and/or set a new password for them."""
    user = db.session.get(SystemUser, user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = request.get_json() or {}
    role = data.get('role', user.role)
    password = data.get('password')

    if role not in VALID_ROLES:
        return jsonify({'error': f'Role must be one of {VALID_ROLES}'}), 400
    if password is not None and len(password) < MIN_PASSWORD_LENGTH:
        return jsonify({'error': f'Password must be at least {MIN_PASSWORD_LENGTH} characters'}), 400

    # Never leave the system without an Administrator
    if user.role == 'Administrator' and role != 'Administrator':
        if SystemUser.query.filter_by(role='Administrator').count() <= 1:
            return jsonify({'error': 'Cannot demote the only Administrator'}), 400

    user.role = role
    if password is not None:
        user.set_password(password)
    db.session.commit()
    return jsonify({'success': True, 'message': f'{user.username} updated'}), 200


@admin_bp.route('/users/<int:user_id>', methods=['DELETE'])
def delete_user(user_id):
    user = db.session.get(SystemUser, user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    if session.get('user_id') == user.id:
        return jsonify({'error': 'You cannot delete the account you are logged in with'}), 400

    if user.role == 'Administrator' and SystemUser.query.filter_by(role='Administrator').count() <= 1:
        return jsonify({'error': 'Cannot delete the only Administrator'}), 400

    name = user.username
    db.session.delete(user)
    db.session.commit()
    return jsonify({'success': True, 'message': f'User {name} deleted'}), 200


# ==========================================
# ADMIN: STATUTORY CONFIGURATION
# ==========================================
@admin_bp.route('/statutory', methods=['GET'])
def get_statutory():
    return jsonify({k: float(v) for k, v in get_statutory_rates().items()}), 200


@admin_bp.route('/statutory', methods=['POST'])
def update_statutory():
    data = request.get_json() or {}
    updates = {}

    for key, raw in data.items():
        if key not in DEFAULT_RATES:
            return jsonify({'error': f'Unknown setting "{key}"'}), 400
        try:
            val = Decimal(str(raw))
        except InvalidOperation:
            return jsonify({'error': f'"{key}" must be a number'}), 400

        if key == 'service_charge':
            if val < 0:
                return jsonify({'error': 'Service charge cannot be negative'}), 400
        elif not (Decimal('0') <= val <= Decimal('1')):
            return jsonify({'error': f'"{key}" must be a fraction between 0 and 1 (e.g. 0.0275 for 2.75%)'}), 400
        updates[key] = val

    if not updates:
        return jsonify({'error': 'No settings supplied'}), 400

    try:
        for key, val in updates.items():
            setting = StatutorySetting.query.filter_by(key=key).first()
            if setting:
                setting.value = val
            else:
                db.session.add(StatutorySetting(key=key, value=val))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

    return jsonify({'success': True, 'message': 'Statutory rates updated successfully'}), 200


# ==========================================
# ADMIN: DATABASE BACKUP
# ==========================================
def _sql_literal(value):
    """Render a Python value as a safely-escaped SQL literal."""
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, datetime):
        return "'" + value.isoformat(sep=' ') + "'"
    return "'" + str(value).replace("'", "''") + "'"


# Order matters: parents before children so the dump restores cleanly
BACKUP_MODELS = [Employee, Attendance, MonthlyPayroll, RouteDailyReturn, SystemUser, StatutorySetting]


@admin_bp.route('/backup', methods=['GET'])
def download_backup():
    try:
        lines = [
            "-- JOLLY BAKERY SYSTEM DATABASE BACKUP",
            f"-- Generated: {datetime.utcnow().isoformat(sep=' ', timespec='seconds')} UTC",
            "",
            "BEGIN;",
            "",
        ]

        for model in BACKUP_MODELS:
            table = model.__table__
            columns = [c.name for c in table.columns]
            col_list = ", ".join(columns)
            lines.append(f"-- {table.name.upper()}")
            for row in model.query.order_by(*table.primary_key.columns).all():
                values = ", ".join(_sql_literal(getattr(row, c)) for c in columns)
                lines.append(f"INSERT INTO {table.name} ({col_list}) VALUES ({values});")
            lines.append("")

        lines.append("COMMIT;")
        lines.append("")

        payload = io.BytesIO("\n".join(lines).encode('utf-8'))
        filename = f"jolly_bakery_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sql"
        return send_file(payload, mimetype='application/sql', as_attachment=True, download_name=filename)
    except Exception as e:
        return jsonify({'error': str(e)}), 500