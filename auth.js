// Login helpers for the main app (loaded automatically by app.py; no index.html change needed).
(function () {
  'use strict';

  // --- If the session expires, any API call sends the user back to the login page ---
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async function (...args) {
    const res = await nativeFetch(...args);
    const first = args[0];
    const url = typeof first === 'string' ? first : (first && first.url) || '';
    if (res.status === 401 && !url.includes('/api/auth/')) {
      location.href = '/login';
      return new Promise(() => {}); // stop the caller from showing an error while we redirect
    }
    return res;
  };

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  const INPUT = 'width:100%; padding:8px 10px; border-radius:8px; border:1px solid #475569; background:#0f172a; color:#f1f5f9; font:inherit; box-sizing:border-box;';
  const BTN = 'padding:8px 14px; border:none; border-radius:8px; cursor:pointer; font:inherit; font-weight:600; color:#fff;';
  const BAR_BTN = 'padding:7px 11px; border:1px solid rgba(148,163,184,0.45); border-radius:8px; background:rgba(15,23,42,0.5); color:#e2e8f0; cursor:pointer; font:inherit; font-size:13px; white-space:nowrap;';

  let me = null;

  async function api(path, options = {}) {
    const res = await nativeFetch('/api/auth' + path, {
      headers: { 'Content-Type': 'application/json' },
      ...options
    });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (res.status === 401) { location.href = '/login'; return new Promise(() => {}); }
    if (!res.ok) throw new Error(data.error || 'Request failed');
    return data;
  }

  // --- Small modal ---
  function closeModal() {
    const el = document.getElementById('authModal');
    if (el) el.remove();
  }

  function openModal(title, bodyHTML) {
    closeModal();
    const overlay = document.createElement('div');
    overlay.id = 'authModal';
    overlay.style.cssText = 'position:fixed; inset:0; background:rgba(0,0,0,0.65); display:flex; align-items:center; justify-content:center; z-index:10000; padding:16px;';
    overlay.innerHTML = `
      <div style="background:#1e293b; color:#f1f5f9; border-radius:14px; width:100%; max-width:680px; max-height:88vh; overflow:auto; padding:24px; box-shadow:0 20px 50px rgba(0,0,0,0.5); font-family:inherit;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
          <h3 style="margin:0;">${title}</h3>
          <button data-act="close" aria-label="Close" style="background:none; border:none; color:#94a3b8; font-size:26px; cursor:pointer; line-height:1;">&times;</button>
        </div>
        <div id="authModalBody">${bodyHTML}</div>
      </div>`;
    overlay.addEventListener('click', e => {
      if (e.target === overlay || (e.target.closest && e.target.closest('[data-act="close"]'))) closeModal();
    });
    document.body.appendChild(overlay);
    return overlay;
  }

  function setMessage(text, isError) {
    const el = document.getElementById('authMsg');
    if (!el) return;
    el.textContent = text || '';
    el.style.color = isError ? '#fca5a5' : '#86efac';
    el.style.display = text ? 'block' : 'none';
  }

  // --- Manage logins (Administrator only) ---
  async function openLogins() {
    openModal('Logins', '<p>Loading...</p>');
    await renderLogins();
  }

  async function renderLogins(message, isError) {
    let data;
    try {
      data = await api('/logins');
    } catch (err) {
      const body = document.getElementById('authModalBody');
      if (body) body.innerHTML = `<p style="color:#fca5a5;">${esc(err.message)}</p>`;
      return;
    }

    const roles = ['Administrator', 'Payroll Staff', 'Management'];
    const roleOptions = selected => roles.map(r => `<option value="${r}" ${r === selected ? 'selected' : ''}>${r}</option>`).join('');

    const rows = data.logins.map(u => {
      const isMe = u.id === me.id;
      return `<tr data-id="${u.id}">
        <td style="padding:8px 6px;">
          <strong>${esc(u.username)}</strong>${isMe ? ' <small style="color:#94a3b8;">(you)</small>' : ''}
          <div style="font-size:11px; color:#94a3b8;">Last login: ${esc(u.last_login || 'never')}</div>
        </td>
        <td style="padding:8px 6px;"><select data-act="role" style="${INPUT}">${roleOptions(u.role)}</select></td>
        <td style="padding:8px 6px; white-space:nowrap;">
          <input data-field="pw" type="password" placeholder="New password" autocomplete="new-password" style="${INPUT} width:130px;">
          <button data-act="setpw" style="${BTN} background:#1d4ed8; padding:8px 10px;">Set</button>
        </td>
        <td style="padding:8px 6px; text-align:right;">
          <button data-act="delete" data-name="${esc(u.username)}" ${isMe ? 'disabled title="You cannot delete the login you are using"' : ''}
            style="${BTN} background:#b91c1c; ${isMe ? 'opacity:0.4; cursor:not-allowed;' : ''}">Delete</button>
        </td>
      </tr>`;
    }).join('');

    const addForm = data.slots_left > 0 ? `
      <h4 style="margin:18px 0 8px;">Add a login</h4>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <input id="newLoginUser" placeholder="Username" autocomplete="off" style="${INPUT} flex:2; min-width:130px;">
        <input id="newLoginPass" type="password" placeholder="Password (min 8)" autocomplete="new-password" style="${INPUT} flex:2; min-width:130px;">
        <select id="newLoginRole" style="${INPUT} flex:1; min-width:120px;">${roleOptions('Payroll Staff')}</select>
        <button data-act="add" style="${BTN} background:#1d4ed8;">Add</button>
      </div>` : `
      <p style="margin:18px 0 0; padding:10px 12px; border-radius:8px; background:rgba(251,191,36,0.12); color:#fde68a; font-size:13px;">
        All ${data.max_logins} logins are in use. Delete one to add another.
      </p>`;

    document.getElementById('authModalBody').innerHTML = `
      <p style="margin:0 0 12px; color:#94a3b8; font-size:13px;">
        ${data.logins.length} of ${data.max_logins} logins in use. Passwords are stored encrypted and cannot be viewed, only reset.
      </p>
      <div id="authMsg" style="display:none; margin-bottom:10px; font-size:13px;"></div>
      <table style="width:100%; border-collapse:collapse;">
        <thead><tr style="text-align:left; color:#94a3b8; font-size:12px;">
          <th style="padding:6px;">User</th><th style="padding:6px;">Role</th><th style="padding:6px;">Reset password</th><th></th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${addForm}`;
    if (message) setMessage(message, isError);
  }

  async function onLoginsClick(e) {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act;
    const row = btn.closest('tr');
    const id = row ? row.dataset.id : null;

    try {
      if (act === 'add') {
        const username = document.getElementById('newLoginUser').value.trim();
        const password = document.getElementById('newLoginPass').value;
        const role = document.getElementById('newLoginRole').value;
        const res = await api('/logins', { method: 'POST', body: JSON.stringify({ username, password, role }) });
        await renderLogins(res.message, false);
      } else if (act === 'setpw') {
        const pw = row.querySelector('[data-field="pw"]').value;
        if (!pw) { setMessage('Type the new password first.', true); return; }
        const res = await api(`/logins/${id}`, { method: 'PUT', body: JSON.stringify({ password: pw }) });
        await renderLogins(res.message, false);
      } else if (act === 'delete') {
        if (!confirm(`Delete the login "${btn.dataset.name}"? They will no longer be able to sign in.`)) return;
        const res = await api(`/logins/${id}`, { method: 'DELETE' });
        await renderLogins(res.message, false);
      }
    } catch (err) {
      setMessage(err.message, true);
    }
  }

  async function onLoginsChange(e) {
    if (e.target.dataset.act !== 'role') return;
    const id = e.target.closest('tr').dataset.id;
    try {
      const res = await api(`/logins/${id}`, { method: 'PUT', body: JSON.stringify({ role: e.target.value }) });
      await renderLogins(res.message, false);
    } catch (err) {
      await renderLogins(err.message, true); // reload so the dropdown shows what is really saved
    }
  }

  // --- Change my own password ---
  function openChangePassword() {
    const overlay = openModal('Change my password', `
      <div id="authMsg" style="display:none; margin-bottom:10px; font-size:13px;"></div>
      <label style="display:block; margin-bottom:10px;">Current password
        <input id="pwCurrent" type="password" autocomplete="current-password" style="${INPUT}"></label>
      <label style="display:block; margin-bottom:10px;">New password (at least 8 characters)
        <input id="pwNew" type="password" autocomplete="new-password" style="${INPUT}"></label>
      <label style="display:block; margin-bottom:16px;">Confirm new password
        <input id="pwNew2" type="password" autocomplete="new-password" style="${INPUT}"></label>
      <div style="display:flex; justify-content:flex-end; gap:8px;">
        <button data-act="close" style="${BTN} background:#475569;">Cancel</button>
        <button id="pwSave" style="${BTN} background:#1d4ed8;">Change password</button>
      </div>`);

    overlay.querySelector('#pwSave').addEventListener('click', async () => {
      const current = document.getElementById('pwCurrent').value;
      const next = document.getElementById('pwNew').value;
      if (next !== document.getElementById('pwNew2').value) { setMessage('The new passwords do not match.', true); return; }
      try {
        const res = await api('/password', { method: 'POST', body: JSON.stringify({ current_password: current, new_password: next }) });
        setMessage(res.message, false);
        ['pwCurrent', 'pwNew', 'pwNew2'].forEach(id => { document.getElementById(id).value = ''; });
      } catch (err) {
        setMessage(err.message, true);
      }
    });
  }

  async function logout() {
    try { await nativeFetch('/api/auth/logout', { method: 'POST' }); } catch (_) {}
    location.href = '/login';
  }

  // --- Header: who is signed in + buttons ---
  function buildUserBar() {
    const host = document.querySelector('.header-controls') || document.body;
    const bar = document.createElement('div');
    bar.id = 'authBar';
    bar.style.cssText = 'display:flex; align-items:center; gap:8px; margin-left:12px; flex-wrap:wrap;';
    if (host === document.body) bar.style.cssText += 'position:fixed; top:10px; right:12px; z-index:9000;';

    bar.innerHTML = `
      <span style="color:#e2e8f0; font-size:13px; white-space:nowrap;">
        <i class="fa-solid fa-circle-user"></i> ${esc(me.username)} <small style="color:#94a3b8;">(${esc(me.role)})</small>
      </span>
      ${me.role === 'Administrator' ? `<button id="authLoginsBtn" style="${BAR_BTN}" title="Manage the logins (max 5)"><i class="fa-solid fa-users-gear"></i> Logins</button>` : ''}
      <button id="authPwdBtn" style="${BAR_BTN}" title="Change my password"><i class="fa-solid fa-key"></i></button>
      <button id="authLogoutBtn" style="${BAR_BTN}" title="Sign out"><i class="fa-solid fa-right-from-bracket"></i> Logout</button>`;
    host.appendChild(bar);

    const loginsBtn = document.getElementById('authLoginsBtn');
    if (loginsBtn) loginsBtn.addEventListener('click', openLogins);
    document.getElementById('authPwdBtn').addEventListener('click', openChangePassword);
    document.getElementById('authLogoutBtn').addEventListener('click', logout);

    // Only Administrators can use the Admin Panel, so hide its tab for everyone else
    if (me.role !== 'Administrator') {
      const nav = document.getElementById('nav-admin');
      if (nav) nav.style.display = 'none';
    }
  }

  document.addEventListener('click', e => {
    const body = document.getElementById('authModalBody');
    if (body && body.querySelector('[data-field="pw"]') && body.contains(e.target)) onLoginsClick(e);
  });
  document.addEventListener('change', e => {
    const body = document.getElementById('authModalBody');
    if (body && body.querySelector('[data-field="pw"]') && body.contains(e.target)) onLoginsChange(e);
  });

  async function init() {
    try {
      const status = await api('/status');
      if (!status.authenticated) { location.href = '/login'; return; }
      me = status.user;
      buildUserBar();
    } catch (err) {
      console.error('Auth check failed:', err);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();