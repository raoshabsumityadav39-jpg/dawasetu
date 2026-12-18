/**
 * Lightweight API client for the DawaSetu FastAPI backend.
 * Reads the backend origin from VITE_API_URL (falling back to http://localhost:8000 in dev).
 * Supports isolated 'demo' and 'live' workspaces via X-Workspace + Bearer token auth.
 */

const RAW_API_URL = (
  import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")
)
  .trim()
  .replace(/\/+$/, "");

const API_BASE = RAW_API_URL.endsWith("/api") ? RAW_API_URL : `${RAW_API_URL}/api`;

const TOKEN_STORAGE_KEY = "dawasetu_live_token";
const WORKSPACE_STORAGE_KEY = "dawasetu_workspace";

let currentWorkspace = (() => {
  try {
    const saved = window.sessionStorage.getItem(WORKSPACE_STORAGE_KEY);
    return saved === "live" ? "live" : "demo";
  } catch {
    return "demo";
  }
})();

let currentLiveToken = (() => {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
})();

export function getWorkspace() {
  return currentWorkspace;
}

export function setWorkspace(ws) {
  currentWorkspace = ws === "live" ? "live" : "demo";
  try {
    window.sessionStorage.setItem(WORKSPACE_STORAGE_KEY, currentWorkspace);
  } catch {
    // ignore storage errors
  }
}

export function getLiveToken() {
  return currentLiveToken;
}

export function setLiveToken(token) {
  currentLiveToken = token || "";
  try {
    if (currentLiveToken) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, currentLiveToken);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function clearLiveToken() {
  setLiveToken("");
}

async function request(path, options = {}, { workspaceOverride = null, skipAuth = false } = {}) {
  const ws = workspaceOverride || currentWorkspace;
  const headers = new Headers(options.headers || {});
  headers.set("X-Workspace", ws);
  if (!skipAuth && ws === "live" && currentLiveToken) {
    headers.set("Authorization", `Bearer ${currentLiveToken}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const message = typeof data === "object" && data?.detail ? data.detail : `Request failed (${res.status})`;
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  // Health & Live Auth
  getHealth: (ws = null) => request("/health", {}, { workspaceOverride: ws }),
  getLiveAccounts: () => request("/live/accounts", {}, { workspaceOverride: "demo", skipAuth: true }),
  liveLogin: (account, pin) =>
    request(
      "/live/login",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account, pin }),
      },
      { workspaceOverride: "live", skipAuth: true }
    ),
  liveMe: () => request("/live/me", {}, { workspaceOverride: "live" }),
  liveLogout: () => request("/live/logout", { method: "POST" }, { workspaceOverride: "live" }),

  // Live Officer Settings & Audit Log
  getLiveSettings: () => request("/live/settings", {}, { workspaceOverride: "live" }),
  updateLiveFacility: (facilityId, payload) =>
    request(
      `/live/facilities/${encodeURIComponent(facilityId)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      { workspaceOverride: "live" }
    ),
  updateLiveDistance: (manualDistanceKm) =>
    request(
      "/live/distance",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ manual_distance_km: manualDistanceKm }),
      },
      { workspaceOverride: "live" }
    ),
  getAuditLogs: (limit = 100) => request(`/audit-logs?limit=${limit}`),

  // Core Workspace-Scoped Endpoints
  getMeta: () => request("/meta"),
  getDashboard: (surgeLevel) => request(`/dashboard?surge_level=${encodeURIComponent(surgeLevel)}`),
  getTransfers: (surgeLevel) => request(`/transfers?surge_level=${encodeURIComponent(surgeLevel)}`),
  decideSuggestion: (payload) =>
    request("/transfers/decide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  updateTransferStatus: (transferId, status) =>
    request(`/transfers/${transferId}/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    }),
  verifyStock: (facilityId, medicineId = null) =>
    request("/stock/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ facility_id: facilityId, medicine_id: medicineId }),
    }),
  createStockEntry: (payload) =>
    request("/stock/entry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadStockCsv: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/stock/upload-csv", { method: "POST", body: form });
  },
  getSampleCsvUrl: (ws = "demo") => `${API_BASE}/stock/sample-csv?workspace=${encodeURIComponent(ws)}`,
  sampleCsvUrl: `${API_BASE}/stock/sample-csv`,

  // Cold-start Estimated Daily Use (Live)
  getEstimatedDemand: () => request("/estimated-demand"),
  setEstimatedDemand: (payload) =>
    request("/estimated-demand", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  // Legacy Demo District Setup & Daily Consumption
  startLiveMode: (districtName) =>
    request("/mode/start-live", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ district_name: districtName }),
    }),
  upsertFacility: (payload) =>
    request("/facilities", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadFacilitiesCsv: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/facilities/upload-csv", { method: "POST", body: form });
  },
  facilitiesSampleCsvUrl: `${API_BASE}/facilities/sample-csv`,
  logConsumption: (payload) =>
    request("/consumption/entry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadConsumptionCsv: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/consumption/upload-csv", { method: "POST", body: form });
  },
  getConsumptionSampleCsvUrl: (ws = "demo") =>
    `${API_BASE}/consumption/sample-csv?workspace=${encodeURIComponent(ws)}`,
  consumptionSampleCsvUrl: `${API_BASE}/consumption/sample-csv`,

  getExpiryClaims: () => request("/expiry-claims"),
  updateClaimStatus: (batchId, status) =>
    request(`/claims/${encodeURIComponent(batchId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    }),
  getImpact: (surgeLevel) => request(`/impact?surge_level=${encodeURIComponent(surgeLevel)}`),
  resetDemoData: () => request("/demo/reset", { method: "POST" }, { workspaceOverride: "demo", skipAuth: true }),
  resetSampleData: () => request("/demo/reset", { method: "POST" }, { workspaceOverride: "demo", skipAuth: true }),
};

/** Format Indian Rupees cleanly (e.g., ₹1,28,146). */
export function formatINR(amount) {
  const num = Number(amount || 0);
  return `₹${Math.round(num).toLocaleString("en-IN")}`;
}

export function formatNum(num) {
  return Number(num || 0).toLocaleString("en-IN");
}
