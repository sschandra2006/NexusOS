import React, { useEffect, useState } from 'react';
import { Check, ExternalLink, XCircle } from 'lucide-react';
import { api, ApprovalItem } from '../api/client';

export const ApprovalsPage: React.FC<{ approvals: ApprovalItem[]; onRefresh: () => void }> = ({
  approvals,
  onRefresh,
}) => {
  const [audit, setAudit] = useState<any[]>([]);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [err, setErr] = useState('');

  async function loadAudit() {
    setAudit(await api.listAudit());
  }

  useEffect(() => {
    loadAudit();
  }, [approvals]);

  async function decide(id: number, decision: string) {
    setBusyId(id);
    setErr('');
    try {
      await api.decideApproval(id, decision);
      onRefresh();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-6">
      {err && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-4 py-2 text-sm text-rose-300">
          {err}
        </div>
      )}

      <div className="space-y-3">
        <h2 className="text-base font-semibold text-white">Approval Queue (Payload-Bound External Actions)</h2>
        {approvals.length === 0 && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-400">
            No approvals queued yet. Compose a cross-platform share or propose a GitHub README update first.
          </div>
        )}
        {approvals.map((item) => (
          <div key={item.id} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white">{item.summary}</div>
                <div className="text-xs text-slate-400">
                  Platform: <span className="uppercase text-indigo-300">{item.target_platform}</span> &bull; Action:{' '}
                  {item.action_type} &bull; Hash: <span className="font-mono">{item.payload_hash.slice(0, 12)}</span>
                </div>
              </div>
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                  item.status === 'pending'
                    ? 'bg-amber-500/20 text-amber-300'
                    : item.status === 'executed'
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : 'bg-slate-800 text-slate-400'
                }`}
              >
                {item.status}
              </span>
            </div>

            <pre className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap max-h-48 overflow-y-auto">
              {String((item.payload as any)?.content || JSON.stringify(item.payload, null, 2))}
            </pre>

            {item.status === 'pending' && (
              <div className="flex gap-2">
                <button
                  onClick={() => decide(item.id, 'approve')}
                  disabled={busyId === item.id}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <Check className="w-3.5 h-3.5" /> Approve & Execute
                </button>
                <button
                  onClick={() => decide(item.id, 'reject')}
                  disabled={busyId === item.id}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600/80 hover:bg-rose-500 disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <XCircle className="w-3.5 h-3.5" /> Reject
                </button>
              </div>
            )}

            {item.status === 'executed' && item.result && (
              <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs text-slate-300 space-y-1">
                <div>Result Status: <strong className="text-emerald-300">{String(item.result.status || 'done')}</strong></div>
                {Boolean(item.result.message) && <div>{String(item.result.message)}</div>}
                {Boolean(item.result.published_url || item.result.handoff_url) && (
                  <a
                    href={String(item.result.published_url || item.result.handoff_url)}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-indigo-400 hover:underline"
                  >
                    <ExternalLink className="w-3.5 h-3.5" /> Open Platform Link
                  </a>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
        <h3 className="text-sm font-semibold text-white">Audit Log (personal/logs/audit.jsonl)</h3>
        <div className="space-y-1.5 max-h-56 overflow-y-auto text-xs font-mono">
          {audit.map((ev, i) => (
            <div key={i} className="text-slate-300">
              <span className="text-slate-500">{ev.timestamp}</span>{' '}
              <span className="text-indigo-300">{ev.event_type}</span>{' '}
              <span className="text-slate-400">{JSON.stringify(ev.detail)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
