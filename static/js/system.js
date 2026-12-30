// ============================================================
// SYSTEM — runs the site itself (system.html, User.is_admin only).
// Running one organization is admin.js. Someone who does both switches
// between the two pages; nothing here depends on their current organization.
// ============================================================
const SYSTEM_SECTIONS = {
  orgs: loadOrganizations,
  people: loadPeople,
  nets: loadReassignTab,
  site: () => loadSettings('site'),
  email: () => loadSettings('email'),
  captcha: () => loadSettings('captcha'),
  push: () => loadSettings('push'),
  netrepo: () => { loadSettings('netrepo'); loadNetRepoStatus(); },
  branding: () => loadAdminBranding(),
  announce: loadAnnouncements,
  dbstats: loadDbStats,
};

function showSystemSection() {
  let name = window.location.hash.slice(1);
  if (!Object.hasOwn(SYSTEM_SECTIONS, name)) name = 'orgs';
  for (const key of Object.keys(SYSTEM_SECTIONS)) {
    document.getElementById('sys-' + key).style.display = key === name ? '' : 'none';
    document.getElementById('sys-nav-' + key).classList.toggle('active', key === name);
  }
  document.getElementById('sys-title').textContent = document.getElementById('sys-nav-' + name).textContent;
  closeSidebar();
  SYSTEM_SECTIONS[name]();
}

async function initSystemPage() {
  if (!token) { window.location.href = '/'; return; }
  currentUser = await resolveCurrentUserOffline();
  if (!currentUser || !currentUser.is_admin) { window.location.href = '/'; return; }
  syncThemeFromUser(currentUser);
  document.getElementById('sidebar-callsign').textContent = currentUser.callsign;
  await loadBranding();
  syncLangFromUser(currentUser);   // fire-and-forget; non-blocking
  apiFetch('/orgs/mine').then(mine => {
    document.getElementById('nav-nets').style.display = mine.length ? '' : 'none';
  }).catch(() => {});
  window.addEventListener('hashchange', showSystemSection);
  showSystemSection();
}

// ============================================================
// ORGANIZATIONS
// ============================================================
let _organizations = [];

async function loadOrganizations() {
  try { _organizations = await apiFetch('/admin/organizations'); }
  catch (e) { toast(e.message, 'error'); return; }
  loadAttention();   // fire-and-forget; non-blocking

  const waiting = _organizations.filter(o => o.needs_admin && o.founder_id);
  document.getElementById('sys-new-orgs').innerHTML = waiting.map(o => {
    const site = o.website_url && safeHttpUrl(o.website_url)
      ? `<a href="${esc(o.website_url)}" target="_blank" rel="noopener noreferrer" style="color:var(--lc-blue)">${esc(o.website_url)}</a>` : '';
    return `
      <div style="display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--border);flex-wrap:wrap">
        <div style="flex:1;min-width:220px">
          <strong>${esc(o.name)}</strong> ${site}
          <div class="text-muted" style="font-size:12px">${t('Asked for by')} ${esc(o.founder_callsign)}, ${esc(o.founder_name)} (${esc(o.founder_email)}), ${fmt(o.created_at)}</div>
        </div>
        <button class="btn btn-primary btn-sm" onclick="approveOrganization(${o.id}, this)">✓ ${t('Approve')}</button>
        <button class="btn btn-danger btn-sm" onclick="deleteOrganization(${o.id})">✕ ${t('Reject')}</button>
      </div>`;
  }).join('') || `<p class="text-muted" style="font-size:13px">${t('Nothing is waiting.')}</p>`;

  document.getElementById('sys-orgs-empty').style.display = _organizations.length ? 'none' : '';
  document.getElementById('sys-orgs-tbody').innerHTML = _organizations.map(o => `
    <tr>
      <td>${esc(o.name)}${o.needs_admin ? ` <span class="badge badge-orange">${o.founder_id ? t('Waiting') : t('No admin')}</span>` : ''}
        <div class="text-muted mono" style="font-size:11px">${esc(o.slug)}</div></td>
      <td>${o.member_count}</td>
      <td>${o.pending_count}</td>
      <td>${o.net_count}</td>
      <td><span class="badge ${o.registration_open ? 'badge-green' : 'badge-gray'}">${o.registration_open ? t('Open') : t('Invite-Only')}</span></td>
      <td class="text-muted" style="font-size:12px">${fmt(o.created_at)}</td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteOrganization(${o.id})" ${o.net_count ? `disabled title="${t('Move or delete its nets first')}"` : ''}>${t('Delete')}</button></td>
    </tr>`).join('');
}

// Everything the settings check found, plus organizations nobody can run.
async function loadAttention() {
  let items = [];
  try {
    const { notices } = await apiFetch('/admin/settings');
    items = notices.filter(n => n.level === 'warning').map(n => `<a href="#${esc(n.group)}" style="color:inherit">${esc(t(n.message))}</a>`);
  } catch { /* the rest of the page still works */ }
  for (const o of _organizations.filter(x => x.needs_admin && !x.founder_id)) {
    items.push(`<strong>${esc(o.name)}</strong> ${t("has no admin, so nobody can approve its members. Make someone its admin on the People page.")}`);
  }
  document.getElementById('sys-attention').style.display = items.length ? '' : 'none';
  document.getElementById('sys-attention-list').innerHTML = items.map(i => `<div style="padding:6px 0;font-size:13px">⚠️ ${i}</div>`).join('');
}

async function approveOrganization(orgId, btn) {
  btnLoading(btn, true);
  try {
    await apiFetch(`/admin/organizations/${orgId}/approve`, { method: 'PATCH' });
    toast(t('Organization approved'), 'success');
    loadOrganizations();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

async function deleteOrganization(orgId) {
  const org = _organizations.find(o => o.id === orgId);
  const question = `${t('Delete')} ${org.name}?\n\n${t("Nobody's account is deleted. Members switch to another organization they belong to, or are asked to choose one.")}`;
  if (!confirm(question)) return;
  try {
    const result = await apiFetch(`/admin/organizations/${orgId}`, { method: 'DELETE' });
    const left = result.left_without_org;
    toast(left.length ? `${t('Organization deleted. Now without an organization:')} ${left.join(', ')}` : t('Organization deleted'), 'success');
    loadOrganizations();
  } catch (e) { toast(e.message, 'error'); }
}

// ============================================================
// SETTINGS — drawn from what GET /admin/settings describes
// (settings_store.py), so a new setting needs no change here.
// ============================================================
let _settings = [];

async function loadSettings(group) {
  try { applySettings(await apiFetch('/admin/settings'), group); }
  catch (e) { toast(e.message, 'error'); }
}

function applySettings(data, group) {
  _settings = data.settings;
  document.querySelector(`.sys-notices[data-group="${group}"]`).innerHTML = data.notices.filter(n => n.group === group).map(n => `
    <div style="border:1px solid var(${n.level === 'warning' ? '--lc-orange' : '--border'});border-radius:6px;padding:8px 12px;margin-bottom:10px;font-size:13px">
      ${n.level === 'warning' ? '⚠️' : 'ℹ️'} ${esc(t(n.message))}
    </div>`).join('');
  document.querySelector(`.sys-form[data-group="${group}"]`).innerHTML = _settings.filter(s => s.group === group).map(settingField).join('');
  if (group === 'captcha') showCaptchaFields();
}

function settingField(s) {
  const id = 'set-' + s.key;
  const help = s.help ? `<div class="text-muted" style="font-size:11px;margin-top:4px">${esc(t(s.help))}</div>` : '';
  const source = s.source === 'env' ? ` <span class="text-muted" style="font-size:11px;font-weight:normal">${t('from the .env file')}</span>` : '';
  if (s.kind === 'bool') {
    return `<div class="form-group" id="row-${s.key}"><label style="display:flex;align-items:center;gap:8px;cursor:pointer">
      <input type="checkbox" id="${id}" style="width:auto" ${s.value ? 'checked' : ''} /> <span>${esc(t(s.label))}</span>${source}</label>${help}</div>`;
  }
  let input;
  if (s.kind === 'choice') {
    input = `<select class="form-control" id="${id}" onchange="showCaptchaFields()">${s.choices.map(c =>
      `<option value="${esc(c.value)}" ${c.value === s.value ? 'selected' : ''}>${esc(t(c.label))}</option>`).join('')}</select>`;
  } else if (s.kind === 'password') {
    input = `<div style="display:flex;gap:8px">
      <input class="form-control mono" type="password" id="${id}" autocomplete="new-password" placeholder="${s.is_set ? t('Saved. Leave empty to keep it.') : t('Not set')}" style="flex:1" />
      ${s.is_set && s.source === 'saved' ? `<button class="btn btn-ghost btn-sm" onclick="clearSecret('${s.key}', '${s.group}')">${t('Forget')}</button>` : ''}</div>`;
  } else {
    const type = { int: 'number', email: 'email', url: 'url' }[s.kind] || 'text';
    input = `<input class="form-control" type="${type}" id="${id}" value="${esc(String(s.value ?? ''))}" />`;
  }
  return `<div class="form-group" id="row-${s.key}"><label for="${id}">${esc(t(s.label))}${source}</label>${input}${help}</div>`;
}

// Only the chosen provider's keys are worth showing, or ones already filled in.
function showCaptchaFields() {
  const select = document.getElementById('set-CAPTCHA_PROVIDER');
  if (!select) return;
  for (const provider of ['turnstile', 'recaptcha']) {
    const rows = _settings.filter(s => s.key.startsWith(provider.toUpperCase() + '_'));
    const show = select.value === provider || rows.some(s => s.is_set);
    rows.forEach(s => { document.getElementById('row-' + s.key).style.display = show ? '' : 'none'; });
  }
}

async function saveSettings(group, btn) {
  const values = {};
  for (const s of _settings.filter(x => x.group === group)) {
    const el = document.getElementById('set-' + s.key);
    const value = s.kind === 'bool' ? el.checked : el.value.trim();
    // Only what changed: the rest may still belong to .env.
    if (s.kind === 'password' ? value : String(value) !== String(s.value ?? '')) values[s.key] = value;
  }
  if (!Object.keys(values).length) return toast(t('Nothing has changed'));
  btnLoading(btn, true);
  try {
    applySettings(await apiFetch('/admin/settings', { method: 'PUT', body: JSON.stringify({ values }) }), group);
    toast(t('Settings saved'), 'success');
    if (group === 'netrepo') loadNetRepoStatus();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

async function clearSecret(key, group) {
  if (!confirm(t('Forget this saved value? If the .env file has one, that one is used instead.'))) return;
  try {
    applySettings(await apiFetch('/admin/settings/clear-secret', { method: 'POST', body: JSON.stringify({ key }) }), group);
    toast(t('Forgotten'));
  } catch (e) { toast(e.message, 'error'); }
}

async function sendTestEmail(btn) {
  btnLoading(btn, true);
  try {
    const result = await apiFetch('/admin/settings/test-email', { method: 'POST' });
    toast(result.message, result.ok ? 'success' : 'error');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

async function createPushKeys(btn) {
  const replace = _settings.some(s => s.key === 'VAPID_PRIVATE_KEY' && s.is_set);
  if (replace && !confirm(t('Replace the current keys? Everyone who turned notifications on will have to turn them on again.'))) return;
  btnLoading(btn, true);
  try {
    applySettings(await apiFetch('/admin/settings/push-keys', { method: 'POST', body: JSON.stringify({ replace }) }), 'push');
    toast(t('New keys are in use'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

// ============================================================
// PEOPLE — every account on the site
// ============================================================
function loadPeople() {
  loadAccounts();
  loadReassignTab();
  loadAddOperatorOrgPicker();
}

let _accounts = [];

async function loadAccounts() {
  let users;
  try { users = await apiFetch('/admin/users'); }
  catch (e) { toast(e.message, 'error'); return; }
  _accounts = users;

  document.getElementById('admin-pending-list').innerHTML = users.filter(u => !u.is_active).map(u => `
    <div style="display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--border);flex-wrap:wrap">
      <span class="callsign">${esc(u.callsign)}</span>
      <span>${esc(u.name)}</span>
      <span class="text-muted" style="font-size:12px">${esc(u.email)}</span>
      ${u.email_verified
        ? `<span class="badge badge-green" title="${t('Email address confirmed by the user')}">✓ ${t('Verified')}</span>`
        : `<span class="badge badge-gray" title="${t('User has not yet clicked the verification link in their email')}">${t('Unverified')}</span>`}
      <span class="text-muted" style="font-size:12px">${u.org_name ? `${t('Org:')} ${esc(u.org_name)}` : t('No organization')}</span>
      <div style="margin-left:auto;display:flex;gap:6px">
        <button class="btn btn-primary btn-sm" onclick="adminApprove(${u.id}, this)">✓ ${t('Approve')}</button>
        <button class="btn btn-danger btn-sm" onclick="adminReject(${u.id}, '${esc(u.callsign)}')">✕ ${t('Reject')}</button>
      </div>
    </div>`).join('') || `<p class="text-muted" style="font-size:13px">${t('Every account is active.')}</p>`;

  document.getElementById('admin-users-empty').style.display = users.length ? 'none' : '';
  document.getElementById('admin-users-tbody').innerHTML = users.map(u => {
    const notify = u.is_admin
      ? `<button class="btn btn-sm ${u.notify_new_registrations ? 'btn-primary' : 'btn-ghost'}" style="font-size:12px;padding:3px 8px"
           title="${t('Email when a new organization is waiting for approval')}" onclick="adminToggleNotify(${u.id})">
           ${u.notify_new_registrations ? '📧 ' + t('On') : '✉ ' + t('Off')}</button>`
      : '<span class="text-muted" style="font-size:11px">—</span>';
    const actions = u.id === currentUser.id
      ? `<span class="text-muted" style="font-size:11px">${t('you')}</span>`
      : `<div style="display:flex;gap:4px;flex-wrap:wrap">
          <button class="btn btn-ghost btn-sm" onclick="editAccount(${u.id})">${t('Edit')}</button>
          ${u.is_active ? `<button class="btn btn-ghost btn-sm" onclick="adminDeactivate(${u.id})">${t('Deactivate')}</button>` : ''}
          ${u.is_admin
            ? `<button class="btn btn-ghost btn-sm" onclick="adminRemoveAdmin(${u.id})">${t('Remove System Admin')}</button>`
            : `<button class="btn btn-ghost btn-sm" onclick="adminMakeAdmin(${u.id})">${t('Make System Admin')}</button>`}
          <button class="btn btn-danger btn-sm" onclick="adminDelete(${u.id})">${t('Delete')}</button>
        </div>`;
    return `<tr>
      <td><span class="callsign">${esc(u.callsign)}</span></td>
      <td>${esc(u.name)}</td>
      <td class="text-muted" style="font-size:12px">${esc(u.email)}</td>
      <td>${u.org_name ? esc(u.org_name) : '<span class="text-muted">—</span>'}</td>
      <td>${u.is_active ? `<span class="badge badge-green">${t('Active')}</span>` : `<span class="badge badge-gray">${t('Pending')}</span>`}
        ${u.is_admin ? `<span class="badge badge-blue">${t('System Admin')}</span>` : ''}</td>
      <td style="text-align:center">${notify}</td>
      <td class="text-muted" style="font-size:12px">${fmt(u.created_at)}</td>
      <td>${actions}</td>
    </tr>`;
  }).join('');
}

// Creates an account in any organization, or founds a new one with it.
async function addPerson(btn) {
  const field = id => document.getElementById('addop-' + id);
  const body = {
    callsign: field('callsign').value.trim().toUpperCase(),
    name: field('name').value.trim(),
    email: field('email').value.trim(),
    gmrs_callsign: field('gmrs').value.trim().toUpperCase() || null,
    role: field('role').value,
  };
  if (!body.callsign || !body.name || !body.email) return toast(t('Fill in callsign, name, and email'), 'error');
  if (field('org-select').value === '__new__') {
    body.org_name = field('neworg-name').value.trim();
    body.org_website_url = field('neworg-website').value.trim();
    if (!body.org_name || !body.org_website_url) return toast(t('New organization needs a name and a website URL'), 'error');
  } else {
    body.org_id = Number(field('org-select').value);
  }
  btnLoading(btn, true);
  try {
    const result = await apiFetch('/admin/users', { method: 'POST', body: JSON.stringify(body) });
    toast(`${body.callsign} ${t('added to')} ${result.org_name} — ${t("they'll receive an email to set their password")}`, 'success');
    ['callsign', 'name', 'email', 'gmrs', 'neworg-name', 'neworg-website'].forEach(id => { field(id).value = ''; });
    field('role').value = 'member';
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

async function loadAddOperatorOrgPicker() {
  let orgs = [];
  try { orgs = await apiFetch('/admin/organizations'); } catch (e) { toast(e.message, 'error'); }
  const orgOptions = orgs.map(o => `<option value="${o.id}">${esc(o.name)}</option>`).join('');
  const select = document.getElementById('addop-org-select');
  select.innerHTML = orgOptions + `<option value="__new__">${t('+ Create New Organization')}</option>`;
  onAddOpOrgChange();
}

function onAddOpOrgChange() {
  const isNew = document.getElementById('addop-org-select').value === '__new__';
  document.getElementById('addop-neworg-fields').style.display = isNew ? '' : 'none';
  // A brand new org always needs an admin (server-side enforced too, same
  // rule self-registration already applies to a founder) -- the role
  // picker only matters when joining an org that already has one.
  const roleSelect = document.getElementById('addop-role');
  roleSelect.disabled = isNew;
  if (isNew) roleSelect.value = 'admin';
}

async function adminToggleNotify(userId) {
  try {
    await apiFetch(`/admin/users/${userId}/notify`, { method: 'PATCH' });
    loadPeople();
  } catch (e) { toast(e.message, 'error'); }
}

async function adminApprove(userId, btn) {
  btnLoading(btn, true);
  try {
    await apiFetch(`/admin/users/${userId}/approve`, { method: 'PATCH' });
    toast(t('Operator approved'), 'success');
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

// Two accounts can look alike, so every question says which one it's about.
function confirmAbout(userId, question) {
  const u = _accounts.find(a => a.id === userId);
  return confirm(u ? `${u.callsign}, ${u.name} (${u.email})\n\n${question}` : question);
}

function editAccount(userId) {
  const u = _accounts.find(a => a.id === userId);
  if (!u) return;
  document.getElementById('edit-account-modal')?.remove();
  const modal = document.createElement('div');
  modal.id = 'edit-account-modal';
  modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:1000;display:flex;align-items:center;justify-content:center;padding:20px';
  modal.innerHTML = `
    <form role="dialog" aria-modal="true" aria-labelledby="edit-account-title"
      style="background:var(--surface);border:2px solid var(--lc-orange);border-radius:10px;padding:24px;max-width:440px;width:100%;max-height:100%;overflow:auto">
      <h3 id="edit-account-title" style="margin:0 0 14px;color:var(--lc-orange)">${t('Edit Account')}: ${esc(u.callsign)}</h3>
      <div class="form-group"><label for="edit-account-callsign">${t('Callsign')}</label>
        <input type="text" class="form-control" id="edit-account-callsign" maxlength="12" required autocomplete="off" style="text-transform:uppercase" value="${esc(u.callsign)}"></div>
      <div class="form-group"><label for="edit-account-name">${t('Name')}</label>
        <input type="text" class="form-control" id="edit-account-name" maxlength="100" required autocomplete="off" value="${esc(u.name)}"></div>
      <div class="form-group"><label for="edit-account-email">${t('Email')}</label>
        <input class="form-control" id="edit-account-email" type="email" required autocomplete="off" value="${esc(u.email)}"></div>
      <p style="margin:0 0 14px;font-size:12px;color:var(--text-muted)">${t("A new email address is sent a link, and has to be confirmed before their next sign-in. Nets and check-ins already logged don't change.")}</p>
      <div style="display:flex;gap:8px;justify-content:flex-end">
        <button type="button" class="btn btn-ghost" onclick="document.getElementById('edit-account-modal').remove()">${t('Cancel')}</button>
        <button type="submit" class="btn btn-primary">${t('Save')}</button>
      </div>
    </form>`;
  modal.addEventListener('keydown', e => { if (e.key === 'Escape') modal.remove(); });
  modal.querySelector('form').addEventListener('submit', e => { e.preventDefault(); saveAccount(u, e.submitter || modal.querySelector('[type=submit]')); });
  document.body.appendChild(modal);
  document.getElementById('edit-account-callsign').focus();
}

async function saveAccount(u, btn) {
  const now = {
    callsign: document.getElementById('edit-account-callsign').value.trim().toUpperCase(),
    name: document.getElementById('edit-account-name').value.trim(),
    email: document.getElementById('edit-account-email').value.trim(),
  };
  const changes = Object.fromEntries(Object.entries(now).filter(([field, value]) => value !== u[field]));
  const close = () => document.getElementById('edit-account-modal')?.remove();
  if (!Object.keys(changes).length) return close();
  btnLoading(btn, true);
  try {
    const saved = await apiFetch(`/admin/users/${u.id}`, { method: 'PATCH', body: JSON.stringify(changes) });
    close();
    toast(saved.email !== u.email && !saved.email_verified
      ? `${t('Saved. A link to confirm the address was sent to')} ${saved.email}` : t('Account saved'), 'success');
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

async function adminDeactivate(userId) {
  if (!confirmAbout(userId, t('Deactivate this account? They will no longer be able to log in.'))) return;
  try {
    await apiFetch(`/admin/users/${userId}/deactivate`, { method: 'PATCH' });
    toast(t('Account deactivated'));
    loadPeople();
  } catch (e) { toast(e.message, 'error'); }
}

async function adminMakeAdmin(userId) {
  if (!confirmAbout(userId, t("Make this person a system admin? They'll be able to run the whole site."))) return;
  try {
    await apiFetch(`/admin/users/${userId}/make-admin`, { method: 'PATCH' });
    toast(t('System admin access granted'), 'success');
    loadPeople();
  } catch (e) { toast(e.message, 'error'); }
}

async function adminRemoveAdmin(userId) {
  if (!confirmAbout(userId, t('Remove system admin access from this person? They keep their account and their organizations.'))) return;
  try {
    await apiFetch(`/admin/users/${userId}/remove-admin`, { method: 'PATCH' });
    toast(t('System admin access removed'), 'success');
    loadPeople();
  } catch (e) { toast(e.message, 'error'); }
}

async function adminReject(userId, callsign) {
  // Show a small inline modal for optional rejection message
  const existing = document.getElementById('reject-modal');
  if (existing) existing.remove();

  const modal = document.createElement('div');
  modal.id = 'reject-modal';
  modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:1000;display:flex;align-items:center;justify-content:center;padding:20px';
  modal.innerHTML = `
    <div style="background:var(--surface);border:2px solid var(--lc-red);border-radius:10px;padding:24px;max-width:440px;width:100%">
      <h3 style="margin:0 0 8px;color:var(--lc-red)">${t('Reject Registration')}</h3>
      <p style="margin:0 0 14px;font-size:13px;color:var(--text-muted)">
        ${t('Rejecting')} <strong>${esc(callsign)}</strong> ${t('will send them a notification email and permanently remove their account.')}
      </p>
      <div class="form-group" style="margin-bottom:14px">
        <label style="font-size:12px">${t('Custom message')} <span style="color:var(--text-muted)">${t('(optional — included in the rejection email)')}</span></label>
        <textarea id="reject-message" class="form-control" rows="3"
          placeholder="e.g. This net is limited to licensed operators in the W7XYZ club area."></textarea>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end">
        <button class="btn btn-ghost" onclick="document.getElementById('reject-modal').remove()">${t('Cancel')}</button>
        <button class="btn btn-danger" onclick="submitReject(${userId})">${t('Send Rejection & Delete')}</button>
      </div>
    </div>`;
  document.body.appendChild(modal);
  modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
  document.getElementById('reject-message').focus();
}

async function submitReject(userId) {
  const message = document.getElementById('reject-message')?.value.trim() || null;
  const btn = document.querySelector('#reject-modal .btn-danger');
  btnLoading(btn, true);
  try {
    await apiFetch(`/admin/users/${userId}/reject`, {
      method: 'POST',
      body: JSON.stringify({ message }),
    });
    document.getElementById('reject-modal')?.remove();
    toast(t('Rejection sent and account removed'));
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

async function adminDelete(userId) {
  const account = _accounts.find(u => u.id === userId);
  const nets = _reassignNets.filter(n => account && n.owner_callsign === account.callsign).map(n => n.name);
  const warning = nets.length ? `\n\n${t('These nets, and every check-in logged in them, will be deleted too:')} ${nets.join(', ')}` : '';
  if (!confirmAbout(userId, t('Permanently delete this account? This cannot be undone.') + warning)) return;
  try {
    await apiFetch(`/admin/users/${userId}`, { method: 'DELETE' });
    toast(t('Account deleted'));
    loadPeople();
  } catch (e) { toast(e.message, 'error'); }
}

// ============================================================
// MOVING people and nets between organizations, and nets to a new owner.
// Shared by the People and Nets sections.
// ============================================================
let _reassignNets = [];
let _reassignOrgsById = {};

async function loadReassignTab() {
  const previousFilter = document.getElementById('reassign-net-org-filter').value;
  const previousOwnerFilter = document.getElementById('reassign-owner-net-org-filter').value;
  const [users, nets, orgs] = await Promise.all([
    apiFetch('/admin/users').catch(e => { toast(e.message, 'error'); return []; }),
    apiFetch('/admin/nets').catch(e => { toast(e.message, 'error'); return []; }),
    apiFetch('/admin/organizations').catch(e => { toast(e.message, 'error'); return []; }),
  ]);
  _reassignNets = nets;
  _reassignOrgsById = Object.fromEntries(orgs.map(o => [o.id, o.name]));

  const orgOptions = orgs.map(o => `<option value="${o.id}">${esc(o.name)}</option>`).join('');
  document.getElementById('reassign-user-org-select').innerHTML = orgOptions;
  document.getElementById('reassign-net-org-select').innerHTML = orgOptions;
  document.getElementById('addmembership-org-select').innerHTML = orgOptions;
  document.getElementById('reassign-net-org-filter').innerHTML =
    `<option value="">${t('All Organizations')}</option>` + orgOptions;
  document.getElementById('reassign-net-org-filter').value = previousFilter;
  document.getElementById('reassign-owner-net-org-filter').innerHTML =
    `<option value="">${t('All Organizations')}</option>` + orgOptions;
  document.getElementById('reassign-owner-net-org-filter').value = previousOwnerFilter;

  const userOptions = users.map(u =>
    `<option value="${u.id}">${esc(u.callsign)} — ${esc(u.name)} (${t('currently:')} ${esc(u.org_name || t('no org'))})</option>`
  ).join('');
  document.getElementById('reassign-user-select').innerHTML = userOptions;
  document.getElementById('addmembership-user-select').innerHTML = userOptions;

  filterReassignNets();
  filterReassignOwnerNets();
}

// Nets aren't refetched here -- just re-rendered from the already-loaded
// _reassignNets against whichever org the filter dropdown is set to (super
// admins can see nets across every org, which gets long fast).
function filterReassignNets() {
  const orgFilter = document.getElementById('reassign-net-org-filter').value;
  const filtered = orgFilter
    ? _reassignNets.filter(n => String(n.org_id) === orgFilter)
    : _reassignNets;
  document.getElementById('reassign-net-select').innerHTML = filtered.map(n =>
    `<option value="${n.id}">${esc(n.name)} — ${esc(_reassignOrgsById[n.org_id] || t('unknown org'))} (${t('owner')} ${esc(n.owner_callsign || '?')})</option>`
  ).join('');
}

function filterReassignOwnerNets() {
  const orgFilter = document.getElementById('reassign-owner-net-org-filter').value;
  const filtered = orgFilter
    ? _reassignNets.filter(n => String(n.org_id) === orgFilter)
    : _reassignNets;
  document.getElementById('reassign-owner-net-select').innerHTML = filtered.map(n =>
    `<option value="${n.id}">${esc(n.name)} — ${esc(_reassignOrgsById[n.org_id] || t('unknown org'))} (${t('owner')} ${esc(n.owner_callsign || '?')})</option>`
  ).join('');
  onReassignOwnerNetChange();
}

// The new-owner picker must be scoped to the SELECTED net's own org (the
// backend requires the new owner to already be an approved member of it),
// so it's re-fetched every time the net selection changes.
async function onReassignOwnerNetChange() {
  const netId = document.getElementById('reassign-owner-net-select').value;
  const select = document.getElementById('reassign-owner-user-select');
  const net = _reassignNets.find(n => n.id === Number(netId));
  if (!net) { select.innerHTML = ''; return; }
  try {
    const members = await apiFetch(`/admin/organizations/${net.org_id}/members`);
    select.innerHTML = members.map(m => `<option value="${m.user_id}">${esc(m.callsign)} — ${esc(m.name)}</option>`).join('');
  } catch (e) {
    select.innerHTML = '';
    toast(e.message, 'error');
  }
}

async function submitReassignUser(btn) {
  const userSelect = document.getElementById('reassign-user-select');
  const orgSelect = document.getElementById('reassign-user-org-select');
  const role = document.getElementById('reassign-user-role-select').value;
  const userId = userSelect.value;
  const orgId = orgSelect.value;
  if (!userId || !orgId) return toast(t('Select a user and target organization'), 'error');
  const userLabel = userSelect.selectedOptions[0]?.textContent || t('this user');
  const orgLabel = orgSelect.selectedOptions[0]?.textContent || t('the selected organization');
  if (!confirm(`${t('Move')} ${userLabel} ${t('to')} ${orgLabel}? ${t('They will be removed from every other organization they belong to.')}`)) return;
  btnLoading(btn, true);
  try {
    await apiFetch(`/admin/users/${userId}/org`, {
      method: 'PATCH',
      body: JSON.stringify({ org_id: Number(orgId), role }),
    });
    toast(t('User moved'), 'success');
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

// Additive, not destructive (unlike Move User above) -- no confirm() needed,
// same as the other non-destructive admin actions on this page.
async function submitAddMembership(btn) {
  const userSelect = document.getElementById('addmembership-user-select');
  const orgSelect = document.getElementById('addmembership-org-select');
  const role = document.getElementById('addmembership-role-select').value;
  const userId = userSelect.value;
  const orgId = orgSelect.value;
  if (!userId || !orgId) return toast(t('Select a user and an organization'), 'error');
  const userLabel = userSelect.selectedOptions[0]?.textContent.split(' — ')[0] || t('User');
  btnLoading(btn, true);
  try {
    const result = await apiFetch(`/admin/users/${userId}/orgs`, {
      method: 'POST',
      body: JSON.stringify({ org_id: Number(orgId), role }),
    });
    toast(`${userLabel} ${t('added to')} ${result.org_name}`, 'success');
    loadPeople();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

async function submitReassignNet(btn) {
  const netSelect = document.getElementById('reassign-net-select');
  const orgSelect = document.getElementById('reassign-net-org-select');
  const netId = netSelect.value;
  const orgId = orgSelect.value;
  if (!netId || !orgId) return toast(t('Select a net and target organization'), 'error');
  const netLabel = netSelect.selectedOptions[0]?.textContent || t('this net');
  const orgLabel = orgSelect.selectedOptions[0]?.textContent || t('the selected organization');
  if (!confirm(`${t('Move')} ${netLabel} ${t('to')} ${orgLabel}?`)) return;
  btnLoading(btn, true);
  try {
    const result = await apiFetch(`/admin/nets/${netId}/org`, {
      method: 'PATCH',
      body: JSON.stringify({ org_id: Number(orgId) }),
    });
    toast(result.owner_not_member
      ? `${t('Net moved — its owner isn\'t a member of')} ${result.org_name}, ${t("so they won't be able to manage it themselves until added")}`
      : t('Net moved'), 'success');
    loadReassignTab();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

async function submitReassignNetOwner(btn) {
  const netSelect = document.getElementById('reassign-owner-net-select');
  const ownerSelect = document.getElementById('reassign-owner-user-select');
  const netId = netSelect.value;
  const ownerId = ownerSelect.value;
  if (!netId || !ownerId) return toast(t('Select a net and a new owner'), 'error');
  const netLabel = netSelect.selectedOptions[0]?.textContent || t('this net');
  const ownerLabel = ownerSelect.selectedOptions[0]?.textContent || t('the selected user');
  if (!confirm(`${t('Change the owner of')} ${netLabel} ${t('to')} ${ownerLabel}?`)) return;
  btnLoading(btn, true);
  try {
    await apiFetch(`/nets/${netId}/owner`, { method: 'PATCH', body: JSON.stringify({ owner_id: Number(ownerId) }) });
    toast(t('Net owner changed'), 'success');
    loadReassignTab();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

// ============================================================
// NET REPOSITORY KEY
// ============================================================
let _lastNetRepoKey = null;

async function loadNetRepoStatus() {
  const statusEl = document.getElementById('netrepo-status');
  const noUrlHint = document.getElementById('netrepo-no-url-hint');
  const requestForm = document.getElementById('netrepo-request-form');
  const pendingActions = document.getElementById('netrepo-pending-actions');
  const clearActions = document.getElementById('netrepo-clear-actions');
  // The raw key is only ever known right after check-status claims it fresh
  // (see checkNetRepoKeyStatus) -- any other status refresh hides it again.
  document.getElementById('netrepo-key-reveal').style.display = 'none';

  let data;
  try {
    data = await apiFetch('/admin/net-repository/status');
  } catch (e) {
    statusEl.innerHTML = `<span style="color:var(--lc-red)">✗ ${esc(e.message)}</span>`;
    return;
  }

  noUrlHint.style.display = data.url_configured ? 'none' : '';
  requestForm.style.display = 'none';
  pendingActions.style.display = 'none';
  clearActions.style.display = 'none';

  if (!data.url_configured) {
    statusEl.innerHTML = `<span style="color:var(--lc-red)">✗ ${t('Not configured')}</span>`;
    return;
  }

  if (data.has_key) {
    const sourceLabel = data.key_source === 'env' ? t('via .env') : t('self-service');
    statusEl.innerHTML = `<span style="color:var(--lc-green)">✓ ${t('Configured')}</span>
      <span class="text-muted" style="margin-left:10px;font-size:12px">${esc(sourceLabel)}</span>`;
    if (data.key_source === 'self-service') clearActions.style.display = '';
    return;
  }

  if (data.request_status === 'pending') {
    statusEl.innerHTML = `<span style="color:var(--lc-gold)">⏳ ${t('Key request pending admin review')}</span>`;
    pendingActions.style.display = '';
    return;
  }

  if (data.request_status === 'rejected') {
    statusEl.innerHTML = `<span style="color:var(--lc-red)">✗ ${t('Key request was rejected')}</span>`;
    requestForm.style.display = '';
    return;
  }

  statusEl.innerHTML = `<span class="text-muted">${t('No API key configured yet')}</span>`;
  requestForm.style.display = '';
}

async function requestNetRepoKey() {
  const name = document.getElementById('netrepo-req-name').value.trim();
  if (!name) return toast(t('Name is required'), 'error');
  const body = {
    name,
    contact_callsign: document.getElementById('netrepo-req-callsign').value.trim() || null,
    instance_url: document.getElementById('netrepo-req-url').value.trim() || null,
    request_notes: document.getElementById('netrepo-req-notes').value.trim() || null,
  };
  try {
    const result = await apiFetch('/admin/net-repository/request-key', { method: 'POST', body: JSON.stringify(body) });
    toast(result.message, result.ok ? 'success' : 'error');
    if (result.ok) loadNetRepoStatus();
  } catch (e) { toast(e.message, 'error'); }
}

async function checkNetRepoKeyStatus() {
  try {
    const result = await apiFetch('/admin/net-repository/check-status', { method: 'POST' });
    const toastType = (result.status === 'rejected' || result.status === 'unknown') ? 'error' : 'success';
    toast(result.message || result.status, toastType);
    await loadNetRepoStatus();
    // Present only on the one poll that freshly claims an approved key --
    // show it now, since this is the only chance to copy it.
    if (result.api_key) {
      _lastNetRepoKey = result.api_key;
      document.getElementById('netrepo-key-value').textContent = result.api_key;
      document.getElementById('netrepo-key-reveal').style.display = '';
    }
  } catch (e) { toast(e.message, 'error'); }
}

function copyNetRepoKey() {
  if (!_lastNetRepoKey) return;
  navigator.clipboard.writeText(_lastNetRepoKey).then(() => toast(t('Key copied to clipboard')));
}

async function clearNetRepoKey() {
  if (!confirm(t('Forget the stored Net Repository key? Nets will stop pushing until a new key is configured.'))) return;
  try {
    await apiFetch('/admin/net-repository/key', { method: 'DELETE' });
    _lastNetRepoKey = null;
    toast(t('Key forgotten'));
    loadNetRepoStatus();
  } catch (e) { toast(e.message, 'error'); }
}

onEnter(['netrepo-req-name', 'netrepo-req-callsign', 'netrepo-req-url', 'netrepo-req-notes'], requestNetRepoKey);

// ============================================================
// DATABASE
// ============================================================
async function loadDbStats() {
  const sqliteNote = document.getElementById('dbstats-sqlite-note');
  const summary = document.getElementById('dbstats-summary');
  const tablesCard = document.getElementById('dbstats-tables-card');
  const slowCard = document.getElementById('dbstats-slow-card');
  const slowNote = document.getElementById('dbstats-slow-note');
  const slowTable = document.getElementById('dbstats-slow-table');

  let data;
  try {
    data = await apiFetch('/admin/db-stats');
  } catch (e) {
    toast(e.message, 'error');
    return;
  }

  if (data.dialect !== 'postgresql') {
    sqliteNote.style.display = '';
    summary.style.display = 'none';
    tablesCard.style.display = 'none';
    slowCard.style.display = 'none';
    return;
  }
  sqliteNote.style.display = 'none';

  summary.style.display = 'flex';
  document.getElementById('dbstats-size').textContent = data.database_size || '—';
  const c = data.connections;
  document.getElementById('dbstats-connections').textContent = c
    ? `${c.total} (${c.active} ${t('active')}, ${c.idle} ${t('idle')})`
    : '—';

  tablesCard.style.display = '';
  const tbody = document.querySelector('#dbstats-tables-table tbody');
  tbody.innerHTML = data.tables.map(row => `
    <tr><td>${esc(row.name)}</td><td>${esc(row.size)}</td><td>${row.row_estimate.toLocaleString()}</td></tr>
  `).join('') || `<tr><td colspan="3" class="text-muted">${t('No tables found')}</td></tr>`;

  slowCard.style.display = '';
  if (data.slow_queries_note) {
    slowNote.textContent = data.slow_queries_note;
    slowNote.style.display = '';
  } else {
    slowNote.style.display = 'none';
  }
  if (data.slow_queries.length) {
    slowTable.style.display = '';
    const slowBody = document.querySelector('#dbstats-slow-table tbody');
    slowBody.innerHTML = data.slow_queries.map(q => `
      <tr>
        <td style="max-width:420px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:monospace;font-size:11px" title="${esc(q.query)}">${esc(q.query)}</td>
        <td>${q.calls.toLocaleString()}</td>
        <td>${q.mean_time_ms.toLocaleString()}</td>
        <td>${q.total_time_ms.toLocaleString()}</td>
      </tr>
    `).join('');
  } else {
    slowTable.style.display = 'none';
  }
}

// ============================================================
// ANNOUNCEMENTS
// ============================================================
async function loadAnnouncements() {
  try {
    const data = await apiFetch('/system/announcements');
    document.getElementById('announce-login').value = data.login_message || '';
    document.getElementById('announce-popup').value = data.welcome_popup_message || '';
  } catch (e) { toast(e.message, 'error'); }
}

async function saveAnnouncements() {
  const loginMessage = document.getElementById('announce-login').value.trim();
  const welcomePopupMessage = document.getElementById('announce-popup').value.trim();
  try {
    await apiFetch('/admin/announcements', {
      method: 'PUT',
      body: JSON.stringify({ login_message: loginMessage || null, welcome_popup_message: welcomePopupMessage || null }),
    });
    toast(t('Announcements saved'), 'success');
  } catch (e) { toast(e.message, 'error'); }
}

initSystemPage();
