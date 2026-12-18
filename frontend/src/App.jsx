import React, { useEffect, useState } from "react";
import {
  ArrowLeftRight,
  BarChart3,
  ClipboardPlus,
  LayoutDashboard,
  LogOut,
  RotateCcw,
  Settings2,
  ShieldAlert,
} from "lucide-react";
import {
  api,
  clearLiveToken,
  getLiveToken,
  getWorkspace,
  setLiveToken,
  setWorkspace as persistWorkspace,
} from "./api";
import LiveLoginCard from "./components/LiveLoginCard";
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

export default function App() {
  const [workspace, setWorkspaceState] = useState(() => getWorkspace());
  const [liveUser, setLiveUser] = useState(null);
  const [checkingAuth, setCheckingAuth] = useState(() => getWorkspace() === "live" && Boolean(getLiveToken()));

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

  // Validate saved Live token whenever entering Live workspace
  useEffect(() => {
    if (workspace !== "live") {
      setCheckingAuth(false);
      return;
    }
    const token = getLiveToken();
    if (!token) {
      setLiveUser(null);
      setCheckingAuth(false);
      return;
    }
    let active = true;
    setCheckingAuth(true);
    api
      .liveMe()
      .then((user) => {
        if (active) setLiveUser(user);
      })
      .catch(() => {
        if (active) {
          clearLiveToken();
          setLiveUser(null);
        }
      })
      .finally(() => {
        if (active) setCheckingAuth(false);
      });
    return () => {
      active = false;
    };
  }, [workspace, refreshKey]);

  // Fetch workspace header metadata
  useEffect(() => {
    if (workspace === "live" && !liveUser) {
      setIsSampleData(false);
      setDistrictName("Live Pilot (2 PHCs)");
      return;
    }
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
  }, [workspace, liveUser, refreshKey]);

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

  const handleAuthenticated = (token, user) => {
    setLiveToken(token);
    setLiveUser(user);
    setPage("dashboard");
    triggerRefresh();
    notify(`Signed in as ${user.account} (${user.display_name}).`);
  };

  const handleLogout = async () => {
    try {
      await api.liveLogout();
    } catch {
      // ignore logout network errors
    }
    clearLiveToken();
    setLiveUser(null);
    setPage("dashboard");
    notify("Signed out of Live pilot.");
  };

  const isLive = workspace === "live";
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

          {/* Primary Navigation (hidden while Live login gate is shown) */}
          {(!isLive || liveUser) && (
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
          )}

          {/* Right Controls: Demo/Live Switch + Reset (Demo) or User/Sign Out (Live) */}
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
              liveUser && (
                <div className="flex items-center gap-2">
                  <span className="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-900">
                    {liveUser.account}: {liveUser.display_name}
                  </span>
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Sign out
                  </button>
                </div>
              )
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
        {isLive && checkingAuth ? (
          <div className="flex h-64 items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
            Checking Live pilot session...
          </div>
        ) : isLive && !liveUser ? (
          <LiveLoginCard
            onAuthenticated={handleAuthenticated}
            onBackToDemo={() => switchWorkspace("demo")}
          />
        ) : (
          <>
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
          </>
        )}
      </main>
    </div>
  );
}
