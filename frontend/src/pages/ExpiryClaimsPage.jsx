import React, { useEffect, useState } from "react";
import { AlertOctagon, Clock, FileCheck2, RefreshCw, ShieldAlert } from "lucide-react";
import { api, formatINR, formatNum } from "../api";
import { LivePrivacyBanner, SampleDataBadge } from "../components/SampleBadge";

const CLAIM_OPTIONS = ["Not raised", "Raised", "Replaced"];

const CLAIM_STYLE = {
  "Not raised": "border-slate-300 bg-slate-50 text-slate-700",
  Raised: "border-amber-300 bg-amber-50 text-amber-800",
  Replaced: "border-emerald-300 bg-emerald-50 text-emerald-800",
};

export default function ExpiryClaimsPage({
  workspace = "demo",
  isSampleData = true,
  refreshKey,
  onNotify,
  onDataChanged,
}) {
  const isLive = workspace === "live";
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [section, setSection] = useState("claims"); // "alerts" | "quarantine" | "claims"
  const [updatingId, setUpdatingId] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getExpiryClaims()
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
  }, [workspace, refreshKey]);

  const handleClaimChange = async (batchId, status) => {
    setUpdatingId(batchId);
    try {
      await api.updateClaimStatus(batchId, status);
      onNotify(`Supplier claim updated to "${status}".`);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setUpdatingId("");
    }
  };

  const summary = data?.summary;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-bold text-slate-900">Expiry Alerts, Quarantine &amp; Supplier Claims</h1>
            <SampleDataBadge workspace={workspace} isSample={isSampleData} />
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            Alerts at 90, 60, and 30 days. Expired stock is quarantined automatically and tracked for supplier replacement.
          </p>
        </div>

        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          {[
            { id: "claims", label: `Supplier Claims (${data?.claims?.length ?? 0})` },
            { id: "alerts", label: `90/60/30d Alerts` },
            { id: "quarantine", label: `Quarantine (${summary?.quarantine_count ?? 0})` },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setSection(t.id)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
                section === t.id ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {isLive && <LivePrivacyBanner />}

      {/* Summary Cards */}
      {summary && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <div className="rounded-xl border border-rose-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-medium text-rose-700">
              <span>≤ 30 Days Alert</span>
              <Clock className="h-4 w-4" />
            </div>
            <div className="mt-1 text-2xl font-bold text-slate-900">{summary.alert_30_count}</div>
            <div className="text-xs text-slate-500">Urgent FEFO / claim</div>
          </div>

          <div className="rounded-xl border border-orange-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-orange-700">31–60 Days Alert</div>
            <div className="mt-1 text-2xl font-bold text-slate-900">{summary.alert_60_count}</div>
            <div className="text-xs text-slate-500">Redistribute soon</div>
          </div>

          <div className="rounded-xl border border-amber-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-amber-800">61–90 Days Alert</div>
            <div className="mt-1 text-2xl font-bold text-slate-900">{summary.alert_90_count}</div>
            <div className="text-xs text-slate-500">Watchlist batches</div>
          </div>

          <div className="rounded-xl border border-red-300 bg-red-50/40 p-4 shadow-sm">
            <div className="flex items-center justify-between text-xs font-semibold text-red-800">
              <span>Quarantined Expired</span>
              <ShieldAlert className="h-4 w-4" />
            </div>
            <div className="mt-1 text-2xl font-bold text-red-900">
              {formatNum(summary.quarantine_units)}
            </div>
            <div className="text-xs text-red-700">
              {summary.quarantine_count} batches • {formatINR(summary.quarantine_value_inr)}
            </div>
          </div>

          <div className="col-span-2 rounded-xl border border-teal-200 bg-white p-4 shadow-sm lg:col-span-1">
            <div className="flex items-center justify-between text-xs font-medium text-teal-800">
              <span>Claim Tracker</span>
              <FileCheck2 className="h-4 w-4" />
            </div>
            <div className="mt-1 text-xl font-bold text-slate-900">
              {formatINR(summary.claims_total_value_inr)}
            </div>
            <div className="text-xs text-slate-500">
              {summary.claims_raised} raised • {summary.claims_replaced} replaced
            </div>
          </div>
        </div>
      )}

      {loading && !data ? (
        <div className="flex h-52 items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
          <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> Loading expiry &amp; claims data...
        </div>
      ) : section === "claims" ? (
        /* Supplier Claims Tracker */
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="border-b border-slate-100 px-4 py-3">
            <h2 className="text-sm font-bold text-slate-900">
              Supplier Replacement Claims (All Expired &amp; Near-Expiry ≤90d Batches)
            </h2>
          </div>
          <div className="overflow-x-auto">
            {data.claims.length === 0 ? (
              <div className="p-8 text-center text-sm text-slate-500">
                No expired or near-expiry (≤90 days) batches yet. Batches within 90 days of expiry will appear here automatically.
              </div>
            ) : (
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-3">Supplier</th>
                  <th className="px-4 py-3">Facility &amp; Medicine</th>
                  <th className="px-4 py-3">Batch / Expiry</th>
                  <th className="px-4 py-3 text-right">Qty</th>
                  <th className="px-4 py-3 text-right">Claim Value</th>
                  <th className="px-4 py-3">Supplier Claim Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.claims.map((c) => (
                  <tr key={c.batch_id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 font-semibold text-slate-900">{c.supplier_name}</td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{c.medicine_name}</div>
                      <div className="text-xs text-slate-500">{c.facility_name}</div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-mono text-xs text-slate-700">{c.batch_code}</div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-xs">
                        <span>{c.expiry_date}</span>
                        {c.days_to_expiry <= 0 ? (
                          <span className="rounded bg-red-100 px-1.5 py-0.5 font-semibold text-red-800">
                            Expired ({Math.abs(c.days_to_expiry)}d ago)
                          </span>
                        ) : (
                          <span
                            className={`rounded px-1.5 py-0.5 font-semibold ${
                              c.days_to_expiry <= 30
                                ? "bg-rose-100 text-rose-800"
                                : c.days_to_expiry <= 60
                                ? "bg-orange-100 text-orange-800"
                                : "bg-amber-100 text-amber-800"
                            }`}
                          >
                            {c.days_to_expiry}d left
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right font-medium text-slate-900">
                      {formatNum(c.quantity)} <span className="text-xs text-slate-500">{c.unit}</span>
                    </td>
                    <td className="px-4 py-3 text-right font-bold text-slate-900">{formatINR(c.value_inr)}</td>
                    <td className="px-4 py-3">
                      <select
                        value={c.claim_status}
                        disabled={updatingId === c.batch_id}
                        onChange={(e) => handleClaimChange(c.batch_id, e.target.value)}
                        aria-label={`Claim status for ${c.batch_code}`}
                        className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold focus:outline-none ${
                          CLAIM_STYLE[c.claim_status] || CLAIM_STYLE["Not raised"]
                        }`}
                      >
                        {CLAIM_OPTIONS.map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            )}
          </div>
        </div>
      ) : section === "quarantine" ? (
        /* Quarantine List (Expired Stock) */
        <div className="overflow-hidden rounded-xl border border-red-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-red-100 bg-red-50 px-4 py-3">
            <div className="flex items-center gap-2">
              <AlertOctagon className="h-5 w-5 text-red-700" />
              <div>
                <h2 className="text-sm font-bold text-red-900">Quarantine List — Expired Stock</h2>
                <p className="text-xs text-red-700">
                  These batches are strictly excluded from usable stock, days-of-cover calculations, and transfer suggestions.
                </p>
              </div>
            </div>
            <span className="rounded-full bg-red-100 px-3 py-1 text-xs font-bold text-red-900">
              {formatINR(summary?.quarantine_value_inr)} total expired value
            </span>
          </div>
          <div className="overflow-x-auto">
            {data.quarantine.length === 0 ? (
              <div className="p-8 text-center text-sm text-slate-500">
                No expired batches in quarantine. Any expired stock will automatically appear here and be excluded from usable stock.
              </div>
            ) : (
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-3">Facility</th>
                  <th className="px-4 py-3">Medicine</th>
                  <th className="px-4 py-3">Batch</th>
                  <th className="px-4 py-3">Expired On</th>
                  <th className="px-4 py-3 text-right">Quarantined Qty</th>
                  <th className="px-4 py-3">Supplier</th>
                  <th className="px-4 py-3 text-right">Value</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.quarantine.map((q) => (
                  <tr key={q.batch_id}>
                    <td className="px-4 py-3 font-medium text-slate-900">{q.facility_name}</td>
                    <td className="px-4 py-3 font-semibold text-slate-900">{q.medicine_name}</td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-600">{q.batch_code}</td>
                    <td className="px-4 py-3 text-xs font-semibold text-red-700">
                      {q.expiry_date} ({Math.abs(q.days_to_expiry)}d ago)
                    </td>
                    <td className="px-4 py-3 text-right font-bold text-red-800">
                      {formatNum(q.quantity)} {q.unit}
                    </td>
                    <td className="px-4 py-3 text-slate-700">{q.supplier_name}</td>
                    <td className="px-4 py-3 text-right font-bold text-slate-900">{formatINR(q.value_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            )}
          </div>
        </div>
      ) : (
        /* 30 / 60 / 90-day Expiry Alert Buckets */
        <div className="space-y-4">
          {[
            { key: "30", title: "Expiring Within 30 Days (Critical)", border: "border-rose-200", header: "bg-rose-50 text-rose-900" },
            { key: "60", title: "Expiring in 31–60 Days (Action Window)", border: "border-orange-200", header: "bg-orange-50 text-orange-900" },
            { key: "90", title: "Expiring in 61–90 Days (Early Warning)", border: "border-amber-200", header: "bg-amber-50 text-amber-900" },
          ].map((bucket) => {
            const rows = data.alerts[bucket.key] || [];
            return (
              <div key={bucket.key} className={`overflow-hidden rounded-xl border bg-white shadow-sm ${bucket.border}`}>
                <div className={`flex items-center justify-between px-4 py-2.5 text-sm font-bold ${bucket.header}`}>
                  <span>{bucket.title}</span>
                  <span>{rows.length} batch(es)</span>
                </div>
                {rows.length === 0 ? (
                  <div className="px-4 py-4 text-xs text-slate-500">No batches in this alert window.</div>
                ) : (
                  <div className="divide-y divide-slate-100">
                    {rows.map((r) => (
                      <div key={r.batch_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm">
                        <div>
                          <span className="font-semibold text-slate-900">{r.medicine_name}</span>{" "}
                          <span className="text-slate-500">at {r.facility_name}</span>
                          <div className="text-xs text-slate-500">
                            Batch {r.batch_code} • Supplier: {r.supplier_name} • Expires {r.expiry_date}
                          </div>
                        </div>
                        <div className="text-right">
                          <div className="font-bold text-slate-900">
                            {formatNum(r.quantity)} {r.unit} ({formatINR(r.value_inr)})
                          </div>
                          <div className="text-xs font-semibold text-orange-700">
                            {r.days_to_expiry} days left
                            {r.days_to_expiry < 15 && " • Blocked from transfer (<15d)"}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
