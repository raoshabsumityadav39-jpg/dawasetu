import React, { useEffect, useState } from "react";
import {
  ArrowLeftRight,
  BarChart3,
  ClipboardPlus,
  LayoutDashboard,
  RotateCcw,
  Settings2,
  ShieldAlert,
} from "lucide-react";
import {
  api,
  getLiveAccount,
  getWorkspace,
  setLiveAccount as persistLiveAccount,
  setWorkspace as persistWorkspace,
} from "./api";
import { SampleDataBadge } from "./components/SampleBadge";
import DashboardPage from "./pages/DashboardPage";
import ExpiryClaimsPage from "./pages/ExpiryClaimsPage";
import ImpactPage from "./pages/ImpactPage";
import PilotAdminPage from "./pages/PilotAdminPage";
import StockEntryPage from "./pages/StockEntryPage";
import TransfersPage from "./pages/TransfersPage";

const BASE_NAV_ITEMS = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "transfers", label: "Transfers", icon: ArrowLeftRight },
  { id: "stock", label: "Stock & Data", icon: ClipboardPlus },
  { id: "expiry", label: "Expiry & Claims", icon: ShieldAlert },
  { id: "impact", label: "Impact", icon: BarChart3 },
];

const DEFAULT_LIVE_USERS = {
  Officer: { account: "Officer", role: "officer", facility_id: null, display_name: "District Officer" },
  PHC1: { account: "PHC1", role: "phc", facility_id: "LIVE-PHC-1", display_name: "PHC 1" },
  PHC2: { account: "PHC2", role: "phc", facility_id: "LIVE-PHC-2", display_name: "PHC 2" },
};

export default function App() {
  const [workspace, setWorkspaceState] = useState(() => getWorkspace());
  const [liveAccount, setLiveAccountState] = useState(() => getLiveAccount());
  const [liveAccounts, setLiveAccounts] = useState([
    { account: "Officer", role: "officer", facility_id: null, label: "Officer — District Pilot Admin" },
    { account: "PHC1", role: "phc", facility_id: "LIVE-PHC-1", label: "PHC1 — PHC 1" },
    { account: "PHC2", role: "phc", facility_id: "LIVE-PHC-2", label: "PHC2 — PHC 2" },
  ]);

  const [page, setPage] = useState("dashboard");
  const [stockInitialTab, setStockInitialTab] = useState("stock");
  const [surgeLevel, setSurgeLevel] = useState(0.0);
  const [refreshKey, setRefreshKey] = useState(0);
  const [isSampleData, setIsSampleData] = useState(true);
  const [districtName, setDistrictName] = useState("District Supply Bridge");
  const [toast, setToast] = useState(null);
  const [resetting, setResetting] = useState(false);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  const switchWorkspace = (nextWs) => {
    const clean = nextWs === "live" ? "live" : "demo";
    persistWorkspace(clean);
    setWorkspaceState(clean);
    setSurgeLevel(0.0);
    setConfirmResetOpen(false);
    if (clean === "demo" && page === "admin") {
      setPage("dashboard");
    }
    setRefreshKey((k) => k + 1);
  };

  const switchLiveAccount = (nextAccount) => {
    persistLiveAccount(nextAccount);
    setLiveAccountState(nextAccount);
    if (nextAccount !== "Officer" && page === "admin") {
      setPage("dashboard");
    }
    setRefreshKey((k) => k + 1);
  };

  // Load Live account labels (shows live PHC names in dropdown)
  useEffect(() => {
    if (workspace !== "live") return;
    let active = true;
    api
      .getLiveAccounts()
      .then((res) => {
        if (active && Array.isArray(res.accounts) && res.accounts.length > 0) {
          const ordered = [
            ...res.accounts.filter((a) => a.account === "Officer"),
            ...res.accounts.filter((a) => a.account !== "Officer"),
          ];
          setLiveAccounts(ordered);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [workspace, refreshKey]);

  // Fetch workspace header metadata
  useEffect(() => {
    let active = true;
    api
      .getHealth(workspace)
      .then((res) => {
        if (!active) return;
        setIsSampleData(workspace === "demo" && Boolean(res.sample_data));
        if (res.district_name) setDistrictName(res.district_name);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [workspace, liveAccount, refreshKey]);

  const notify = (message, type = "success") => {
    setToast({ message, type, id: Date.now() });
    setTimeout(() => {
      setToast((curr) => (curr && curr.message === message ? null : curr));
    }, 4500);
  };

  const triggerRefresh = () => setRefreshKey((k) => k + 1);

  const openStockTab = (tab = "stock") => {
    setStockInitialTab(tab);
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

  const isLive = workspace === "live";
  const matchedAcc = liveAccounts.find((a) => a.account === liveAccount);
  const liveUser = isLive
    ? {
        ...(DEFAULT_LIVE_USERS[liveAccount] || DEFAULT_LIVE_USERS.Officer),
        display_name: matchedAcc?.label || DEFAULT_LIVE_USERS[liveAccount]?.display_name || "District Officer",
      }
    : null;

  const isOfficer = isLive && liveUser?.role === "officer";
  const navItems = isOfficer
    ? [...BASE_NAV_ITEMS, { id: "admin", label: "Pilot Admin & Audit", icon: Settings2 }]
    : BASE_NAV_ITEMS;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Persistent Top Navigation Shell */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          {/* Brand + Badge */}
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-teal-700 text-base font-extrabold text-white shadow-sm">
              DS
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-lg font-extrabold tracking-tight text-slate-900">DawaSetu</span>
                <SampleDataBadge workspace={workspace} isSample={isSampleData} />
              </div>
              <p className="text-[11px] text-slate-500">
                {isLive
                  ? "Enter stock counts only. No patient data."
                  : `${districtName} • No patient data`}
              </p>
            </div>
          </div>

          {/* Primary Navigation */}
          <nav className="flex flex-wrap items-center gap-1">
            {navItems.map((item) => {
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
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-2 text-sm font-medium transition ${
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

          {/* Right Controls: Demo/Live Switch + Reset (Demo) or Role Selector (Live) */}
          <div className="flex flex-wrap items-center gap-2">
            {/* Demo / Live Workspace Switch */}
            <div
              className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs font-semibold"
              role="group"
              aria-label="Workspace selector"
            >
              <button
                type="button"
                onClick={() => switchWorkspace("demo")}
                className={`rounded-md px-2.5 py-1 transition ${
                  !isLive
                    ? "bg-white text-amber-800 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Demo
              </button>
              <button
                type="button"
                onClick={() => switchWorkspace("live")}
                className={`rounded-md px-2.5 py-1 transition ${
                  isLive
                    ? "bg-emerald-700 text-white shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Live
              </button>
            </div>

            {!isLive ? (
              <button
                type="button"
                disabled={resetting}
                onClick={() => setConfirmResetOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                title="Wipe current Demo changes and re-seed sample data (never touches Live)"
              >
                <RotateCcw className={`h-3.5 w-3.5 ${resetting ? "animate-spin" : ""}`} />
                Reset demo data
              </button>
            ) : (
              <select
                aria-label="Live pilot role"
                value={liveAccount}
                onChange={(e) => switchLiveAccount(e.target.value)}
                className="rounded-lg border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-xs font-semibold text-emerald-900 focus:border-teal-600 focus:outline-none"
              >
                {liveAccounts.map((acc) => (
                  <option key={acc.account} value={acc.account}>
                    {acc.label}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>
      </header>

      {/* In-Page Confirmation Dialog for Demo Reset (Demo Workspace Only) */}
      {confirmResetOpen && !isLive && (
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
              This will wipe Demo changes and restore the 10-PHC synthetic sample dataset. Live pilot data is never affected.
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
            workspace={workspace}
            liveUser={liveUser}
            isSampleData={isSampleData}
            surgeLevel={surgeLevel}
            onSurgeChange={setSurgeLevel}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
            onOpenSetup={() => openStockTab(isLive ? "stock" : "district")}
            onOpenStockTab={openStockTab}
          />
        )}
        {page === "transfers" && (
          <TransfersPage
            workspace={workspace}
            liveUser={liveUser}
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
            workspace={workspace}
            liveUser={liveUser}
            isSampleData={isSampleData}
            initialTab={stockInitialTab}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
        {page === "expiry" && (
          <ExpiryClaimsPage
            workspace={workspace}
            liveUser={liveUser}
            isSampleData={isSampleData}
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
        {page === "impact" && (
          <ImpactPage
            workspace={workspace}
            isSampleData={isSampleData}
            surgeLevel={surgeLevel}
            onSurgeChange={setSurgeLevel}
            refreshKey={refreshKey}
            onNotify={notify}
            onOpenStockTab={openStockTab}
          />
        )}
        {page === "admin" && isOfficer && (
          <PilotAdminPage
            refreshKey={refreshKey}
            onNotify={notify}
            onDataChanged={triggerRefresh}
          />
        )}
      </main>
    </div>
  );
}
