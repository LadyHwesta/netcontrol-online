// ============================================================
// SIGN IN WITH YOUR CLUB ACCOUNT (routers/club_login.py)
// The sign-in page's button and what happens on the way back from the
// club's Odoo, plus the Account and Admin pages' cards for it.
// ============================================================
async function startClubLogin(slug, btn) {
  btnLoading(btn, true);
  try {
    const { url } = await apiFetch('/auth/odoo/start', { method: 'POST', body: JSON.stringify({ org_slug: slug }) });
    window.location.href = url;
  } catch (e) {
    btnLoading(btn, false);
    if (document.getElementById('auth-error') && !token) showAuthError(e.message); else toast(e.message, 'error');
  }
}

async function initClubLogin() {
  let clubs = [];
  try { clubs = await apiFetch('/auth/odoo/clubs'); } catch { return; }
  if (!clubs.length) return;
  const box = document.getElementById('club-login');
  box.style.display = '';
  box.innerHTML = `
    <div class="text-muted" style="text-align:center;font-size:12px;margin:14px 0 10px">${t('or')}</div>
    ${clubs.length > 1 ? `<select class="form-control" id="club-login-select" aria-label="${t('Your club')}" style="margin-bottom:8px"><option value="">${t('Choose your club…')}</option>
      ${clubs.map(c => `<option value="${esc(c.slug)}">${esc(c.name)}</option>`).join('')}</select>` : ''}
    <button class="btn btn-ghost" id="club-login-btn" style="width:100%">${clubs.length > 1 ? t('Sign in with your club account') : `${t('Sign in with your account at')} ${esc(clubs[0].name)}`}</button>`;
  document.getElementById('club-login-btn').onclick = e => {
    const slug = clubs.length > 1 ? document.getElementById('club-login-select').value : clubs[0].slug;
    if (!slug) return showAuthError(t('Choose your club first'));
    startClubLogin(slug, e.currentTarget);
  };
}

// Back from the club's Odoo (?club=...), or sent here by it (?club_start=...).
// Returns true if the sign-in page should stay up instead of signing in as
// whoever this browser remembers.
function handleClubReturn() {
  const params = new URLSearchParams(window.location.search);
  const result = params.get('club');
  const start = params.get('club_start');
  if (!result && !start) return false;
  history.replaceState(null, '', '/');
  if (start) {
    if (token) return false;
    startClubLogin(start, document.querySelector('#tab-login .btn-primary'));
    return true;
  }
  if (result === 'connected') {
    toast(t('Club account connected'), 'success');
    return false;
  }
  if (result === 'ok') {
    finishClubLogin();
  } else if (result === 'link') {
    showClubLink(params.get('callsign') || '');
  } else if (result === 'waiting') {
    showAuthError(t("You're signed in at your club, but one of its NetControl admins still has to approve you. You'll get an email."));
  } else {
    apiFetch('/auth/odoo/problem').then(r => token ? toast(t(r.why), 'error') : showAuthError(t(r.why))).catch(() => {});
    return !token;
  }
  return true;
}

function clubSignedIn(data) {
  token = data.access_token;
  currentUser = data.user;
  localStorage.setItem('nt_token', token);
  enterApp();
}

async function clubPost(path, body) {
  // Not apiFetch: a 401 here means "wrong password", not "signed out".
  const res = await fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : t('That sign-in didn\'t work. Please try again.'));
  return data;
}

async function finishClubLogin() {
  try { clubSignedIn(await clubPost('/auth/odoo/finish')); }
  catch (e) { showAuthError(e.message); }
}

function showClubLink(callsign) {
  for (const id of ['auth-tabs', 'tab-login', 'tab-register']) document.getElementById(id).style.display = 'none';
  const box = document.getElementById('tab-clublink');
  box.style.display = '';
  box.innerHTML = `
    <p style="margin:0 0 14px;font-size:13px"><strong>${esc(callsign)}</strong> ${t('already has a NetControl account. Enter its password once to connect your club account. After that, the club sign-in is all you need.')}</p>
    <div class="form-group">
      <label for="clublink-pass">${t('NetControl password')}</label>
      <input class="form-control" id="clublink-pass" type="password" autocomplete="current-password" />
    </div>
    <button class="btn btn-primary" id="clublink-btn" style="width:100%">${t('Connect and sign in')}</button>
    <p style="margin:14px 0 0;text-align:center"><a href="/" style="color:var(--lc-blue);font-size:12px">${t('← Back to Login')}</a></p>`;
  const submit = async () => {
    const btn = document.getElementById('clublink-btn');
    clearAuthError();
    btnLoading(btn, true);
    try { clubSignedIn(await clubPost('/auth/odoo/link', { password: document.getElementById('clublink-pass').value })); }
    catch (e) { showAuthError(e.message); btnLoading(btn, false); }
  };
  document.getElementById('clublink-btn').onclick = submit;
  document.getElementById('clublink-pass').addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
}

// ---- Account page ----
async function renderMyClubLogins(card) {
  let clubs = [];
  try { clubs = await apiFetch('/auth/odoo/mine'); } catch { return; }
  card.style.display = clubs.length ? '' : 'none';
  const list = card.querySelector('#club-login-list');
  list.innerHTML = clubs.map((c, i) => `
    <div style="display:flex;align-items:center;gap:10px;padding:6px 0;font-size:13px">
      <span style="flex:1"><strong>${esc(c.name)}</strong> ${c.connected ? `<span class="badge badge-green">${t('Connected')}</span>` : ''}</span>
      <button class="btn btn-ghost btn-sm" data-i="${i}">${c.connected ? t('Disconnect') : t('Connect')}</button>
    </div>`).join('');
  list.querySelectorAll('button').forEach(btn => btn.onclick = async () => {
    const club = clubs[btn.dataset.i];
    if (!club.connected) return startClubLogin(club.slug, btn);
    if (!confirm(t('Disconnect? You will need your NetControl password to sign in. If you never set one, use "Forgot password?" on the sign-in page first.'))) return;
    try { await apiFetch(`/auth/odoo/mine/${club.org_id}`, { method: 'DELETE' }); renderMyClubLogins(card); }
    catch (e) { toast(e.message, 'error'); }
  });
}

// ---- Net form ----
async function showNetOdooReports(value) {
  const box = document.getElementById('net-odoo-section');
  document.getElementById('net-odoo-reports').value = value;
  box.style.display = 'none';
  let club;
  try { club = (await apiFetch('/auth/odoo/mine')).find(c => c.org_id === currentUser.current_org_id); } catch { return; }
  if (!club) return;
  document.getElementById('net-odoo-default').textContent = {
    shared: t("As the organization set it: only if shared with everyone"),
    all: t("As the organization set it: sent"),
    chosen: t("As the organization set it: not sent"),
  }[club.report_nets];
  box.style.display = '';
}

// ---- Admin page ----
async function loadOrgOdoo() {
  const orgId = currentUser.current_org_id;
  let data;
  try { data = await apiFetch(`/orgs/${orgId}/odoo`); } catch { return; }
  document.getElementById('org-odoo-url').value = data.url || '';
  document.getElementById('org-odoo-key').value = '';
  document.getElementById('org-odoo-key').placeholder = data.connected ? t('Saved. Leave empty to keep it.') : '';
  document.getElementById('org-odoo-auto').checked = data.auto_approve;
  document.getElementById('org-odoo-reports').value = data.report_nets;
  document.getElementById('org-odoo-status').textContent = data.connected ? `✓ ${t('Connected.')} ${t('People using it:')} ${data.people}` : t('Not connected.');
  document.getElementById('org-odoo-remove').style.display = data.connected ? '' : 'none';
}

async function saveOrgOdoo(btn) {
  btnLoading(btn, true);
  try {
    await apiFetch(`/orgs/${currentUser.current_org_id}/odoo`, { method: 'PUT', body: JSON.stringify({
      url: document.getElementById('org-odoo-url').value.trim(),
      key: document.getElementById('org-odoo-key').value.trim() || null,
      auto_approve: document.getElementById('org-odoo-auto').checked,
      report_nets: document.getElementById('org-odoo-reports').value,
    }) });
    toast(t('Connected'), 'success');
    await loadOrgOdoo();
  } catch (e) { toast(e.message, 'error'); }
  btnLoading(btn, false);
}

async function removeOrgOdoo() {
  if (!confirm(t('Disconnect? Nobody loses their account, but members will need their NetControl password to sign in.'))) return;
  try {
    await apiFetch(`/orgs/${currentUser.current_org_id}/odoo`, { method: 'DELETE' });
    toast(t('Disconnected'));
    await loadOrgOdoo();
  } catch (e) { toast(e.message, 'error'); }
}
