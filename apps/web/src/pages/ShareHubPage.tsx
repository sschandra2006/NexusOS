import React, { useEffect, useState } from 'react';
import { Github, Send, Sparkles } from 'lucide-react';
import { api } from '../api/client';

export const ShareHubPage: React.FC<{ onApprovalQueued: () => void }> = ({ onApprovalQueued }) => {
  const [sourceType, setSourceType] = useState('achievement');
  const [title, setTitle] = useState('');
  const [details, setDetails] = useState('');
  const [url, setUrl] = useState('');
  const [platforms, setPlatforms] = useState<string[]>(['linkedin', 'github']);
  const [drafts, setDrafts] = useState<Array<{ platform: string; title: string; content: string }>>([]);
  const [shares, setShares] = useState<any[]>([]);
  const [repos, setRepos] = useState<any[]>([]);
  const [selectedRepo, setSelectedRepo] = useState('');
  const [readmeProposal, setReadmeProposal] = useState('');
  const [msg, setMsg] = useState('');

  async function load() {
    const s = await api.listShares();
    setShares(s);
    try {
      const gh = await api.listGithubRepos();
      setRepos(gh.items || []);
      if (gh.items?.length && !selectedRepo) setSelectedRepo(gh.items[0].full_name);
    } catch {
      setRepos([]);
    }
  }

  useEffect(() => {
    load();
  }, []);

  function togglePlatform(p: string) {
    setPlatforms((prev) => (prev.includes(p) ? prev.filter((x) => x !== p) : [...prev, p]));
  }

  async function handleCompose(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim() || !details.trim() || platforms.length === 0) return;
    setMsg('');
    const res = await api.composeShare({
      source_type: sourceType,
      title: title.trim(),
      details: details.trim(),
      url: url.trim(),
      platforms,
    });
    setDrafts(res.items.map((it) => ({ platform: it.platform, title: it.title, content: it.content })));
  }

  async function handleQueueAll() {
    if (drafts.length === 0) return;
    await api.queueShare({
      source_type: sourceType,
      source_title: title,
      raw_input: details,
      items: drafts,
    });
    setMsg('Queued all platform shares in Approval Center! Review & approve them to share.');
    setDrafts([]);
    await load();
    onApprovalQueued();
  }

  async function handlePolishReadme() {
    if (!selectedRepo) return;
    const res = await api.polishGithubReadme(
      selectedRepo,
      'Make this repository README clear, structured, and professional for recruiters and engineers.'
    );
    setReadmeProposal(res.proposed_readme);
    setMsg(`Queued README.md update for ${selectedRepo} in Approval Center (#${res.approval_id}).`);
    onApprovalQueued();
  }

  return (
    <div className="space-y-6">
      {msg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 px-4 py-2.5 text-sm text-emerald-300">
          {msg}
        </div>
      )}

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-white">
            Achievement & Build Share Hub (LinkedIn & GitHub Priority)
          </h2>
          <p className="text-xs text-slate-400">
            Describe something you built or achieved once—NEXUS adapts it professionally across your selected accounts and queues a single approval batch.
          </p>
        </div>

        <form onSubmit={handleCompose} className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value)}
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
            >
              <option value="achievement">Achievement / Milestone</option>
              <option value="project">Project Build</option>
              <option value="github_release">GitHub Release</option>
            </select>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Title (e.g. Built NexusOS Personal AI Manager)"
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white md:col-span-2"
            />
          </div>
          <input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="Repo / Project / Certificate URL (optional)"
            className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <textarea
            rows={3}
            value={details}
            onChange={(e) => setDetails(e.target.value)}
            placeholder="What did you build or achieve? Include concrete technical facts..."
            className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-4 text-xs text-slate-200">
              {['linkedin', 'github', 'x'].map((p) => (
                <label key={p} className="flex items-center gap-1.5 cursor-pointer uppercase font-medium">
                  <input
                    type="checkbox"
                    checked={platforms.includes(p)}
                    onChange={() => togglePlatform(p)}
                  />
                  {p}
                </label>
              ))}
            </div>
            <button
              type="submit"
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-sm font-medium text-white"
            >
              <Sparkles className="w-4 h-4" /> Prepare Professional Updates
            </button>
          </div>
        </form>

        {drafts.length > 0 && (
          <div className="space-y-3 pt-4 border-t border-slate-800">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">Preview & Edit Before Queuing Approval</h3>
              <button
                onClick={handleQueueAll}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-1.5 text-sm font-medium text-white"
              >
                <Send className="w-4 h-4" /> Queue All for Approval
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {drafts.map((d, idx) => (
                <div key={idx} className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
                  <div className="text-xs font-semibold uppercase text-indigo-300">{d.platform}</div>
                  <textarea
                    rows={6}
                    value={d.content}
                    onChange={(e) => {
                      const next = [...drafts];
                      next[idx] = { ...d, content: e.target.value };
                      setDrafts(next);
                    }}
                    className="w-full rounded bg-slate-900 border border-slate-700 p-2 text-xs text-slate-100"
                  />
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
        <div className="flex items-center gap-2">
          <Github className="w-5 h-5 text-slate-200" />
          <h3 className="text-sm font-semibold text-white">GitHub Repository Polish (Professional README Generator)</h3>
        </div>
        {repos.length === 0 ? (
          <p className="text-xs text-slate-400">
            Connect your GitHub account in the Accounts tab to inspect repos and queue professional README upgrades.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            <select
              value={selectedRepo}
              onChange={(e) => setSelectedRepo(e.target.value)}
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
            >
              {repos.map((r) => (
                <option key={r.full_name} value={r.full_name}>
                  {r.full_name} {r.private ? '(private)' : ''}
                </option>
              ))}
            </select>
            <button
              onClick={handlePolishReadme}
              className="rounded-lg bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-sm font-medium text-white"
            >
              Propose Professional README
            </button>
          </div>
        )}
        {readmeProposal && (
          <pre className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap max-h-64 overflow-y-auto">
            {readmeProposal}
          </pre>
        )}
      </div>

      {shares.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">Cross-Platform Share Batches</h3>
          <div className="space-y-2">
            {shares.map((b) => (
              <div key={b.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs">
                <div className="font-semibold text-white">{b.source_title}</div>
                <div className="mt-1 flex flex-wrap gap-2">
                  {b.items.map((it: any) => (
                    <span key={it.id} className="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
                      {it.platform}: {it.status}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
