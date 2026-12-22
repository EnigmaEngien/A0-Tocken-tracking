import { createStore } from "/js/AlpineStore.js";
import { callJsonApi, fetchApi } from "/js/api.js";
import { closeModal, openModal } from "/js/modals.js";
import { toastFrontendError, toastFrontendSuccess } from "/components/notifications/notification-store.js";

const API = "/plugins/token_tracking/usage";
const EXPORT_API = "/plugins/token_tracking/export";
const MODAL = "/plugins/token_tracking/webui/dashboard.html";
const EMPTY = { calls: 0, input_tokens: 0, output_tokens: 0, cached_tokens: 0, total_tokens: 0, processed_tokens: 0, exact_calls: 0, estimated_calls: 0, unavailable_calls: 0 };

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}

function errorMessage(error, fallback) {
  const message = error instanceof Error ? error.message : String(error || "");
  return message.trim() || fallback;
}

function localDate(date = new Date()) {
  const year = date.getFullYear();
  return `${year}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export const store = createStore("tokenTracking", {
  today: { summary: { ...EMPTY }, yesterday: { ...EMPTY }, range: {} },
  dashboard: { summary: { ...EMPTY }, previous_summary: { ...EMPTY }, projects: [], breakdown: [], filters: { providers: [], models: [] }, years: [] },
  heatmap: { days: [], year: new Date().getFullYear(), maximum: 0 },
  cardMounts: 0,
  panelMounts: 0,
  loadingCard: false,
  loadingPanel: false,
  loadingHeatmap: false,
  exporting: "",
  period: "today",
  start: localDate(),
  end: localDate(),
  selectedDate: "",
  provider: "",
  model: "",
  tab: "overview",
  expandedProjects: {},
  _timer: null,
  _refreshTimer: null,
  _cardRequest: 0,
  _panelRequest: 0,
  _heatRequest: 0,
  _panelGeneration: 0,
  _lastRevision: 0,

  get trendLabel() {
    const current = Number(this.today.summary.total_tokens || 0);
    const previous = Number(this.today.yesterday.total_tokens || 0);
    if (!previous) return current ? "New today" : "No activity";
    const percent = Math.round(((current - previous) / previous) * 100);
    return `${percent >= 0 ? "+" : ""}${percent}%`;
  },

  get accuracyLabel() {
    const summary = this.dashboard.summary || EMPTY;
    return `${summary.exact_calls || 0} exact · ${summary.estimated_calls || 0} estimated · ${summary.unavailable_calls || 0} unknown`;
  },

  get selectedRangeLabel() {
    if (this.selectedDate) return `Day: ${this.formatDate(this.selectedDate)}`;
    if (this.period === "custom") return `${this.formatDate(this.start)} – ${this.formatDate(this.end)}`;
    return ({ today: "Today", "7d": "Last 7 days", "30d": "Last 30 days", month: "This month", all: "All time" })[this.period] || "Today";
  },

  mountCard() {
    this.cardMounts += 1;
    this.loadToday();
    this.ensureTimer();
  },

  unmountCard() {
    this.cardMounts = Math.max(0, this.cardMounts - 1);
    this.ensureTimer();
  },

  onOpen() {
    this.panelMounts += 1;
    const generation = ++this._panelGeneration;
    this.loadDashboard(generation);
    this.loadHeatmap();
    this.ensureTimer();
  },

  cleanup() {
    this.panelMounts = Math.max(0, this.panelMounts - 1);
    this._panelGeneration += 1;
    this._panelRequest += 1;
    this._heatRequest += 1;
    this.ensureTimer();
  },

  ensureTimer() {
    const needed = this.cardMounts > 0 || this.panelMounts > 0;
    if (needed && !this._timer) {
      this._timer = setInterval(() => this.refreshVisible(), 60000);
    } else if (!needed && this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
  },

  refreshVisible() {
    if (this.cardMounts) this.loadToday(true);
    if (this.panelMounts) {
      this.loadDashboard(this._panelGeneration, true);
      this.loadHeatmap(true);
    }
  },

  scheduleRefresh(revision = 0) {
    if (revision && revision <= this._lastRevision) return;
    if (revision) this._lastRevision = revision;
    clearTimeout(this._refreshTimer);
    this._refreshTimer = setTimeout(() => this.refreshVisible(), 500);
  },

  timezone() {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  },

  async loadToday(silent = false) {
    const request = ++this._cardRequest;
    if (!silent) this.loadingCard = true;
    try {
      const result = await callJsonApi(API, { action: "today", timezone: this.timezone() });
      if (request !== this._cardRequest) return;
      if (!result?.ok) throw new Error(result?.error || "Daily values could not be loaded.");
      this.today = result;
    } catch (error) {
      if (!silent && request === this._cardRequest) this.notifyError(error, "Daily values could not be loaded.");
    } finally {
      if (request === this._cardRequest) this.loadingCard = false;
    }
  },

  filters(includeDay = true) {
    const filters = {
      period: this.period,
      timezone: this.timezone(),
      start: this.start,
      end: this.end,
      provider: this.provider,
      model: this.model,
    };
    if (includeDay && this.selectedDate) filters.selected_date = this.selectedDate;
    return filters;
  },

  async loadDashboard(generation = this._panelGeneration, silent = false) {
    if (!this.panelMounts) return;
    const request = ++this._panelRequest;
    if (!silent) this.loadingPanel = true;
    try {
      const result = await callJsonApi(API, { action: "dashboard", filters: this.filters() });
      if (generation !== this._panelGeneration || request !== this._panelRequest || !this.panelMounts) return;
      if (!result?.ok) throw new Error(result?.error || "Analysis could not be loaded.");
      this.dashboard = result;
      this.start = result.range.start;
      this.end = result.range.end;
    } catch (error) {
      if (generation === this._panelGeneration && request === this._panelRequest && !silent) this.notifyError(error, "Analysis could not be loaded.");
    } finally {
      if (request === this._panelRequest) this.loadingPanel = false;
    }
  },

  async loadHeatmap(silent = false) {
    if (!this.panelMounts) return;
    const generation = this._panelGeneration;
    const request = ++this._heatRequest;
    const year = Number(this.heatmap.year);
    if (!silent) this.loadingHeatmap = true;
    try {
      const result = await callJsonApi(API, { action: "heatmap", year, timezone: this.timezone(), filters: { provider: this.provider, model: this.model } });
      if (generation !== this._panelGeneration || request !== this._heatRequest || !this.panelMounts) return;
      if (!result?.ok) throw new Error(result?.error || "History could not be loaded.");
      this.heatmap = result;
      if (!silent) this.scrollHeatmapToToday();
    } catch (error) {
      if (!silent && generation === this._panelGeneration && request === this._heatRequest) this.notifyError(error, "History could not be loaded.");
    } finally {
      if (request === this._heatRequest) this.loadingHeatmap = false;
    }
  },

  scrollHeatmapToToday() {
    setTimeout(() => {
      const container = document.querySelector(".tt-heatmap-scroll");
      if (!container) return;
      const week = container.querySelector(".tt-week.current");
      if (!week) return;
      const maxScroll = container.scrollWidth - container.clientWidth;
      const padRight = parseFloat(getComputedStyle(container).paddingRight) || 0;
      const aligned = container.scrollLeft + (week.getBoundingClientRect().right - (container.getBoundingClientRect().right - padRight));
      // Near year end (from ~December) scroll fully to right, otherwise week right-aligned
      const target = maxScroll - aligned <= 5 * 17 ? maxScroll : Math.max(0, aligned);
      container.scrollTo({ left: target, behavior: "smooth" });
    }, 120);
  },

  onHeatmapWheel(event) {
    const container = event.currentTarget;
    if (!container || container.scrollWidth <= container.clientWidth) return;
    if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
    event.preventDefault();
    const factor = event.deltaMode === 1 ? 33 : 1;
    container.scrollLeft += event.deltaY * factor;
  },

  async changePeriod(value) {
    this.period = value;
    this.selectedDate = "";
    if (value === "custom" && (!this.start || !this.end)) {
      this.start = localDate();
      this.end = localDate();
    }
    if (value !== "custom") await this.loadDashboard(this._panelGeneration);
  },

  async applyFilters() {
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  async clearFilters() {
    this.period = "today";
    this.provider = "";
    this.model = "";
    this.start = localDate();
    this.end = localDate();
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  async clearDay() {
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  openDashboard() {
    openModal(MODAL);
  },

  closeDashboard() {
    closeModal();
  },

  notifyError(error, fallback) {
    toastFrontendError(errorMessage(error, fallback), "Token Tracking").catch(() => {});
  },

  async loadDashboard(generation = this._panelGeneration, silent = false) {
    if (!this.panelMounts) return;
    const request = ++this._panelRequest;
    if (!silent) this.loadingPanel = true;
    try {
      const result = await callJsonApi(API, { action: "dashboard", filters: this.filters() });
      if (generation !== this._panelGeneration || request !== this._panelRequest || !this.panelMounts) return;
      if (!result?.ok) throw new Error(result?.error || "Analysis could not be loaded.");
      this.dashboard = result;
      this.start = result.range.start;
      this.end = result.range.end;
    } catch (error) {
      if (generation === this._panelGeneration && request === this._panelRequest && !silent) this.notifyError(error, "Analysis could not be loaded.");
    } finally {
      if (request === this._panelRequest) this.loadingPanel = false;
    }
  },

  async loadHeatmap(silent = false) {
    if (!this.panelMounts) return;
    const generation = this._panelGeneration;
    const request = ++this._heatRequest;
    const year = Number(this.heatmap.year);
    if (!silent) this.loadingHeatmap = true;
    try {
      const result = await callJsonApi(API, { action: "heatmap", year, timezone: this.timezone(), filters: { provider: this.provider, model: this.model } });
      if (generation !== this._panelGeneration || request !== this._heatRequest || !this.panelMounts) return;
      if (!result?.ok) throw new Error(result?.error || "History could not be loaded.");
      this.heatmap = result;
      if (!silent) this.scrollHeatmapToToday();
    } catch (error) {
      if (!silent && generation === this._panelGeneration && request === this._heatRequest) this.notifyError(error, "History could not be loaded.");
    } finally {
      if (request === this._heatRequest) this.loadingHeatmap = false;
    }
  },

  scrollHeatmapToToday() {
    setTimeout(() => {
      const container = document.querySelector(".tt-heatmap-scroll");
      if (!container) return;
      const week = container.querySelector(".tt-week.current");
      if (!week) return;
      const maxScroll = container.scrollWidth - container.clientWidth;
      const padRight = parseFloat(getComputedStyle(container).paddingRight) || 0;
      const aligned = container.scrollLeft + (week.getBoundingClientRect().right - (container.getBoundingClientRect().right - padRight));
      // Near year end (from ~December) scroll fully to right, otherwise week right-aligned
      const target = maxScroll - aligned <= 5 * 17 ? maxScroll : Math.max(0, aligned);
      container.scrollTo({ left: target, behavior: "smooth" });
    }, 120);
  },

  onHeatmapWheel(event) {
    const container = event.currentTarget;
    if (!container || container.scrollWidth <= container.clientWidth) return;
    if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
    event.preventDefault();
    const factor = event.deltaMode === 1 ? 33 : 1;
    container.scrollLeft += event.deltaY * factor;
  },

  async changePeriod(value) {
    this.period = value;
    this.selectedDate = "";
    if (value === "custom" && (!this.start || !this.end)) {
      this.start = localDate();
      this.end = localDate();
    }
    if (value !== "custom") await this.loadDashboard(this._panelGeneration);
  },

  async applyFilters() {
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  async clearFilters() {
    this.period = "today";
    this.provider = "";
    this.model = "";
    this.start = localDate();
    this.end = localDate();
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  async clearDay() {
    this.selectedDate = "";
    await this.loadDashboard(this._panelGeneration);
    await this.loadHeatmap();
  },

  notifyError(error, fallback) {
    toastFrontendError(errorMessage(error, fallback), "Token Tracking").catch(() => {});
  },

  format(value) {
    return new Intl.NumberFormat("en-US").format(Number(value || 0));
  },

  formatCompact(value) {
    const number = Number(value || 0);
    if (number >= 1000000) {
      const compact = Math.floor(number / 10000) / 100;
      return `${new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(compact)}M`;
    }
    return this.format(number);
  },

  formatDate(value) {
    if (!value) return "–";
    const parsed = new Date(value.includes("T") ? value : `${value}T12:00:00`);
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleDateString("en-US");
  },

  monthLabel(iso) {
    return new Intl.DateTimeFormat("en-US", { month: "short", timeZone: "UTC" }).format(new Date(`${iso}T00:00:00Z`));
  },

  dayTitle(day) {
    if (day.outside) return "";
    return `${this.formatDate(day.date)}: ${this.format(day.total_tokens)} new tokens · ${this.format(day.processed_tokens)} processed · ${day.calls || 0} calls`;
  },

  donutColor(index) {
    const palette = [
      "var(--color-highlight)",
      "#e8a33d",
      "#3fb27f",
      "#e35d8f",
      "#9b6ef3",
    ];
    return palette[index % palette.length];
  },

  donutSegments() {
    const source = this.dashboard.breakdown || [];
    const merged = new Map();
    for (const item of source) {
      const key = item.model || "__unknown__";
      const acc = merged.get(key) || { model: item.model || "", calls: 0, total_tokens: 0 };
      acc.calls += item.calls || 0;
      acc.total_tokens += item.total_tokens || 0;
      merged.set(key, acc);
    }
    const models = Array.from(merged.values()).sort((a, b) => b.total_tokens - a.total_tokens || a.model.localeCompare(b.model));
    const total = models.reduce((sum, item) => sum + (item.total_tokens || 0), 0);
    if (!total) return [];
    const entries = models.slice(0, 5).map((item) => ({ ...item, rest: false }));
    const rest = models.slice(5);
    if (rest.length) {
      entries.push({
        model: "",
        calls: rest.reduce((sum, item) => sum + (item.calls || 0), 0),
        total_tokens: rest.reduce((sum, item) => sum + (item.total_tokens || 0), 0),
        rest: true,
      });
    }
    let consumed = 0;
    return entries.map((item, index) => {
      const fraction = (item.total_tokens || 0) / total;
      const percent = fraction >= 0.01 ? `${Math.round(fraction * 100)}%` : `${(fraction * 100).toFixed(1).replace(".", ",")}%`;
      const segment = {
        key: item.rest ? "__rest__" : `m:${item.model || "__unknown__"}`,
        label: item.rest ? "Others" : (item.model || "Unknown"),
        color: item.rest ? "#7a8494" : this.donutColor(index),
        from: (consumed * 100).toFixed(2),
        to: ((consumed + fraction) * 100).toFixed(2),
        percent,
      };
      consumed += fraction;
      return segment;
    });
  },

  donutGradient() {
    const segments = this.donutSegments();
    if (!segments.length) return "";
    const stops = segments.map((seg) => `${seg.color} ${seg.from}% ${seg.to}%`).join(", ");
    return `conic-gradient(from 0deg, ${stops})`;
  },

  todayDate() {
    return localDate();
  },

  heatmapGrid() {
    const year = Number(this.heatmap.year || new Date().getFullYear());
    const first = new Date(Date.UTC(year, 0, 1));
    const start = new Date(first);
    start.setUTCDate(first.getUTCDate() - ((first.getUTCDay() + 6) % 7));
    const last = new Date(Date.UTC(year, 11, 31));
    const values = new Map((this.heatmap.days || []).map((day) => [day.date, day]));
    const weeks = [];
    let current = new Date(start);
    while (current <= last || ((current.getUTCDay() + 6) % 7) !== 0) {
      const days = [];
      for (let weekday = 0; weekday < 7; weekday += 1) {
        const iso = `${current.getUTCFullYear()}-${String(current.getUTCMonth() + 1).padStart(2, "0")}-${String(current.getUTCDate()).padStart(2, "0")}`;
        const day = values.get(iso) || { date: iso, level: 0, total_tokens: 0, calls: 0 };
        days.push({ ...day, outside: current.getUTCFullYear() !== year, today: iso === this.todayDate() });
        current.setUTCDate(current.getUTCDate() + 1);
      }
      weeks.push({ month: days[0].date.slice(5, 7), monthLabel: this.monthLabel(days[0].date), days, current: days.some((day) => day.date === this.todayDate()) });
    }
    return weeks;
  },

  monthLabel(iso) {
    return new Intl.DateTimeFormat("en-US", { month: "short", timeZone: "UTC" }).format(new Date(`${iso}T00:00:00Z`));
  },

  dayTitle(day) {
    if (day.outside) return "";
    return `${this.formatDate(day.date)}: ${this.format(day.total_tokens)} new tokens · ${this.format(day.processed_tokens)} processed · ${day.calls || 0} calls`;
  },

  donutColor(index) {
    const palette = [
      "var(--color-highlight)",
      "#e8a33d",
      "#3fb27f",
      "#e35d8f",
      "#9b6ef3",
    ];
    return palette[index % palette.length];
  },

  donutSegments() {
    const source = this.dashboard.breakdown || [];
    const merged = new Map();
    for (const item of source) {
      const key = item.model || "__unknown__";
      const acc = merged.get(key) || { model: item.model || "", calls: 0, total_tokens: 0 };
      acc.calls += item.calls || 0;
      acc.total_tokens += item.total_tokens || 0;
      merged.set(key, acc);
    }
    const models = Array.from(merged.values()).sort((a, b) => b.total_tokens - a.total_tokens || a.model.localeCompare(b.model));
    const total = models.reduce((sum, item) => sum + (item.total_tokens || 0), 0);
    if (!total) return [];
    const entries = models.slice(0, 5).map((item) => ({ ...item, rest: false }));
    const rest = models.slice(5);
    if (rest.length) {
      entries.push({
        model: "",
        calls: rest.reduce((sum, item) => sum + (item.calls || 0), 0),
        total_tokens: rest.reduce((sum, item) => sum + (item.total_tokens || 0), 0),
        rest: true,
      });
    }
    let consumed = 0;
    return entries.map((item, index) => {
      const fraction = (item.total_tokens || 0) / total;
      const percent = fraction >= 0.01 ? `${Math.round(fraction * 100)}%` : `${(fraction * 100).toFixed(1).replace(".", ",")}%`;
      const segment = {
        key: item.rest ? "__rest__" : `m:${item.model || "__unknown__"}`,
        label: item.rest ? "Others" : (item.model || "Unknown"),
        color: item.rest ? "#7a8494" : this.donutColor(index),
        from: (consumed * 100).toFixed(2),
        to: ((consumed + fraction) * 100).toFixed(2),
        percent,
      };
      consumed += fraction;
      return segment;
    });
  },

  donutGradient() {
    const segments = this.donutSegments();
    if (!segments.length) return "";
    const stops = segments.map((seg) => `${seg.color} ${seg.from}% ${seg.to}%`).join(", ");
    return `conic-gradient(from 0deg, ${stops})`;
  },

  todayDate() {
    return localDate();
  },

  format(value) {
    return new Intl.NumberFormat("en-US").format(Number(value || 0));
  },

  formatCompact(value) {
    const number = Number(value || 0);
    if (number >= 1000000) {
      const compact = Math.floor(number / 10000) / 100;
      return `${new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(compact)}M`;
    }
    return this.format(number);
  },

  formatDate(value) {
    if (!value) return "–";
    const parsed = new Date(value.includes("T") ? value : `${value}T12:00:00`);
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleDateString("en-US");
  },
});
