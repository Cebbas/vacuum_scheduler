// Vacuum Scheduler card / sidebar panel
// A list of cleaning passes per profile. Each pass runs once the house has
// been empty for a while (see away_delay_minutes in Configure) instead of at
// a fixed clock time. Click a row to pick rooms, cycles and vacuum/mop mode.

const PROFILES = {
  normal: { label: "Normal", accent: "#2F6F63", soft: "#DCEAE6" },
  semester: { label: "Semester", accent: "#C9762B", soft: "#F3E1CC" },
};

const MODES = [
  { key: "vacuum", label: "Dammsug" },
  { key: "mop", label: "Mopp" },
  { key: "vacuum_mop", label: "Bägge" },
];

const MIN_CYCLES = 1;
const MAX_CYCLES = 3;

function uid() {
  return Math.random().toString(36).slice(2, 10);
}

function emptyRow() {
  return { id: uid(), rooms: [], cycles: 1, mode: "vacuum" };
}

class VacuumSchedulerCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._profile = "normal";
    this._editingId = null;
    this._blocksCache = { normal: [], semester: [] };
    this._rooms = [];
    // Sidebar panel mode never calls setConfig(), only card mode does - so
    // defaults live here too.
    this._config = {
      rooms_entity: "sensor.vacuum_scheduler_rooms",
      normal_entity: "sensor.vacuum_scheduler_normal_schedule",
      semester_entity: "sensor.vacuum_scheduler_semester_schedule",
    };
  }

  setConfig(config) {
    this._config = {
      rooms_entity: config.rooms_entity || "sensor.vacuum_scheduler_rooms",
      normal_entity: config.normal_entity || "sensor.vacuum_scheduler_normal_schedule",
      semester_entity: config.semester_entity || "sensor.vacuum_scheduler_semester_schedule",
    };
  }

  set panel(_panel) {
    // Set by panel_custom when hosted as a sidebar panel; unused but must
    // not throw since it's assigned unconditionally.
  }

  set narrow(_narrow) {}

  set route(_route) {}

  set hass(hass) {
    this._hass = hass;
    const roomsState = hass.states[this._config.rooms_entity];
    const normalState = hass.states[this._config.normal_entity];
    const semesterState = hass.states[this._config.semester_entity];

    this._rooms = roomsState ? roomsState.attributes.rooms || [] : [];
    this._blocksCache.normal = normalState ? normalState.attributes.blocks || [] : [];
    this._blocksCache.semester = semesterState ? semesterState.attributes.blocks || [] : [];

    this._render();
  }

  getCardSize() {
    return 6;
  }

  _rows() {
    return this._blocksCache[this._profile];
  }

  _saveRows(rows) {
    this._blocksCache[this._profile] = rows;
    this._hass.callService("vacuum_scheduler", "set_blocks", {
      profile: this._profile,
      blocks: rows,
    });
    this._render();
  }

  _addRow() {
    const row = emptyRow();
    this._editingId = row.id;
    this._saveRows([...this._rows(), row]);
  }

  _deleteRow(rowId) {
    if (this._editingId === rowId) this._editingId = null;
    this._saveRows(this._rows().filter((r) => r.id !== rowId));
  }

  _toggleRoom(rowId, segmentId) {
    const rows = this._rows().map((r) => {
      if (r.id !== rowId) return r;
      const has = r.rooms.includes(segmentId);
      return { ...r, rooms: has ? r.rooms.filter((x) => x !== segmentId) : [...r.rooms, segmentId] };
    });
    this._saveRows(rows);
  }

  _setCycles(rowId, delta) {
    const rows = this._rows().map((r) => {
      if (r.id !== rowId) return r;
      const cycles = Math.min(MAX_CYCLES, Math.max(MIN_CYCLES, (r.cycles || 1) + delta));
      return { ...r, cycles };
    });
    this._saveRows(rows);
  }

  _setMode(rowId, mode) {
    const rows = this._rows().map((r) => (r.id === rowId ? { ...r, mode } : r));
    this._saveRows(rows);
  }

  _roomNames(rowRooms) {
    return rowRooms
      .map((rid) => this._rooms.find((r) => r.segment_id === rid)?.name)
      .filter(Boolean)
      .join(", ");
  }

  _render() {
    if (!this._hass) return;
    const active = PROFILES[this._profile];
    const rows = this._rows();

    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; font-family: 'Inter', sans-serif; }
        .card { background: #F5F6F4; border-radius: 16px; padding: 16px; color: #1B2A2F; max-width: 640px; }
        .tabs { display: inline-flex; border-radius: 999px; border: 1px solid #DADFDC; background: #fff; padding: 4px; gap: 4px; margin-bottom: 12px; }
        .tab { border: none; background: transparent; padding: 6px 14px; border-radius: 999px; font-size: 13px; font-weight: 500; cursor: pointer; color: #5C6B66; }
        .tab.active { color: #fff; }
        .hint { font-size: 12px; color: #5C6B66; margin-bottom: 12px; }
        .list { display: flex; flex-direction: column; gap: 8px; }
        .row { background: #fff; border: 1px solid #DADFDC; border-radius: 12px; padding: 10px 12px; cursor: pointer; }
        .row.open { outline: 2px solid ${active.accent}; cursor: default; }
        .row-summary { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
        .row-rooms { font-size: 13px; font-weight: 500; }
        .row-rooms.empty { color: #9AA6A1; font-style: italic; }
        .row-meta { font-size: 11px; color: #5C6B66; margin-top: 2px; }
        .del { background: none; border: none; cursor: pointer; opacity: 0.6; font-size: 14px; flex-shrink: 0; }
        .panel { margin-top: 10px; padding-top: 10px; border-top: 1px solid #EDEFEC; }
        .section-label { font-size: 11px; font-weight: 600; color: #5C6B66; text-transform: uppercase; margin: 8px 0 6px; }
        .chip { font-size: 12px; padding: 5px 12px; border-radius: 999px; border: 1px solid #DADFDC; background: #fff; color: #5C6B66; cursor: pointer; margin: 2px 4px 2px 0; }
        .chip.selected { color: #fff; }
        .stepper { display: inline-flex; align-items: center; gap: 10px; }
        .stepper button { width: 28px; height: 28px; border-radius: 8px; border: 1px solid #DADFDC; background: #fff; font-size: 15px; cursor: pointer; }
        .stepper span { font-size: 14px; font-weight: 600; min-width: 14px; text-align: center; }
        .modes { display: flex; gap: 6px; }
        .mode-btn { flex: 1; font-size: 12px; padding: 7px 0; border-radius: 8px; border: 1px solid #DADFDC; background: #fff; color: #5C6B66; cursor: pointer; }
        .mode-btn.selected { color: #fff; border-color: transparent; }
        .add-btn { margin-top: 12px; width: 100%; padding: 10px; border-radius: 12px; border: 1px dashed #B9C2BD; background: transparent; color: #5C6B66; font-size: 13px; font-weight: 500; cursor: pointer; }
      </style>
      <div class="card">
        <div class="hint">Klicka på ett pass för att välja rum, antal varv och läge. Passet körs när ingen är hemma (se väntetid i Konfigurera).</div>
        <div class="tabs">
          ${Object.entries(PROFILES)
            .map(
              ([key, p]) => `
            <button class="tab ${key === this._profile ? "active" : ""}"
              style="background:${key === this._profile ? p.accent : "transparent"}"
              data-profile="${key}">${p.label} (${this._blocksCache[key].length})</button>
          `
            )
            .join("")}
        </div>
        <div class="list">
          ${rows
            .map((row) => {
              const open = this._editingId === row.id;
              const roomNames = this._roomNames(row.rooms);
              const modeLabel = MODES.find((m) => m.key === row.mode)?.label || "Dammsug";
              return `
              <div class="row ${open ? "open" : ""}" data-row="${row.id}">
                <div class="row-summary">
                  <div>
                    <div class="row-rooms ${roomNames ? "" : "empty"}">${roomNames || "Inga rum valda"}</div>
                    <div class="row-meta">${row.cycles || 1}x · ${modeLabel}</div>
                  </div>
                  <button class="del" data-del="${row.id}">✕</button>
                </div>
                ${
                  open
                    ? `
                  <div class="panel" data-stop-toggle>
                    <div class="section-label">Rum</div>
                    <div>
                      ${this._rooms
                        .map((r) => {
                          const selected = row.rooms.includes(r.segment_id);
                          return `<button class="chip ${selected ? "selected" : ""}"
                            style="background:${selected ? active.accent : "#fff"};border-color:${
                            selected ? active.accent : "#DADFDC"
                          }"
                            data-toggle-room="${r.segment_id}" data-row="${row.id}">${r.name}</button>`;
                        })
                        .join("")}
                    </div>
                    <div class="section-label">Antal varv</div>
                    <div class="stepper">
                      <button data-cycles-delta="-1" data-row="${row.id}">−</button>
                      <span>${row.cycles || 1}</span>
                      <button data-cycles-delta="1" data-row="${row.id}">+</button>
                    </div>
                    <div class="section-label">Läge</div>
                    <div class="modes">
                      ${MODES.map(
                        (m) => `
                        <button class="mode-btn ${m.key === row.mode ? "selected" : ""}"
                          style="background:${m.key === row.mode ? active.accent : "#fff"};border-color:${
                          m.key === row.mode ? active.accent : "#DADFDC"
                        }"
                          data-mode="${m.key}" data-row="${row.id}">${m.label}</button>`
                      ).join("")}
                    </div>
                  </div>`
                    : ""
                }
              </div>`;
            })
            .join("")}
        </div>
        <button class="add-btn" data-add>+ Nytt pass</button>
      </div>
    `;

    this._attachListeners();
  }

  _attachListeners() {
    const root = this.shadowRoot;
    root.querySelectorAll(".tab").forEach((el) =>
      el.addEventListener("click", () => {
        this._profile = el.dataset.profile;
        this._editingId = null;
        this._render();
      })
    );
    root.querySelectorAll(".row").forEach((el) =>
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-stop-toggle]") || e.target.closest(".del")) return;
        const rowId = el.dataset.row;
        this._editingId = this._editingId === rowId ? null : rowId;
        this._render();
      })
    );
    root.querySelectorAll("[data-del]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._deleteRow(el.dataset.del);
      })
    );
    root.querySelectorAll("[data-toggle-room]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._toggleRoom(el.dataset.row, el.dataset.toggleRoom);
      })
    );
    root.querySelectorAll("[data-cycles-delta]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._setCycles(el.dataset.row, Number(el.dataset.cyclesDelta));
      })
    );
    root.querySelectorAll("[data-mode]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._setMode(el.dataset.row, el.dataset.mode);
      })
    );
    const addBtn = root.querySelector("[data-add]");
    if (addBtn) addBtn.addEventListener("click", () => this._addRow());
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
  description: "List-built, presence-triggered room cleaning passes for Roborock, per profile.",
});
