// ============================================================
// JOIN OR CREATE AN ORGANIZATION, for someone already signed in.
// Registration has its own version of this choice (auth.js). Used on the
// Account page, and in place of My Nets for someone with no organization.
// ============================================================
async function renderJoinOrg(container) {
  let open = [], mine = [], waiting = [];
  try {
    [open, mine, waiting] = await Promise.all([
      apiFetch('/orgs?registration_open=true'), apiFetch('/orgs/mine'), apiFetch('/orgs/requests'),
    ]);
  } catch (e) {
    container.innerHTML = `<p class="text-muted">${esc(e.message)}</p>`;
    return;
  }
  const taken = new Set([...mine, ...waiting].map(o => o.id));
  const options = open.filter(o => !taken.has(o.id));
  container.innerHTML = `
    ${mine.length ? `<p style="font-size:13px;margin:0 0 10px">${t('You belong to:')} ${mine.map(o => `<strong>${esc(o.name)}</strong>`).join(', ')}</p>` : ''}
    ${waiting.length ? `<p style="font-size:13px;margin:0 0 10px">⏳ ${t('Waiting for approval:')} ${waiting.map(o => `<strong>${esc(o.name)}</strong>`).join(', ')}</p>` : ''}
    <div class="form-group">
      <label for="join-org-select">${t('Ask to join an organization')}</label>
      ${options.length ? `<div style="display:flex;gap:8px">
        <select class="form-control" id="join-org-select" style="flex:1"><option value="">${t('Choose one…')}</option>
          ${options.map(o => `<option value="${esc(o.slug)}">${esc(o.name)}</option>`).join('')}</select>
        <button class="btn btn-primary btn-sm" id="join-org-btn">${t('Ask to join')}</button></div>
        <div class="text-muted" style="font-size:11px;margin-top:4px">${t('One of its admins has to approve you.')}</div>`
      : `<div class="text-muted" style="font-size:12px">${t("There are no others open to join. An invite-only organization's admin can add you.")}</div>`}
    </div>
    <div class="form-group">
      <label for="new-org-name">${t('Or create a new one')}</label>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <input class="form-control" id="new-org-name" placeholder="${t('e.g. Snohomish County ARES')}" style="flex:1;min-width:180px" />
        <input class="form-control" id="new-org-website" type="url" aria-label="${t('Organization website URL')}" placeholder="${t('Organization website URL')}" style="flex:1;min-width:180px" />
        <button class="btn btn-ghost btn-sm" id="new-org-btn">${t('Ask to create')}</button>
      </div>
      <div class="text-muted" style="font-size:11px;margin-top:4px">${t("You'll be its admin once the site's admin approves it.")}</div>
    </div>`;

  async function send(btn, body) {
    btnLoading(btn, true);
    try {
      const org = await apiFetch('/orgs/join', { method: 'POST', body: JSON.stringify(body) });
      toast(`${t('Request sent:')} ${org.name}`, 'success');
      renderJoinOrg(container);
    } catch (e) {
      toast(e.message, 'error');
      btnLoading(btn, false);
    }
  }
  const joinBtn = container.querySelector('#join-org-btn');
  if (joinBtn) joinBtn.onclick = () => {
    const org_slug = container.querySelector('#join-org-select').value;
    if (!org_slug) return toast(t('Choose an organization'), 'error');
    send(joinBtn, { org_slug });
  };
  const newBtn = container.querySelector('#new-org-btn');
  newBtn.onclick = () => {
    const org_name = container.querySelector('#new-org-name').value.trim();
    const org_website_url = container.querySelector('#new-org-website').value.trim();
    if (!org_name || !org_website_url) return toast(t('New organization needs a name and a website URL'), 'error');
    send(newBtn, { org_name, org_website_url });
  };
}

// Takes the place of the net list. Returns true if it did.
async function showNoOrganization() {
  let mine;
  try { mine = await apiFetch('/orgs/mine'); } catch { return false; }   // offline: carry on with what's cached
  if (mine.some(o => o.id === currentUser.current_org_id)) return false;
  if (mine.length) {
    currentUser = await apiFetch('/auth/current-org', { method: 'PATCH', body: JSON.stringify({ org_id: mine[0].id }) });
    return false;
  }
  if (currentUser.is_admin) { window.location.href = '/system'; return true; }
  const content = document.getElementById('content');
  for (const child of content.children) child.style.display = 'none';
  const box = document.createElement('div');
  box.innerHTML = `<h2 class="section-title">${t('Choose an Organization')}</h2>
    <div class="card"><p style="font-size:13px;margin:0 0 14px">${t("Nets belong to an organization, and you're not in one yet.")}</p><div id="join-org-box"></div></div>`;
  content.appendChild(box);
  await renderJoinOrg(box.querySelector('#join-org-box'));
  return true;
}
