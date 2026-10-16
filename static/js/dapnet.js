// ============================================================
// POCSAG PAGING (DAPNET) — issue follow-up
// ============================================================
// Org-level credentials (Admin), self-service recipient opt-in (Account's
// "I have a DAPNET pager"), net-scoped sending UI here in the check-in tab
// alongside Expected Stations. See routers/dapnet.py.

let dapnetPageRoster = [];      // [{callsign, name}] -- org members with has_dapnet_pager
let dapnetPageLoaded = false;   // load the roster once per session view, on first panel open

function toggleDapnetPagePanel() {
  const body = document.getElementById('dapnet-page-panel-body');
  const icon = document.getElementById('dapnet-page-toggle-icon');
  const open = body.style.display === 'none';
  body.style.display = open ? '' : 'none';
  icon.textContent = open ? '▼' : '▶';
  if (open && !dapnetPageLoaded) loadDapnetPageRoster();
}

async function loadDapnetPageRoster() {
  const el = document.getElementById('dapnet-page-roster');
  try {
    dapnetPageRoster = await apiFetch(`/nets/${currentNetId}/page/eligible`);
    dapnetPageLoaded = true;
    renderDapnetPageRoster();
  } catch (e) {
    el.innerHTML = `<p class="text-muted" style="font-size:12px;margin:0;color:var(--lc-red)">${esc(e.message)}</p>`;
  }
}

function renderDapnetPageRoster() {
  const el = document.getElementById('dapnet-page-roster');
  if (!dapnetPageRoster.length) {
    el.innerHTML = `<p class="text-muted" style="font-size:12px;margin:0">${t("No one's opted in to paging yet — members can turn this on under Account.")}</p>`;
    return;
  }
  el.innerHTML = dapnetPageRoster.map(st => `
    <label style="display:flex;align-items:center;gap:8px;padding:4px 0;font-size:13px;cursor:pointer">
      <input type="checkbox" class="dapnet-row-checkbox" data-callsign="${esc(st.callsign)}" style="accent-color:var(--lc-orange);width:15px;height:15px" />
      <span class="callsign">${esc(st.callsign)}</span>
      <span style="color:var(--text-muted);font-size:12px">${esc(st.name || '')}</span>
    </label>
  `).join('');
}

function updateDapnetPageCharCount() {
  const len = document.getElementById('dapnet-page-text').value.length;
  const countEl = document.getElementById('dapnet-page-char-count');
  countEl.textContent = `${len} / 80`;
  countEl.style.color = len > 80 ? 'var(--lc-red)' : '';
}

async function sendDapnetPage() {
  const selected = Array.from(document.querySelectorAll('.dapnet-row-checkbox:checked')).map(cb => cb.dataset.callsign);
  const adhoc = document.getElementById('dapnet-page-adhoc-callsign').value.trim().toUpperCase();
  const callsigns = adhoc ? [...selected, adhoc] : selected;
  if (!callsigns.length) return toast(t('Select at least one recipient'), 'error');
  const text = document.getElementById('dapnet-page-text').value.trim();
  if (!text) return toast(t('Message text is required'), 'error');
  const emergency = document.getElementById('dapnet-page-emergency').checked;

  const recipientList = callsigns.join(', ');
  const confirmMsg = emergency
    ? `${t('Send this as an EMERGENCY page (priority alert tone) to')} ${recipientList}?`
    : `${t('Send this page to')} ${recipientList}?`;
  if (!confirm(confirmMsg)) return;

  try {
    await apiFetch(`/nets/${currentNetId}/page`, {
      method: 'POST',
      body: JSON.stringify({ callsigns, text, emergency }),
    });
    toast(t('Page sent'), 'success');
    document.getElementById('dapnet-page-text').value = '';
    document.getElementById('dapnet-page-adhoc-callsign').value = '';
    document.getElementById('dapnet-page-emergency').checked = false;
    updateDapnetPageCharCount();
    document.querySelectorAll('.dapnet-row-checkbox:checked').forEach(cb => cb.checked = false);
  } catch (e) { toast(e.message, 'error'); }
}
