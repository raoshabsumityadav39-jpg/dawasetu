import React, { useEffect, useState } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer } from "react-leaflet";
import {
  AlertTriangle,
  Building2,
  CheckCircle2,
  Clock,
  List,
  Map as MapIcon,
  PackageX,
  RefreshCw,
} from "lucide-react";
import { api, formatINR, formatNum } from "../api";
import { EstimatedBadge, LivePrivacyBanner, SampleDataBadge, SurgeSlider } from "../components/SampleBadge";

const STATUS_META = {
  red: {
    label: "Shortage (<14d)",
    color: "#dc2626",
    fill: "#ef4444",
    badge: "bg-red-100 text-red-800 border-red-200",
    dot: "bg-red-600",
  },
  orange: {
    label: "Expiry risk",
    color: "#c2410c",
    fill: "#f97316",
    badge: "bg-orange-100 text-orange-800 border-orange-200",
    dot: "bg-orange-500",
  },
  green: {
    label: "OK",
    color: "#15803d",
    fill: "#22c55e",
    badge: "bg-emerald-100 text-emerald-800 border-emerald-200",
    dot: "bg-emerald-600",
  },
  warehouse: {
    label: "District Warehouse",
    color: "#312e81",
    fill: "#4f46e5",
    badge: "bg-indigo-100 text-indigo-800 border-indigo-200",
    dot: "bg-indigo-600",
  },
};

export default function DashboardPage({
  workspace = "demo",
  liveUser = null,
  isSampleData = true,
  surgeLevel,
  onSurgeChange,
  refreshKey,
  onNotify,
  onDataChanged,
  onOpenSetup,
  onOpenStockTab,
}) {
  const isLive = workspace === "live";
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [viewMode, setViewMode] = useState("map"); // "map" | "list"
  const [selectedId, setSelectedId] = useState(null);
  const [verifyingKey, setVerifyingKey] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api
      .getDashboard(surgeLevel)
      .then((res) => {
        if (!active) return;
        setData(res);
        setSelectedId((prev) => {
          if (prev && res.facilities.some((f) => f.id === prev)) return prev;
          return res.facilities.find((f) => f.status === "red")?.id || res.facilities[0]?.id || null;
        });
      })
      .catch((err) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [workspace, surgeLevel, refreshKey]);

  const handleConfirmCount = async (facilityId, medicineId, facilityName, medicineName) => {
    const key = `${facilityId}-${medicineId}`;
    setVerifyingKey(key);
    try {
      await api.verifyStock(facilityId, medicineId);
      onNotify(`Confirmed physical stock count for ${facilityName} (${medicineName}).`);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setVerifyingKey("");
    }
  };

  const selectedFacility = data?.facilities?.find((f) => f.id === selectedId) || null;
  const summary = data?.summary;

  return (
    <div className="space-y-5">
      {/* Screen Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-bold text-slate-900">
              {isLive ? "Live Pilot Supply Dashboard" : "District Supply Dashboard"}
            </h1>
            <SampleDataBadge workspace={workspace} isSample={isSampleData} />
            {data?.has_estimated_demand && <EstimatedBadge label="Includes Estimated Demand" />}
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            {isLive
              ? `2-PHC pilot workspace${
                  data?.active_distance_km !== null && data?.active_distance_km !== undefined
                    ? ` • Distance: ${data.active_distance_km} km${data.manual_distance_km !== null ? " (manual)" : ""}`
                    : ""
                }${liveUser?.role === "phc" ? " • Viewing your PHC" : " • Officer view (both PHCs)"}`
              : `Real demand estimated from 60-day consumption (excluding stockout days) across ${
                  data?.district_name || "your district"
                }.`}
          </p>
        </div>

        {/* Map / List Fallback Switcher */}
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setViewMode("map")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition ${
              viewMode === "map" ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <MapIcon className="h-4 w-4" />
            Map View
          </button>
          <button
            type="button"
            onClick={() => setViewMode("list")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition ${
              viewMode === "list" ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <List className="h-4 w-4" />
            List Fallback
          </button>
        </div>
      </div>

      {isLive && <LivePrivacyBanner />}

      {/* First-Time Pilot Guide (Live Workspace) */}
      {isLive && data && (
        <div className="rounded-xl border border-teal-200 bg-white p-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-slate-900">Live Pilot First-Time Guide</h2>
              <p className="text-xs text-slate-600">
                Complete these 3 steps to get shortage alerts, expiry risk, and safe transfer suggestions right away.
              </p>
            </div>
            {data.pilot_guide?.has_stock && data.pilot_guide?.has_estimate && data.pilot_guide?.has_issued_today && (
              <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-800">
                All 3 steps started
              </span>
            )}
          </div>
          <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
            {[
              {
                num: 1,
                done: Boolean(data.pilot_guide?.has_stock),
                title: "Add stock",
                desc: "Enter current medicine batches & expiry dates (unit price optional).",
                cta: "Add stock",
                tab: "stock",
              },
              {
                num: 2,
                done: Boolean(data.pilot_guide?.has_estimate),
                title: "Enter estimated daily use",
                desc: 'Used until 14 real days are logged; results are labeled "Estimated".',
                cta: "Set estimate",
                tab: "estimated",
              },
              {
                num: 3,
                done: Boolean(data.pilot_guide?.has_issued_today),
                title: 'Log daily "issued today"',
                desc: "Record daily issues (or stockouts). Switches to real demand at 14 days.",
                cta: "Log issued today",
                tab: "consumption",
              },
            ].map((step) => (
              <div
                key={step.num}
                className={`flex flex-col justify-between rounded-lg border p-3 ${
                  step.done ? "border-emerald-200 bg-emerald-50/50" : "border-slate-200 bg-slate-50/70"
                }`}
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-slate-900">
                      Step {step.num}: {step.title}
                    </span>
                    {step.done && <CheckCircle2 className="h-4 w-4 text-emerald-600" />}
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{step.desc}</p>
                </div>
                {onOpenStockTab && (
                  <button
                    type="button"
                    onClick={() => onOpenStockTab(step.tab)}
                    className="mt-2.5 self-start rounded-md bg-teal-700 px-2.5 py-1 text-xs font-semibold text-white hover:bg-teal-800"
                  >
                    {step.cta}
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Surge Slider */}
      <SurgeSlider surgeLevel={surgeLevel} onChange={onSurgeChange} />

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          Failed to load dashboard: {error}
        </div>
      )}

      {/* KPI Cards */}
      {summary && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <div className="rounded-xl border border-red-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-medium text-red-700">
              <span>PHCs in Shortage</span>
              <AlertTriangle className="h-4 w-4" />
            </div>
            <div className="mt-1.5 text-2xl font-bold text-slate-900">
              {summary.red_phcs} <span className="text-sm font-normal text-slate-500">/ {summary.total_phcs}</span>
            </div>
            <div className="mt-0.5 text-xs text-slate-500">{summary.shortage_count} medicine shortages (&lt;14d)</div>
          </div>

          <div className="rounded-xl border border-orange-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-medium text-orange-700">
              <span>Expiry Risk PHCs</span>
              <Clock className="h-4 w-4" />
            </div>
            <div className="mt-1.5 text-2xl font-bold text-slate-900">{summary.orange_phcs}</div>
            <div className="mt-0.5 text-xs text-slate-500">{formatNum(summary.units_at_expiry_risk)} units at risk</div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-medium text-slate-600">
              <span>Value at Risk</span>
              <span className="font-bold text-orange-600">₹</span>
            </div>
            <div className="mt-1.5 text-2xl font-bold text-slate-900">{formatINR(summary.value_at_risk_inr)}</div>
            <div className="mt-0.5 text-xs text-slate-500">Usable stock expiring unused</div>
          </div>

          <div className="rounded-xl border border-emerald-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-medium text-emerald-700">
              <span>Healthy PHCs</span>
              <CheckCircle2 className="h-4 w-4" />
            </div>
            <div className="mt-1.5 text-2xl font-bold text-slate-900">{summary.green_phcs}</div>
            <div className="mt-0.5 text-xs text-slate-500">Adequate cover &amp; 0 risk</div>
          </div>

          <div className="col-span-2 rounded-xl border border-amber-200 bg-white p-4 shadow-sm lg:col-span-1">
            <div className="flex items-center justify-between text-xs font-medium text-amber-800">
              <span>Needs Count / Quarantine</span>
              <PackageX className="h-4 w-4" />
            </div>
            <div className="mt-1.5 text-2xl font-bold text-slate-900">
              {summary.needs_count_items}{" "}
              <span className="text-sm font-normal text-slate-500">stale</span>
            </div>
            <div className="mt-0.5 text-xs text-slate-500">
              {formatNum(summary.quarantined_units)} expired quarantined
            </div>
          </div>
        </div>
      )}

      {/* Map / List + Facility Detail Split */}
      {loading && !data ? (
        <div className="flex h-80 items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
          <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> Loading district network...
        </div>
      ) : data && data.facilities.length === 0 ? (
        <div className="rounded-xl border border-teal-200 bg-white p-10 text-center shadow-sm">
          <Building2 className="mx-auto h-10 w-10 text-teal-700" />
          <h2 className="mt-3 text-lg font-bold text-slate-900">
            Live District Ready: {data.district_name}
          </h2>
          <p className="mx-auto mt-1 max-w-md text-sm text-slate-600">
            No warehouses or PHCs have been added yet. Upload your district facilities CSV (or add them manually) to populate the map and start tracking real medicine supply.
          </p>
          {onOpenSetup && (
            <button
              type="button"
              onClick={onOpenSetup}
              className="mt-4 rounded-lg bg-teal-700 px-5 py-2.5 text-sm font-semibold text-white hover:bg-teal-800"
            >
              Open District &amp; Facilities Setup
            </button>
          )}
        </div>
      ) : (
        data && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Left: Map or List Fallback */}
            <div className="lg:col-span-7">
              {viewMode === "map" ? (
                <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5 text-xs">
                    <span className="font-semibold text-slate-700">{data.district_name}</span>
                    <div className="flex flex-wrap items-center gap-3 text-slate-600">
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-full bg-red-600" /> Shortage
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-full bg-orange-500" /> Expiry Risk
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" /> OK
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-full bg-indigo-600" /> Warehouse
                      </span>
                    </div>
                  </div>
                  <div className="h-[430px] w-full">
                    <MapContainer
                      key={`${data.district_name}-${data.center.lat}-${data.center.lon}`}
                      center={[data.center.lat, data.center.lon]}
                      zoom={10}
                      scrollWheelZoom={true}
                      className="h-full w-full"
                    >
                      <TileLayer
                        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
                        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                      />
                      {data.facilities.map((fac) => {
                        const meta = STATUS_META[fac.status] || STATUS_META.green;
                        const isSelected = fac.id === selectedId;
                        return (
                          <CircleMarker
                            key={fac.id}
                            center={[fac.lat, fac.lon]}
                            radius={fac.type === "warehouse" ? 13 : isSelected ? 12 : 9}
                            pathOptions={{
                              color: isSelected ? "#0f172a" : meta.color,
                              weight: isSelected ? 3 : 2,
                              fillColor: meta.fill,
                              fillOpacity: 0.85,
                            }}
                            eventHandlers={{
                              click: () => setSelectedId(fac.id),
                            }}
                          >
                            <Popup>
                              <div className="min-w-[180px] text-xs">
                                <div className="font-bold text-slate-900">{fac.name}</div>
                                <div className="text-slate-500">Block: {fac.block}</div>
                                <div className="mt-1.5 space-y-0.5">
                                  <div>
                                    Status: <strong>{meta.label}</strong>
                                  </div>
                                  {fac.type === "phc" && (
                                    <div>Shortages: {fac.shortage_count} medicines</div>
                                  )}
                                  <div>At-risk units: {formatNum(fac.units_at_expiry_risk)}</div>
                                  <div>Value at risk: {formatINR(fac.value_at_risk_inr)}</div>
                                  {fac.needs_count_items > 0 && (
                                    <div className="font-semibold text-amber-700">
                                      ⚠ {fac.needs_count_items} item(s) need stock count
                                    </div>
                                  )}
                                </div>
                              </div>
                            </Popup>
                          </CircleMarker>
                        );
                      })}
                    </MapContainer>
                  </div>
                  <div className="border-t border-slate-100 bg-slate-50 px-4 py-2 text-xs text-slate-500">
                    Click any facility marker to inspect batch cover &amp; FEFO risk. If map tiles are unavailable offline, switch to{" "}
                    <button
                      type="button"
                      onClick={() => setViewMode("list")}
                      className="font-semibold text-teal-700 underline"
                    >
                      List Fallback
                    </button>
                    .
                  </div>
                </div>
              ) : (
                /* List View Fallback */
                <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
                  <div className="border-b border-slate-100 px-4 py-3">
                    <h2 className="text-sm font-semibold text-slate-900">All District Facilities (List View)</h2>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {data.facilities.map((fac) => {
                      const meta = STATUS_META[fac.status] || STATUS_META.green;
                      const isSelected = fac.id === selectedId;
                      return (
                        <button
                          key={fac.id}
                          type="button"
                          onClick={() => setSelectedId(fac.id)}
                          className={`flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-slate-50 ${
                            isSelected ? "bg-teal-50/60" : ""
                          }`}
                        >
                          <div>
                            <div className="flex items-center gap-2">
                              <span className={`h-2.5 w-2.5 rounded-full ${meta.dot}`} />
                              <span className="font-semibold text-slate-900">{fac.name}</span>
                              <span className="text-xs text-slate-400">({fac.id})</span>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                              <span>Block: {fac.block}</span>
                              <span>•</span>
                              <span>Shortages: {fac.shortage_count}</span>
                              <span>•</span>
                              <span>At risk: {formatNum(fac.units_at_expiry_risk)} ({formatINR(fac.value_at_risk_inr)})</span>
                            </div>
                          </div>
                          <div className="flex flex-col items-end gap-1">
                            <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${meta.badge}`}>
                              {meta.label}
                            </span>
                            {fac.needs_count_items > 0 && (
                              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800">
                                Needs count ({fac.needs_count_items})
                              </span>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* Right: Selected Facility Stock Breakdown */}
            <div className="lg:col-span-5">
              {selectedFacility ? (
                <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
                  <div className="border-b border-slate-100 p-4">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <Building2 className="h-4 w-4 text-teal-700" />
                          <h2 className="text-base font-bold text-slate-900">{selectedFacility.name}</h2>
                        </div>
                        <p className="mt-0.5 text-xs text-slate-500">
                          {selectedFacility.id} • Block: {selectedFacility.block} • Coords:{" "}
                          {selectedFacility.lat.toFixed(3)}, {selectedFacility.lon.toFixed(3)}
                        </p>
                      </div>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                          (STATUS_META[selectedFacility.status] || STATUS_META.green).badge
                        }`}
                      >
                        {(STATUS_META[selectedFacility.status] || STATUS_META.green).label}
                      </span>
                    </div>
                  </div>

                    <div className="max-h-[415px] divide-y divide-slate-100 overflow-y-auto">
                    {isLive && selectedFacility.usable_stock_total === 0 && (
                      <div className="bg-slate-50 px-4 py-3 text-xs text-slate-600">
                        No stock batches entered for <strong>{selectedFacility.name}</strong> yet. Use{" "}
                        <button
                          type="button"
                          onClick={() => onOpenStockTab && onOpenStockTab("stock")}
                          className="font-semibold text-teal-700 underline"
                        >
                          Stock &amp; Data
                        </button>{" "}
                        to add your first batch and estimated daily use.
                      </div>
                    )}
                    {selectedFacility.medicines.map((m) => (
                      <div key={m.medicine_id} className="p-3.5 text-sm">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900">
                            <span>{m.medicine_name}</span>
                            {m.is_estimated && <EstimatedBadge />}
                          </div>
                          <div className="flex items-center gap-1.5">
                            {m.is_shortage && (
                              <span className="rounded bg-red-100 px-2 py-0.5 text-xs font-semibold text-red-800">
                                Shortage ({m.days_of_cover?.toFixed(1)}d)
                              </span>
                            )}
                            {m.units_at_expiry_risk > 0 && (
                              <span className="rounded bg-orange-100 px-2 py-0.5 text-xs font-semibold text-orange-800">
                                {formatNum(m.units_at_expiry_risk)} at risk
                              </span>
                            )}
                            {!m.is_shortage && m.units_at_expiry_risk === 0 && (
                              <span className="rounded bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
                                {isLive && m.usable_stock === 0 && m.daily_demand === 0 ? "No data yet" : "OK"}
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="mt-1.5 grid grid-cols-3 gap-2 text-xs text-slate-600">
                          <div>
                            Usable:{" "}
                            <strong className="text-slate-900">
                              {formatNum(m.usable_stock)} {m.unit}
                            </strong>
                          </div>
                          <div>
                            Demand:{" "}
                            <strong className="text-slate-900">
                              {selectedFacility.type === "warehouse"
                                ? "HQ buffer"
                                : m.daily_demand > 0
                                ? `${m.daily_demand.toFixed(1)}/day`
                                : "—"}
                            </strong>
                            {isLive && m.demand_source === "estimated" && (
                              <span className="block text-[10px] text-violet-700">
                                Estimated ({m.real_consumption_days}/14 real days)
                              </span>
                            )}
                            {isLive && m.demand_source === "partial_real" && (
                              <span className="block text-[10px] text-violet-700">
                                Estimated ({m.real_consumption_days}/14 real days)
                              </span>
                            )}
                          </div>
                          <div>
                            Cover:{" "}
                            <strong className="text-slate-900">
                              {m.days_of_cover === null || (isLive && m.usable_stock === 0 && m.daily_demand === 0)
                                ? "—"
                                : `${m.days_of_cover.toFixed(1)}d`}
                            </strong>
                          </div>
                        </div>

                        {m.quarantined_stock > 0 && (
                          <div className="mt-1 text-xs font-medium text-rose-700">
                            Quarantined expired: {formatNum(m.quarantined_stock)} {m.unit} (excluded from usable)
                          </div>
                        )}

                        {m.needs_count && (
                          <div className="mt-2 flex items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                            <span>
                              <strong>Needs count</strong> (verified {m.last_verified || "never"} — &gt;7d old)
                            </span>
                            <button
                              type="button"
                              disabled={verifyingKey === `${selectedFacility.id}-${m.medicine_id}`}
                              onClick={() =>
                                handleConfirmCount(
                                  selectedFacility.id,
                                  m.medicine_id,
                                  selectedFacility.name,
                                  m.medicine_name
                                )
                              }
                              className="rounded bg-amber-600 px-2 py-1 font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
                            >
                              {verifyingKey === `${selectedFacility.id}-${m.medicine_id}`
                                ? "Saving..."
                                : "Confirm Count"}
                            </button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
                  Select a PHC or the District Warehouse to inspect stock details.
                </div>
              )}
            </div>
          </div>
        )
      )}
    </div>
  );
}
