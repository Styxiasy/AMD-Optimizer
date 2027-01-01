import { BenchmarkEngine } from './benchmark.js';

// ---------------------------------------------------------------------------
// Constants and state
// ---------------------------------------------------------------------------
const RING_C = 2 * Math.PI * 50;
const DEFAULT_SAFETY = {
  edge_target_c: 78,
  edge_limit_c: 85,
  hotspot_target_c: 90,
  hotspot_limit_c: 100,
  power_limit_cap_pct: 10,
  max_clock_offset_pct: 8,
  max_fan_pct: 100,
  min_fan_pct: 20,
  fan_stop_c: 50,
  thermal_guard: true,
};
const VIEW_META = {
  dashboard: { title: 'Dashboard', eyebrow: 'Overview' },
  tune: { title: 'Auto-Tune', eyebrow: 'Safe performance search' },
  bench: { title: 'Benchmark', eyebrow: 'Measure before you change' },
  games: { title: 'Games', eyebrow: 'Launcher' },
  profiles: { title: 'Profiles', eyebrow: 'Tuning library' },
  safety: { title: 'Safety', eyebrow: 'Guard rails' },
};
const COLORS = {
  teal: '#24d6c4',
  ember: '#ff8a3d',
  amber: '#ffb02e',
  red: '#ff4358',
  blue: '#6d9bff',
  dim: '#5e6f87',
  grid: 'rgba(148, 170, 200, 0.09)',
  axis: '#5e6f87',
};

const state = { data: null };
const ui = {
  view: 'dashboard',
  chartMode: 'temps',
  stepSeconds: 12,
  benchDuration: 30,
  benchRes: { label: '1440p', width: 2560, height: 1440 },
  benchEngine: new BenchmarkEngine(),
  tuneEngine: new BenchmarkEngine(),
  benchRunning: false,
  benchSessionId: null,
  benchSamples: [],
  benchLastFeedAt: 0,
  benchErrorToastShown: false,
  tuneWasActive: false,
  tuneFeedId: null,
  tuneLastServerFeedAt: 0,
  tuneLiveFps: 0,
  safetyDirty: false,
  safetyInitialized: false,
  smokeRunning: false,
  profileInit: false,
  profileDirty: false,
  loading: false,
  offline: false,
  offlineToastShown: false,
  signatures: {},
  lastRefresh: 0,
};

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function escapeHTML(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function icon(name) {
  return `<svg aria-hidden="true"><use href="#i-${name}"></use></svg>`;
}

function num(value, digits = 0, fallback = '--') {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return fallback;
  return Number(value).toFixed(digits);
}

function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

function timeAgo(ts) {
  if (!ts) return 'Never';
  const seconds = Math.max(0, Math.round((Date.now() - ts * 1000) / 1000));
  if (seconds < 45) return 'Just now';
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' });
}

function clockTime(ts) {
  if (!ts) return '--:--:--';
  return new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function dateTime(ts) {
  if (!ts) return '--';
  return new Date(ts * 1000).toLocaleString([], {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

function toast(message, type = 'info', duration = 4200) {
  const root = $('#toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 240);
  }, duration);
}

async function api(path, options = {}) {
  const method = options.method || (options.body !== undefined ? 'POST' : 'GET');
  const init = { method, headers: {}, cache: 'no-store' };
  if (method !== 'GET') {
    init.headers['Content-Type'] = 'application/json';
    if (options.body !== undefined) init.body = JSON.stringify(options.body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (error) {
    throw new Error('Cannot reach PulseTune. Is the local server still running?');
  }
  let payload = null;
  try {
    payload = await res.json();
  } catch (error) {
    payload = null;
  }
  if (!res.ok || (payload && payload.ok === false)) {
    throw new Error((payload && payload.error) || `Request failed (${res.status}).`);
  }
  return payload;
}

async function action(path, body = {}, method = 'POST') {
  const payload = await api(path, { method, body: method === 'GET' ? undefined : body });
  return payload ? payload.data : null;
}

function setText(selector, text) {
  const el = $(selector);
  if (el) el.textContent = text;
}

function setHTML(selector, html) {
  const el = $(selector);
  if (el) el.innerHTML = html;
}

function profileIcon(kindOrId) {
  if (kindOrId === 'auto') return { cls: 'auto', icon: 'tune' };
  if (kindOrId === 'custom') return { cls: 'blue', icon: 'sliders' };
  if (kindOrId === 'stock') return { cls: 'teal', icon: 'shield' };
  if (kindOrId === 'balanced') return { cls: 'teal', icon: 'fan' };
  if (kindOrId === 'power-safe') return { cls: '', icon: 'bolt' };
  return { cls: '', icon: 'gauge' };
}

function kindLabel(kind) {
  if (kind === 'builtin') return 'BUILT-IN';
  if (kind === 'auto') return 'AUTO-TUNED';
  if (kind === 'custom') return 'CUSTOM';
  return 'PROFILE';
}

function fanLabel(resolved, profile) {
  if (resolved && resolved.fan_curve) return 'Adaptive curve';
  const preset = profile ? profile.fan_preset : 'stock';
  if (preset === 'quiet') return 'Quiet curve';
  if (preset === 'balanced') return 'Balanced curve';
  if (preset === 'aggressive') return 'Aggressive curve';
  if (preset === 'custom') return 'Adaptive curve';
  return 'Stock fan';
}

function chipsFromResolved(resolved, profile) {
  const r = resolved || {};
  const offset = Number(r.clock_offset_mhz) || 0;
  const power = Number(r.power_limit_pct) || 0;
  const volts = Number(r.voltage_offset_mv) || 0;
  const clockChip = offset > 0
    ? `<span class="chip chip-hot"><b>Core</b> +${offset} MHz</span>`
    : `<span class="chip"><b>Core</b> stock${r.max_clock_mhz ? ` ${r.max_clock_mhz} MHz` : ''}</span>`;
  const powerChip = power > 0
    ? `<span class="chip chip-hot"><b>Power</b> +${power}%</span>`
    : power < 0
      ? `<span class="chip"><b>Power</b> ${power}%</span>`
      : '<span class="chip"><b>Power</b> stock</span>';
  const voltChip = volts < 0 ? `<span class="chip"><b>Voltage</b> −${Math.abs(volts)} mV</span>` : '';
  return `${clockChip}${powerChip}${voltChip}<span class="chip"><b>Fan</b> ${fanLabel(r, profile)}</span>`;
}

function chipsForProfile(profile) {
  return chipsFromResolved(profile.resolved, profile);
}

function chipsForApplied(data) {
  const resolved = data.applied && data.applied.applied ? data.applied.applied : null;
  const profile = data.active_profile || null;
  const source = resolved || (profile && profile.resolved) || {};
  return chipsFromResolved(source, profile);
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------
function setView(view, updateHash = true) {
  if (!VIEW_META[view]) view = 'dashboard';
  ui.view = view;
  const app = $('#app');
  if (app) app.dataset.view = view;
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === view));
  $$('.view').forEach((section) => section.classList.toggle('active', section.id === `view-${view}`));
  setText('#pageTitle', VIEW_META[view].title);
  setText('#topEyebrow', VIEW_META[view].eyebrow);
  if (updateHash && location.hash !== `#${view}`) {
    history.replaceState(null, '', `#${view}`);
  }
  window.scrollTo({ top: 0, behavior: 'auto' });
  if (state.data) render();
}

// ---------------------------------------------------------------------------
// Polling
// ---------------------------------------------------------------------------
async function pollOnce(force = false) {
  if (ui.loading && !force) return;
  ui.loading = true;
  try {
    const res = await fetch('/api/status', { cache: 'no-store' });
    if (!res.ok) throw new Error(`Status request failed (${res.status}).`);
    const payload = await res.json();
    // /api/status answers {ok, data}; unwrap so state.data holds the payload.
    const data = payload && payload.ok === false ? null : (payload && 'data' in payload ? payload.data : payload);
    state.data = data;
    ui.lastRefresh = Date.now();
    if (ui.offline) {
      ui.offline = false;
      $('#offline-banner').classList.add('hidden');
      if (ui.offlineToastShown) {
        ui.offlineToastShown = false;
        toast('Connection restored.', 'success');
      }
    }
    onState(data);
    render();
  } catch (error) {
    if (!ui.offline) {
      ui.offline = true;
      $('#offline-banner').classList.remove('hidden');
      if (!ui.offlineToastShown) {
        ui.offlineToastShown = true;
        toast('Connection lost. Start python app.py again and reload.', 'error', 6000);
      }
    }
  } finally {
    ui.loading = false;
  }
}

async function pollLoop() {
  await pollOnce();
  setTimeout(pollLoop, ui.offline ? 2000 : 1000);
}

function onState(data) {
  const active = Boolean(data.tuner && data.tuner.active);
  if (active && !ui.tuneWasActive) {
    ui.tuneWasActive = true;
    if (data.tuner.feed_id && !ui.tuneFeedId && data.tuner.use_builtin_load !== false) {
      startTuneLoad(data.tuner.feed_id);
    }
  }
  if (!active && ui.tuneWasActive) {
    ui.tuneWasActive = false;
    stopTuneLoad();
    const result = data.tuner && data.tuner.result;
    if (result && result.status === 'completed') {
      toast(result.message || 'Auto-tune complete. Best profile applied.', 'success', 6500);
    } else if (result && result.status === 'rolled_back') {
      toast(result.message || 'Stability check failed. Previous profile restored.', 'error', 8000);
    } else if (result && result.status === 'cancelled') {
      toast(result.message || 'Auto-tune cancelled. Previous profile restored.', 'info', 4500);
    } else if (result && result.status === 'failed') {
      toast(result.message || 'Auto-tune stopped safely.', 'error', 7500);
    }
  }
}

// ---------------------------------------------------------------------------
// Render dispatcher
// ---------------------------------------------------------------------------
function render() {
  const data = state.data;
  if (!data) return;
  renderChrome(data);
  renderDashboard(data);
  renderTune(data);
  renderBench(data);
  renderGames(data);
  renderProfiles(data);
  renderSafety(data);
  renderSmoke(data);
}

function renderChrome(data) {
  const reading = data.reading || {};
  const status = data.status || {};
  const safety = data.safety || DEFAULT_SAFETY;

  const modeEl = $('#topMode');
  if (modeEl) {
    modeEl.classList.toggle('live', data.mode === 'live');
    modeEl.classList.toggle('warn', status.level === 'watch');
    modeEl.classList.toggle('danger', status.level === 'danger');
    const label = modeEl.querySelector('span:last-child');
    if (label) label.textContent = data.mode === 'live' ? 'Live ADLX' : 'Simulation';
  }
  const topProfile = $('#topProfile');
  if (topProfile) {
    const label = topProfile.querySelector('span:last-child');
    if (label) {
      label.textContent = data.guard && data.guard.override
        ? 'Guard override'
        : (data.active_profile ? data.active_profile.name : 'Safe Stock');
    }
    topProfile.classList.toggle('warn', Boolean(data.guard && data.guard.override));
  }
  const topWork = $('#topWorkload');
  if (topWork) {
    const label = topWork.querySelector('span');
    if (label) label.textContent = (data.workload && data.workload.label) || 'Idle';
    const use = topWork.querySelector('use');
    if (use) {
      const kind = data.workload ? data.workload.kind : 'idle';
      use.setAttribute('href', kind === 'benchmark' ? '#i-bench' : kind === 'game' ? '#i-game' : '#i-dash');
    }
  }

  setText('#navGameCount', String((data.games || []).length));
  // Sidebar footer version: keep it in sync with the backend instead of the
  // hardcoded string in the HTML, so it can never go stale on an update.
  const foot = $('#sideFoot');
  if (foot && data.version) {
    foot.textContent = `Local tool · no cloud · v${data.version}`;
  }
  const spark = $('#navTuneSpark');
  if (spark) spark.classList.toggle('on', Boolean(data.tuner && data.tuner.active));
  const safetyDot = $('#navSafetyDot');
  if (safetyDot) {
    safetyDot.className = 'nav-dot';
    if (status.level === 'danger') safetyDot.classList.add('danger');
    else if (status.level === 'watch') safetyDot.classList.add('warn');
    else if (!data.guard || !data.guard.enabled) safetyDot.classList.add('off');
  }

  const sideBadge = $('#sideModeBadge');
  if (sideBadge) {
    sideBadge.textContent = data.mode === 'live' ? 'LIVE ADLX' : 'SIMULATION';
    sideBadge.className = `badge ${data.mode === 'live' ? 'badge-live' : 'badge-sim'}`;
  }
  setText('#sideEdge', reading.edge_c != null ? `${num(reading.edge_c, 0)}°` : '--');
  setText('#sideHotspot', reading.hotspot_c != null ? `${num(reading.hotspot_c, 0)}°` : '--');
  const hotFrac = reading.hotspot_c != null
    ? clamp((reading.hotspot_c / safety.hotspot_limit_c) * 100, 0, 100)
    : 0;
  const sideBar = $('#sideGuardBar');
  if (sideBar) {
    sideBar.style.width = `${hotFrac}%`;
    sideBar.className = status.level === 'danger' ? 'danger' : status.level === 'watch' ? 'warn' : '';
  }
  let sideText = status.message || 'Waiting for readings…';
  if (data.tuner && data.tuner.active) sideText = 'Auto-tune running: the tuner checks every sample.';
  else if (data.guard && data.guard.override) sideText = 'Thermal guard override is active.';
  else if (data.guard && data.guard.state === 'fallback') sideText = 'Factory fallback is locked in.';
  else if (data.sensor && !data.sensor.ok) sideText = 'Sensor readings are unavailable. Tuning is blocked.';
  // The side text is aria-live: only rewrite it when the message actually
  // changes, so screen readers are not bombarded by the 1s poll.
  if (ui.signatures.sideText !== sideText) {
    ui.signatures.sideText = sideText;
    setText('#sideGuardText', sideText);
  }
}

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------
function updateGauge(prefix, value, target, limit) {
  const container = $(`#${prefix}Gauge`);
  const ring = $(`#${prefix}Ring`);
  const valueEl = $(`#${prefix}Value`);
  const limitEl = $(`#${prefix}LimitLabel`);
  if (!container || !ring) return;
  const hasValue = value !== null && value !== undefined && Number.isFinite(Number(value));
  const fraction = hasValue ? clamp(Number(value) / limit, 0, 1) : 0;
  ring.style.strokeDashoffset = String(RING_C * (1 - fraction));
  ring.style.strokeDasharray = String(RING_C);
  container.classList.toggle('warn', hasValue && value >= target && value < limit);
  container.classList.toggle('danger', hasValue && value >= limit);
  if (valueEl) valueEl.textContent = hasValue ? num(value, 0) : '--';
  if (limitEl) limitEl.textContent = `target ${num(target, 0)}° · limit ${num(limit, 0)}°C`;
}

function fpsSourceLabel(data) {
  const source = data.reading && data.reading.fps_source;
  if (source === 'benchmark') return 'benchmark FPS';
  if (source === 'adlx') return 'AMD driver FPS';
  if (source === 'simulation') return 'simulation model';
  return 'no active load';
}

function renderDashboard(data) {
  const reading = data.reading || {};
  const safety = data.safety || DEFAULT_SAFETY;
  const status = data.status || {};
  const stock = (data.gpu && data.gpu.stock) || {};
  const appliedResolved = (data.applied && data.applied.applied) || {};
  const activeProfile = data.active_profile;
  const tunerActive = Boolean(data.tuner && data.tuner.active);

  const modeBadge = $('#dashModeBadge');
  if (modeBadge) {
    modeBadge.textContent = data.mode === 'live' ? 'LIVE ADLX' : 'SIMULATION';
    modeBadge.className = `badge ${data.mode === 'live' ? 'badge-live' : 'badge-sim'}`;
  }
  const cardBadge = $('#dashCardBadge');
  if (cardBadge) {
    if (data.card && data.card.matched) {
      cardBadge.textContent = `${data.card.profile.toUpperCase()} PROFILE`;
    } else {
      cardBadge.textContent = 'GENERIC SAFE ENVELOPE';
    }
  }
  setText('#dashGpuName', data.gpu ? data.gpu.name : 'AMD Radeon GPU');
  const gpu = data.gpu || {};
  const vram = data.mode === 'live' && reading.vram_used_mb != null
    ? `${num(reading.vram_used_mb / 1024, 1)} / ${gpu.vram_gb || 8} GB VRAM in use`
    : `${gpu.vram_gb || 8} GB VRAM`;
  const cardLabel = (data.card && data.card.matched) ? 'Tuned profile' : 'Generic safe envelope';
  setText(
    '#dashGpuSub',
    `${gpu.architecture || 'AMD GPU'} · ${gpu.board_power_w || 180} W typical board power · ${vram} · ${cardLabel}`
  );
  const statusEl = $('#dashStatusMessage');
  if (statusEl) {
    const sensorDown = Boolean(data.sensor && !data.sensor.ok && data.sensor.error);
    statusEl.title = '';
    if (tunerActive) {
      statusEl.textContent = data.tuner.message || 'Auto-tune running…';
      statusEl.dataset.level = status.level || 'ok';
    } else if (sensorDown || data.tuning_blocked_reason) {
      statusEl.textContent = 'Live sensor readings are unavailable. Tuning is blocked.';
      statusEl.dataset.level = 'danger';
      statusEl.title = data.tuning_blocked_reason || (data.sensor && data.sensor.error) || '';
    } else {
      statusEl.textContent = status.message;
      statusEl.dataset.level = status.level || 'ok';
    }
  }

  updateGauge('edge', reading.edge_c, safety.edge_target_c, safety.edge_limit_c);
  updateGauge('hotspot', reading.hotspot_c, safety.hotspot_target_c, safety.hotspot_limit_c);

  const loaded = Boolean(reading.loaded);
  setText('#qFps', reading.fps != null && loaded ? `${num(reading.fps, 1)} FPS` : '--');
  setText('#qFpsSub', loaded ? fpsSourceLabel(data) : 'no active load');
  setText('#qClock', reading.clock_mhz != null ? `${num(reading.clock_mhz, 0)} MHz` : '--');
  const clockTarget = appliedResolved.max_clock_mhz ?? stock.clock_mhz;
  setText(
    '#qClockSub',
    clockTarget === stock.clock_mhz
      ? `stock ${num(stock.clock_mhz, 0)} MHz`
      : `target ${num(clockTarget, 0)} · stock ${num(stock.clock_mhz, 0)}`
  );
  setText('#qPower', reading.power_w != null ? `${num(reading.power_w, 0)} W` : '--');
  setText('#qPowerSub', `power cap ≤ ${num(data.power_cap_w, 0)} W`);
  setText('#qFan', reading.fan_pct != null ? `${num(reading.fan_pct, 0)}%` : '--');
  setText('#qFanSub', reading.fan_rpm != null ? `${num(reading.fan_rpm, 0)} RPM` : 'RPM not reported');

  const guardOverride = data.guard && data.guard.override;
  const kindBadge = $('#dashProfileKind');
  if (kindBadge) {
    kindBadge.textContent = guardOverride ? 'GUARD OVERRIDE' : kindLabel(activeProfile && activeProfile.kind);
    kindBadge.className = `badge ${guardOverride ? 'badge-danger' : activeProfile && activeProfile.kind === 'auto' ? 'badge-teal' : 'badge-muted'}`;
  }
  setText('#dashProfileName', guardOverride ? 'Thermal guard · Emergency cooling' : (activeProfile ? activeProfile.name : 'Safe Stock'));
  setText(
    '#dashProfileDesc',
    guardOverride
      ? 'A hard limit was reached. Power was cut to −10% with the aggressive fan curve.'
      : ((activeProfile && activeProfile.description) || 'Factory tuning and factory fan control.')
  );
  setHTML('#dashProfileChips', chipsForApplied(data));

  const workload = data.workload || { kind: 'idle', label: 'Idle', load: 0 };
  setText('#dashWorkloadText', workload.label || 'Idle');
  let workloadSub = 'No game or benchmark';
  if (workload.kind === 'benchmark' && data.tuner && data.tuner.active) workloadSub = 'Built-in GPU load for auto-tune';
  else if (workload.kind === 'benchmark') workloadSub = 'Built-in shader benchmark';
  else if (workload.kind === 'game') workloadSub = 'Launched with a PulseTune profile';
  else workloadSub = 'Card is resting at low load';
  setText('#dashWorkloadSub', workloadSub);
  const workIconUse = $('#dashWorkloadIcon use');
  if (workIconUse) workIconUse.setAttribute('href', workload.kind === 'benchmark' ? '#i-bench' : workload.kind === 'game' ? '#i-game' : '#i-dash');

  const guardBox = $('#dashGuardNote');
  if (guardBox) {
    guardBox.className = 'guard-note';
    let message = `Thermal guard is armed: edge ≥ ${num(safety.edge_limit_c, 0)} °C or hotspot ≥ ${num(safety.hotspot_limit_c, 0)} °C triggers it.`;
    if (tunerActive) {
      message = 'Thermal guard is paused while the auto-tuner runs its own per-sample checks.';
    } else if (data.tuning_blocked_reason || (data.sensor && !data.sensor.ok)) {
      guardBox.classList.add('danger');
      message = data.tuning_blocked_reason || 'Live sensor readings are unavailable. The guard cannot watch temperatures, so tuning is blocked.';
    } else if (!safety.thermal_guard) {
      guardBox.classList.add('warn');
      message = 'Thermal guard is turned off. Auto-tune still uses hard limits, but live protection is off.';
    } else if (data.guard && data.guard.override && data.guard.state === 'degraded') {
      guardBox.classList.add('danger');
      message = 'Guard override active: power cut to −10%, fan curve raised, clocks at stock. Cooling down…';
    } else if (data.guard && data.guard.state === 'fallback') {
      guardBox.classList.add('danger');
      message = 'Hard limit stayed on. Factory settings are locked in until temperatures recover.';
    } else if (status.level === 'watch') {
      guardBox.classList.add('warn');
      message = 'Temperature is at your target. The guard is watching closely.';
    }
    guardBox.innerHTML = `${icon('shield')}<span>${escapeHTML(message)}</span>`;
  }

  // Safety envelope card
  const edgeLimit = Number(safety.edge_limit_c);
  const edgeTarget = Number(safety.edge_target_c);
  const hotLimit = Number(safety.hotspot_limit_c);
  const hotTarget = Number(safety.hotspot_target_c);
  setText('#dashEdgeEnv', reading.edge_c != null ? `${num(reading.edge_c, 1)} / ${num(edgeLimit, 0)} °C` : `-- / ${num(edgeLimit, 0)} °C`);
  setText('#dashHotspotEnv', reading.hotspot_c != null ? `${num(reading.hotspot_c, 1)} / ${num(hotLimit, 0)} °C` : `-- / ${num(hotLimit, 0)} °C`);
  const edgeBar = $('#dashEdgeBar');
  if (edgeBar) {
    edgeBar.style.width = reading.edge_c != null ? `${clamp((reading.edge_c / edgeLimit) * 100, 0, 100)}%` : '0%';
    edgeBar.className = reading.edge_c != null && reading.edge_c >= edgeLimit ? 'danger' : reading.edge_c != null && reading.edge_c >= edgeTarget ? 'warn' : '';
  }
  const hotspotBar = $('#dashHotspotBar');
  if (hotspotBar) {
    hotspotBar.style.width = reading.hotspot_c != null ? `${clamp((reading.hotspot_c / hotLimit) * 100, 0, 100)}%` : '0%';
    hotspotBar.className = reading.hotspot_c != null && reading.hotspot_c >= hotLimit ? 'danger' : reading.hotspot_c != null && reading.hotspot_c >= hotTarget ? 'warn' : '';
  }
  const powerPct = Number(safety.power_limit_cap_pct) || 0;
  setText('#dashPowerEnv', `${num(data.power_cap_w, 0)} W ceiling · +${num(powerPct, 0)}%`);
  const powerBar = $('#dashPowerBar');
  if (powerBar) powerBar.style.width = `${clamp((powerPct / 20) * 100, 5, 100)}%`;

  const guardStateBox = $('#dashGuardBox');
  if (guardStateBox) {
    let cls = '';
    let title = 'Guard armed';
    let text = `Hard stop at ${num(edgeLimit, 0)} °C edge / ${num(hotLimit, 0)} °C hotspot.`;
    const gs = data.guard ? data.guard.state : 'ok';
    if (tunerActive) {
      title = 'Guard paused';
      text = 'The tuner checks every sample and aborts on a hard limit.';
    } else if (!safety.thermal_guard) {
      cls = 'warn';
      title = 'Guard disabled';
      text = 'Live thermal protection is off. You can turn it on in Safety.';
    } else if (gs === 'watch') {
      cls = 'warn';
      title = 'Running warm';
      text = 'At your target. The guard will act at the hard limit.';
    } else if (gs === 'degraded') {
      cls = 'danger';
      title = 'Guard override active';
      text = 'Emergency cooling applied. Cooling down…';
    } else if (gs === 'fallback') {
      cls = 'danger';
      title = 'Factory fallback';
      text = 'Hard limit stayed on. Stock settings are locked in.';
    }
    guardStateBox.className = `guard-state-box ${cls}`;
    guardStateBox.innerHTML = `${icon('shield')}<div><strong>${escapeHTML(title)}</strong><span>${escapeHTML(text)}</span></div>`;
  }

  // Quick profiles
  const quick = (data.profiles || []).filter((p) => p.kind === 'builtin');
  const autos = (data.profiles || []).filter((p) => p.kind === 'auto').sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  if (autos.length) quick.push(autos[0]);
  const quickSig = JSON.stringify(quick.map((p) => [p.id, p.active, p.resolved, p.name, p.description, tunerActive]));
  if (ui.signatures.quick !== quickSig) {
    ui.signatures.quick = quickSig;
    setHTML('#dashQuickProfiles', profileCardsHTML(quick, tunerActive));
  }

  updateChartLegend(data);
  if (ui.view === 'dashboard') drawDashboardChart(data);
}

// ---------------------------------------------------------------------------
// Dashboard chart
// ---------------------------------------------------------------------------
function roundRect(ctx, x, y, width, height, radius) {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.quadraticCurveTo(x + width, y, x + width, y + r);
  ctx.lineTo(x + width, y + height - r);
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
  ctx.lineTo(x + r, y + height);
  ctx.quadraticCurveTo(x, y + height, x, y + height - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

function drawSeries(ctx, points, color, baselineY, topY) {
  if (!points.length) return;
  const trace = () => {
    ctx.beginPath();
    ctx.moveTo(points[0].x, points[0].y);
    if (points.length === 2) {
      ctx.lineTo(points[1].x, points[1].y);
      return;
    }
    for (let i = 1; i < points.length - 1; i += 1) {
      const xc = (points[i].x + points[i + 1].x) / 2;
      const yc = (points[i].y + points[i + 1].y) / 2;
      ctx.quadraticCurveTo(points[i].x, points[i].y, xc, yc);
    }
    const last = points[points.length - 1];
    ctx.lineTo(last.x, last.y);
  };
  ctx.save();
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  if (topY !== null && topY !== undefined) {
    trace();
    ctx.lineTo(points[points.length - 1].x, baselineY);
    ctx.lineTo(points[0].x, baselineY);
    ctx.closePath();
    const gradient = ctx.createLinearGradient(0, topY, 0, baselineY);
    gradient.addColorStop(0, colorToRGBA(color, 0.2));
    gradient.addColorStop(1, colorToRGBA(color, 0));
    ctx.fillStyle = gradient;
    ctx.fill();
  }
  trace();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.2;
  ctx.shadowColor = colorToRGBA(color, 0.45);
  ctx.shadowBlur = 7;
  ctx.stroke();
  ctx.restore();
  const last = points[points.length - 1];
  ctx.beginPath();
  ctx.arc(last.x, last.y, 3.4, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.beginPath();
  ctx.arc(last.x, last.y, 6.5, 0, Math.PI * 2);
  ctx.strokeStyle = colorToRGBA(color, 0.25);
  ctx.lineWidth = 2;
  ctx.stroke();
}

function colorToRGBA(hex, alpha) {
  if (!hex.startsWith('#')) return hex;
  const value = hex.slice(1);
  const bigint = parseInt(value.length === 3 ? value.split('').map((c) => c + c).join('') : value, 16);
  const r = (bigint >> 16) & 255;
  const g = (bigint >> 8) & 255;
  const b = bigint & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function drawDashboardChart(data) {
  const canvas = $('#dashChart');
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 20 || rect.height < 20) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.round(rect.width);
  const height = Math.round(rect.height);
  if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = '10.5px "Cascadia Mono", Consolas, ui-monospace, monospace';
  ctx.textBaseline = 'middle';

  const history = (data.history || []).slice(-120);
  const safety = data.safety || DEFAULT_SAFETY;
  const pad = { left: 46, right: 14, top: 14, bottom: 24 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  if (plotW < 30 || plotH < 30) return;

  if (history.length < 2) {
    ctx.fillStyle = COLORS.axis;
    ctx.textAlign = 'center';
    ctx.font = '12px Inter, "Segoe UI", sans-serif';
    ctx.fillText('Collecting live samples…', width / 2, height / 2);
    return;
  }

  const mode = ui.chartMode;
  const readings = history.map((h) => h);
  let values = [];
  let thresholds = [];
  let unit = '';
  if (mode === 'temps') {
    values = readings.flatMap((h) => [h.edge_c, h.hotspot_c]).filter((v) => v != null);
    thresholds = [
      { value: Number(safety.hotspot_target_c), color: COLORS.amber, label: `TARGET ${num(safety.hotspot_target_c, 0)}°` },
      { value: Number(safety.hotspot_limit_c), color: COLORS.red, label: `LIMIT ${num(safety.hotspot_limit_c, 0)}°` },
    ];
    unit = '°';
  } else if (mode === 'clock') {
    const stock = data.gpu && data.gpu.stock ? data.gpu.stock.clock_mhz : 0;
    values = readings.map((h) => h.clock_mhz).filter((v) => v != null);
    if (stock) values.push(stock);
    thresholds = stock ? [{ value: stock, color: COLORS.dim, label: `STOCK ${num(stock, 0)}` }] : [];
    unit = '';
  } else {
    values = readings.map((h) => h.power_w).filter((v) => v != null);
    values.push(data.power_cap_w || 198);
    thresholds = [{ value: Number(data.power_cap_w || 198), color: COLORS.red, label: `CAP ${num(data.power_cap_w || 198, 0)} W` }];
    unit = 'W';
  }
  thresholds.forEach((t) => values.push(t.value));
  if (!values.length) values = [0, 100];

  let rawMin = Math.min(...values);
  let rawMax = Math.max(...values);
  let yMin;
  let yMax;
  if (mode === 'temps') {
    yMin = Math.max(20, Math.floor((rawMin - 6) / 10) * 10);
    yMax = Math.ceil((rawMax + 5) / 10) * 10;
    if (yMax - yMin < 30) yMax = yMin + 30;
  } else if (mode === 'clock') {
    yMin = Math.max(400, Math.floor((rawMin - 180) / 100) * 100);
    yMax = Math.ceil((rawMax + 180) / 100) * 100;
    if (yMax - yMin < 600) yMax = yMin + 600;
  } else {
    yMin = 0;
    yMax = Math.ceil((rawMax + 30) / 50) * 50;
    if (yMax < 100) yMax = 100;
  }
  if (yMax <= yMin) yMax = yMin + 10;

  const xFor = (index) => pad.left + (plotW * index) / Math.max(1, history.length - 1);
  const yFor = (value) => pad.top + plotH - ((Number(value) - yMin) / (yMax - yMin)) * plotH;

  // Grid and Y labels
  const ticks = 4;
  ctx.lineWidth = 1;
  ctx.textAlign = 'right';
  for (let i = 0; i <= ticks; i += 1) {
    const value = yMin + ((yMax - yMin) * i) / ticks;
    const y = Math.round(yFor(value)) + 0.5;
    ctx.strokeStyle = COLORS.grid;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    ctx.fillStyle = COLORS.axis;
    ctx.fillText(`${Math.round(value)}${unit}`, pad.left - 8, y);
  }

  // X labels relative to the newest sample.
  const lastTs = history[history.length - 1].ts || Date.now() / 1000;
  ctx.textBaseline = 'top';
  ctx.fillStyle = COLORS.axis;
  const xLabelIndexes = [0, Math.floor((history.length - 1) / 2), history.length - 2, history.length - 1];
  const usedX = [];
  xLabelIndexes.forEach((idx, order) => {
    if (idx < 0) return;
    const x = xFor(idx);
    if (usedX.some((v) => Math.abs(v - x) < 38)) return;
    usedX.push(x);
    const secondsAgo = Math.max(0, Math.round(lastTs - (history[idx].ts || lastTs)));
    ctx.textAlign = order === 0 ? 'left' : order === xLabelIndexes.length - 1 ? 'right' : 'center';
    const labelX = order === 0 ? pad.left : order === xLabelIndexes.length - 1 ? width - pad.right : x;
    ctx.fillText(secondsAgo <= 1 ? 'now' : `-${secondsAgo}s`, labelX, height - pad.bottom + 8);
  });
  ctx.textBaseline = 'middle';

  // Threshold lines
  thresholds.forEach((t) => {
    if (t.value < yMin || t.value > yMax) return;
    const y = Math.round(yFor(t.value)) + 0.5;
    ctx.save();
    ctx.strokeStyle = colorToRGBA(t.color, 0.85);
    ctx.setLineDash([5, 5]);
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.font = '600 9.5px "Cascadia Mono", Consolas, monospace';
    const textWidth = ctx.measureText(t.label).width;
    const labelX = width - pad.right - textWidth - 4;
    const labelY = clamp(y - 11, pad.top + 2, pad.top + plotH - 12);
    ctx.fillStyle = 'rgba(9, 13, 20, 0.82)';
    roundRect(ctx, labelX - 5, labelY - 7, textWidth + 10, 14, 5);
    ctx.fill();
    ctx.fillStyle = t.color;
    ctx.textAlign = 'left';
    ctx.fillText(t.label, labelX, labelY);
    ctx.restore();
  });

  const baselineY = pad.top + plotH;
  if (mode === 'temps') {
    const edgePoints = history.map((h, i) => (h.edge_c != null ? { x: xFor(i), y: yFor(h.edge_c) } : null)).filter(Boolean);
    const hotPoints = history.map((h, i) => (h.hotspot_c != null ? { x: xFor(i), y: yFor(h.hotspot_c) } : null)).filter(Boolean);
    drawSeries(ctx, hotPoints, COLORS.ember, baselineY, pad.top);
    drawSeries(ctx, edgePoints, COLORS.teal, null, null);
  } else if (mode === 'clock') {
    const clockPoints = history.map((h, i) => (h.clock_mhz != null ? { x: xFor(i), y: yFor(h.clock_mhz) } : null)).filter(Boolean);
    drawSeries(ctx, clockPoints, COLORS.blue, baselineY, pad.top);
  } else {
    const powerPoints = history.map((h, i) => (h.power_w != null ? { x: xFor(i), y: yFor(h.power_w) } : null)).filter(Boolean);
    drawSeries(ctx, powerPoints, COLORS.amber, baselineY, pad.top);
  }
}

function updateChartLegend(data) {
  const legend = $('#dashLegend');
  if (!legend) return;
  const safety = data.safety || DEFAULT_SAFETY;
  let html = '';
  if (ui.chartMode === 'temps') {
    html = `<span><i class="legend-dot teal"></i>Edge temperature</span>
      <span><i class="legend-dot ember"></i>Hotspot temperature</span>
      <span style="color:${COLORS.amber}"><i class="legend-dash"></i>Hotspot target ${num(safety.hotspot_target_c, 0)} °C</span>
      <span style="color:${COLORS.red}"><i class="legend-dash"></i>Hotspot hard limit ${num(safety.hotspot_limit_c, 0)} °C</span>`;
  } else if (ui.chartMode === 'clock') {
    const stock = data.gpu && data.gpu.stock ? data.gpu.stock.clock_mhz : 0;
    html = `<span><i class="legend-dot blue"></i>Core clock (MHz)</span>
      <span style="color:${COLORS.dim}"><i class="legend-dash"></i>Factory ceiling ${num(stock, 0)} MHz</span>`;
  } else {
    html = `<span><i class="legend-dot amber"></i>Board power (W)</span>
      <span style="color:${COLORS.red}"><i class="legend-dash"></i>Power cap ${num(data.power_cap_w || 198, 0)} W (+${num(safety.power_limit_cap_pct, 0)}%)</span>`;
  }
  if (ui.signatures.legend !== html) {
    ui.signatures.legend = html;
    legend.innerHTML = html;
  }
}

// ---------------------------------------------------------------------------
// Profile cards
// ---------------------------------------------------------------------------
function profileCardsHTML(list, disabled = false) {
  if (!list.length) return '';
  return list.map((p) => {
    const ic = profileIcon(p.kind === 'builtin' ? p.id : p.kind);
    const active = Boolean(p.active);
    const label = active ? 'Applied' : 'Apply';
    const btnClass = active ? 'btn-ghost' : 'btn-primary';
    return `<article class="profile-card ${active ? 'active' : ''}">
      <div class="profile-card-top">
        <span class="profile-icon ${ic.cls}">${icon(ic.icon)}</span>
        ${active ? '<span class="profile-status">Active</span>' : `<span class="badge badge-muted">${kindLabel(p.kind)}</span>`}
      </div>
      <h4>${escapeHTML(p.name)}</h4>
      <p>${escapeHTML(p.description || '')}</p>
      <div class="chips">${chipsForProfile(p)}</div>
      <div class="profile-card-foot">
        <button class="btn ${btnClass} btn-sm" type="button" data-action="apply-profile" data-id="${escapeHTML(p.id)}" ${active || disabled ? 'disabled' : ''}>${active ? 'Applied' : disabled ? 'Tuning…' : label}</button>
      </div>
    </article>`;
  }).join('');
}

// ---------------------------------------------------------------------------
// Fan curve preview (mirrors the backend curve shapes for display only)
// ---------------------------------------------------------------------------
// One entry per curve temperature: the first is the fan-stop zone.
const FAN_TEMP_FRACTIONS = [0, 0.12, 0.28, 0.45, 0.62, 0.78, 0.88, 0.94, 1];
const FAN_SPEED_FRACTIONS = {
  quiet: [0, 0.03, 0.09, 0.16, 0.25, 0.4, 0.6, 0.81, 1],
  balanced: [0, 0.05, 0.14, 0.25, 0.38, 0.5, 0.69, 0.84, 1],
  aggressive: [0, 0.15, 0.3, 0.48, 0.65, 0.8, 0.9, 0.95, 1],
};
// How far above the configured stop temperature each preset keeps the fan
// off. Aggressive has no stop zone: it is the thermal guard's curve.
const FAN_STOP_OFFSET = { quiet: 5, balanced: 0 };

function fanCurveForPreset(preset, safety) {
  if (!preset || preset === 'stock') return null;
  const s = {
    edge_limit_c: Number(safety.edge_limit_c),
    min_fan_pct: Number(safety.min_fan_pct),
    max_fan_pct: Number(safety.max_fan_pct),
    fan_stop_c: safety.fan_stop_c != null ? Number(safety.fan_stop_c) : 50,
  };
  const fractions = FAN_SPEED_FRACTIONS[preset] || FAN_SPEED_FRACTIONS.balanced;
  const offset = FAN_STOP_OFFSET[preset];
  let lowTemp = offset != null ? s.fan_stop_c + offset : s.fan_stop_c;
  lowTemp = Math.min(lowTemp, s.edge_limit_c - 10);
  const span = Math.max(10, s.edge_limit_c - lowTemp);
  const temps = FAN_TEMP_FRACTIONS.map((f) => Math.round(lowTemp + span * f));
  const speeds = fractions.map((f) => Math.round(s.min_fan_pct + (s.max_fan_pct - s.min_fan_pct) * f));
  if (offset != null) speeds[0] = 0;
  speeds[speeds.length - 1] = Math.round(s.max_fan_pct);
  return temps.map((t, i) => [t, speeds[i]]);
}

function fanPreviewHTML(preset, safety, idSuffix = 'a') {
  const curve = fanCurveForPreset(preset, safety);
  if (!curve) return '<div class="fan-preview-empty">Stock fan control. The driver chooses fan speed from its own curve.</div>';
  const width = 600;
  const height = 90;
  const pad = { left: 8, right: 8, top: 6, bottom: 6 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const tempMin = 35;
  const tempMax = 105;
  const xFor = (t) => pad.left + ((t - tempMin) / (tempMax - tempMin)) * plotW;
  const yFor = (s) => pad.top + plotH - (s / 100) * plotH;
  const pts = curve.map(([t, s]) => [xFor(t), yFor(s)]);
  const line = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const area = `${line} L${pts[pts.length - 1][0].toFixed(1)},${(pad.top + plotH).toFixed(1)} L${pts[0][0].toFixed(1)},${(pad.top + plotH).toFixed(1)} Z`;
  const grid = [25, 50, 75, 100].map((v) => `<line x1="${pad.left}" x2="${width - pad.right}" y1="${yFor(v).toFixed(1)}" y2="${yFor(v).toFixed(1)}" stroke="rgba(148,170,200,.12)" stroke-width="1" vector-effect="non-scaling-stroke"/>`).join('');
  const dots = pts.map((p) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="4" fill="#0d131d" stroke="${COLORS.ember}" stroke-width="2" vector-effect="non-scaling-stroke"/>`).join('');
  return `<div class="fan-preview-head"><span>FAN CURVE · ${curve[0][0]}–${curve[curve.length - 1][0]} °C</span><span>${curve[0][1]}% → ${curve[curve.length - 1][1]}% by ${num(safety.edge_limit_c, 0)} °C</span></div>
    <div class="fan-chart">
      <div class="fan-ylabels"><span>100%</span><span>0%</span></div>
      <div class="fan-plot">
        <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id="fanGrad-${idSuffix}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="rgba(255,138,61,.34)"/><stop offset="1" stop-color="rgba(255,138,61,0)"/></linearGradient></defs>
          ${grid}
          <line x1="${pad.left}" x2="${pad.left}" y1="${pad.top}" y2="${pad.top + plotH}" stroke="rgba(148,170,200,.2)" stroke-width="1" vector-effect="non-scaling-stroke"/>
          <line x1="${pad.left}" x2="${width - pad.right}" y1="${pad.top + plotH}" y2="${pad.top + plotH}" stroke="rgba(148,170,200,.2)" stroke-width="1" vector-effect="non-scaling-stroke"/>
          <path d="${area}" fill="url(#fanGrad-${idSuffix})" stroke="none"/>
          <path d="${line}" fill="none" stroke="${COLORS.ember}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
          ${dots}
        </svg>
      </div>
    </div>
    <div class="fan-xlabels"><span></span><div class="fan-x-row"><span>${tempMin} °C</span><span>${tempMax} °C</span></div></div>`;
}

// ---------------------------------------------------------------------------
// Auto-Tune view
// ---------------------------------------------------------------------------
function tunePhaseLabel(phase) {
  if (!phase) return 'IDLE';
  const map = {
    starting: 'STARTING',
    baseline: 'BASELINE',
    testing: 'TESTING',
    finalizing: 'FINALIZING',
    stability: 'STABILITY CHECK',
    rollback: 'ROLLING BACK',
    done: 'DONE',
    completed: 'COMPLETE',
    rolled_back: 'STABILITY ROLLBACK',
    cancelled: 'CANCELLED',
    failed: 'ROLLED BACK',
    idle: 'IDLE',
  };
  return map[phase] || String(phase).toUpperCase();
}

function tunePhaseTitle(phase) {
  const map = {
    starting: 'Preparing the run',
    baseline: 'Measuring factory baseline',
    testing: 'Testing a candidate',
    finalizing: 'Applying the best profile',
    stability: 'Stability check under load',
    rollback: 'Restoring the previous safe profile',
    done: 'Tune complete',
    completed: 'Best safe profile applied',
    rolled_back: 'Stability check failed — previous profile restored',
    cancelled: 'Tune cancelled',
    failed: 'Tune stopped safely',
    idle: 'Ready to tune',
  };
  return map[phase] || 'Auto-tune';
}

function updateTuneEstimate() {
  const strong = $('#tuneEstimate strong');
  const span = $('#tuneEstimate span');
  if (!strong || !span) return;
  if (ui.stepSeconds <= 8) {
    strong.textContent = 'About 45 to 70 seconds';
  } else if (ui.stepSeconds <= 12) {
    strong.textContent = 'About 1 to 2 minutes';
  } else {
    strong.textContent = 'About 2 to 3 minutes';
  }
  span.textContent = `Based on a ${ui.stepSeconds}s window. A run needs 5 to 9 windows depending on clock steps.`;
}

function trialResultBadge(result, isBest) {
  if (isBest) return '<span class="badge badge-ember">BEST</span>';
  const map = {
    baseline: ['badge-muted', 'BASELINE'],
    pass: ['badge-ok', 'PASS'],
    thermal_stop: ['badge-warn', 'TEMP STOP'],
    hard_stop: ['badge-danger', 'HARD STOP'],
    no_gain: ['badge-muted', 'NO GAIN'],
    best: ['badge-ember', 'BEST'],
  };
  const [cls, label] = map[result] || ['badge-muted', String(result || '').toUpperCase()];
  return `<span class="badge ${cls}">${label}</span>`;
}

function renderTuneTrials(trials, result) {
  const container = $('#tuneTrials');
  const summary = $('#tuneLogSummary');
  if (!container) return;
  const bestIndex = result && result.best ? result.best.index : -1;
  const baseline = (trials || []).find((t) => t.kind === 'baseline');
  const sig = JSON.stringify((trials || []).map((t) => [
    t.index, t.label, t.result, t.avg_fps, t.peak_hotspot_c, t.peak_edge_c, t.power_limit_pct,
    t.max_clock_mhz, t.avg_clock_mhz, t.avg_fan_pct, t.reason,
  ])) + `|${bestIndex}`;
  if (summary) {
    summary.textContent = (!trials || !trials.length)
      ? 'No trials yet'
      : `${trials.length} trial${trials.length === 1 ? '' : 's'} recorded`;
  }
  if (ui.signatures.trials === sig) return;
  ui.signatures.trials = sig;
  if (!trials || !trials.length) {
    container.innerHTML = '<div class="trial-empty">No trials yet. The baseline is measured first, then each cooling, power, and clock step appears here with its peak temperatures.</div>';
    return;
  }
  container.innerHTML = trials.map((t, i) => {
    const isBest = t.index === bestIndex;
    const baselineFps = baseline && baseline.avg_fps;
    const delta = t.avg_fps != null && baselineFps
      ? ((t.avg_fps / baselineFps - 1) * 100)
      : null;
    const fpsText = t.avg_fps != null
      ? `<span>FPS <b>${num(t.avg_fps, 1)}</b>${delta != null && t.kind !== 'baseline' ? ` (${delta >= 0 ? '+' : ''}${num(delta, 1)}%)` : ''}</span>`
      : '<span>FPS <b>not reported</b></span>';
    const metrics = [
      fpsText,
      `<span>Hotspot peak <b>${t.peak_hotspot_c != null ? `${num(t.peak_hotspot_c, 1)} °C` : '--'}</b></span>`,
      `<span>Edge peak <b>${t.peak_edge_c != null ? `${num(t.peak_edge_c, 1)} °C` : '--'}</b></span>`,
      `<span>Clock <b>${t.max_clock_mhz != null ? `${num(t.max_clock_mhz, 0)} MHz` : '--'}</b></span>`,
      `<span>Power <b>${t.power_limit_pct >= 0 ? '+' : ''}${num(t.power_limit_pct, 0)}%</b></span>`,
      `<span>Fan <b>${t.avg_fan_pct != null ? `${num(t.avg_fan_pct, 0)}%` : '--'}</b></span>`,
    ].join('');
    const cls = isBest ? 'best' : t.kind === 'baseline' ? 'baseline' : t.result === 'pass' ? 'pass' : t.result === 'thermal_stop' || t.result === 'no_gain' ? 'fail' : t.result === 'hard_stop' ? 'fail' : '';
    return `<div class="trial-row ${cls}">
      <span class="trial-index">${String(i + 1).padStart(2, '0')}</span>
      <div class="trial-main">
        <strong>${escapeHTML(t.label)}</strong>
        <div class="trial-metrics">${metrics}</div>
        ${t.reason ? `<span class="trial-reason">${escapeHTML(t.reason)}</span>` : ''}
      </div>
      <div class="trial-result">${trialResultBadge(t.result, isBest)}</div>
    </div>`;
  }).join('');
}

function renderTuneResult(data, result, active) {
  const container = $('#tuneResult');
  const badge = $('#tuneResultBadge');
  if (!container) return;
  const previewProfileId = (result && (result.profile_id || (data.auto_result && data.auto_result.profile_id))) || '';
  const activeNow = Boolean(previewProfileId && data.active_profile_id === previewProfileId && !(data.guard && data.guard.override));
  let mode = 'empty';
  let sigSource = '';
  if (active) {
    mode = 'active';
    sigSource = `active|${Math.round((data.tuner.progress || 0) * 10)}|${data.tuner.message || ''}`;
  } else if (result && (result.status === 'completed' || result.status === 'failed' || result.status === 'cancelled' || result.status === 'rolled_back')) {
    mode = result.status;
    sigSource = `${mode}|${result.finished_at || result.started_at}|${result.profile_id || ''}|${result.message || ''}|${activeNow}`;
  } else if (result) {
    sigSource = `legacy|${JSON.stringify(result).length}|${result.message || ''}`;
    mode = result.status || 'empty';
  }
  if (ui.signatures.tuneResult === sigSource) return;
  ui.signatures.tuneResult = sigSource;

  if (badge) {
    badge.className = 'badge badge-muted';
    if (mode === 'active') { badge.textContent = 'RUNNING'; badge.className = 'badge badge-ember'; }
    else if (mode === 'completed') { badge.textContent = 'BEST FOUND'; badge.className = 'badge badge-ok'; }
    else if (mode === 'failed') { badge.textContent = 'ROLLED BACK'; badge.className = 'badge badge-danger'; }
    else if (mode === 'rolled_back') { badge.textContent = 'STABILITY ROLLBACK'; badge.className = 'badge badge-danger'; }
    else if (mode === 'cancelled') { badge.textContent = 'CANCELLED'; badge.className = 'badge badge-warn'; }
    else badge.textContent = 'NO RUN YET';
  }

  if (mode === 'active') {
    container.innerHTML = `<div class="result-empty">
      <span class="profile-icon auto">${icon('tune')}</span>
      <strong style="color:#eef3fa;font-size:15px;">Searching for the best safe profile</strong>
      <span>The tuner applies the best passing candidate when it finishes, then runs a short stability check under load. A hard-limit hit stops the run and restores factory settings. If the stability check fails, the previous profile is restored.</span>
      <div class="chips"><span class="chip">Per-sample thermal checks</span><span class="chip">Stability check under load</span><span class="chip">No voltage or VRAM changes</span></div>
    </div>`;
    return;
  }
  if (mode === 'empty' || !result) {
    container.innerHTML = `<div class="result-empty">
      <span class="profile-icon auto">${icon('tune')}</span>
      <strong style="color:#eef3fa;font-size:15px;">No result yet</strong>
      <span>Start auto-tune to measure the factory baseline and search for the highest core clock and power limit that stays under your targets.</span>
      <div class="chips"><span class="chip">Typical result: +3% to +8% FPS</span><span class="chip">No voltage changes</span></div>
    </div>`;
    return;
  }
  if (mode === 'failed' || mode === 'cancelled' || mode === 'rolled_back') {
    const danger = mode === 'failed' || mode === 'rolled_back';
    const heading = mode === 'rolled_back'
      ? 'Stability check failed — previous profile restored'
      : (danger ? 'Run stopped and rolled back' : 'Run cancelled');
    container.innerHTML = `<div class="result-fail ${danger ? 'danger' : ''}">
      <span class="fail-icon">${icon(danger ? 'alert' : 'x')}</span>
      <strong style="font-size:15px;color:#eef3fa;">${heading}</strong>
      <span>${escapeHTML(result.message || (danger ? 'The tuner stopped safely.' : 'Factory settings were restored.'))}</span>
      <div class="result-actions">
        <button class="btn btn-primary btn-sm" type="button" data-action="tune-again">${icon('tune')}Run again</button>
        <button class="btn btn-ghost btn-sm" type="button" data-action="reset-stock">${icon('refresh')}Reset to stock</button>
      </div>
    </div>`;
    return;
  }

  const best = result.best || {};
  const baseline = result.baseline || {};
  const gain = result.fps_gain_pct != null ? Number(result.fps_gain_pct) : null;
  const offset = Number(best.clock_offset_mhz) || 0;
  const power = Number(best.power_limit_pct) || 0;
  const gainText = gain != null
    ? `${gain >= 0 ? '+' : ''}${num(gain, 1)}%`
    : `${offset >= 0 ? '+' : ''}${offset} MHz`;
  const gainLabel = gain != null ? 'FPS vs factory baseline' : 'core clock offset';
  const avgFps = gain != null ? `${num(baseline.avg_fps, 1)} → ${num(best.avg_fps, 1)}` : `${num(best.avg_fps, 1)} FPS`;
  const profileId = previewProfileId;
  const isActive = activeNow;
  const profileName = result.profile_name || (data.auto_result && data.auto_result.profile_name) || 'Auto-Tuned · Max Safe';
  const stability = result.stability || null;
  const stabilityLine = stability
    ? `<p class="hint" style="margin-bottom:12px;">Stability check over ${num(stability.duration_s, 0)}s under load: ${stability.avg_fps != null ? `${num(stability.avg_fps, 1)} avg FPS` : 'no FPS source'}, peak hotspot ${stability.peak_hotspot_c != null ? `${num(stability.peak_hotspot_c, 1)} °C` : '--'}.</p>`
    : '';
  container.innerHTML = `<div class="result-hero ${gain != null && gain < 0 ? 'negative' : ''}">
      <span class="result-gain">${escapeHTML(gainText)}</span><small>${gainLabel}</small>
    </div>
    <p class="result-sub">${escapeHTML(result.message || 'Best safe profile found.')}</p>
    <div class="result-grid">
      <div><small>AVG FPS</small><strong>${avgFps}</strong></div>
      <div><small>PEAK HOTSPOT</small><strong>${best.peak_hotspot_c != null ? `${num(best.peak_hotspot_c, 1)} °C` : '--'}</strong></div>
      <div><small>PEAK EDGE</small><strong>${best.peak_edge_c != null ? `${num(best.peak_edge_c, 1)} °C` : '--'}</strong></div>
      <div><small>BEST SETTINGS</small><strong>+${offset} MHz · ${power >= 0 ? '+' : ''}${power}%</strong></div>
    </div>
    <p class="hint" style="margin-bottom:8px;">Saved as <strong style="color:#dce7f4;">${escapeHTML(profileName)}</strong>. Peak hotspot stayed under your ${num((data.safety || DEFAULT_SAFETY).hotspot_target_c, 0)} °C target.</p>
    ${stabilityLine}
    <div class="result-actions">
      <button class="btn ${isActive ? 'btn-ghost' : 'btn-primary'} btn-sm" type="button" data-action="apply-best" data-id="${escapeHTML(profileId)}" ${isActive || !profileId ? 'disabled' : ''}>${icon(isActive ? 'check' : 'play')}${isActive ? 'Profile applied' : 'Apply best profile'}</button>
      <button class="btn btn-ghost btn-sm" type="button" data-action="tune-again">${icon('refresh')}Run again</button>
      <button class="btn btn-ghost btn-sm" type="button" data-action="reset-stock">${icon('shield')}Reset to stock</button>
    </div>`;
}

function renderTune(data) {
  const tuner = data.tuner || {};
  const active = Boolean(tuner.active);
  const result = tuner.result || null;
  const safety = data.safety || DEFAULT_SAFETY;

  // Setup controls
  $$('#tuneStepOptions button').forEach((btn) => {
    btn.classList.toggle('active', Number(btn.dataset.step) === ui.stepSeconds);
    btn.disabled = active;
  });
  const builtin = $('#tuneBuiltinLoad');
  if (builtin) builtin.disabled = active;
  const loadHint = $('#tuneLoadHint');
  if (loadHint) {
    let hintText;
    if (builtin && !builtin.checked) {
      hintText = data.mode === 'live'
        ? 'No browser load: live mode reads FPS from the game through ADLX. With no game running, the tuner uses clock headroom only.'
        : 'No browser load: the simulation model still supplies a load for the search.';
      if (data.mode === 'live' && !data.active_game) {
        hintText += ' Without a game or the built-in load there is no FPS evidence: the run relies on temperature alone, so treat the result as a thermal ceiling, not a measured speed.';
      }
    } else {
      hintText = data.mode === 'live'
        ? 'The tuner measures real FPS from the benchmark renderer on this page and real sensors from ADLX.'
        : 'The simulation model supplies both the load and the readings. On Windows with ADLX, this loads the real GPU.';
    }
    loadHint.textContent = hintText;
  }
  const startBtn = $('#tuneStartBtn');
  const cancelBtn = $('#tuneCancelBtn');
  const blockedReason = data.tuning_blocked_reason || '';
  if (startBtn) {
    startBtn.disabled = active || ui.offline || Boolean(blockedReason);
    startBtn.title = blockedReason || '';
    startBtn.innerHTML = active ? `${icon('tune')}Tuning…` : `${icon('tune')}Start auto-tune`;
  }
  if (cancelBtn) cancelBtn.classList.toggle('hidden', !active);
  updateTuneEstimate();

  // Progress header
  const phaseBadge = $('#tunePhaseBadge');
  const phase = active ? tuner.phase : (result ? result.status : 'idle');
  if (phaseBadge) {
    let cls = 'badge badge-muted';
    if (active) cls = 'badge badge-ember';
    else if (phase === 'completed') cls = 'badge badge-ok';
    else if (phase === 'failed' || phase === 'rolled_back') cls = 'badge badge-danger';
    else if (phase === 'cancelled') cls = 'badge badge-warn';
    phaseBadge.className = cls;
    phaseBadge.textContent = tunePhaseLabel(active ? (tuner.phase || 'starting') : phase);
  }
  setText('#tunePhaseTitle', active ? tunePhaseTitle(tuner.phase) : (result ? tunePhaseTitle(result.status) : 'Ready to tune'));
  let message = 'Pick a window and start. The built-in load will run on this page.';
  if (active) {
    message = `${tuner.message || 'Working…'}${tuner.elapsed_s != null ? ` · ${num(tuner.elapsed_s, 0)}s elapsed` : ''}`;
  } else if (result) {
    message = result.message || '';
  }
  setText('#tuneMessage', message);
  const progress = active ? clamp(Number(tuner.progress) || 0, 0, 1) : (result ? 1 : 0);
  setText('#tuneProgressPct', `${Math.round(progress * 100)}%`);
  const bar = $('#tuneProgressBar');
  if (bar) bar.style.width = `${progress * 100}%`;

  // Live current numbers
  const reading = (active && tuner.current) ? tuner.current : (data.reading || {});
  setText('#tuneCurFps', reading.fps != null && (reading.loaded || active) ? `${num(reading.fps, 1)}` : '--');
  setText('#tuneCurClock', reading.clock_mhz != null ? `${num(reading.clock_mhz, 0)}` : '--');
  setText('#tuneCurPower', reading.power_w != null ? `${num(reading.power_w, 0)}` : '--');
  setText('#tuneCurEdge', reading.edge_c != null ? `${num(reading.edge_c, 1)}` : '--');
  setText('#tuneCurHot', reading.hotspot_c != null ? `${num(reading.hotspot_c, 1)}` : '--');
  setText('#tuneCurFan', reading.fan_pct != null ? `${num(reading.fan_pct, 0)}` : '--');

  // Load overlay
  const overlay = $('#tuneLoadOverlay');
  if (overlay) {
    const running = Boolean(ui.tuneFeedId);
    overlay.classList.toggle('running', running);
    const fpsEl = $('#tuneLoadFps');
    const small = overlay.querySelector('small');
    if (running) {
      if (fpsEl) fpsEl.textContent = ui.tuneLiveFps ? `GPU load · ${num(ui.tuneLiveFps, 1)} FPS` : 'Starting GPU load…';
    } else if (active) {
      if (fpsEl) fpsEl.textContent = tuner.use_builtin_load === false ? 'Built-in load is off' : 'GPU load idle';
    } else {
      if (fpsEl) fpsEl.textContent = 'GPU load idle';
    }
    if (small) {
      small.textContent = running ? 'Built-in WebGL2 shader load' : 'Starts with auto-tune';
    }
  }

  renderTuneTrials(active ? (tuner.trials || []) : ((result && result.trials) || tuner.trials || []), active ? null : result);
  renderTuneResult(data, result, active);
}

// ---------------------------------------------------------------------------
// Tune/browser load wiring
// ---------------------------------------------------------------------------
const feedControllers = new Set();

function abortFeeds() {
  for (const controller of feedControllers) {
    try { controller.abort(); } catch (error) { /* ignore */ }
  }
  feedControllers.clear();
}

async function sendFeed(sessionId, fps) {
  if (!sessionId) return;
  const controller = new AbortController();
  feedControllers.add(controller);
  try {
    await fetch('/api/benchmark/feed', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, fps }),
      signal: controller.signal,
    });
  } catch (error) {
    // Aborted on stop/finish, or the session ended; the state poll settles the UI.
  } finally {
    feedControllers.delete(controller);
  }
}

function startTuneLoad(feedId) {
  if (!feedId) return;
  stopTuneLoad();
  ui.tuneFeedId = feedId;
  ui.tuneLastServerFeedAt = 0;
  ui.tuneLiveFps = 0;
  let errorShown = false;
  const reportError = (error) => {
    ui.tuneFeedId = null;
    if (errorShown) return;
    errorShown = true;
    toast(`Built-in GPU load could not start: ${error.message} Auto-tune continues with ADLX FPS or clock headroom.`, 'warn', 6500);
  };
  const canvas = $('#tuneCanvas');
  if (!canvas) {
    ui.tuneFeedId = null;
    return;
  }
  try {
    ui.tuneEngine.start(canvas, {
      duration: null,
      onFeed: (fps) => {
        ui.tuneLiveFps = fps;
        const now = performance.now();
        if (now - ui.tuneLastServerFeedAt > 420) {
          ui.tuneLastServerFeedAt = now;
          sendFeed(feedId, fps);
        }
      },
      onSample: (fps) => { ui.tuneLiveFps = fps; },
      onProgress: () => {},
      onError: reportError,
    });
  } catch (error) {
    reportError(error);
  }
}

function stopTuneLoad() {
  abortFeeds();
  try { ui.tuneEngine.stop(true); } catch (error) { /* ignore */ }
  ui.tuneFeedId = null;
  ui.tuneLastServerFeedAt = 0;
  ui.tuneLiveFps = 0;
  const overlay = $('#tuneLoadOverlay');
  if (overlay) overlay.classList.remove('running');
}

async function startAutoTune() {
  if (state.data && state.data.tuner && state.data.tuner.active) return;
  const useBuiltin = Boolean($('#tuneBuiltinLoad') && $('#tuneBuiltinLoad').checked);
  try {
    const res = await action('/api/tune/start', { step_seconds: ui.stepSeconds, use_builtin_load: useBuiltin });
    // Only mark the run as active once the server accepted it; otherwise a
    // failed start would look like an ended run on the next poll.
    ui.tuneWasActive = true;
    if (res.feed_id) {
      ui.tuneFeedId = res.feed_id;
      startTuneLoad(res.feed_id);
    }
    toast(useBuiltin ? 'Auto-tune started with the built-in GPU load.' : 'Auto-tune started.', 'info', 3500);
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 6500);
  }
}

async function cancelAutoTune() {
  try {
    await action('/api/tune/cancel', {});
    // Stop the browser load and abort in-flight FPS feeds right away so no
    // late feed can hit the API after the tuner marks itself inactive.
    stopTuneLoad();
    toast('Cancelling auto-tune. Previous profile will be restored.', 'info');
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 5500);
  }
}

// ---------------------------------------------------------------------------
// Benchmark view
// ---------------------------------------------------------------------------
function renderBenchLatest(data) {
  const container = $('#benchLatest');
  const badge = $('#benchLatestBadge');
  if (!container) return;
  const list = data.benchmarks || [];
  const latest = list.length ? list[list.length - 1] : null;
  const activeServer = data.benchmark && data.benchmark.active;
  const sig = `${activeServer ? 'active' : 'idle'}|${JSON.stringify(latest)}|${ui.benchRunning}`;
  if (ui.signatures.benchLatest === sig) return;
  ui.signatures.benchLatest = sig;

  if (badge) {
    if (activeServer) {
      badge.textContent = 'RUNNING';
      badge.className = 'badge badge-ember';
    } else if (latest) {
      badge.textContent = latest.mode === 'live' ? 'MEASURED' : 'SIMULATED';
      badge.className = `badge ${latest.mode === 'live' ? 'badge-live' : 'badge-sim'}`;
    } else {
      badge.textContent = 'NONE';
      badge.className = 'badge badge-muted';
    }
  }
  if (!latest) {
    container.innerHTML = `<div class="bench-empty">${activeServer ? 'A benchmark is running. The result appears here when it finishes.' : 'No benchmark yet. Run the built-in load to measure average FPS, 1% low FPS, temperatures, clocks, and power.'}</div>`;
    return;
  }
  container.innerHTML = `<div class="big-fps"><strong>${latest.avg_fps != null ? num(latest.avg_fps, 1) : '--'}</strong><span>AVG FPS</span></div>
    <div class="bench-stats">
      <div><small>1% LOW FPS</small><strong>${latest.low_1_fps != null ? num(latest.low_1_fps, 1) : '--'}</strong></div>
      <div><small>AVG TEMP</small><strong>${latest.avg_edge_c != null ? `${num(latest.avg_edge_c, 1)} °C` : '--'}</strong></div>
      <div><small>PEAK HOTSPOT</small><strong>${latest.peak_hotspot_c != null ? `${num(latest.peak_hotspot_c, 1)} °C` : '--'}</strong></div>
      <div><small>AVG CLOCK</small><strong>${latest.avg_clock_mhz != null ? `${num(latest.avg_clock_mhz, 0)} MHz` : '--'}</strong></div>
      <div><small>AVG POWER</small><strong>${latest.avg_power_w != null ? `${num(latest.avg_power_w, 0)} W` : '--'}</strong></div>
      <div><small>AVG FAN</small><strong>${latest.avg_fan_pct != null ? `${num(latest.avg_fan_pct, 0)}%` : '--'}</strong></div>
    </div>
    <p class="hint">${escapeHTML(latest.profile_name || 'Profile')} · ${escapeHTML(dateTime(latest.created_at))} · ${num(latest.duration_s, 0)}s · ${latest.fps_samples || 0} FPS samples${latest.mode === 'simulation' ? ' · simulation model' : ' · live benchmark feed'}</p>`;
}

function renderBench(data) {
  const list = data.benchmarks || [];
  const activeServer = data.benchmark && data.benchmark.active;
  const running = ui.benchRunning;

  $$('#benchDurations button').forEach((btn) => {
    btn.classList.toggle('active', Number(btn.dataset.duration) === ui.benchDuration);
    btn.disabled = running;
  });
  $$('#benchResolutions button').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.res === `${ui.benchRes.width}x${ui.benchRes.height}`);
    btn.disabled = running;
  });
  // FPS, temperatures, clocks, fan and power in one line over the render.
  const reading = data.reading || {};
  const stats = [
    reading.edge_c != null ? `${num(reading.edge_c, 1)} °C edge` : null,
    reading.hotspot_c != null ? `${num(reading.hotspot_c, 1)} °C hotspot` : null,
    reading.clock_mhz != null ? `${num(reading.clock_mhz, 0)} MHz` : null,
    reading.fan_pct != null ? `${num(reading.fan_pct, 0)}% fan` : null,
    reading.power_w != null ? `${num(reading.power_w, 0)} W` : null,
    `${ui.benchRes.width}×${ui.benchRes.height}`,
  ].filter(Boolean);
  setText('#benchLiveStats', stats.join('  ·  '));
  const startBtn = $('#benchStartBtn');
  const stopBtn = $('#benchStopBtn');
  if (startBtn) {
    startBtn.classList.toggle('hidden', running);
    startBtn.disabled = running || Boolean(activeServer && !running);
    if (!running) startBtn.innerHTML = `${icon('play')}Run benchmark`;
  }
  // Show Stop for both this tab's run and a run started elsewhere, so a
  // stale session can always be cancelled from the UI.
  if (stopBtn) stopBtn.classList.toggle('hidden', !(running || activeServer));
  const badge = $('#benchBadge');
  if (badge) {
    if (running) { badge.textContent = 'RUNNING'; badge.className = 'badge badge-ember'; }
    else if (activeServer) { badge.textContent = 'RUNNING ELSEWHERE'; badge.className = 'badge badge-warn'; }
    else { badge.textContent = 'READY'; badge.className = 'badge badge-muted'; }
  }
  if (!running && activeServer) {
    setText('#benchTimer', 'Benchmark is running in another tab or window');
  }

  const sig = JSON.stringify(list.map((b) => [b.id, b.avg_fps, b.low_1_fps, b.peak_hotspot_c]));
  if (ui.signatures.benchHistory !== sig) {
    ui.signatures.benchHistory = sig;
    const body = $('#benchHistoryBody');
    if (body) {
      if (!list.length) {
        body.innerHTML = '<tr><td colspan="9" class="table-empty">No benchmark runs yet. Your first result will appear here.</td></tr>';
      } else {
        body.innerHTML = list.slice().reverse().map((b) => `<tr>
          <td>${escapeHTML(dateTime(b.created_at))}</td>
          <td>${escapeHTML(b.profile_name || 'Profile')}</td>
          <td>${b.avg_fps != null ? num(b.avg_fps, 1) : '--'}</td>
          <td>${b.low_1_fps != null ? num(b.low_1_fps, 1) : '--'}</td>
          <td>${b.avg_edge_c != null ? `${num(b.avg_edge_c, 1)} °C` : '--'}</td>
          <td>${b.peak_hotspot_c != null ? `${num(b.peak_hotspot_c, 1)} °C` : '--'}</td>
          <td>${b.avg_clock_mhz != null ? `${num(b.avg_clock_mhz, 0)} MHz` : '--'}</td>
          <td>${b.avg_power_w != null ? `${num(b.avg_power_w, 0)} W` : '--'}</td>
          <td>${num(b.duration_s, 0)}s</td>
        </tr>`).join('');
      }
    }
  }
  renderBenchLatest(data);
}

function setBenchLive(fps, elapsed, duration) {
  setText('#benchLiveFps', fps != null ? num(fps, 1) : '--');
  if (duration && elapsed != null) {
    setText('#benchTimer', `${num(elapsed, 1)}s / ${num(duration, 0)}s`);
  }
}

function resetBenchUiState() {
  ui.benchRunning = false;
  ui.benchSessionId = null;
  ui.benchSamples = [];
  ui.benchLastFeedAt = 0;
  ui.benchErrorToastShown = false;
  const bar = $('#benchProgressBar');
  if (bar) bar.style.width = '0%';
}

async function startBenchmark() {
  if (ui.benchRunning) return;
  const duration = ui.benchDuration;
  let session;
  try {
    session = await action('/api/benchmark/start', { duration_s: duration });
  } catch (error) {
    toast(error.message, 'error', 6000);
    return;
  }
  ui.benchRunning = true;
  ui.benchSessionId = session.session_id;
  ui.benchSamples = [];
  ui.benchLastFeedAt = 0;
  ui.benchErrorToastShown = false;
  setText('#benchLiveFps', '--');
  setText('#benchTimer', 'Warming up the shader…');
  const bar = $('#benchProgressBar');
  if (bar) bar.style.width = '0%';
  renderBench(state.data || {});

  try {
    ui.benchEngine.start($('#benchCanvas'), {
      duration,
      width: ui.benchRes.width,
      height: ui.benchRes.height,
      onSample: (fps, elapsed) => setBenchLive(fps, elapsed, duration),
      onFeed: (fps) => {
        const now = performance.now();
        if (now - ui.benchLastFeedAt > 420) {
          ui.benchLastFeedAt = now;
          sendFeed(ui.benchSessionId, fps);
        }
      },
      onProgress: ({ elapsed, progress }) => {
        const progressBar = $('#benchProgressBar');
        if (progressBar) progressBar.style.width = `${clamp(progress || 0, 0, 1) * 100}%`;
        setText('#benchTimer', `${num(elapsed, 1)}s / ${num(duration, 0)}s`);
      },
      onComplete: async (samples) => {
        const sessionId = ui.benchSessionId;
        ui.benchRunning = false;
        abortFeeds();
        try { ui.benchEngine.stop(true); } catch (error) { /* ignore */ }
        try {
          const result = await action('/api/benchmark/finish', {
            session_id: sessionId,
            samples,
            duration_s: duration,
            resolution: ui.benchEngine.renderSize(),
            quality: ui.benchRes.label,
          });
          if (result && result.avg_fps != null) {
            toast(`Benchmark complete: ${num(result.avg_fps, 1)} avg FPS, ${num(result.low_1_fps, 1)} FPS 1% low.`, 'success', 6000);
          } else {
            toast('Benchmark complete.', 'success');
          }
        } catch (error) {
          toast(error.message, 'error', 6500);
        }
        ui.benchSessionId = null;
        ui.benchSamples = [];
        await pollOnce(true);
      },
      onError: async (error) => {
        if (ui.benchErrorToastShown) return;
        ui.benchErrorToastShown = true;
        const sessionId = ui.benchSessionId;
        abortFeeds();
        try { ui.benchEngine.stop(true); } catch (ignored) { /* ignore */ }
        if (sessionId) {
          try { await action('/api/benchmark/cancel', { session_id: sessionId }); } catch (ignored) { /* ignore */ }
        }
        resetBenchUiState();
        toast(`Benchmark could not continue: ${error.message}`, 'error', 7000);
        await pollOnce(true);
      },
    });
  } catch (error) {
    if (!ui.benchErrorToastShown) {
      ui.benchErrorToastShown = true;
      const sessionId = ui.benchSessionId;
      abortFeeds();
      if (sessionId) {
        try { await action('/api/benchmark/cancel', { session_id: sessionId }); } catch (ignored) { /* ignore */ }
      }
      resetBenchUiState();
      toast(error.message, 'error', 7000);
      await pollOnce(true);
    }
  }
}

async function stopBenchmark() {
  // Also handle a benchmark that is active in another tab or window.
  const foreign = !ui.benchRunning
    && state.data
    && state.data.benchmark
    && state.data.benchmark.active;
  const sessionId = ui.benchSessionId
    || (state.data && state.data.benchmark ? state.data.benchmark.session_id : null);
  if (!ui.benchRunning && !sessionId) return;
  abortFeeds();
  try { ui.benchEngine.stop(true); } catch (error) { /* ignore */ }
  resetBenchUiState();
  try {
    await action('/api/benchmark/cancel', { session_id: sessionId });
    toast(foreign ? 'Benchmark stopped (it was running elsewhere).' : 'Benchmark stopped.', 'info');
  } catch (error) {
    toast(error.message, 'error', 5000);
  }
  await pollOnce(true);
}

// ---------------------------------------------------------------------------
// Games view
// ---------------------------------------------------------------------------
function profileOptionsHTML(profiles, selectedId) {
  return (profiles || []).map((p) => `<option value="${escapeHTML(p.id)}" ${p.id === selectedId ? 'selected' : ''}>${escapeHTML(p.name)}</option>`).join('');
}

function gameIconStyle(name) {
  let hash = 0;
  for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  const hue = hash % 360;
  return `background: linear-gradient(135deg, hsl(${hue} 68% 50%), hsl(${(hue + 42) % 360} 66% 34%));`;
}

function initials(name) {
  const words = String(name || '?').trim().split(/\s+/).filter(Boolean);
  if (!words.length) return '?';
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

function presetChipsHTML(preset) {
  if (!preset) return '';
  const rows = [
    ['Resolution', preset.resolution],
    ['FSR', preset.fsr],
    ['Quality', preset.quality],
    ['Ray tracing', preset.ray_tracing],
    ['Frame cap', preset.frame_cap],
  ];
  return rows.map(([label, value]) => `<span class="chip"><b>${escapeHTML(label)}</b> ${escapeHTML(value)}</span>`).join('');
}

function presetOptionsHTML(presets, selectedId) {
  return (presets || []).map((p) => `<option value="${escapeHTML(p.id)}" ${p.id === selectedId ? 'selected' : ''}>${escapeHTML(p.name)}</option>`).join('');
}

function gamePresetHTML(preset, notes) {
  const noteText = String(notes || '').trim();
  if (!preset) {
    return `<div class="game-preset"><div class="game-preset-head"><span class="eyebrow">In-game starting preset</span></div><p class="game-preset-summary">No in-game preset selected. Use Edit to choose one.</p></div>`;
  }
  const tips = Array.isArray(preset.tips) && preset.tips.length
    ? `<details class="game-preset-more"><summary>Preset tips</summary><ul class="preset-tips">${preset.tips.map((tip) => `<li>${escapeHTML(tip)}</li>`).join('')}</ul></details>`
    : '';
  return `<div class="game-preset">
    <div class="game-preset-head">
      <span class="eyebrow">In-game starting preset</span>
      <span class="badge badge-teal">${escapeHTML(preset.name)}</span>
    </div>
    <div class="preset-chips">${presetChipsHTML(preset)}</div>
    <p class="game-preset-summary">${escapeHTML(preset.summary)}</p>
    ${tips}
    <div class="game-note-box ${noteText ? '' : 'empty'}">
      <small>PER-GAME NOTES</small>
      <p>${noteText ? escapeHTML(noteText) : 'No notes yet. Use Edit to add setup tips for this game.'}</p>
    </div>
  </div>`;
}

function renderGames(data) {
  const container = $('#gamesGrid');
  if (!container) return;
  const games = data.games || [];
  const profiles = data.profiles || [];
  const presets = data.game_presets || [];
  const tunerActive = Boolean(data.tuner && data.tuner.active);
  const anyRunning = Boolean(data.active_game);
  const sig = JSON.stringify({
    games: games.map((g) => [g.id, g.name, g.path, g.profile_id, g.exists, g.active, g.last_played, g.graphics_preset, g.notes]),
    presets: presets.map((p) => [p.id, p.summary, p.resolution, p.fsr, p.quality]),
    profiles: profiles.map((p) => [p.id, p.name]),
    tunerActive,
    anyRunning,
  });
  if (ui.signatures.games === sig) return;
  ui.signatures.games = sig;

  if (!games.length) {
    container.innerHTML = `<div class="games-empty">
      <span class="empty-icon">${icon('game')}</span>
      <h3>Your library is empty</h3>
      <p>Add a game executable or scan your installed Steam library. PulseTune applies a tuning profile before launch and watches temperatures while the game runs.</p>
      <div class="row-actions" style="justify-content:center;">
        <button class="btn btn-primary" type="button" data-action="open-add-game">${icon('plus')}Add your first game</button>
        <button class="btn btn-ghost" type="button" data-action="scan-steam">${icon('refresh')}Scan Steam</button>
      </div>
    </div>`;
    return;
  }

  container.innerHTML = games.map((game) => {
    const running = Boolean(game.active);
    const iconCls = gameIconStyle(game.name);
    const selectDisabled = tunerActive ? 'disabled' : '';
    const preset = game.graphics || presets.find((p) => p.id === game.graphics_preset) || null;
    let launchLabel = 'Launch';
    if (running) launchLabel = 'Running';
    else if (tunerActive) launchLabel = 'Tuning…';
    const launchDisabled = running || tunerActive || anyRunning || !game.exists;
    return `<article class="game-card ${running ? 'running' : ''}">
      <div class="game-top">
        <span class="game-icon" style="${iconCls}">${escapeHTML(initials(game.name))}</span>
        <div class="game-title">
          <h3 title="${escapeHTML(game.name)}">${escapeHTML(game.name)}</h3>
          <span>${running ? 'Running from PulseTune' : game.last_played ? `Last played ${escapeHTML(timeAgo(game.last_played))}` : 'Never launched from here'}</span>
        </div>
        <div class="game-top-actions">
          <button class="icon-btn" type="button" data-action="edit-game" data-id="${escapeHTML(game.id)}" title="Edit game, preset, and notes" aria-label="Edit ${escapeHTML(game.name)}">${icon('sliders')}</button>
          <button class="icon-btn danger" type="button" data-action="delete-game" data-id="${escapeHTML(game.id)}" title="Remove game" aria-label="Remove ${escapeHTML(game.name)}" ${running ? 'disabled' : ''}>${icon('trash')}</button>
        </div>
      </div>
      <div class="game-path" title="${escapeHTML(game.path)}">${escapeHTML(game.path)}</div>
      ${game.exists ? '' : '<div class="game-missing">File not found at this path. Edit the path or re-add the game. The profile can still be changed.</div>'}
      <div class="game-fields">
        <div class="field">
          <label for="game-profile-${escapeHTML(game.id)}">Tuning profile</label>
          <select id="game-profile-${escapeHTML(game.id)}" data-game-profile="${escapeHTML(game.id)}" ${selectDisabled}>${profileOptionsHTML(profiles, game.profile_id)}</select>
        </div>
        <button class="btn ${running ? 'btn-ghost' : 'btn-primary'}" type="button" data-action="launch-game" data-id="${escapeHTML(game.id)}" ${launchDisabled ? 'disabled' : ''} title="${launchDisabled ? (running ? 'Already running from PulseTune' : tunerActive ? 'Wait for auto-tune to finish' : anyRunning ? 'Close the running game first' : !game.exists ? 'Executable not found at this path' : '') : 'Apply the profile and launch'}">${icon(running ? 'pulse' : 'play')}${launchLabel}</button>
      </div>
      ${gamePresetHTML(preset, game.notes)}
    </article>`;
  }).join('');
}

function openGameModal(game = null) {
  if (!state.data) return;
  const editing = Boolean(game && game.id);
  const profiles = state.data.profiles || [];
  const presets = state.data.game_presets || [];
  const selectedPreset = (game && game.graphics_preset) || '1080p-high-refresh';
  const selectedProfile = (game && game.profile_id) || 'power-safe';
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal-backdrop" data-action="close-modal">
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="gameModalTitle">
      <div class="modal-head">
        <div><span class="eyebrow">Launcher</span><h3 id="gameModalTitle">${editing ? 'Edit game' : 'Add a game'}</h3><p>Point to the game executable, pick a GPU tuning profile, and choose an in-game starting preset.</p></div>
        <button class="icon-btn" type="button" data-action="close-modal" aria-label="Close">${icon('x')}</button>
      </div>
      <form id="gameForm" autocomplete="off">
        <div class="field">
          <label for="gmName">Game name</label>
          <input type="text" id="gmName" maxlength="60" placeholder="e.g. Cyberpunk 2077" value="${escapeHTML((game && game.name) || '')}" required>
        </div>
        <div class="field">
          <label for="gmPath">Executable path</label>
          <input type="text" id="gmPath" maxlength="500" placeholder="C:\\Games\\Game\\game.exe" value="${escapeHTML((game && game.path) || '')}" required>
          <small class="hint">The file must exist when you press Launch. For Steam games, use the game's .exe inside steamapps\\common.</small>
        </div>
        <div class="field">
          <label for="gmArgs">Launch arguments (optional)</label>
          <input type="text" id="gmArgs" maxlength="300" placeholder="-windowed -novid" value="${escapeHTML((game && game.args) || '')}">
        </div>
        <div class="field">
          <label for="gmProfile">GPU tuning profile</label>
          <select id="gmProfile">${profileOptionsHTML(profiles, selectedProfile)}</select>
        </div>
        <div class="field">
          <label for="gmPreset">In-game starting preset</label>
          <select id="gmPreset">${presetOptionsHTML(presets, selectedPreset)}</select>
          <div class="preset-preview" id="gmPresetPreview"></div>
          <small class="hint">A starting point for the game's own graphics menu. PulseTune does not edit game files or in-game options for you.</small>
        </div>
        <div class="field">
          <label for="gmNotes">Per-game notes (optional)</label>
          <textarea id="gmNotes" maxlength="500" rows="3" placeholder="e.g. Set FSR Quality, turn off motion blur, cap at 120 FPS">${escapeHTML((game && game.notes) || '')}</textarea>
          <small class="hint">These notes stay with this game and show on its launcher card. 500 characters maximum.</small>
        </div>
        <div class="modal-actions">
          <button class="btn btn-ghost" type="button" data-action="close-modal">Cancel</button>
          <button class="btn btn-primary" type="submit">${icon(editing ? 'check' : 'plus')}${editing ? 'Save changes' : 'Add game'}</button>
        </div>
      </form>
    </div>
  </div>`;
  const presetSelect = $('#gmPreset');
  const updatePresetPreview = () => {
    const preview = $('#gmPresetPreview');
    if (!preview || !presetSelect) return;
    const preset = presets.find((p) => p.id === presetSelect.value);
    if (!preset) {
      preview.innerHTML = '';
      return;
    }
    preview.innerHTML = `<div class="preset-chips">${presetChipsHTML(preset)}</div>
      <p class="game-preset-summary">${escapeHTML(preset.summary)}</p>
      <ul class="preset-tips">${(preset.tips || []).map((tip) => `<li>${escapeHTML(tip)}</li>`).join('')}</ul>`;
  };
  if (presetSelect) {
    presetSelect.addEventListener('change', updatePresetPreview);
    updatePresetPreview();
  }
  const form = $('#gameForm');
  if (form) {
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const body = {
        name: $('#gmName').value.trim(),
        path: $('#gmPath').value.trim(),
        args: $('#gmArgs').value.trim(),
        profile_id: $('#gmProfile').value,
        graphics_preset: $('#gmPreset').value,
        notes: $('#gmNotes').value.trim(),
      };
      try {
        if (editing) {
          await action(`/api/games/${encodeURIComponent(game.id)}`, body, 'PATCH');
          closeModal();
          toast(`Saved changes to ${body.name || 'game'}.`, 'success');
        } else {
          await action('/api/games', body);
          closeModal();
          toast(`Added ${body.name || 'game'}.`, 'success');
        }
        await pollOnce(true);
      } catch (error) {
        toast(error.message, 'error', 5500);
      }
    });
  }
  const nameInput = $('#gmName');
  if (nameInput) setTimeout(() => nameInput.focus(), 60);

  // Keyboard access: Escape closes, Tab cycles inside the modal.
  const modalEl = root.querySelector('.modal');
  if (modalEl) {
    modalEl.addEventListener('keydown', (event) => {
      if (event.key !== 'Tab') return;
      const focusables = modalEl.querySelectorAll(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }
}

function openGameEditModal(gameId) {
  if (!state.data) return;
  const game = (state.data.games || []).find((g) => g.id === gameId);
  if (game) openGameModal(game);
}

function closeModal() {
  const root = $('#modal-root');
  if (root) root.innerHTML = '';
}

async function scanSteam() {
  const btn = $('#scanSteamBtn');
  if (btn) btn.classList.add('is-busy');
  try {
    const res = await action('/api/games/scan/steam', {});
    toast(res.message || 'Steam scan finished.', res.added ? 'success' : 'info', 5500);
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 6000);
  } finally {
    if (btn) btn.classList.remove('is-busy');
  }
}

// ---------------------------------------------------------------------------
// Profiles view
// ---------------------------------------------------------------------------
function clockStepInfo(data) {
  const stock = data.gpu.stock;
  const ranges = data.gpu.ranges;
  const rangeStep = Math.max(1, Math.round(ranges.clock.step || 25));
  const target = stock.clock_mhz * 0.02;
  const step = Math.max(rangeStep, Math.max(1, Math.round(target / rangeStep)) * rangeStep);
  const cap = Math.min(stock.clock_mhz * (data.safety.max_clock_offset_pct / 100), ranges.clock.max - stock.clock_mhz);
  const roundedCap = Math.floor(Math.max(0, cap) / step + 1e-9) * step;
  return { step, roundedCap, maxOffset: Math.max(0, cap) };
}

function initializeProfileForm(data) {
  const form = $('#customProfileForm');
  if (!form) return;
  const stock = data.gpu.stock;
  const ranges = data.gpu.ranges;
  const safety = data.safety;
  const info = clockStepInfo(data);
  const clock = $('#cpClock');
  clock.min = '0';
  clock.max = String(Math.max(0, Math.floor(info.roundedCap)));
  clock.step = String(info.step);
  clock.value = '0';
  const power = $('#cpPower');
  power.min = String(Math.max(-15, Math.ceil(ranges.power.min)));
  power.max = String(Math.floor(Math.min(safety.power_limit_cap_pct, ranges.power.max)));
  power.step = '1';
  power.value = '0';
  const voltage = $('#cpVoltage');
  voltage.min = '-100';
  voltage.max = '0';
  voltage.step = '10';
  voltage.value = '0';
  $('#cpFan').value = 'aggressive';
  $('#cpName').value = '';
  ui.profileInit = true;
  ui.profileDirty = false;
  updateProfileFormPreview(data);
}

function updateProfileFormPreview(data) {
  const clock = $('#cpClock');
  if (!clock) return;
  const stock = data.gpu.stock;
  const info = clockStepInfo(data);
  const offset = Number(clock.value) || 0;
  const power = Number($('#cpPower').value) || 0;
  const voltage = Number($('#cpVoltage').value) || 0;
  const fan = $('#cpFan').value;
  const safety = data.safety;
  const boardPower = data.card ? data.card.board_power_w : 180;

  setText('#cpClockValue', `+${offset} MHz`);
  setText('#cpClockSub', `Stock ceiling ${num(stock.clock_mhz, 0)} MHz → target ${num(stock.clock_mhz + offset, 0)} MHz. Max allowed offset is +${num(clock.max, 0)} MHz.`);
  setText('#cpPowerValue', `${power >= 0 ? '+' : ''}${power}%`);
  setText('#cpPowerSub', `Up to about ${num(boardPower * (1 + power / 100), 0)} W. Your ceiling is ${num(safety.power_limit_cap_pct, 0)}% (${num(boardPower * (1 + safety.power_limit_cap_pct / 100), 0)} W).`);
  setText('#cpVoltageValue', voltage === 0 ? '0 mV (stock)' : `−${Math.abs(voltage)} mV (undervolt)`);
  const limitsBadge = $('#cpLimitsBadge');
  if (limitsBadge) {
    const within = offset <= info.maxOffset + 0.5 && power <= safety.power_limit_cap_pct + 0.01 && power >= Math.max(-15, data.gpu.ranges.power.min);
    limitsBadge.textContent = within ? 'WITHIN LIMITS' : 'OUT OF RANGE';
    limitsBadge.className = `badge ${within ? 'badge-teal' : 'badge-danger'}`;
  }
  setHTML('#cpFanPreview', fanPreviewHTML(fan, safety, 'custom'));
}

function renderProfileForm(data) {
  if (!ui.profileInit || !ui.profileDirty) {
    const stock = data.gpu.stock;
    const safety = data.safety;
    const info = clockStepInfo(data);
    const clock = $('#cpClock');
    if (clock) {
      const maxAllowed = String(Math.max(0, Math.floor(info.roundedCap)));
      if (clock.max !== maxAllowed || clock.step !== String(info.step)) {
        const old = Number(clock.value) || 0;
        clock.max = maxAllowed;
        clock.step = String(info.step);
        clock.value = String(clamp(old, 0, Number(maxAllowed)));
      }
      const power = $('#cpPower');
      if (power) {
        const minPower = String(Math.max(-15, Math.ceil(data.gpu.ranges.power.min)));
        const maxPower = String(Math.floor(Math.min(safety.power_limit_cap_pct, data.gpu.ranges.power.max)));
        if (power.min !== minPower || power.max !== maxPower) {
          const old = Number(power.value) || 0;
          power.min = minPower;
          power.max = maxPower;
          power.value = String(clamp(old, Number(minPower), Number(maxPower)));
        }
      }
      if (!ui.profileInit) {
        initializeProfileForm(data);
      }
    }
  }
  updateProfileFormPreview(data);
}

function renderProfiles(data) {
  const tunerActive = Boolean(data.tuner && data.tuner.active);
  const builtin = (data.profiles || []).filter((p) => p.kind === 'builtin');
  const builtinSig = JSON.stringify(builtin.map((p) => [p.id, p.active, p.resolved, tunerActive]));
  if (ui.signatures.builtin !== builtinSig) {
    ui.signatures.builtin = builtinSig;
    setHTML('#builtinProfiles', profileCardsHTML(builtin, tunerActive));
  }

  const saved = (data.profiles || [])
    .filter((p) => p.kind === 'auto' || p.kind === 'custom')
    .sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  const savedCount = $('#savedProfileCount');
  if (savedCount) savedCount.textContent = `${saved.length} saved`;
  const savedSig = JSON.stringify(saved.map((p) => [p.id, p.active, p.resolved, p.name, p.description, p.kind, tunerActive]));
  if (ui.signatures.saved !== savedSig) {
    ui.signatures.saved = savedSig;
    const container = $('#savedProfiles');
    if (container) {
      if (!saved.length) {
        container.innerHTML = '<div class="saved-empty">No saved profiles yet. Run auto-tune for a tuned profile, or create a custom one on the left.</div>';
      } else {
        container.innerHTML = saved.map((p) => {
          const ic = profileIcon(p.kind);
          const auto = p.kind === 'auto';
          const stats = p.stats || {};
          const statLine = auto && stats.fps_gain_pct != null
            ? `Auto-tuned result: ${stats.fps_gain_pct >= 0 ? '+' : ''}${num(stats.fps_gain_pct, 1)}% FPS, peak hotspot ${stats.peak_hotspot_c != null ? `${num(stats.peak_hotspot_c, 1)} °C` : '--'}.`
            : escapeHTML(p.description || '');
          return `<div class="saved-row ${p.active ? 'active' : ''}">
            <span class="profile-icon ${ic.cls}">${icon(auto ? 'tune' : ic.icon)}</span>
            <div class="saved-main">
              <h4>${escapeHTML(p.name)} <span class="badge ${auto ? 'badge-teal' : 'badge-muted'}">${auto ? 'AUTO-TUNED' : 'CUSTOM'}</span>${p.active ? '<span class="profile-status">Active</span>' : ''}</h4>
              <p>${statLine}</p>
              <div class="chips">${chipsForProfile(p)}</div>
            </div>
            <div class="saved-actions">
              <button class="btn ${p.active ? 'btn-ghost' : 'btn-primary'} btn-sm" type="button" data-action="apply-profile" data-id="${escapeHTML(p.id)}" ${p.active || tunerActive ? 'disabled' : ''}>${p.active ? 'Applied' : tunerActive ? 'Tuning…' : 'Apply'}</button>
              <button class="icon-btn danger" type="button" data-action="delete-profile" data-id="${escapeHTML(p.id)}" title="Delete profile" aria-label="Delete ${escapeHTML(p.name)}">${icon('trash')}</button>
            </div>
          </div>`;
        }).join('');
      }
    }
  }
  renderProfileForm(data);
}

// ---------------------------------------------------------------------------
// Safety view
// ---------------------------------------------------------------------------
const SAFETY_FIELDS = [
  ['edge_target_c', 'sfEdgeTarget'],
  ['edge_limit_c', 'sfEdgeLimit'],
  ['hotspot_target_c', 'sfHotTarget'],
  ['hotspot_limit_c', 'sfHotLimit'],
  ['power_limit_cap_pct', 'sfPowerCap'],
  ['max_clock_offset_pct', 'sfClockCap'],
  ['min_fan_pct', 'sfMinFan'],
  ['max_fan_pct', 'sfMaxFan'],
  ['fan_stop_c', 'sfFanStop'],
];

const SAFETY_LIMITS = {
  edge_target_c: [65, 82],
  edge_limit_c: [78, 90],
  hotspot_target_c: [75, 100],
  hotspot_limit_c: [85, 105],
  power_limit_cap_pct: [0, 20],
  max_clock_offset_pct: [3, 10],
  min_fan_pct: [20, 60],
  max_fan_pct: [50, 100],
  fan_stop_c: [35, 65],
};

function populateSafetyForm(safety) {
  SAFETY_FIELDS.forEach(([key, id]) => {
    const el = $(`#${id}`);
    if (el) el.value = String(safety[key]);
  });
  const guard = $('#sfGuard');
  if (guard) guard.checked = Boolean(safety.thermal_guard);
}

function readSafetyForm(saved) {
  const fallback = saved || DEFAULT_SAFETY;
  const output = {};
  SAFETY_FIELDS.forEach(([key, id]) => {
    const el = $(`#${id}`);
    const raw = el && el.value !== '' ? Number(el.value) : fallback[key];
    // An empty or unparsable field keeps the saved value instead of silently
    // becoming 0, which would skew the live preview.
    output[key] = Number.isFinite(raw) ? raw : fallback[key];
  });
  const guard = $('#sfGuard');
  output.thermal_guard = guard ? guard.checked : Boolean(fallback.thermal_guard);
  return output;
}

function validateSafetyClient(safety) {
  for (const [key, [lo, hi]] of Object.entries(SAFETY_LIMITS)) {
    const value = safety[key];
    if (!Number.isFinite(value) || value < lo || value > hi) {
      return `${key.replace(/_/g, ' ')} must be between ${lo} and ${hi}.`;
    }
  }
  if (safety.edge_target_c > safety.edge_limit_c - 3) return 'Edge target must be at least 3 °C below the edge hard limit.';
  if (safety.hotspot_target_c > safety.hotspot_limit_c - 5) return 'Hotspot target must be at least 5 °C below the hotspot hard limit.';
  if (safety.min_fan_pct > safety.max_fan_pct - 20) return 'Minimum fan speed must be at least 20% below the maximum fan speed.';
  if (safety.fan_stop_c > safety.edge_target_c - 10) return 'Fan stop temperature must be at least 10 °C below the edge target.';
  return null;
}

function updateSafetyPreview(safety, data) {
  const valid = !validateSafetyClient(safety);
  const edgeLimit = clamp(Number(safety.edge_limit_c) || 85, 60, 95);
  const edgeTarget = clamp(Number(safety.edge_target_c) || 78, 60, 95);
  const hotLimit = clamp(Number(safety.hotspot_limit_c) || 100, 60, 110);
  const hotTarget = clamp(Number(safety.hotspot_target_c) || 90, 60, 110);
  const powerPct = clamp(Number(safety.power_limit_cap_pct) || 0, 0, 20);
  const clockPct = clamp(Number(safety.max_clock_offset_pct) || 0, 0, 15);
  const minFan = clamp(Number(safety.min_fan_pct) || 0, 0, 100);
  const maxFan = clamp(Number(safety.max_fan_pct) || 100, 0, 100);
  const fanStop = clamp(Number(safety.fan_stop_c) || 50, 20, 80);
  const boardPower = data && data.card ? data.card.board_power_w : 180;
  const capW = Math.round(boardPower * (1 + powerPct / 100));
  setText('#sfPreviewPower', `${boardPower} W → ≤ ${capW} W`);
  const pbar = $('#sfPreviewPowerBar');
  if (pbar) pbar.style.width = `${clamp((powerPct / 20) * 100, 5, 100)}%`;
  setText('#sfPreviewPowerSub', `Factory ${boardPower} W · +${num(powerPct, 0)}% allowed in profiles and auto-tune.`);
  const stockClock = data && data.gpu ? data.gpu.stock.clock_mhz : 2635;
  const step = data && data.gpu ? clockStepInfo(data).step : 50;
  const ceilMhz = Math.floor((stockClock * (clockPct / 100)) / step + 1e-9) * step;
  setText('#sfPreviewClock', `Stock ${num(stockClock, 0)} MHz → up to +${num(clockPct, 0)}%`);
  setText('#sfPreviewClockSub', `Auto-tune searches in ${step} MHz steps; about +${ceilMhz} MHz maximum headroom.`);
  setText('#sfPreviewTemp', `Edge ${num(edgeLimit, 0)} °C · Hotspot ${num(hotLimit, 0)} °C`);
  setText('#sfPreviewTempSub', `Tuning target: Edge ${num(edgeTarget, 0)} °C · Hotspot ${num(hotTarget, 0)} °C. The guard trips at the hard limits.`);
  const preview = $('#sfFanPreview');
  if (preview) {
    preview.innerHTML = fanPreviewHTML('balanced', { edge_limit_c: edgeLimit, min_fan_pct: minFan, max_fan_pct: maxFan, fan_stop_c: fanStop }, 'safety');
  }
  const pill = $('#sfGuardPill');
  if (pill) {
    pill.textContent = valid ? (safety.thermal_guard ? 'ARMED' : 'GUARD OFF') : 'CHECK VALUES';
    pill.className = `badge ${valid ? (safety.thermal_guard ? 'badge-teal' : 'badge-warn') : 'badge-danger'}`;
  }
}

function renderSmoke(data) {
  const badge = $('#smokeBadge');
  const summary = $('#smokeSummary');
  const list = $('#smokeChecks');
  const button = $('#smokeRunBtn');
  const meta = $('#smokeMeta');
  const report = data.smoke || null;
  const running = Boolean(ui.smokeRunning);
  const tunerActive = Boolean(data.tuner && data.tuner.active);
  if (button) {
    button.disabled = running || ui.offline || tunerActive;
    button.innerHTML = running ? `${icon('shield')}Checking…` : `${icon('shield')}Run read-only smoke test`;
  }
  if (badge) {
    let cls = 'badge badge-muted';
    let label = 'NOT RUN';
    if (running) { cls = 'badge badge-ember'; label = 'RUNNING'; }
    else if (report) {
      const status = report.status;
      if (status === 'pass') { cls = 'badge badge-ok'; label = 'PASS'; }
      else if (status === 'warn') { cls = 'badge badge-warn'; label = report.mode === 'simulation' ? 'SIMULATED' : 'WARN'; }
      else { cls = 'badge badge-danger'; label = 'FAIL'; }
    }
    badge.className = cls;
    badge.textContent = label;
  }
  if (summary) {
    summary.className = 'smoke-summary';
    if (running) {
      summary.textContent = 'Running the read-only check. No tuning settings are being changed.';
    } else if (report) {
      summary.classList.add(report.status === 'pass' ? 'pass' : report.status === 'fail' ? 'fail' : 'warn');
      summary.textContent = report.summary || '';
    } else {
      summary.textContent = 'No smoke test has run yet. This test reads only; it changes no settings.';
    }
  }
  if (meta) {
    if (report && !running) {
      const when = report.ts ? clockTime(report.ts) : '';
      const pieces = [];
      if (when) pieces.push(`Last run ${when}`);
      if (report.gpu) pieces.push(report.gpu);
      if (report.adlx_version) pieces.push(`ADLX ${report.adlx_version}`);
      if (report.package_version) pieces.push(`package ${report.package_version}`);
      meta.innerHTML = `${escapeHTML(pieces.join(' · '))}<br>On Windows you can also run <code>py app.py --smoke-test</code> in a terminal.`;
    } else {
      meta.innerHTML = 'On Windows you can also run <code>py app.py --smoke-test</code> in a terminal.';
    }
  }
  if (!list) return;
  const checks = report && Array.isArray(report.checks) ? report.checks : [];
  const sig = running ? 'running' : JSON.stringify(checks);
  if (ui.signatures.smoke === sig) return;
  ui.signatures.smoke = sig;
  if (!checks.length) {
    list.innerHTML = '';
    return;
  }
  list.innerHTML = checks.map((check) => {
    const status = String(check.status || 'info');
    const stateLabel = { pass: 'PASS', warn: 'WARN', fail: 'FAIL', info: 'INFO' }[status] || 'INFO';
    return `<div class="smoke-check ${escapeHTML(status)}">
      <span class="smoke-dot"></span>
      <div>
        <strong>${escapeHTML(check.label || 'Check')}</strong>
        <span>${escapeHTML(check.detail || '')}</span>
        ${check.hint ? `<small>${escapeHTML(check.hint)}</small>` : ''}
      </div>
      <span class="smoke-state">${stateLabel}</span>
    </div>`;
  }).join('');
}

async function runSmokeTest() {
  if (ui.smokeRunning) return;
  ui.smokeRunning = true;
  if (state.data) renderSmoke(state.data);
  try {
    const report = await action('/api/smoke-test', {});
    if (state.data) state.data.smoke = report;
    const status = report && report.status;
    if (status === 'pass') {
      toast('Read-only smoke test passed. No settings were changed.', 'success', 5500);
    } else if (status === 'warn') {
      toast(report.mode === 'simulation'
        ? 'Simulated smoke test complete. Run it on Windows to check the real card.'
        : 'Smoke test finished with warnings. Read the checks below.', 'warn', 6500);
    } else {
      toast('Smoke test failed. Read the checks and hints below; no tuning was applied.', 'error', 7500);
    }
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 7000);
  } finally {
    ui.smokeRunning = false;
    if (state.data) renderSmoke(state.data);
  }
}

function renderSafetyEvents(data) {
  const container = $('#sfEvents');
  if (!container) return;
  const events = (data.events || []).slice().reverse().slice(0, 14);
  const sig = JSON.stringify(events.map((e) => [e.ts, e.level, e.message]));
  if (ui.signatures.events === sig) return;
  ui.signatures.events = sig;
  if (!events.length) {
    container.innerHTML = '<div class="event-empty">No events yet. Profile changes, launches, auto-tune runs, benchmarks, and guard actions appear here.</div>';
    return;
  }
  container.innerHTML = events.map((e) => `<div class="event-row ${escapeHTML(e.level || 'info')}">
    <i class="event-dot"></i><span>${escapeHTML(e.message)}</span><time>${escapeHTML(clockTime(e.ts))}</time>
  </div>`).join('');
}

function renderSafety(data) {
  const form = $('#safetyForm');
  if (!form) return;
  const safety = data.safety || DEFAULT_SAFETY;
  if (!ui.safetyInitialized || !ui.safetyDirty) {
    populateSafetyForm(safety);
    ui.safetyInitialized = true;
    ui.safetyDirty = false;
  }
  const previewSafety = readSafetyForm(safety);
  updateSafetyPreview(previewSafety, data);
  const previewBadge = $('#sfPreviewBadge');
  if (previewBadge) {
    previewBadge.textContent = ui.safetyDirty ? 'BEFORE SAVE' : 'SAVED LIMITS';
    previewBadge.className = `badge ${ui.safetyDirty ? 'badge-ember' : 'badge-muted'}`;
  }
  const tunerActive = Boolean(data.tuner && data.tuner.active);

  // Guard card should reflect real state, not unsaved preview values.
  const guardState = data.guard ? data.guard.state : 'ok';
  const stateBadge = $('#sfGuardStateBadge');
  let label = 'OK';
  let cls = 'badge badge-ok';
  if (!safety.thermal_guard) { label = 'OFF'; cls = 'badge badge-muted'; }
  else if (guardState === 'watch') { label = 'WATCH'; cls = 'badge badge-warn'; }
  else if (guardState === 'degraded') { label = 'OVERRIDE'; cls = 'badge badge-danger'; }
  else if (guardState === 'fallback') { label = 'FACTORY'; cls = 'badge badge-danger'; }
  else if (guardState === 'paused') { label = 'PAUSED'; cls = 'badge badge-ember'; }
  else if (guardState === 'disabled') { label = 'OFF'; cls = 'badge badge-muted'; }
  if (stateBadge) {
    stateBadge.textContent = label;
    stateBadge.className = cls;
  }
  const live = $('#sfGuardLive');
  const liveText = $('#sfGuardLiveText');
  if (live && liveText) {
    live.className = 'guard-live';
    if (!safety.thermal_guard) liveText.textContent = 'Thermal guard is disabled. Save a new setting or turn it back on.';
    else if (tunerActive) liveText.textContent = 'Paused while auto-tune runs its own per-sample hard-limit checks.';
    else if (guardState === 'degraded') { live.classList.add('danger'); liveText.textContent = 'Override active: emergency cooling applied. Waiting for cool-down.'; }
    else if (guardState === 'fallback') { live.classList.add('danger'); liveText.textContent = 'Factory settings are locked in until temperatures recover.'; }
    else if (guardState === 'watch') { live.classList.add('warn'); liveText.textContent = 'Running at your target. The guard will act at the hard limit.'; }
    else { live.classList.add('on'); liveText.textContent = 'Guard is armed and watching every half second.'; }
  }
  renderSafetyEvents(data);
}

// ---------------------------------------------------------------------------
// Shared actions
// ---------------------------------------------------------------------------
async function applyProfile(profileId) {
  if (!profileId) return;
  try {
    await action('/api/profiles/apply', { id: profileId });
    const profile = (state.data && state.data.profiles || []).find((p) => p.id === profileId);
    toast(`Applied profile: ${profile ? profile.name : profileId}.`, 'success', 3500);
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 6000);
  }
}

async function resetStock() {
  try {
    await action('/api/profiles/reset', {});
    toast('Factory settings restored.', 'success', 3500);
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 6000);
  }
}

async function deleteProfile(profileId) {
  if (!profileId) return;
  if (!window.confirm('Delete this profile? This cannot be undone.')) return;
  try {
    await action(`/api/profiles/${encodeURIComponent(profileId)}`, {}, 'DELETE');
    toast('Profile deleted.', 'info');
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 5500);
  }
}

async function launchGame(gameId) {
  if (!gameId) return;
  try {
    const game = (state.data && state.data.games || []).find((g) => g.id === gameId);
    toast(`Launching ${game ? game.name : 'game'} with its profile…`, 'info', 3500);
    await action(`/api/games/${encodeURIComponent(gameId)}/launch`, {});
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 6500);
  }
}

async function deleteGame(gameId) {
  if (!gameId) return;
  const game = (state.data && state.data.games || []).find((g) => g.id === gameId);
  if (!window.confirm(`Remove ${game ? game.name : 'this game'} from PulseTune?`)) return;
  try {
    await action(`/api/games/${encodeURIComponent(gameId)}`, {}, 'DELETE');
    toast('Game removed.', 'info');
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 5500);
  }
}

async function changeGameProfile(gameId, profileId) {
  try {
    await action(`/api/games/${encodeURIComponent(gameId)}`, { profile_id: profileId }, 'PATCH');
    toast('Game profile updated.', 'success', 2500);
    await pollOnce(true);
  } catch (error) {
    toast(error.message, 'error', 5500);
    await pollOnce(true);
  }
}

async function handleDocumentClick(event) {
  const goto = event.target.closest('[data-action^="goto"]');
  if (goto) {
    event.preventDefault();
    const view = goto.dataset.view || goto.dataset.action.replace('goto-', '');
    setView(view === 'bench' ? 'bench' : view);
    return;
  }
  const navBtn = event.target.closest('.nav-item');
  if (navBtn && navBtn.dataset.view) {
    event.preventDefault();
    setView(navBtn.dataset.view);
    return;
  }
  const actionEl = event.target.closest('[data-action]');
  if (actionEl) {
    const name = actionEl.dataset.action;
    if (name === 'open-add-game') { event.preventDefault(); openGameModal(); return; }
    if (name === 'edit-game') { event.preventDefault(); openGameEditModal(actionEl.dataset.id); return; }
    if (name === 'close-modal') {
      if (event.target === actionEl || actionEl.tagName === 'BUTTON') closeModal();
      return;
    }
    if (name === 'scan-steam') { event.preventDefault(); scanSteam(); return; }
    if (name === 'apply-profile') { event.preventDefault(); applyProfile(actionEl.dataset.id); return; }
    if (name === 'apply-best') { event.preventDefault(); applyProfile(actionEl.dataset.id); return; }
    if (name === 'delete-profile') { event.preventDefault(); deleteProfile(actionEl.dataset.id); return; }
    if (name === 'reset-stock') { event.preventDefault(); resetStock(); return; }
    if (name === 'tune-again') { event.preventDefault(); setView('tune'); startAutoTune(); return; }
    if (name === 'launch-game') { event.preventDefault(); launchGame(actionEl.dataset.id); return; }
    if (name === 'delete-game') { event.preventDefault(); deleteGame(actionEl.dataset.id); return; }
  }

  // Static controls are handled by ID so buttons can update their labels safely.
  const id = event.target.closest('button, input') ? event.target.closest('button, input').id : '';
  if (id === 'tuneStartBtn') { startAutoTune(); return; }
  if (id === 'tuneCancelBtn') { cancelAutoTune(); return; }
  if (id === 'smokeRunBtn') { runSmokeTest(); return; }
  if (id === 'benchStartBtn') { startBenchmark(); return; }
  if (id === 'benchStopBtn') { stopBenchmark(); return; }
  if (id === 'addGameBtn') { openGameModal(); return; }
  if (id === 'scanSteamBtn') { scanSteam(); return; }
  if (id === 'cpResetBtn') { ui.profileDirty = false; initializeProfileForm(state.data); return; }
  if (id === 'safetyResetBtn') {
    populateSafetyForm(DEFAULT_SAFETY);
    ui.safetyDirty = true;
    updateSafetyPreview(readSafetyForm(DEFAULT_SAFETY), state.data);
    toast('Defaults loaded into the form. Press Save safety limits to apply them.', 'info', 4500);
    return;
  }
}

function handleDocumentChange(event) {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  if (target.matches('[data-game-profile]')) {
    changeGameProfile(target.dataset.gameProfile, target.value);
    return;
  }
  if (target.closest('#safetyForm')) {
    ui.safetyDirty = true;
    updateSafetyPreview(readSafetyForm(), state.data);
    return;
  }
  if (target.closest('#customProfileForm')) {
    ui.profileDirty = true;
    if (state.data) updateProfileFormPreview(state.data);
  }
}

function handleDocumentInput(event) {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  if (target.closest('#safetyForm')) {
    ui.safetyDirty = true;
    updateSafetyPreview(readSafetyForm(), state.data);
    return;
  }
  if (target.closest('#customProfileForm')) {
    if (target.id === 'cpName') {
      ui.profileDirty = true;
      return;
    }
    ui.profileDirty = true;
    if (state.data) updateProfileFormPreview(state.data);
  }
}

// ---------------------------------------------------------------------------
// Event wiring and startup
// ---------------------------------------------------------------------------
function wireEvents() {
  document.addEventListener('click', handleDocumentClick);
  document.addEventListener('change', handleDocumentChange);
  document.addEventListener('input', handleDocumentInput);
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const root = $('#modal-root');
    if (root && root.innerHTML.trim()) closeModal();
  });

  const stepOptions = $('#tuneStepOptions');
  if (stepOptions) {
    stepOptions.addEventListener('click', (event) => {
      const btn = event.target.closest('button[data-step]');
      if (!btn || btn.disabled) return;
      ui.stepSeconds = Number(btn.dataset.step);
      updateTuneEstimate();
      renderTune(state.data || {});
    });
  }
  const benchResolutions = $('#benchResolutions');
  if (benchResolutions) {
    benchResolutions.addEventListener('click', (event) => {
      const btn = event.target.closest('button[data-res]');
      if (!btn || btn.disabled) return;
      const [width, height] = btn.dataset.res.split('x').map(Number);
      ui.benchRes = { label: btn.textContent.trim(), width, height };
      renderBench(state.data || {});
    });
  }
  const benchDurations = $('#benchDurations');
  if (benchDurations) {
    benchDurations.addEventListener('click', (event) => {
      const btn = event.target.closest('button[data-duration]');
      if (!btn || btn.disabled) return;
      ui.benchDuration = Number(btn.dataset.duration);
      renderBench(state.data || {});
    });
  }
  const chartTabs = $('#dashChartTabs');
  if (chartTabs) {
    chartTabs.addEventListener('click', (event) => {
      const btn = event.target.closest('button[data-chart]');
      if (!btn) return;
      ui.chartMode = btn.dataset.chart;
      $$('#dashChartTabs button').forEach((b) => b.classList.toggle('active', b === btn));
      if (state.data) {
        updateChartLegend(state.data);
        drawDashboardChart(state.data);
      }
    });
  }
  const tuneLoad = $('#tuneBuiltinLoad');
  if (tuneLoad) {
    tuneLoad.addEventListener('change', () => { if (state.data) renderTune(state.data); });
  }

  const profileForm = $('#customProfileForm');
  if (profileForm) {
    profileForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!state.data) return;
      const body = {
        name: $('#cpName').value.trim(),
        clock_offset_mhz: Number($('#cpClock').value),
        power_limit_pct: Number($('#cpPower').value),
        voltage_offset_mv: Number($('#cpVoltage').value),
        fan_preset: $('#cpFan').value,
      };
      try {
        const saved = await action('/api/profiles', body);
        ui.profileDirty = false;
        toast(`Saved profile: ${saved.name}. Apply it when you are ready.`, 'success', 4500);
        await pollOnce(true);
        initializeProfileForm(state.data);
      } catch (error) {
        toast(error.message, 'error', 6000);
      }
    });
  }

  const safetyForm = $('#safetyForm');
  if (safetyForm) {
    safetyForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      const safety = readSafetyForm((state.data && state.data.safety) || DEFAULT_SAFETY);
      const problem = validateSafetyClient(safety);
      if (problem) {
        toast(problem, 'error', 6000);
        return;
      }
      try {
        await action('/api/safety', safety);
        ui.safetyDirty = false;
        toast('Safety limits saved. The active profile was clamped to the new envelope.', 'success', 5000);
        await pollOnce(true);
      } catch (error) {
        toast(error.message, 'error', 6500);
      }
    });
  }

  window.addEventListener('resize', () => {
    if (state.data && ui.view === 'dashboard') drawDashboardChart(state.data);
  });
  window.addEventListener('hashchange', () => {
    const view = location.hash.replace('#', '');
    if (VIEW_META[view] && view !== ui.view) setView(view, false);
  });
  window.addEventListener('beforeunload', () => {
    try { ui.benchEngine.stop(true); } catch (error) { /* ignore */ }
    try { ui.tuneEngine.stop(true); } catch (error) { /* ignore */ }
  });
}

function start() {
  wireEvents();
  const initialView = location.hash.replace('#', '');
  setView(VIEW_META[initialView] ? initialView : 'dashboard', false);
  updateTuneEstimate();
  pollLoop();
}

start();
