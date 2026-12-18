/**
 * Lightweight API client for the DawaSetu FastAPI backend.
 * Reads the backend origin from VITE_API_URL (falling back to http://localhost:8000 in dev).
 */

const RAW_API_URL = (
  import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")
)
  .trim()
  .replace(/\/+$/, "");

const API_BASE = RAW_API_URL.endsWith("/api") ? RAW_API_URL : `${RAW_API_URL}/api`;

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, options);
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const message = typeof data === "object" && data?.detail ? data.detail : `Request failed (${res.status})`;
    throw new Error(message);
  }
  return data;
}

export const api = {
  getHealth: () => request("/health"),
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
  sampleCsvUrl: `${API_BASE}/stock/sample-csv`,

  // Real-world Live Mode: District facilities & daily consumption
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
  consumptionSampleCsvUrl: `${API_BASE}/consumption/sample-csv`,

  getExpiryClaims: () => request("/expiry-claims"),
  updateClaimStatus: (batchId, status) =>
    request(`/claims/${encodeURIComponent(batchId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    }),
  getImpact: (surgeLevel) => request(`/impact?surge_level=${encodeURIComponent(surgeLevel)}`),
  resetDemoData: () => request("/demo/reset", { method: "POST" }),
  resetSampleData: () => request("/demo/reset", { method: "POST" }),
};

/** Format Indian Rupees cleanly (e.g., ₹1,28,146). */
export function formatINR(amount) {
  const num = Number(amount || 0);
  return `₹${Math.round(num).toLocaleString("en-IN")}`;
}

export function formatNum(num) {
  return Number(num || 0).toLocaleString("en-IN");
}
