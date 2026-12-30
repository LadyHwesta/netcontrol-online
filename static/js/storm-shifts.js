// ============================================================
// STORM WATCH SHIFTS — when net control is needed, and who has signed up.
// The same list is on the net's Schedule tab and in a live session.
// ============================================================
let stormShifts = null;       // last answer from /nets/<id>/storm-shifts
let stormShiftsNet = null;    // the net it's for

const stormShiftPlaces = () => ['storm-shifts-net', 'storm-shifts-live'].map(id => document.getElementById(id));

async function loadStormShifts() {
  const id = currentNetId, on = !!stormNet().storm_watch;
  stormShiftPlaces().forEach(el => { el.style.display = on ? '' : 'none'; });
  if (stormShiftsNet !== id) { stormShifts = null; stormShiftsNet = id; stormShiftPlaces().forEach(el => { el.innerHTML = ''; }); }
  if (!on) return;
  let answer;
  try { answer = await apiFetch(`/nets/${id}/storm-shifts`); } catch { return; }
  if (id !== currentNetId || JSON.stringify(answer) === JSON.stringify(stormShifts)) return;
  stormShifts = answer;
  renderStormShifts();
}
// Other people sign up while this is open.
setInterval(() => { if (!document.hidden && stormShiftPlaces().some(el => el.offsetParent)) loadStormShifts(); }, 20000);

function stormShiftTime(s) {
  const from = new Date(s.starts_at), to = new Date(s.ends_at);
  const day = d => d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const time = d => d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  return `${day(from)}, ${time(from)} – ${day(to) === day(from) ? '' : day(to) + ', '}${time(to)}`;
}

function renderStormShifts() {
  const { can_manage, shifts } = stormShifts;
  // One who handed off early is no longer on.
  const onNow = [...shifts].filter(s => s.signed_on_at).sort((a, b) => new Date(b.signed_on_at) - new Date(a.signed_on_at))[0];
  const open = shifts.filter(s => !s.callsign).length;
  const btn = (action, text, cls = 'btn-ghost') => `<button type="button" class="btn ${cls} btn-sm" onclick="${action}">${text}</button>`;
  const html = `<div class="card" style="padding:12px;margin-bottom:12px">
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px">
      <strong style="font-size:13px;color:var(--lc-orange);letter-spacing:.05em">${t('⛈️ NET CONTROL SHIFTS')}</strong>
      ${open ? `<span style="font-size:12px;color:var(--lc-red);font-weight:700">${tn(open, '{n} still needs someone', '{n} still need someone')}</span>` : ''}
      ${can_manage ? `<span style="margin-left:auto">${btn('openStormShiftsAdd()', t('+ Add Shifts'), 'btn-primary')}</span>` : ''}
    </div>
    ${shifts.map(s => `<div class="storm-shift" data-id="${s.id}" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 0;border-top:1px solid var(--border)">
      <span style="font-size:13px;min-width:210px">🕐 ${esc(stormShiftTime(s))}</span>
      <span style="flex:1;min-width:150px;font-size:13px;overflow-wrap:anywhere">${s.callsign
        ? `<span class="callsign">${esc(s.callsign)}</span>${s.name ? ` ${esc(s.name)}` : ''}${s === onNow ? ` <span style="color:var(--lc-green);font-weight:700">🟢 ${t('On now')}</span>` : ''}`
        : `<span style="color:var(--lc-red);font-weight:700">${t('Net control needed')}</span>`}</span>
      ${!s.callsign ? btn(`stormShiftSignUp(${s.id}, true)`, t('Sign me up'), 'btn-primary') : s.mine && !s.signed_on_at ? btn(`stormShiftSignUp(${s.id}, false)`, t("I can't make it")) : ''}
      ${can_manage ? btn(`openStormShiftEdit(${s.id})`, t('Change')) : ''}
    </div>`).join('') || `<p class="text-muted" style="font-size:13px;margin:0">${can_manage ? t('No shifts yet. Add the times net control is needed, and people can sign up for them.') : t('No shifts yet.')}</p>`}
  </div>`;
  stormShiftPlaces().forEach(el => { el.innerHTML = html; });
}

async function stormShiftSend(path, method, body) {
  try {
    await apiFetch(path, { method, ...(body && { body: JSON.stringify(body) }) });
    return true;
  } catch (e) {
    toast(e instanceof TypeError ? t('No connection: that change was not saved') : e.message, 'error');
  } finally { await loadStormShifts(); }
}

async function stormShiftSignUp(id, on) {
  if (!on && !confirm(t('Give this shift back? It will show as needing someone.'))) return;
  if (await stormShiftSend(`/storm-shifts/${id}/sign-up`, on ? 'POST' : 'DELETE')) {
    toast(on ? t('You have this shift, as') + ' ' + stormShifts.callsign : t('Shift given back'), 'success');
  }
}

// datetime-local boxes hold this computer's own time
function stormLocal(d) { return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); }
const stormShiftBox = f => document.getElementById('storm-shift-' + f);
const stormShiftTimeBoxes = (from, to) => `<div class="form-row">
    <div class="form-group"><label for="storm-shift-from">${t('From')}</label><input class="form-control" type="datetime-local" id="storm-shift-from" value="${stormLocal(from)}" /></div>
    <div class="form-group"><label for="storm-shift-to">${t('Until')}</label><input class="form-control" type="datetime-local" id="storm-shift-to" value="${stormLocal(to)}" /></div>
  </div>`;
function stormShiftTimes() {
  const [from, to] = ['from', 'to'].map(f => new Date(stormShiftBox(f).value));
  if (isNaN(from) || isNaN(to)) { toast(t('Choose the start and the end'), 'error'); return null; }
  if (to <= from) { toast(t('The end has to be after the start'), 'error'); return null; }
  return { starts_at: from.toISOString(), ends_at: to.toISOString() };
}

function openStormShiftsAdd() {
  // Carries on where the schedule ends, or starts at the next full hour.
  const last = stormShifts.shifts.reduce((max, s) => Math.max(max, new Date(s.ends_at)), 0);
  const from = new Date(last || Math.ceil(Date.now() / 3600000) * 3600000);
  paperModal('storm-shift-modal', t('Add Shifts'), `
    <p style="margin:0 0 12px;font-size:13px;line-height:1.5">${t('The whole time net control is needed. It is divided into shifts of the length you choose, and people sign up for them.')}</p>
    ${stormShiftTimeBoxes(from, new Date(from.getTime() + 8 * 3600000))}
    <div class="form-group mb-0"><label for="storm-shift-minutes">${t('Length of each shift')}</label>
      <select class="form-control" id="storm-shift-minutes">${[30, 60, 90, 120, 180, 240, 360, 480, 720]
        .map(m => `<option value="${m}" ${m === 120 ? 'selected' : ''}>${m < 60 ? tn(m, '{n} minute', '{n} minutes') : tn(m / 60, '{n} hour', '{n} hours')}</option>`).join('')}</select></div>`,
    `<button class="btn btn-ghost" onclick="closePaperModal('storm-shift-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" onclick="saveStormShiftsAdd(this)">${t('Add')}</button>`);
}
async function saveStormShiftsAdd(btn) {
  const times = stormShiftTimes();
  if (!times) return;
  btn.disabled = true;
  if (await stormShiftSend(`/nets/${currentNetId}/storm-shifts`, 'POST', { ...times, minutes: +stormShiftBox('minutes').value })) closePaperModal('storm-shift-modal');
  btn.disabled = false;
}

function openStormShiftEdit(id) {
  const s = stormShifts.shifts.find(x => x.id === id);
  if (!s) return;
  const heard = [...new Map((currentSessionId ? lastKnownCheckins : []).map(c => [c.callsign, c])).keys()];
  paperModal('storm-shift-modal', t('Change Shift'), `
    <div class="form-row">
      <div class="form-group"><label for="storm-shift-callsign">${t('Call sign (empty = open again)')}</label>
        <input class="form-control mono" id="storm-shift-callsign" list="storm-shift-heard" maxlength="20" value="${esc(s.callsign || '')}" style="text-transform:uppercase" autocomplete="off" oninput="onStormShiftCallsign()" />
        <datalist id="storm-shift-heard">${heard.map(c => `<option value="${esc(c)}"></option>`).join('')}</datalist></div>
      <div class="form-group"><label for="storm-shift-name">${t('Name')}</label>
        <input class="form-control" id="storm-shift-name" maxlength="100" value="${esc(s.name || '')}" autocomplete="off" /></div>
    </div>
    ${stormShiftTimeBoxes(new Date(s.starts_at), new Date(s.ends_at))}`,
    `<button class="btn btn-danger" style="margin-right:auto" onclick="removeStormShift(${id})">${t('Remove shift')}</button>
     <button class="btn btn-ghost" onclick="closePaperModal('storm-shift-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" onclick="saveStormShiftEdit(${id}, this)">${t('Save')}</button>`);
  stormShiftBox('callsign').focus();
  stormShiftBox('callsign').select();
}
// The name belongs to the call sign: someone else's mustn't stay behind.
function onStormShiftCallsign() {
  const cs = stormShiftBox('callsign').value.trim().toUpperCase();
  const known = (currentSessionId ? lastKnownCheckins : []).find(c => c.callsign === cs) || stormShifts.shifts.find(s => s.callsign === cs);
  stormShiftBox('name').value = known && known.name || '';
}
async function saveStormShiftEdit(id, btn) {
  const times = stormShiftTimes();
  if (!times) return;
  btn.disabled = true;
  if (await stormShiftSend(`/storm-shifts/${id}`, 'PUT', { ...times, callsign: stormShiftBox('callsign').value, name: stormShiftBox('name').value })) closePaperModal('storm-shift-modal');
  btn.disabled = false;
}
async function removeStormShift(id) {
  if (!confirm(t('Remove this shift from the schedule?'))) return;
  if (await stormShiftSend(`/storm-shifts/${id}`, 'DELETE')) closePaperModal('storm-shift-modal');
}

// For the hand-off form: whoever has the next shift, if it's about time.
function nextStormShift() {
  if (!stormNet().storm_watch || !stormShifts || stormShiftsNet !== currentNetId) return null;
  return stormShifts.shifts.find(s => s.callsign && !s.signed_on_at && new Date(s.starts_at) <= Date.now() + 3600000) || null;
}
