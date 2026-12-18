import React, { useEffect, useState } from "react";
import {
  Activity,
  Building2,
  CheckCircle2,
  ClipboardCheck,
  Download,
  Gauge,
  PlusCircle,
  Radio,
  RotateCcw,
  Save,
  Upload,
} from "lucide-react";
import { api } from "../api";
import { EstimatedBadge, LivePrivacyBanner, SampleDataBadge } from "../components/SampleBadge";

export default function StockEntryPage({
  workspace = "demo",
  liveUser = null,
  isSampleData = true,
  initialTab = "stock",
  refreshKey,
  onNotify,
  onDataChanged,
}) {
  const isLive = workspace === "live";
  const isPhcOnly = isLive && liveUser?.role === "phc";
  const [activeTab, setActiveTab] = useState(initialTab); // "stock" | "estimated" | "consumption" | "district"
  const [meta, setMeta] = useState(null);
  const [dashFacilities, setDashFacilities] = useState([]);
  const [staleItems, setStaleItems] = useState([]);

  // Tab 1: Manual Stock Batch Form
  const [submitting, setSubmitting] = useState(false);
  const [facilityId, setFacilityId] = useState("");
  const [medicineId, setMedicineId] = useState("MED-02");
  const [batchCode, setBatchCode] = useState("");
  const [quantity, setQuantity] = useState("100");
  const [expiryDate, setExpiryDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() + 180);
    return d.toISOString().slice(0, 10);
  });
  const [unitPrice, setUnitPrice] = useState("");
  const [supplierName, setSupplierName] = useState(isLive ? "" : "MedLife Pharma Pvt Ltd");
  const [confirmCount, setConfirmCount] = useState(true);

  const [csvFile, setCsvFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadResult, setUploadResult] = useState(null);

  // Cold-start Estimated Daily Use (Live)
  const [estFacilityId, setEstFacilityId] = useState("");
  const [estInputs, setEstInputs] = useState({});
  const [savingEstMedId, setSavingEstMedId] = useState("");

  // Tab 2: Daily Consumption Entry ("Issued Today") & CSV
  const [consFacilityId, setConsFacilityId] = useState("");
  const [consMedId, setConsMedId] = useState("MED-02");
  const [consDate, setConsDate] = useState(() => {
    const d = new Date();
    if (!isLive) d.setDate(d.getDate() - 1);
    return d.toISOString().slice(0, 10);
  });
  const [consQty, setConsQty] = useState("10");
  const [consStockout, setConsStockout] = useState(false);
  const [consSaving, setConsSaving] = useState(false);
  const [consCsvFile, setConsCsvFile] = useState(null);
  const [consUploading, setConsUploading] = useState(false);
  const [consUploadResult, setConsUploadResult] = useState(null);

  // Tab 3: District Setup (Live vs Sample Mode & Facilities)
  const [liveDistrictName, setLiveDistrictName] = useState("Jaipur District");
  const [switchingMode, setSwitchingMode] = useState(false);
  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacType, setNewFacType] = useState("phc");
  const [newFacLat, setNewFacLat] = useState("26.9124");
  const [newFacLon, setNewFacLon] = useState("75.7873");
  const [newFacBlock, setNewFacBlock] = useState("");
  const [savingFac, setSavingFac] = useState(false);
  const [facCsvFile, setFacCsvFile] = useState(null);
  const [facUploading, setFacUploading] = useState(false);
  const [facUploadResult, setFacUploadResult] = useState(null);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    if (isLive && activeTab === "district") {
      setActiveTab("stock");
    } else if (!isLive && activeTab === "estimated") {
      setActiveTab("stock");
    }
  }, [isLive]);

  useEffect(() => {
    let active = true;
    Promise.all([api.getMeta(), api.getDashboard(0)])
      .then(([metaRes, dashRes]) => {
        if (!active) return;
        setMeta(metaRes);
        setDashFacilities(dashRes.facilities || []);

        const facs = metaRes.facilities || [];
        const phcs = facs.filter((f) => f.type === "phc");
        if (facs.length > 0) {
          setFacilityId((prev) => (facs.some((f) => f.id === prev) ? prev : facs[0].id));
        } else {
          setFacilityId("");
        }
        if (phcs.length > 0) {
          setConsFacilityId((prev) => (phcs.some((f) => f.id === prev) ? prev : phcs[0].id));
          setEstFacilityId((prev) => (phcs.some((f) => f.id === prev) ? prev : phcs[0].id));
        } else {
          setConsFacilityId("");
          setEstFacilityId("");
        }

        const estMap = {};
        for (const item of metaRes.estimated_demands || []) {
          estMap[`${item.facility_id}:${item.medicine_id}`] = String(item.estimated_daily_use);
        }
        setEstInputs(estMap);

        const stale = [];
        for (const fac of dashRes.facilities) {
          for (const m of fac.medicines) {
            if (m.needs_count) {
              stale.push({
                facility_id: fac.id,
                facility_name: fac.name,
                medicine_id: m.medicine_id,
                medicine_name: m.medicine_name,
                last_verified: m.last_verified,
                usable_stock: m.usable_stock,
                unit: m.unit,
              });
            }
          }
        }
        setStaleItems(stale);
      })
      .catch((err) => {
        if (active) onNotify(err.message, "error");
      });
    return () => {
      active = false;
    };
  }, [workspace, refreshKey]);

  const selectedMed = meta?.medicines?.find((m) => m.id === medicineId);
  const phcFacilities = (meta?.facilities || []).filter((f) => f.type === "phc");

  // --- Handlers: Tab 1 (Stock) ---
  const handleManualSubmit = async (e) => {
    e.preventDefault();
    if (!facilityId) {
      onNotify("Add at least one facility in District Setup first.", "error");
      return;
    }
    if (!batchCode.trim()) {
      onNotify("Please enter a batch code.", "error");
      return;
    }
    setSubmitting(true);
    try {
      await api.createStockEntry({
        facility_id: facilityId,
        medicine_id: medicineId,
        batch_code: batchCode.trim(),
        quantity: parseInt(quantity, 10),
        expiry_date: expiryDate,
        unit_price: unitPrice ? parseFloat(unitPrice) : null,
        supplier_name: supplierName.trim() || "District Supplier",
        confirm_count: confirmCount,
      });
      onNotify("Stock batch saved and dashboard recalculated.");
      setBatchCode("");
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCsvUpload = async (e) => {
    e.preventDefault();
    if (!csvFile) return;
    setUploading(true);
    setUploadResult(null);
    try {
      const res = await api.uploadStockCsv(csvFile);
      setUploadResult(res);
      onNotify(`Stock CSV imported: ${res.inserted} batch(es) added.`);
      setCsvFile(null);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setUploading(false);
    }
  };

  const handleVerify = async (item) => {
    try {
      await api.verifyStock(item.facility_id, item.medicine_id);
      onNotify(`Confirmed count for ${item.facility_name} — ${item.medicine_name}.`);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    }
  };

  const handleSaveEstimate = async (medId, clear = false) => {
    if (!estFacilityId) return;
    const key = `${estFacilityId}:${medId}`;
    const raw = clear ? "" : (estInputs[key] || "").trim();
    let val = null;
    if (!clear && raw !== "") {
      val = parseFloat(raw);
      if (Number.isNaN(val) || val < 0) {
        onNotify("Enter a valid non-negative number for estimated daily use.", "error");
        return;
      }
    }
    setSavingEstMedId(medId);
    try {
      const res = await api.setEstimatedDemand({
        facility_id: estFacilityId,
        medicine_id: medId,
        estimated_daily_use: val,
      });
      onNotify(res.message);
      if (clear) {
        setEstInputs((prev) => ({ ...prev, [key]: "" }));
      }
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSavingEstMedId("");
    }
  };

  // --- Handlers: Tab 2 (Daily Consumption) ---
  const handleConsumptionSubmit = async (e) => {
    e.preventDefault();
    if (!consFacilityId) {
      onNotify("Add at least one PHC in District Setup first.", "error");
      return;
    }
    setConsSaving(true);
    try {
      await api.logConsumption({
        facility_id: consFacilityId,
        medicine_id: consMedId,
        date: consDate,
        quantity_used: consStockout ? 0 : parseInt(consQty, 10),
        is_stockout: consStockout,
      });
      onNotify(
        consStockout
          ? "Stockout day logged (excluded from 60-day baseline demand)."
          : "Daily consumption saved and demand recalculated."
      );
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setConsSaving(false);
    }
  };

  const handleConsumptionCsvUpload = async (e) => {
    e.preventDefault();
    if (!consCsvFile) return;
    setConsUploading(true);
    setConsUploadResult(null);
    try {
      const res = await api.uploadConsumptionCsv(consCsvFile);
      setConsUploadResult(res);
      onNotify(`Consumption CSV imported: ${res.inserted} row(s) saved.`);
      setConsCsvFile(null);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setConsUploading(false);
    }
  };

  // --- Handlers: Tab 3 (Live District & Facilities Setup) ---
  const handleStartLiveMode = async (e) => {
    e.preventDefault();
    if (!liveDistrictName.trim()) {
      onNotify("Enter a district name first.", "error");
      return;
    }
    setSwitchingMode(true);
    try {
      const res = await api.startLiveMode(liveDistrictName.trim());
      onNotify(res.message);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSwitchingMode(false);
    }
  };

  const handleRestoreSample = async () => {
    setSwitchingMode(true);
    try {
      await api.resetSampleData();
      onNotify("Switched back to Sample Demo Mode.");
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSwitchingMode(false);
    }
  };

  const handleAddFacility = async (e) => {
    e.preventDefault();
    setSavingFac(true);
    try {
      const res = await api.upsertFacility({
        id: newFacId.trim(),
        name: newFacName.trim(),
        type: newFacType,
        lat: parseFloat(newFacLat),
        lon: parseFloat(newFacLon),
        block: newFacBlock.trim(),
      });
      onNotify(res.message);
      setNewFacId("");
      setNewFacName("");
      setNewFacBlock("");
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setSavingFac(false);
    }
  };

  const handleFacCsvUpload = async (e) => {
    e.preventDefault();
    if (!facCsvFile) return;
    setFacUploading(true);
    setFacUploadResult(null);
    try {
      const res = await api.uploadFacilitiesCsv(facCsvFile);
      setFacUploadResult(res);
      onNotify(`Facilities CSV imported: ${res.inserted} facility(ies) added.`);
      setFacCsvFile(null);
      onDataChanged();
    } catch (err) {
      onNotify(err.message, "error");
    } finally {
      setFacUploading(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header + Sub-Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-bold text-slate-900">
              {isLive ? "Live Pilot Stock & Daily Entry" : "Stock Entry & Real-World Data Hub"}
            </h1>
            <SampleDataBadge workspace={workspace} isSample={isSampleData} />
          </div>
          <p className="mt-0.5 text-sm text-slate-600">
            {isLive
              ? 'Step 1: Add stock → Step 2: Enter estimated daily use (cold start) → Step 3: Log daily "issued today".'
              : "Log stock batches, daily consumption, stockout days, or switch to Live District Mode with your own PHCs."}
          </p>
        </div>

        <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          {(isLive
            ? [
                { id: "stock", label: "1. Stock Batches", icon: PlusCircle },
                { id: "estimated", label: "2. Estimated Daily Use", icon: Gauge },
                { id: "consumption", label: "3. Issued Today", icon: Activity },
              ]
            : [
                { id: "stock", label: "Stock Batches & Counts", icon: PlusCircle },
                { id: "consumption", label: "Daily Consumption", icon: Activity },
                { id: "district", label: "District & Live Setup", icon: Building2 },
              ]
          ).map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition ${
                  activeTab === t.id ? "bg-teal-700 text-white" : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                <Icon className="h-4 w-4" />
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {isLive && <LivePrivacyBanner />}

      {/* ================================================================= */}
      {/* TAB 1: Stock Batches, CSV Upload & Pending Count Verification     */}
      {/* ================================================================= */}
      {activeTab === "stock" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-7">
            <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
              <PlusCircle className="h-5 w-5 text-teal-700" />
              <h2 className="text-base font-bold text-slate-900">Add Stock Batch</h2>
            </div>

            <form onSubmit={handleManualSubmit} className="mt-4 space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Facility {isPhcOnly && <span className="text-xs font-normal text-slate-500">(Your PHC)</span>}
                  </label>
                  <select
                    value={facilityId}
                    disabled={isPhcOnly}
                    onChange={(e) => setFacilityId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm disabled:bg-slate-100 focus:border-teal-600 focus:outline-none"
                  >
                    {(meta?.facilities || []).length === 0 && <option value="">No facilities yet</option>}
                    {(meta?.facilities || []).map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.name} ({f.id})
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">Medicine</label>
                  <select
                    value={medicineId}
                    onChange={(e) => setMedicineId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  >
                    {(meta?.medicines || []).map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name} ({m.unit})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Batch Code</label>
                  <input
                    type="text"
                    required
                    placeholder="e.g. ORS-2026-901"
                    value={batchCode}
                    onChange={(e) => setBatchCode(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Quantity ({selectedMed?.unit || "units"})
                  </label>
                  <input
                    type="number"
                    min="0"
                    required
                    value={quantity}
                    onChange={(e) => setQuantity(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Expiry Date</label>
                  <input
                    type="date"
                    required
                    value={expiryDate}
                    onChange={(e) => setExpiryDate(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Unit Price (₹) {isLive && <span className="text-xs font-normal text-slate-500">(optional)</span>}
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    placeholder={isLive ? "Optional" : selectedMed ? String(selectedMed.default_unit_price) : "0"}
                    value={unitPrice}
                    onChange={(e) => setUnitPrice(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Supplier Name {isLive && <span className="text-xs font-normal text-slate-500">(optional)</span>}
                  </label>
                  <input
                    type="text"
                    required={!isLive}
                    placeholder={isLive ? "Optional (default: District Supplier)" : ""}
                    value={supplierName}
                    onChange={(e) => setSupplierName(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>
              </div>

              <label className="flex items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={confirmCount}
                  onChange={(e) => setConfirmCount(e.target.checked)}
                  className="h-4 w-4 rounded accent-teal-700"
                />
                Mark physical stock count as verified today (clears &ldquo;Needs count&rdquo;)
              </label>

              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-teal-700 px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-teal-800 disabled:opacity-50 sm:w-auto"
              >
                {submitting ? "Saving..." : "Save Stock Batch"}
              </button>
            </form>
          </div>

          <div className="space-y-5 lg:col-span-5">
            {/* Bulk Stock CSV Upload */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Upload className="h-5 w-5 text-teal-700" />
                  <h2 className="text-base font-bold text-slate-900">Bulk Stock CSV Upload</h2>
                </div>
                <a
                  href={api.getSampleCsvUrl(workspace)}
                  download="dawasetu_sample_stock.csv"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-teal-200 bg-teal-50 px-2.5 py-1.5 text-xs font-semibold text-teal-800 hover:bg-teal-100"
                >
                  <Download className="h-3.5 w-3.5" />
                  Sample CSV
                </a>
              </div>

              <p className="mt-3 text-xs text-slate-600">
                Columns: <code>facility_id, medicine_name, batch_code, quantity, expiry_date, unit_price, supplier_name</code>
              </p>

              <form onSubmit={handleCsvUpload} className="mt-3 space-y-3">
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
                  className="block w-full rounded-lg border border-dashed border-slate-300 bg-slate-50 p-3 text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-teal-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-teal-800"
                />
                <button
                  type="submit"
                  disabled={!csvFile || uploading}
                  className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-40"
                >
                  {uploading ? "Uploading..." : "Upload Stock CSV"}
                </button>
              </form>

              {uploadResult && (
                <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                  <div className="font-semibold">Imported {uploadResult.inserted} row(s).</div>
                  {uploadResult.errors?.length > 0 && (
                    <ul className="mt-1 list-disc pl-4 text-rose-700">
                      {uploadResult.errors.map((err, idx) => (
                        <li key={idx}>{err}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>

            {/* Pending "Needs count" Confirmations */}
            <div className="rounded-xl border border-amber-200 bg-white p-5 shadow-sm">
              <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
                <ClipboardCheck className="h-5 w-5 text-amber-600" />
                <h2 className="text-base font-bold text-slate-900">
                  Pending Count Confirmations ({staleItems.length})
                </h2>
              </div>

              {staleItems.length === 0 ? (
                <div className="mt-4 flex items-center gap-2 text-sm text-emerald-700">
                  <CheckCircle2 className="h-4 w-4" />
                  All PHC stock counts verified within the last 7 days.
                </div>
              ) : (
                <div className="mt-3 space-y-2.5">
                  {staleItems.map((item) => (
                    <div
                      key={`${item.facility_id}-${item.medicine_id}`}
                      className="flex items-center justify-between gap-2 rounded-lg border border-amber-100 bg-amber-50/70 p-3 text-xs"
                    >
                      <div>
                        <div className="font-semibold text-slate-900">
                          {item.facility_name} — {item.medicine_name}
                        </div>
                        <div className="text-slate-600">
                          Usable: {item.usable_stock} {item.unit} • Last verified: {item.last_verified || "Never"}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleVerify(item)}
                        className="shrink-0 rounded-md bg-amber-600 px-2.5 py-1.5 font-semibold text-white hover:bg-amber-700"
                      >
                        Confirm Count
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* LIVE COLD START TAB: Estimated Daily Use (<14 days real data)     */}
      {/* ================================================================= */}
      {isLive && activeTab === "estimated" && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <div className="flex items-center gap-2">
                <Gauge className="h-5 w-5 text-violet-700" />
                <h2 className="text-base font-bold text-slate-900">Estimated Daily Use (Cold Start)</h2>
                <EstimatedBadge />
              </div>
              <p className="mt-1 text-xs text-slate-600">
                Until a medicine has <strong>14 real days</strong> of logged consumption, DawaSetu uses your estimated
                daily use and labels results <strong>&ldquo;Estimated&rdquo;</strong>. Once 14 real days are logged,
                DawaSetu automatically switches to real 60-day consumption.
              </p>
            </div>

            <div className="w-full sm:w-64">
              <label className="block text-xs font-semibold text-slate-600">PHC</label>
              <select
                value={estFacilityId}
                disabled={isPhcOnly}
                onChange={(e) => setEstFacilityId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-100 focus:border-teal-600 focus:outline-none"
              >
                {phcFacilities.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name} ({f.id})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="mt-4 divide-y divide-slate-100">
            {(meta?.medicines || []).map((med) => {
              const key = `${estFacilityId}:${med.id}`;
              const facDash = dashFacilities.find((f) => f.id === estFacilityId);
              const medDash = facDash?.medicines?.find((m) => m.medicine_id === med.id);
              const realDays = medDash?.real_consumption_days ?? 0;
              const usingReal = realDays >= (meta?.cold_start_min_days || 14);
              return (
                <div
                  key={med.id}
                  className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm"
                >
                  <div>
                    <div className="flex items-center gap-2 font-semibold text-slate-900">
                      <span>{med.name}</span>
                      <span className="text-xs font-normal text-slate-500">({med.unit}/day)</span>
                      {usingReal ? (
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                          Real demand active ({realDays}d)
                        </span>
                      ) : (
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                          {realDays}/14 real days logged
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      type="number"
                      min="0"
                      step="0.5"
                      placeholder="e.g. 10"
                      value={estInputs[key] ?? ""}
                      onChange={(e) =>
                        setEstInputs((prev) => ({ ...prev, [key]: e.target.value }))
                      }
                      className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm focus:border-teal-600 focus:outline-none"
                    />
                    <button
                      type="button"
                      disabled={savingEstMedId === med.id}
                      onClick={() => handleSaveEstimate(med.id, false)}
                      className="inline-flex items-center gap-1 rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
                    >
                      <Save className="h-3.5 w-3.5" />
                      {savingEstMedId === med.id ? "Saving..." : "Save"}
                    </button>
                    {estInputs[key] && (
                      <button
                        type="button"
                        disabled={savingEstMedId === med.id}
                        onClick={() => handleSaveEstimate(med.id, true)}
                        className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 2: Daily Consumption Entry ("Issued Today") & CSV Import      */}
      {/* ================================================================= */}
      {activeTab === "consumption" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-7">
            <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
              <Activity className="h-5 w-5 text-teal-700" />
              <h2 className="text-base font-bold text-slate-900">
                {isLive ? 'Log Daily "Issued Today"' : "Log Daily PHC Consumption"}
              </h2>
            </div>

            <p className="mt-2 text-xs text-slate-600">
              {isLive
                ? "Enter stock counts issued today (no patient data). If a medicine was out of stock, tick the stockout checkbox so that day is excluded from the average."
                : "Record units dispensed on a given day. If the PHC had a stockout, tick the stockout checkbox so that day is excluded from the 60-day baseline demand average."}
            </p>

            <form onSubmit={handleConsumptionSubmit} className="mt-4 space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    PHC {isPhcOnly && <span className="text-xs font-normal text-slate-500">(Your PHC)</span>}
                  </label>
                  <select
                    value={consFacilityId}
                    disabled={isPhcOnly}
                    onChange={(e) => setConsFacilityId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm disabled:bg-slate-100 focus:border-teal-600 focus:outline-none"
                  >
                    {phcFacilities.length === 0 && <option value="">No PHCs yet</option>}
                    {phcFacilities.map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.name} ({f.id})
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">Medicine</label>
                  <select
                    value={consMedId}
                    onChange={(e) => setConsMedId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  >
                    {(meta?.medicines || []).map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name} ({m.unit})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Date</label>
                  <input
                    type="date"
                    required
                    value={consDate}
                    onChange={(e) => setConsDate(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-teal-600 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    {isLive ? "Quantity Issued Today" : "Quantity Dispensed"}
                  </label>
                  <input
                    type="number"
                    min="0"
                    disabled={consStockout}
                    required={!consStockout}
                    value={consStockout ? "0" : consQty}
                    onChange={(e) => setConsQty(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm disabled:bg-slate-100 focus:border-teal-600 focus:outline-none"
                  />
                </div>
              </div>

              <label className="flex items-center gap-2.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-sm text-amber-950">
                <input
                  type="checkbox"
                  checked={consStockout}
                  onChange={(e) => setConsStockout(e.target.checked)}
                  className="h-4 w-4 rounded accent-amber-700"
                />
                Stockout day (medicine was out of stock — exclude from 60-day average)
              </label>

              <button
                type="submit"
                disabled={consSaving}
                className="w-full rounded-lg bg-teal-700 px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-teal-800 disabled:opacity-50 sm:w-auto"
              >
                {consSaving ? "Saving..." : "Record Daily Usage"}
              </button>
            </form>
          </div>

          {/* Bulk Consumption CSV Upload */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-5">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2">
                <Upload className="h-5 w-5 text-teal-700" />
                <h2 className="text-base font-bold text-slate-900">Bulk Consumption CSV</h2>
              </div>
              <a
                href={api.getConsumptionSampleCsvUrl(workspace)}
                download="dawasetu_consumption_template.csv"
                className="inline-flex items-center gap-1.5 rounded-lg border border-teal-200 bg-teal-50 px-2.5 py-1.5 text-xs font-semibold text-teal-800 hover:bg-teal-100"
              >
                <Download className="h-3.5 w-3.5" />
                Sample CSV
              </a>
            </div>

            <p className="mt-3 text-xs text-slate-600">
              Upload up to 6 months of historical PHC dispense registers (e-Aushadhi / HMIS export).
              <br />
              Columns: <code>facility_id, medicine_name, date, quantity_used, is_stockout</code>
            </p>

            <form onSubmit={handleConsumptionCsvUpload} className="mt-3 space-y-3">
              <input
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => setConsCsvFile(e.target.files?.[0] || null)}
                className="block w-full rounded-lg border border-dashed border-slate-300 bg-slate-50 p-3 text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-teal-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-teal-800"
              />
              <button
                type="submit"
                disabled={!consCsvFile || consUploading}
                className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-40"
              >
                {consUploading ? "Importing..." : "Upload Consumption CSV"}
              </button>
            </form>

            {consUploadResult && (
              <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                <div className="font-semibold">Imported {consUploadResult.inserted} consumption row(s).</div>
                {consUploadResult.errors?.length > 0 && (
                  <ul className="mt-1 list-disc pl-4 text-rose-700">
                    {consUploadResult.errors.map((err, idx) => (
                      <li key={idx}>{err}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 3: District & Facilities Setup (Switch to Live Mode)          */}
      {/* ================================================================= */}
      {activeTab === "district" && (
        <div className="space-y-5">
          {/* Mode Switch Banner */}
          <div
            className={`rounded-xl border p-5 shadow-sm ${
              isSampleData ? "border-amber-200 bg-amber-50/70" : "border-emerald-200 bg-emerald-50/70"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="flex items-center gap-2">
                  <Radio className={`h-5 w-5 ${isSampleData ? "text-amber-700" : "text-emerald-700"}`} />
                  <h2 className="text-base font-bold text-slate-900">
                    Current Mode: {isSampleData ? "Sample Demo Mode" : `Live District Mode (${meta?.district_name})`}
                  </h2>
                </div>
                <p className="mt-1 text-xs text-slate-700">
                  {isSampleData
                    ? "Switch to Live District Mode to clear synthetic demo data and onboard your real district warehouse, PHCs, stock batches, and daily consumption."
                    : "You are running on real district data. The map automatically centers on your uploaded PHCs."}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <form onSubmit={handleStartLiveMode} className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    required
                    value={liveDistrictName}
                    onChange={(e) => setLiveDistrictName(e.target.value)}
                    placeholder="e.g. Jaipur District"
                    className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={switchingMode}
                    className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
                  >
                    {isSampleData ? "Start Live District" : "Reset Live District"}
                  </button>
                </form>

                {!isSampleData && (
                  <button
                    type="button"
                    disabled={switchingMode}
                    onClick={handleRestoreSample}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <RotateCcw className="h-4 w-4" />
                    Back to Sample Data
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Add Single Real Warehouse or PHC */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-7">
              <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
                <Building2 className="h-5 w-5 text-teal-700" />
                <h2 className="text-base font-bold text-slate-900">Add / Update Warehouse or PHC</h2>
              </div>

              <form onSubmit={handleAddFacility} className="mt-4 space-y-4">
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div>
                    <label className="block text-sm font-medium text-slate-700">Facility ID</label>
                    <input
                      type="text"
                      required
                      placeholder="e.g. JPR-PHC-05"
                      value={newFacId}
                      onChange={(e) => setNewFacId(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-sm font-medium text-slate-700">Facility Name</label>
                    <input
                      type="text"
                      required
                      placeholder="e.g. PHC Sanganer"
                      value={newFacName}
                      onChange={(e) => setNewFacName(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
                  <div>
                    <label className="block text-sm font-medium text-slate-700">Type</label>
                    <select
                      value={newFacType}
                      onChange={(e) => setNewFacType(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    >
                      <option value="phc">PHC</option>
                      <option value="warehouse">Warehouse</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-700">Latitude</label>
                    <input
                      type="number"
                      step="0.0001"
                      required
                      value={newFacLat}
                      onChange={(e) => setNewFacLat(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-700">Longitude</label>
                    <input
                      type="number"
                      step="0.0001"
                      required
                      value={newFacLon}
                      onChange={(e) => setNewFacLon(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-700">Block</label>
                    <input
                      type="text"
                      placeholder="e.g. Sanganer"
                      value={newFacBlock}
                      onChange={(e) => setNewFacBlock(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={savingFac}
                  className="rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
                >
                  {savingFac ? "Saving..." : "Save Facility"}
                </button>
              </form>
            </div>

            {/* Bulk Facilities CSV Upload */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-5">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Upload className="h-5 w-5 text-teal-700" />
                  <h2 className="text-base font-bold text-slate-900">Bulk Facilities CSV</h2>
                </div>
                <a
                  href={api.facilitiesSampleCsvUrl}
                  download="dawasetu_facilities_template.csv"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-teal-200 bg-teal-50 px-2.5 py-1.5 text-xs font-semibold text-teal-800 hover:bg-teal-100"
                >
                  <Download className="h-3.5 w-3.5" />
                  Jaipur CSV Template
                </a>
              </div>

              <p className="mt-3 text-xs text-slate-600">
                Upload all district warehouses &amp; PHCs at once (scales easily to 170+ Jaipur PHCs).
                <br />
                Columns: <code>id, name, type, lat, lon, block</code>
              </p>

              <form onSubmit={handleFacCsvUpload} className="mt-3 space-y-3">
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => setFacCsvFile(e.target.files?.[0] || null)}
                  className="block w-full rounded-lg border border-dashed border-slate-300 bg-slate-50 p-3 text-xs text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-teal-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-teal-800"
                />
                <button
                  type="submit"
                  disabled={!facCsvFile || facUploading}
                  className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-40"
                >
                  {facUploading ? "Uploading..." : "Upload Facilities CSV"}
                </button>
              </form>

              {facUploadResult && (
                <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                  <div className="font-semibold">Imported {facUploadResult.inserted} facility(ies).</div>
                  {facUploadResult.errors?.length > 0 && (
                    <ul className="mt-1 list-disc pl-4 text-rose-700">
                      {facUploadResult.errors.map((err, idx) => (
                        <li key={idx}>{err}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
