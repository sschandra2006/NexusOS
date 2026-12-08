import React, { useState } from 'react';
import { CheckCircle2, Link2, Unplug } from 'lucide-react';
import { AccountInfo, api } from '../api/client';

interface Props {
  accounts: AccountInfo[];
  onRefresh: () => void;
}

const PLATFORM_HINTS: Record<string, string> = {
  github: 'Paste a GitHub Personal Access Token (repo, gist, read:user) to sync repos and polish READMEs.',
  linkedin: 'Paste a LinkedIn OAuth Access Token (w_member_social), or leave token blank to enable Manual Handoff mode.',
  gmail: 'Paste a Google OAuth token with gmail.readonly / gmail.compose to sync recruitment emails.',
  calendar: 'Paste a Google OAuth token with calendar.events to schedule interviews.',
  x: 'Paste an X API v2 OAuth token (tweet.write), or leave blank to use Manual Handoff mode.',
};

export const AccountsPage: React.FC<Props> = ({ accounts, onRefresh }) => {
  const [selected, setSelected] = useState<string | null>(null);
  const [label, setLabel] = useState('');
  const [token, setToken] = useState('');
  const [statusMsg, setStatusMsg] = useState('');
  const [errMsg, setErrMsg] = useState('');

  async function handleConnect(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setErrMsg('');
    setStatusMsg('');
    try {
      await api.connectAccount(selected, { account_label: label, access_token: token });
      setStatusMsg(`Updated ${selected} account connection (credentials encrypted inside personal/secrets/).`);
      setSelected(null);
      setLabel('');
      setToken('');
      onRefresh();
    } catch (err: any) {
      setErrMsg(err.message);
    }
  }

  return (
    <div className="space-y-6">
      {statusMsg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 px-4 py-2 text-sm text-emerald-300">
          {statusMsg}
        </div>
      )}
      {errMsg && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-4 py-2 text-sm text-rose-300">
          {errMsg}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {accounts.map((acc) => (
          <div key={acc.platform} className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="font-semibold uppercase text-white">{acc.platform}</div>
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                  acc.status === 'connected'
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : acc.status === 'manual_only'
                    ? 'bg-amber-500/20 text-amber-300'
                    : 'bg-slate-800 text-slate-400'
                }`}
              >
                {acc.status}
              </span>
            </div>
            <div className="text-xs text-slate-300">
              Account: <span className="text-white">{acc.account_label || 'Not configured'}</span>
            </div>
            <div className="text-xs text-slate-400">{PLATFORM_HINTS[acc.platform]}</div>
            <div className="flex gap-2 pt-2">
              <button
                onClick={() => {
                  setSelected(acc.platform);
                  setLabel(acc.account_label || '');
                  setToken('');
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3 py-1.5 text-xs font-medium text-white"
              >
                <Link2 className="w-3.5 h-3.5" /> Configure
              </button>
              {acc.status !== 'disconnected' && (
                <button
                  onClick={async () => {
                    await api.disconnectAccount(acc.platform);
                    onRefresh();
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs text-slate-200"
                >
                  <Unplug className="w-3.5 h-3.5" /> Disconnect
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {selected && (
        <form onSubmit={handleConnect} className="rounded-xl border border-indigo-500/40 bg-slate-900 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white uppercase">Connect {selected}</h3>
            <button type="button" onClick={() => setSelected(null)} className="text-xs text-slate-400 hover:text-white">
              Cancel
            </button>
          </div>
          <p className="text-xs text-slate-400">{PLATFORM_HINTS[selected]}</p>
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="Account label / handle (e.g. sschandra2006)"
            className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="Access Token / PAT (leave blank for Manual Handoff on LinkedIn/X)"
            className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <button
            type="submit"
            className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-sm font-medium text-white"
          >
            <CheckCircle2 className="w-4 h-4" /> Save Encrypted Credentials
          </button>
        </form>
      )}
    </div>
  );
};
