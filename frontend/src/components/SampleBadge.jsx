import React from "react";
import { Activity, Database, Info, Radio, ShieldCheck } from "lucide-react";

/**
 * Shown on every screen.
 * - Demo workspace: amber "Sample data" badge
 * - Live workspace: emerald "Live pilot" badge
 */
export function SampleDataBadge({ workspace = "demo", isSample = true, className = "" }) {
  if (workspace === "live") {
    return (
      <span
        className={`inline-flex items-center gap-1.5 rounded-full border border-emerald-300 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800 ${className}`}
      >
        <Radio className="h-3.5 w-3.5" />
        Live pilot
      </span>
    );
  }
  if (!isSample) {
    return (
      <span
        className={`inline-flex items-center gap-1.5 rounded-full border border-emerald-300 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800 ${className}`}
      >
        <Radio className="h-3.5 w-3.5" />
        Live district
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800 ${className}`}
    >
      <Database className="h-3.5 w-3.5" />
      Sample data
    </span>
  );
}

/** Badge for cold-start estimated demand (<14 real days of consumption). */
export function EstimatedBadge({ label = "Estimated", className = "" }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2 py-0.5 text-[11px] font-semibold text-violet-800 ${className}`}
      title="Based on PHC-entered estimated daily use (or <14 days of real consumption)"
    >
      <Info className="h-3 w-3" />
      {label}
    </span>
  );
}

/** Persistent data-privacy reminder for the Live Pilot workspace. */
export function LivePrivacyBanner({ className = "" }) {
  return (
    <div
      className={`flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/90 px-3 py-2 text-xs font-medium text-emerald-900 ${className}`}
    >
      <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-700" />
      <span>
        <strong>Live pilot:</strong> Enter stock counts only. No patient data.
      </span>
    </div>
  );
}

/** Shared Dengue/Malaria Surge Slider (0.0 to 1.0) used across Dashboard, Transfers, and Impact. */
export function SurgeSlider({ surgeLevel, onChange, compact = false }) {
  const pct = Math.round(surgeLevel * 100);
  const label =
    surgeLevel === 0
      ? "Normal baseline"
      : surgeLevel < 0.4
      ? "Early seasonal rise"
      : surgeLevel < 0.75
      ? "Moderate dengue/malaria surge"
      : "Severe outbreak peak";

  return (
    <div
      className={`rounded-xl border border-slate-200 bg-white shadow-sm ${
        compact ? "px-4 py-3" : "p-4 sm:p-5"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-teal-50 text-teal-700">
            <Activity className="h-4 w-4" />
          </span>
          <div>
            <div className="text-sm font-semibold text-slate-900">
              Dengue / Malaria Surge Level:{" "}
              <span className="text-teal-700">{surgeLevel.toFixed(1)}</span>{" "}
              <span className="font-normal text-slate-500">({label})</span>
            </div>
            {!compact && (
              <p className="text-xs text-slate-500">
                Scales daily demand as baseline × (1 + medicine sensitivity × surge). Dengue NS1 &amp;
                Malaria kits surge fastest.
              </p>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          {[
            { label: "Normal (0)", val: 0 },
            { label: "Moderate (0.5)", val: 0.5 },
            { label: "Peak (1.0)", val: 1 },
          ].map((preset) => (
            <button
              key={preset.val}
              type="button"
              onClick={() => onChange(preset.val)}
              className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                Math.abs(surgeLevel - preset.val) < 0.01
                  ? "bg-teal-700 text-white"
                  : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {preset.label}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 flex items-center gap-3">
        <span className="text-xs font-medium text-slate-500">0.0</span>
        <input
          type="range"
          min="0"
          max="1"
          step="0.1"
          value={surgeLevel}
          onChange={(e) => onChange(parseFloat(e.target.value))}
          aria-label="Surge level"
          className="h-2 w-full cursor-pointer appearance-none rounded-lg bg-slate-200 accent-teal-700"
        />
        <span className="text-xs font-medium text-slate-500">1.0</span>
        <span className="w-12 text-right text-xs font-semibold text-teal-800">{pct}%</span>
      </div>
    </div>
  );
}
