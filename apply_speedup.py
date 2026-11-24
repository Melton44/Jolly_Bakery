#!/usr/bin/env python3
"""Speeds up the website (especially the Sales page) and adds timing so slow spots are easy to find.

Run it from your project folder (where app.py, routes.py and script.js are):

    python apply_speedup.py

Run apply_fixed_commission.py first if you have not already.
Makes .bak backups first, and changes NOTHING if any expected piece cannot be found.

What it changes
  routes.py  - the Sales sheet and the monthly payroll list load everything in a few queries
               (instead of a few queries PER PERSON, and the fixed-rate staff are no longer worked out twice).
  script.js  - the payroll and Sales data are requested at the same time; editing a rate no longer
               reloads the whole app; search boxes wait until you pause typing before redrawing.
  app.py     - prints "SLOW ..." lines in the Flask window showing how long a request took and how many
               database queries it ran, and sends a Server-Timing header (browser DevTools > Network > Timing).
"""
import re
import shutil
import sys

ROUTES, SCRIPT, APP = 'routes.py', 'script.js', 'app.py'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def patch(text, pattern, make_new, label, flags=0):
    new_text, count = re.subn(pattern, lambda m: make_new(m), text, flags=flags)
    if count != 1:
        raise SystemExit(f'\nCould not apply "{label}": found {count} matches, expected 1.\n'
                         f'Nothing was changed. Send me your current routes.py, script.js and app.py.')
    return new_text


def between(start, end):
    return re.escape(start) + r'.*?' + re.escape(end)


def function_block(header_regex):
    return header_regex + r'.*?\n\}\n'


# =====================================================================
# routes.py
# =====================================================================
ROUTES_DONE = 'Loads everything in a handful of queries'

MONTHLY_PAYROLL = '''@api_bp.route('/payroll/<category>/<int:year>/<int:month>', methods=['GET'])
def get_monthly_payroll(category, year, month):
    rates = get_statutory_rates()
    commission_ctx = get_commission_context(year, month) if category == COMMISSION_CATEGORY else None

    def load():
        # Three queries for everybody, instead of two or more per employee
        emps = Employee.query.filter_by(category=category, active=True).all()
        ids = [e.id for e in emps]
        payroll, attendance = {}, {}
        if ids:
            for rec in MonthlyPayroll.query.filter(
                    MonthlyPayroll.employee_id.in_(ids), MonthlyPayroll.year == year, MonthlyPayroll.month == month).all():
                payroll[rec.employee_id] = rec
            for att in Attendance.query.filter(
                    Attendance.employee_id.in_(ids), Attendance.year == year, Attendance.month == month).all():
                attendance.setdefault(att.employee_id, []).append(att)
        return emps, payroll, attendance

    employees, payroll_by_emp, attendance_by_emp = load()

    # First time this month is opened: create the missing monthly records in one go
    missing = [e for e in employees if e.id not in payroll_by_emp]
    if missing:
        for emp in missing:
            db.session.add(MonthlyPayroll(
                employee_id=emp.id, year=year, month=month, daily_rate_snapshot=emp.daily_rate))
        try:
            db.session.commit()
        except IntegrityError:  # another request created them at the same moment
            db.session.rollback()
        employees, payroll_by_emp, attendance_by_emp = load()  # fresh objects after the commit

    results = []
    for emp in employees:
        payroll_rec = payroll_by_emp.get(emp.id)
        attendance_recs = attendance_by_emp.get(emp.id, [])
        commission = (
            employee_commission(emp, attendance_recs, commission_ctx)
            if commission_ctx is not None else Decimal('0.00')
        )
        calc = compute_payroll_math(emp, payroll_rec, attendance_recs, rates, commission)

        results.append({
            'employee_id': emp.id,
            'name': emp.name,
            'category': emp.category,
            'attendance': {a.day: a.code for a in attendance_recs},
            'calculations': calc,
            'received': bool(payroll_rec.received) if payroll_rec else False,
        })

    return jsonify({'category': category, 'year': year, 'month': month, 'payroll': results})
'''

SALES_SHEET = '''@sales_bp.route('/<int:year>/<int:month>', methods=['GET'])
def get_sales_sheet(year, month):
    """
    Every Sales route with its daily returns and each person's daily/total COMMISSION, plus the fixed-rate
    shop staff (their fixed rate, commission, deductions and net pay).
    Loads everything in a handful of queries (not a few per person) so the page stays fast.
    """
    if not 1 <= month <= 12:
        return jsonify({'error': 'Invalid month'}), 400

    returns_by_route = get_commission_context(year, month)
    rates = get_statutory_rates()

    staff = Employee.query.filter_by(category=COMMISSION_CATEGORY, active=True).all()
    commission_staff = [e for e in staff if e.pay_type == 'commission']
    fixed_emps = sorted((e for e in staff if e.pay_type != 'commission'), key=lambda e: e.name.lower())

    # One query each for everybody's attendance and monthly payroll record
    ids = [e.id for e in staff]
    attendance_by_emp, payroll_by_emp = {}, {}
    if ids:
        for a in Attendance.query.filter(
                Attendance.employee_id.in_(ids), Attendance.year == year, Attendance.month == month).all():
            attendance_by_emp.setdefault(a.employee_id, []).append(a)
        for rec in MonthlyPayroll.query.filter(
                MonthlyPayroll.employee_id.in_(ids), MonthlyPayroll.year == year, MonthlyPayroll.month == month).all():
            payroll_by_emp[rec.employee_id] = rec

    def month_data(emp):
        recs = attendance_by_emp.get(emp.id, [])
        return recs, {a.day: a.code for a in recs}, payroll_by_emp.get(emp.id)

    # Fixed-rate staff: worked out once, used by the route sheet AND the Fixed-Rate Shop Staff table
    fixed = {}
    for emp in fixed_emps:
        recs, att_map, payroll_rec = month_data(emp)
        route_returns = returns_by_route.get(emp.route, {}) if emp.route else {}
        commission_daily = daily_commission(route_returns, emp.commission_rate or 0, att_map)
        commission_total = sum(commission_daily.values(), Decimal('0.00'))
        calc = compute_payroll_math(emp, payroll_rec, recs, rates, commission_total)
        fixed[emp.id] = (att_map, commission_daily, commission_total, calc)

    routes = {}
    for emp in commission_staff + fixed_emps:
        if emp.route:
            routes.setdefault(emp.route, []).append(emp)
    for route_name in returns_by_route:
        routes.setdefault(route_name, [])  # keep routes that have returns even if nobody is assigned now

    result = []
    for route_name in sorted(routes, key=str.lower):
        route_returns = returns_by_route.get(route_name, {})
        people = []
        # Drivers first, then everyone else (sales people, fixed-rate staff), each alphabetical
        for emp in sorted(routes[route_name], key=lambda e: (e.sales_role != 'Driver', e.name.lower())):
            if emp.pay_type == 'commission':
                recs, att_map, payroll_rec = month_data(emp)
                daily = daily_commission(route_returns, emp.commission_rate or 0, att_map)
                total = sum(daily.values(), Decimal('0.00'))
                calc = compute_payroll_math(emp, payroll_rec, recs, rates, total)
                people.append({
                    'employee_id': emp.id,
                    'name': emp.name,
                    'role': emp.sales_role,
                    'fixed': False,
                    'rate': float(emp.commission_rate or 0),
                    'attendance': att_map,
                    'daily': {day: float(v) for day, v in daily.items()},
                    'total': float(total),
                    'deductions': calc['total_deductions'],
                    'net_pay': calc['net_pay_due'],
                })
            else:
                att_map, commission_daily, commission_total, calc = fixed[emp.id]
                people.append({
                    'employee_id': emp.id,
                    'name': emp.name,
                    'role': emp.sales_role or 'Fixed rate',
                    'fixed': True,
                    'rate': calc['daily_rate'],  # KES per day
                    'commission_rate': float(emp.commission_rate or 0),
                    'attendance': att_map,
                    # The commission tables show COMMISSION ONLY. Fixed pay, deductions and net pay are in the
                    # Fixed-Rate Shop Staff table at the bottom.
                    'daily': {day: float(v) for day, v in commission_daily.items()},
                    'fixed_pay': calc['basic_pay'],
                    'commission': float(commission_total),
                    'total': float(commission_total),  # commission only
                    'deductions': calc['total_deductions'],
                    'net_pay': calc['net_pay_due'],
                })
        result.append({
            'name': route_name,
            'returns': {day: float(a) for day, a in route_returns.items()},
            'total_returns': float(sum(route_returns.values(), Decimal('0.00'))),
            'people': people,
        })

    # Fixed-rate Sales staff (e.g. shop staff on KES 520/day)
    fixed_staff = []
    for emp in fixed_emps:
        _att, _daily, _total, calc = fixed[emp.id]
        fixed_staff.append({
            'employee_id': emp.id,
            'name': emp.name,
            'shop': emp.route,
            'daily_rate': calc['daily_rate'],
            'paid_days': calc['paid_days'],
            'basic_pay': calc['basic_pay'],
            'commission_rate': float(emp.commission_rate or 0),
            'commission': calc['commission'],
            'deductions': calc['total_deductions'],
            'net_pay': calc['net_pay_due'],
        })

    return jsonify({'year': year, 'month': month, 'routes': result, 'fixed_staff': fixed_staff}), 200


'''


def patch_routes(text):
    if 'The commission tables show COMMISSION ONLY' not in text:
        raise SystemExit('routes.py does not have the fixed-rate / commission-only update yet.\n'
                         'Run apply_fixed_commission.py first, then run this again.')
    if ROUTES_DONE in text:
        return None

    text = patch(
        text,
        between("@api_bp.route('/payroll/<category>/<int:year>/<int:month>', methods=['GET'])\n"
                "def get_monthly_payroll(category, year, month):\n",
                "    return jsonify({'category': category, 'year': year, 'month': month, 'payroll': results})\n"),
        lambda m: MONTHLY_PAYROLL, 'routes.py: monthly payroll list', flags=re.S)

    text = patch(
        text,
        re.escape("@sales_bp.route('/<int:year>/<int:month>', methods=['GET'])\ndef get_sales_sheet(year, month):\n")
        + r".*?(?=@sales_bp\.route\('/returns')",
        lambda m: SALES_SHEET, 'routes.py: Sales sheet', flags=re.S)

    if 'IntegrityError' not in text.split('def get_monthly_payroll')[0]:
        raise SystemExit('routes.py is missing the IntegrityError import. Nothing was changed.')
    compile(text, ROUTES, 'exec')
    return text


# =====================================================================
# script.js
# =====================================================================
SCRIPT_DONE = 'Payroll and (for Sales) the route sheet are independent'

FETCH_FN = """async function fetchPayrollForCurrentSelection() {
  const period = `${state.currentYear}/${state.currentMonth}`;
  // Payroll and (for Sales) the route sheet are independent, so ask for both at the same time
  const [data, sheet] = await Promise.all([
    apiFetch(`/payroll/${encodeURIComponent(state.selectedCategory)}/${period}`),
    state.selectedCategory === 'Sales' ? apiFetch(`/sales/${period}`) : Promise.resolve(null)
  ]);

  if (data && data.payroll) {
    state.payrollData = data.payroll;
  }
  if (sheet && sheet.routes) {
    state.salesSheet = sheet.routes;
    state.fixedStaff = sheet.fixed_staff || [];
  }
}
"""

SALES_SEARCH_FN = """// Waits until typing pauses before redrawing, so each keystroke does not rebuild every table
function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

const renderSalesSectionSoon = debounce(() => renderSalesSection(), 200);

function onSalesSearch(kind, value) {
  if (kind === 'route') state.routeSearch = value;
  else state.summarySearch = value;
  renderSalesSectionSoon(); // the box is rebuilt on each render, so renderSalesSection puts the cursor back
}
"""

RATE_REFRESH = """  if (res && res.success) {
    // Keep the local copy in step instead of reloading every employee and every tab
    if (emp) {
      if (field === 'commission_rate' || emp.pay_type === 'commission') emp.commission_rate = num;
      else emp.daily_rate = num;
    }
    await fetchPayrollForCurrentSelection();
    renderEmployeeTab();
    renderPayrollTable();
    renderDashboard();
  }
"""


def patch_script(text):
    if 'Fixed-rate shop staff are listed here with their commission only' not in text:
        raise SystemExit('script.js does not have the fixed-rate / commission-only update yet.\n'
                         'Run apply_fixed_commission.py first, then run this again.')
    if SCRIPT_DONE in text:
        return None

    text = patch(text, function_block(r'async function fetchPayrollForCurrentSelection\(\) \{'),
                 lambda m: FETCH_FN, 'script.js: load payroll and Sales data together', flags=re.S)

    text = patch(text, function_block(r'function onSalesSearch\(kind, value\) \{'),
                 lambda m: SALES_SEARCH_FN, 'script.js: Sales search boxes', flags=re.S)

    text = patch(
        text,
        re.escape("  const wrap = buildSearchBar('attendanceSearch', 'Search employee name or ID...', false, value => {\n"
                  "    state.attendanceSearch = value;\n"
                  "    renderPayrollTable();\n"
                  "  });\n"),
        lambda m: ("  const renderSoon = debounce(() => renderPayrollTable(), 200);\n"
                   "  const wrap = buildSearchBar('attendanceSearch', 'Search employee name or ID...', false, value => {\n"
                   "    state.attendanceSearch = value;\n"
                   "    renderSoon();\n"
                   "  });\n"),
        'script.js: attendance search box')

    text = patch(
        text,
        re.escape("  if (res && res.success) await loadAppData(); // refreshes the register, both tables and totals\n"),
        lambda m: RATE_REFRESH, 'script.js: saving a rate')
    return text


# =====================================================================
# app.py
# =====================================================================
APP_DONE = '_log_slow'

APP_IMPORTS_OLD = ("import os\n\n"
                   "from flask import Flask, Response, abort, jsonify, redirect, send_from_directory\n"
                   "from sqlalchemy import text\n")
APP_IMPORTS_NEW = ("import os\nimport time\n\n"
                   "from flask import Flask, Response, abort, g, jsonify, redirect, request, send_from_directory\n"
                   "from sqlalchemy import event, text\n"
                   "from sqlalchemy.engine import Engine\n")

APP_TIMING = '''# --- Speed diagnostics: how long each API call took and how many database queries it ran ---
@event.listens_for(Engine, 'before_cursor_execute')
def _count_queries(conn, cursor, statement, parameters, context, executemany):
    try:
        g.query_count = getattr(g, 'query_count', 0) + 1
    except RuntimeError:  # not inside a request (start-up work)
        pass


@app.before_request
def _start_timer():
    g._started = time.perf_counter()


@app.after_request
def _log_slow(response):
    started = getattr(g, '_started', None)
    if started is not None and request.path.startswith('/api/'):
        ms = (time.perf_counter() - started) * 1000
        queries = getattr(g, 'query_count', 0)
        response.headers['Server-Timing'] = f'app;dur={ms:.0f}'  # shows in Chrome DevTools > Network > Timing
        if ms > 200 or queries > 20:
            print(f'SLOW  {request.method} {request.path}  {ms:.0f} ms  {queries} queries')
    return response


'''

APP_LOGIN_COMMENT = "# Login system: sessions, the /api/auth/* endpoints and the guard that protects everything else\n"


def patch_app(text):
    if APP_DONE in text:
        return None
    text = patch(text, re.escape(APP_IMPORTS_OLD), lambda m: APP_IMPORTS_NEW, 'app.py: imports')
    text = patch(text, re.escape(APP_LOGIN_COMMENT), lambda m: APP_TIMING + APP_LOGIN_COMMENT, 'app.py: timing')
    compile(text, APP, 'exec')
    return text


def main():
    try:
        texts = {p: read(p) for p in (ROUTES, SCRIPT, APP)}
    except FileNotFoundError as e:
        sys.exit(f'Cannot find {e.filename}. Run this from the folder that contains app.py, routes.py and script.js.')

    new = {ROUTES: patch_routes(texts[ROUTES]), SCRIPT: patch_script(texts[SCRIPT]), APP: patch_app(texts[APP])}
    if all(v is None for v in new.values()):
        sys.exit('Already applied: your files already contain this speed-up.')

    for path, content in new.items():
        if content is not None:
            shutil.copy2(path, path + '.bak')
            write(path, content)
            print(f'Updated {path} (backup: {path}.bak)')

    print('\nDone. Restart Flask, then hard-refresh the browser (Ctrl+F5).')
    print('Watch the Flask window: any API call over 200 ms (or 20 database queries) prints a "SLOW" line.')


if __name__ == '__main__':
    main()