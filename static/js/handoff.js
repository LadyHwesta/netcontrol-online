// ============================================================
// SHIFT CHANGES — shown above the check-in form some minutes ahead (the net's
// handoff_minutes), with the hand-off right there, so net control doesn't have
// to keep an eye on the shifts tab. Covers net control and tactical positions.
// ============================================================
const HANDOFF_LATE = 2 * 3600000;   // a planned time this long past is left alone
let handoffForm = null;             // key of the change whose form is open
let handoffDrawn = '';
const handoffHidden = new Set();    // Hide: until its time comes, then for good

const sameCall = (a, b) => (a || '').toUpperCase() === (b || '').toUpperCase();

function handoffsDue(now = Date.now()) {
  const lead = (stormNet().handoff_minutes ?? 10) * 60000;
  if (!lead || !currentSessionId || !currentSessionHasShifts || !currentSessionData || currentSessionData.ended_at) return [];
  const soon = at => new Date(at).getTime() <= now + lead;
  const due = [];
  const add = (kind, id, position, at, who, more = {}) => {
    const late = new Date(at).getTime() <= now;
    const key = `${currentSessionId}:${kind}:${id}:${at}`;
    if (!handoffHidden.has(`${key}:${late}`)) due.push({ key, late, kind, id, position, at, callsign: who.callsign || '', name: who.name || '', ...more });
  };

  const nc = tacticalPositions.find(p => p.is_net_control);
  if (stormNet().storm_watch && stormShifts && stormShiftsNet === currentNetId && stormShifts.shifts.length) {
    const shift = stormShifts.shifts.filter(s => soon(s.starts_at) && new Date(s.ends_at) > now).pop();
    // Nothing to do once someone is on it, or on a later one, or for whoever just carries on.
    if (shift && !stormShifts.shifts.some(s => s.signed_on_at && s.starts_at >= shift.starts_at) && !(shift.callsign && nc && sameCall(shift.callsign, nc.current_callsign))) {
      add('storm', shift.id, nc, shift.starts_at, shift);
    }
  } else if (nc) {
    const planned = [...netControlShifts].sort((a, b) => new Date(a.scheduled_start) - new Date(b.scheduled_start)).filter(s => soon(s.scheduled_start));
    const shift = planned[planned.length - 1];
    if (shift && now - new Date(shift.scheduled_start) < HANDOFF_LATE && !handoffTaken(nc, shift.callsign, shift.scheduled_start)) {
      add('nc', shift.id, nc, shift.scheduled_start, shift, { done: planned.map(s => s.id) });
    }
  }
  for (const p of tacticalPositions) {
    if (p.is_net_control || !p.scheduled_start || !p.assigned_callsign || !soon(p.scheduled_start)) continue;
    if (now - new Date(p.scheduled_start) >= HANDOFF_LATE || handoffTaken(p, p.assigned_callsign, p.scheduled_start)) continue;
    add('position', p.id, p, p.scheduled_start, { callsign: p.assigned_callsign, name: p.assigned_name });
  }
  return due;
}

// Whoever was planned is on already, or somebody signed on since then.
function handoffTaken(p, callsign, at) {
  return !!p.current_callsign && (sameCall(p.current_callsign, callsign) || new Date(p.signed_on_at) >= new Date(at));
}

function handoffWhen(at) {
  const minutes = Math.round((new Date(at) - Date.now()) / 60000);
  return minutes > 0 ? tn(minutes, 'in {n} minute', 'in {n} minutes') : minutes === 0 ? t('now') : tn(-minutes, '{n} minute late', '{n} minutes late');
}

const handoffPerson = (callsign, name) => `<strong>${esc(callsign)}</strong>${name ? ` (${esc(name)})` : ''}`;

function handoffHtml(h) {
  const p = h.position;
  const time = new Date(h.at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  const isNc = h.kind !== 'position';
  const title = isNc ? t('🎙 Net control changes at {time}') : t('📍 {position} changes at {time}');
  const now = p && p.current_callsign;
  const who = !h.callsign ? `<strong>${t('Nobody has signed up for the next shift.')}</strong>`
    : now ? t('{next} takes over from {now}.').replace('{next}', () => handoffPerson(h.callsign, h.name)).replace('{now}', () => handoffPerson(p.current_callsign, p.current_name))
    : t('{next} signs on.').replace('{next}', () => handoffPerson(h.callsign, h.name));
  const open = handoffForm === h.key;
  const key = esc(h.key);
  return `<div class="handoff${h.late ? ' late' : ''}" data-key="${key}">
    <div class="handoff-line">
      <strong role="alert">${esc(title.replace('{position}', () => p ? p.tactical_callsign : '').replace('{time}', time))}</strong>
      <span class="handoff-when"></span>
      <span class="handoff-who">${who}</span>
      <span class="handoff-buttons">
        ${p && !open ? `<button type="button" class="btn btn-primary btn-sm" onclick="openHandoff('${key}')">🔄 ${now ? t('Hand over') : t('Sign on')}</button>` : ''}
        ${h.kind === 'storm' && !h.callsign ? `<button type="button" class="btn btn-ghost btn-sm" onclick="stormShiftSignUp(${h.id}, true)">${t('Sign me up')}</button>` : ''}
        <button type="button" class="btn btn-ghost btn-sm" onclick="hideHandoff('${key}')">${t('Hide')}</button>
      </span>
    </div>
    ${open ? `<div class="handoff-form">
      <div class="form-group"><label for="handoff-callsign">${t('Who is taking over')}</label>
        <input class="form-control mono" id="handoff-callsign" maxlength="20" value="${esc(h.callsign)}" placeholder="${t('Call sign')}" autocomplete="off" style="text-transform:uppercase" /></div>
      <div class="form-group"><label for="handoff-name">${t('Name')}</label>
        <input class="form-control" id="handoff-name" maxlength="100" value="${esc(h.name)}" autocomplete="off" /></div>
      <button type="button" class="btn btn-primary" onclick="confirmHandoff(this)">${t('Confirm')}</button>
      <button type="button" class="btn btn-ghost" onclick="openHandoff(null)">${t('Cancel')}</button>
    </div>` : ''}
  </div>`;
}

function renderHandoffs() {
  const el = document.getElementById('handoff-panel');
  const due = handoffsDue();
  if (handoffForm && !due.some(h => h.key === handoffForm)) handoffForm = null;
  const html = due.map(handoffHtml).join('');
  // Only when something changed: it would lose what's being typed, and be read out again.
  if (html !== handoffDrawn) {
    const typed = ['callsign', 'name'].map(f => document.getElementById('handoff-' + f)?.value);
    const kept = el.dataset.form === (handoffForm || '') && handoffForm;
    const focused = document.activeElement && el.contains(document.activeElement) ? document.activeElement.id : '';
    el.innerHTML = handoffDrawn = html;
    el.style.display = due.length ? '' : 'none';
    el.dataset.form = handoffForm || '';
    if (kept) ['callsign', 'name'].forEach((f, i) => { document.getElementById('handoff-' + f).value = typed[i]; });
    if (focused) document.getElementById(focused)?.focus();
    const callsign = document.getElementById('handoff-callsign');
    if (callsign) callsign.oninput = onHandoffCallsign;
    onEnter(['handoff-callsign', 'handoff-name'], () => confirmHandoff(el.querySelector('.handoff-form .btn-primary')));
  }
  due.forEach((h, i) => { el.children[i].querySelector('.handoff-when').textContent = handoffWhen(h.at); });
}

function openHandoff(key) {
  handoffForm = key;
  renderHandoffs();
  if (key) document.getElementById('handoff-callsign').focus();
}

function hideHandoff(key) {
  const h = handoffsDue().find(x => x.key === key);
  if (h) handoffHidden.add(`${key}:${h.late}`);
  if (handoffForm === key) handoffForm = null;
  renderHandoffs();
}

// The name belongs to the call sign: someone else's mustn't stay behind.
function onHandoffCallsign() {
  const cs = document.getElementById('handoff-callsign').value.trim();
  const h = handoffsDue().find(x => x.key === handoffForm);
  const known = h && sameCall(h.callsign, cs) ? h : lastKnownCheckins.find(c => sameCall(c.callsign, cs));
  document.getElementById('handoff-name').value = known && known.name || '';
}

async function confirmHandoff(btn) {
  const h = handoffsDue().find(x => x.key === handoffForm);
  if (!h || btn.disabled) return;
  const callsign = document.getElementById('handoff-callsign').value.trim().toUpperCase();
  const name = document.getElementById('handoff-name').value.trim() || null;
  if (!callsign) return toast(t('Callsign required'), 'error');
  btn.disabled = true;
  try {
    await apiFetch(`/tactical-positions/${h.position.id}/sign-on`, { method: 'POST', body: JSON.stringify({ callsign, name }) });
    // Planned net control shifts are used up; a Storm Watch net's are marked by the server.
    for (const id of h.done || []) { try { await apiFetch(`/net-control-shifts/${id}`, { method: 'DELETE' }); } catch {} }
    handoffHidden.add(`${h.key}:true`).add(`${h.key}:false`);   // somebody else may be standing in
    handoffForm = null;
    toast(`${callsign} ${t('signed on')}`, 'success');
    await loadTacticalPositions();
    await loadCheckins();
  } catch (e) {
    toast(e instanceof TypeError ? t('No connection: that change was not saved') : e.message, 'error');
    btn.disabled = false;
  }
}

const handoffWatching = () => currentSessionId && currentSessionHasShifts && currentSessionData && !currentSessionData.ended_at
  && document.getElementById('live-session-panel').offsetParent;
setInterval(renderHandoffs, 5000);
// Someone else may change the schedule, or take over from their own computer.
function pollHandoffs() { if (handoffWatching() && !document.hidden) loadTacticalPositions(true); }
setInterval(pollHandoffs, 20000);
document.addEventListener('visibilitychange', pollHandoffs);
