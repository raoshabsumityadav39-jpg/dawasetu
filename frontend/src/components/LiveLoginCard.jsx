import React, { useEffect, useState } from "react";
import { KeyRound, Lock, ShieldCheck, UserCheck } from "lucide-react";
import { api } from "../api";
import { SampleDataBadge } from "./SampleBadge";

export default function LiveLoginCard({ onAuthenticated, onBackToDemo }) {
  const [accounts, setAccounts] = useState([
    { account: "PHC1", role: "phc", label: "PHC1 — PHC 1" },
    { account: "PHC2", role: "phc", label: "PHC2 — PHC 2" },
    { account: "Officer", role: "officer", label: "Officer — District Pilot Admin" },
  ]);
  const [selectedAccount, setSelectedAccount] = useState("PHC1");
  const [pin, setPin] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api
      .getLiveAccounts()
      .then((res) => {
        if (active && Array.isArray(res.accounts) && res.accounts.length > 0) {
          setAccounts(res.accounts);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!pin.trim()) {
      setError("Please enter your PIN.");
      return;
    }
    setLoading(true);
    setError("");
    try {
      const res = await api.liveLogin(selectedAccount, pin.trim());
      setPin("");
      onAuthenticated(res.token, res.user);
    } catch (err) {
      setError(err.message || "Sign-in failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="mx-auto max-w-md py-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-100 text-emerald-800">
              <Lock className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold text-slate-900">Live Pilot Sign In</h1>
              <p className="text-xs text-slate-500">Isolated 2-PHC workspace</p>
            </div>
          </div>
          <SampleDataBadge workspace="live" />
        </div>

        <div className="mt-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-900">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-700" />
          <span>Enter stock counts only. No patient data.</span>
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-700">Account</label>
            <div className="mt-1.5 space-y-2">
              {accounts.map((acc) => {
                const selected = selectedAccount === acc.account;
                return (
                  <button
                    key={acc.account}
                    type="button"
                    onClick={() => {
                      setSelectedAccount(acc.account);
                      setError("");
                    }}
                    className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left text-sm transition ${
                      selected
                        ? "border-teal-600 bg-teal-50/70 font-semibold text-teal-950"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    <span className="flex items-center gap-2">
                      <UserCheck className={`h-4 w-4 ${selected ? "text-teal-700" : "text-slate-400"}`} />
                      {acc.label}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium uppercase text-slate-600">
                      {acc.role === "officer" ? "Admin" : "PHC"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label htmlFor="live-pin-input" className="block text-sm font-medium text-slate-700">
              PIN
            </label>
            <div className="relative mt-1">
              <KeyRound className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              <input
                id="live-pin-input"
                type="password"
                inputMode="numeric"
                autoComplete="current-password"
                placeholder="Enter PIN"
                value={pin}
                onChange={(e) => setPin(e.target.value)}
                className="w-full rounded-lg border border-slate-300 py-2.5 pl-9 pr-3 text-sm focus:border-teal-600 focus:outline-none"
              />
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs font-medium text-red-800">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-teal-800 disabled:opacity-50"
          >
            {loading ? "Signing in..." : `Sign in as ${selectedAccount}`}
          </button>
        </form>

        <div className="mt-4 border-t border-slate-100 pt-3 text-center text-xs text-slate-500">
          Want to explore without a PIN?{" "}
          <button
            type="button"
            onClick={onBackToDemo}
            className="font-semibold text-teal-700 underline hover:text-teal-800"
          >
            Switch back to Demo workspace
          </button>
        </div>
      </div>
    </div>
  );
}
