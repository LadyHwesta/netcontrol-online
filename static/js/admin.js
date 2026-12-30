// ============================================================
// ADMIN
// ============================================================

// ============================================================
// YOUR ORGANIZATION (issue #1 follow-up)
// ============================================================
// Previously there was no way to rename an org (or fix its website) after
// creation at all -- changing the instance-wide Branding settings doesn't
// retroactively rename any org, since an org's name is its own property now.
async function loadOrgEditForm() {
  try {
    const orgs = await apiFetch('/orgs');
    const org = orgs.find(o => o.id === currentUser.current_org_id);
    if (!org) return;
    document.getElementById('org-edit-name').value = org.name;
    document.getElementById('org-edit-website').value = org.website_url || '';
    document.getElementById('org-edit-tagline').value = org.tagline || '';
    document.getElementById('org-edit-banner').value = org.banner_message || '';
    document.getElementById('org-edit-registration-open').checked = org.registration_open;
    document.getElementById('org-edit-name').dataset.orgId = org.id;
    const deleteBtn = document.getElementById('org-edit-logo-delete-btn');
    const preview = document.getElementById('org-edit-logo-preview');
    if (org.has_logo) {
      preview.src = `/orgs/${org.id}/logo?` + Date.now();
      deleteBtn.style.display = '';
    } else {
      preview.style.display = 'none';
      deleteBtn.style.display = 'none';
    }
    // Separate endpoint -- the aprs.fi key is a real secret, deliberately
    // not part of OrganizationOut/GET /orgs above (see routers/orgs.py).
    try {
      const aprsKey = await apiFetch(`/orgs/${org.id}/aprs-key`);
      document.getElementById('org-edit-aprs-key').value = aprsKey.aprs_fi_api_key || '';
    } catch { /* not an org admin for this org, or none set -- leave blank */ }
    // Same deal -- DAPNET credentials are a real secret, not part of OrganizationOut.
    try {
      const dapnet = await apiFetch(`/orgs/${org.id}/dapnet-credentials`);
      document.getElementById('org-edit-dapnet-login').value = dapnet.dapnet_login || '';
      document.getElementById('org-edit-dapnet-password').value = dapnet.dapnet_password || '';
      document.getElementById('org-edit-dapnet-groups').value = dapnet.dapnet_transmitter_groups || '';
    } catch { /* not an org admin for this org, or none set -- leave blank */ }
  } catch (e) { toast(e.message, 'error'); }
}

function previewOrgLogo(input) {
  const file = input.files[0];
  if (!file) return;
  const preview = document.getElementById('org-edit-logo-preview');
  preview.src = URL.createObjectURL(file);
}

async function deleteOrgLogo() {
  const orgId = document.getElementById('org-edit-name').dataset.orgId;
  if (!orgId || !confirm(t('Remove this organization\'s logo?'))) return;
  try {
    await apiFetch(`/orgs/${orgId}/logo`, { method: 'DELETE' });
    toast(t('Logo removed'));
    await loadOrgEditForm();
    loadOrgBanner();   // re-applies branding for the header too
  } catch (e) { toast(e.message, 'error'); }
}

async function saveOrgEdit() {
  const orgId = document.getElementById('org-edit-name').dataset.orgId;
  if (!orgId) return;
  const name = document.getElementById('org-edit-name').value.trim();
  if (!name) return toast(t('Organization name is required'), 'error');
  const websiteUrl = document.getElementById('org-edit-website').value.trim();
  const tagline = document.getElementById('org-edit-tagline').value.trim();
  const bannerMessage = document.getElementById('org-edit-banner').value.trim();
  const aprsKey = document.getElementById('org-edit-aprs-key').value.trim();
  const dapnetLogin = document.getElementById('org-edit-dapnet-login').value.trim();
  const dapnetPassword = document.getElementById('org-edit-dapnet-password').value.trim();
  const dapnetGroups = document.getElementById('org-edit-dapnet-groups').value.trim();
  const registrationOpen = document.getElementById('org-edit-registration-open').checked;
  try {
    await apiFetch(`/orgs/${orgId}`, {
      method: 'PATCH',
      body: JSON.stringify({ name, website_url: websiteUrl || null, banner_message: bannerMessage || null, tagline: tagline || null, registration_open: registrationOpen }),
    });
    await apiFetch(`/orgs/${orgId}/aprs-key`, {
      method: 'PUT',
      body: JSON.stringify({ aprs_fi_api_key: aprsKey || null }),
    });
    await apiFetch(`/orgs/${orgId}/dapnet-credentials`, {
      method: 'PUT',
      body: JSON.stringify({
        dapnet_login: dapnetLogin || null,
        dapnet_password: dapnetPassword || null,
        dapnet_transmitter_groups: dapnetGroups || null,
      }),
    });
    // Upload logo if a file was selected -- same two-step shape as the
    // instance-wide saveBranding() in branding.js.
    const fileInput = document.getElementById('org-edit-logo-file');
    if (fileInput.files[0]) {
      const fd = new FormData();
      fd.append('file', fileInput.files[0]);
      await fetch(`/orgs/${orgId}/logo`, {
        method: 'POST',
        headers: { 'Authorization': 'Bearer ' + token },
        body: fd,
      }).then(r => { if (!r.ok) throw new Error(t('Logo upload failed')); });
      fileInput.value = '';
    }
    toast(t('Organization saved'), 'success');
    await loadOrgEditForm();
    loadOrgBanner();   // re-applies branding for the header too
  } catch (e) { toast(e.message, 'error'); }
}

// ============================================================
// FEDIVERSE / ACTIVITYPUB (issue follow-up)
// ============================================================
// Separate card/endpoints from the org-edit form above -- a status widget
// (live handle + follower count) rather than a plain saved field, same
// reasoning as why the aprs.fi key already gets its own dedicated
// GET/PUT pair instead of folding into PATCH /orgs/{id}.
async function loadOrgActivityPubStatus() {
  const orgId = currentUser.current_org_id;
  if (!orgId) return;
  document.getElementById('org-activitypub-enabled').dataset.orgId = orgId;
  try {
    const status = await apiFetch(`/orgs/${orgId}/activitypub`);
    document.getElementById('org-activitypub-enabled').checked = status.enabled;
    document.getElementById('org-activitypub-hashtags').value = status.hashtags || '';
    const statusEl = document.getElementById('org-activitypub-status');
    if (status.enabled) {
      document.getElementById('org-activitypub-handle').textContent = '@' + status.handle;
      document.getElementById('org-activitypub-followers').textContent = status.follower_count;
      statusEl.style.display = '';
    } else {
      statusEl.style.display = 'none';
    }
  } catch { /* not an org admin for this org -- leave the toggle at its default (off) */ }
}

// Both the enable toggle and the hashtags "Save" button hit this same PUT,
// always sending both fields' current values -- a partial body would
// otherwise silently clear whichever field this call site doesn't care
// about (Pydantic defaults hashtags to None), so every caller reads the
// hashtags input itself rather than each owning a slice of the state.
async function _saveOrgActivityPub(enabled) {
  const orgId = document.getElementById('org-activitypub-enabled').dataset.orgId;
  if (!orgId) return;
  const hashtags = document.getElementById('org-activitypub-hashtags').value;
  await apiFetch(`/orgs/${orgId}/activitypub`, { method: 'PUT', body: JSON.stringify({ enabled, hashtags }) });
}

async function toggleOrgActivityPub(enabled) {
  try {
    await _saveOrgActivityPub(enabled);
    toast(enabled ? t('Fediverse participation enabled') : t('Fediverse participation disabled'), 'success');
    await loadOrgActivityPubStatus();
  } catch (e) {
    document.getElementById('org-activitypub-enabled').checked = !enabled;
    toast(e.message, 'error');
  }
}

async function saveOrgActivityPubHashtags() {
  try {
    await _saveOrgActivityPub(document.getElementById('org-activitypub-enabled').checked);
    toast(t('Hashtags saved'), 'success');
    await loadOrgActivityPubStatus();
  } catch (e) { toast(e.message, 'error'); }
}

// ============================================================
// ADD OPERATOR (issue #1 follow-up) — admin-created accounts, auto-approved,
// always into the organization the admin is working as.
// ============================================================
async function addOperator(btn) {
  const field = id => document.getElementById('addop-' + id);
  const callsign = field('callsign').value.trim().toUpperCase();
  const name = field('name').value.trim();
  const email = field('email').value.trim();
  const gmrs_callsign = field('gmrs').value.trim().toUpperCase() || null;
  if (!callsign || !name || !email) return toast(t('Fill in callsign, name, and email'), 'error');
  btnLoading(btn, true);
  try {
    const result = await apiFetch(`/orgs/${currentUser.current_org_id}/users`, {
      method: 'POST', body: JSON.stringify({ callsign, name, email, gmrs_callsign, role: field('role').value }),
    });
    toast(`${callsign} ${t('added to')} ${result.org_name} — ${t("they'll receive an email to set their password")}`, 'success');
    ['callsign', 'name', 'email', 'gmrs'].forEach(id => { field(id).value = ''; });
    field('role').value = 'member';
    loadOrgOperators();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

// ============================================================
// OPERATORS (issue #1)
// ============================================================
// Deactivating or deleting accounts is site-wide, so that's on the System
// page (system.js), not here.
let orgMembersCache = [];   // last-loaded /orgs/{id}/members rows -- orgToggleExtraRole below reads current roles from here

async function loadOrgOperators() {
  const orgId = currentUser.current_org_id;
  const [pending, members] = await Promise.all([
    apiFetch(`/orgs/${orgId}/pending-members`).catch(e => { toast(e.message, 'error'); return []; }),
    apiFetch(`/orgs/${orgId}/members`).catch(e => { toast(e.message, 'error'); return []; }),
  ]);
  orgMembersCache = members;

  const pendingEl = document.getElementById('admin-pending-list');
  if (pending.length === 0) {
    pendingEl.innerHTML = `<p class="text-muted" style="font-size:13px">${t('No pending registrations.')}</p>`;
  } else {
    // Role revamp (issue follow-up): all three participant roles are shown
    // as checkboxes right on the pending row -- Net Control Op defaults
    // CHECKED (the normal case, matching pre-revamp behavior where every
    // approved member got it for free); Tactical Operator/Broadcaster
    // default from the registrant's own requested_roles hint. All three are
    // just a starting point -- editable before submitting.
    pendingEl.innerHTML = pending.map(m => `
      <div style="padding:8px 0;border-bottom:1px solid var(--border)">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <span class="callsign">${esc(m.callsign)}</span>
          <span>${esc(m.name)}</span>
          <span class="text-muted" style="font-size:12px">${esc(m.email)}</span>
          <span class="text-muted" style="font-size:11px">${t('Requested')} ${fmt(m.requested_at)}</span>
          <div style="margin-left:auto;display:flex;gap:6px">
            <button class="btn btn-primary btn-sm" onclick="orgApproveMember(${orgId}, ${m.user_id}, this)">✓ ${t('Approve')}</button>
            <button class="btn btn-danger btn-sm" onclick="orgRejectMember(${orgId}, ${m.user_id}, '${esc(m.callsign)}')">✕ ${t('Reject')}</button>
          </div>
        </div>
        <div style="display:flex;gap:14px;margin-top:6px;font-size:11px;color:var(--text-muted)">
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;font-weight:normal">
            <input type="checkbox" id="pending-role-net_control_op-${m.user_id}" style="width:auto" checked>
            ${t('Net Control Op')}
          </label>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;font-weight:normal">
            <input type="checkbox" id="pending-role-tactical_operator-${m.user_id}" style="width:auto" ${m.requested_roles.includes('tactical_operator') ? 'checked' : ''}>
            ${t('Tactical Operator')}
          </label>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;font-weight:normal">
            <input type="checkbox" id="pending-role-broadcaster-${m.user_id}" style="width:auto" ${m.requested_roles.includes('broadcaster') ? 'checked' : ''}>
            ${t('Broadcaster')}
          </label>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;font-weight:normal">
            <input type="checkbox" id="pending-role-fediverse_operator-${m.user_id}" style="width:auto" ${m.requested_roles.includes('fediverse_operator') ? 'checked' : ''}>
            ${t('Fediverse Operator')}
          </label>
        </div>
      </div>
    `).join('');
  }

  const tbody = document.getElementById('admin-users-tbody');
  const empty = document.getElementById('admin-users-empty');
  if (members.length === 0) {
    tbody.innerHTML = '';
    empty.style.display = '';
    return;
  }
  empty.style.display = 'none';
  tbody.innerHTML = members.map(m => {
    const isMe = m.user_id === currentUser.id;
    // Every other org admin action here is org-scoped already (approve/
    // reject); this one crosses into "can this member manage the org too" --
    // let an org admin add/remove peers, but not touch their own role, so a
    // single self-demote can't leave the org with zero admins.
    const roleAction = isMe
      ? `<span class="text-muted" style="font-size:11px">${t('you')}</span>`
      : (m.role === 'admin'
          ? `<button class="btn btn-ghost btn-sm" onclick="orgSetMemberRole(${orgId}, ${m.user_id}, 'member', '${esc(m.callsign)}')">${t('Remove Admin')}</button>`
          : `<button class="btn btn-ghost btn-sm" onclick="orgSetMemberRole(${orgId}, ${m.user_id}, 'admin', '${esc(m.callsign)}')">${t('Make Admin')}</button>`);
    // Role revamp (issue follow-up): "Org Admin" stays a plain badge, managed
    // only via the Make/Remove Admin button (isMe-safe, org-management tier).
    // All four participant roles -- Net Control Op, Tactical Operator,
    // Broadcaster, Fediverse Operator -- are symmetric, independently
    // clickable badges below, for every member (an admin can hold them too,
    // e.g. a founder who also runs nets).
    const EXTRA_ROLE_LABELS = { net_control_op: t('Net Control Op'), tactical_operator: t('Tactical Op'), broadcaster: t('Broadcaster'), fediverse_operator: t('Fediverse Op') };
    const baseBadge = m.role === 'admin' ? `<span class="badge badge-blue">${t('Org Admin')}</span>` : '';
    const extraBadges = ['net_control_op', 'tactical_operator', 'broadcaster', 'fediverse_operator'].map(r => {
      const held = m.roles.includes(r);
      return `<span class="badge ${held ? 'badge-green' : 'badge-gray'}" style="cursor:pointer" title="${t('Click to toggle')}"
        onclick="orgToggleExtraRole(${orgId}, ${m.user_id}, '${r}', ${held}, '${esc(m.callsign)}')">${held ? '✓ ' : ''}${EXTRA_ROLE_LABELS[r]}</span>`;
    }).join(' ');
    // Notify toggle — only meaningful for an org admin (issue follow-up:
    // previously a hardcoded "—" here, with no way at all for an org-admin-
    // only account to opt in to new-registration emails for their own org —
    // routers/admin.py's equivalent toggle only covers system admins).
    const notifyCell = m.role === 'admin'
      ? `<button class="btn btn-sm ${m.notify_new_registrations ? 'btn-primary' : 'btn-ghost'}"
           title="${m.notify_new_registrations ? t('Click to stop notifications') : t('Click to receive registration emails')}"
           onclick="orgToggleNotify(${orgId}, ${m.user_id})" style="font-size:12px;padding:3px 8px">
           ${m.notify_new_registrations ? '📧 ' + t('On') : '✉ ' + t('Off')}
         </button>`
      : '<span class="text-muted" style="font-size:11px">—</span>';
    return `<tr>
    <td><span class="callsign">${esc(m.callsign)}</span></td>
    <td>${esc(m.name)}</td>
    <td class="text-muted" style="font-size:12px">${esc(m.email)}</td>
    <td style="display:flex;gap:4px;flex-wrap:wrap">${baseBadge} ${extraBadges}</td>
    <td><span class="badge badge-green">${t('Active')}</span></td>
    <td style="text-align:center">${notifyCell}</td>
    <td class="text-muted" style="font-size:12px">${fmt(m.requested_at)}</td>
    <td><div style="display:flex;gap:4px;flex-wrap:wrap">${roleAction}
      ${isMe ? '' : `<button class="btn btn-danger btn-sm" onclick="orgRemoveMember(${orgId}, ${m.user_id})">${t('Remove from organization')}</button>`}</div></td>
  </tr>`;
  }).join('');
}

async function orgToggleExtraRole(orgId, userId, role, currentlyHeld, callsign) {
  // Full replace (issue follow-up) -- fetch the member's current extra roles
  // from the already-loaded table rather than a round trip, then flip just
  // this one and PUT the whole set back.
  const EXTRA_ROLES = ['net_control_op', 'tactical_operator', 'broadcaster', 'fediverse_operator'];
  const row = orgMembersCache.find(m => m.user_id === userId);
  const current = new Set(row ? row.roles.filter(r => EXTRA_ROLES.includes(r)) : []);
  if (currentlyHeld) current.delete(role); else current.add(role);
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}/extra-roles`, { method: 'PUT', body: JSON.stringify({ roles: [...current] }) });
    toast(`${callsign} ${currentlyHeld ? t('role removed') : t('role granted')}`, 'success');
    loadOrgOperators();
  } catch (e) { toast(e.message, 'error'); }
}

async function orgToggleNotify(orgId, userId) {
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}/notify`, { method: 'PATCH' });
    loadOrgOperators();
  } catch (e) { toast(e.message, 'error'); }
}

async function orgApproveMember(orgId, userId, btn) {
  btnLoading(btn, true);
  const roles = ['net_control_op', 'tactical_operator', 'broadcaster', 'fediverse_operator'].filter(r => {
    const el = document.getElementById(`pending-role-${r}-${userId}`);
    return el && el.checked;
  });
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}/approve`, { method: 'PATCH', body: JSON.stringify({ roles }) });
    toast(t('Member approved'), 'success');
    loadOrgOperators();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

async function orgRejectMember(orgId, userId, callsign) {
  if (!confirm(`${t('Reject')} ${callsign} ${t("'s request to join?")}`)) return;
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}/reject`, { method: 'POST' });
    toast(t('Request rejected'));
    loadOrgOperators();
  } catch (e) { toast(e.message, 'error'); }
}

async function orgRemoveMember(orgId, userId) {
  const m = orgMembersCache.find(row => row.user_id === userId);
  if (!m) return;
  if (!confirm(`${t('Remove from organization')}: ${m.callsign}, ${m.name} (${m.email})?\n\n${t("They lose access to this organization's nets, and their upcoming sign-ups open up again. Their account and everything they logged stay.")}`)) return;
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}`, { method: 'DELETE' });
    toast(`${m.callsign} ${t('is no longer in this organization')}`, 'success');
    loadOrgOperators();
    loadOrgNets();
  } catch (e) { toast(e.message, 'error'); }
}

async function orgSetMemberRole(orgId, userId, role, callsign) {
  const msg = role === 'admin' ? `${t('Grant org admin to')} ${callsign}?` : `${t('Remove org admin from')} ${callsign}?`;
  if (!confirm(msg)) return;
  try {
    await apiFetch(`/orgs/${orgId}/members/${userId}/role`, { method: 'PATCH', body: JSON.stringify({ role }) });
    toast(role === 'admin' ? `${callsign} ${t('is now an org admin')}` : `${callsign} ${t('is now a Net Control Op')}`, 'success');
    loadOrgOperators();
  } catch (e) { toast(e.message, 'error'); }
}

// ============================================================
// NETS IN YOUR ORG (org-admin-only view) — reassign a net's owner within
// this org.
// ============================================================
async function loadOrgNets() {
  const orgId = currentUser.current_org_id;
  const [nets, members] = await Promise.all([
    apiFetch(`/orgs/${orgId}/nets`).catch(e => { toast(e.message, 'error'); return []; }),
    apiFetch(`/orgs/${orgId}/members`).catch(() => []),
  ]);
  document.getElementById('org-net-select').innerHTML = nets.map(n =>
    `<option value="${n.id}">${esc(n.name)} (${t('owner')} ${esc(n.owner_callsign || '?')})</option>`
  ).join('');
  document.getElementById('org-net-owner-select').innerHTML = members.map(m =>
    `<option value="${m.user_id}">${esc(m.callsign)} — ${esc(m.name)}</option>`
  ).join('');
}

async function submitOrgNetOwner(btn) {
  const netSelect = document.getElementById('org-net-select');
  const ownerSelect = document.getElementById('org-net-owner-select');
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
    loadOrgNets();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btnLoading(btn, false);
  }
}

// ============================================================
// SUB-TABS (Sessions / Schedule)
// ============================================================
function switchSubTab(tab) {
  document.getElementById('sessions-panel').style.display      = tab === 'sessions' ? '' : 'none';
  document.getElementById('live-session-panel').style.display  = (tab === 'sessions' && currentSessionId) ? '' : 'none';
  document.getElementById('schedule-panel').style.display      = tab === 'schedule' ? '' : 'none';
  document.getElementById('sub-tab-sessions').classList.toggle('active', tab === 'sessions');
  document.getElementById('sub-tab-schedule').classList.toggle('active', tab === 'schedule');
  if (tab === 'schedule') loadScheduleView();
}

// ============================================================
// USER LIST (for assignment dropdown)
// ============================================================
let registeredUsers = [];

async function loadRegisteredUsers() {
  // Only ever called from the schedule view (schedules.js), always with a net
  // open -- scope to that net's own org, not the viewer's current_org_id
  // (issue #1 follow-up: matters once a net has been moved to a different
  // org than the one the caller happens to be working as right now).
  const q = currentNetId ? `?net_id=${currentNetId}` : '';
  try { registeredUsers = await apiFetch('/users' + q); }
  catch { registeredUsers = []; }
}

// ============================================================
// LANGUAGES (UI translation via argos-translate, opt-in TRANSLATION_ENABLED)
// Org-scoped (multi-tenancy follow-up): every org admin manages their own
// org's enabled-languages list independently via /orgs/{org_id}/languages.
// ============================================================
const LANG_STATUS_BADGE = () => ({
  pending: `<span class="badge badge-gray">${t('Pending')}</span>`,
  installing: `<span class="badge badge-blue">${t('Installing…')}</span>`,
  ready: `<span class="badge badge-green">${t('Ready')}</span>`,
  error: `<span class="badge badge-red">${t('Error')}</span>`,
});

let _languagesPollTimer = null;

async function loadLanguages() {
  const table = document.getElementById('languages-table');
  const empty = document.getElementById('languages-empty');
  const addCard = document.getElementById('languages-add-card');
  const disabledNote = document.getElementById('languages-disabled-note');
  clearTimeout(_languagesPollTimer);

  let rows;
  try {
    rows = await apiFetch(`/orgs/${currentUser.current_org_id}/languages`);
  } catch (e) {
    toast(e.message, 'error');
    return;
  }

  // This endpoint itself doesn't say whether TRANSLATION_ENABLED is set --
  // an empty list either means "not configured yet" or "configured, nothing
  // enabled yet for this org". POST 503s with a clear message either way, so
  // the add form stays available and simply surfaces that on first use
  // rather than a separate status check here.
  disabledNote.style.display = 'none';
  addCard.style.display = '';

  if (!rows.length) {
    table.style.display = 'none';
    empty.style.display = '';
    return;
  }
  empty.style.display = 'none';
  table.style.display = '';

  document.getElementById('languages-tbody').innerHTML = rows.map(l => `
    <tr>
      <td>${esc(l.display_name)}</td>
      <td class="mono">${esc(l.code)}</td>
      <td>${LANG_STATUS_BADGE()[l.model_status] || esc(l.model_status)}${l.error_message ? ` <span class="text-muted" style="font-size:11px" title="${esc(l.error_message)}">ⓘ</span>` : ''}</td>
      <td><button class="btn btn-ghost btn-sm" onclick="disableLanguage('${esc(l.code)}')">${t('Disable')}</button></td>
    </tr>
  `).join('');

  // Model install + bulk pre-translation run in the background server-side --
  // poll while anything is still pending/installing so the admin sees it
  // flip to Ready without a manual refresh.
  if (rows.some(l => l.model_status === 'pending' || l.model_status === 'installing')) {
    _languagesPollTimer = setTimeout(loadLanguages, 5000);
  }
}

async function enableLanguage() {
  const code = document.getElementById('lang-add-code').value.trim().toLowerCase();
  const name = document.getElementById('lang-add-name').value.trim();
  if (!code || !name) return toast(t('Enter both a language code and a display name'), 'error');
  try {
    await apiFetch(`/orgs/${currentUser.current_org_id}/languages`, { method: 'POST', body: JSON.stringify({ code, display_name: name }) });
    document.getElementById('lang-add-code').value = '';
    document.getElementById('lang-add-name').value = '';
    toast(`${t('Enabling')} ${name} — ${t('installing its model and pre-translating in the background')}`, 'success');
    loadLanguages();
  } catch (e) { toast(e.message, 'error'); }
}

async function disableLanguage(code) {
  if (!confirm(`${t('Disable')} ${code}? ${t("It will stop appearing in your organization's language switcher. Already-translated text stays cached and re-enabling later is instant.")}`)) return;
  try {
    await apiFetch(`/orgs/${currentUser.current_org_id}/languages/${encodeURIComponent(code)}`, { method: 'DELETE' });
    loadLanguages();
  } catch (e) { toast(e.message, 'error'); }
}
