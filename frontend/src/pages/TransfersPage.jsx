import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  MapPin,
  PackageCheck,
  RefreshCw,
  Truck,
  X,
} from "lucide-react";
import { api, formatINR, formatNum } from "../api";
import { EstimatedBadge, LivePrivacyBanner, SampleDataBadge, SurgeSlider } from "../components/SampleBadge";

const STATUS_BADGE = {
  Pending: "bg-slate-100 text-slate-700 border-slate-200",
  Approved: "bg-blue-100 text-blue-800 border-blue-200",
  Dispatched: "bg-amber-100 text-amber-800 border-amber-200",
  Received: "bg-emerald-100 text-emerald-800 border-emerald-200",
  Rejected: "bg-rose-100 text-rose-800 border-rose-200",
};

export default function TransfersPage({
  workspace = "demo",
  liveUser = null,
  isSampleData = true,
  surgeLevel,
  onSurgeChange,
  refreshKey,
  onNotify,
  onDataChanged,
}) {
  const isLive = workspace === "live";
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState("suggestions"); // "suggestions" | "history"
  const [busyKey, setBusyKey] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getTransfers(surgeLevel)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) onNotify(err.message, "error");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [workspace, surgeLevel, refreshKey]);

  const handleDecision = async (sugg, action) => {
    const key = `${sugg.batch_id}-${sugg.target_facility_id}-${action}`;
    setBusyKey(key);
    try {
      await api.decideSuggestion({
        batch_id: sugg.batch_id,
        medicine_id: sugg.medicine_id,
        source_facility_id: sugg.source_facility_id,
        target_facility_id: sugg.target_facility_id,
        quantity: sugg.quantity,
        distance_km: sugg.distance_km,
        reason: sugg.reason,
        transfer_type: sugg.transfer_type,
        action,
      });
      onNotify(
        action === "Approved"
          ? `Approved transfer of ${sugg.quantity} ${sugg.medicine_name} (units reserved).`
          : `Rejected suggestion for ${sugg.medicine_name}.`
      );
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setBusyKey("");
    }
  };

  const handleStatusChange = async (transferId, newStatus) => {
    const key = `tr-${transferId}-${newStatus}`;
    setBusyKey(key);
    try {
      await api.updateTransferStatus(transferId, newStatus);
      const detail =
        newStatus === "Dispatched"
          ? "Stock deducted from source."
          : newStatus === "Received"
          ? "Stock added to receiver."
          : "Reservation released.";
      onNotify(`Transfer #${transferId} marked ${newStatus}. ${detail}`);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setBusyKey("");
    }
  };

  const handleQuickVerify = async (sugg) => {
    const key = `ver-${sugg.batch_id}-${sugg.target_facility_id}`;
    setBusyKey(key);
    try {
      // Confirm counts for both source (if PHC) and target PHCs for this medicine
      if (sugg.transfer_type === "phc_to_phc") {
        await api.verifyStock(sugg.source_facility_id, sugg.medicine_id);
      }
      await api.verifyStock(sugg.target_facility_id, sugg.medicine_id);
      onNotify(`Stock count confirmed for ${sugg.needs_count_facilities.join(" & ")}. Approval unlocked.`);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setBusyKey("");
    }
  };

  const suggestions = data?.suggestions || [];
  const transfers = data?.transfers || [];
  const canApprove = data?.can_approve ?? true;
  const userFacId = liveUser?.facility_id || null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-bold text-slate-900">Redistribution &amp; Transfers</h1>
            <SampleDataBadge workspace={workspace} isSample={isSampleData} />
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            FEFO order: Warehouse near-expiry first (&ge;15d shelf life) &rarr; PHC surplus rescue (&le;50 km, donor keeps &ge;30d cover) &rarr; top up to 30d cover.
          </p>
        </div>

        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setTab("suggestions")}
            className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
              tab === "suggestions" ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            Pending Suggestions ({suggestions.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("history")}
            className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
              tab === "history" ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            Approved &amp; Tracking ({transfers.length})
          </button>
        </div>
      </div>

      {isLive && <LivePrivacyBanner />}

      <SurgeSlider surgeLevel={surgeLevel} onChange={onSurgeChange} compact />

      {loading && !data ? (
        <div className="flex h-52 items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
          <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> Computing redistribution plan...
        </div>
      ) : tab === "suggestions" ? (
        suggestions.length === 0 ? (
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-8 text-center">
            <CheckCircle2 className="mx-auto h-8 w-8 text-emerald-600" />
            <h3 className="mt-2 text-base font-semibold text-emerald-900">
              {isLive ? "No transfer suggestions yet" : "No pending transfers needed"}
            </h3>
            <p className="mt-1 text-sm text-emerald-800">
              {isLive
                ? "Once both pilot PHCs have stock batches and daily use (or estimated daily use), safe redistribution suggestions within 50 km will appear here."
                : "All feasible shortages are covered or reserved by approved transfers."}{" "}
              Check the{" "}
              <button type="button" onClick={() => setTab("history")} className="font-semibold underline">
                Approved &amp; Tracking
              </button>{" "}
              tab to dispatch and receive stock.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {suggestions.map((s) => {
              const isPhc = s.transfer_type === "phc_to_phc";
              const keyBase = `${s.batch_id}-${s.target_facility_id}`;
              return (
                <div
                  key={keyBase}
                  className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm transition hover:border-slate-300"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                            isPhc
                              ? "bg-orange-100 text-orange-800"
                              : "bg-indigo-100 text-indigo-800"
                          }`}
                        >
                          {isPhc ? "PHC → PHC Surplus Rescue" : "Warehouse → PHC (FEFO)"}
                        </span>
                        <span className="text-base font-bold text-slate-900">
                          {formatNum(s.quantity)} {s.unit} {s.medicine_name}
                        </span>
                        <span className="text-xs font-medium text-slate-500">
                          Batch {s.batch_code} • Expires in {s.days_to_expiry}d
                          {s.value_inr > 0 ? ` • ${formatINR(s.value_inr)}` : ""}
                        </span>
                        {s.is_estimated && <EstimatedBadge />}
                      </div>

                      <div className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
                        <span className="font-semibold text-slate-900">{s.source_facility_name}</span>
                        <ArrowRight className="h-4 w-4 text-teal-700" />
                        <span className="font-semibold text-slate-900">{s.target_facility_name}</span>
                        <span className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                          <MapPin className="h-3 w-3" /> {s.distance_km} km
                        </span>
                      </div>
                    </div>

                    {/* Action Buttons */}
                    <div className="flex flex-wrap items-center gap-2">
                      {canApprove ? (
                        <>
                          <button
                            type="button"
                            disabled={s.needs_count || busyKey !== ""}
                            onClick={() => handleDecision(s, "Approved")}
                            title={
                              s.needs_count
                                ? "Blocked until PHC confirms stock count (>7 days old)"
                                : "Approve and reserve units"
                            }
                            className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 px-3.5 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:cursor-not-allowed disabled:bg-slate-300"
                          >
                            <Check className="h-4 w-4" />
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={busyKey !== ""}
                            onClick={() => handleDecision(s, "Rejected")}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                          >
                            <X className="h-4 w-4" />
                            Reject
                          </button>
                        </>
                      ) : (
                        <span className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-600">
                          Officer approval required
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Plain-Language Reason */}
                  <div className="mt-3 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-sm text-slate-700">
                    <span className="font-semibold text-slate-900">Why: </span>
                    {s.reason}
                  </div>

                  {/* Needs Count Approval Lock */}
                  {s.needs_count && (
                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                      <div className="flex items-center gap-2">
                        <AlertCircle className="h-4 w-4 shrink-0 text-amber-700" />
                        <span>
                          <strong>Needs count (&gt;7 days unverified):</strong> Approval blocked until{" "}
                          <strong>{s.needs_count_facilities.join(", ")}</strong> confirms current stock count.
                        </span>
                      </div>
                      {canApprove && (
                        <button
                          type="button"
                          disabled={busyKey !== ""}
                          onClick={() => handleQuickVerify(s)}
                          className="rounded-md bg-amber-600 px-3 py-1 font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
                        >
                          Confirm Count Now
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )
      ) : (
        /* Approved / Dispatched / Received / Rejected Tracking */
        <div className="space-y-3">
          {transfers.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
              No transfers approved or rejected yet. Approve a suggestion to reserve units and track dispatch &amp; receipt here.
            </div>
          ) : (
            transfers.map((t) => (
              <div key={t.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-mono text-slate-400">#{t.id}</span>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                          STATUS_BADGE[t.status] || STATUS_BADGE.Pending
                        }`}
                      >
                        {t.status}
                      </span>
                      <span className="font-bold text-slate-900">
                        {formatNum(t.quantity)} {t.unit} {t.medicine_name}
                      </span>
                      <span className="text-xs text-slate-500">Batch {t.batch_code}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
                      <span className="font-medium">{t.source_facility_name}</span>
                      <ArrowRight className="h-3.5 w-3.5 text-slate-400" />
                      <span className="font-medium">{t.target_facility_name}</span>
                      <span className="text-xs text-slate-500">({t.distance_km} km)</span>
                    </div>
                    <p className="text-xs text-slate-500">{t.reason}</p>
                  </div>

                  {/* Lifecycle Action Buttons */}
                  <div className="flex flex-wrap items-center gap-2">
                    {t.status === "Approved" && (
                      <>
                        {(canApprove || t.source_facility_id === userFacId) && (
                          <button
                            type="button"
                            disabled={busyKey !== ""}
                            onClick={() => handleStatusChange(t.id, "Dispatched")}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
                          >
                            <Truck className="h-4 w-4" />
                            Mark Dispatched
                          </button>
                        )}
                        {canApprove && (
                          <button
                            type="button"
                            disabled={busyKey !== ""}
                            onClick={() => handleStatusChange(t.id, "Rejected")}
                            className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        )}
                      </>
                    )}
                    {t.status === "Dispatched" && (canApprove || t.target_facility_id === userFacId) && (
                      <button
                        type="button"
                        disabled={busyKey !== ""}
                        onClick={() => handleStatusChange(t.id, "Received")}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                      >
                        <PackageCheck className="h-4 w-4" />
                        Mark Received
                      </button>
                    )}
                    {t.status === "Received" && (
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700">
                        <CheckCircle2 className="h-4 w-4" /> Stock added to receiver
                      </span>
                    )}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
