// ============================================================
// STORM WATCH — the reports panel on a Storm Watch net's session
// ============================================================
let stormReports = [];
let stormEditing = null;     // the report being corrected, or null for a new one
let stormPoint = null;       // {lat, lon, rough, label, from}; from: 'map' (net control put it there), 'exact' or 'place' (found from that box)
let stormSearch = null;      // the search for a place that's under way, or the last one
let stormSearchTimer = null;
let stormRef = null;         // stays the same if one save is tried twice
let stormMapFitted = false;   // the map moves by itself only when a session is opened
let stormPublicUrl = '/storm-reports';

const stormEl = id => document.getElementById('storm-' + id);
const stormNet = () => nets.find(n => n.id === currentNetId) || {};
const stormAcceptsReports = () => !!currentSessionData
  && (currentSessionData.is_offline ? !currentSessionData.is_offline_locked : !currentSessionData.ended_at);

// Net form
function onStormWatchToggle() {
  document.getElementById('net-storm-options').style.display = document.getElementById('net-storm-watch').checked ? '' : 'none';
}
function fillStormSettings(n) {
  document.getElementById('net-storm-watch').checked = !!n.storm_watch;
  document.getElementById('net-storm-auto-publish').value = n.storm_auto_publish ? '1' : '';
  document.getElementById('net-storm-show-callsign').value = n.storm_show_callsign ? '1' : '';
  document.getElementById('net-storm-exact-location').value = n.storm_exact_location ? '1' : '';
  document.getElementById('net-storm-public-hours').value = n.storm_public_hours ?? 24;
  document.getElementById('net-storm-report-url').value = n.storm_report_url || '';
  onStormWatchToggle();
}
function readStormSettings() {
  const hours = parseInt(document.getElementById('net-storm-public-hours').value, 10);
  return {
    storm_watch: document.getElementById('net-storm-watch').checked,
    storm_auto_publish: !!document.getElementById('net-storm-auto-publish').value,
    storm_show_callsign: !!document.getElementById('net-storm-show-callsign').value,
    storm_exact_location: !!document.getElementById('net-storm-exact-location').value,
    storm_report_url: document.getElementById('net-storm-report-url').value.trim() || null,
    storm_public_hours: Number.isNaN(hours) ? 24 : hours,
  };
}

// Panel
async function initStormForSession() {
  const net = stormNet();
  const on = !!net.storm_watch;
  stormEl('panel').style.display = on ? '' : 'none';
  document.getElementById('live-session-panel').classList.toggle('storm-watch-net', on);
  stormReports = [];
  stormMapFitted = false;
  stormEl('list').innerHTML = '';
  if (!on) return;
  const more = [
    net.storm_show_callsign ? t('the call sign') : t('"Trained spotter" or "Radio operator", not the call sign'),
    net.storm_exact_location ? t('the exact location') : t('the nearest town and a rough map point, not the exact location'),
  ];
  stormEl('public-note').textContent = (net.storm_auto_publish ? t('Reports go on the public page as soon as you save them.') : t('Nothing is public until you publish it.'))
    + ' ' + t('The public sees') + ' ' + more.join(', ' + t('and') + ' ') + '.';
  stormEl('exact-label').textContent = net.storm_exact_location ? t('🌐 Exact location (public)') : t('🔒 Exact location');
  stormEl('form').style.display = stormAcceptsReports() ? '' : 'none';
  resetStormForm();
  if (stormAcceptsReports()) openStormMap(net);
  try {
    const org = (await apiFetch('/orgs/mine')).find(o => o.id === net.org_id);
    if (org) stormPublicUrl = '/storm-reports/' + encodeURIComponent(org.slug);
  } catch {}
  stormEl('public-link').href = stormPublicUrl;
  await loadStormReports();
}

function openStormMap(net) {
  const saved = JSON.parse(localStorage.getItem('nt_storm_view_' + net.id) || 'null');
  const start = saved || (net.aprs_default_zoom ? { lat: net.aprs_default_lat, lon: net.aprs_default_lon, zoom: net.aprs_default_zoom } : null);
  const isNew = !_stormMaps['storm-map'];
  const m = initStormMap('storm-map', start, (lat, lon) => setStormPoint({ lat, lon, from: 'map' }));
  if (!m) return;
  if (!start) startStormMapAtArea(net, m);
  if (!isNew && start) m.map.setView([start.lat, start.lon], start.zoom);
  if (isNew) m.map.on('moveend', () => {
    if (m.home) return;   // it only went to look at a place that was found
    const c = m.map.getCenter();
    localStorage.setItem('nt_storm_view_' + currentNetId, JSON.stringify({ lat: c.lat, lon: c.lng, zoom: m.map.getZoom() }));
  });
  setTimeout(() => m.map.invalidateSize({ pan: false }), 0);
}

// Never looked at before: start with the net's own county, not the whole country.
async function startStormMapAtArea(net, m) {
  let area;
  try { area = await apiFetch(`/nets/${net.id}/storm-area`); } catch { return; }
  if (area && currentNetId === net.id && !stormPoint && !stormReports.some(r => r.lat != null)) m.map.fitBounds([[area.south, area.west], [area.north, area.east]]);
}

function toggleStormPanel() {
  const open = stormEl('body').style.display === 'none';
  stormEl('body').style.display = open ? '' : 'none';
  stormEl('toggle-icon').textContent = open ? '▼' : '▶';
  if (open && _stormMaps['storm-map']) _stormMaps['storm-map'].map.invalidateSize({ pan: false });
}

async function loadStormReports() {
  const sid = currentSessionId;
  if (!sid || !stormNet().storm_watch) return;
  let rows;
  try { rows = await apiFetch(`/sessions/${sid}/storm-reports`); } catch { return; }
  if (sid !== currentSessionId || JSON.stringify(rows) === JSON.stringify(stormReports) && stormEl('list').innerHTML) return;
  stormReports = rows;
  renderStormReports();
}
// Someone else may be taking reports on the same net.
setInterval(() => { if (stormAcceptsReports() && !document.hidden) loadStormReports(); }, 15000);

function renderStormReports() {
  const waiting = stormReports.filter(r => !r.published_at && !r.withdrawn_at).length;
  stormEl('count').textContent = stormReports.length ? `(${stormReports.length}${waiting ? ` · ${tn(waiting, '{n} not public', '{n} not public')}` : ''})` : '';
  stormEl('export').style.display = stormReports.length ? '' : 'none';
  updateStormMap('storm-map', stormReports.filter(r => !r.withdrawn_at), r => `<strong>${esc(stormTitle(r))}</strong><br>${esc(r.place)}<br>${esc(r.callsign)} · ${fmt(r.observed_at)}${r.cleared_at ? `<br>✓ ${t('Cleared')} ${fmt(r.cleared_at)}` : ''}`, !stormMapFitted);
  stormMapFitted = true;
  if (!stormReports.length) {
    stormEl('list').innerHTML = `<p class="text-muted" style="margin:0;font-size:12px">${t('No storm reports yet.')}</p>`;
    return;
  }
  const badge = (text, bg, fg = '#000') => `<span style="font-size:10px;font-weight:700;background:${bg};color:${fg};border-radius:8px;padding:2px 7px;white-space:nowrap">${text}</span>`;
  const btn = (action, text, cls = 'btn-ghost') => `<button class="btn ${cls} btn-sm" style="font-size:11px;padding:3px 9px" onclick="${action}">${text}</button>`;
  stormEl('list').innerHTML = stormReports.map(r => {
    const k = stormKind(r);
    const state = r.withdrawn_at ? badge(t('WITHDRAWN'), 'var(--text-muted)') : r.published_at ? badge(t('PUBLIC'), 'var(--lc-green)') : badge(t('NOT PUBLIC'), 'var(--lc-orange)');
    return `<div class="storm-report" data-id="${r.id}" style="border:1px solid var(--border);border-left:4px solid ${r.cleared_at ? 'var(--lc-green)' : r.urgent ? 'var(--lc-red)' : k.color};border-radius:6px;padding:8px 10px;margin-bottom:8px;${r.withdrawn_at ? 'opacity:.6' : ''}">
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
        <strong style="font-size:13px">${k.icon} ${esc(stormTitle(r))}</strong>
        ${r.cleared_at ? badge(`✓ ${t('CLEARED')}`, 'var(--lc-green)') : r.urgent ? badge(t('URGENT'), 'var(--lc-red)', '#fff') : ''} ${state}
        ${r.nws_at ? badge(`✓ ${t('Weather Service')} ${fmt(r.nws_at)}`, 'var(--lc-blue)') : ''}
        ${stormChangedSinceNws(r) ? badge(t('CHANGED SINCE: SEND AGAIN'), 'var(--lc-orange)') : ''}
      </div>
      ${r.description ? `<div style="font-size:13px;margin-top:4px;overflow-wrap:anywhere">${esc(r.description)}</div>` : ''}
      <div style="font-size:12px;margin-top:4px;overflow-wrap:anywhere">📍 ${esc(r.place)}${r.lat != null ? ` 🗺️${r.point_rough ? ` <span class="text-muted">${t('approximate')}</span>` : ''}` : ` <button class="btn btn-ghost btn-sm" style="font-size:11px;padding:1px 7px" onclick="editStormReport(${r.id})">${t('Put on map')}</button>`}${r.exact_location ? ` <span class="text-muted">· ${esc(r.exact_location)}</span>` : ''}</div>
      <div class="text-muted" style="font-size:12px;margin-top:2px;overflow-wrap:anywhere">${t('Seen')} ${fmt(r.observed_at)} · <span class="callsign" style="font-size:11px">${esc(r.callsign)}</span>${r.name ? ' ' + esc(r.name) : ''}${r.trained ? ` · ${t('trained spotter')}` : ''}${r.notes ? `<br>🔒 ${esc(r.notes)}` : ''}</div>
      ${r.cleared_at ? `<div style="font-size:12px;margin-top:4px;overflow-wrap:anywhere">✓ ${t('Cleared')} ${fmt(r.cleared_at)}${r.cleared_by ? ` · <span class="callsign" style="font-size:11px">${esc(r.cleared_by)}</span>` : ''}${r.cleared_note ? `: ${esc(r.cleared_note)}` : ''}</div>` : ''}
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        ${r.withdrawn_at ? btn(`setStormStatus(${r.id}, {withdrawn: false})`, t('Bring back')) : `
          ${r.published_at ? btn(`setStormStatus(${r.id}, {published: false})`, t('Take off public page')) : btn(`setStormStatus(${r.id}, {published: true})`, t('Publish'), 'btn-primary')}
          ${btn(`openStormNws(${r.id})`, t('Copy for Weather Service'))}
          ${r.nws_at && !stormChangedSinceNws(r) ? btn(`setStormStatus(${r.id}, {passed_to_nws: false})`, t('Undo passed to Weather Service')) : btn(`setStormStatus(${r.id}, {passed_to_nws: true})`, t('Mark passed to Weather Service'))}
          ${r.cleared_at ? btn(`setStormStatus(${r.id}, {cleared: false})`, t('Undo cleared')) : btn(`openStormCleared(${r.id})`, t('Mark cleared'))}
          ${btn(`editStormReport(${r.id})`, t('Edit'))}
          ${btn(`withdrawStormReport(${r.id})`, t('Withdraw'), 'btn-danger')}`}
      </div>
    </div>`;
  }).join('');
}

async function setStormStatus(id, change) {
  try {
    await apiFetch(`/storm-reports/${id}/status`, { method: 'PATCH', body: JSON.stringify(change) });
    await loadStormReports();
    return true;
  } catch (e) { toast(e instanceof TypeError ? t('No connection: that change was not saved') : e.message, 'error'); }
}
function stormChangedSinceNws(r) {
  return !!r.nws_at && [r.updated_at, r.cleared_at].some(at => at && new Date(at) > new Date(r.nws_at));
}

// The report as text for the Weather Service's form. Nothing is sent from here.
async function openStormNws(id) {
  let out;
  try { out = await apiFetch(`/storm-reports/${id}/weather-service?tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')}`); }
  catch (e) { return toast(e instanceof TypeError ? t('No connection. Try again in a moment.') : e.message, 'error'); }
  paperModal('storm-nws-modal', t('Copy for Weather Service'), `
    <p style="margin:0 0 10px;font-size:13px;line-height:1.5">${t('NetControl does not send this. Paste it into the form, or read it over the phone, then mark it as passed. You can change it here first.')}</p>
    <textarea class="form-control" id="storm-nws-text" rows="12" style="font-size:13px;line-height:1.5" aria-label="${t('Report text')}">${esc(out.text)}</textarea>`,
    `<button class="btn btn-ghost" onclick="closePaperModal('storm-nws-modal')">${t('Close')}</button>
     <a class="btn btn-ghost" href="${esc(out.url)}" target="_blank" rel="noopener noreferrer" style="text-decoration:none">${t('Open the form ↗')}</a>
     <button class="btn btn-primary" id="storm-nws-copy" onclick="copyStormNws()">${t('📋 Copy')}</button>
     <button class="btn btn-primary" onclick="markStormNws(${id}, this)">${t('Mark passed')}</button>`, 600);
  copyStormNws();
}
async function copyStormNws() {
  const box = document.getElementById('storm-nws-text');
  let copied = false;
  try { await navigator.clipboard.writeText(box.value); copied = true; }
  catch { box.focus(); box.select(); try { copied = document.execCommand('copy'); } catch {} }
  document.getElementById('storm-nws-copy').textContent = copied ? t('✓ Copied') : t('📋 Copy');
  if (!copied) toast(t('Your browser did not allow copying. The text is selected: copy it with the keyboard.'), 'error');
}
async function markStormNws(id, btn) {
  btn.disabled = true;
  if (await setStormStatus(id, { passed_to_nws: true })) closePaperModal('storm-nws-modal');
  btn.disabled = false;
}

// Cleared: the report was right, and it's over. Someone usually calls that in.
function openStormCleared(id) {
  const r = stormReports.find(x => x.id === id);
  if (!r) return;
  paperModal('storm-cleared-modal', `✓ ${t('Mark Cleared')}`, `
    <p style="margin:0 0 12px;font-size:13px;line-height:1.5;overflow-wrap:anywhere"><strong>${esc(stormTitle(r))}</strong>, ${esc(r.place)}<br>${t('It stays in the log, and on the public page if it is there, marked as cleared.')}</p>
    <div class="form-group"><label for="storm-cleared-by">${t('Who called it in (optional)')}</label>
      <input class="form-control mono" id="storm-cleared-by" list="storm-callsigns" maxlength="20" style="text-transform:uppercase" autocomplete="off" /></div>
    <div class="form-group mb-0"><label for="storm-cleared-note">${t('🌐 What they say now (public, optional)')}</label>
      <input class="form-control" id="storm-cleared-note" maxlength="300" placeholder="${t('Water is off the road, both lanes open')}" autocomplete="off" /></div>`,
    `<button class="btn btn-ghost" onclick="closePaperModal('storm-cleared-modal')">${t('Cancel')}</button>
     <button class="btn btn-primary" onclick="saveStormCleared(${r.id}, this)">${t('Mark cleared')}</button>`);
  document.getElementById('storm-cleared-by').focus();
}
async function saveStormCleared(id, btn) {
  btn.disabled = true;
  const value = f => document.getElementById('storm-cleared-' + f).value.trim() || null;
  if (await setStormStatus(id, { cleared: true, cleared_by: value('by'), cleared_note: value('note') })) closePaperModal('storm-cleared-modal');
  btn.disabled = false;
}
function withdrawStormReport(id) {
  if (confirm(t('Withdraw this report as a mistake? It comes off the public page, and stays in this net\'s log marked as withdrawn. If it was right and is over now, use Mark cleared instead.'))) setStormStatus(id, { withdrawn: true });
}

// Form
function onStormKindChange() {
  const k = STORM_KINDS[stormEl('kind').value];
  const details = k ? Object.entries(k.details) : [];
  stormEl('detail-group').style.display = details.length ? '' : 'none';
  stormEl('detail').innerHTML = `<option value="">—</option>` + details.map(([v, label]) => `<option value="${v}">${esc(label())}</option>`).join('');
  stormEl('amount-group').style.display = stormEl('measured-group').style.display = k && k.unit ? '' : 'none';
  stormEl('amount-label').textContent = k && k.unit ? k.ask() : '';
  if (!k || !k.unit) stormEl('amount').value = '';
}

// choices: other places it could be. A point net control didn't put there
// says what it was found from, so a wrong one is easy to notice.
function setStormPoint(p, choices = []) {
  stormPoint = p;
  if (!p || p.from === 'map') { clearTimeout(stormSearchTimer); stormSearch = null; }
  stormEl('point').textContent = !p ? t('No point yet. Type a place above, or click the map.')
    : p.label ? `📍 ${p.label}${p.rough ? ` · ${t('approximate')}` : ''}. ${t('Drag the pin to adjust it.')}`
    : `📍 ${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`;
  stormEl('point-clear').style.display = p ? '' : 'none';
  stormEl('choices').innerHTML = choices.length ? `<span>${p ? t('Or did they mean:') : t('Is it:')}</span> ` + choices.map((c, i) => `<button type="button" class="btn btn-ghost btn-sm" style="font-size:11px;padding:2px 8px;text-align:left;white-space:normal;text-transform:none" data-choice="${i}">${esc(c.label)}</button>`).join(' ') : '';
  stormEl('choices').querySelectorAll('button').forEach(b => { b.onclick = () => {
    const c = choices[b.dataset.choice];
    setStormPoint(c, [p, ...choices].filter(x => x && x !== c));
    showStormPoint();
  }; });
  const m = _stormMaps['storm-map'];
  if (!m) return;
  if (m.pin) { m.pin.remove(); m.pin = null; }
  if (!p) return;
  m.pin = L.marker([p.lat, p.lon], { draggable: true, title: t('Drag to adjust'), alt: t('This report'), zIndexOffset: 2000, icon: L.divIcon({ className: '', html: '<div style="font-size:28px;line-height:1">📍</div>', iconSize: [28, 28], iconAnchor: [14, 28] }) }).addTo(m.map);
  m.pin.on('dragend', () => { const at = m.pin.getLatLng().wrap(); setStormPoint({ lat: at.lat, lon: at.lng, from: 'map' }); });
}

// Moves the map to the point; resetStormForm() takes it back.
function showStormPoint() {
  const m = _stormMaps['storm-map'];
  if (!m || !stormPoint) return;
  if (!m.home) m.home = { center: m.map.getCenter(), zoom: m.map.getZoom() };
  m.map.setView([stormPoint.lat, stormPoint.lon], Math.max(m.map.getZoom(), stormPoint.rough ? 12 : 14), { animate: false });
}

// Looks for what's typed in the place box (public anyway) by itself. What's
// in the exact location box is only sent out when net control asks for it;
// coordinates and grid squares there are read without sending them anywhere.
function onStormPlaceInput() {
  clearTimeout(stormSearchTimer);
  stormSearchTimer = setTimeout(() => findStormPlace('place'), 1000);
}
function findStormPlace(from, coordinatesOnly) {
  clearTimeout(stormSearchTimer);
  const text = stormEl(from).value.trim();
  const asked = JSON.stringify([from, text, !!coordinatesOnly]);
  if (stormSearch && stormSearch.asked === asked) return stormSearch.done;
  // The place box never moves a point that says more than it does.
  const better = () => stormPoint && (stormPoint.from === 'map' || stormPoint.from === 'exact');
  if (from === 'place' && better()) return;
  if (text.length < 3) {
    if (stormPoint && stormPoint.from === from) setStormPoint(null);
    return;
  }
  const search = { asked };
  const m = _stormMaps['storm-map'];
  const view = m && (m.home || { center: m.map.getCenter(), zoom: m.map.getZoom() });
  const body = { text, coordinates_only: !!coordinatesOnly };
  if (view && view.zoom >= 8) { const c = view.center.wrap(); body.lat = c.lat; body.lon = c.lng; }
  if (!coordinatesOnly && !(stormPoint && stormPoint.from === 'map')) stormEl('point').textContent = t('Looking for it on the map…');
  search.done = (async () => {
    let found;
    try { found = await apiFetch(`/nets/${currentNetId}/storm-places`, { method: 'POST', body: JSON.stringify(body) }); }
    catch { found = { places: [], unavailable: true }; }
    if (stormSearch !== search) return;   // something newer was typed or clicked
    if (found.anywhere && found.places.some(p => p.rough || found.places.length > 1)) {
      // There's a Forestville in many states: don't guess.
      setStormPoint(null, found.places.map(p => ({ ...p, from })));
      stormEl('point').textContent = t('Which one? To have NetControl look nearby, fill in the Region and State on this net\'s Edit form.');
    } else if (found.places.length) {
      const [first, ...others] = found.places.map(p => ({ ...p, from }));
      setStormPoint(first, others);
      showStormPoint();
    } else if (!coordinatesOnly) {
      if (stormPoint && stormPoint.from !== 'map' && from === stormPoint.from) setStormPoint(null);
      if (!stormPoint) stormEl('point').textContent = found.unavailable ? t('The place search is not answering. Click the map to mark it.') : t('Not found on the map. Try the nearest crossroads or town, or click the map.');
      else if (from === 'exact') toast(found.unavailable ? t('The place search is not answering. Click the map to mark it.') : t('Not found on the map. Try the nearest crossroads or town, or click the map.'), 'error');
    }
    if (found.unavailable) stormSearch = null;   // so it can be tried again
  })();
  stormSearch = search;
  return search.done;
}
// Saving right after typing: give the search a moment, but never hold up a report for it.
async function finishStormSearch() {
  if (stormEl('place').value.trim() && !stormPoint && navigator.onLine !== false) await Promise.race([findStormPlace('place'), new Promise(r => setTimeout(r, 4000))]);
}

function onStormCallsignInput() {
  const cs = stormEl('callsign').value.trim().toUpperCase();
  const known = lastKnownCheckins.find(c => c.callsign === cs);
  if (known && known.name && !stormEl('name').value) stormEl('name').value = known.name;
}
function fillStormCallsigns() {
  stormEl('callsigns').innerHTML = [...new Set(lastKnownCheckins.map(c => c.callsign))].map(c => `<option value="${esc(c)}"></option>`).join('');
}

function resetStormForm() {
  stormEditing = null;
  stormRef = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
  ['callsign', 'name', 'amount', 'description', 'place', 'exact', 'time', 'notes', 'kind'].forEach(f => { stormEl(f).value = ''; });
  ['trained', 'urgent'].forEach(f => { stormEl(f).checked = false; });
  stormEl('kind').innerHTML = `<option value="">${t('Choose…')}</option>` + Object.entries(STORM_KINDS).map(([v, k]) => `<option value="${v}">${k.icon} ${esc(k.label())}</option>`).join('');
  stormEl('measured').value = '';
  onStormKindChange();
  setStormPoint(null);
  const m = _stormMaps['storm-map'];
  if (m && m.home) { m.map.setView(m.home.center, m.home.zoom, { animate: false }); m.home = null; }
  stormEl('form-title').textContent = t('New report');
  stormEl('save').textContent = t('Save');
  stormEl('save-publish').style.display = stormNet().storm_auto_publish ? 'none' : '';
  stormEl('cancel').style.display = 'none';
  // A session that has ended only shows the form while a report is corrected.
  stormEl('form').style.display = stormAcceptsReports() ? '' : 'none';
}

const stormClock = d => `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;

function editStormReport(id) {
  const r = stormReports.find(x => x.id === id);
  if (!r) return;
  resetStormForm();
  stormEditing = r;
  stormEl('form').style.display = '';
  openStormMap(stormNet());
  Object.entries({ callsign: r.callsign, name: r.name, description: r.description, place: r.place, exact: r.exact_location, notes: r.notes, kind: r.kind })
    .forEach(([f, v]) => { stormEl(f).value = v || ''; });
  onStormKindChange();
  stormEl('detail').value = r.detail || '';
  stormEl('amount').value = r.amount ?? '';
  stormEl('measured').value = r.measured ? '1' : '';
  stormEl('trained').checked = r.trained;
  stormEl('urgent').checked = r.urgent;
  stormEl('time').value = stormClock(new Date(r.observed_at));
  if (r.lat != null) { setStormPoint({ lat: r.lat, lon: r.lon, rough: r.point_rough, label: r.point_rough ? r.place : '', from: r.point_rough ? 'place' : 'map' }); showStormPoint(); }
  else findStormPlace('place');
  stormEl('form-title').textContent = t('Correct this report');
  stormEl('save').textContent = r.published_at ? t('Save and update public page') : t('Save');
  stormEl('save-publish').style.display = 'none';
  stormEl('cancel').style.display = '';
  stormEl('form').scrollIntoView({ block: 'center' });
}

// The form only asks for a time. It's the most recent one like it, or on the
// net's own day when the net is being logged afterwards.
function stormObservedAt() {
  const time = stormEl('time').value;
  if (!time) return null;
  if (stormEditing && stormClock(new Date(stormEditing.observed_at)) === time) return stormEditing.observed_at;
  const base = new Date(stormEditing ? stormEditing.observed_at : currentSessionData.is_offline ? currentSessionData.started_at : Date.now());
  const [h, m] = time.split(':');
  base.setHours(+h, +m, 0, 0);
  if (!stormEditing && !currentSessionData.is_offline && base > Date.now() + 5 * 60000) base.setDate(base.getDate() - 1);
  return base.toISOString();
}

async function saveStormReport(publish) {
  const text = f => stormEl(f).value.trim() || null;
  const need = (f, message) => { toast(message, 'error'); stormEl(f).focus(); };
  if (!text('callsign')) return need('callsign', t('Who reported it?'));
  if (!text('kind')) return need('kind', t('What kind of report is it?'));
  if (!text('place')) return need('place', t('Where is it? The nearest town or crossroads is enough.'));
  if (!stormEl('amount').checkValidity()) return need('amount', t('Check the number'));
  const buttons = [stormEl('save'), stormEl('save-publish')];
  buttons.forEach(b => { b.disabled = true; });
  await finishStormSearch();
  const payload = {
    callsign: text('callsign'), name: text('name'), trained: stormEl('trained').checked,
    kind: text('kind'), detail: text('detail'), amount: text('amount') ? parseFloat(text('amount')) : null, measured: !!stormEl('measured').value,
    description: text('description'), place: text('place'), exact_location: text('exact'),
    lat: stormPoint ? stormPoint.lat : null, lon: stormPoint ? stormPoint.lon : null, point_rough: !!(stormPoint && stormPoint.rough),
    notes: text('notes'), urgent: stormEl('urgent').checked, observed_at: stormObservedAt(),
  };
  try {
    if (stormEditing) {
      await apiFetch(`/storm-reports/${stormEditing.id}`, { method: 'PUT', body: JSON.stringify(payload) });
    } else {
      Object.assign(payload, { publish, client_ref: stormRef });
      await apiFetch(`/sessions/${currentSessionId}/storm-reports`, { method: 'POST', body: JSON.stringify(payload) });
    }
    toast(publish || stormNet().storm_auto_publish && !stormEditing ? t('Report saved and published') : t('Report saved'));
    resetStormForm();
    await loadStormReports();
  } catch (e) {
    if (!(e instanceof TypeError)) toast(e.message, 'error');
    else if (stormEditing) toast(t('No connection. Your correction is still in the form: try again in a moment.'), 'error');
    else {
      payload.observed_at = payload.observed_at || new Date().toISOString();
      await queueStormReport(currentSessionId, payload, token);
      _registerBackgroundSync();
      resetStormForm();
      toast(t('No connection. The report is saved here and will be sent by itself.'));
      await refreshOfflineQueueBanner();
    }
  } finally { buttons.forEach(b => { b.disabled = false; }); }
}

function exportStormReports() { triggerDownload(`${API}/sessions/${currentSessionId}/storm-reports/export`); }
