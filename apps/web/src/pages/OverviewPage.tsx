import React, { useState } from 'react';
import { Bot, Briefcase, CheckCircle2, FolderLock, Send, ShieldCheck } from 'lucide-react';
import { api, AccountInfo, ApprovalItem, HealthInfo, JobItem } from '../api/client';

interface Props {
  health: HealthInfo | null;
  accounts: AccountInfo[];
  approvals: ApprovalItem[];
  jobs: JobItem[];
  completeness: number;
  onNavigate: (tab: string) => void;
}

export const OverviewPage: React.FC<Props> = ({
  health,
  accounts,
  approvals,
  jobs,
  completeness,
  onNavigate,
}) => {
  const [prompt, setPrompt] = useState('');
  const [messages, setMessages] = useState<Array<{ role: 'user' | 'ai'; text: string; sources?: any[] }>>([
    {
      role: 'ai',
      text: 'I am NEXUS, your local-first personal manager. Ask me about your profile, missing skills for a role, or what you should polish before applying.',
    },
  ]);
  const [loading, setLoading] = useState(false);

  const pendingApprovals = approvals.filter((a) => a.status === 'pending').length;
  const connectedCount = accounts.filter((a) => a.status === 'connected' || a.status === 'manual_only').length;

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt.trim() || loading) return;
    const text = prompt.trim();
    setPrompt('');
    setMessages((prev) => [...prev, { role: 'user', text }]);
    setLoading(true);
    try {
      const res = await api.chatAssistant(text);
      setMessages((prev) => [...prev, { role: 'ai', text: res.reply, sources: res.sources }]);
    } catch (err: any) {
      setMessages((prev) => [...prev, { role: 'ai', text: `Error: ${err.message}` }]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <FolderLock className="w-6 h-6 text-emerald-400 shrink-0" />
          <div>
            <p className="text-sm font-semibold text-emerald-300">Single Gitignored Personal Vault Active</p>
            <p className="text-xs text-slate-300 font-mono">{health?.vault_dir || 'personal/'}</p>
          </div>
        </div>
        <div className="text-xs text-slate-300 flex gap-4">
          <span>LLM: <strong className="text-white">{health?.llm.active_provider || 'loading'}</strong></span>
          <span>Indexed Chunks: <strong className="text-white">{health?.vectors.total_chunks ?? 0}</strong></span>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <button
          onClick={() => onNavigate('vault')}
          className="text-left rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-indigo-500/50 transition"
        >
          <div className="text-xs text-slate-400">Profile Completeness</div>
          <div className="mt-1 text-2xl font-bold text-white">{completeness}%</div>
          <div className="mt-2 text-xs text-indigo-400">Manage profile & resumes &rarr;</div>
        </button>

        <button
          onClick={() => onNavigate('jobs')}
          className="text-left rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-indigo-500/50 transition"
        >
          <div className="text-xs text-slate-400 flex items-center gap-1.5">
            <Briefcase className="w-3.5 h-3.5" /> Discovered Job Links
          </div>
          <div className="mt-1 text-2xl font-bold text-white">{jobs.length}</div>
          <div className="mt-2 text-xs text-indigo-400">Search web & tailor resumes &rarr;</div>
        </button>

        <button
          onClick={() => onNavigate('accounts')}
          className="text-left rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-indigo-500/50 transition"
        >
          <div className="text-xs text-slate-400 flex items-center gap-1.5">
            <CheckCircle2 className="w-3.5 h-3.5" /> Configured Accounts
          </div>
          <div className="mt-1 text-2xl font-bold text-white">{connectedCount} / {accounts.length}</div>
          <div className="mt-2 text-xs text-indigo-400">GitHub, LinkedIn, Gmail, X &rarr;</div>
        </button>

        <button
          onClick={() => onNavigate('approvals')}
          className="text-left rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-amber-500/50 transition"
        >
          <div className="text-xs text-slate-400 flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 text-amber-400" /> Pending Approvals
          </div>
          <div className="mt-1 text-2xl font-bold text-amber-300">{pendingApprovals}</div>
          <div className="mt-2 text-xs text-amber-400">Review before external actions &rarr;</div>
        </button>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
        <div className="flex items-center gap-2 mb-4">
          <Bot className="w-5 h-5 text-indigo-400" />
          <h2 className="text-base font-semibold text-white">Personal AI Assistant (Grounded in Your Vault)</h2>
        </div>

        <div className="space-y-3 max-h-80 overflow-y-auto pr-2 mb-4">
          {messages.map((m, idx) => (
            <div
              key={idx}
              className={`rounded-lg p-3 text-sm whitespace-pre-wrap ${
                m.role === 'user'
                  ? 'bg-indigo-600/20 border border-indigo-500/30 ml-8 text-indigo-100'
                  : 'bg-slate-950/70 border border-slate-800 mr-8 text-slate-200'
              }`}
            >
              {m.text}
              {m.sources && m.sources.length > 0 && (
                <div className="mt-2 pt-2 border-t border-slate-800 text-xs text-slate-400">
                  Sources: {m.sources.map((s) => s.title).join(', ')}
                </div>
              )}
            </div>
          ))}
        </div>

        <form onSubmit={handleSend} className="flex gap-2">
          <input
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Ask e.g. 'Summarize my strongest AI projects for a backend/AI internship'"
            className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3.5 py-2 text-sm text-white focus:outline-none focus:border-indigo-500"
          />
          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-2 text-sm font-medium text-white"
          >
            <Send className="w-4 h-4" /> {loading ? 'Thinking...' : 'Ask'}
          </button>
        </form>
      </div>
    </div>
  );
};
