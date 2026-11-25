// --- APP CONSTANTS & STATE ---
const DEPARTMENTS = ["Simba", "Chui", "Ndovu", "Nyati", "Tiger", "Cheetah", "Cakes", "Oven", "Sales", "Others"];
const USER_ROLES = ["Administrator", "Payroll Staff", "Management"];

let state = {
  currentMonth: 11, // November
  currentYear: 2026,
  selectedCategory: "Simba",
  employees: [],
  payrollData: [], // Loaded dynamically from PostgreSQL backend
  attendanceSearch: '',
  payslipSearch: '',
  currentPayslip: null,
  salesSheet: [], // Sales routes with daily returns & commission (only loaded for the Sales department)
  fixedStaff: [], // Fixed-rate Sales staff (e.g. shop staff on KES 520/day)
  routeSearch: '',     // search box above Route Returns & Daily Commission
  summarySearch: '',   // search box above Monthly Commission Summary
  rates: { sha: 0.0275, nssf: 0.06, housing_fund: 0.015, service_charge: 150 } // Overwritten from /api/admin/statutory
};

// --- API CLIENT HELPERS ---
const API_BASE = '/api';

async function apiFetch(endpoint, options = {}) {
  const t0 = performance.now();
  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      headers: { 'Content-Type': 'application/json', ...options.headers },
      ...options
    });
    logRequestTiming(endpoint, options, response, t0);
    if (response.status === 401) { window.location.href = '/login'; return null; } // not logged in / session ended
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Server error occurred');
    return data;
  } catch (error) {
    console.error('API Error:', error);
    alert(`Error: ${error.message}`);
    return null;
  }
}

// --- PERFORMANCE HELPERS ---
// Slow things are written to the browser console (F12 -> Console) so they can be measured, not guessed at.
function perfLog(label, t0) {
  const ms = performance.now() - t0;
  if (ms >= 50) console.info(`[perf] ${label}: ${Math.round(ms)}ms`);
}

function logRequestTiming(endpoint, options, response, t0) {
  const total = performance.now() - t0;
  if (total < 150) return;
  const server = response.headers.get('Server-Timing') || 'n/a';
  const queries = response.headers.get('X-DB-Queries') || '?';
  console.info(`[perf] ${options.method || 'GET'} ${endpoint}: ${Math.round(total)}ms in the browser | server ${server} | ${queries} queries`);
}

// Wait until typing pauses before doing the work (stops a full rebuild on every keystroke)
function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

// --- SMALL HELPERS ---
function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

function fmtPct(fraction) {
  return parseFloat((fraction * 100).toFixed(2));
}

// --- INITIALIZATION ---
document.addEventListener('DOMContentLoaded', async () => {
  bindAdminButtons();
  bindPayslipDownloadButton();
  document.addEventListener('click', onAttendanceClick);
  await loadSession();          // who is logged in (sends you to the login page if nobody)
  ensureDeviceIdField();        // "Scanner ID" box in the employee form
  addBiometricAdminCard();      // Admin Panel -> Fingerprint Scanner
  await loadAppData();
  toggleSalesFields();
  renderCategoryPills();
  await refreshScanFeed();      // today's fingerprint scans on the dashboard
  startBiometricPolling();      // keeps the page up to date as people scan
});

async function loadRates() {
  try {
    const res = await fetch(`${API_BASE}/admin/statutory`);
    if (res.status === 401) { window.location.href = '/login'; return; }
    if (res.ok) state.rates = { ...state.rates, ...(await res.json()) };
  } catch (err) {
    console.error('Could not load statutory rates:', err);
  }
}

let ratesLoaded = false;
let fetchToken = 0; // lets a newer request win if answers arrive out of order

// Fetch the employees, the statutory rates and the payroll AT THE SAME TIME (they used to run one after another)
async function loadAppData() {
  const t0 = performance.now();
  const [empData] = await Promise.all([
    apiFetch('/employees'),
    ratesLoaded ? null : loadRates(),   // the rates rarely change, so they are only fetched once
    fetchPayrollForCurrentSelection()
  ]);
  if (empData) {
    state.employees = empData;
    state.empIndex = new Map(empData.map(e => [e.id, e]));
  }
  ratesLoaded = true;
  renderActiveTab();
  perfLog('loadAppData (fetch + draw)', t0);
}

function getEmp(id) {
  return state.empIndex ? state.empIndex.get(id) : state.employees.find(e => e.id === id);
}

function activeTabName() {
  const el = document.querySelector('.tab-content.active');
  return el ? el.id.replace('tab-', '') : 'dashboard';
}

// Only redraw the tab you are looking at; the others are drawn when you open them (showTab does that)
function renderActiveTab() {
  const tab = activeTabName();
  if (tab === 'dashboard') renderDashboard();
  else if (tab === 'employees') renderEmployeeTab();
  else if (tab === 'payroll') renderPayrollTable();
  else if (tab === 'reports') renderReportsTab();
}

async function refreshCurrentView() {
  await fetchPayrollForCurrentSelection();
  renderActiveTab();
}

async function fetchPayrollForCurrentSelection() {
  const t0 = performance.now();
  const token = ++fetchToken;
  const isSales = state.selectedCategory === 'Sales';
  const base = `${state.currentYear}/${state.currentMonth}`;

  // For Sales the register and the route sheet are requested together
  const [data, sheet] = await Promise.all([
    apiFetch(`/payroll/${encodeURIComponent(state.selectedCategory)}/${base}`),
    isSales ? apiFetch(`/sales/${base}`) : null
  ]);
  if (token !== fetchToken) return; // a newer request has started; ignore this older answer

  if (data && data.payroll) state.payrollData = data.payroll;
  if (sheet && sheet.routes) {
    state.salesSheet = sheet.routes;
    state.fixedStaff = sheet.fixed_staff || [];
  }
  perfLog(`fetch ${state.selectedCategory} data`, t0);
}

function switchPeriod() {
  state.currentMonth = parseInt(document.getElementById('selectMonth').value);
  state.currentYear = parseInt(document.getElementById('selectYear').value);
  refreshCurrentView();
}

function showTab(tabName) {
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(el => el.classList.remove('active'));

  const tabEl = document.getElementById(`tab-${tabName}`);
  const navEl = document.getElementById(`nav-${tabName}`);

  if (tabEl) tabEl.classList.add('active');
  if (navEl) navEl.classList.add('active');

  if (tabName === 'dashboard') renderDashboard();
  if (tabName === 'employees') renderEmployeeTab();
  if (tabName === 'payroll') {
    fetchPayrollForCurrentSelection().then(() => renderPayrollTable());
  }
  if (tabName === 'reports') renderReportsTab();
  updateJumpArrows(tabName);
}

// --- TAB 1: DASHBOARD ---
function renderDashboard() {
  const activeEmps = state.employees.filter(e => e.active);
  const totalStaffEl = document.getElementById('dashTotalStaff');
  if (totalStaffEl) totalStaffEl.innerText = activeEmps.length;

  let totalGross = 0;
  let totalNet = 0;
  let paidCount = 0;

  state.payrollData.forEach(item => {
    const calc = item.calculations;
    totalGross += calc.gross_pay;
    totalNet += calc.net_pay_due;
    if (item.received) paidCount++;
  });

  const grossEl = document.getElementById('dashGrossPayroll');
  const netEl = document.getElementById('dashNetPayroll');
  const paidStatusEl = document.getElementById('dashPaidStatus');

  if (grossEl) grossEl.innerText = formatKES(totalGross);
  if (netEl) netEl.innerText = formatKES(totalNet);
  if (paidStatusEl) paidStatusEl.innerText = `${paidCount} / ${activeEmps.length}`;

  // Render Department Cards
  const grid = document.getElementById('categoriesGrid');
  if (!grid) return;
  grid.innerHTML = '';

  DEPARTMENTS.forEach(dept => {
    const deptEmps = activeEmps.filter(e => e.category === dept);
    const card = document.createElement('div');
    card.className = `category-card cat-${dept}`;
    card.onclick = () => {
      state.selectedCategory = dept;
      renderCategoryPills();
      showTab('payroll'); // showTab loads the data (it used to be loaded twice)
    };
    card.innerHTML = `
      <h3>${dept} <i class="fa-solid fa-chevron-right" style="font-size:14px;"></i></h3>
      <p><strong>${deptEmps.length}</strong> Employees</p>
    `;
    grid.appendChild(card);
  });
}

// Helper: Days in month
function getDaysInMonth(month, year) {
  return new Date(year, month, 0).getDate();
}

// Helper: Format KES Currency
function formatKES(amount) {
  return (parseFloat(amount) || 0).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// --- TAB 3: PAYROLL & ATTENDANCE REGISTER ---
function renderCategoryPills() {
  const container = document.getElementById('categoryPills');
  if (!container) return;
  container.innerHTML = '';
  DEPARTMENTS.forEach(dept => {
    const btn = document.createElement('button');
    btn.className = `pill-btn ${state.selectedCategory === dept ? 'active' : ''}`;
    btn.innerText = dept;
    btn.onclick = async () => {
      state.selectedCategory = dept;
      renderCategoryPills();
      await fetchPayrollForCurrentSelection();
      renderPayrollTable();
    };
    container.appendChild(btn);
  });
}

async function renderPayrollTable(withSales = true) {
  const _t0 = performance.now();
  const catTitleEl = document.getElementById('payrollCategoryTitle');
  const periodBadgeEl = document.getElementById('payrollPeriodBadge');
  if (catTitleEl) catTitleEl.innerText = `${state.selectedCategory} Department`;

  const monthNames = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  if (periodBadgeEl) periodBadgeEl.innerText = `${monthNames[state.currentMonth]} ${state.currentYear}`;

  const numDays = getDaysInMonth(state.currentMonth, state.currentYear);
  const thead = document.getElementById('payrollTableHeader');
  const tbody = document.getElementById('payrollTableBody');
  if (!thead || !tbody) return;

  ensureAttendanceSearchBar(thead);
  const isSales = state.selectedCategory === 'Sales';

  // Sales has no Off days: hide the Off legend item there
  const legendOff = document.getElementById('legendOff');
  if (legendOff) legendOff.style.display = isSales ? 'none' : '';

  // Build Table Header (rate labels follow the live statutory settings)
  let headerHTML = `<tr>
    <th>Employee</th>
    <th>ID</th>`;

  for (let d = 1; d <= numDays; d++) {
    headerHTML += `<th style="width:28px;">${d}</th>`;
  }

  headerHTML += `
    <th>P</th>${isSales ? '' : '<th>O</th>'}<th>A</th><th>Paid Days</th>
    <th>Rate/Days</th>
    <th>Basic Pay</th>
    ${isSales ? '<th>Commission</th>' : ''}
    <th>Overtime</th>
    <th>House Allow</th>
    <th>Others</th>
    <th>Gross Pay</th>
    <th>Advance</th>
    <th>Uniform</th>
    <th>SHA (${fmtPct(state.rates.sha)}%)</th>
    <th>NSSF (${fmtPct(state.rates.nssf)}%)</th>
    <th>HF (${fmtPct(state.rates.housing_fund)}%)</th>
    <th>Service Chg</th>
    <th>PAYE</th>
    <th>Total Deductions</th>
    <th>Net Pay Due</th>
    <th>Payment Status</th>
  </tr>`;
  thead.innerHTML = headerHTML;

  // Filter Employees by selected category & sort alphabetically
  const searchQ = state.attendanceSearch.trim().toLowerCase();
  const categoryPayroll = state.payrollData.filter(i => {
    const emp = getEmp(i.employee_id);
    if (!emp || emp.category !== state.selectedCategory) return false;
    return !searchQ
      || i.name.toLowerCase().includes(searchQ)
      || String(i.employee_id).toLowerCase().includes(searchQ);
  });

  const sortedPayroll = [...categoryPayroll].sort((a, b) => a.name.localeCompare(b.name));
  let bodyHTML = '';

  if (sortedPayroll.length === 0) {
    const emptyMsg = searchQ
      ? `No employees in ${escapeHtml(state.selectedCategory)} match "${escapeHtml(state.attendanceSearch.trim())}".`
      : 'No active employees found in this category.';
    bodyHTML = `<tr><td colspan="30" style="padding:20px; color:#64748b;">${emptyMsg}</td></tr>`;
  } else {
    sortedPayroll.forEach(item => {
      const calc = item.calculations;

      bodyHTML += `<tr>
        <td style="text-align:left; font-weight:600;">${escapeHtml(item.name)}</td>
        <td>${escapeHtml(item.employee_id)}</td>`;

      // Daily Attendance Cells
      for (let d = 1; d <= numDays; d++) {
        const code = item.attendance[d] || '-';
        bodyHTML += `<td>
          <div class="att-cell code-${code}" title="${punchTitle(item.punches, d)}" data-emp="${escapeHtml(item.employee_id)}" data-day="${d}">${code}</div>
        </td>`;
      }

      bodyHTML += `
        <td><strong>${calc.present_days}</strong></td>
        ${isSales ? '' : `<td><strong>${calc.off_days}</strong></td>`}
        <td><strong>${calc.absent_days}</strong></td>
        <td><strong>${calc.paid_days}</strong></td>
        ${rateCellHTML(item, calc, isSales)}
        <td>${formatKES(calc.basic_pay)}</td>
        ${isSales ? `<td style="font-weight:600; color:#15803d;">${formatKES(calc.commission)}</td>` : ''}

        <td><input type="number" class="table-input" value="${calc.overtime || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'overtime', this.value)"></td>
        <td><input type="number" class="table-input" value="${calc.house_allowance || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'house_allowance', this.value)"></td>
        <td><input type="number" class="table-input" value="${calc.others || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'others', this.value)"></td>

        <td style="font-weight:700; background:#fef3c7;">${formatKES(calc.gross_pay)}</td>

        <td><input type="number" class="table-input" value="${calc.advance || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'advance', this.value)"></td>
        <td><input type="number" class="table-input" value="${calc.uniform || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'uniform', this.value)"></td>

        <td>${formatKES(calc.sha)}</td>
        <td>${formatKES(calc.nssf)}</td>
        <td>${formatKES(calc.housing_fund)}</td>
        <td>${formatKES(calc.service_charge)}</td>

        <td><input type="number" class="table-input" value="${calc.paye || ''}" onchange="updateManualInput('${escapeHtml(item.employee_id)}', 'paye', this.value)"></td>

        <td style="color:#b91c1c; font-weight:600;">${formatKES(calc.total_deductions)}</td>
        <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(calc.net_pay_due)}</td>

        <td>
          <button class="badge ${item.received ? 'badge-paid' : 'badge-unpaid'}" onclick="togglePaymentStatus('${escapeHtml(item.employee_id)}', ${item.received})">
            ${item.received ? '<i class="fa-solid fa-check"></i> Received' : 'Not Received'}
          </button>
        </td>
      </tr>`;
    });
  }

  tbody.innerHTML = bodyHTML;

  if (withSales) renderSalesSection(); // searching the main table does not need the route sheet rebuilt
  perfLog('draw payroll table', _t0);
}

// ASYNC API ACTIONS
// One click handler for every attendance cell (instead of thousands of inline handlers)
function onAttendanceClick(e) {
  const cell = e.target.closest('.att-cell[data-emp]');
  if (cell) return toggleAttendance(cell.dataset.emp, parseInt(cell.dataset.day, 10));
}

async function toggleAttendance(empId, day) {
  const res = await apiFetch('/attendance/toggle', {
    method: 'POST',
    body: JSON.stringify({ employee_id: empId, year: state.currentYear, month: state.currentMonth, day })
  });

  if (res && res.success) {
    await fetchPayrollForCurrentSelection();
    renderPayrollTable();
  }
}

// The server already sends back the person's new figures, so outside Sales no reload is needed
function patchPayrollItem(empId, res) {
  const item = state.payrollData.find(i => i.employee_id === empId);
  if (!item) return false;
  if (res.calculations) item.calculations = res.calculations;
  if (res.received !== undefined) item.received = res.received;
  return true;
}

async function updateManualInput(empId, field, val) {
  const payload = { employee_id: empId, year: state.currentYear, month: state.currentMonth, [field]: parseFloat(val) || 0 };
  const res = await apiFetch('/payroll/update', {
    method: 'POST',
    body: JSON.stringify(payload)
  });

  if (res && res.success) {
    // Sales also shows deductions / net pay in its route summary, so it reloads; other departments just update the row
    if (state.selectedCategory === 'Sales' || !patchPayrollItem(empId, res)) {
      await fetchPayrollForCurrentSelection();
    }
    renderPayrollTable();
  }
}

async function togglePaymentStatus(empId, currentStatus) {
  const res = await apiFetch('/payroll/update', {
    method: 'POST',
    body: JSON.stringify({ employee_id: empId, year: state.currentYear, month: state.currentMonth, received: !currentStatus })
  });

  if (res && res.success) {
    if (!patchPayrollItem(empId, res)) await fetchPayrollForCurrentSelection();
    renderPayrollTable(false); // "received" does not appear in the Sales route sheet
  }
}

// --- TAB 2: EMPLOYEE MANAGEMENT ---
function renderEmployeeTab() {
  const container = document.getElementById('employeeTablesContainer');
  const catFilter = document.getElementById('empFilterCategory')?.value || 'ALL';
  const searchQuery = (document.getElementById('employeeSearchInput')?.value || '').toLowerCase();
  if (!container) return;

  let emps = state.employees;
  if (catFilter !== 'ALL') {
    emps = emps.filter(e => e.category === catFilter);
  }

  if (searchQuery) {
    emps = emps.filter(e => e.name.toLowerCase().includes(searchQuery) || e.id.toLowerCase().includes(searchQuery));
  }

  const sortedEmps = [...emps].sort((a, b) => a.name.localeCompare(b.name));

  if (sortedEmps.length === 0) {
    container.innerHTML = `<p style="padding:20px; color:#64748b;">No employees matching criteria.</p>`;
    return;
  }

  let tableHTML = `
    <div class="table-responsive" style="margin-bottom:20px;">
      <table class="payroll-table">
        <thead>
          <tr>
            <th>ID</th><th>Name</th><th>Category</th><th>Daily Rate (KES)</th><th>Active Status</th><th>Actions</th>
          </tr>
        </thead>
        <tbody>`;

  sortedEmps.forEach(emp => {
    const rateCell = emp.pay_type === 'commission'
      ? `Commission ${parseFloat(emp.commission_rate || 0)}%<br><small style="color:#64748b;">${escapeHtml(emp.route || '-')} &middot; ${escapeHtml(emp.sales_role || '-')}</small>`
      : 'KES ' + formatKES(emp.daily_rate)
          + (emp.category === 'Sales' && parseFloat(emp.commission_rate || 0) > 0 ? ` + ${parseFloat(emp.commission_rate)}% commission` : '')
          + (emp.category === 'Sales' && emp.route
              ? `<br><small style="color:#64748b;">${escapeHtml(emp.route)} &middot; Fixed rate</small>` : '');

    tableHTML += `<tr>
      <td><strong>${escapeHtml(emp.id)}</strong>${emp.biometric_id ? `<br><small style="color:#64748b;">Scanner ID: ${escapeHtml(emp.biometric_id)}</small>` : ''}</td>
      <td style="text-align:left;">${escapeHtml(emp.name)}</td>
      <td>${escapeHtml(emp.category)}</td>
      <td>${rateCell}</td>
      <td>${emp.active ? '<span style="color:#166534; font-weight:600;">Active</span>' : '<span style="color:#991b1b;">Inactive</span>'}</td>
      <td>
        <button class="btn btn-sm btn-secondary" onclick="openEditEmployeeModal('${escapeHtml(emp.id)}')"><i class="fa-solid fa-pen"></i> Edit</button>
      </td>
    </tr>`;
  });

  tableHTML += `</tbody></table></div>`;
  container.innerHTML = tableHTML;
}

function openAddEmployeeModal() {
  document.getElementById('modalEmpTitle').innerText = "Add New Employee";
  document.getElementById('employeeForm').reset();
  toggleSalesFields();
  document.getElementById('empInternalId').value = "";
  document.getElementById('employeeModal').classList.add('active');
}

function openEditEmployeeModal(empId) {
  const emp = state.employees.find(e => e.id === empId);
  if (!emp) return;

  document.getElementById('modalEmpTitle').innerText = "Edit Employee";
  document.getElementById('empInternalId').value = emp.id;
  document.getElementById('empName').value = emp.name;
  document.getElementById('empCode').value = emp.id;
  document.getElementById('empCategory').value = emp.category;
  document.getElementById('empRate').value = emp.daily_rate;
  document.getElementById('empActive').value = emp.active ? "true" : "false";
  document.getElementById('empPayType').value = emp.pay_type || 'daily';
  document.getElementById('empCommission').value = emp.commission_rate ? parseFloat(emp.commission_rate) : '';
  document.getElementById('empRoute').value = emp.route || '';
  document.getElementById('empSalesRole').value = emp.sales_role || 'Driver';
  const bioInput = document.getElementById('empBiometric');
  if (bioInput) bioInput.value = emp.biometric_id || '';
  toggleSalesFields();

  document.getElementById('employeeModal').classList.add('active');
}

function closeEmployeeModal() {
  document.getElementById('employeeModal').classList.remove('active');
}

async function saveEmployee(event) {
  event.preventDefault();
  const name = document.getElementById('empName').value.trim();
  const code = document.getElementById('empCode').value.trim();
  const category = document.getElementById('empCategory').value;
  const dailyRate = parseFloat(document.getElementById('empRate').value) || 0;
  const active = document.getElementById('empActive').value === "true";

  const payType = document.getElementById('empPayType').value;
  const isCommission = category === 'Sales' && payType === 'commission';

  const payload = {
    id: code,
    year: state.currentYear,
    month: state.currentMonth,
    name,
    category,
    daily_rate: isCommission ? 0 : dailyRate,
    active,
    pay_type: isCommission ? 'commission' : 'daily',
    route: category === 'Sales' ? (document.getElementById('empRoute').value.trim() || null) : null,
    sales_role: isCommission ? document.getElementById('empSalesRole').value : null,
    commission_rate: category === 'Sales' ? (parseFloat(document.getElementById('empCommission').value) || 0) : 0,
    biometric_id: (document.getElementById('empBiometric')?.value || '').trim() || null
  };

  const res = await apiFetch('/employees/save', {
    method: 'POST',
    body: JSON.stringify(payload)
  });

  if (res && res.success) {
    closeEmployeeModal();
    await loadAppData();
  }
}

// --- TAB 4: REPORTS & PAYSLIPS ---
function renderReportsTab() {
  const summaryGrid = document.getElementById('departmentSummaryGrid');
  if (summaryGrid) {
    summaryGrid.innerHTML = '';

    DEPARTMENTS.forEach(dept => {
      const deptItems = state.payrollData.filter(i => {
        const emp = state.employees.find(e => e.id === i.employee_id);
        return emp && emp.category === dept;
      });

      let deptGross = 0;
      let deptDed = 0;
      let deptNet = 0;

      deptItems.forEach(item => {
        deptGross += item.calculations.gross_pay;
        deptDed += item.calculations.total_deductions;
        deptNet += item.calculations.net_pay_due;
      });

      const card = document.createElement('div');
      card.className = 'summary-card';
      card.innerHTML = `
        <h4 style="color:#0f172a; margin-bottom:6px;">${dept}</h4>
        <div style="font-size:12px; color:#475569;">
          <div>Gross: KES ${formatKES(deptGross)}</div>
          <div>Deductions: KES ${formatKES(deptDed)}</div>
          <div style="font-weight:700; color:#15803d; margin-top:4px;">Net: KES ${formatKES(deptNet)}</div>
        </div>
      `;
      summaryGrid.appendChild(card);
    });
  }

  ensurePayslipSearchBar();
  renderPayslipOptions();
}

async function generatePayslip() {
  const empId = document.getElementById('payslipEmployeeSelect').value;
  if (!empId) {
    alert('Please select an employee');
    return;
  }

  const emp = state.employees.find(e => e.id === empId);
  let payrollItem = state.payrollData.find(i => i.employee_id === empId);

  // state.payrollData only holds the department currently selected, so fetch the
  // employee's own department when they belong to a different one.
  if (emp && !payrollItem) {
    const data = await apiFetch(`/payroll/${encodeURIComponent(emp.category)}/${state.currentYear}/${state.currentMonth}`);
    payrollItem = data && data.payroll ? data.payroll.find(i => i.employee_id === empId) : null;
  }

  if (!emp || !payrollItem) {
    alert('Payroll data not loaded for this employee.');
    return;
  }

  const calc = payrollItem.calculations;
  const monthNames = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

  document.getElementById('psPeriod').innerText = `${monthNames[state.currentMonth]} ${state.currentYear}`;
  document.getElementById('psName').innerText = emp.name;
  document.getElementById('psID').innerText = emp.id;
  document.getElementById('psCategory').innerText = emp.category;
  document.getElementById('psRate').innerText = calc.pay_type === 'commission' ? '0.00 (commission-based)' : formatKES(calc.daily_rate);
  document.getElementById('psDays').innerText = calc.paid_days;
  document.getElementById('psStatus').innerText = payrollItem.received ? "PAID" : "AWAITING PAYMENT";

  document.getElementById('psBasic').innerText = formatKES(calc.basic_pay);
  document.getElementById('psOT').innerText = formatKES(calc.overtime);
  document.getElementById('psHA').innerText = formatKES(calc.house_allowance);
  document.getElementById('psOthers').innerText = formatKES(calc.others);
  document.getElementById('psGross').innerText = formatKES(calc.gross_pay);
  document.getElementById('psComm').innerText = formatKES(calc.commission || 0);

  document.getElementById('psSHA').innerText = formatKES(calc.sha);
  document.getElementById('psNSSF').innerText = formatKES(calc.nssf);
  document.getElementById('psHF').innerText = formatKES(calc.housing_fund);
  document.getElementById('psSC').innerText = formatKES(calc.service_charge);
  document.getElementById('psAdvance').innerText = formatKES(calc.advance);
  document.getElementById('psUniform').innerText = formatKES(calc.uniform);
  document.getElementById('psPAYE').innerText = formatKES(calc.paye);
  document.getElementById('psTotalDed').innerText = formatKES(calc.total_deductions);

  document.getElementById('psNet').innerText = formatKES(calc.net_pay_due);

  document.getElementById('payslipContainer').style.display = 'block';

  state.currentPayslip = {
    emp,
    calc,
    received: !!payrollItem.received,
    period: `${monthNames[state.currentMonth]} ${state.currentYear}`,
    month: monthNames[state.currentMonth],
    year: state.currentYear
  };
  bindPayslipDownloadButton();
  loadJsPdf().catch(() => {}); // preload so the download feels instant
}

// --- SEARCH BARS ---
function buildSearchBar(id, placeholder, inline, onInput, onEnter) {
  const wrap = document.createElement('div');
  wrap.id = `${id}Wrap`;
  wrap.style.cssText = inline
    ? 'position:relative; display:inline-block; vertical-align:middle; margin:0 8px 8px 0; width:260px; max-width:100%;'
    : 'position:relative; margin:4px 0 14px; max-width:360px;';
  wrap.innerHTML = `
    <i class="fa-solid fa-magnifying-glass" style="position:absolute; left:12px; top:50%; transform:translateY(-50%); color:#64748b; pointer-events:none;"></i>
    <input id="${id}" type="search" placeholder="${placeholder}" autocomplete="off"
      style="width:100%; box-sizing:border-box; padding:10px 12px 10px 36px; border:1px solid #cbd5e1; border-radius:10px; font:inherit; background:#fff; color:#0f172a;">`;
  const input = wrap.querySelector('input');
  input.addEventListener('input', e => onInput(e.target.value));
  if (onEnter) {
    input.addEventListener('keydown', e => { if (e.key === 'Enter') onEnter(); });
  }
  return wrap;
}

// Payroll & Attendance: filters the employees shown in the current department
function ensureAttendanceSearchBar(thead) {
  if (document.getElementById('attendanceSearch')) return;
  const table = thead.closest('table');
  if (!table) return;
  const anchor = table.closest('.table-responsive') || table;
  const rerender = debounce(() => renderPayrollTable(false), 200); // redraw once typing pauses
  const wrap = buildSearchBar('attendanceSearch', 'Search employee name or ID...', false, value => {
    state.attendanceSearch = value;
    rerender();
  });
  anchor.parentNode.insertBefore(wrap, anchor);
}

// Reports & Payslips: filters the employee dropdown
function ensurePayslipSearchBar() {
  if (document.getElementById('payslipSearch')) return;
  const select = document.getElementById('payslipEmployeeSelect');
  if (!select) return;
  const wrap = buildSearchBar('payslipSearch', 'Search name, ID or department...', true, value => {
    state.payslipSearch = value;
    renderPayslipOptions();
  }, () => generatePayslip());
  select.insertAdjacentElement('beforebegin', wrap);
}

function renderPayslipOptions() {
  const select = document.getElementById('payslipEmployeeSelect');
  if (!select) return;

  const previous = select.value;
  const q = state.payslipSearch.trim().toLowerCase();
  const matches = state.employees
    .filter(e => e.active)
    .filter(e => !q
      || e.name.toLowerCase().includes(q)
      || String(e.id).toLowerCase().includes(q)
      || e.category.toLowerCase().includes(q))
    .sort((a, b) => a.name.localeCompare(b.name));

  select.innerHTML = '<option value="">-- Select Employee --</option>';
  matches.forEach(emp => {
    const opt = document.createElement('option');
    opt.value = emp.id;
    opt.innerText = `${emp.name} (${emp.category})`;
    select.appendChild(opt);
  });

  if (q && matches.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.disabled = true;
    opt.innerText = 'No matching employees';
    select.appendChild(opt);
  }

  if (matches.some(e => e.id === previous)) {
    select.value = previous;
  } else if (q && matches.length) {
    select.value = matches[0].id; // so "type a name, press View Payslip" just works
  }
}

// --- PAYSLIP DOWNLOAD (PDF) ---
// Replaces the old "Print" button with "Download".
function bindPayslipDownloadButton() {
  document.querySelectorAll('button').forEach(btn => {
    if (/^\s*(print|download)\s*$/i.test(btn.textContent)) {
      btn.removeAttribute('onclick');
      btn.innerHTML = '<i class="fa-solid fa-download"></i> Download';
      btn.onclick = downloadPayslip;
    }
  });
}

function loadJsPdf() {
  if (window.jspdf) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://cdnjs.cloudflare.com/ajax/libs/jspdf/2.5.1/jspdf.umd.min.js';
    s.onload = resolve;
    s.onerror = reject;
    document.head.appendChild(s);
  });
}

async function downloadPayslip() {
  const p = state.currentPayslip;
  if (!p) {
    alert('Generate a payslip first.');
    return;
  }

  try {
    await loadJsPdf();
  } catch (err) {
    alert('Could not load the PDF library. Please check your internet connection and try again.');
    return;
  }

  const { jsPDF } = window.jspdf;
  const doc = new jsPDF({ unit: 'mm', format: 'a4' });
  const { emp, calc, received, period } = p;
  const L = 15, R = 195, MID = 105;
  let y = 22;

  // Title
  doc.setTextColor(30, 41, 59);
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(20);
  doc.text('JOLLY BAKERY', L, y);
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(12);
  y += 7;
  doc.text(`Payroll Payslip - ${period}`, L, y);
  y += 5;
  doc.setDrawColor(148, 163, 184);
  doc.line(L, y, R, y);

  // Employee details (two columns)
  y += 9;
  doc.setFontSize(10);
  const info = [
    ['Employee Name', emp.name],
    ['Employee ID', emp.id],
    ['Category', emp.category],
    ['Daily Rate', calc.pay_type === 'commission' ? 'Commission-based' : `KES ${formatKES(calc.daily_rate)}`],
    ['Days Paid (P + O)', String(calc.paid_days)],
    ['Payment Status', received ? 'PAID' : 'AWAITING PAYMENT']
  ];
  info.forEach(([label, value], i) => {
    const x = L + (i % 2) * 90;
    const yy = y + Math.floor(i / 2) * 7;
    doc.setFont('helvetica', 'bold');
    doc.text(`${label}:`, x, yy);
    doc.setFont('helvetica', 'normal');
    doc.text(String(value), x + 38, yy);
  });
  y += 3 * 7 + 3;

  // Earnings / Deductions table
  const showCommission = calc.pay_type === 'commission' || calc.commission > 0;
  const earnings = [
    ['Basic Pay', calc.basic_pay],
    ...(showCommission ? [['Commission', calc.commission]] : []),
    ['Overtime', calc.overtime],
    ['House Allowance', calc.house_allowance],
    ['Others', calc.others]
  ];
  const deductions = [
    [`SHA (${fmtPct(state.rates.sha)}%)`, calc.sha],
    [`NSSF (${fmtPct(state.rates.nssf)}%)`, calc.nssf],
    [`Housing Fund (${fmtPct(state.rates.housing_fund)}%)`, calc.housing_fund],
    ['Service Charge', calc.service_charge],
    ['Advance', calc.advance],
    ['Uniform', calc.uniform],
    ['PAYE', calc.paye]
  ];

  const ROW = 8;
  const bodyRows = deductions.length; // tallest column
  const tableTop = y;

  // Header row
  doc.setFillColor(241, 245, 249);
  doc.rect(L, y, R - L, ROW, 'F');
  doc.setFont('helvetica', 'bold');
  doc.text('EARNINGS', L + 2, y + 5.5);
  doc.text('AMOUNT (KES)', MID - 3, y + 5.5, { align: 'right' });
  doc.text('DEDUCTIONS', MID + 2, y + 5.5);
  doc.text('AMOUNT (KES)', R - 2, y + 5.5, { align: 'right' });
  y += ROW;

  // Body rows
  doc.setFont('helvetica', 'normal');
  for (let i = 0; i < bodyRows; i++) {
    doc.line(L, y, R, y);
    if (earnings[i]) {
      doc.text(earnings[i][0], L + 2, y + 5.5);
      doc.text(formatKES(earnings[i][1]), MID - 3, y + 5.5, { align: 'right' });
    }
    doc.text(deductions[i][0], MID + 2, y + 5.5);
    doc.text(formatKES(deductions[i][1]), R - 2, y + 5.5, { align: 'right' });
    y += ROW;
  }

  // Totals row
  doc.line(L, y, R, y);
  doc.setFont('helvetica', 'bold');
  doc.text('GROSS PAY', L + 2, y + 5.5);
  doc.text(formatKES(calc.gross_pay), MID - 3, y + 5.5, { align: 'right' });
  doc.text('TOTAL DEDUCTIONS', MID + 2, y + 5.5);
  doc.text(formatKES(calc.total_deductions), R - 2, y + 5.5, { align: 'right' });
  y += ROW;

  // Table border + column divider
  doc.rect(L, tableTop, R - L, y - tableTop);
  doc.line(MID, tableTop, MID, y);

  // Net pay box
  y += 8;
  doc.setFillColor(254, 243, 199);
  doc.rect(L, y, R - L, 14, 'F');
  doc.setFontSize(13);
  doc.setTextColor(146, 64, 14);
  doc.text('NET PAY DUE:', L + 4, y + 9);
  doc.text(`KES ${formatKES(calc.net_pay_due)}`, R - 4, y + 9, { align: 'right' });

  // Footer
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(8);
  doc.setTextColor(100, 116, 139);
  doc.text(`Generated on ${new Date().toLocaleDateString('en-KE')}`, L, y + 24);

  const safeName = String(emp.name).replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '');
  doc.save(`Payslip_${safeName}_${p.month}_${p.year}.pdf`);
}

function exportPayrollCSV() {
  let csvContent = "data:text/csv;charset=utf-8,";
  csvContent += "Employee ID,Name,Category,Daily Rate,Paid Days,Basic Pay,Commission,Gross Pay,Total Deductions,Net Pay,Payment Status\n";

  state.payrollData.forEach(item => {
    const calc = item.calculations;
    const row = [
      item.employee_id,
      `"${item.name}"`,
      `"${state.selectedCategory}"`,
      calc.daily_rate,
      calc.paid_days,
      calc.basic_pay,
      calc.commission || 0,
      calc.gross_pay,
      calc.total_deductions,
      calc.net_pay_due,
      item.received ? "Received" : "Not Received"
    ].join(",");

    csvContent += row + "\n";
  });

  const encodedUri = encodeURI(csvContent);
  const link = document.createElement("a");
  link.setAttribute("href", encodedUri);
  link.setAttribute("download", `Jolly_Bakery_Payroll_${state.selectedCategory}_${state.currentYear}_${state.currentMonth}.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

// ==========================================================
// ADMIN PANEL
// ==========================================================

// Wire the three Admin Panel buttons by their label. Setting .onclick replaces any old
// inline onclick="..." (e.g. the placeholder alert() handlers) in index.html.
function bindAdminButtons() {
  const handlers = {
    'manage users': manageSystemUsers,
    'download backup': downloadDatabaseBackup,
    'view rates': viewStatutoryRates
  };
  document.querySelectorAll('button').forEach(btn => {
    const handler = handlers[btn.textContent.trim().toLowerCase()];
    if (handler) {
      btn.removeAttribute('onclick');
      btn.onclick = handler;
    }
  });
}

// --- Generic modal (built in JS, so no index.html changes are needed) ---
const ADMIN_INPUT_STYLE = 'width:100%; padding:8px 10px; border-radius:8px; border:1px solid #475569; background:#0f172a; color:#f1f5f9; font:inherit;';
const ADMIN_BTN_STYLE = 'padding:8px 14px; border:none; border-radius:8px; cursor:pointer; font-weight:600; color:#fff;';

function openAdminModal(title, bodyHTML) {
  closeAdminModal();
  const overlay = document.createElement('div');
  overlay.id = 'adminModalOverlay';
  overlay.style.cssText = 'position:fixed; inset:0; background:rgba(0,0,0,0.65); display:flex; align-items:center; justify-content:center; z-index:9999; padding:16px;';
  overlay.innerHTML = `
    <div style="background:#1e293b; color:#f1f5f9; border-radius:14px; width:100%; max-width:600px; max-height:85vh; overflow:auto; padding:24px; box-shadow:0 20px 50px rgba(0,0,0,0.5);">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
        <h3 style="margin:0;">${title}</h3>
        <button onclick="closeAdminModal()" aria-label="Close" style="background:none; border:none; color:#94a3b8; font-size:26px; cursor:pointer; line-height:1;">&times;</button>
      </div>
      <div id="adminModalBody">${bodyHTML}</div>
    </div>`;
  overlay.addEventListener('click', e => { if (e.target === overlay) closeAdminModal(); });
  document.body.appendChild(overlay);
}

function setAdminModalBody(html) {
  const body = document.getElementById('adminModalBody');
  if (body) body.innerHTML = html;
}

function closeAdminModal() {
  document.getElementById('adminModalOverlay')?.remove();
}

// 1. MANAGE USERS ---------------------------------------------
async function manageSystemUsers() {
  openAdminModal('User Roles & Permissions', '<p>Loading users...</p>');
  await renderUsersModal();
}

const MAX_SYSTEM_USERS = 5; // keep in sync with MAX_SYSTEM_USERS in models.py

async function renderUsersModal() {
  const users = await apiFetch('/admin/users');
  if (!users) {
    setAdminModalBody('<p>Could not load users.</p>');
    return;
  }

  const me = state.currentUser ? state.currentUser.id : null;
  const roleOptions = selected => USER_ROLES
    .map(r => `<option value="${r}" ${r === selected ? 'selected' : ''}>${r}</option>`).join('');

  const rows = users.map(u => `
    <tr>
      <td style="padding:8px 6px;">${escapeHtml(u.username)}${u.id === me ? ' <small style="color:#94a3b8;">(you)</small>' : ''}
        ${u.has_password ? '' : '<div style="font-size:11px; color:#fbbf24;">no password set</div>'}</td>
      <td style="padding:8px 6px;">
        <select onchange="updateUserRole(${u.id}, this.value)" style="${ADMIN_INPUT_STYLE}">${roleOptions(u.role)}</select>
      </td>
      <td style="padding:8px 6px; text-align:right; white-space:nowrap;">
        <button data-name="${escapeHtml(u.username)}" onclick="showResetPasswordForm(${u.id}, this.dataset.name)" style="${ADMIN_BTN_STYLE} background:#475569;">Set password</button>
        <button data-name="${escapeHtml(u.username)}" onclick="deleteSystemUser(${u.id}, this.dataset.name)" ${u.id === me ? 'disabled' : ''}
          style="${ADMIN_BTN_STYLE} background:#b91c1c; ${u.id === me ? 'opacity:.4; cursor:not-allowed;' : ''}">Delete</button>
      </td>
    </tr>`).join('');

  const addForm = users.length >= MAX_SYSTEM_USERS
    ? `<p style="color:#fbbf24; font-size:13px; margin:0;">The limit of ${MAX_SYSTEM_USERS} user accounts has been reached. Delete an account to add another.</p>`
    : `<h4 style="margin:0 0 8px;">Add User</h4>
       <div style="display:flex; gap:8px; flex-wrap:wrap;">
         <input id="newUserName" placeholder="Username" autocomplete="off" style="${ADMIN_INPUT_STYLE} flex:2; min-width:130px;">
         <input id="newUserPassword" type="password" placeholder="Password (8+ characters)" autocomplete="new-password" style="${ADMIN_INPUT_STYLE} flex:2; min-width:150px;">
         <select id="newUserRole" style="${ADMIN_INPUT_STYLE} flex:1; min-width:130px;">${roleOptions('Payroll Staff')}</select>
         <button onclick="addSystemUser()" style="${ADMIN_BTN_STYLE} background:#1d4ed8;">Add</button>
       </div>`;

  setAdminModalBody(`
    <p style="font-size:13px; color:#94a3b8; margin:0 0 10px;">${users.length} of ${MAX_SYSTEM_USERS} login accounts used.</p>
    <table style="width:100%; border-collapse:collapse; margin-bottom:20px;">
      <thead><tr style="text-align:left; color:#94a3b8; font-size:13px;">
        <th style="padding:6px;">Username</th><th style="padding:6px;">Role</th><th></th>
      </tr></thead>
      <tbody>${rows || '<tr><td colspan="3" style="padding:12px; color:#94a3b8;">No users found.</td></tr>'}</tbody>
    </table>
    ${addForm}`);
}

async function addSystemUser() {
  const username = document.getElementById('newUserName').value.trim();
  const password = document.getElementById('newUserPassword').value;
  const role = document.getElementById('newUserRole').value;
  if (!username) {
    alert('Please enter a username.');
    return;
  }
  if (password.length < 8) {
    alert('The password must be at least 8 characters.');
    return;
  }
  const res = await apiFetch('/admin/users', {
    method: 'POST',
    body: JSON.stringify({ username, role, password })
  });
  if (res && res.success) await renderUsersModal();
}

function showResetPasswordForm(id, username) {
  setAdminModalBody(`
    <p style="margin:0 0 10px;">New password for <strong>${escapeHtml(username)}</strong></p>
    <input id="resetPwInput" type="password" placeholder="At least 8 characters" autocomplete="new-password" style="${ADMIN_INPUT_STYLE} margin-bottom:14px;">
    <div style="display:flex; justify-content:flex-end; gap:8px;">
      <button onclick="renderUsersModal()" style="${ADMIN_BTN_STYLE} background:#475569;">Back</button>
      <button onclick="saveResetPassword(${id})" style="${ADMIN_BTN_STYLE} background:#1d4ed8;">Save password</button>
    </div>`);
  document.getElementById('resetPwInput')?.focus();
}

async function saveResetPassword(id) {
  const password = document.getElementById('resetPwInput').value;
  if (password.length < 8) {
    alert('The password must be at least 8 characters.');
    return;
  }
  const res = await apiFetch(`/admin/users/${id}`, { method: 'PUT', body: JSON.stringify({ password }) });
  if (res && res.success) {
    alert('Password updated.');
    await renderUsersModal();
  }
}

async function updateUserRole(id, role) {
  const res = await apiFetch(`/admin/users/${id}`, {
    method: 'PUT',
    body: JSON.stringify({ role })
  });
  // Reload either way so the dropdown reflects what is really stored (e.g. a refused demotion)
  await renderUsersModal();
  return res;
}

async function deleteSystemUser(id, username) {
  if (!confirm(`Delete user "${username}"?`)) return;
  const res = await apiFetch(`/admin/users/${id}`, { method: 'DELETE' });
  if (res && res.success) await renderUsersModal();
}

// 2. DOWNLOAD DATABASE BACKUP --------------------------------
function downloadDatabaseBackup() {
  // Server replies with Content-Disposition: attachment, so the page stays put
  window.location.href = '/api/admin/backup';
}

// 3. VIEW / EDIT STATUTORY RATES -----------------------------
async function viewStatutoryRates() {
  openAdminModal('Statutory Configurations', '<p>Loading rates...</p>');
  const rates = await apiFetch('/admin/statutory');
  if (!rates) {
    setAdminModalBody('<p>Could not load statutory rates.</p>');
    return;
  }
  state.rates = { ...state.rates, ...rates };

  const field = (id, label, value, suffix) => `
    <label style="display:block; margin-bottom:12px;">
      <span style="display:block; margin-bottom:4px; color:#cbd5e1;">${label}</span>
      <div style="display:flex; align-items:center; gap:8px;">
        <input id="${id}" type="number" step="0.01" min="0" value="${value}" style="${ADMIN_INPUT_STYLE}">
        <span style="color:#94a3b8; min-width:36px;">${suffix}</span>
      </div>
    </label>`;

  setAdminModalBody(`
    ${field('rateSha', 'SHA', fmtPct(rates.sha), '%')}
    ${field('rateNssf', 'NSSF', fmtPct(rates.nssf), '%')}
    ${field('rateHf', 'Housing Fund', fmtPct(rates.housing_fund), '%')}
    ${field('rateSc', 'Service Charge (fixed per employee)', rates.service_charge, 'KES')}
    <p style="font-size:12px; color:#94a3b8; margin:0 0 16px;">
      Rates are applied live to every month's payroll, including past months, so changing them will recalculate historical figures.
    </p>
    <div style="display:flex; justify-content:flex-end; gap:8px;">
      <button onclick="closeAdminModal()" style="${ADMIN_BTN_STYLE} background:#475569;">Cancel</button>
      <button onclick="saveStatutoryRates()" style="${ADMIN_BTN_STYLE} background:#1d4ed8;">Save Rates</button>
    </div>`);
}

async function saveStatutoryRates() {
  const num = id => parseFloat(document.getElementById(id).value);
  const sha = num('rateSha'), nssf = num('rateNssf'), hf = num('rateHf'), sc = num('rateSc');

  if ([sha, nssf, hf, sc].some(v => Number.isNaN(v) || v < 0)) {
    alert('Please enter valid, non-negative numbers for every field.');
    return;
  }
  if ([sha, nssf, hf].some(v => v > 100)) {
    alert('Percentages cannot exceed 100.');
    return;
  }

  const payload = {
    sha: +(sha / 100).toFixed(4),
    nssf: +(nssf / 100).toFixed(4),
    housing_fund: +(hf / 100).toFixed(4),
    service_charge: sc
  };

  const res = await apiFetch('/admin/statutory', {
    method: 'POST',
    body: JSON.stringify(payload)
  });

  if (res && res.success) {
    state.rates = { ...state.rates, ...payload };
    closeAdminModal();
    await refreshCurrentView();
    alert(res.message);
  }
}


// ==========================================================
// SALES DEPARTMENT: ROUTE RETURNS & DAILY COMMISSION
// ==========================================================
// Routes come from the Employee Register: a Sales employee with Pay Type "Commission"
// gets a Route, a Role on that route and a Commission %. The sheet below is built from those.
// Fixed-rate shop staff (Pay Type "Fixed daily rate" with a shop name) are listed on their shop's
// route too, paid their daily rate for every day marked P.
let pendingReturnSaves = 0;

function fmtMoney(n) {
  return (Number(n) || 0).toLocaleString('en-KE', { maximumFractionDigits: 2 });
}

// Employee form: show Sales-only fields for the Sales category, and the commission fields for commission staff
function toggleSalesFields() {
  const category = document.getElementById('empCategory');
  const payType = document.getElementById('empPayType');
  const salesFields = document.getElementById('salesFields');
  const rate = document.getElementById('empRate');
  if (!category || !salesFields) return;

  const isSales = category.value === 'Sales';
  salesFields.style.display = isSales ? 'block' : 'none';
  if (!isSales && payType) payType.value = 'daily';

  const isCommission = isSales && payType && payType.value === 'commission';

  // Every Sales employee can have a commission % and a route/shop (fixed-rate staff earn it on top of
  // their daily rate); only commission staff need a role on the route
  const commEl = document.getElementById('empCommission');
  if (commEl && commEl.closest('.form-group')) commEl.closest('.form-group').style.display = isSales ? '' : 'none';
  const routeEl = document.getElementById('empRoute');
  if (routeEl && routeEl.closest('.form-row')) routeEl.closest('.form-row').style.display = isSales ? '' : 'none';
  const roleEl = document.getElementById('empSalesRole');
  if (roleEl && roleEl.closest('.form-group')) roleEl.closest('.form-group').style.display = isCommission ? '' : 'none';

  // Commission staff have no daily rate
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

// Fixed-rate Sales staff (e.g. Nicholas Kibet at NAROK SHOP, Dominic Kibet at KISII SHOP: KES 520/day)
// They are paid their daily rate on every day marked P, PLUS a commission % of their shop's returns on those days.
function fixedStaffHTML() {
  const staff = state.fixedStaff || [];
  if (staff.length === 0) return '';
  const rows = staff.map(s => `<tr>
    <td style="text-align:left; font-weight:600;">${escapeHtml(s.shop || '-')}</td>
    <td style="text-align:left;">${escapeHtml(s.name)}</td>
    <td><input type="number" class="table-input" style="width:70px;" min="0" step="1" value="${s.daily_rate}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value, 'daily')"></td>
    <td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(s.commission_rate || 0)}" onchange="saveEmployeeRate('${escapeHtml(s.employee_id)}', this.value, 'commission')"> %</td>
    <td>${s.paid_days}</td>
    <td>${formatKES(s.basic_pay)}</td>
    <td style="font-weight:600; color:#15803d;">${formatKES(s.commission)}</td>
    <td style="color:#b91c1c;">${formatKES(s.deductions)}</td>
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(s.net_pay)}</td>
  </tr>`).join('');
  return `
    <h3 style="margin:24px 0 8px;">Fixed-Rate Shop Staff</h3>
    <p style="font-size:13px; color:#64748b; margin:0 0 12px;">Paid a fixed daily rate (KES) for each day marked P, plus a commission % of their shop's returns on those days (leave the % at 0 for no commission). Mark attendance in the main table above.</p>
    <div class="table-responsive">
      <table class="payroll-table">
        <thead><tr><th>Shop</th><th>Name</th><th>Daily Rate (KES)</th><th>Commission %</th><th>Days Paid</th><th>Basic Pay</th><th>Commission</th><th>Deductions</th><th>Net Pay</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}

// Keeps each route's ORIGINAL index (idx) so saving a day's returns still hits the right route
function filterSalesRoutes(routes, query) {
  const q = (query || '').trim().toLowerCase();
  const out = [];
  routes.forEach((route, idx) => {
    if (!q || route.name.toLowerCase().includes(q)) {
      out.push({ route, idx, people: route.people });
      return;
    }
    const people = route.people.filter(p =>
      p.name.toLowerCase().includes(q) || String(p.employee_id).toLowerCase().includes(q));
    if (people.length) out.push({ route, idx, people });
  });
  return out;
}

const redrawSalesSection = debounce(() => renderSalesSection(), 200);

function onSalesSearch(kind, value) {
  if (kind === 'route') state.routeSearch = value;
  else state.summarySearch = value;
  redrawSalesSection(); // waits for typing to pause; the box is rebuilt, so renderSalesSection puts the cursor back
}

function renderSalesSection() {
  const t0 = performance.now();
  renderSalesSectionInner();
  perfLog('draw Sales route sheet', t0);
}

function renderSalesSectionInner() {
  const thead = document.getElementById('payrollTableHeader');
  const table = thead ? thead.closest('table') : null;
  if (!table) return;
  const anchor = table.closest('.table-responsive') || table;

  let section = document.getElementById('salesRoutesSection');
  if (!section) {
    section = document.createElement('div');
    section.id = 'salesRoutesSection';
    section.style.cssText = 'margin-top:28px;';
    anchor.insertAdjacentElement('afterend', section);
  }

  if (state.selectedCategory !== 'Sales') {
    section.style.display = 'none';
    section.innerHTML = '';
    return;
  }
  section.style.display = 'block';

  // Remember focus (returns box or search box) so typing survives a re-render
  const activeEl = document.activeElement;
  const focusKey = activeEl && activeEl.dataset ? activeEl.dataset.rk : null;
  const searchFocusId = activeEl && (activeEl.id === 'routeSearchInput' || activeEl.id === 'summarySearchInput') ? activeEl.id : null;

  const numDays = getDaysInMonth(state.currentMonth, state.currentYear);
  const routes = state.salesSheet || [];

  const searchBox = (id, value, kind) => `
    <div style="position:relative; margin:0 0 12px; max-width:360px;">
      <i class="fa-solid fa-magnifying-glass" style="position:absolute; left:12px; top:50%; transform:translateY(-50%); color:#64748b; pointer-events:none;"></i>
      <input id="${id}" type="search" value="${escapeHtml(value)}" placeholder="Search route, driver or sales person..." autocomplete="off"
        oninput="onSalesSearch('${kind}', this.value)"
        style="width:100%; box-sizing:border-box; padding:10px 12px 10px 36px; border:1px solid #cbd5e1; border-radius:10px; font:inherit; background:#fff; color:#0f172a;">
    </div>`;

  const header = `
    <h3 style="margin:0 0 6px;"><i class="fa-solid fa-route"></i> Route Returns &amp; Daily Commission</h3>
    <p style="font-size:13px; color:#64748b; margin:0 0 12px;">
      Enter the money each route returned every day. Each driver and sales person earns their commission % of that
      day's returns only on days they are marked <strong>P</strong> (Present), so if one is absent the other still earns.
      Fixed-rate shop staff (shown with a KES rate) are paid their daily rate for every day marked <strong>P</strong>,
      plus their commission % of the shop's returns on those days.
      Click a P / A cell to change attendance. Routes come from the Employee Register
      (Category: Sales, Pay Type: Commission, then set a Route, Role and Commission %).
    </p>`;

  if (routes.length === 0) {
    section.innerHTML = header + `<p style="padding:16px; color:#64748b;">No routes yet. Add a Sales employee with Pay Type "Commission" and a Route in the Employee Register.</p>` + fixedStaffHTML();
    return;
  }

  const routeRows = filterSalesRoutes(routes, state.routeSearch);
  const summaryRoutes = filterSalesRoutes(routes, state.summarySearch);

  let dayHeaders = '';
  for (let d = 1; d <= numDays; d++) dayHeaders += `<th style="min-width:58px;">${d}</th>`;

  // --- Route Returns & Daily Commission table ---
  let body = '';
  if (routeRows.length === 0) {
    body = `<tr><td colspan="${numDays + 5}" style="padding:16px; color:#64748b; text-align:left;">No routes or people match "${escapeHtml(state.routeSearch.trim())}".</td></tr>`;
  }
  routeRows.forEach(({ route, idx, people }) => {
    let returnCells = '';
    for (let d = 1; d <= numDays; d++) {
      const amt = route.returns[d];
      returnCells += `<td><input type="number" min="0" step="any" class="table-input" style="width:56px;"
        data-rk="${idx}-${d}" value="${amt ? amt : ''}"
        onchange="saveRouteReturn(${idx}, ${d}, this.value)"></td>`;
    }

    const rowSpan = 1 + Math.max(people.length, 1);
    body += `<tr>
      <td rowspan="${rowSpan}" style="text-align:left; font-weight:700; vertical-align:top; min-width:120px;">${escapeHtml(route.name)}</td>
      <td style="font-weight:600;">Returns (KES)</td>
      <td colspan="2" style="color:#64748b; font-size:12px;">Money returned</td>
      ${returnCells}
      <td style="font-weight:700; background:#fef3c7;">${formatKES(route.total_returns)}</td>
    </tr>`;

    if (people.length === 0) {
      body += `<tr><td colspan="${numDays + 4}" style="color:#94a3b8; text-align:left;">No commission staff are assigned to this route.</td></tr>`;
    } else {
      people.forEach(p => { body += salesPersonRow(p, numDays); });
    }
  });

  // --- Monthly Commission Summary table ---
  let summaryRows = '';
  let totalDrivers = 0, totalSales = 0, totalFixed = 0, totalFixedPay = 0;
  if (summaryRoutes.length === 0) {
    summaryRows = `<tr><td colspan="8" style="padding:16px; color:#64748b; text-align:left;">No routes or people match "${escapeHtml(state.summarySearch.trim())}".</td></tr>`;
  }
  summaryRoutes.forEach(({ route, people }) => {
    const span = Math.max(people.length, 1);
    if (people.length === 0) {
      summaryRows += `<tr>
        <td style="text-align:left; font-weight:600;">${escapeHtml(route.name)}</td>
        <td>${formatKES(route.total_returns)}</td>
        <td colspan="6" style="color:#94a3b8; text-align:left;">No commission staff assigned</td>
      </tr>`;
      return;
    }
    people.forEach((p, i) => {
      if (p.fixed) { totalFixed += p.total; totalFixedPay += p.fixed_pay; }
      else if (p.role === 'Driver') totalDrivers += p.total;
      else totalSales += p.total;
      summaryRows += `<tr>
        ${i === 0 ? `<td rowspan="${span}" style="text-align:left; font-weight:600;">${escapeHtml(route.name)}</td>
                     <td rowspan="${span}">${formatKES(route.total_returns)}</td>` : ''}
        <td>${escapeHtml(p.role || '-')}</td>
        <td style="text-align:left;">${escapeHtml(p.name)}</td>
        <td>${p.fixed ? `KES ${parseFloat(p.rate)}/day${p.commission_rate ? ` + ${parseFloat(p.commission_rate)}%` : ''}` : `${parseFloat(p.rate)}%`}</td>
        <td style="font-weight:700; color:#15803d;">${formatKES(p.total)}${p.fixed ? `<div style="font-size:10px; font-weight:500; color:#64748b;">+ KES ${formatKES(p.fixed_pay)} fixed pay</div>` : ''}</td>
        <td style="color:#b91c1c;">${formatKES(p.deductions)}</td>
        <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(p.net_pay)}</td>
      </tr>`;
    });
  });

  section.innerHTML = header + searchBox('routeSearchInput', state.routeSearch, 'route') + `
    <div class="table-responsive" style="margin-bottom:24px;">
      <table class="payroll-table">
        <thead><tr>
          <th>Route</th><th>Role</th><th>Person</th><th>Rate</th>${dayHeaders}<th>Month Total</th>
        </tr></thead>
        <tbody>${body}</tbody>
      </table>
    </div>

    <h3 style="margin:0 0 8px;">Monthly Commission Summary</h3>
    ${searchBox('summarySearchInput', state.summarySearch, 'summary')}
    <div class="table-responsive">
      <table class="payroll-table">
        <thead><tr>
          <th>Route</th><th>Total Returns</th><th>Role</th><th>Name</th><th>Rate</th><th>Commission Earned</th><th>Deductions</th><th>Net Pay</th>
        </tr></thead>
        <tbody>
          ${summaryRows}
          <tr style="font-weight:700; background:#f1f5f9;">
            <td colspan="5" style="text-align:right;">Total earned by drivers</td>
            <td style="color:#15803d;">${formatKES(totalDrivers)}</td>
            <td colspan="2"></td>
          </tr>
          <tr style="font-weight:700; background:#f1f5f9;">
            <td colspan="5" style="text-align:right;">Total earned by sales people</td>
            <td style="color:#15803d;">${formatKES(totalSales)}</td>
            <td colspan="2"></td>
          </tr>
          <tr style="font-weight:700; background:#f1f5f9;">
            <td colspan="5" style="text-align:right;">Total commission earned by fixed-rate shop staff</td>
            <td style="color:#15803d;">${formatKES(totalFixed)}</td>
            <td colspan="2"></td>
          </tr>
          <tr style="font-weight:700; background:#f1f5f9;">
            <td colspan="5" style="text-align:right;">Total fixed pay (fixed-rate shop staff)</td>
            <td style="color:#15803d;">${formatKES(totalFixedPay)}</td>
            <td colspan="2"></td>
          </tr>
        </tbody>
      </table>
    </div>
    ${fixedStaffHTML()}`;

  if (searchFocusId) {
    const el = document.getElementById(searchFocusId);
    if (el) {
      el.focus();
      const end = el.value.length;
      el.setSelectionRange(end, end);
    }
  } else if (focusKey) {
    const el = section.querySelector(`[data-rk="${focusKey}"]`);
    if (el) {
      el.focus();
      if (el.select) el.select();
    }
  }
}

function salesPersonRow(person, numDays) {
  const id = escapeHtml(person.employee_id);
  let cells = '';
  for (let d = 1; d <= numDays; d++) {
    const code = person.attendance[d] || '-';
    const earned = person.daily[d]; // commission earned that day
    // fixed-rate staff: show their daily rate on present days, and any commission as "+amount"
    const fixedLine = person.fixed && code === 'P'
      ? `<div style="font-size:11px; color:#64748b;">${fmtMoney(person.rate)}</div>` : '';
    const commLine = earned
      ? `<div style="font-size:11px; font-weight:600; color:#15803d;">${person.fixed ? '+' : ''}${fmtMoney(earned)}</div>` : '';
    cells += `<td style="text-align:center;">
      <div class="att-cell code-${code}" title="${punchTitle(person.punches, d)}" data-emp="${id}" data-day="${d}">${code}</div>
      <div style="min-height:14px; margin-top:2px;">${fixedLine}${commLine}</div>
    </td>`;
  }

  // Commission staff: a % box. Fixed-rate staff: a KES-per-day box AND a commission % box.
  const rateCell = person.fixed
    ? `<td style="white-space:nowrap;">KES <input type="number" class="table-input" style="width:64px;" min="0" step="1" value="${parseFloat(person.rate)}" onchange="saveEmployeeRate('${id}', this.value, 'daily')"> <small>/day</small><br>
        + <input type="number" class="table-input" style="width:56px; margin-top:4px;" min="0" max="100" step="0.01" value="${parseFloat(person.commission_rate || 0)}" onchange="saveEmployeeRate('${id}', this.value, 'commission')"> %</td>`
    : `<td><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(person.rate)}" onchange="saveEmployeeRate('${id}', this.value, 'commission')"> %</td>`;

  const monthTotal = person.fixed ? person.fixed_pay + person.total : person.total;

  return `<tr>
    <td style="font-weight:600;">${escapeHtml(person.role || '-')}</td>
    <td style="text-align:left;">${escapeHtml(person.name)}</td>
    ${rateCell}
    ${cells}
    <td style="font-weight:700; color:#15803d; background:#dcfce7;">${formatKES(monthTotal)}</td>
  </tr>`;
}

async function saveRouteReturn(routeIdx, day, value) {
  const route = (state.salesSheet || [])[routeIdx];
  if (!route) return;

  pendingReturnSaves++;
  await apiFetch('/sales/returns', {
    method: 'POST',
    body: JSON.stringify({
      route: route.name,
      year: state.currentYear,
      month: state.currentMonth,
      day,
      amount: parseFloat(value) || 0
    })
  });
  pendingReturnSaves--;

  // Only refresh once the last pending save is done, so fast tabbing doesn't wipe typed values
  if (pendingReturnSaves > 0) return;
  await fetchPayrollForCurrentSelection();
  if (pendingReturnSaves > 0) return;
  renderPayrollTable();
}


// ==========================================================
// EDITABLE RATES + JUMP ARROWS
// ==========================================================
// Rate cell in the main table, editable in every department: commission % for commission staff,
// daily rate for everyone else (plus a commission % box for fixed-rate Sales staff).
function rateCellHTML(item, calc, isSales) {
  const id = escapeHtml(item.employee_id);
  const emp = getEmp(item.employee_id);
  if (calc.pay_type === 'commission') {
    return `<td style="background:#f1f5f9;"><input type="number" class="table-input" style="width:60px;" min="0" max="100" step="0.01" value="${parseFloat(emp ? emp.commission_rate : 0)}" onchange="saveEmployeeRate('${id}', this.value, 'commission')"> %</td>`;
  }
  const commissionBox = isSales
    ? ` + <input type="number" class="table-input" style="width:56px;" min="0" max="100" step="0.01" value="${parseFloat(emp ? emp.commission_rate : 0)}" onchange="saveEmployeeRate('${id}', this.value, 'commission')"> %`
    : '';
  return `<td style="background:#f1f5f9; white-space:nowrap;">KES <input type="number" class="table-input" style="width:70px;" min="0" step="1" value="${calc.daily_rate}" onchange="saveEmployeeRate('${id}', this.value, 'daily')"> <small>/ ${calc.paid_days}d</small>${commissionBox}</td>`;
}

// Saved on the employee, so the Employee Register shows the new rate too.
// field: 'commission' (a % of the route/shop returns) or 'daily' (KES per day)
async function saveEmployeeRate(empId, val, field) {
  const emp = state.employees.find(e => e.id === empId);
  const num = parseFloat(val);
  const isPercent = field === 'commission' || (!field && emp && emp.pay_type === 'commission');

  if (Number.isNaN(num) || num < 0 || (isPercent && num > 100)) {
    alert(isPercent ? 'Enter a commission between 0 and 100.' : 'Enter a valid daily rate.');
    renderPayrollTable(); // put the old value back
    return;
  }

  const payload = { employee_id: empId, year: state.currentYear, month: state.currentMonth, rate: num };
  if (field) payload.field = field;
  const res = await apiFetch('/employees/rate', { method: 'POST', body: JSON.stringify(payload) });
  if (res && res.success) await loadAppData(); // refreshes the register, both tables and totals
}

// One arrow at each end of the screen. Each press moves the tables a bit in the direction the arrow
// points (hold it to keep moving). The main table and the Sales route sheet move together.
function ensureJumpArrows() {
  if (document.getElementById('jumpLeftBtn')) return;

  const STEP_FRACTION = 0.5; // how far one press moves, as a fraction of the visible table width
  const MIN_STEP = 200;      // but never less than this many pixels

  const scrollBits = dir => {
    document.querySelectorAll('#tab-payroll .table-responsive').forEach(box => {
      const step = Math.max(MIN_STEP, Math.round(box.clientWidth * STEP_FRACTION));
      box.scrollBy({ left: dir * step, behavior: 'smooth' });
    });
  };

  const make = (id, side, icon, title, dir) => {
    const b = document.createElement('button');
    b.id = id;
    b.type = 'button';
    b.className = `jump-arrow jump-${side}`;
    b.title = title;
    b.innerHTML = `<i class="fa-solid ${icon}"></i>`;

    // One press = one step; holding the button keeps stepping
    let holdTimer = null, repeatTimer = null;
    const stop = () => { clearTimeout(holdTimer); clearInterval(repeatTimer); };
    b.addEventListener('pointerdown', e => {
      e.preventDefault();
      scrollBits(dir);
      holdTimer = setTimeout(() => { repeatTimer = setInterval(() => scrollBits(dir), 250); }, 400);
    });
    ['pointerup', 'pointerleave', 'pointercancel'].forEach(ev => b.addEventListener(ev, stop));

    document.body.appendChild(b);
  };

  make('jumpLeftBtn', 'left', 'fa-angles-right', 'Move right', 1);
  make('jumpRightBtn', 'right', 'fa-angles-left', 'Move left', -1);
}

function updateJumpArrows(tabName) {
  ensureJumpArrows();
  const show = tabName === 'payroll';
  document.getElementById('jumpLeftBtn').classList.toggle('show', show);
  document.getElementById('jumpRightBtn').classList.toggle('show', show);
}


// ==========================================================
// LOGIN SESSION
// ==========================================================
async function loadSession() {
  try {
    const res = await fetch(`${API_BASE}/auth/me`);
    if (res.status === 401) { window.location.href = '/login'; return; }
    const data = await res.json();
    state.currentUser = data.user;
  } catch (err) {
    console.error('Could not load session:', err);
    return;
  }
  renderSessionBar();
  // Only Administrators get the Admin Panel
  if (state.currentUser && state.currentUser.role !== 'Administrator') {
    const adminTab = document.getElementById('nav-admin');
    if (adminTab) adminTab.style.display = 'none';
  }
}

function renderSessionBar() {
  const host = document.querySelector('.header-controls');
  if (!host || !state.currentUser) return;
  let bar = document.getElementById('sessionBar');
  if (!bar) {
    bar = document.createElement('div');
    bar.id = 'sessionBar';
    bar.style.cssText = 'display:flex; align-items:center; gap:8px; color:#e2e8f0; font-size:13px; flex-wrap:wrap;';
    host.insertBefore(bar, host.firstChild);
  }
  bar.innerHTML = `
    <span><i class="fa-solid fa-circle-user"></i> ${escapeHtml(state.currentUser.username)}
      <small style="color:#94a3b8;">(${escapeHtml(state.currentUser.role)})</small></span>
    <button class="btn btn-sm btn-secondary" onclick="openChangePasswordModal()"><i class="fa-solid fa-key"></i> Password</button>
    <button class="btn btn-sm btn-secondary" onclick="logout()"><i class="fa-solid fa-right-from-bracket"></i> Log out</button>`;
}

async function logout() {
  try { await fetch(`${API_BASE}/auth/logout`, { method: 'POST' }); } catch (err) { /* leave anyway */ }
  window.location.href = '/login';
}

function openChangePasswordModal() {
  openAdminModal('Change My Password', `
    <input id="pwCurrent" type="password" placeholder="Current password" autocomplete="current-password" style="${ADMIN_INPUT_STYLE} margin-bottom:10px;">
    <input id="pwNew" type="password" placeholder="New password (8+ characters)" autocomplete="new-password" style="${ADMIN_INPUT_STYLE} margin-bottom:10px;">
    <input id="pwConfirm" type="password" placeholder="Repeat new password" autocomplete="new-password" style="${ADMIN_INPUT_STYLE} margin-bottom:14px;">
    <div style="display:flex; justify-content:flex-end; gap:8px;">
      <button onclick="closeAdminModal()" style="${ADMIN_BTN_STYLE} background:#475569;">Cancel</button>
      <button onclick="saveOwnPassword()" style="${ADMIN_BTN_STYLE} background:#1d4ed8;">Change password</button>
    </div>`);
}

async function saveOwnPassword() {
  const current = document.getElementById('pwCurrent').value;
  const next = document.getElementById('pwNew').value;
  const confirmPw = document.getElementById('pwConfirm').value;
  if (next.length < 8) { alert('The new password must be at least 8 characters.'); return; }
  if (next !== confirmPw) { alert('The two new passwords do not match.'); return; }
  const res = await apiFetch('/auth/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: current, new_password: next })
  });
  if (res && res.success) {
    closeAdminModal();
    alert('Password changed.');
  }
}


// ==========================================================
// FINGERPRINT SCANNER
// ==========================================================
// A scan marks the person Present and records sign-in (first scan) / sign-out (last scan) times.
let lastScanStamp;        // newest scan time seen, so we only refresh when something new arrives
let biometricTimer = null;

function punchTitle(punches, day) {
  const p = punches && punches[day];
  if (!p) return '';
  return `Signed in ${p.in}${p.out ? ' | Signed out ' + p.out : ''}`;
}

// A quiet fetch for background polling (no error pop-ups)
async function quietFetch(endpoint) {
  try {
    const res = await fetch(`${API_BASE}${endpoint}`);
    if (res.status === 401) { window.location.href = '/login'; return null; }
    if (!res.ok) return null;
    return await res.json();
  } catch (err) {
    return null;
  }
}

// "Scanner ID" box in the employee form: the user number the person was enrolled under on the scanner
function ensureDeviceIdField() {
  if (document.getElementById('empBiometric')) return;
  const codeInput = document.getElementById('empCode');
  const codeGroup = codeInput ? codeInput.closest('.form-group') : null;
  if (!codeGroup) return;
  const group = document.createElement('div');
  group.className = 'form-group';
  group.innerHTML = `
    <label>Scanner ID (fingerprint user number)</label>
    <input type="text" id="empBiometric" placeholder="e.g. 15 - leave blank to use the Employee ID Code" autocomplete="off">`;
  codeGroup.insertAdjacentElement('afterend', group);
}

function ensureScanFeed() {
  let feed = document.getElementById('scanFeed');
  if (feed) return feed;
  const grid = document.getElementById('categoriesGrid');
  if (!grid) return null;
  feed = document.createElement('div');
  feed.id = 'scanFeed';
  feed.className = 'panel';
  feed.style.marginTop = '24px';
  grid.insertAdjacentElement('afterend', feed);
  return feed;
}

function renderScanFeed(data) {
  const feed = ensureScanFeed();
  if (!feed) return;
  const rows = data.rows || [];
  const scanned = rows.filter(r => r.sign_in).length;

  const body = rows.length === 0
    ? `<tr><td colspan="5" style="padding:16px; color:#64748b; text-align:left;">Nobody has scanned in today yet.</td></tr>`
    : rows.map(r => `<tr>
        <td style="text-align:left; font-weight:600;">${escapeHtml(r.name)}</td>
        <td>${escapeHtml(r.category)}</td>
        <td style="color:#15803d; font-weight:600;">${r.sign_in ? escapeHtml(r.sign_in) : '-'}</td>
        <td style="color:#b45309; font-weight:600;">${r.sign_out ? escapeHtml(r.sign_out) : '-'}</td>
        <td><span class="att-cell code-${escapeHtml(r.code)}" style="width:auto; padding:0 10px; cursor:default;">${escapeHtml(r.code)}</span></td>
      </tr>`).join('');

  feed.innerHTML = `
    <h3 style="margin:0 0 4px;"><i class="fa-solid fa-fingerprint"></i> Today's Attendance (fingerprint scans)</h3>
    <p style="font-size:13px; color:#64748b; margin:0 0 12px;">${escapeHtml(data.date)} &middot; ${scanned} signed in. Updates by itself when someone scans.</p>
    <div class="table-responsive" style="max-height:340px; overflow-y:auto;">
      <table class="payroll-table">
        <thead><tr><th>Employee</th><th>Department</th><th>Signed in</th><th>Signed out</th><th>Status</th></tr></thead>
        <tbody>${body}</tbody>
      </table>
    </div>`;
}

function isUserEditing() {
  if (document.getElementById('employeeModal')?.classList.contains('active')) return true;
  if (document.getElementById('adminModalOverlay')) return true;
  const a = document.activeElement;
  return !!(a && ['INPUT', 'SELECT', 'TEXTAREA'].includes(a.tagName));
}

async function refreshScanFeed() {
  const data = await quietFetch('/biometric/today');
  if (!data) return;
  renderScanFeed(data);

  if (lastScanStamp === undefined) { lastScanStamp = data.latest; return; } // first load
  if (data.latest === lastScanStamp) return;

  // Someone scanned: refresh the tables, but never while the user is typing in a box
  if (isUserEditing()) return; // try again on the next poll
  lastScanStamp = data.latest;
  await refreshCurrentView();
}

function startBiometricPolling() {
  if (biometricTimer) return;
  biometricTimer = setInterval(() => { if (!document.hidden) refreshScanFeed(); }, 15000);
}

// Admin Panel -> Fingerprint Scanner card
function addBiometricAdminCard() {
  if (document.getElementById('biometricCard')) return;
  const firstCard = document.querySelector('#tab-admin .summary-card');
  if (!firstCard || !firstCard.parentElement) return;
  const card = document.createElement('div');
  card.className = 'summary-card';
  card.id = 'biometricCard';
  card.innerHTML = `
    <h3><i class="fa-solid fa-fingerprint"></i> Fingerprint Scanner</h3>
    <p style="color:#64748b; font-size:13px; margin: 10px 0;">Connect a scanner so a scan marks the employee Present and records sign-in and sign-out times.</p>
    <button class="btn btn-primary btn-sm" onclick="showBiometricSetup()">Setup Details</button>`;
  firstCard.parentElement.appendChild(card);
}

async function showBiometricSetup() {
  openAdminModal('Fingerprint Scanner Setup', '<p>Loading...</p>');
  const info = await apiFetch('/biometric/setup-info');
  if (!info) {
    setAdminModalBody('<p>Could not load the scanner details.</p>');
    return;
  }
  const code = text => `<code style="background:#0f172a; padding:2px 8px; border-radius:6px; user-select:all;">${escapeHtml(text)}</code>`;
  const devices = info.devices.length
    ? info.devices.map(d => `<li>${code(d.serial)} <small style="color:#94a3b8;">${d.last_seen ? 'last contact ' + escapeHtml(d.last_seen) : 'not connected yet'}</small></li>`).join('')
    : '<li style="color:#94a3b8;">No scanner has connected yet. The first one to connect is registered automatically.</li>';

  setAdminModalBody(`
    <h4 style="margin:0 0 6px;">ZKTeco-type scanners (push / ADMS / cloud server)</h4>
    <p style="font-size:13px; color:#cbd5e1; margin:0 0 6px;">On the scanner, open the Cloud Server / ADMS settings and enter:</p>
    <ul style="font-size:13px; color:#cbd5e1; margin:0 0 14px 18px; line-height:1.8;">
      <li>Server address: ${code(info.lan_ip)}</li>
      <li>Server port: ${code(info.port)}</li>
      <li>Enable the cloud server / ADMS option</li>
    </ul>
    <h4 style="margin:0 0 6px;">Other scanners (web hook)</h4>
    <p style="font-size:13px; color:#cbd5e1; margin:0 0 6px;">POST to ${code(info.punch_url)} with the header ${code('X-Device-Key: ' + info.api_key)} and JSON like ${code('{"employee_id":"15","timestamp":"2026-11-23 06:28:10"}')}.</p>
    <h4 style="margin:14px 0 6px;">Registered scanners</h4>
    <ul style="font-size:13px; margin:0 0 14px 18px; line-height:1.8;">${devices}</ul>
    <p style="font-size:12px; color:#94a3b8; margin:0;">Each employee is matched by the Scanner ID in the Employee Register (or by the Employee ID Code if no Scanner ID is set). Keep the device key private.</p>`);
}