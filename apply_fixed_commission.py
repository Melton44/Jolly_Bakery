#!/usr/bin/env python3
"""Fixed-rate Sales staff: they earn a Commission % ON TOP of their fixed daily rate.

* The commission tables (Route Returns & Daily Commission, Monthly Commission Summary) show COMMISSION ONLY.
* Their fixed rate, commission, deductions and net pay are together in the "Fixed-Rate Shop Staff" table at the bottom.

Run it from your project folder (the one that holds routes.py and script.js):

    python apply_fixed_commission.py

It saves routes.py.bak and script.js.bak first, and changes NOTHING if any expected piece of
your files cannot be found (it tells you which one). Safe to run again after an update: it only
applies the parts your files do not have yet.
"""
import re
import shutil
import sys

ROUTES = 'routes.py'
SCRIPT = 'script.js'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def patch(text, pattern, make_new, label, flags=0):
    """Replace exactly one match of `pattern`. make_new(match) -> replacement text."""
    new_text, count = re.subn(pattern, lambda m: make_new(m), text, flags=flags)
    if count != 1:
        raise SystemExit(f'\nCould not apply "{label}": found {count} matches, expected 1.\n'
                         f'Nothing was changed. Send me your current routes.py and script.js.')
    return new_text


def between(start, end):
    """Regex for: start ... end (shortest stretch), matching the text literally."""
    return re.escape(start) + r'.*?' + re.escape(end)


def function_block(header_regex):
    """A top-level JS function: from its first line to the first line that is just '}'."""
    return header_regex + r'.*?\n\}\n'


# =====================================================================
# routes.py
# =====================================================================
ROUTES_MARKER = 'fixed-rate Sales staff who have a Commission %'

RATE_ADD = """
    if data.get('field') == 'commission_rate':
        # Commission % for anyone in Sales (fixed-rate staff earn it on top of their daily rate)
        if emp.category != COMMISSION_CATEGORY:
            return jsonify({'error': 'Commission is only available in the Sales department'}), 400
        try:
            emp.commission_rate = _parse_rate(data.get('rate'))
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        db.session.commit()
        return jsonify({'success': True}), 200
"""

COMMISSION_FN = '''    """Month total commission: the person's Commission % of their route's returns on days marked Present.
    Applies to commission-paid staff, and to fixed-rate Sales staff who have a Commission % and a route/shop
    (they earn it on top of their daily rate)."""
    if emp.category != COMMISSION_CATEGORY or not emp.route or not (emp.commission_rate or 0) > 0:
        return Decimal('0.00')
'''

SAVE_ELSE = """    elif category == COMMISSION_CATEGORY:
        # Fixed-rate Sales staff keep their shop name (stored in the route column) and can also earn a
        # Commission % of that shop's returns on top of their daily rate.
        if 'route' not in data:
            existing = db.session.get(Employee, emp_id)
            route = existing.route if existing else None
        if sales_role and sales_role not in SALES_ROLES:
            return jsonify({'error': f'Role on route must be one of {list(SALES_ROLES)}'}), 400
        if commission_rate > 0 and not route:
            return jsonify({'error': 'Enter the shop / route this person earns commission on'}), 400
    else:
        route, sales_role, commission_rate = None, None, Decimal('0')
"""

FIXED_PEOPLE = """            else:
                # Fixed daily rate, plus (optionally) a Commission % of the route's returns on days present
                commission_daily = daily_commission(route_returns, emp.commission_rate or 0, att_map)
                commission_total = sum(commission_daily.values(), Decimal('0.00'))
                calc = compute_payroll_math(emp, payroll_rec, recs, rates, commission_total)
                rate = calc['daily_rate']
                people.append({
                    'employee_id': emp.id,
                    'name': emp.name,
                    'role': emp.sales_role or 'Fixed rate',
                    'fixed': True,
                    'rate': rate,  # KES per day
                    'commission_rate': float(emp.commission_rate or 0),
                    'attendance': att_map,
                    # each Present day: the fixed daily rate plus that day's commission
                    'daily': {day: round(rate + float(commission_daily.get(day, 0)), 2)
                              for day, code in att_map.items() if code == 'P'},
                    'fixed_pay': calc['basic_pay'],
                    'commission': float(commission_total),
                    'total': round(calc['basic_pay'] + float(commission_total), 2),  # fixed pay + commission
                    'deductions': calc['total_deductions'],
                    'net_pay': calc['net_pay_due'],
                })
"""

FIXED_STAFF = """    fixed_staff = []
    for emp in fixed_emps:
        recs = Attendance.query.filter_by(employee_id=emp.id, year=year, month=month).all()
        att_map = {a.day: a.code for a in recs}
        payroll_rec = MonthlyPayroll.query.filter_by(employee_id=emp.id, year=year, month=month).first()
        commission = Decimal('0.00')
        if emp.route:
            commission = sum(
                daily_commission(returns_by_route.get(emp.route, {}), emp.commission_rate or 0, att_map).values(),
                Decimal('0.00'))
        calc = compute_payroll_math(emp, payroll_rec, recs, rates, commission)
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
"""


def stage1_routes(text):
    text = patch(
        text,
        re.escape("    if data.get('rate') in (None, ''):\n        return jsonify({'error': 'Rate is required'}), 400\n"),
        lambda m: m.group(0) + RATE_ADD,
        'routes.py: commission % in /employees/rate')

    text = patch(
        text,
        re.escape('    """Month total commission for a commission-paid employee on their route."""\n'
                  "    if emp.pay_type != 'commission' or not emp.route:\n"
                  "        return Decimal('0.00')\n"),
        lambda m: COMMISSION_FN,
        'routes.py: employee_commission')

    text = patch(
        text,
        re.escape("    else:\n"
                  "        sales_role, commission_rate = None, Decimal('0')\n"
                  "        if category == COMMISSION_CATEGORY:\n"
                  "            # Fixed-rate Sales staff keep their shop name (stored in the route column)\n"
                  "            existing = db.session.get(Employee, emp_id)\n"
                  "            route = existing.route if existing else None\n"
                  "        else:\n"
                  "            route = None\n"),
        lambda m: SAVE_ELSE,
        'routes.py: save_employee (fixed-rate Sales staff)')

    text = patch(
        text,
        between("            else:\n"
                "                calc = compute_payroll_math(emp, payroll_rec, recs, rates)\n"
                "                rate = calc['daily_rate']\n",
                "                })\n"),
        lambda m: FIXED_PEOPLE,
        'routes.py: fixed staff on the route sheet',
        flags=re.S)

    text = patch(
        text,
        between("    fixed_staff = []\n    for emp in fixed_emps:\n", "        })\n"),
        lambda m: FIXED_STAFF,
        'routes.py: Fixed-Rate Shop Staff list',
        flags=re.S)

    compile(text, ROUTES, 'exec')  # make sure the result is valid Python
    return text


# =====================================================================
# script.js
# =====================================================================
SCRIPT_MARKER = "Sales staff (fixed-rate OR commission) can have"

TOGGLE_FN = """function toggleSalesFields() {
  const category = document.getElementById('empCategory');
  const payType = document.getElementById('empPayType');
  const salesFields = document.getElementById('salesFields');
  const rate = document.getElementById('empRate');
  const role = document.getElementById('empSalesRole');
  if (!category || !salesFields) return;

  const isSales = category.value === 'Sales';
  salesFields.style.display = isSales ? 'block' : 'none';
  if (!isSales && payType) payType.value = 'daily';

  const isCommission = isSales && payType && payType.value === 'commission';

  // Sales staff (fixed-rate OR commission) can have a Commission %, a Route / shop and a Role
  const commEl = document.getElementById('empCommission');
  if (commEl && commEl.closest('.form-group')) commEl.closest('.form-group').style.display = isSales ? '' : 'none';
  const routeEl = document.getElementById('empRoute');
  if (routeEl && routeEl.closest('.form-row')) routeEl.closest('.form-row').style.display = isSales ? '' : 'none';

  // Fixed-rate staff may have no role, so add a "None" choice for them; commission staff must pick one
  if (role) {
    let none = [...role.options].find(o => o.value === '');
    if (!none) {
      none = document.createElement('option');
      none.value = '';
      none.textContent = '-- None (fixed-rate staff) --';
      role.insertBefore(none, role.firstChild);
    }
    none.disabled = !!isCommission;
    if (isCommission && role.value === '') role.value = 'Driver';
  }

  // Commission-only staff have no daily rate
  if (rate) {
    rate.readOnly = isCommission;
    if (isCommission) rate.value = 0;
  }

  // Route suggestions from routes already in use (avoids typos like KISII vs KISI)
  const list = document.getElementById('routeOptions');
  if (list) {
    const routes = [...new Set(state.employees.map(e => e.route).filter(Boolean))].sort();
    list.innerHTML = routes.map(r => `<option value="${escapeHtml(r)}"></option>`).join('');
  }
}
"""

SAVE_PAYLOAD = """  const payType = document.getElementById('empPayType').value;
  const isSales = category === 'Sales';
  const isCommission = isSales && payType === 'commission';

  const payload = {
    id: code,
    year: state.currentYear,
    month: state.currentMonth,
    name,
    category,
    daily_rate: isCommission ? 0 : dailyRate,
    active,
    pay_type: isCommission ? 'commission' : 'daily',
    // Sales staff (fixed-rate too) can have a route / shop, a role and a commission %
    route: isSales ? document.getElementById('empRoute').value.trim() : null,
    sales_role: isSales ? (document.getElementById('empSalesRole').value || null) : null,
    commission_rate: isSales ? (parseFloat(document.getElementById('empCommission').value) || 0) : 0
  };
"""

FIXED_STAFF_FN = """function fixedStaffHTML() {
  const staff = state.fixedStaff || [];
  if (staff.length === 0) return '';
  const rows = staff.map(s => `<tr>
    <td style="text-align:left; font-weight:600;">${escapeHtml(s.shop || '-')}</td>
    <td style="text-align:left;">${escapeHtml(s.name)}</td>
    <td><input type="number" class="table-input" style="width:70px;" min="0" step="1" value="${s.daily_rate}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value)"></td>
    <td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(s.commission_rate || 0)}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value, 'commission_rate')"> %</td>
    <td>${s.paid_days}</td>
    <td>${formatKES(s.basic_pay)}</td>
    <td style="color:#15803d;">${formatKES(s.commission)}</td>
    <td style="color:#b91c1c;">${formatKES(s.deductions)}</td>
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(s.net_pay)}</td>
  </tr>`).join('');
  return `
    <h3 style="margin:24px 0 8px;">Fixed-Rate Shop Staff</h3>
    <p style="font-size:13px; color:#64748b; margin:0 0 12px;">Paid a fixed daily rate (KES) for each day marked P, plus their Commission % of the shop's returns on those days. Mark attendance in the main table above.</p>
    <div class="table-responsive">
      <table class="payroll-table">
        <thead><tr><th>Shop</th><th>Name</th><th>Daily Rate (KES)</th><th>Commission %</th><th>Days Paid</th><th>Basic Pay</th><th>Commission</th><th>Deductions</th><th>Net Pay</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}
"""

SALES_PERSON_FN = """function salesPersonRow(person, numDays) {
  let cells = '';
  for (let d = 1; d <= numDays; d++) {
    const code = person.attendance[d] || '-';
    const earned = person.daily[d];
    cells += `<td style="text-align:center;">
      <div class="att-cell code-${code}" onclick="toggleAttendance('${escapeHtml(person.employee_id)}', ${d})">${code}</div>
      <div style="font-size:11px; font-weight:600; color:#15803d; min-height:14px; margin-top:2px;">${earned ? fmtMoney(earned) : ''}</div>
    </td>`;
  }

  // Commission staff: a % box. Fixed-rate staff: a KES-per-day box, plus a % box for their commission.
  const id = escapeHtml(person.employee_id);
  const rateCell = person.fixed
    ? `<td style="white-space:nowrap;">KES <input type="number" class="table-input" style="width:64px;" min="0" step="1" value="${parseFloat(person.rate)}" onchange="saveEmployeeRate('${id}', this.value)"> <small>/day</small><br>+ <input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(person.commission_rate || 0)}" onchange="saveEmployeeRate('${id}', this.value, 'commission_rate')"> %</td>`
    : `<td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(person.rate)}" onchange="saveEmployeeRate('${id}', this.value)"> %</td>`;

  return `<tr>
    <td style="font-weight:600;">${escapeHtml(person.role || '-')}</td>
    <td style="text-align:left;">${escapeHtml(person.name)}</td>
    ${rateCell}
    ${cells}
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(person.total)}</td>
  </tr>`;
}
"""

RATE_CELL_FN = """function rateCellHTML(item, calc, isSales) {
  const id = escapeHtml(item.employee_id);
  const emp = state.employees.find(e => e.id === item.employee_id);
  if (calc.pay_type === 'commission') {
    return `<td style="background:#f1f5f9;"><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(emp ? emp.commission_rate : 0)}" onchange="saveEmployeeRate('${id}', this.value)"> %</td>`;
  }
  // Fixed-rate staff. In Sales they can also have a Commission % on top of the daily rate.
  const commission = isSales
    ? `<br>+ <input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(emp ? emp.commission_rate : 0) || 0}" onchange="saveEmployeeRate('${id}', this.value, 'commission_rate')"> %`
    : '';
  return `<td style="background:#f1f5f9;">KES <input type="number" class="table-input" style="width:70px;" min="0" step="1" value="${calc.daily_rate}" onchange="saveEmployeeRate('${id}', this.value)"> <small>/ ${calc.paid_days}d</small>${commission}</td>`;
}
"""

SAVE_RATE_FN = """async function saveEmployeeRate(empId, val, field) {
  const emp = state.employees.find(e => e.id === empId);
  const num = parseFloat(val);
  // A percentage: commission staff's rate, or the commission % box of a fixed-rate Sales employee
  const isPercent = field === 'commission_rate' || (emp && emp.pay_type === 'commission');

  if (Number.isNaN(num) || num < 0 || (isPercent && num > 100)) {
    alert(isPercent ? 'Enter a commission between 0 and 100.' : 'Enter a valid daily rate.');
    renderPayrollTable(); // put the old value back
    return;
  }

  const body = { employee_id: empId, year: state.currentYear, month: state.currentMonth, rate: num };
  if (field) body.field = field;

  const res = await apiFetch('/employees/rate', {
    method: 'POST',
    body: JSON.stringify(body)
  });
  if (res && res.success) await loadAppData(); // refreshes the register, both tables and totals
}
"""

SUMMARY_LINES = """        <td>${p.fixed ? `KES ${parseFloat(p.rate)}/day${p.commission_rate > 0 ? ` + ${parseFloat(p.commission_rate)}%` : ''}` : `${parseFloat(p.rate)}%`}</td>
        <td style="font-weight:700; color:#15803d;">${formatKES(p.total)}${p.fixed ? `<div style="font-size:10px; font-weight:500; color:#64748b;">fixed ${formatKES(p.fixed_pay)}${p.commission > 0 ? ` + commission ${formatKES(p.commission)}` : ''}</div>` : ''}</td>
"""


def stage1_script(text):
    text = patch(text, function_block(r'function toggleSalesFields\(\) \{'),
                 lambda m: TOGGLE_FN, 'script.js: employee form (Sales fields)', flags=re.S)

    text = patch(
        text,
        re.escape("  const payType = document.getElementById('empPayType').value;\n"
                  "  const isCommission = category === 'Sales' && payType === 'commission';\n")
        + r'.*?\n  \};\n',
        lambda m: SAVE_PAYLOAD, 'script.js: saving an employee', flags=re.S)

    text = patch(
        text,
        re.escape("  document.getElementById('empSalesRole').value = emp.sales_role || 'Driver';"),
        lambda m: "  document.getElementById('empSalesRole').value = emp.sales_role || (emp.pay_type === 'commission' ? 'Driver' : '');",
        'script.js: editing an employee (role)')

    text = patch(
        text,
        re.escape("          ? `<br><small style=\"color:#64748b;\">${escapeHtml(emp.route)} &middot; Fixed rate</small>` : '');"),
        lambda m: "          ? `<br><small style=\"color:#64748b;\">${escapeHtml(emp.route)} &middot; Fixed rate"
                  "${emp.commission_rate > 0 ? ' + ' + parseFloat(emp.commission_rate) + '% commission' : ''}</small>` : '');",
        'script.js: Employee Register rate cell')

    text = patch(text, function_block(r'function fixedStaffHTML\(\) \{'),
                 lambda m: FIXED_STAFF_FN, 'script.js: Fixed-Rate Shop Staff table', flags=re.S)

    text = patch(text, function_block(r'function salesPersonRow\(person, numDays\) \{'),
                 lambda m: SALES_PERSON_FN, 'script.js: route sheet person row', flags=re.S)

    text = patch(text, function_block(r'function rateCellHTML\(item, calc, isSales\) \{'),
                 lambda m: RATE_CELL_FN, 'script.js: rate cell in the payroll table', flags=re.S)

    text = patch(text, function_block(r'async function saveEmployeeRate\(empId, val\) \{'),
                 lambda m: SAVE_RATE_FN, 'script.js: saving a rate', flags=re.S)

    text = patch(
        text,
        re.escape("        <td>${p.fixed ? `KES ${parseFloat(p.rate)}/day` : `${parseFloat(p.rate)}%`}</td>\n"
                  '        <td style="font-weight:700; color:#15803d;">${formatKES(p.total)}${p.fixed ?')
        + r'[^\n]*\n',
        lambda m: SUMMARY_LINES, 'script.js: Monthly Commission Summary row', flags=re.S)

    text = patch(text, re.escape('whatever the shop returned.'),
                 lambda m: "plus their Commission % of the shop's returns on those days (if one is set).",
                 'script.js: explanation text')
    text = patch(text, re.escape('Total paid to fixed-rate shop staff'),
                 lambda m: 'Total paid to fixed-rate shop staff (daily rate + commission)',
                 'script.js: summary total label')
    return text


# =====================================================================
# Stage 2: the commission tables show COMMISSION ONLY (fixed pay is in the table at the bottom)
# =====================================================================
ROUTES_MARKER2 = 'The commission tables show COMMISSION ONLY'
SCRIPT_MARKER2 = 'Fixed-rate shop staff are listed here with their commission only'

OLD_FIXED_DAILY = """                    # each Present day: the fixed daily rate plus that day's commission
                    'daily': {day: round(rate + float(commission_daily.get(day, 0)), 2)
                              for day, code in att_map.items() if code == 'P'},
                    'fixed_pay': calc['basic_pay'],
                    'commission': float(commission_total),
                    'total': round(calc['basic_pay'] + float(commission_total), 2),  # fixed pay + commission
"""

NEW_FIXED_DAILY = """                    # The commission tables show COMMISSION ONLY. Fixed pay, deductions and net pay are in the
                    # Fixed-Rate Shop Staff table at the bottom.
                    'daily': {day: float(v) for day, v in commission_daily.items()},
                    'fixed_pay': calc['basic_pay'],
                    'commission': float(commission_total),
                    'total': float(commission_total),  # commission only
"""

SALES_PERSON_FN2 = """function salesPersonRow(person, numDays) {
  let cells = '';
  for (let d = 1; d <= numDays; d++) {
    const code = person.attendance[d] || '-';
    const earned = person.daily[d];
    cells += `<td style="text-align:center;">
      <div class="att-cell code-${code}" onclick="toggleAttendance('${escapeHtml(person.employee_id)}', ${d})">${code}</div>
      <div style="font-size:11px; font-weight:600; color:#15803d; min-height:14px; margin-top:2px;">${earned ? fmtMoney(earned) : ''}</div>
    </td>`;
  }

  // This table shows COMMISSION only. Fixed-rate staff are listed with their commission %; their fixed rate,
  // deductions and net pay are in the Fixed-Rate Shop Staff table at the bottom.
  const id = escapeHtml(person.employee_id);
  const pct = person.fixed ? parseFloat(person.commission_rate || 0) : parseFloat(person.rate);
  const field = person.fixed ? ", 'commission_rate'" : '';
  const rateCell = `<td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${pct}" onchange="saveEmployeeRate('${id}', this.value${field})"> %</td>`;

  return `<tr>
    <td style="font-weight:600;">${escapeHtml(person.role || '-')}</td>
    <td style="text-align:left;">${escapeHtml(person.name)}</td>
    ${rateCell}
    ${cells}
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(person.total)}</td>
  </tr>`;
}
"""

SUMMARY_LINES2 = """        <td>${p.fixed ? parseFloat(p.commission_rate || 0) : parseFloat(p.rate)}%</td>
        <td style="font-weight:700; color:#15803d;">${formatKES(p.total)}</td>
        <td style="color:#b91c1c;">${p.fixed ? '-' : formatKES(p.deductions)}</td>
        <td style="font-weight:700; color:#15803d; background:#dcfce7;">${p.fixed ? '-' : formatKES(p.net_pay)}</td>
"""

FIXED_STAFF_FN2 = """function fixedStaffHTML() {
  const staff = state.fixedStaff || [];
  if (staff.length === 0) return '';
  const sum = key => staff.reduce((t, s) => t + (Number(s[key]) || 0), 0);
  const rows = staff.map(s => `<tr>
    <td style="text-align:left; font-weight:600;">${escapeHtml(s.shop || '-')}</td>
    <td style="text-align:left;">${escapeHtml(s.name)}</td>
    <td><input type="number" class="table-input" style="width:70px;" min="0" step="1" value="${s.daily_rate}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value)"></td>
    <td>${s.paid_days}</td>
    <td>${formatKES(s.basic_pay)}</td>
    <td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(s.commission_rate || 0)}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value, 'commission_rate')"> %</td>
    <td style="color:#15803d;">${formatKES(s.commission)}</td>
    <td style="color:#b91c1c;">${formatKES(s.deductions)}</td>
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(s.net_pay)}</td>
  </tr>`).join('');
  return `
    <h3 style="margin:24px 0 8px;">Fixed-Rate Shop Staff</h3>
    <p style="font-size:13px; color:#64748b; margin:0 0 12px;">Paid a fixed daily rate (KES) for each day marked P, plus their Commission % of the shop's returns on those days. The commission tables above show that commission only. Mark attendance in the main table above.</p>
    <div class="table-responsive">
      <table class="payroll-table">
        <thead><tr><th>Shop</th><th>Name</th><th>Fixed Rate (KES/day)</th><th>Days Paid</th><th>Fixed Pay</th><th>Commission %</th><th>Commission</th><th>Deductions</th><th>Net Pay</th></tr></thead>
        <tbody>
          ${rows}
          <tr style="font-weight:700; background:#f1f5f9;">
            <td colspan="4" style="text-align:right;">TOTAL</td>
            <td>${formatKES(sum('basic_pay'))}</td>
            <td></td>
            <td style="color:#15803d;">${formatKES(sum('commission'))}</td>
            <td style="color:#b91c1c;">${formatKES(sum('deductions'))}</td>
            <td style="color:#15803d;">${formatKES(sum('net_pay'))}</td>
          </tr>
        </tbody>
      </table>
    </div>`;
}
"""


def stage2_routes(text):
    text = patch(text, re.escape(OLD_FIXED_DAILY), lambda m: NEW_FIXED_DAILY,
                 'routes.py: commission-only figures for fixed-rate staff')
    compile(text, ROUTES, 'exec')
    return text


def stage2_script(text):
    text = patch(text, function_block(r'function salesPersonRow\(person, numDays\) \{'),
                 lambda m: SALES_PERSON_FN2, 'script.js: route sheet person row (commission only)', flags=re.S)

    text = patch(
        text,
        re.escape(SUMMARY_LINES
                  + '        <td style="color:#b91c1c;">${formatKES(p.deductions)}</td>\n'
                  + '        <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(p.net_pay)}</td>\n'),
        lambda m: SUMMARY_LINES2, 'script.js: Monthly Commission Summary rows (commission only)')

    text = patch(text, re.escape('Total paid to fixed-rate shop staff (daily rate + commission)'),
                 lambda m: 'Commission earned by fixed-rate shop staff (their fixed pay is in the table below)',
                 'script.js: summary total label')

    text = patch(
        text,
        r"Fixed-rate shop staff \(shown with a KES rate\) are paid their daily rate for every day marked <strong>P</strong>,\n"
        r"\s*plus their Commission % of the shop's returns on those days \(if one is set\)\.",
        lambda m: 'Fixed-rate shop staff are listed here with their commission only; their fixed rate, deductions and '
                  'net pay are in the Fixed-Rate Shop Staff table at the bottom.',
        'script.js: explanation text')

    text = patch(text, function_block(r'function fixedStaffHTML\(\) \{'),
                 lambda m: FIXED_STAFF_FN2, 'script.js: Fixed-Rate Shop Staff table', flags=re.S)
    return text


def patch_routes(text):
    """Returns the new text, or None if routes.py already has everything."""
    original = text
    if ROUTES_MARKER not in text:
        text = stage1_routes(text)
    if ROUTES_MARKER2 not in text:
        text = stage2_routes(text)
    return None if text == original else text


def patch_script(text):
    original = text
    if SCRIPT_MARKER not in text:
        text = stage1_script(text)
    if SCRIPT_MARKER2 not in text:
        text = stage2_script(text)
    return None if text == original else text


def main():
    try:
        routes_text, script_text = read(ROUTES), read(SCRIPT)
    except FileNotFoundError as e:
        sys.exit(f'Cannot find {e.filename}. Run this from the folder that contains routes.py and script.js.')

    new_routes = patch_routes(routes_text)
    new_script = patch_script(script_text)

    if new_routes is None and new_script is None:
        sys.exit('Already applied: both files already contain this change.')

    if new_routes is not None:
        shutil.copy2(ROUTES, ROUTES + '.bak')
        write(ROUTES, new_routes)
        print(f'Updated {ROUTES} (backup: {ROUTES}.bak)')
    if new_script is not None:
        shutil.copy2(SCRIPT, SCRIPT + '.bak')
        write(SCRIPT, new_script)
        print(f'Updated {SCRIPT} (backup: {SCRIPT}.bak)')

    print('\nDone. Restart Flask, then hard-refresh the browser (Ctrl+F5).')
    print('Fixed-rate staff: Employee Register > Edit > set their Commission % (their Route / shop must be filled in).')
    print('Sales page: the commission tables show commission only; fixed rate, commission, deductions and net pay are in the')
    print('"Fixed-Rate Shop Staff" table at the bottom.')


if __name__ == '__main__':
    main()