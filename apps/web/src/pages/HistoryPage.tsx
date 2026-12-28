import React, { useEffect, useState } from 'react';
import { CheckCircle2, Play, RefreshCw, Trash2, XCircle } from 'lucide-react';

interface Props {
  onReplay: (cmd: string) => void;
}

export const HistoryPage: React.FC<Props> = ({ onReplay }) => {
  const [chatRows, setChatRows] = useState<any[]>([]);
  const [chatFilter, setChatFilter] = useState<string>('all');
  const [graphRuns, setGraphRuns] = useState<any[]>([]);
  const [traces, setTraces] = useState<any[]>([]);
  const [skills, setSkills] = useState<any[]>([]);
  const [cacheItems, setCacheItems] = useState<any[]>([]);
  const [msg, setMsg] = useState('');

  async function refresh() {
    const [ch, g, d, s, c] = await Promise.all([
      fetch('/api/settings/history/chat?limit=120').then((r) => r.json()).catch(() => []),
      fetch('/api/graph/history').then((r) => r.json()).catch(() => []),
      fetch('/api/settings/decision').then((r) => r.json()).catch(() => ({ recent_traces: [] })),
      fetch('/api/skills').then((r) => r.json()).catch(() => []),
      fetch('/api/memory/cache').then((r) => r.json()).catch(() => []),
    ]);
    setChatRows(Array.isArray(ch) ? ch : []);
    setGraphRuns(Array.isArray(g) ? g : []);
    setTraces(Array.isArray(d?.recent_traces) ? d.recent_traces : []);
    setSkills(Array.isArray(s) ? s : []);
    setCacheItems(Array.isArray(c) ? c : []);
  }

  async function clearChat() {
    await fetch('/api/settings/history/chat', { method: 'DELETE' });
    setMsg('Cleared durable chat history.');
    refresh();
  }

  async function deleteChat(id: number) {
    await fetch(`/api/settings/history/chat/${id}`, { method: 'DELETE' });
    refresh();
  }

  useEffect(() => {
    refresh();
  }, []);

  async function clearRuns() {
    await fetch('/api/graph/history', { method: 'DELETE' });
    refresh();
  }

  async function maintainSkills() {
    const r = await fetch('/api/skills/maintain', { method: 'POST' }).then((x) => x.json());
    setMsg(`SkillOps maintenance complete: ${r.active_skills ?? 0} active, ${r.degraded_skills ?? 0} degraded, ${(r.retired_now || []).length} retired.`);
    refresh();
  }

  async function removeSkill(id: string) {
    await fetch(`/api/skills/${encodeURIComponent(id)}`, { method: 'DELETE' });
    refresh();
  }

  async function clearCache() {
    await fetch('/api/memory/cache', { method: 'DELETE' });
    setMsg('Cleared local Task Cache Memory.');
    refresh();
  }

  async function deleteCacheEntry(key: string) {
    await fetch(`/api/memory/cache/${encodeURIComponent(key)}`, { method: 'DELETE' });
    refresh();
  }

  return (
    <div className="space-y-6 pb-24 max-w-4xl mx-auto">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-white">History &amp; Skills</h1>
          <p className="text-xs text-zinc-400">Evolving SkillOps library, browser Step-Graphs, and recent local decisions.</p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={maintainSkills}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#121216] hover:border-red-500/40 px-3 py-1.5 text-xs text-zinc-200"
          >
            <RefreshCw className="w-3.5 h-3.5 text-red-400" /> Maintain Skills
          </button>
          {graphRuns.length > 0 && (
            <button
              onClick={clearRuns}
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#121216] hover:bg-red-950/30 px-3 py-1.5 text-xs text-zinc-300"
            >
              <Trash2 className="w-3.5 h-3.5" /> Clear Runs
            </button>
          )}
        </div>
      </div>

      {msg && (
        <div className="rounded-xl border border-red-500/25 bg-red-950/20 px-4 py-2 text-xs text-zinc-200">{msg}</div>
      )}

      {/* Durable SQLite Chat & Command History */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Chat &amp; Command History (Saved Locally)
          </h2>
          <div className="flex items-center gap-1.5">
            {['all', 'desktop_mic', 'mobile_queue', 'mobile_lan', 'desktop_ui'].map((src) => (
              <button
                key={src}
                onClick={() => setChatFilter(src)}
                className={`rounded-md px-2 py-0.5 text-[10px] font-mono border transition ${
                  chatFilter === src
                    ? 'border-red-500/50 bg-red-950/40 text-red-200'
                    : 'border-white/10 bg-[#121216] text-zinc-400 hover:text-white'
                }`}
              >
                {src}
              </button>
            ))}
            {chatRows.length > 0 && (
              <button
                onClick={clearChat}
                className="ml-2 text-[11px] text-zinc-400 hover:text-red-400 underline underline-offset-2"
              >
                Clear Chat
              </button>
            )}
          </div>
        </div>
        {chatRows.filter((r) => chatFilter === 'all' || r.source === chatFilter).length === 0 ? (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-4 text-xs text-zinc-500">
            No saved chat or mic commands yet. Every Mic, Dashboard, and Mobile command is persisted in SQLite.
          </div>
        ) : (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] divide-y divide-white/[0.06] max-h-96 overflow-y-auto">
            {chatRows
              .filter((r) => chatFilter === 'all' || r.source === chatFilter)
              .map((row) => (
                <div key={row.id} className="p-3.5 flex items-start justify-between gap-3 text-xs">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono text-zinc-500">
                      <span className={row.role === 'user' ? 'text-red-300' : 'text-zinc-300'}>{row.role}</span>
                      <span>· {row.source}</span>
                      {row.provider && <span>· {row.provider}</span>}
                      <span>· {row.status}</span>
                      {row.role === 'assistant' && row.latency_ms > 0 && <span>· {Math.round(row.latency_ms)} ms</span>}
                      {row.created_at && <span>· {String(row.created_at).slice(0, 19).replace('T', ' ')}</span>}
                    </div>
                    <div className="text-zinc-100 whitespace-pre-wrap break-words">{row.content}</div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {row.role === 'user' && (
                      <button
                        onClick={() => onReplay(row.content)}
                        className="text-zinc-400 hover:text-white p-1"
                        title="Replay command"
                      >
                        <Play className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      onClick={() => deleteChat(row.id)}
                      className="text-zinc-500 hover:text-red-400 p-1"
                      title="Delete message"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
          </div>
        )}
      </section>

      {/* SkillOps Evolving Library */}
      <section className="space-y-3">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
          SkillOps Library (personal/skills/)
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {skills.map((sk) => (
            <div key={sk.skill_id} className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-4 space-y-2">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-sm font-medium text-white truncate">{sk.name}</div>
                  <div className="text-[10px] font-mono text-zinc-500">
                    {sk.skill_id} · {sk.status} · ok:{sk.success_count} fail:{sk.failure_count}
                  </div>
                </div>
                <button
                  onClick={() => removeSkill(sk.skill_id)}
                  className="text-zinc-500 hover:text-red-400 p-1"
                  title="Delete skill"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="text-[11px] text-zinc-400">{sk.precondition}</div>
              <div className="text-[10px] font-mono text-zinc-500 bg-[#09090b] border border-white/[0.06] rounded-lg px-2.5 py-1.5">
                Validator: {sk.validator}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Local Task Cache Memory */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Task Cache Memory (personal/memory/)
          </h2>
          {cacheItems.length > 0 && (
            <button
              onClick={clearCache}
              className="text-[11px] text-zinc-400 hover:text-red-400 underline underline-offset-2"
            >
              Clear Cache
            </button>
          )}
        </div>
        {cacheItems.length === 0 ? (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-4 text-xs text-zinc-500">
            No cached tasks yet. Verified completed tasks are saved automatically for instant reference.
          </div>
        ) : (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] divide-y divide-white/[0.06]">
            {cacheItems.map((it) => (
              <div key={it.key} className="p-3.5 flex items-center justify-between gap-3 text-xs">
                <div className="min-w-0">
                  <div className="text-zinc-100 font-medium truncate">{it.command}</div>
                  <div className="text-[10px] font-mono text-zinc-500">
                    {it.status} · {it.provider} · hits:{it.hit_count} · ok:{it.success_count}
                  </div>
                </div>
                <button
                  onClick={() => deleteCacheEntry(it.key)}
                  className="text-zinc-500 hover:text-red-400 p-1 shrink-0"
                  title="Remove cached task"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Browser Step-Graph Runs</h2>
        {graphRuns.length === 0 ? (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 text-xs text-zinc-500">
            No multi-step browser tasks run yet.
          </div>
        ) : (
          graphRuns.map((run) => (
            <div key={run.run_id} className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-4 space-y-2.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-sm font-medium text-white">{run.goal}</div>
                  <div className="text-[11px] font-mono text-zinc-500">
                    {run.planner} · {run.status} · {run.source}
                  </div>
                </div>
                <button
                  onClick={() => onReplay(run.goal)}
                  className="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] hover:bg-red-600 px-3 py-1.5 text-[11px] font-medium text-white shrink-0 transition"
                >
                  <Play className="w-3 h-3 fill-white" /> Replay
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(run.steps || []).map((s: any) => (
                  <span
                    key={s.id}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#09090b] border border-white/[0.06] px-2 py-1 text-[11px] text-zinc-300"
                  >
                    {s.status === 'passed' ? (
                      <CheckCircle2 className="w-3 h-3 text-red-400" />
                    ) : (
                      <XCircle className="w-3 h-3 text-zinc-500" />
                    )}
                    {s.label}
                  </span>
                ))}
              </div>
              {run.message && <div className="text-xs text-zinc-400">{run.message}</div>}
            </div>
          ))
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Recent Laya System 1 Decisions</h2>
        {traces.length === 0 ? (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 text-xs text-zinc-500">
            No decisions recorded in this session yet.
          </div>
        ) : (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] divide-y divide-white/[0.06]">
            {traces.map((t, i) => (
              <div key={i} className="p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="text-zinc-200 font-medium truncate max-w-md">{t.command_preview}</div>
                <div className="flex flex-wrap gap-1.5 font-mono text-[10px] text-zinc-400">
                  <span className="rounded bg-[#18181d] px-2 py-0.5">{t.source}</span>
                  <span className="rounded bg-[#18181d] px-2 py-0.5">S1: {t.system1_route}</span>
                  <span className="rounded bg-[#18181d] px-2 py-0.5">{Math.round((t.confidence || 0) * 100)}%</span>
                  <span className="rounded bg-[#18181d] px-2 py-0.5">risk: {t.risk_tier}</span>
                  <span className="rounded bg-[#18181d] px-2 py-0.5">{t.latency_ms} ms</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
