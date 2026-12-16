// Vacuum Scheduler card / sidebar panel
// Cleaning passes per profile, each a set of rooms and zones. A pass runs once
// the house has been empty for a while (see away_delay_minutes in Configure).
// Colors come from the Home Assistant theme, so it follows light and dark mode.

const PROFILES = {
  normal: { label: "Normal", icon: "mdi:home-outline" },
  semester: { label: "Semester", icon: "mdi:beach" },
};

const VIEWS = {
  rooms: { label: "Rum", icon: "mdi:floor-plan" },
  zones: { label: "Zoner", icon: "mdi:vector-square" },
  settings: { label: "Inställningar", icon: "mdi:cog-outline" },
};

const DEFAULT_SETTINGS = { start_now_above: 80, charge_below: 25, charge_until: 35 };
const SETTING_STEPS = {
  start_now_above: [70, 80, 90, 0],
  charge_below: [15, 20, 25, 0],
  charge_until: [35, 50, 80, 100],
};

const DEFAULT_RESTART_AFTER = 3;
const RESTART_AFTER = { 3: "3 dagar", 7: "7 dagar", 0: "Aldrig" };

const MODES = {
  vacuum: { label: "Dammsug", icon: "mdi:vacuum-outline" },
  mop: { label: "Mopp", icon: "mdi:water-outline" },
  vacuum_mop: { label: "Bägge", icon: "mdi:broom" },
};

// The robot's own settings a pass can choose; unset leaves them as they are.
const CLEAN_SETTINGS = {
  suction: { label: "Sugkraft", for: ["vacuum", "vacuum_mop"] },
  water: { label: "Moppintensitet", for: ["mop", "vacuum_mop"] },
  mop_route: { label: "Moppläge", for: ["mop", "vacuum_mop"] },
};
const OPTION_LABELS = {
  quiet: "Tyst", balanced: "Balanserad", turbo: "Turbo", max: "Max", max_plus: "Max+", gentle: "Skonsam",
  mild: "Låg", low: "Låg", standard: "Standard", moderate: "Medel", medium: "Medel", intense: "Hög", high: "Hög",
  deep: "Noggrann", deep_plus: "Extra noggrann", fast: "Snabb",
};
const optionLabel = (o) => OPTION_LABELS[o] || o.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

// Rooms and zones cleaned before the rest of the pass.
const FIRST_KINDS = {
  first_each_time: {
    icon: "mdi:repeat",
    tag: "först varje gång",
    label: "Städa först varje gång alla gått hemifrån",
    cls: "each",
  },
  first: {
    icon: "mdi:weather-sunset-up",
    tag: "först på dagen",
    label: "Städa först en gång om dagen",
    cls: "daily",
  },
};

const VACUUM_STATES = {
  cleaning: "Städar",
  docked: "I dockan",
  returning: "På väg till dockan",
  paused: "Pausad",
  idle: "Väntar",
  error: "Fel",
  unavailable: "Ej tillgänglig",
};

const DEFAULT_CONFIG = {
  rooms_entity: "sensor.vacuum_scheduler_rooms",
  normal_entity: "sensor.vacuum_scheduler_normal_schedule",
  semester_entity: "sensor.vacuum_scheduler_semester_schedule",
  status_entity: "sensor.vacuum_scheduler_status",
};

const MIN_ZONE_MM = 300;
const MIN_CYCLES = 1;
const MAX_CYCLES = 3;

const uid = () => Math.random().toString(36).slice(2, 10);

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );

// Robot coordinates <-> pixels in the map image, from the map's three calibration points.
const projection = (map) => {
  const [o, a, b] = map.calibration;
  const dx = a.vacuum.x - o.vacuum.x;
  const dy = b.vacuum.y - o.vacuum.y;
  const m = [(a.map.x - o.map.x) / dx, (b.map.x - o.map.x) / dy, (a.map.y - o.map.y) / dx, (b.map.y - o.map.y) / dy];
  const det = m[0] * m[3] - m[1] * m[2];
  return {
    toPixel: (x, y) => {
      const [u, v] = [x - o.vacuum.x, y - o.vacuum.y];
      return [o.map.x + m[0] * u + m[1] * v, o.map.y + m[2] * u + m[3] * v];
    },
    toRobot: (px, py) => {
      const [u, v] = [px - o.map.x, py - o.map.y];
      return [o.vacuum.x + (m[3] * u - m[1] * v) / det, o.vacuum.y + (m[0] * v - m[2] * u) / det];
    },
  };
};

// Two opposite corners in robot coordinates -> [left, top, right, bottom] in pixels.
const toPixelBox = (map, [x1, y1, x2, y2]) => {
  const { toPixel } = projection(map);
  const [a, b] = [toPixel(x1, y1), toPixel(x2, y2)];
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
};

const sizeText = ([x1, y1, x2, y2]) =>
  `${[x2 - x1, y2 - y1]
    .map((mm) => (Math.abs(mm) / 1000).toLocaleString("sv-SE", { maximumFractionDigits: 1 }))
    .join(" × ")} m`;

// Milliseconds -> "4:07", or "1 h 05 min" when it's an hour or more.
const duration = (ms) => {
  const seconds = Math.ceil(ms / 1000);
  if (seconds <= 0) return "strax";
  const [h, m, sec] = [Math.floor(seconds / 3600), Math.floor((seconds % 3600) / 60), seconds % 60];
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m}:${String(sec).padStart(2, "0")}`;
};

const clock = (iso) => new Date(iso).toLocaleTimeString("sv-SE", { hour: "2-digit", minute: "2-digit" });

const batteryIcon = (level, charging) => {
  if (level == null) return "mdi:battery-unknown";
  const step = Math.round(level / 10) * 10;
  if (charging) return step >= 100 ? "mdi:battery-charging-100" : `mdi:battery-charging-${Math.max(10, step)}`;
  if (step >= 100) return "mdi:battery";
  return step <= 0 ? "mdi:battery-outline" : `mdi:battery-${step}`;
};

const daysSince = (day) => Math.round((new Date(new Date().toDateString()) - new Date(`${day}T00:00`)) / 864e5);

const STYLE = `
  :host { display: block; color: var(--primary-text-color); font-family: var(--ha-font-family-body, Roboto, sans-serif);
    --accent: var(--primary-color); --line: var(--divider-color); --muted: var(--secondary-text-color);
    --surface: var(--ha-card-background, var(--card-background-color));
    --tint: rgba(var(--rgb-primary-color, 3, 169, 244), .12); --well: var(--secondary-background-color, #8881); }
  :host([panel]) { min-height: 100vh; background: var(--primary-background-color); }
  * { box-sizing: border-box; }
  button, input { font: inherit; color: inherit; }
  button { cursor: pointer; background: none; border: none; }
  button:disabled { opacity: .4; cursor: default; }
  button:focus-visible, input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  ha-icon { --mdc-icon-size: 20px; flex-shrink: 0; }
  .topbar { display: flex; align-items: center; gap: 8px; height: 56px; padding: 0 12px;
    background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff); font-size: 20px; }
  .icon-btn { display: inline-flex; align-items: center; justify-content: center; width: 44px; height: 44px; border-radius: 50%; flex-shrink: 0; }
  .content { display: flex; flex-direction: column; gap: 16px; max-width: 680px; margin: 0 auto; }
  :host([panel]) .content { padding: 16px 16px 48px; }
  .box { background: var(--surface); border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px); overflow: hidden; }
  .line { display: flex; align-items: center; gap: 14px; padding: 14px 16px; width: 100%; text-align: left; }
  .line + .line { border-top: 1px solid var(--line); }
  .grow { flex: 1; min-width: 0; }
  .title { font-size: 16px; font-weight: 500; line-height: 1.35; overflow-wrap: anywhere; }
  .sub { font-size: 14px; color: var(--muted); line-height: 1.4; margin-top: 2px; }
  .line > ha-icon { color: var(--muted); --mdc-icon-size: 24px; }
  .line.on > ha-icon { color: var(--accent); }
  .hero { padding: 16px; display: flex; flex-direction: column; gap: 16px; }
  .hero-top { display: flex; align-items: center; gap: 14px; }
  .avatar { display: grid; place-items: center; width: 48px; height: 48px; border-radius: 50%; background: var(--tint); color: var(--accent); flex-shrink: 0; }
  .avatar ha-icon { --mdc-icon-size: 28px; }
  .hero.active .avatar ha-icon { animation: bob 1.6s ease-in-out infinite; }
  @keyframes bob { 50% { transform: translateY(-3px) rotate(-4deg); } }
  .name { font-size: 18px; font-weight: 500; line-height: 1.3; overflow-wrap: anywhere; }
  .battery { display: inline-flex; align-items: center; gap: 4px; padding: 6px 12px 6px 8px; border-radius: 16px; background: var(--well); font-size: 14px; font-weight: 500; font-variant-numeric: tabular-nums; flex-shrink: 0; }
  .battery ha-icon { color: var(--success-color, #43a047); }
  .battery.low, .battery.low ha-icon { color: var(--error-color); }
  .activity { display: flex; gap: 14px; padding: 14px; border-radius: 12px; background: var(--well); }
  .activity > ha-icon { color: var(--accent); --mdc-icon-size: 24px; margin-top: 2px; }
  .headline { font-size: 20px; font-weight: 500; line-height: 1.3; font-variant-numeric: tabular-nums; }
  .bar { height: 6px; margin-top: 12px; border-radius: 3px; background: var(--line); overflow: hidden; }
  .bar > span { display: block; height: 100%; border-radius: 3px; background: var(--accent); transition: width 1s linear; }
  .livemap { display: block; width: 100%; max-height: 320px; object-fit: contain; border-radius: 12px; background: var(--well); }
  .tabs { display: flex; gap: 4px; padding: 4px; border-radius: 14px; background: var(--well); }
  .tab { flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px; min-height: 44px; padding: 0 6px; border-radius: 10px; font-size: 15px; color: var(--muted); transition: background .15s, color .15s; }
  .tab:hover { color: var(--primary-text-color); }
  .tab.active { color: var(--primary-text-color); font-weight: 500; background: var(--surface); box-shadow: 0 1px 3px #0000002e; }
  .tab.active ha-icon { color: var(--accent); }
  .switch { position: relative; width: 44px; height: 24px; border-radius: 12px; background: var(--muted); flex-shrink: 0; transition: background .15s; }
  .switch::after { content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #fff; transition: transform .15s; }
  .line[aria-checked="true"] .switch { background: var(--accent); }
  .line[aria-checked="true"] .switch::after { transform: translateX(20px); }
  .hint { font-size: 14px; line-height: 1.5; color: var(--muted); margin: 0 0 12px; }
  .more { display: flex; align-items: center; justify-content: space-between; width: 100%; min-height: 44px; margin-top: 12px; padding: 0; font-size: 14px; font-weight: 500; text-align: left; }
  .badge { padding: 2px 8px; border-radius: 10px; background: var(--tint); font-size: 12px; font-weight: 500; color: var(--accent); }
  .pass { background: var(--surface); border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px); transition: border-color .15s; }
  .pass + .pass { margin-top: 10px; }
  .pass.open { border-color: var(--accent); }
  .headrow { display: flex; align-items: stretch; }
  .pass .head { display: flex; align-items: center; gap: 14px; flex: 1; min-width: 0; padding: 14px 16px; text-align: left; }
  .drag + .head { padding-left: 4px; }
  .drag { display: flex; align-items: center; justify-content: center; width: 40px; flex-shrink: 0; color: var(--muted); cursor: grab; touch-action: none; border-radius: var(--ha-card-border-radius, 12px) 0 0 var(--ha-card-border-radius, 12px); }
  .drag:hover { color: var(--primary-text-color); }
  .pass { position: relative; transition: border-color .15s, transform .15s; }
  .pass.dragging { z-index: 2; transition: none; box-shadow: 0 8px 24px #0000004d; border-color: var(--accent); cursor: grabbing; }
  .head ha-icon { color: var(--muted); }
  .head .dot { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 50%; background: var(--well); flex-shrink: 0; }
  .pass.open .head .dot, .pass.running .head .dot { background: var(--tint); }
  .pass.open .head .dot ha-icon, .pass.running .head .dot ha-icon { color: var(--accent); }
  .live { display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 50%; background: var(--accent); vertical-align: 1px; animation: pulse 1.4s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .3; } }
  .editor { padding: 4px 16px 16px; }
  .label { font-size: 14px; color: var(--muted); margin: 16px 0 8px; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { display: inline-flex; align-items: center; gap: 6px; min-height: 40px; padding: 0 14px; border-radius: 20px; border: 1px solid var(--line); font-size: 14px; }
  .chip ha-icon { --mdc-icon-size: 18px; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .tag { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px 3px 6px; border-radius: 12px; font-size: 13px; line-height: 1.35; background: var(--kind-tint); }
  .tag ha-icon { --mdc-icon-size: 16px; color: var(--kind); }
  .tag b { font-weight: 500; }
  .each { --kind: var(--accent); --kind-tint: var(--tint); }
  .daily { --kind: var(--warning-color, #ffa600); --kind-tint: color-mix(in srgb, var(--warning-color, #ffa600) 16%, transparent); }
  .mark { display: inline-grid; place-items: center; width: 20px; height: 20px; border-radius: 50%; background: var(--kind); color: #fff; flex-shrink: 0; }
  .mark ha-icon { --mdc-icon-size: 13px; color: #fff; }
  .chip .mark { margin: 0 -6px 0 2px; box-shadow: 0 0 0 2px var(--accent); }
  .first-label { display: flex; align-items: center; gap: 8px; }
  .selected { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
  .chip.first.selected { background: var(--kind); border-color: var(--kind); }
  .chip.first.daily.selected { color: #000000de; }
  .chip.first.daily.selected ha-icon { color: inherit; }
  .modes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .modes .chip, .steps .chip { justify-content: center; border-radius: 10px; padding: 0 8px; }
  .steps { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .steps.four { grid-template-columns: repeat(4, 1fr); }
  .settings { padding: 0 16px 16px; }
  .actions { display: flex; justify-content: space-between; gap: 8px; margin-top: 20px; }
  .btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 44px; padding: 0 16px; border-radius: 10px; font-size: 14px; font-weight: 500; color: var(--accent); }
  .btn.fill { background: var(--accent); color: var(--text-primary-color, #fff); }
  .btn.danger { color: var(--error-color); }
  .btn.wide { width: 100%; border: 1px dashed var(--line); margin-top: 10px; }
  .empty { padding: 20px 16px; color: var(--muted); font-size: 14px; line-height: 1.5; }
  .form { padding: 16px; border-top: 1px solid var(--line); }
  .form:first-child { border-top: none; }
  .form p { font-size: 14px; line-height: 1.5; color: var(--muted); margin: 0 0 14px; }
  .field { width: 100%; min-height: 44px; padding: 0 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--primary-background-color); font-size: 16px; }
  .map { display: block; width: 100%; max-height: 70vh; border-radius: 10px; touch-action: none; cursor: crosshair; user-select: none; -webkit-user-select: none; margin: 12px 0 8px; }
  .map image { image-rendering: pixelated; }
  .map text { fill: #fff; stroke: #0009; paint-order: stroke; text-anchor: middle; dominant-baseline: middle; font-weight: 500; pointer-events: none; }
  .map .other { fill: #fff3; stroke: #fff; stroke-dasharray: 10 8; pointer-events: none; }
  .map .draft { fill: #ffd60059; stroke: #ffd600; cursor: move; }
  .map .handle { fill: #ffd600; stroke: #000; pointer-events: none; }
  .map .grip { fill: transparent; cursor: pointer; }
  .size { font-size: 14px; color: var(--muted); min-height: 20px; }
  .corner { display: grid; grid-template-columns: 1fr 1fr auto; gap: 8px; align-items: center; }
  .error { color: var(--error-color); font-size: 14px; margin-top: 12px; }
  @media (max-width: 560px) { .tab { position: relative; flex-direction: column; gap: 4px; padding: 8px 0; font-size: 14px; }
    .tab .badge { position: absolute; top: 6px; left: calc(50% + 12px); width: 8px; height: 8px; padding: 0; border-radius: 50%; background: var(--accent); font-size: 0; }
    .headline { font-size: 18px; } }
  @media (max-width: 420px) { .corner { grid-template-columns: 1fr 1fr; } .corner .btn { grid-column: 1 / -1; } }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; } }
`;

class VacuumSchedulerCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // Sidebar panel mode never calls setConfig(), only card mode does.
    this._config = { ...DEFAULT_CONFIG };
    this._profile = null;
    this._view = null; // "rooms" or "zones", otherwise the profile's passes
    this._advanced = false;
    this._paused = {};
    this._editingId = null;
    this._draft = null; // zone being created or edited
    this._error = "";
    this._blocks = { normal: [], semester: [] };
    this._rooms = [];
    this._zones = [];
    this._saving = 0;
    this._maps = null; // null until loaded, [] if the vacuum has none we can read
    this._drag = null;
    this.shadowRoot.addEventListener("click", (e) => this._onClick(e));
    this.shadowRoot.addEventListener("pointerdown", (e) => this._dragStart(e));
    this.shadowRoot.addEventListener("pointermove", (e) => this._dragMove(e));
    this.shadowRoot.addEventListener("pointerup", () => this._dragEnd());
    this.shadowRoot.addEventListener("pointercancel", () => this._dragEnd(true));
    this.shadowRoot.addEventListener("keydown", (e) => this._onKey(e));
    this.shadowRoot.addEventListener("input", (e) => this._onInput(e));
  }

  setConfig(config) {
    this._config = { ...DEFAULT_CONFIG, ...config };
  }

  set panel(_panel) {
    this.toggleAttribute("panel", true);
  }

  set narrow(narrow) {
    if (this._narrow === narrow) return;
    this._narrow = narrow;
    this._render();
  }

  set route(_route) {}

  set hass(hass) {
    this._hass = hass;
    // Every state change in the house lands here; only redraw for our own. The
    // robot's battery, status and map change often: they only redraw the status box.
    const own = Object.values(this._config).map((id) => hass.states[id]);
    const status = this._status();
    const live = [status.vacuum_entity, status.battery_entity, status.robot_status_entity, status.map_entity].map(
      (id) => id && hass.states[id]
    );
    const changed = (now, before) => !before || now.some((s, i) => s !== before[i]);
    const ownChanged = changed(own, this._own);
    const liveChanged = changed(live, this._live);
    this._own = own;
    this._live = live;
    if (ownChanged) {
      this._sync();
      this._render();
    } else if (liveChanged) this._renderStatusSlot();
  }

  connectedCallback() {
    this._tick();
  }

  disconnectedCallback() {
    clearInterval(this._ticker);
    this._ticker = null;
  }

  // The countdown moves every second without redrawing anything else.
  _tick() {
    const counting = this.isConnected && this._hass && this._countdown();
    if (counting && !this._ticker) this._ticker = setInterval(() => this._tick(), 1000);
    if (!counting) {
      clearInterval(this._ticker);
      this._ticker = null;
      return;
    }
    const { left, share } = this._countdown();
    this.shadowRoot.querySelectorAll("[data-countdown]").forEach((el) => (el.textContent = duration(left)));
    this.shadowRoot.querySelectorAll("[data-countdown-bar]").forEach((el) => (el.style.width = `${share * 100}%`));
  }

  _countdown() {
    const status = this._status();
    const state = this._hass.states[this._config.status_entity]?.state;
    if (state !== "countdown" || !status.next_run) return null;
    const end = new Date(status.next_run).getTime();
    const start = status.countdown_from ? new Date(status.countdown_from).getTime() : end;
    const now = Date.now();
    const left = Math.max(0, end - now);
    return { left, end, share: end > start ? Math.min(1, (now - start) / (end - start)) : 1 };
  }

  getCardSize() {
    return 6;
  }

  _attrs(key) {
    return this._hass?.states[this._config[key]]?.attributes || {};
  }

  _status() {
    return this._attrs("status_entity");
  }

  _sync() {
    // While a save is on its way the entities still hold the old values.
    this._missedUpdate = this._saving > 0;
    if (this._missedUpdate) return;
    this._rooms = this._attrs("rooms_entity").rooms || [];
    this._zones = this._attrs("rooms_entity").zones || [];
    this._paused = this._attrs("rooms_entity").paused || {};
    this._settings = { ...DEFAULT_SETTINGS, ...(this._attrs("rooms_entity").settings || {}) };
    this._blocks = {
      normal: this._attrs("normal_entity").blocks || [],
      semester: this._attrs("semester_entity").blocks || [],
    };
    this._profile = this._profile || this._status().active_profile || null;
  }

  async _call(domain, service, data) {
    this._error = "";
    this._saving++;
    this._render();
    let ok = true;
    try {
      await this._hass.callService(domain, service, data);
    } catch (err) {
      ok = false;
      this._error = err?.message || "Något gick fel. Försök igen.";
    }
    this._saving--;
    if (!ok || this._missedUpdate) this._sync();
    this._render();
    return ok;
  }

  _tab() {
    return this._profile || "normal";
  }

  _saveBlocks(blocks) {
    this._blocks = { ...this._blocks, [this._tab()]: blocks };
    return this._call("vacuum_scheduler", "set_blocks", { profile: this._tab(), blocks });
  }

  _updateBlock(change) {
    this._saveBlocks(
      this._blocks[this._tab()].map((b) => (b.id === this._editingId ? { ...b, ...change(b) } : b))
    );
  }

  _toggle(key, id) {
    this._updateBlock((b) => {
      const list = b[key] || [];
      return { [key]: list.includes(id) ? list.filter((x) => x !== id) : [...list, id] };
    });
  }

  _blockName(block) {
    return [
      ...(block.rooms || []).map((id) => this._rooms.find((r) => r.segment_id === id)?.name),
      ...(block.zones || []).map((id) => this._zones.find((z) => z.id === id)?.name),
    ]
      .filter(Boolean)
      .join(", ");
  }

  _onInput(e) {
    // Kept in the draft without redrawing, so the field doesn't lose focus.
    const { field, coord } = e.target.dataset;
    if (field) this._draft[field] = e.target.value;
    if (coord) this._draft.coords[Number(coord)] = e.target.value;
  }

  async _onClick(e) {
    const el = e.target.closest("[data-action]");
    if (!el || el.disabled) return;
    const { action, id } = el.dataset;
    const blocks = this._blocks[this._tab()];

    switch (action) {
      case "menu":
        this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
        return;
      case "tab":
        this._view = VIEWS[id] ? id : null;
        if (!this._view) this._profile = id;
        this._editingId = null;
        this._error = "";
        break;
      case "advanced":
        this._advanced = !this._advanced;
        break;
      case "setting": {
        const [key, value] = id.split(":");
        const change = { [key]: Number(value) };
        // Charging up to the level it waits at would never get anywhere.
        if (key === "charge_below" && Number(value) && this._settings.charge_until <= Number(value)) {
          change.charge_until = SETTING_STEPS.charge_until.find((n) => n > Number(value));
        }
        this._settings = { ...this._settings, ...change };
        await this._call("vacuum_scheduler", "set_settings", change);
        return;
      }
      case "pause": {
        const paused = !(id in this._paused);
        await this._call("vacuum_scheduler", "set_room_paused", { room: id, paused });
        return;
      }
      case "open":
        this._editingId = this._editingId === id ? null : id;
        break;
      case "add": {
        const block = { id: uid(), rooms: [], zones: [], cycles: 1, mode: "vacuum" };
        this._editingId = block.id;
        this._saveBlocks([...blocks, block]);
        return;
      }
      case "delete":
        if (!confirm("Ta bort passet?")) return;
        this._editingId = null;
        this._saveBlocks(blocks.filter((b) => b.id !== id));
        return;
      case "run":
        if (!confirm("Starta dammsugaren nu? Den startar även om någon är hemma eller schemat är pausat.")) return;
        await this._call("vacuum_scheduler", "run_block_now", { profile: this._tab(), block_id: id });
        return;
      case "room":
        this._toggle("rooms", id);
        return;
      case "zone":
        this._toggle("zones", id);
        return;
      case "first":
      case "first_each_time": {
        // A room is first either once a day or every time, not both.
        const other = action === "first" ? "first_each_time" : "first";
        this._updateBlock((b) => {
          const list = b[action] || [];
          const on = !list.includes(id);
          return {
            [action]: on ? [...list, id] : list.filter((x) => x !== id),
            [other]: (b[other] || []).filter((x) => !on || x !== id),
          };
        });
        return;
      }
      case "restart":
        this._updateBlock(() => ({ restart_after: Number(id) }));
        return;
      case "cycles":
        this._updateBlock(() => ({ cycles: Number(id) }));
        return;
      case "mode":
        this._updateBlock(() => ({ mode: id }));
        return;
      case "setting-pick": {
        const [key, value] = id.split(":");
        this._updateBlock(() => ({ [key]: value || null }));
        return;
      }
      case "zone-new":
        this._draft = { id: uid(), name: "", coords: ["", "", "", ""] };
        this._error = "";
        this._loadMaps();
        break;
      case "zone-edit": {
        const zone = this._zones.find((z) => z.id === id);
        this._draft = { ...zone, coords: [...zone.coords], existing: true };
        this._error = "";
        this._loadMaps();
        break;
      }
      case "zone-cancel":
        this._draft = null;
        this._error = "";
        break;
      case "zone-map":
        if (this._draft.map === Number(id)) return;
        Object.assign(this._draft, { map: Number(id), coords: ["", "", "", ""] });
        break;
      case "zone-position":
        await this._fetchCorner(Number(id));
        return;
      case "zone-save":
        await this._saveZone();
        return;
      case "zone-delete":
        if (!confirm("Ta bort zonen? Den försvinner även ur passen.")) return;
        if (await this._call("vacuum_scheduler", "set_zones", { zones: this._zones.filter((z) => z.id !== id) }))
          this._draft = null;
        break;
    }
    this._render();
  }

  async _loadMaps() {
    this._maps = null;
    let maps = [];
    try {
      maps = (await this._hass.callWS({ type: "vacuum_scheduler/maps" })).maps;
    } catch (err) {
      // Not fatal: the form falls back to entering corners.
    }
    this._maps = maps;
    if (this._draft && this._draft.map == null && maps.length)
      this._draft.map = (maps.find((m) => m.current) || maps[0]).flag;
    this._render();
  }

  _draftMap() {
    return this._maps?.find((m) => m.flag === this._draft?.map);
  }

  _draftBox() {
    const hasBox = this._draft.coords.every((c) => c !== "");
    return hasBox ? toPixelBox(this._draftMap(), this._draft.coords.map(Number)) : null;
  }

  _pointer(e) {
    const svg = this.shadowRoot.querySelector(".map");
    const { x, y } = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const map = this._draftMap();
    return [Math.min(map.width, Math.max(0, x)), Math.min(map.height, Math.max(0, y))];
  }

  // Passes are put in order by dragging their handle; the list is the order they run in.
  _passDragStart(e, handle) {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    const items = [...this.shadowRoot.querySelectorAll(".pass")];
    const item = handle.closest(".pass");
    const rects = items.map((el) => el.getBoundingClientRect());
    this._drag = { pass: true, items, item, rects, from: items.indexOf(item), to: items.indexOf(item), startY: e.clientY };
    item.classList.add("dragging");
  }

  _passDragMove(e) {
    const { items, item, rects, from, startY } = this._drag;
    const dy = e.clientY - startY;
    item.style.transform = `translateY(${dy}px)`;
    // Where its middle is now, among the others' middles.
    const middle = rects[from].top + rects[from].height / 2 + dy;
    let to = from;
    rects.forEach((r, i) => {
      const center = r.top + r.height / 2;
      if (i < from && middle < center) to = Math.min(to, i);
      if (i > from && middle > center) to = Math.max(to, i);
    });
    this._drag.to = to;
    const step = rects[from].height + 10;
    items.forEach((el, i) => {
      if (el === item) return;
      const shift = i > from && i <= to ? -step : i < from && i >= to ? step : 0;
      el.style.transform = shift ? `translateY(${shift}px)` : "";
    });
  }

  _passDragEnd(cancelled) {
    const { items, from, to } = this._drag;
    this._drag = null;
    items.forEach((el) => {
      el.style.transform = "";
      el.classList.remove("dragging");
    });
    if (cancelled || from === to) return this._render();
    this._movePass(from, to);
  }

  _movePass(from, to) {
    const blocks = [...this._blocks[this._tab()]];
    if (to < 0 || to >= blocks.length) return;
    blocks.splice(to, 0, ...blocks.splice(from, 1));
    this._saveBlocks(blocks);
  }

  _onKey(e) {
    const handle = e.target.closest?.("[data-drag-pass]");
    if (!handle || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    const blocks = this._blocks[this._tab()];
    const from = blocks.findIndex((b) => b.id === handle.dataset.dragPass);
    this._movePass(from, from + (e.key === "ArrowUp" ? -1 : 1));
  }

  _dragStart(e) {
    const handle = e.target.closest?.("[data-drag-pass]");
    if (handle && !this._drag) return this._passDragStart(e, handle);
    const svg = e.target.closest?.(".map");
    if (!svg || this._drag) return;
    e.preventDefault();
    svg.setPointerCapture(e.pointerId);
    const start = this._pointer(e);
    const box = this._draftBox();
    const grip = e.target.dataset.grip;
    this._drag = { start, box, before: [...this._draft.coords], mode: e.target.classList.contains("draft") ? "move" : "new" };
    if (grip) {
      // Resizing is drawing a new box from the opposite corner.
      const [left, top, right, bottom] = box;
      this._drag.mode = "resize";
      this._drag.start = [grip.includes("l") ? right : left, grip.includes("t") ? bottom : top];
    }
  }

  _dragMove(e) {
    if (!this._drag) return;
    if (this._drag.pass) return this._passDragMove(e);
    const { start, box, mode } = this._drag;
    const map = this._draftMap();
    const at = this._pointer(e);
    let next = [...start, ...at];
    if (mode === "move") {
      const dx = Math.min(map.width - box[2], Math.max(-box[0], at[0] - start[0]));
      const dy = Math.min(map.height - box[3], Math.max(-box[1], at[1] - start[1]));
      next = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy];
    }
    const { toRobot } = projection(map);
    this._draft.coords = [...toRobot(next[0], next[1]), ...toRobot(next[2], next[3])].map(Math.round);
    // Only redraw the box: replacing the svg would end the drag.
    this.shadowRoot.querySelector(".map .box-layer").innerHTML = this._renderDraftBox();
    this.shadowRoot.querySelector(".size").textContent = sizeText(this._draft.coords);
  }

  _dragEnd(cancelled = false) {
    if (!this._drag) return;
    if (this._drag.pass) return this._passDragEnd(cancelled);
    const { before } = this._drag;
    this._drag = null;
    const [x1, y1, x2, y2] = this._draft.coords;
    // A tap, not a drag.
    if (Math.abs(x2 - x1) < MIN_ZONE_MM || Math.abs(y2 - y1) < MIN_ZONE_MM) this._draft.coords = before;
    this._error = "";
    this._render();
  }

  _mapView(map) {
    // The image has a wide empty border; show the rooms with some margin.
    const boxes = map.rooms.map((room) => toPixelBox(map, room.box));
    if (!boxes.length) return [0, 0, map.width, map.height];
    const margin = 40;
    const left = Math.max(0, Math.min(...boxes.map((b) => b[0])) - margin);
    const top = Math.max(0, Math.min(...boxes.map((b) => b[1])) - margin);
    const right = Math.min(map.width, Math.max(...boxes.map((b) => b[2])) + margin);
    const bottom = Math.min(map.height, Math.max(...boxes.map((b) => b[3])) + margin);
    return [left, top, right - left, bottom - top];
  }

  _renderDraftBox() {
    const box = this._draftBox();
    if (!box) return "";
    const [left, top, right, bottom] = box;
    const unit = this._mapView(this._draftMap())[2] / 100;
    const grips = { tl: [left, top], tr: [right, top], bl: [left, bottom], br: [right, bottom] };
    return `
      <rect class="draft" x="${left}" y="${top}" width="${right - left}" height="${bottom - top}" stroke-width="${unit / 2}"></rect>
      ${Object.entries(grips)
        .map(
          ([key, [x, y]]) => `<circle class="handle" cx="${x}" cy="${y}" r="${unit * 1.5}" stroke-width="${unit / 5}"></circle>
          <circle class="grip" data-grip="${key}" cx="${x}" cy="${y}" r="${unit * 4}"></circle>`
        )
        .join("")}`;
  }

  _renderMap(map) {
    const view = this._mapView(map);
    const unit = view[2] / 100;
    const label = (text, [left, top, right, bottom]) =>
      `<text x="${(left + right) / 2}" y="${(top + bottom) / 2}" font-size="${unit * 3.2}" stroke-width="${unit * 0.7}">${esc(text)}</text>`;
    return `
      <svg class="map" viewBox="${view.join(" ")}" role="img" aria-label="Karta över ${esc(map.name)}">
        <image href="data:image/png;base64,${map.image}" width="${map.width}" height="${map.height}"></image>
        ${map.rooms
          .filter((room) => room.name)
          .map((room) => label(room.name, toPixelBox(map, room.box)))
          .join("")}
        ${this._zones
          .filter((z) => z.map === map.flag && z.id !== this._draft.id)
          .map((z) => {
            const box = toPixelBox(map, z.coords);
            return `<rect class="other" x="${box[0]}" y="${box[1]}" width="${box[2] - box[0]}" height="${box[3] - box[1]}" stroke-width="${unit / 3}"></rect>${label(z.name, box)}`;
          })
          .join("")}
        <g class="box-layer">${this._renderDraftBox()}</g>
      </svg>`;
  }

  async _fetchCorner(index) {
    const entityId = this._status().vacuum_entity;
    const draft = this._draft;
    this._error = "";
    try {
      const result = await this._hass.callService(
        "roborock",
        "get_vacuum_current_position",
        {},
        { entity_id: entityId },
        false,
        true
      );
      const { x, y } = result.response[entityId];
      draft.coords[index] = Math.round(x);
      draft.coords[index + 1] = Math.round(y);
    } catch (err) {
      this._error = `Kunde inte läsa av positionen. ${err?.message || ""}`;
    }
    this._render();
  }

  async _saveZone() {
    const { id, name, coords } = this._draft;
    const map = this._draftMap();
    const numbers = coords.map((c) => (String(c).trim() === "" ? NaN : Number(c)));
    if (!name.trim()) this._error = "Ge zonen ett namn.";
    else if (!numbers.every(Number.isInteger))
      this._error = map ? "Rita zonen på kartan." : "Fyll i båda hörnen med heltal.";
    else if (numbers[0] === numbers[2] || numbers[1] === numbers[3])
      this._error = "Hörnen måste ligga snett emot varandra.";
    else {
      const zone = { id, name: name.trim(), coords: numbers };
      if (this._draft.map != null) zone.map = this._draft.map;
      if (map || this._draft.map_name) zone.map_name = map?.name || this._draft.map_name;
      const zones = this._zones.some((z) => z.id === id)
        ? this._zones.map((z) => (z.id === id ? zone : z))
        : [...this._zones, zone];
      if (await this._call("vacuum_scheduler", "set_zones", { zones })) this._draft = null;
    }
    this._render();
  }

  _lastRun(block) {
    const left = this._status().remaining?.[block.id];
    if (left?.length) {
      const zones = left.filter((k) => k.startsWith("zone:")).map((k) => k.slice(5));
      const rooms = left.filter((k) => !k.startsWith("zone:"));
      return `Fortsätter med ${this._blockName({ rooms, zones })}`;
    }
    const day = this._status().last_run?.[block.id];
    if (!day) return "";
    const days = daysSince(day);
    return days <= 0 ? "Klart idag" : days === 1 ? "Senast igår" : `Senast för ${days} dagar sedan`;
  }

  _battery() {
    const { battery_entity: sensor, vacuum_entity: vacuum } = this._status();
    const level = Number(this._hass.states[sensor]?.state ?? this._hass.states[vacuum]?.attributes.battery_level);
    return Number.isFinite(level) ? Math.round(level) : null;
  }

  // What the scheduler is doing: a big line, a smaller one, and how far along it is (0-1).
  _activity() {
    const status = this._status();
    const state = this._hass.states[this._config.status_entity]?.state;
    const profile = PROFILES[status.active_profile]?.label;
    if (state === "running") {
      const block = Object.values(this._blocks).flat().find((b) => b.id === status.current_block);
      const pass = `Pass: ${(block && this._blockName(block)) || "okänt"}`;
      if (status.charging_to) {
        const battery = this._battery();
        return {
          icon: "mdi:battery-charging",
          title: `Laddar till ${status.charging_to} %`,
          sub: `${pass} · fortsätter sedan där det var`,
          share: battery == null ? null : battery / status.charging_to,
        };
      }
      const job = status.current_job;
      if (!job) return { icon: "mdi:play-circle-outline", title: "Mellan två rum", sub: pass };
      const zone = job.key.startsWith("zone:");
      const where = this._blockName({ rooms: zone ? [] : [job.key], zones: zone ? [job.key.slice(5)] : [] });
      const percent = job.percent == null ? "" : ` · ${job.percent} %`;
      return {
        icon: "mdi:broom",
        title: `Städar ${where || "okänt"}`,
        sub: `${pass} · ${job.rounds} varv${percent}`,
        share: job.percent == null ? null : job.percent / 100,
      };
    }
    if (state === "held") {
      const names = (status.held_by || []).map((id) => {
        const helper = this._hass.states[id];
        const name = helper?.attributes.friendly_name || id;
        return helper?.state === "on" ? `${name} är på` : `${name} går inte att läsa av`;
      });
      return { icon: "mdi:pause-circle-outline", title: "Schemat är pausat", sub: names.join(", ") };
    }
    const countdown = this._countdown();
    if (countdown) {
      return {
        icon: "mdi:timer-outline",
        title: `Startar om <span data-countdown>${duration(countdown.left)}</span>`,
        html: true,
        sub: [`Huset är tomt · kl. ${clock(status.next_run)}`, profile && `Profil: ${profile}`].filter(Boolean).join(" · "),
        share: countdown.share,
        countdown: true,
      };
    }
    const days = Object.values(status.last_run || {}).map(daysSince);
    const latest = days.length ? Math.min(...days) : null;
    const last =
      latest == null ? "" : latest <= 0 ? "Städat idag" : latest === 1 ? "Städat igår" : `Städat för ${latest} dagar sedan`;
    if (status.house_empty) {
      // Nothing left for this time away; the every-time ones run again next time.
      return {
        icon: "mdi:check-circle-outline",
        title: "Allt är städat",
        sub: ["Huset är tomt", last, profile && `Profil: ${profile}`].filter(Boolean).join(" · "),
      };
    }
    return {
      icon: "mdi:home-account",
      title: "Väntar på att huset blir tomt",
      sub: [last, profile && `Profil: ${profile}`].filter(Boolean).join(" · "),
    };
  }

  _renderStatus() {
    const status = this._status();
    const vacuum = this._hass.states[status.vacuum_entity];
    const name = vacuum?.attributes.friendly_name || "Dammsugare";
    const robot = this._hass.states[status.robot_status_entity];
    const format = (s) => (this._hass.formatEntityState ? this._hass.formatEntityState(s) : s.state);
    const state = vacuum ? VACUUM_STATES[vacuum.state] || format(vacuum) : "Hittas inte";
    // The robot's own status says more: "Laddar", "Tömmer behållaren" …
    const detail = robot && !["unknown", "unavailable"].includes(robot.state) ? format(robot) : "";
    const battery = this._battery();
    const charging = ["charging"].includes(robot?.state) || (!robot && vacuum?.state === "docked");
    const active = ["cleaning", "returning"].includes(vacuum?.state);
    const activity = this._activity();
    const bar =
      activity.share == null
        ? ""
        : `<div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(
            activity.share * 100
          )}"><span ${activity.countdown ? "data-countdown-bar" : ""} style="width:${Math.min(1, activity.share) * 100}%"></span></div>`;
    const showMap = status.map_entity && this._hass.states[status.map_entity] && (active || this._status().current_block);
    return `
      <div class="box hero ${active ? "active" : ""}">
        <div class="hero-top">
          <div class="avatar"><ha-icon icon="mdi:robot-vacuum"></ha-icon></div>
          <div class="grow">
            <div class="name">${esc(name)}</div>
            <div class="sub">${esc([state, detail].filter((t, i, all) => t && all.indexOf(t) === i).join(" · "))}</div>
          </div>
          ${
            battery == null
              ? ""
              : `<div class="battery ${battery <= 20 && !charging ? "low" : ""}" title="Batteri">
            <ha-icon icon="${batteryIcon(battery, charging)}"></ha-icon>${battery} %</div>`
          }
        </div>
        <div class="activity">
          <ha-icon icon="${activity.icon}"></ha-icon>
          <div class="grow">
            <div class="headline">${activity.html ? activity.title : esc(activity.title)}</div>
            ${activity.sub ? `<div class="sub">${esc(activity.sub)}</div>` : ""}
            ${bar}
          </div>
        </div>
        ${showMap ? `<div class="map-slot"></div>` : ""}
      </div>`;
  }

  _renderStatusSlot() {
    const slot = this.shadowRoot.querySelector(".status-slot");
    if (!slot) return;
    slot.innerHTML = this._renderStatus();
    this._placeMap();
    this._tick();
  }

  // The live map is one image that's moved into each new status box, so it
  // doesn't flicker when it's redrawn.
  _placeMap() {
    const slot = this.shadowRoot.querySelector(".map-slot");
    if (!slot) return;
    const picture = this._hass.states[this._status().map_entity]?.attributes.entity_picture;
    if (!picture) return slot.remove();
    if (!this._mapImg) {
      this._mapImg = document.createElement("img");
      this._mapImg.className = "livemap";
      this._mapImg.alt = "Karta";
    }
    const src = this._hass.hassUrl ? this._hass.hassUrl(picture) : picture;
    if (this._mapImg.getAttribute("src") !== src) this._mapImg.setAttribute("src", src);
    slot.appendChild(this._mapImg);
  }

  _renderPass(block) {
    const open = this._editingId === block.id;
    const running = this._status().current_block === block.id;
    const busy = Boolean(this._status().current_block);
    const mode = MODES[block.mode] || MODES.vacuum;
    const cycles = block.cycles || 1;
    const name = this._blockName(block);
    const off = this._blockName({ rooms: (block.rooms || []).filter((id) => id in this._paused) });
    const parts = [
      ...this._rooms.filter((r) => (block.rooms || []).includes(r.segment_id)).map((r) => [r.segment_id, r.name]),
      ...this._zones.filter((z) => (block.zones || []).includes(z.id)).map((z) => [`zone:${z.id}`, z.name]),
    ];
    // A pass of only every-time rooms and zones is never done for the day.
    const eachOnly = parts.length > 0 && parts.every(([key]) => (block.first_each_time || []).includes(key));
    const meta = [
      [
        mode.label,
        ...Object.keys(CLEAN_SETTINGS)
          .filter((key) => block[key] && CLEAN_SETTINGS[key].for.includes(block.mode || "vacuum"))
          .map((key) => optionLabel(block[key]).toLowerCase()),
      ].join(", "),
      `${cycles} varv`,
      running ? "Körs nu" : eachOnly ? "Körs varje gång alla gått hemifrån" : this._lastRun(block),
      off && `Avstängt: ${off}`,
    ].filter(Boolean);
    const restartAfter = block.restart_after ?? DEFAULT_RESTART_AFTER;
    const chip = (action, id, label, selected, icon, extra = "", after = "") => `
      <button class="chip ${selected ? "selected" : ""} ${extra}" data-action="${action}" data-id="${esc(id)}" aria-pressed="${selected}">
        ${icon ? `<ha-icon icon="${icon}"></ha-icon>` : ""}${esc(label)}${after}</button>`;
    // Which of the pass's rooms and zones go first, and how.
    const firstKind = (key) => Object.keys(FIRST_KINDS).find((kind) => (block[kind] || []).includes(key));
    const marker = (key) => {
      const kind = FIRST_KINDS[firstKind(key)];
      return kind ? `<span class="mark ${kind.cls}" title="${kind.tag}"><ha-icon icon="${kind.icon}"></ha-icon></span>` : "";
    };
    const tags = Object.entries(FIRST_KINDS)
      .filter(([kind]) => !(eachOnly && kind === "first_each_time"))
      .map(([kind, k]) => {
        const names = parts.filter(([key]) => firstKind(key) === kind).map(([, label]) => label);
        return names.length
          ? `<span class="tag ${k.cls}"><ha-icon icon="${k.icon}"></ha-icon><span><b>${esc(names.join(", "))}</b> ${k.tag}</span></span>`
          : "";
      })
      .join("");

    return `
      <div class="pass ${open ? "open" : ""} ${running ? "running" : ""}">
        <div class="headrow">
        ${
          this._blocks[this._tab()].length > 1
            ? `<button class="drag" data-drag-pass="${esc(block.id)}" aria-label="Flytta passet, eller använd piltangenterna"><ha-icon icon="mdi:drag"></ha-icon></button>`
            : ""
        }
        <button class="head" data-action="open" data-id="${esc(block.id)}" aria-expanded="${open}">
          <span class="dot"><ha-icon icon="${mode.icon}"></ha-icon></span>
          <div class="grow">
            <div class="title">${running ? `<span class="live"></span>` : ""}${esc(name) || "Välj rum eller zoner"}</div>
            <div class="sub">${esc(meta.join(" · "))}</div>
            ${tags ? `<div class="tags">${tags}</div>` : ""}
          </div>
          <ha-icon icon="mdi:chevron-${open ? "up" : "down"}"></ha-icon>
        </button>
        </div>
        ${
          open
            ? `<div class="editor">
          <div class="label" style="margin-top:0">Rum</div>
          <div class="chips">${this._rooms
            .map((r) => {
              const on = (block.rooms || []).includes(r.segment_id);
              return chip("room", r.segment_id, r.name, on, "", "", on ? marker(r.segment_id) : "");
            })
            .join("")}</div>
          ${
            this._zones.length
              ? `<div class="label">Zoner</div><div class="chips">${this._zones
                  .map((z) => {
                    const on = (block.zones || []).includes(z.id);
                    return chip("zone", z.id, z.name, on, "", "", on ? marker(`zone:${z.id}`) : "");
                  })
                  .join("")}</div>`
              : ""
          }
          <div class="label">Läge</div>
          <div class="modes">${Object.entries(MODES)
            .map(([key, m]) => chip("mode", key, m.label, m === mode, m.icon))
            .join("")}</div>
          ${this._renderCleanSettings(block, chip)}
          <div class="label">Antal varv</div>
          <div class="steps">${Array.from({ length: MAX_CYCLES - MIN_CYCLES + 1 }, (_, i) => i + MIN_CYCLES)
            .map((n) => chip("cycles", n, n, n === cycles))
            .join("")}</div>
          <button class="more" data-action="advanced" aria-expanded="${this._advanced}">Avancerat<ha-icon icon="mdi:chevron-${this._advanced ? "up" : "down"}"></ha-icon></button>
          ${
            this._advanced
              ? `${Object.entries(FIRST_KINDS)
                  .map(
                    ([kind, k], i) => `
          <div class="label first-label" ${i ? "" : `style="margin-top:4px"`}><span class="mark ${k.cls}"><ha-icon icon="${k.icon}"></ha-icon></span>${k.label}</div>
          ${
            parts.length
              ? `<div class="chips">${parts
                  .map(([key, label]) => {
                    const on = (block[kind] || []).includes(key);
                    return chip(kind, key, label, on, on ? k.icon : "", `first ${k.cls}`);
                  })
                  .join("")}</div>`
              : `<p class="hint">Välj rum eller zoner i passet först.</p>`
          }`
                  )
                  .join("")}
          <div class="label">Börja om från början om dammsugaren inte kört på</div>
          <div class="steps">${[3, 7, 0].map((n) => chip("restart", n, RESTART_AFTER[n], n === restartAfter)).join("")}</div>`
              : ""
          }
          <div class="actions">
            <button class="btn danger" data-action="delete" data-id="${esc(block.id)}"><ha-icon icon="mdi:delete-outline"></ha-icon>Ta bort</button>
            <button class="btn" data-action="run" data-id="${esc(block.id)}" ${busy || !name ? "disabled" : ""}><ha-icon icon="mdi:play"></ha-icon>Kör nu</button>
          </div>
        </div>`
            : ""
        }
      </div>`;
  }

  _renderCleanSettings(block, chip) {
    const options = this._status().clean_options || {};
    const mode = block.mode || "vacuum";
    return Object.entries(CLEAN_SETTINGS)
      .filter(([key, setting]) => setting.for.includes(mode) && options[key]?.length)
      .map(
        ([key, setting]) => `
          <div class="label">${setting.label}</div>
          <div class="chips">${[["", "Som i appen"], ...options[key].map((o) => [o, optionLabel(o)])]
            .map(([value, label]) => chip("setting-pick", `${key}:${value}`, label, (block[key] || "") === value))
            .join("")}</div>`
      )
      .join("");
  }

  _renderZoneForm() {
    const { id, name, coords, existing } = this._draft;
    const corner = (label, i) => `
      <div class="label">${label}</div>
      <div class="corner">
        <input class="field" inputmode="numeric" placeholder="X" aria-label="${label}, X" data-coord="${i}" value="${esc(coords[i])}">
        <input class="field" inputmode="numeric" placeholder="Y" aria-label="${label}, Y" data-coord="${i + 1}" value="${esc(coords[i + 1])}">
        <button class="btn" data-action="zone-position" data-id="${i}"><ha-icon icon="mdi:crosshairs-gps"></ha-icon>Hämta</button>
      </div>`;
    const map = this._draftMap();
    const nameField = `<input class="field" data-field="name" placeholder="Namn, t.ex. Under matbordet" aria-label="Zonens namn" value="${esc(name)}">`;
    let area;
    if (this._maps === null) area = `${nameField}<p style="margin:14px 0">Hämtar kartan …</p>`;
    else if (map)
      area = `
        <p>Dra med fingret eller musen över kartan för att rita zonen. Flytta den genom att dra i rutan och ändra storlek i hörnen.</p>
        ${nameField}
        ${
          this._maps.length > 1
            ? `<div class="chips" style="margin-top:12px">${this._maps
                .map(
                  (m) =>
                    `<button class="chip ${m === map ? "selected" : ""}" data-action="zone-map" data-id="${m.flag}" aria-pressed="${m === map}">${esc(m.name)}</button>`
                )
                .join("")}</div>`
            : ""
        }
        ${this._renderMap(map)}
        <div class="size">${coords.every((c) => c !== "") ? sizeText(coords) : ""}</div>
        ${map.current ? "" : `<p style="margin:8px 0 0">Zonen städas bara när dammsugaren står på ${esc(map.name)}.</p>`}`;
    else
      area = `
        <p>Kartan gick inte att hämta. Skicka dammsugaren till ett hörn av zonen från Roborock-appen och tryck Hämta. Gör sedan likadant i hörnet snett emot.</p>
        ${nameField}
        ${corner("Första hörnet", 0)}
        ${corner("Motsatta hörnet", 2)}`;
    return `
      <div class="form">
        ${area}
        ${this._error ? `<div class="error" role="alert">${esc(this._error)}</div>` : ""}
        <div class="actions">
          ${existing ? `<button class="btn danger" data-action="zone-delete" data-id="${esc(id)}">Ta bort</button>` : "<span></span>"}
          <span>
            <button class="btn" data-action="zone-cancel">Avbryt</button>
            <button class="btn fill" data-action="zone-save">Spara zon</button>
          </span>
        </div>
      </div>`;
  }

  _renderRooms() {
    return `
      <section>
        <p class="hint">Stäng av ett rum som inte går att städa just nu. Det hoppas över i alla pass tills du slår på det igen. Du får en notis när det varit avstängt i 3 dagar.</p>
        <div class="box">${this._rooms
          .map((room) => {
            const since = this._paused[room.segment_id];
            const days = since ? daysSince(since) : 0;
            const text = !since
              ? "Städas"
              : days <= 0
                ? "Avstängt sedan idag"
                : days === 1
                  ? "Avstängt sedan igår"
                  : `Avstängt i ${days} dagar`;
            return `
          <button class="line" role="switch" aria-checked="${!since}" data-action="pause" data-id="${esc(room.segment_id)}">
            <div class="grow"><div class="title">${esc(room.name)}</div><div class="sub">${text}</div></div>
            <span class="switch"></span>
          </button>`;
          })
          .join("")}</div>
      </section>`;
  }

  _renderSettings() {
    const settings = this._settings || DEFAULT_SETTINGS;
    const group = (key, label, hint, disabled = () => false) => `
      <div class="label">${label}</div>
      <div class="steps four">${SETTING_STEPS[key]
        .map((n) => {
          const selected = settings[key] === n;
          return `<button class="chip ${selected ? "selected" : ""}" data-action="setting" data-id="${key}:${n}" aria-pressed="${selected}" ${disabled(n) ? "disabled" : ""}>${n ? `${n} %` : "Av"}</button>`;
        })
        .join("")}</div>
      <p class="hint">${hint}</p>`;
    return `
      <section>
        <div class="box settings">
          ${group(
            "start_now_above",
            "Skicka ut direkt när batteriet är över",
            "Dammsugaren åker vidare till nästa rum så fort den tömt behållaren, i stället för att stå 5 minuter i dockan."
          )}
          ${group(
            "charge_below",
            "Ladda först när batteriet är under",
            "Då väntar den i dockan innan nästa rum eller zon."
          )}
          ${
            settings.charge_below
              ? group(
                  "charge_until",
                  "Ladda upp till",
                  "Sedan fortsätter passet där det var.",
                  (n) => n <= settings.charge_below
                )
              : ""
          }
        </div>
      </section>`;
  }

  _renderPasses(blocks) {
    return `
      <section>
        ${blocks.map((b) => this._renderPass(b)).join("")}
        ${blocks.length ? "" : `<div class="box empty">Inga pass än. Lägg till ett och välj vad som ska städas när huset är tomt.</div>`}
        <button class="btn wide" data-action="add"><ha-icon icon="mdi:plus"></ha-icon>Nytt pass</button>
      </section>`;
  }

  _renderZones() {
    return `
      <section>
        <div class="box">
          ${this._zones
            .filter((z) => z.id !== this._draft?.id)
            .map((z) => {
              return `
            <button class="line" data-action="zone-edit" data-id="${esc(z.id)}">
              <ha-icon icon="mdi:vector-square"></ha-icon>
              <div class="grow"><div class="title">${esc(z.name)}</div><div class="sub">${esc([sizeText(z.coords), z.map_name].filter(Boolean).join(" · "))}</div></div>
              <ha-icon icon="mdi:pencil-outline"></ha-icon>
            </button>`;
            })
            .join("")}
          ${this._draft ? this._renderZoneForm() : ""}
          ${!this._zones.length && !this._draft ? `<div class="empty">En zon är en del av ett rum, till exempel under matbordet. Sparade zoner går att välja i passen.</div>` : ""}
        </div>
        ${this._draft ? "" : `<button class="btn wide" data-action="zone-new"><ha-icon icon="mdi:plus"></ha-icon>Ny zon</button>`}
      </section>`;
  }

  _render() {
    if (!this._hass || this._drag) return;
    const tab = this._view || this._tab();
    const activeProfile = this._status().active_profile;

    // Redrawing replaces the elements, so put keyboard focus back where it was.
    const focused = this.shadowRoot.activeElement;
    const focusKey =
      focused &&
      ["action", "id", "field", "coord"]
        .filter((k) => focused.dataset[k] !== undefined)
        .map((k) => `[data-${k}="${CSS.escape(focused.dataset[k])}"]`)
        .join("");

    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      ${
        this.hasAttribute("panel")
          ? `<div class="topbar">${
              this._narrow
                ? `<button class="icon-btn" data-action="menu" aria-label="Öppna menyn"><ha-icon icon="mdi:menu"></ha-icon></button>`
                : ""
            }<span>Vacuum Scheduler</span></div>`
          : ""
      }
      <div class="content">
        <div class="status-slot">${this._renderStatus()}</div>
        ${this._error && !(this._draft && tab === "zones") ? `<div class="error" role="alert">${esc(this._error)}</div>` : ""}
        <div class="tabs">
          ${Object.entries({ ...PROFILES, ...VIEWS })
            .map(
              ([key, p]) => `
            <button class="tab ${key === tab ? "active" : ""}" data-action="tab" data-id="${key}" aria-pressed="${key === tab}">
              <ha-icon icon="${p.icon}"></ha-icon>${p.label}${key === activeProfile ? `<span class="badge">Aktiv</span>` : ""}
            </button>`
            )
            .join("")}
        </div>
        ${
          tab === "rooms"
            ? this._renderRooms()
            : tab === "zones"
              ? this._renderZones()
              : tab === "settings"
                ? this._renderSettings()
                : this._renderPasses(this._blocks[tab])
        }
      </div>`;

    if (focusKey) this.shadowRoot.querySelector(focusKey)?.focus({ preventScroll: true });
    this._placeMap();
    this._tick();
  }
}

// A dashboard resource added by hand may already have loaded this under another URL.
if (!customElements.get("vacuum-scheduler-card")) {
  customElements.define("vacuum-scheduler-card", VacuumSchedulerCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: "vacuum-scheduler-card",
  name: "Vacuum Scheduler",
  description: "Presence-triggered cleaning passes with rooms and zones for Roborock, per profile.",
});
