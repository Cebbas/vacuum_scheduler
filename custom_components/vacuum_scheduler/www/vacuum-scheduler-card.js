// Vacuum Scheduler card / sidebar panel
// Cleaning passes per profile, each a set of rooms and zones. A pass runs once
// the house has been empty for a while (see away_delay_minutes in Configure).
// Colors come from the Home Assistant theme, so it follows light and dark mode.

const PROFILES = {
  normal: { label: "Normal", icon: "mdi:home-outline" },
  semester: { label: "Semester", icon: "mdi:beach" },
};

const MODES = {
  vacuum: { label: "Dammsug", icon: "mdi:vacuum-outline" },
  mop: { label: "Mopp", icon: "mdi:water-outline" },
  vacuum_mop: { label: "Bägge", icon: "mdi:broom" },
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

const MIN_CYCLES = 1;
const MAX_CYCLES = 3;

const uid = () => Math.random().toString(36).slice(2, 10);

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );

const STYLE = `
  :host { display: block; color: var(--primary-text-color); font-family: var(--ha-font-family-body, Roboto, sans-serif);
    --accent: var(--primary-color); --line: var(--divider-color); --muted: var(--secondary-text-color);
    --surface: var(--ha-card-background, var(--card-background-color)); }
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
  .tabs { display: flex; border-bottom: 1px solid var(--line); }
  .tab { flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px; min-height: 48px; font-size: 15px; color: var(--muted); border-bottom: 2px solid transparent; margin-bottom: -1px; }
  .tab.active { color: var(--primary-text-color); font-weight: 500; border-color: var(--accent); }
  .badge { font-size: 12px; font-weight: 500; color: var(--accent); }
  .pass { background: var(--surface); border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px); }
  .pass + .pass { margin-top: 10px; }
  .pass.open { border-color: var(--accent); }
  .pass .head { display: flex; align-items: center; gap: 14px; width: 100%; padding: 14px 16px; text-align: left; }
  .head ha-icon { color: var(--muted); }
  .pass.running .head > ha-icon:first-child { color: var(--accent); }
  .editor { padding: 4px 16px 16px; }
  h2 { font-size: 16px; font-weight: 500; margin: 8px 0 10px; }
  .label { font-size: 14px; color: var(--muted); margin: 16px 0 8px; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { display: inline-flex; align-items: center; gap: 6px; min-height: 40px; padding: 0 14px; border-radius: 20px; border: 1px solid var(--line); font-size: 14px; }
  .chip ha-icon { --mdc-icon-size: 18px; }
  .selected { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
  .modes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .modes .chip, .steps .chip { justify-content: center; border-radius: 10px; padding: 0 8px; }
  .steps { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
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
  .corner { display: grid; grid-template-columns: 1fr 1fr auto; gap: 8px; align-items: center; }
  .error { color: var(--error-color); font-size: 14px; margin-top: 12px; }
  @media (max-width: 420px) { .corner { grid-template-columns: 1fr 1fr; } .corner .btn { grid-column: 1 / -1; } }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
`;

class VacuumSchedulerCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // Sidebar panel mode never calls setConfig(), only card mode does.
    this._config = { ...DEFAULT_CONFIG };
    this._profile = null;
    this._editingId = null;
    this._draft = null; // zone being created or edited
    this._error = "";
    this._blocks = { normal: [], semester: [] };
    this._rooms = [];
    this._zones = [];
    this._saving = 0;
    this.shadowRoot.addEventListener("click", (e) => this._onClick(e));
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
    const watched = [...Object.values(this._config), this._status().vacuum_entity].map((id) => hass.states[id]);
    // Every state change in the house lands here; only redraw for our own.
    if (this._watched && watched.every((s, i) => s === this._watched[i])) return;
    this._watched = watched;
    this._sync();
    this._render();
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
        this._profile = id;
        this._editingId = null;
        break;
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
      case "cycles":
        this._updateBlock(() => ({ cycles: Number(id) }));
        return;
      case "mode":
        this._updateBlock(() => ({ mode: id }));
        return;
      case "zone-new":
        this._draft = { id: uid(), name: "", coords: ["", "", "", ""] };
        this._error = "";
        break;
      case "zone-edit": {
        const zone = this._zones.find((z) => z.id === id);
        this._draft = { ...zone, coords: [...zone.coords], existing: true };
        this._error = "";
        break;
      }
      case "zone-cancel":
        this._draft = null;
        this._error = "";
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
    const numbers = coords.map((c) => (String(c).trim() === "" ? NaN : Number(c)));
    if (!name.trim()) this._error = "Ge zonen ett namn.";
    else if (!numbers.every(Number.isInteger)) this._error = "Fyll i båda hörnen med heltal.";
    else if (numbers[0] === numbers[2] || numbers[1] === numbers[3])
      this._error = "Hörnen måste ligga snett emot varandra.";
    else {
      const zone = { id, name: name.trim(), coords: numbers };
      const zones = this._zones.some((z) => z.id === id)
        ? this._zones.map((z) => (z.id === id ? zone : z))
        : [...this._zones, zone];
      if (await this._call("vacuum_scheduler", "set_zones", { zones })) this._draft = null;
    }
    this._render();
  }

  _statusText() {
    const status = this._status();
    const state = this._hass.states[this._config.status_entity]?.state;
    if (state === "running") {
      const block = Object.values(this._blocks).flat().find((b) => b.id === status.current_block);
      return `Kör pass: ${(block && this._blockName(block)) || "okänt"}`;
    }
    if (state === "held") {
      const names = (status.held_by || []).map((id) => {
        const helper = this._hass.states[id];
        const name = helper?.attributes.friendly_name || id;
        return helper?.state === "on" ? `${name} är på` : `${name} går inte att läsa av`;
      });
      return `Schemat är pausat: ${names.join(", ")}`;
    }
    if (state === "countdown" && status.next_run) {
      const time = new Date(status.next_run).toLocaleTimeString("sv-SE", { hour: "2-digit", minute: "2-digit" });
      return `Huset är tomt. Nästa kontroll ${time}`;
    }
    return "Startar när huset är tomt";
  }

  _lastRun(block) {
    const day = this._status().last_run?.[block.id];
    if (!day) return "";
    const days = Math.round((new Date(new Date().toDateString()) - new Date(`${day}T00:00`)) / 864e5);
    return days <= 0 ? "Klart idag" : days === 1 ? "Senast igår" : `Senast för ${days} dagar sedan`;
  }

  _renderStatus() {
    const vacuum = this._hass.states[this._status().vacuum_entity];
    const name = vacuum?.attributes.friendly_name || "Dammsugare";
    const state = vacuum ? VACUUM_STATES[vacuum.state] || vacuum.state : "Hittas inte";
    return `
      <div class="box">
        <div class="line ${vacuum?.state === "cleaning" ? "on" : ""}">
          <ha-icon icon="mdi:robot-vacuum"></ha-icon>
          <div class="grow">
            <div class="title">${esc(name)}: ${esc(state.toLowerCase())}</div>
            <div class="sub">${esc(this._statusText())}</div>
          </div>
        </div>
      </div>`;
  }

  _renderPass(block) {
    const open = this._editingId === block.id;
    const running = this._status().current_block === block.id;
    const busy = Boolean(this._status().current_block);
    const mode = MODES[block.mode] || MODES.vacuum;
    const cycles = block.cycles || 1;
    const name = this._blockName(block);
    const meta = [mode.label, `${cycles} varv`, running ? "Körs nu" : this._lastRun(block)].filter(Boolean);
    const chip = (action, id, label, selected, icon) => `
      <button class="chip ${selected ? "selected" : ""}" data-action="${action}" data-id="${esc(id)}" aria-pressed="${selected}">
        ${icon ? `<ha-icon icon="${icon}"></ha-icon>` : ""}${esc(label)}</button>`;

    return `
      <div class="pass ${open ? "open" : ""} ${running ? "running" : ""}">
        <button class="head" data-action="open" data-id="${esc(block.id)}" aria-expanded="${open}">
          <ha-icon icon="${mode.icon}"></ha-icon>
          <div class="grow">
            <div class="title">${esc(name) || "Välj rum eller zoner"}</div>
            <div class="sub">${esc(meta.join(" · "))}</div>
          </div>
          <ha-icon icon="mdi:chevron-${open ? "up" : "down"}"></ha-icon>
        </button>
        ${
          open
            ? `<div class="editor">
          <div class="label" style="margin-top:0">Rum</div>
          <div class="chips">${this._rooms
            .map((r) => chip("room", r.segment_id, r.name, (block.rooms || []).includes(r.segment_id)))
            .join("")}</div>
          ${
            this._zones.length
              ? `<div class="label">Zoner</div><div class="chips">${this._zones
                  .map((z) => chip("zone", z.id, z.name, (block.zones || []).includes(z.id)))
                  .join("")}</div>`
              : ""
          }
          <div class="label">Läge</div>
          <div class="modes">${Object.entries(MODES)
            .map(([key, m]) => chip("mode", key, m.label, m === mode, m.icon))
            .join("")}</div>
          <div class="label">Antal varv</div>
          <div class="steps">${Array.from({ length: MAX_CYCLES - MIN_CYCLES + 1 }, (_, i) => i + MIN_CYCLES)
            .map((n) => chip("cycles", n, n, n === cycles))
            .join("")}</div>
          <div class="actions">
            <button class="btn danger" data-action="delete" data-id="${esc(block.id)}"><ha-icon icon="mdi:delete-outline"></ha-icon>Ta bort</button>
            <button class="btn" data-action="run" data-id="${esc(block.id)}" ${busy || !name ? "disabled" : ""}><ha-icon icon="mdi:play"></ha-icon>Kör nu</button>
          </div>
        </div>`
            : ""
        }
      </div>`;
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
    return `
      <div class="form">
        <p>Skicka dammsugaren till ett hörn av zonen från Roborock-appen och tryck Hämta. Gör sedan likadant i hörnet snett emot.</p>
        <input class="field" data-field="name" placeholder="Namn, t.ex. Under matbordet" aria-label="Zonens namn" value="${esc(name)}">
        ${corner("Första hörnet", 0)}
        ${corner("Motsatta hörnet", 2)}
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

  _renderZones() {
    return `
      <section>
        <h2>Zoner</h2>
        <div class="box">
          ${this._zones
            .filter((z) => z.id !== this._draft?.id)
            .map((z) => {
              const [x1, y1, x2, y2] = z.coords;
              const size = [x2 - x1, y2 - y1].map((mm) => (Math.abs(mm) / 1000).toLocaleString("sv-SE", { maximumFractionDigits: 1 }));
              return `
            <button class="line" data-action="zone-edit" data-id="${esc(z.id)}">
              <ha-icon icon="mdi:vector-square"></ha-icon>
              <div class="grow"><div class="title">${esc(z.name)}</div><div class="sub">${size.join(" × ")} m</div></div>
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
    if (!this._hass) return;
    const tab = this._tab();
    const blocks = this._blocks[tab];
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
        ${this._renderStatus()}
        ${this._error && !this._draft ? `<div class="error" role="alert">${esc(this._error)}</div>` : ""}
        <div class="tabs">
          ${Object.entries(PROFILES)
            .map(
              ([key, p]) => `
            <button class="tab ${key === tab ? "active" : ""}" data-action="tab" data-id="${key}" aria-pressed="${key === tab}">
              <ha-icon icon="${p.icon}"></ha-icon>${p.label}${key === activeProfile ? `<span class="badge">Aktiv</span>` : ""}
            </button>`
            )
            .join("")}
        </div>
        <section>
          ${blocks.map((b) => this._renderPass(b)).join("")}
          ${blocks.length ? "" : `<div class="box empty">Inga pass än. Lägg till ett och välj vad som ska städas när huset är tomt.</div>`}
          <button class="btn wide" data-action="add"><ha-icon icon="mdi:plus"></ha-icon>Nytt pass</button>
        </section>
        ${this._renderZones()}
      </div>`;

    if (focusKey) this.shadowRoot.querySelector(focusKey)?.focus({ preventScroll: true });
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
