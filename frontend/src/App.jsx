import React, { useEffect, useState } from "react";
import {
  ArrowLeftRight,
  BarChart3,
  ClipboardPlus,
  LayoutDashboard,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import { api } from "./api";
import { SampleDataBadge } from "./components/SampleBadge";
import DashboardPage from "./pages/DashboardPage";
import ExpiryClaimsPage from "./pages/ExpiryClaimsPage";
import ImpactPage from "./pages/ImpactPage";
import StockEntryPage from "./pages/StockEntryPage";
import TransfersPage from "./pages/TransfersPage";

const NAV_ITEMS = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "transfers", label: "Transfers", icon: ArrowLeftRight },
  { id: "stock", label: "Stock & Data", icon: ClipboardPlus },
  { id: "expiry", label: "Expiry & Claims", icon: ShieldAlert },
  { id: "impact", label: "Impact", icon: BarChart3 },
];

export default function App() {
  const [page, setPage] = useState("dashboard");
  const [stockInitialTab, setStockInitialTab] = useState("stock");
  const [surgeLevel, setSurgeLevel] = useState(0.0);
  const [refreshKey, setRefreshKey] = useState(0);
  const [isSampleData, setIsSampleData] = useState(true);
  const [districtName, setDistrictName] = useState("District Supply Bridge");
  const [toast, setToast] = useState(null);
  const [resetting, setResetting] = useState(false);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  useEffect(() => {
    api
      .getHealth()
      .then((res) => {
        setIsSampleData(Boolean(res.sample_data));
        if (res.district_name) setDistrictName(res.district_name);
      })
      .catch(() => {});
  }, [refreshKey]);

  const notify = (message, type = "success") => {
    setToast({ message, type, id: Date.now() });
    setTimeout(() => {
      setToast((curr) => (curr && curr.message === message ? null : curr));
    }, 4500);
  };

  const triggerRefresh = () => setRefreshKey((k) => k + 1);

  const openDistrictSetup = () => {
    setStockInitialTab("district");
    setPage("stock");
  };

  useEffect(() => {
    if (!confirmResetOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape" && !resetting) {
        setConfirmResetOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmResetOpen, resetting]);

  const handleResetDemo = async () => {
    setResetting(true);
    try {
      await api.resetDemoData();
      setSurgeLevel(0.0);
      setConfirmResetOpen(false);
      triggerRefresh();
      notify("Demo data reset.");
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setResetting(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Persistent Top Navigation Shell */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          {/* Brand */}
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-teal-700 text-base font-extrabold text-white shadow-sm">
              DS
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-lg font-extrabold tracking-tight text-slate-900">DawaSetu</span>
                <SampleDataBadge isSample={isSampleData} />
              </div>
              <p className="text-[11px] text-slate-500">{districtName} • No patient data</p>
            </div>
          </div>

          {/* Primary Navigation */}
          <nav className="flex flex-wrap items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = page === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    if (item.id === "stock") setStockInitialTab("stock");
                    setPage(item.id);
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition ${
                    active
                      ? "bg-teal-700 text-white shadow-sm"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          {/* Demo Reset Button */}
          <button
            type="button"
            disabled={resetting}
            onClick={() => setConfirmResetOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            title="Wipe current changes and re-seed demo data"
          >
            <RotateCcw className={`h-3.5 w-3.5 ${resetting ? "animate-spin" : ""}`} />
            Reset demo data
          </button>
        </div>
      </header>

      {/* In-Page Confirmation Dialog for Demo Reset */}
      {confirmResetOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reset-demo-title"
          onClick={() => {
            if (!resetting) setConfirmResetOpen(false);
          }}
        >
          <div
            className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-5 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h2 id="reset-demo-title" className="text-base font-bold text-slate-900">
              Reset demo data?
            </h2>
            <p className="mt-1.5 text-sm text-slate-600">
              This will wipe all current changes and restore the fresh synthetic sample dataset.
            </p>
            <div className="mt-4 flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={resetting}
                onClick={() => setConfirmResetOpen(false)}
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={resetting}
                onClick={handleResetDemo}
                className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
              >
                <RotateCcw className={`h-3.5 w-3.5 ${resetting ? "animate-spin" : ""}`} />
                {resetting ? "Resetting..." : "Confirm reset"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Toast Notification */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 max-w-md">
          <div
            className={`rounded-xl border px-4 py-3 text-sm font-medium shadow-lg ${
              toast.type === "error"
                ? "border-red-300 bg-red-600 text-white"
                : "border-teal-700 bg-slate-900 text-white"
            }`}
          >
            {toast.message}
          </div>
        </div>
      )}

      {/* Main Screen Content */}
      <main className="mx-auto max-w-7xl px-4 py-6">
        {page === "dashboard" && (
          <DashboardPage
            isSampleData={isSampleData}
            surgeLevel={surgeLevel}
            onSurgeChange={setSurgeLevel}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
            onOpenSetup={openDistrictSetup}
          />
        )}
        {page === "transfers" && (
          <TransfersPage
            isSampleData={isSampleData}
            surgeLevel={surgeLevel}
            onSurgeChange={setSurgeLevel}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
        {page === "stock" && (
          <StockEntryPage
            isSampleData={isSampleData}
            initialTab={stockInitialTab}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
        {page === "expiry" && (
          <ExpiryClaimsPage
            isSampleData={isSampleData}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
        {page === "impact" && (
          <ImpactPage
            isSampleData={isSampleData}
            surgeLevel={surgeLevel}
            onSurgeChange={setSurgeLevel}
            refreshKey={refreshKey}
            onNotify={notify}
          />
        )}
      </main>
    </div>
  );
}
