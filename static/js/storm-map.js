// ============================================================
// STORM REPORTS — wording and map, shared by the net control panel
// (storm.js) and the public page (storm-reports.html). KINDS mirrors
// routers/storm.py, which decides what's allowed.
// ============================================================
const STORM_KINDS = {
  tornado:  { icon: '🌪️', color: '#ff3b3b', label: () => t('Tornado / funnel cloud'), details: { tornado: () => t('Tornado'), funnel_cloud: () => t('Funnel cloud'), wall_cloud: () => t('Wall cloud') } },
  hail:     { icon: '🧊', color: '#7dd3fc', label: () => t('Hail'), unit: 'in', ask: () => t('Size across (inches)'), details: {} },
  wind:     { icon: '💨', color: '#facc15', label: () => t('Wind'), unit: 'mph', ask: () => t('Speed (mph)'), details: { gust: () => t('Gust'), sustained: () => t('Sustained') } },
  flooding: { icon: '🌊', color: '#3b82f6', label: () => t('Flooding'), details: { rising: () => t('Water rising'), road: () => t('Over a road'), buildings: () => t('In buildings') } },
  rain:     { icon: '🌧️', color: '#38bdf8', label: () => t('Heavy rain'), unit: 'in', ask: () => t('Amount (inches)'), details: { last_hour: () => t('In the last hour'), last_24h: () => t('In the last 24 hours'), storm_total: () => t('Storm total') } },
  snow_ice: { icon: '❄️', color: '#c7d2fe', label: () => t('Snow / ice'), unit: 'in', ask: () => t('Depth (inches)'), details: { snow: () => t('Snow'), ice: () => t('Ice'), sleet: () => t('Sleet') } },
  damage:   { icon: '🏚️', color: '#fb923c', label: () => t('Damage'), details: { trees: () => t('Trees down'), power_lines: () => t('Power lines down'), building: () => t('Building damage') } },
  power_out: { icon: '🔌', color: '#e879f9', label: () => t('Power out'), details: { building: () => t('One building'), neighborhood: () => t('Neighborhood'), wide_area: () => t('Town or wider area') } },
  other:    { icon: '⛈️', color: '#a3a3a3', label: () => t('Other'), details: {} },
};

function stormKind(r) { return STORM_KINDS[r.kind] || STORM_KINDS.other; }

// "Wind — Gust, 58 mph (measured)". Plain text: escape it before using it as HTML.
function stormTitle(r) {
  const k = stormKind(r);
  const more = [];
  if (r.detail && k.details[r.detail]) more.push(k.details[r.detail]());
  if (r.amount != null) more.push(`${r.amount} ${k.unit} (${r.measured ? t('measured') : t('estimated')})`);
  return k.label() + (more.length ? ' — ' + more.join(', ') : '');
}

const _stormMaps = {};   // containerId -> { map, layer, seen }

// onPick(lat, lon), if given, makes a click on the map choose a point.
function initStormMap(containerId, start, onPick) {
  if (_stormMaps[containerId]) return _stormMaps[containerId];
  if (typeof L === 'undefined') return null;
  const map = L.map(containerId, { scrollWheelZoom: false });
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
  }).addTo(map);
  if (start) map.setView([start.lat, start.lon], start.zoom); else map.setView([39.8283, -98.5795], 3);
  if (onPick) map.on('click', e => { const p = e.latlng.wrap(); onPick(p.lat, p.lng); });
  _stormMaps[containerId] = { map, layer: L.layerGroup().addTo(map), seen: '' };
  return _stormMaps[containerId];
}

// popupHtml(r) must return safe HTML. Moves the view only when fit is true
// and the set of reports has changed, so it never pulls the map away from
// someone who is looking at it.
function updateStormMap(containerId, reports, popupHtml, fit) {
  const m = _stormMaps[containerId];
  if (!m) return;
  // A redraw would close the popup someone is reading.
  const key = JSON.stringify(reports);
  if (m.drawn === key) return;
  m.drawn = key;
  m.layer.clearLayers();
  const placed = reports.filter(r => r.lat != null);
  // Oldest first, so the newest end up on top.
  [...placed].reverse().forEach(r => {
    const k = stormKind(r);
    const name = stormTitle(r) + (r.cleared_at ? ` (${t('cleared')})` : '');
    if (r.approximate || r.point_rough) L.circle([r.lat, r.lon], { radius: 1600, color: k.color, weight: 1, fillOpacity: 0.15, interactive: false }).addTo(m.layer);
    L.marker([r.lat, r.lon], {
      title: name, alt: name, zIndexOffset: r.cleared_at ? -1000 : r.urgent ? 1000 : 0, opacity: r.cleared_at ? 0.6 : 1,
      icon: L.divIcon({
        className: '', iconSize: [30, 30], iconAnchor: [15, 15], popupAnchor: [0, -14],
        html: `<div style="width:30px;height:30px;border-radius:50%;background:#111128;border:3px solid ${r.cleared_at ? '#22c55e' : r.urgent ? '#ff3b3b' : k.color};display:flex;align-items:center;justify-content:center;font-size:15px;line-height:1;box-shadow:0 1px 4px rgba(0,0,0,.5)">${k.icon}${r.cleared_at ? '<span style="position:absolute;right:-4px;bottom:-4px;width:15px;height:15px;border-radius:50%;background:#22c55e;color:#000;font-size:11px;font-weight:700;line-height:15px;text-align:center">✓</span>' : ''}</div>`,
      }),
    }).bindPopup(popupHtml(r)).addTo(m.layer);
  });
  const seen = placed.map(r => r.id).sort((a, b) => a - b).join();
  if (fit && placed.length && seen !== m.seen) m.map.fitBounds(L.latLngBounds(placed.map(r => [r.lat, r.lon])), { padding: [40, 40], maxZoom: 12 });
  m.seen = seen;
}
