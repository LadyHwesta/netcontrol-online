// ============================================================
// TIPS & TOUR — short explanations on fields and buttons, and a walk around
// the screen. Tips are off unless somebody turns them on (saved on the
// account). Everybody is told about them once, in a window after signing in.
// ============================================================
const TIPS = {
  // Check-in form
  '#ci-call': () => t('The station calling in. Type the whole call sign, or just the end of it, and pick from the list.'),
  '#ci-name': () => t('Filled in by itself when the call sign is found. Change it if they go by another name.'),
  '#ci-sig': () => t('How well you hear them, if your net gives signal reports. 59 is loud and clear.'),
  '#ci-comments': () => t('Anything worth keeping with this check-in, such as where they are or how they are operating.'),
  '#ci-zone': () => t('The evacuation zone the station is in, if you know it.'),
  '#ci-dmr-tg': () => t('The DMR talk group they are using.'),
  '#ci-dmr-region': () => t('The state or region they are calling from.'),
  '#ci-traffic-group': () => t('Tick this if they have a message to pass or something to announce. Their call sign goes in a red bar so you remember to come back to them.'),
  '#ci-add': () => t('Adds the station to the list. Pressing Enter in the call sign box does the same.'),
  // Top of the session
  '#net-control-mode-btn': () => t('A simpler screen with big buttons, for running the net from a phone.'),
  '#end-session-btn': () => t('Closes the net for everybody. Nobody can check in after that.'),
  '[onclick="openICS205(currentSessionId)"]': () => t('The net log as a form you can print or save.'),
  '[onclick="exportSession()"]': () => t('Downloads the check-ins as a spreadsheet file.'),
  '[onclick="openPaperPrint(true)"]': () => t('Prints the script and a roster with everyone checked in so far. Handy when someone has to take over without a computer.'),
  '[onclick="openPaperScan()"]': () => t('Reads a photo or scan of a printed roster, so nobody has to type in what was written on it.'),
  '[onclick="openCheckinImportModal()"]': () => t('Adds a list of check-ins from a spreadsheet file.'),
  '#repeat-read': () => t('Press this after reading the message on the air. The timer starts again.'),
  '#session-tab-schedule-btn': () => t('Who has net control and when, and where to hand it over.'),
  // Storm reports
  '#storm-callsign': () => t('The station making the report.'),
  '#storm-trained': () => t('Tick this if they have taken Weather Service spotter training. Forecasters give those reports more weight.'),
  '#storm-urgent': () => t('For something dangerous right now, such as a tornado or people in trouble.'),
  '#storm-time': () => t('When they saw it, if that was not just now.'),
  '#storm-kind': () => t('What happened. The boxes beside it change to fit.'),
  '#storm-measured': () => t('Measured means with a gauge or a ruler. Anything else is an estimate.'),
  '#storm-place': () => t('A town, a crossroads, or something like "3 miles north of Forestville". The pin goes on the map by itself. The public can see this.'),
  '#storm-description': () => t('A few words the public can read. Leave out names and addresses.'),
  '#storm-notes': () => t('Only people who can open this net see these.'),
  // Expected stations, messages
  '#exp-min': () => t('Only list stations that checked in at least this many times.'),
  '#exp-weeks': () => t('How far back to count check-ins.'),
  '#tm-number': () => t('The number you or the sender gave this message.'),
  '#tm-origin': () => t('The station the message comes from.'),
  '#tm-dest': () => t('Who the message is for.'),
  // Positions and shifts
  '#tac-pos-callsign': () => t('What the position is called on the air, such as SHELTER 1.'),
  '#tac-pos-assigned-callsign': () => t('Who is planned for it. With a time as well, you are told by the check-in form shortly before.'),
  '#nc-shift-callsign': () => t('Who has net control next. You are told by the check-in form shortly before it starts.'),
  '#handoff-callsign': () => t('Change this if somebody else is taking over instead.'),
  // Starting a session
  '#new-session-name': () => t('A name for this one net, if you want one. Without it the session gets a number.'),
  '#new-session-ncs-callsign': () => t('Only if somebody other than the person signed up is running it.'),
  '#new-session-is-activation': () => t('For a real incident or a drill. Adds positions that people sign on and off.'),
  '[onclick="toggleStartSessionForm()"]': () => t('Puts the net on the air here and opens the check-in screen.'),
  '[onclick="toggleLogOfflineForm()"]': () => t('For a net that is already over: enter its check-ins afterwards.'),
  // Net form
  '#net-name': () => t('What the net is called, as people will see it.'),
  '#net-freq': () => t('The frequency or repeater, written the way you want people to read it.'),
  '#net-ares': () => t('Turn this on for emergency nets. A routine net does not need it.'),
  '#net-storm-watch': () => t('Turn this on if the net collects storm reports.'),
  '#net-handoff-minutes': () => t('How early the next shift shows up by the check-in form, so nobody has to watch the clock.'),
  '#net-reminder-enabled': () => t('Emails whoever signed up, so they do not forget.'),
};

const tipsOn = () => !!(currentUser && currentUser.tips);

async function saveTips(on) {
  if (currentUser) currentUser.tips = on;
  hideTip();
  document.getElementById('tips-offer').style.display = 'none';
  try { await apiFetch('/auth/tips', { method: 'PATCH', body: JSON.stringify({ tips: on }) }); }
  catch (e) { toast(t('Could not save that:') + ' ' + e.message, 'error'); }
}

// ---- Tips ----
let tipFor = null, tipTimer = null;

function findTip(target) {
  if (!tipsOn() || !target || !target.closest || document.getElementById('tour')) return null;
  for (const selector in TIPS) {
    const el = target.closest(selector) || (target.closest('label')?.control?.matches(selector) ? target.closest('label').control : null);
    if (el) return [el, TIPS[selector]()];
  }
  return null;
}

function hideTip() {
  clearTimeout(tipTimer);
  if (tipFor) tipFor.removeAttribute('aria-describedby');
  tipFor = null;
  document.getElementById('tip')?.remove();
}

function showTip([el, text]) {
  if (tipFor === el) return;
  hideTip();
  const tip = document.createElement('div');
  tip.id = 'tip';
  tip.setAttribute('role', 'tooltip');
  tip.textContent = text;
  document.body.appendChild(tip);
  tipFor = el;
  if (!el.hasAttribute('aria-describedby')) el.setAttribute('aria-describedby', 'tip');
  // Above the field and its label: what's found for a call sign opens below it.
  const box = (el.closest('.form-group') || el).getBoundingClientRect(), size = tip.getBoundingClientRect();
  const above = box.top - size.height - 8;
  tip.style.top = `${above > 4 ? above : el.getBoundingClientRect().bottom + 8}px`;
  tip.style.left = `${Math.max(8, Math.min(box.left, document.documentElement.clientWidth - size.width - 8))}px`;
}

document.addEventListener('mouseover', e => {
  const found = findTip(e.target);
  clearTimeout(tipTimer);
  if (found) { if (found[0] !== tipFor) tipTimer = setTimeout(() => { if (found[0].isConnected) showTip(found); }, 400); }
  else if (tipFor && tipFor !== document.activeElement) hideTip();
});
document.addEventListener('focusin', e => { const found = findTip(e.target); if (found) showTip(found); else hideTip(); });
document.addEventListener('focusout', hideTip);
document.addEventListener('click', e => { if (tipFor && e.target.closest('button')) hideTip(); });
document.addEventListener('scroll', hideTip, { capture: true, passive: true });

// ---- Tips & Tour window ----
const inLiveSession = () => activeView === 'session' && !!document.getElementById('live-session-panel').offsetParent;

function openTips() {
  closeSidebar();
  paperModal('tips-modal', `💡 ${t('Tips & Tour')}`, `
    <label style="display:flex;gap:8px;align-items:center;cursor:pointer;margin-bottom:14px">
      <input type="checkbox" id="tips-toggle" ${tipsOn() ? 'checked' : ''} onchange="saveTips(this.checked)" />
      <span>${t('Explain a field or button when I point at it or click in it')}</span>
    </label>
    <p style="font-size:13px;line-height:1.5;margin:0">${inLiveSession() ? t('The tour shows you each part of this check-in screen. It takes about a minute and changes nothing in the net.')
      : t('The tour shows you around. It takes about a minute and changes nothing. The check-in screen has its own tour: open a live session and come back here.')}</p>`,
    `<button class="btn btn-ghost" onclick="closePaperModal('tips-modal')">${t('Close')}</button>
     <button class="btn btn-primary" onclick="closePaperModal('tips-modal');startTour()">${t('Start the Tour')}</button>`);
}

// Everybody is told about this once. On the list of nets that is a window. In a
// live session it's a bar at the top instead: somebody may be on the air.
function offerTips() {
  const el = document.getElementById('tips-offer');
  const live = inLiveSession();
  const seen = currentUser && localStorage.getItem(`nt_tour_live_${currentUser.id}`);
  const fresh = currentUser && currentUser.tips == null;
  if (fresh && activeView === 'nets') openTipsWelcome();
  else closePaperModal('tips-welcome');
  // Someone who wanted help once is offered the check-in screen's tour the first time they get there.
  if (!live || !(fresh || (tipsOn() && !seen))) { el.style.display = 'none'; return; }
  el.innerHTML = `<span>👋 ${t('First time at this screen? A short tour shows what each part is for.')}</span>
    <button class="btn btn-primary btn-sm" onclick="acceptTour()">${t('Show Me')}</button>
    ${fresh ? `<button class="btn btn-ghost btn-sm" onclick="saveTips(true)">${t('Just Turn On Tips')}</button>` : ''}
    <button class="btn btn-ghost btn-sm" onclick="declineTour()">${t('No Thanks')}</button>`;
  el.style.display = '';
}
function openTipsWelcome() {
  if (document.getElementById('tips-welcome')) return;
  const modal = paperModal('tips-welcome', `💡 ${t('New: Tips & Tour')}`, `
    <p style="font-size:14px;line-height:1.5;margin:0 0 10px">${t('Tips explain a field or button when you point at it or click in it. The tour walks you around the screen in about a minute.')}</p>
    <p style="font-size:14px;line-height:1.5;margin:0">${t('Tips are off unless you turn them on. You can change your mind any time under 💡 Tips & Tour in the side menu.')}</p>`,
    `<button class="btn btn-ghost" onclick="answerTipsWelcome(false)">${t('No Thanks')}</button>
     <button class="btn btn-ghost" onclick="answerTipsWelcome(true, true)">${t('Turn On Tips and Take the Tour')}</button>
     <button class="btn btn-primary" onclick="answerTipsWelcome(true)">${t('Turn On Tips')}</button>`);
  const box = modal.querySelector('[role=dialog]');
  box.tabIndex = -1;      // read out at once, without a button that a stray Enter would press
  box.style.outline = 'none';
  box.focus();
}
function answerTipsWelcome(on, tour) {
  closePaperModal('tips-welcome');
  saveTips(on);
  if (tour) startTour();
}
function acceptTour() {
  if (currentUser.tips == null) saveTips(true);
  document.getElementById('tips-offer').style.display = 'none';
  startTour();
}
function declineTour() {
  if (currentUser.tips == null) saveTips(false);
  else { localStorage.setItem(`nt_tour_live_${currentUser.id}`, '1'); document.getElementById('tips-offer').style.display = 'none'; }
}

// ---- Tour ----
// [what to point at, heading, text]; anything not on the screen is left out.
const tourAround = () => [
  ['#view-nets [onclick="showNetForm()"]', t('Your nets'), t('Each net you run or can see has a card here. This button makes a new one.')],
  ['#nets-list .card', t('Open a net'), t('Open shows its sessions and schedule. A session is one evening on the air, and that is where stations check in.')],
  ['[onclick="toggleStartSessionForm()"]', t('Start a net'), t('This puts the net on the air here and opens the check-in screen.')],
  ['#sub-tab-schedule', t('Schedule'), t('When the net runs, and who has signed up to be net control.')],
  ['[onclick="openPaperPrint()"]', t('On paper'), t('Print the script and a roster to run a net without a computer. You can scan the roster back in afterwards.')],
  ['#theme-select', t('Colors'), t('Pick the colors that are easiest for you to read.')],
  ['#sidebar a[href="/help"]', t('Help'), t('The full guide, for when you want to know more.')],
  ['#nav-tips', t('Tips & Tour'), t('Come back here to see this again, or to turn the tips on the fields on or off.')],
];
const tourLive = () => [
  ['#duty-bar', t('Who is net control'), t('This follows along when net control is handed over.')],
  ['#session-clock-bar', t('The time'), t('Your time, UTC, and how long the net has been going.')],
  ['#net-script-panel', t('The script'), t('Read this on the air. The names and call signs are filled in. Click its title to fold it away.')],
  ['#repeat-panel', t('Repeating message'), t('Something to read out every so often. It lights up when it is time.')],
  ['#handoff-panel', t('Shift changes'), t('A few minutes before the next shift, who is taking over shows here. Hand Over makes the change.')],
  ['#ci-call', t('Checking in a station'), t('When a station calls, type its call sign here. The end of the call sign is often enough.')],
  ['#ci-name', t('Their name'), t('This usually fills in by itself. The other boxes are there if you want them.')],
  ['#ci-traffic-group', t('Traffic'), t('Tick this if they have a message or an announcement, so you remember to come back to them.')],
  ['#ci-add', t('Check them in'), t('Press this, or Enter, and you are ready for the next station.')],
  ['.session-right-col', t('Who is here'), t('Everyone checked in, newest first. The round button marks traffic, and the ✕ removes a mistake.')],
  ['#storm-panel', t('Storm reports'), t('Write down what stations are seeing. Nothing is public until it is published.')],
  ['#expected-stations-wrapper', t('Who usually comes'), t('Your regulars, ready to check in with one click.')],
  ['#session-tab-schedule-btn', t('Shifts'), t('Who has net control and when.')],
  ['#live-session-panel [onclick="openPaperPrint(true)"]', t('Print'), t('A roster on paper with everyone so far, for someone who has to take over without the app. Scan Roster reads it back in.')],
  ['#end-session-btn', t('When you are done'), t('This closes the net for everybody, so press it only at the very end.')],
  ['#live-session-panel [onclick="openTips()"]', t('Tips & Tour'), t('Come back here to see this again, or to turn the tips on the fields on or off.')],
];
let tourSteps = [], tourAt = 0, tourBack = null;

const onScreen = el => {
  if (!el || !el.offsetParent) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.right > 0 && r.left < document.documentElement.clientWidth;   // not a folded-away side menu
};

function startTour() {
  const live = inLiveSession();
  if (live) localStorage.setItem(`nt_tour_live_${currentUser.id}`, '1');
  hideTip();
  tourSteps = (live ? tourLive() : tourAround()).filter(([selector]) => onScreen(document.querySelector(selector)));
  if (!tourSteps.length) return;
  tourBack = document.activeElement;
  document.getElementById('tour')?.remove();
  const el = document.createElement('div');
  el.id = 'tour';
  el.innerHTML = `<div id="tour-ring"></div>
    <div id="tour-card" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-text">
      <h3 id="tour-title"></h3><p id="tour-text"></p>
      <div class="tour-buttons"><span id="tour-count" class="text-muted"></span>
        <button class="btn btn-ghost btn-sm" onclick="endTour()">${t('Stop')}</button>
        <button class="btn btn-ghost btn-sm" id="tour-back" onclick="showTourStep(tourAt - 1)">${t('Back')}</button>
        <button class="btn btn-primary btn-sm" id="tour-next" onclick="showTourStep(tourAt + 1)"></button></div>
    </div>`;
  document.body.appendChild(el);
  showTourStep(0);
}

function endTour() {
  document.getElementById('tour')?.remove();
  if (tourBack && tourBack.isConnected) tourBack.focus({ preventScroll: true });
}

function showTourStep(i) {
  if (i < 0) return;
  if (i >= tourSteps.length) return endTour();
  tourAt = i;
  const [selector, title, text] = tourSteps[i];
  const el = document.querySelector(selector);
  if (!onScreen(el)) return showTourStep(i + 1);     // gone since the tour began
  document.getElementById('tour-title').textContent = title;
  document.getElementById('tour-text').textContent = text;
  document.getElementById('tour-count').textContent = `${i + 1} / ${tourSteps.length}`;
  document.getElementById('tour-back').style.visibility = i ? '' : 'hidden';
  document.getElementById('tour-next').textContent = i === tourSteps.length - 1 ? t('Done') : t('Next');
  el.scrollIntoView({ block: el.offsetHeight > innerHeight * .6 ? 'start' : 'center' });
  placeTour();
  document.getElementById('tour-next').focus({ preventScroll: true });
}

function placeTour() {
  const el = document.getElementById('tour') && document.querySelector(tourSteps[tourAt][0]);
  if (!el) return;
  const box = (el.matches('input') ? el.closest('.form-group') || el : el).getBoundingClientRect();
  const wide = document.documentElement.clientWidth, high = innerHeight, gap = 6;
  const top = Math.max(box.top - gap, 4), bottom = Math.min(box.bottom + gap, high - 4);
  const ring = document.getElementById('tour-ring'), card = document.getElementById('tour-card');
  Object.assign(ring.style, { top: `${top}px`, left: `${box.left - gap}px`, width: `${box.width + 2 * gap}px`, height: `${Math.max(bottom - top, 0)}px` });
  const size = card.getBoundingClientRect();
  // Below it, above it, or, when it fills the screen, over its lower end.
  const y = bottom + 10 + size.height < high ? bottom + 10 : top - 10 - size.height > 0 ? top - 10 - size.height : high - size.height - 10;
  card.style.top = `${y}px`;
  card.style.left = `${Math.max(8, Math.min(box.left, wide - size.width - 8))}px`;
}
window.addEventListener('resize', placeTour);
document.addEventListener('scroll', placeTour, { capture: true, passive: true });

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') { hideTip(); if (document.getElementById('tips-welcome')) answerTipsWelcome(false); }
  const card = document.getElementById('tour-card');
  if (!card) return;
  if (e.key === 'Escape') endTour();
  else if (e.key === 'ArrowRight') showTourStep(tourAt + 1);
  else if (e.key === 'ArrowLeft') showTourStep(tourAt - 1);
  else if (e.key === 'Tab') {      // stays in the card while the rest is covered
    const buttons = [...card.querySelectorAll('button')].filter(b => b.style.visibility !== 'hidden');
    const next = buttons.indexOf(document.activeElement) + (e.shiftKey ? -1 : 1);
    buttons[(next + buttons.length) % buttons.length].focus();
    e.preventDefault();
  }
});
