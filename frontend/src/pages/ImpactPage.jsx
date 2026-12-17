import React, { useEffect, useState } from "react";
import { ArrowDownRight, CheckCircle2, RefreshCw, Sparkles, TrendingDown } from "lucide-react";
import { api, formatINR, formatNum } from "../api";
import { SampleDataBadge, SurgeSlider } from "../components/SampleBadge";

function MetricCompareCard({ title, beforeVal, afterVal, allVal, formatFn, subtitle }) {
  const maxVal = Math.max(beforeVal, afterVal, allVal, 1);
  const deltaApproved = beforeVal - afterVal;
  const deltaAll = beforeVal - allVal;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-bold text-slate-900">{title}</h3>
          <p className="text-xs text-slate-500">{subtitle}</p>
        </div>
        <span className="rounded-full border border-teal-200 bg-teal-50 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-teal-800">
          Projected
        </span>
      </div>

      {/* Numbers Row */}
      <div className="mt-4 grid grid-cols-3 gap-3 text-center">
        <div className="rounded-lg bg-slate-50 p-3">
          <div className="text-[11px] font-semibold uppercase text-slate-500">Before</div>
          <div className="mt-1 text-lg font-bold text-slate-900">{formatFn(beforeVal)}</div>
        </div>
        <div className="rounded-lg border border-teal-200 bg-teal-50/70 p-3">
          <div className="text-[11px] font-semibold uppercase text-teal-800">After Approvals</div>
          <div className="mt-1 text-lg font-bold text-teal-900">{formatFn(afterVal)}</div>
        </div>
        <div className="rounded-lg border border-emerald-200 bg-emerald-50/60 p-3">
          <div className="text-[11px] font-semibold uppercase text-emerald-800">If All Approved</div>
          <div className="mt-1 text-lg font-bold text-emerald-900">{formatFn(allVal)}</div>
        </div>
      </div>

      {/* Visual Comparison Bars */}
      <div className="mt-4 space-y-2.5 text-xs">
        <div>
          <div className="mb-1 flex justify-between text-slate-600">
            <span>Before approvals</span>
            <span className="font-semibold">{formatFn(beforeVal)}</span>
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-rose-500 transition-all duration-500"
              style={{ width: `${Math.max(2, (beforeVal / maxVal) * 100)}%` }}
            />
          </div>
        </div>

        <div>
          <div className="mb-1 flex justify-between text-slate-700">
            <span>After your approvals</span>
            <span className="font-semibold text-teal-800">{formatFn(afterVal)}</span>
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-teal-600 transition-all duration-500"
              style={{ width: `${afterVal === 0 ? 0 : Math.max(2, (afterVal / maxVal) * 100)}%` }}
            />
          </div>
        </div>

        <div>
          <div className="mb-1 flex justify-between text-slate-600">
            <span>Full projected potential</span>
            <span className="font-semibold text-emerald-700">{formatFn(allVal)}</span>
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-emerald-500 transition-all duration-500"
              style={{ width: `${allVal === 0 ? 0 : Math.max(2, (allVal / maxVal) * 100)}%` }}
            />
          </div>
        </div>
      </div>

      {/* Savings Footer */}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 text-xs">
        <span className="inline-flex items-center gap-1 font-semibold text-teal-800">
          <ArrowDownRight className="h-4 w-4" />
          Saved by approvals: {formatFn(Math.max(0, deltaApproved))}
        </span>
        <span className="text-slate-500">
          Max projected reduction: <strong>{formatFn(Math.max(0, deltaAll))}</strong>
        </span>
      </div>
    </div>
  );
}

export default function ImpactPage({ isSampleData = true, surgeLevel, onSurgeChange, refreshKey, onNotify }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getImpact(surgeLevel)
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
  }, [surgeLevel, refreshKey]);

  const counts = data?.transfer_counts;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-slate-900">District Impact Summary</h1>
            <span className="inline-flex items-center gap-1 rounded-full border border-teal-300 bg-teal-50 px-2.5 py-0.5 text-xs font-bold uppercase tracking-wide text-teal-800">
              <Sparkles className="h-3.5 w-3.5" />
              Projected
            </span>
            <SampleDataBadge isSample={isSampleData} />
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            Projected before-vs-after comparison of shortages, units at expiry risk, and rupee value saved through approved transfers.
          </p>
        </div>
      </div>

      <SurgeSlider surgeLevel={surgeLevel} onChange={onSurgeChange} compact />

      {loading && !data ? (
        <div className="flex h-52 items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
          <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> Calculating projected impact...
        </div>
      ) : (
        data && (
          <>
            {/* Projected Callout Banner */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-teal-200 bg-teal-50/80 px-4 py-3 text-sm text-teal-950">
              <div className="flex items-center gap-2.5">
                <TrendingDown className="h-5 w-5 shrink-0 text-teal-700" />
                <div>
                  <strong>Projected Impact:</strong>{" "}
                  {counts.approved + counts.dispatched + counts.received === 0 ? (
                    <>
                      No transfers approved yet. Approve suggestions on the <strong>Transfers</strong> tab to watch{" "}
                      <em>After Approvals</em> move toward the full projected reduction of{" "}
                      <strong>{formatINR(data.potential_savings_if_all_approved.value_saved_inr)}</strong>!
                    </>
                  ) : (
                    <>
                      Your approved transfers are projected to resolve{" "}
                      <strong>{data.savings_from_approvals.shortages_resolved}</strong> shortage(s) and rescue{" "}
                      <strong>{formatNum(data.savings_from_approvals.units_saved)}</strong> units worth{" "}
                      <strong>{formatINR(data.savings_from_approvals.value_saved_inr)}</strong>.
                    </>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                <span className="rounded-md bg-white px-2.5 py-1 text-blue-800 shadow-sm">
                  Approved: {counts.approved}
                </span>
                <span className="rounded-md bg-white px-2.5 py-1 text-amber-800 shadow-sm">
                  Dispatched: {counts.dispatched}
                </span>
                <span className="rounded-md bg-white px-2.5 py-1 text-emerald-800 shadow-sm">
                  Received: {counts.received}
                </span>
                <span className="rounded-md bg-white px-2.5 py-1 text-slate-700 shadow-sm">
                  Pending: {counts.pending_suggestions}
                </span>
              </div>
            </div>

            {/* 3 Core Comparison Cards */}
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
              <MetricCompareCard
                title="Medicine Shortages (<14d cover)"
                subtitle="PHC-medicine pairs facing stockout risk"
                beforeVal={data.before.shortage_count}
                afterVal={data.after_approvals.shortage_count}
                allVal={data.projected_if_all_approved.shortage_count}
                formatFn={formatNum}
              />

              <MetricCompareCard
                title="Units at Expiry Risk (FEFO)"
                subtitle="Usable stock projected to expire unused"
                beforeVal={data.before.units_at_expiry_risk}
                afterVal={data.after_approvals.units_at_expiry_risk}
                allVal={data.projected_if_all_approved.units_at_expiry_risk}
                formatFn={formatNum}
              />

              <MetricCompareCard
                title="Rupee Value at Risk (₹)"
                subtitle="Estimated procurement value expiring unused"
                beforeVal={data.before.value_at_risk_inr}
                afterVal={data.after_approvals.value_at_risk_inr}
                allVal={data.projected_if_all_approved.value_at_risk_inr}
                formatFn={formatINR}
              />
            </div>

            {/* Transparent Methodology Footnote */}
            <div className="rounded-xl border border-slate-200 bg-white p-4 text-xs text-slate-600 shadow-sm">
              <div className="flex items-center gap-1.5 font-semibold text-slate-800">
                <CheckCircle2 className="h-4 w-4 text-teal-700" />
                How this projected impact is calculated ({isSampleData ? "Sample data" : "Live district data"})
              </div>
              <p className="mt-1 leading-relaxed">
                All figures above are <strong>projected</strong> estimates derived from synthetic sample stock and
                60-day consumption (excluding stockout days) at surge level <strong>{surgeLevel.toFixed(1)}</strong>.
                &ldquo;Before&rdquo; reflects pre-approval inventory; &ldquo;After Approvals&rdquo; applies your
                Approved, Dispatched, and Received transfers using FEFO consumption; &ldquo;If All Approved&rdquo;
                models approving all remaining pending suggestions.
              </p>
            </div>
          </>
        )
      )}
    </div>
  );
}
