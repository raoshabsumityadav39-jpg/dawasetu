import React, { useEffect, useState } from "react";
import { Building2, ClipboardList, MapPin, RefreshCw, Ruler, Save } from "lucide-react";
import { api } from "../api";
import { LivePrivacyBanner, SampleDataBadge } from "../components/SampleBadge";

export default function PilotAdminPage({ refreshKey, onNotify, onDataChanged }) {
  const [settings, setSettings] = useState(null);
  const [forms, setForms] = useState({});
  const [manualDistance, setManualDistance] = useState("");
  const [savingFacId, setSavingFacId] = useState("");
  const [savingDist, setSavingDist] = useState(false);

  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(true);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [settingsRes, logsRes] = await Promise.all([api.getLiveSettings(), api.getAuditLogs(150)]);
      setSettings(settingsRes);
      const nextForms = {};
      for (const f of settingsRes.facilities || []) {
        nextForms[f.id] = {
          name: f.name,
          block: f.block || "",
          lat: String(f.lat),
          lon: String(f.lon),
        };
      }
      setForms(nextForms);
      setManualDistance(
        settingsRes.manual_distance_km !== null && settingsRes.manual_distance_km !== undefined
          ? String(settingsRes.manual_distance_km)
          : ""
      );
      setLogs(logsRes.logs || []);
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, [refreshKey]);

  const handleSaveFacility = async (facId) => {
    const f = forms[facId];
    if (!f || !f.name.trim()) {
      onNotify("PHC name is required.", "error");
      return;
    }
    const lat = parseFloat(f.lat);
    const lon = parseFloat(f.lon);
    if (Number.isNaN(lat) || Number.isNaN(lon)) {
      onNotify("Enter valid numeric latitude and longitude.", "error");
      return;
    }
    setSavingFacId(facId);
    try {
      const res = await api.updateLiveFacility(facId, {
        name: f.name.trim(),
        block: f.block.trim(),
        lat,
        lon,
      });
      onNotify(res.message);
      onDataChanged();
      await loadAll();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSavingFacId("");
    }
  };

  const handleSaveDistance = async (e) => {
    e.preventDefault();
    const trimmed = manualDistance.trim();
    let val = null;
    if (trimmed !== "") {
      val = parseFloat(trimmed);
      if (Number.isNaN(val) || val < 0) {
        onNotify("Distance must be a non-negative number (km).", "error");
        return;
      }
    }
    setSavingDist(true);
    try {
      const res = await api.updateLiveDistance(val);
      onNotify(res.message);
      onDataChanged();
      await loadAll();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSavingDist(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-bold text-slate-900">Officer Pilot Setup &amp; Audit Log</h1>
            <SampleDataBadge workspace="live" />
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            Configure the 2 pilot PHCs, set optional manual road distance, and review who changed what and when.
          </p>
        </div>
        <button
          type="button"
          onClick={loadAll}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <LivePrivacyBanner />

      {/* 2 Pilot PHCs Editor */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {(settings?.facilities || []).map((fac) => {
          const f = forms[fac.id] || { name: fac.name, block: fac.block, lat: String(fac.lat), lon: String(fac.lon) };
          return (
            <div key={fac.id} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Building2 className="h-5 w-5 text-teal-700" />
                  <h2 className="text-base font-bold text-slate-900">{fac.id}</h2>
                </div>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-600">
                  Live Pilot PHC
                </span>
              </div>

              <div className="mt-4 space-y-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">PHC Name</label>
                  <input
                    type="text"
                    value={f.name}
                    onChange={(e) =>
                      setForms((prev) => ({ ...prev, [fac.id]: { ...f, name: e.target.value } }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700">Block / Area (optional)</label>
                  <input
                    type="text"
                    value={f.block}
                    onChange={(e) =>
                      setForms((prev) => ({ ...prev, [fac.id]: { ...f, block: e.target.value } }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700">Latitude</label>
                    <input
                      type="number"
                      step="0.0001"
                      value={f.lat}
                      onChange={(e) =>
                        setForms((prev) => ({ ...prev, [fac.id]: { ...f, lat: e.target.value } }))
                      }
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700">Longitude</label>
                    <input
                      type="number"
                      step="0.0001"
                      value={f.lon}
                      onChange={(e) =>
                        setForms((prev) => ({ ...prev, [fac.id]: { ...f, lon: e.target.value } }))
                      }
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                </div>
                <button
                  type="button"
                  disabled={savingFacId === fac.id}
                  onClick={() => handleSaveFacility(fac.id)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 px-4 py-2 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingFacId === fac.id ? "Saving..." : `Save ${fac.id}`}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* Manual Distance Between the Two PHCs */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <Ruler className="h-5 w-5 text-teal-700" />
            <h2 className="text-base font-bold text-slate-900">Distance Between the 2 Pilot PHCs</h2>
          </div>
          {settings && (
            <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 px-3 py-1 text-xs font-semibold text-teal-800">
              <MapPin className="h-3.5 w-3.5" />
              Active: {settings.active_distance_km ?? "—"} km{" "}
              {settings.manual_distance_km !== null ? "(manual override)" : "(from coordinates)"}
            </span>
          )}
        </div>
        <form onSubmit={handleSaveDistance} className="mt-4 flex flex-wrap items-end gap-3">
          <div className="w-full sm:w-64">
            <label className="block text-xs font-semibold text-slate-700">
              Manual Distance (km) — leave blank to use coordinates
            </label>
            <input
              type="number"
              min="0"
              max="500"
              step="0.5"
              placeholder={
                settings?.calculated_distance_km !== null && settings?.calculated_distance_km !== undefined
                  ? `Auto: ${settings.calculated_distance_km} km`
                  : "e.g. 18"
              }
              value={manualDistance}
              onChange={(e) => setManualDistance(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={savingDist}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            {savingDist ? "Saving..." : "Save Distance"}
          </button>
          {manualDistance !== "" && (
            <button
              type="button"
              disabled={savingDist}
              onClick={async () => {
                setManualDistance("");
                setSavingDist(true);
                try {
                  const res = await api.updateLiveDistance(null);
                  onNotify(res.message);
                  onDataChanged();
                  await loadAll();
                } catch (err) {
                  onNotify(err.message, "error");
                } finally {
                  setSavingDist(false);
                }
              }}
              className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Use Coordinate Distance
            </button>
          )}
        </form>
        <p className="mt-2 text-xs text-slate-500">
          PHC-to-PHC redistribution suggestions only trigger when the active distance is 50 km or less.
        </p>
      </div>

      {/* Audit Log (Officer Only) */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
          <div className="flex items-center gap-2">
            <ClipboardList className="h-5 w-5 text-teal-700" />
            <h2 className="text-sm font-bold text-slate-900">Live Workspace Audit Log ({logs.length})</h2>
          </div>
          <span className="text-xs text-slate-500">Visible to Officer only • Who, What, When</span>
        </div>

        {logs.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No audit log entries recorded in the Live workspace yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-2.5">When</th>
                  <th className="px-4 py-2.5">Who</th>
                  <th className="px-4 py-2.5">Action</th>
                  <th className="px-4 py-2.5">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {logs.map((log) => (
                  <tr key={log.id} className="hover:bg-slate-50/70">
                    <td className="whitespace-nowrap px-4 py-2.5 font-mono text-xs text-slate-500">
                      {log.created_at.replace("T", " ")}
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5">
                      <span className="font-semibold text-slate-900">{log.actor}</span>{" "}
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">
                        {log.role}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 font-mono text-xs font-semibold text-teal-800">
                      {log.action}
                    </td>
                    <td className="px-4 py-2.5 text-xs text-slate-700">{log.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
