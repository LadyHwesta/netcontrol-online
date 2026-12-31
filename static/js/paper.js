// ============================================================
// RUNNING A NET ON PAPER — print the net script and a check-in roster, and
// scan the filled-in roster back. See routers/paper.py.
// ============================================================
const PAPER_BLANK = '______________';   // to fill in by hand when it isn't known yet
let paperDates = [];
let paperFromSession = false;
let paperPlans = [];               // shift schedules there are to print
let scannedLines = [];

function paperModal(id, title, body, buttons, width = 520) {
  document.getElementById(id)?.remove();
  const modal = document.createElement('div');
  modal.id = id;
  modal.className = 'clear-fields';
  modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:1000;display:flex;align-items:center;justify-content:center;padding:12px';
  modal.innerHTML = `
    <div role="dialog" aria-modal="true" aria-label="${esc(title)}" style="background:var(--surface);border:2px solid var(--lc-blue);border-radius:10px;padding:20px;max-width:${width}px;width:100%;max-height:100%;overflow-y:auto;box-sizing:border-box">
      <h3 style="margin:0 0 12px;color:var(--lc-blue)">${title}</h3>
      ${body}
      <div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap;margin-top:14px">${buttons}</div>
    </div>`;
  document.body.appendChild(modal);
  return modal;
}

function closePaperModal(id) {
  document.getElementById(id)?.remove();
}

// ---- Printing ----

function paperWhen(startsAt, timezone) {
  const options = { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' };
  if (timezone) options.timeZone = timezone;
  return new Date(startsAt).toLocaleString(undefined, options);
}

async function openPaperPrint(fromSession = false) {
  const net = nets.find(n => n.id === currentNetId);
  if (!net) return;
  paperFromSession = fromSession && !!currentSessionData;
  try {
    if (paperFromSession) {
      const s = effectiveSession(currentSessionData);
      paperDates = [{ starts_at: s.started_at, timezone: null, duty: s }];
    } else {
      paperDates = await apiFetch(`/nets/${net.id}/paper-dates`);
    }
    paperPlans = net.is_ares || net.storm_watch ? await apiFetch(`/nets/${net.id}/paper-plans${paperFromSession ? `?session_id=${currentSessionId}` : ''}`) : [];
  } catch (e) { return toast(e.message, 'error'); }
  const planned = paperPlans.some(p => p.shifts.some(s => s.callsign));
  // A schedule says who to expect. A Storm Watch net starts with whoever calls in.
  const list = planned && (!paperFromSession || currentSessionIsActivation) && net.is_ares ? (paperFromSession ? 'on_shift' : 'schedule')
    : net.storm_watch && !paperFromSession ? 'blank' : 'regulars';
  const lists = [
    ['regulars', t('Usual stations')],
    ...(planned && paperFromSession ? [['on_shift', t('Stations on shift now and next')]] : []),
    ...(planned ? [['schedule', t('Everyone on the shift schedule')]] : []),
    ['blank', t('Nobody: a blank sheet')],
  ];

  let saved = {};
  try { saved = JSON.parse(localStorage.getItem('nt_paper_roster')) || {}; } catch {}
  const hasScript = !!((net.script && net.script.trim()) || net.repeat_message);
  const number = (id, label, value, min, max) => `
    <div class="form-group" style="margin:0;flex:1;min-width:110px"><label for="${id}">${label}</label>
      <input class="form-control" type="number" id="${id}" value="${parseInt(value, 10)}" min="${min}" max="${max}" /></div>`;
  const person = (id, label) => `
    <div class="form-row" style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px">
      <div class="form-group" style="margin:0;flex:1;min-width:120px"><label for="${id}-call">${label}</label>
        <input class="form-control mono" id="${id}-call" maxlength="12" style="text-transform:uppercase" placeholder="${t('Call sign')}" autocomplete="off" /></div>
      <div class="form-group" style="margin:0;flex:2;min-width:150px"><label for="${id}-name">${t('Name')}</label>
        <input class="form-control" id="${id}-name" maxlength="100" autocomplete="off" /></div>
    </div>`;
  const pickDate = !paperFromSession && paperDates[0].starts_at;
  const here = paperFromSession ? new Set(lastKnownCheckins.map(c => c.callsign)).size : 0;
  paperModal('paper-print-modal', `🖨 ${t('Print for This Net')}`, `
    ${pickDate ? `<div class="form-group" style="margin-bottom:12px"><label for="paper-date">${t('Net date')}</label>
      <select class="form-control" id="paper-date" onchange="fillPaperDuty()">
        ${paperDates.map((d, i) => `<option value="${i}">${esc(paperWhen(d.starts_at, d.timezone))}</option>`).join('')}
      </select></div>` : ''}
    ${person('paper-nc', t('Net Control'))}
    ${net.has_broadcast ? person('paper-bc', esc(net.broadcast_label || t('Broadcaster'))) : ''}
    <label style="display:flex;gap:8px;align-items:center;cursor:pointer;margin-bottom:10px">
      <input type="checkbox" id="paper-script" ${hasScript ? 'checked' : 'disabled'} />
      <span>${t('Net script, with the names filled in')}${hasScript ? '' : ` <span class="text-muted">(${t('this net has no script yet')})</span>`}</span>
    </label>
    ${paperPlans.length ? `<label style="display:flex;gap:8px;align-items:center;cursor:pointer;margin-bottom:10px">
      <input type="checkbox" id="paper-schedule" onchange="paperListChanged()" />
      <span>${t('Shift schedule: who has net control and each position, and when')}</span>
    </label>` : ''}
    <label style="display:flex;gap:8px;align-items:center;cursor:pointer;margin-bottom:10px">
      <input type="checkbox" id="paper-roster" checked onchange="paperListChanged()" />
      <span>${t('Check-in roster')}</span>
    </label>
    <div id="paper-roster-options" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
      <div class="form-group" style="margin:0;flex-basis:100%"><label for="paper-list">${t('Stations to list')}</label>
        <select class="form-control" id="paper-list" onchange="paperListChanged(true)">
          ${lists.map(([value, label]) => `<option value="${value}" ${value === list ? 'selected' : ''}>${label}</option>`).join('')}
        </select></div>
      ${paperFromSession ? `<label style="display:flex;gap:8px;align-items:center;cursor:pointer;flex-basis:100%;margin:0">
        <input type="checkbox" id="paper-here" checked />
        <span>${t('Include everyone checked in so far, already ticked')} <span class="text-muted">(${tn(here, '{n} station', '{n} stations')})</span></span>
      </label>` : ''}
      ${number('paper-min', t('Min. Check-ins'), saved.min || 2, 1, 99)}
      ${number('paper-weeks', t('Past (weeks)'), saved.weeks || 4, 1, 52)}
      ${number('paper-blank', t('Empty lines, at least'), saved.blank ?? 12, 0, 100)}
      <p class="text-muted" id="paper-list-note" style="font-size:12px;margin:0;flex-basis:100%"></p>
    </div>
    ${paperPlans.length > 1 ? `<div class="form-group" id="paper-plan-group" style="margin:12px 0 0"><label for="paper-plan">${t('Which shift schedule')}</label>
      <select class="form-control" id="paper-plan">
        ${paperPlans.map((p, i) => `<option value="${i}">${p.name ? esc(p.name) : t('Net control shifts')}</option>`).join('')}
      </select></div>` : ''}
    ${paperFromSession ? `<p style="font-size:13px;line-height:1.5;margin:12px 0 0">${t('To send it to someone, choose Save as PDF where you pick the printer, and email them the file. They can write on it, and a photo or scan of it can be read back in with Scan Roster.')}</p>` : ''}`,
    `<button class="btn btn-ghost" onclick="closePaperModal('paper-print-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" onclick="printPaper(this)">${t('Print')}</button>`);
  fillPaperDuty();
  paperListChanged();
}

function paperListChanged(picked = false) {
  const el = id => document.getElementById(id);
  const list = el('paper-list').value, roster = el('paper-roster').checked;
  el('paper-roster-options').style.display = roster ? 'flex' : 'none';
  for (const id of ['paper-min', 'paper-weeks']) el(id).closest('.form-group').style.display = list === 'regulars' ? '' : 'none';
  if (picked && el('paper-here')) el('paper-here').checked = list !== 'blank';
  el('paper-list-note').textContent = {
    regulars: t('Lists the stations with at least that many check-ins in those weeks. The empty lines are for everyone else.'),
    on_shift: t('Lists who has net control and each position now, and who is next, with the position under the name.'),
    schedule: t('Lists everyone who has a shift or a position, with the position under the name.'),
    blank: t('A page has 24 empty lines. It can be scanned like any other roster.'),
  }[list];
  const plan = el('paper-plan-group');
  if (plan) plan.style.display = (roster && list === 'schedule') || el('paper-schedule').checked ? '' : 'none';
}

function chosenPaperDate() {
  return paperDates[parseInt(document.getElementById('paper-date')?.value || '0', 10)];
}

function fillPaperDuty() {
  const { duty } = chosenPaperDate();
  const net = nets.find(n => n.id === currentNetId);
  const set = (id, value) => { const el = document.getElementById(id); if (el) el.value = value || ''; };
  // With no sign-up, most likely whoever is printing it. A session has already settled this.
  const me = duty.ncs_callsign || paperFromSession ? {} : currentUser || {};
  set('paper-nc-call', duty.ncs_callsign || (net.net_type === 'gmrs' && me.gmrs_callsign) || me.callsign);
  set('paper-nc-name', duty.ncs_name || me.name);
  set('paper-bc-call', duty.broadcaster_callsign);
  set('paper-bc-name', duty.broadcaster_name);
}

function paperScriptHtml(net, duty) {
  const vars = scriptVarsForSession({ ...duty, broadcast_label: net.broadcast_label });
  Object.keys(vars).forEach(key => { vars[key] = vars[key] || PAPER_BLANK; });
  let html = scriptHtml(net.script || '', vars);
  if (net.repeat_message) {
    html += `\n<hr><strong>${tn(net.repeat_minutes, 'Read every {n} minute:', 'Read every {n} minutes:')}</strong>\n${scriptHtml(net.repeat_message, vars)}\n`
      + `<span style="display:block;margin-top:4mm;line-height:2.2">${t('Read at')} ${'______ '.repeat(12)}</span>`;
  }
  // Headings, rules and lists have their own spacing; the line breaks around
  // them would double it on paper.
  return html
    .replace(/(<\/div>|<hr[^>]*>|<ul[^>]*>|<\/li>|<\/ul>)\n/g, '$1').replace(/\n(<div|<hr|<ul)/g, '$1');
}

function paperPlanHtml(net, plan) {
  const time = (at, withDay) => new Date(at).toLocaleString(undefined, { ...(withDay && { weekday: 'short', month: 'short', day: 'numeric' }), hour: 'numeric', minute: '2-digit' });
  const day = at => new Date(at).toDateString();
  const when = s => [
    s.on_now ? `<strong>${t('On now')}</strong>` : '',
    s.starts_at ? time(s.starts_at, true) + (s.ends_at ? ` – ${time(s.ends_at, day(s.ends_at) !== day(s.starts_at))}` : '') : '',
  ].filter(Boolean).join('<br>');
  const places = plan.shifts.some(s => s.location);
  return `<header><strong>${escapeHtml(net.name)}: ${t('Shift Schedule')}</strong><br>${plan.name ? `${escapeHtml(plan.name)} · ` : ''}${t('Printed')} ${time(Date.now(), true)}</header>
    <table><thead><tr><th>${t('Time')}</th><th>${t('Position')}</th>${places ? `<th>${t('Location')}</th>` : ''}<th>${t('Operator')}</th><th class="notes">${t('Notes')}</th></tr></thead><tbody>
    ${plan.shifts.map(s => `<tr><td>${when(s)}</td><td>${s.position ? escapeHtml(s.position) : t('Net Control')}</td>${places ? `<td>${escapeHtml(s.location || '')}</td>` : ''}
      <td>${s.callsign ? `<strong>${escapeHtml(s.callsign)}</strong>${s.name ? `<br>${escapeHtml(s.name)}` : ''}` : ''}</td><td></td></tr>`).join('')}
    </tbody></table>`;
}

async function printPaper(btn) {
  const net = nets.find(n => n.id === currentNetId);
  const value = id => (document.getElementById(id)?.value || '').trim();
  const wantScript = document.getElementById('paper-script').checked;
  const wantRoster = document.getElementById('paper-roster').checked;
  const wantPlan = !!document.getElementById('paper-schedule')?.checked;
  const plan = paperPlans[parseInt(value('paper-plan') || '0', 10)];
  const list = value('paper-list');
  if (!wantScript && !wantRoster && !wantPlan) return toast(t('Choose what to print'), 'error');
  const date = chosenPaperDate();
  const duty = {
    ...date.duty,
    ncs_callsign: value('paper-nc-call').toUpperCase(), ncs_name: value('paper-nc-name'),
    broadcaster_callsign: value('paper-bc-call').toUpperCase(), broadcaster_name: value('paper-bc-name'),
  };
  const when = date.starts_at ? paperWhen(date.starts_at, date.timezone) : '';

  // Opened before anything is fetched, or the browser blocks it as a pop-up.
  const win = window.open('', '_blank');
  if (!win) return toast(t('Your browser blocked the page to print. Allow pop-ups for this site and try again.'), 'error');
  btnLoading(btn, true);
  btn.textContent = t('Preparing…');
  try {
    let pages = [];
    if (wantRoster) {
      const number = (id, usual) => { const n = parseInt(value(id), 10); return Number.isNaN(n) ? usual : n; };
      const options = { min: number('paper-min', 2), weeks: number('paper-weeks', 4), blank: number('paper-blank', 12) };
      if (options.min < 1 || options.weeks < 1 || options.weeks > 52 || options.blank < 0 || options.blank > 100) {
        throw new Error(t('Weeks can be 1 to 52, and empty lines 0 to 100.'));
      }
      const roster = await apiFetch(`/nets/${net.id}/paper-rosters`, {
        method: 'POST',
        body: JSON.stringify({
          min_checkins: options.min, weeks: options.weeks, blank_rows: options.blank,
          listing: list, schedule_id: list === 'schedule' && plan ? plan.schedule_id : null,
          session_id: paperFromSession ? currentSessionId : null,
          checked_in: !!document.getElementById('paper-here')?.checked,
          printed_at: new Date().toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }),
          when: when || `${t('Date')}: ${PAPER_BLANK}`, net_control: [duty.ncs_name, duty.ncs_callsign].filter(Boolean).join(', '),
        }),
      });
      localStorage.setItem('nt_paper_roster', JSON.stringify(options));
      pages = roster.pages;
    }
    win.document.write(paperDocument(net, when, wantScript ? paperScriptHtml(net, duty) : '', pages, wantPlan ? paperPlanHtml(net, plan) : ''));
    win.document.close();
    closePaperModal('paper-print-modal');
    win.focus();
    setTimeout(() => printPaperParts(win, [wantScript && 'script', wantPlan && 'schedule', wantRoster && 'roster'].filter(Boolean)), 300);
  } catch (e) {
    win.close();
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}

// Each part is a print job of its own. A page break alone would put the roster
// on the back of the script on a double-sided printer.
function printPaperParts(win, [part, ...rest]) {
  if (rest.length) {
    win.addEventListener('afterprint', () => setTimeout(() => win.closed || printPaperParts(win, rest), 300), { once: true });
  }
  win.document.getElementById(`print-${part}`).click();
}

function paperDocument(net, when, script, pages, plan) {
  // The title is the file name when it's saved as a PDF.
  const button = (part, label) => `<button id="print-${part}" data-title="${escapeHtml(`${net.name} - ${{ script: t('Script'), schedule: t('Shift Schedule'), roster: t('Roster') }[part]}`).replace(/"/g, '&quot;')}"
    onclick="document.body.dataset.part='${part}';document.title=this.dataset.title;window.print()">${label}</button>`;
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${escapeHtml(net.name)}</title><style>
    :root { --lc-orange: #000; --lc-blue: #000; }
    @page { margin: 12mm; }
    body { margin: 0; color: #000; background: #fff; font-family: Arial, Helvetica, sans-serif; }
    .bar { padding: 12px; text-align: center; background: #eee; }
    .bar button { font-size: 16px; padding: 8px 22px; margin: 4px; }
    .script { font-size: 13pt; line-height: 1.5; max-width: 186mm; margin: 0 auto; }
    .script .text { white-space: pre-wrap; overflow-wrap: anywhere; }
    .script header { border-bottom: 1px solid #000; margin-bottom: 5mm; padding-bottom: 2mm; }
    .script header strong { font-size: 16pt; }
    .script-h1 { font-size: 17pt !important; } .script-h2 { font-size: 15pt !important; } .script-h3 { font-size: 13.5pt !important; }
    .script-h1, .script-h2, .script-h3 { break-after: avoid; }
    .page + .page { break-before: page; }
    .plan { max-width: 186mm; margin: 0 auto; font-size: 11pt; line-height: 1.35; }
    .plan header { margin-bottom: 4mm; } .plan header strong { font-size: 15pt; }
    .plan table { width: 100%; border-collapse: collapse; } .plan tr { break-inside: avoid; }
    .plan th, .plan td { border: 1px solid #777; padding: 1.5mm 2mm; text-align: left; vertical-align: top; height: 7mm; overflow-wrap: anywhere; } .plan th:nth-child(2) { width: 19%; } .plan .notes { width: 18%; }
    .page svg { display: block; margin: 0 auto; }
    @media screen { .script, .page, .plan { padding: 8mm 0; } .plan { padding-left: 4mm; padding-right: 4mm; } .page svg { max-width: 100%; height: auto; } .script { padding-left: 4mm; padding-right: 4mm; } }
    @media screen { body { background: #ccc; } .script, .page, .plan { background: #fff; max-width: 210mm; margin: 6mm auto; box-sizing: border-box; } }
    @media print {
      .bar, body[data-part="script"] :is(.page, .plan), body[data-part="schedule"] :is(.page, .script), body[data-part="roster"] :is(.script, .plan) { display: none; }
    }
  </style></head><body><div class="bar">${script ? button('script', t('Print Script')) : ''}${plan ? button('schedule', t('Print Shift Schedule')) : ''}${pages.length ? button('roster', t('Print Roster')) : ''}</div><main>
    ${script ? `<section class="script"><header><strong>${escapeHtml(net.name)}</strong><br>${escapeHtml(when)}</header><div class="text">${script}</div></section>` : ''}
    ${plan ? `<section class="plan">${plan}</section>` : ''}
    ${pages.map(svg => `<section class="page">${svg}</section>`).join('')}
  </main></body></html>`;
}

// ---- Scanning ----

function openPaperScan() {
  if (!currentSessionId) return;
  paperModal('paper-scan-modal', `📷 ${t('Scan a Paper Roster')}`, `
    <p style="margin:0 0 12px;font-size:13px;line-height:1.5">${t('Take a photo of each page of a roster printed from NetControl, or choose a scan of it. Lay the page flat, with all four corner squares in the picture.')}</p>
    <input type="file" id="paper-scan-files" class="form-control" accept="image/jpeg,image/png,application/pdf" multiple aria-label="${t('Photos or scans')}" />
    <p class="text-muted" style="font-size:12px;margin:10px 0 0">${t('Nothing is saved until you have checked it. The pictures are not kept.')}</p>
    <p id="paper-scan-error" role="alert" style="margin:10px 0 0;font-size:14px;line-height:1.5;color:var(--lc-red);overflow-wrap:anywhere"></p>`,
    `<button class="btn btn-ghost" onclick="closePaperModal('paper-scan-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" onclick="readPaperScan(this)">${t('Read')}</button>`);
}

async function readPaperScan(btn) {
  const files = document.getElementById('paper-scan-files').files;
  // Stays in the window: these say what to do about it, which takes longer to read than a toast lasts.
  const problem = text => { const el = document.getElementById('paper-scan-error'); if (el) el.textContent = text; };
  if (!files.length) return problem(t('Choose a photo or scan first'));
  problem('');
  const body = new FormData();
  for (const f of files) body.append('files', f);
  btnLoading(btn, true);
  btn.textContent = t('Reading…');
  try {
    const res = await fetch(`${API}/sessions/${currentSessionId}/paper-scan`, { method: 'POST', headers: { Authorization: 'Bearer ' + token }, body });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : t('The scan could not be read'));
    closePaperModal('paper-scan-modal');
    showScanReview(result);
  } catch (e) {
    problem(e.message);
    btnLoading(btn, false);
  }
}

function showScanReview(result) {
  scannedLines = result.lines;
  const warn = text => `<p style="margin:0 0 8px;font-size:13px;color:var(--lc-orange)">⚠ ${text}</p>`;
  const warnings = result.problems.map(p => warn(`${esc(p.file)} ${esc(p.reason)}.`));
  if (result.missing_pages.length) warnings.push(warn(`${t('Not scanned: page')} ${result.missing_pages.join(', ')}. ${t('You can scan the rest afterwards.')}`));
  const group = (title, kind) => {
    const rows = scannedLines.map((line, i) => [line, i]).filter(([line]) => line.kind === kind);
    return rows.length ? `<h4 style="margin:14px 0 4px;font-size:13px">${title}</h4>${rows.map(([line, i]) => scanRow(line, i)).join('')}` : '';
  };
  paperModal('paper-review-modal', `📷 ${t('Check the Scan')}`, `
    ${warnings.join('')}
    <p style="margin:0;font-size:13px;line-height:1.5">${t('Compare this with the paper, then add the check-ins. Handwriting is a first guess, so check it against the pictures and correct what is wrong.')}</p>
    ${group(t('Written in by hand'), 'written')}
    ${group(t('On the roster'), 'station')}
    ${scannedLines.length ? '' : `<p>${t('No marks were found.')}</p>`}
    <div id="paper-review-errors" role="alert"></div>`,
    `<span id="paper-review-count" class="text-muted" style="margin-right:auto;align-self:center;font-size:13px"></span>
     <button class="btn btn-ghost" onclick="closePaperModal('paper-review-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" id="paper-review-save" onclick="savePaperScan(this)">${t('Add Check-ins')}</button>`, 760);
  countScanned();
  scannedLines.forEach((line, i) => { if (line.kind === 'written' && line.callsign) lookUpScanned(i); });
}

// Checked in already: only what was written next to them is new.
const scanAddsToCheckin = line => line.kind === 'station' && line.already_in;

function scanRow(line, i) {
  const written = line.kind === 'written';
  const adds = scanAddsToCheckin(line);
  const picture = (src, alt) => src ? `<img src="${esc(src)}" alt="${alt}" style="display:block;max-width:100%;border:1px solid var(--lc-border);border-radius:4px;margin:4px 0" />` : '';
  const who = written
    ? `<input class="form-control mono" id="scan-call-${i}" value="${esc(line.callsign)}" maxlength="12" placeholder="${t('Call sign')}" aria-label="${t('Call sign')}" autocomplete="off" style="flex:1;min-width:110px;text-transform:uppercase" onchange="scannedCallChanged(${i})" />
       <input class="form-control" id="scan-name-${i}" value="${esc(line.name)}" ${line.name_on_file ? `data-found="${esc(line.name)}"` : ''} maxlength="100" placeholder="${t('Name')}" aria-label="${t('Name')}" autocomplete="off" style="flex:2;min-width:140px" />`
    : `<strong class="mono" style="min-width:80px">${esc(line.callsign)}</strong><span style="flex:1;min-width:110px">${esc(line.name)}</span>`;
  const tag = line.printed_in && !line.already_in ? `<span class="badge badge-gray">${t('Was checked in when this was printed')}</span>`
    : line.already_in ? `<span class="badge badge-gray" id="scan-tag-${i}">${t('Already checked in')}</span>`
    : written && line.callsign && !line.callsign_sure ? `<span class="badge" id="scan-tag-${i}" style="background:var(--lc-orange);color:#000">${t('Not sure of the call sign, please check')}</span>`
    : line.unsure ? `<span class="badge" style="background:var(--lc-orange);color:#000">${t('Faint mark, please check')}</span>` : '';
  return `<div style="border-top:1px solid var(--lc-border);padding:7px 0">
    ${picture(line.picture, t('The line as written'))}
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
      <label style="display:flex;gap:5px;align-items:center;cursor:pointer;margin:0"><input type="checkbox" id="scan-in-${i}" onchange="countScanned()" ${(adds ? line.has_traffic || line.notes_picture : line.checked_in && !line.already_in) ? 'checked' : ''} /> ${adds ? t('Update') : t('In')}</label>
      <label style="display:flex;gap:5px;align-items:center;cursor:pointer;margin:0"><input type="checkbox" id="scan-traffic-${i}" ${line.has_traffic ? 'checked' : ''} /> ${t('Traffic')}</label>
      ${who} ${tag}
    </div>
    ${written ? `<div id="scan-license-${i}" class="text-muted" role="status" style="font-size:12px;margin-top:3px"></div>` : ''}
    ${line.notes_picture ? `${picture(line.notes_picture, t('Notes as written'))}
      <input class="form-control" id="scan-notes-${i}" value="${esc(line.notes)}" placeholder="${t('Comments')}" aria-label="${t('Comments')}" autocomplete="off" />` : ''}
  </div>`;
}

function countScanned() {
  const ticked = scannedLines.filter((_, i) => document.getElementById(`scan-in-${i}`)?.checked);
  const updates = ticked.filter(scanAddsToCheckin).length, n = ticked.length - updates;
  const el = document.getElementById('paper-review-count');
  if (el) el.textContent = [n || !updates ? tn(n, '{n} check-in to add', '{n} check-ins to add') : '', updates ? tn(updates, '{n} to update', '{n} to update') : ''].filter(Boolean).join(', ');
}

function scannedCallChanged(i) {
  document.getElementById(`scan-tag-${i}`)?.remove();    // it was about the guess
  // A name filled in from records belongs to the previous call sign; one typed by hand stays.
  const nameEl = document.getElementById(`scan-name-${i}`);
  if (nameEl.dataset.found === nameEl.value) nameEl.value = '';
  document.getElementById(`scan-in-${i}`).checked = true;
  countScanned();
  lookUpScanned(i);
}

// Whose call sign it is: the quickest way to notice one that was misread.
async function lookUpScanned(i) {
  const callsign = document.getElementById(`scan-call-${i}`).value.trim().toUpperCase();
  const nameEl = document.getElementById(`scan-name-${i}`);
  const license = document.getElementById(`scan-license-${i}`);
  license.textContent = '';
  if (callsign.length < 3) return;
  try {
    const found = await apiFetch(`/callsign/${encodeURIComponent(callsign)}/lookup`);
    const still = document.getElementById(`scan-call-${i}`)?.value.trim().toUpperCase() === callsign;
    if (!still) return;
    if (found.name && !nameEl.value) nameEl.value = nameEl.dataset.found = found.name;
    license.textContent = found.name ? t('{callsign} is licensed to {name}').replace('{callsign}', callsign).replace('{name}', found.name)
      : `⚠ ${t('No license found for {callsign}').replace('{callsign}', callsign)}`;
  } catch {}
}

async function savePaperScan(btn) {
  const checkins = [], updates = [], rows = [], updateRows = [], unnamed = [];
  scannedLines.forEach((line, i) => {
    if (!document.getElementById(`scan-in-${i}`).checked) return;
    const typed = id => (document.getElementById(`${id}-${i}`)?.value || '').trim();
    const callsign = line.kind === 'written' ? typed('scan-call').toUpperCase() : line.callsign;
    if (!callsign) return unnamed.push(i);
    if (scanAddsToCheckin(line)) {
      updateRows.push(i);
      return updates.push({ callsign, name: line.name || null, has_traffic: document.getElementById(`scan-traffic-${i}`).checked, comments: typed('scan-notes') || null });
    }
    rows.push(i);
    checkins.push({
      callsign, name: (line.kind === 'written' ? typed('scan-name') : line.name) || null,
      has_traffic: document.getElementById(`scan-traffic-${i}`).checked, comments: typed('scan-notes') || null,
      evac_zone: currentNetIsAres ? (evacZones[callsign] || null) : null,
    });
  });
  if (unnamed.length) {
    document.getElementById(`scan-call-${unnamed[0]}`).focus();
    return toast(t('Type the call sign for each written line, or untick it'), 'error');
  }
  rows.push(...updateRows);   // the server numbers them after the new ones
  if (!rows.length) return toast(t('Nothing is ticked'), 'error');
  btnLoading(btn, true);
  btn.textContent = t('Adding…');
  try {
    const result = await apiFetch(`/sessions/${currentSessionId}/paper-checkins`, { method: 'POST', body: JSON.stringify({ checkins, updates }) });
    toast([result.imported || !result.updated ? tn(result.imported, 'Added {n} check-in', 'Added {n} check-ins') : '',
      result.updated ? tn(result.updated, 'Updated {n} check-in', 'Updated {n} check-ins') : ''].filter(Boolean).join('. '), result.skipped ? 'error' : 'success');
    if (result.skipped) {
      // Untick what went in, so pressing the button again only sends the rest.
      const failed = new Set(result.errors.map(e => rows[e.row - 1]));
      rows.filter(i => !failed.has(i)).forEach(i => { document.getElementById(`scan-in-${i}`).checked = false; });
      countScanned();
      document.getElementById('paper-review-errors').innerHTML = `<p style="margin:12px 0 0;font-size:13px;color:var(--lc-red)">${t('Not added:')} ${result.errors.map(e => esc(e.reason)).join('. ')}</p>`;
      btnLoading(btn, false);
    } else {
      closePaperModal('paper-review-modal');
    }
    await loadCheckins();
    renderExpectedList();
  } catch (e) {
    toast(e.message, 'error');
    btnLoading(btn, false);
  }
}
