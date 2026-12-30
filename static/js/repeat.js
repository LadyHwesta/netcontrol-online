// ============================================================
// REPEATING MESSAGE — read out by net control every so many minutes. The text
// and the time are the net's (Net Script tab); when it was last read is kept
// on the session, so a reload or a second operator sees the same timer.
// ============================================================
let repeatSession = null;    // id of the live session the timer is for, or null
let repeatEvery = 0;         // ms
let repeatFrom = 0;          // the time on this computer the timer counts from
let repeatCount = 0;
let repeatUnsent = false;    // read while there was no connection
let repeatClicks = 0;        // an answer asked for before a click is out of date
let repeatShown = false;     // the text, while it isn't due

const repeatEl = id => document.getElementById('repeat-' + id);

// Net form
function fillRepeatSettings(n) {
  document.getElementById('net-repeat-message').value = n.repeat_message || '';
  document.getElementById('net-repeat-minutes').value = n.repeat_minutes || 10;
}
function readRepeatSettings() {
  const repeat_message = document.getElementById('net-repeat-message').value.trim() || null;
  return { repeat_message, repeat_minutes: repeat_message ? parseInt(document.getElementById('net-repeat-minutes').value, 10) : null };
}

// Live session. s is null, or has ended, when there's nothing to time.
function startRepeatTimer(s) {
  const net = nets.find(n => n.id === currentNetId) || {};
  const on = !!(s && net.repeat_message && !s.ended_at);
  if (on && repeatSession === s.id && repeatUnsent) return;   // reloading it would lose the click
  repeatSession = on ? s.id : null;
  repeatUnsent = repeatShown = false;
  repeatClicks++;
  repeatEl('panel').style.display = on ? '' : 'none';
  if (!on) return;
  repeatEvery = net.repeat_minutes * 60000;
  repeatFrom = new Date(s.started_at).getTime();   // until the server answers
  repeatCount = 0;
  renderRepeatText(s);
  tickRepeat();
  syncRepeat();
}

function renderRepeatText(s) {
  const net = nets.find(n => n.id === currentNetId);
  if (net && net.repeat_message) repeatEl('text').innerHTML = scriptHtml(net.repeat_message, scriptVarsForSession(s));
}

async function syncRepeat() {
  const sid = repeatSession, clicks = repeatClicks;
  if (!sid) return;
  try {
    const body = JSON.stringify({ seconds_ago: Math.max(0, Math.round((Date.now() - repeatFrom) / 1000)) });
    const now = await apiFetch(`/sessions/${sid}/repeat-message`, repeatUnsent ? { method: 'POST', body } : {});
    if (sid !== repeatSession || clicks !== repeatClicks) return;
    repeatUnsent = false;
    const from = Date.now() - now.seconds_ago * 1000;
    if (now.count !== repeatCount || Math.abs(from - repeatFrom) > 2000) repeatFrom = from;
    repeatCount = now.count;
    tickRepeat();
  } catch (e) {
    if (e instanceof TypeError || !repeatUnsent || clicks !== repeatClicks) return;   // no connection: tried again soon
    repeatUnsent = false;
    toast(e.message, 'error');
  }
}
setInterval(() => { if (repeatSession && repeatSession === currentSessionId && (repeatUnsent || !document.hidden)) syncRepeat(); }, 15000);
window.addEventListener('online', () => syncRepeat());

function markRepeatRead() {
  repeatFrom = Date.now();
  repeatClicks++;
  repeatUnsent = true;
  repeatShown = false;
  tickRepeat();
  syncRepeat();
}

function toggleRepeatText() { repeatShown = !repeatShown; tickRepeat(); }

function tickRepeat() {
  if (!repeatSession) return;
  const left = Math.ceil((repeatFrom + repeatEvery - Date.now()) / 1000);
  const due = left <= 0;
  const clock = n => `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
  repeatEl('panel').classList.toggle('due', due);
  // Written once when it comes due, so a screen reader says it once.
  const alert = due ? t('📢 READ THIS MESSAGE NOW') : '';
  if (repeatEl('alert').textContent !== alert) repeatEl('alert').textContent = alert;
  repeatEl('countdown').textContent = due ? t('due {time} ago').replace('{time}', clock(-left)) : t('🔁 Repeating message in {time}').replace('{time}', clock(left));
  repeatEl('count').textContent = repeatCount ? tn(repeatCount, 'read {n} time', 'read {n} times') : '';
  repeatEl('text').style.display = due || repeatShown ? '' : 'none';
  repeatEl('toggle').style.display = due ? 'none' : '';
  repeatEl('toggle').textContent = repeatShown ? t('Hide') : t('Show');
}
setInterval(tickRepeat, 1000);
