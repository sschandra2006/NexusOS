import React, { useEffect, useState } from 'react';
import { CheckCircle2, Copy, ExternalLink, Lock, Plus, ShieldAlert, Trash2, Wrench } from 'lucide-react';

interface McpItem {
  id: string;
  name: string;
  transport: 'stdio' | 'streamable_http';
  endpoint?: string;
  command?: string;
  args?: string[];
  vault_key?: string;
  token_prefix?: string;
  setup_url?: string;
  risk_tier?: string;
  description?: string;
  requested_permissions?: string[];
  handoff_note?: string;
  installed?: boolean;
  status?: string;
  enabled?: boolean;
  has_token?: boolean;
  pinned_tool_count?: number;
  last_error?: string;
}

const STATUS_BADGE: Record<string, string> = {
  active: 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200',
  pending_auth: 'border-amber-500/40 bg-amber-950/30 text-amber-200',
  unverified: 'border-sky-500/40 bg-sky-950/30 text-sky-200',
  halted: 'border-red-500/50 bg-red-950/40 text-red-200',
  error: 'border-red-500/40 bg-red-950/30 text-red-200',
  available: 'border-white/10 bg-[#121216] text-zinc-400',
};

export const McpConnectorsPanel: React.FC = () => {
  const [catalog, setCatalog] = useState<McpItem[]>([]);
  const [customServers, setCustomServers] = useState<McpItem[]>([]);
  const [reviewItem, setReviewItem] = useState<McpItem | null>(null);
  const [tokenTarget, setTokenTarget] = useState<string | null>(null);
  const [tokenDraft, setTokenDraft] = useState('');
  const [exportData, setExportData] = useState<{ id: string; exports: Record<string, any> } | null>(null);
  const [showCustom, setShowCustom] = useState(false);
  const [cId, setCId] = useState('');
  const [cName, setCName] = useState('');
  const [cUrl, setCUrl] = useState('');
  const [statusMsg, setStatusMsg] = useState('');

  async function refresh() {
    const res = await fetch('/api/mcp/catalog').then((r) => r.json()).catch(() => null);
    if (res) {
      setCatalog(Array.isArray(res.catalog) ? res.catalog : []);
      setCustomServers(Array.isArray(res.custom_servers) ? res.custom_servers : []);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function approveAndAdd(item: McpItem) {
    setStatusMsg('');
    const res = await fetch('/api/mcp/registry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        id: item.id,
        name: item.name,
        transport: item.transport,
        endpoint: item.endpoint || '',
        command: item.command || '',
        args: item.args || [],
        vault_key: item.vault_key || (item.transport === 'streamable_http' ? `mcp:${item.id}` : ''),
        token_prefix: item.token_prefix || '',
        setup_url: item.setup_url || '',
        risk_tier: item.risk_tier || 'medium',
        description: item.description || '',
        requested_permissions: item.requested_permissions || [],
        handoff_note: item.handoff_note || '',
        enabled: false,
      }),
    });
    if (res.ok) {
      setReviewItem(null);
      setTokenTarget(item.vault_key || item.transport === 'streamable_http' ? item.id : null);
      setStatusMsg(`Added ${item.name} (starts disabled until verified).`);
      refresh();
    } else {
      const d = await res.json().catch(() => ({}));
      setStatusMsg(d.detail || 'Could not add MCP server.');
    }
  }

  async function addCustom(e: React.FormEvent) {
    e.preventDefault();
    const id = cId.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-');
    const url = cUrl.trim();
    if (!id || !url.startsWith('https://')) {
      setStatusMsg('Enter a valid ID and https:// MCP endpoint.');
      return;
    }
    setReviewItem({
      id,
      name: cName.trim() || id,
      transport: 'streamable_http',
      endpoint: url,
      vault_key: `mcp:${id}`,
      requested_permissions: [`network:${url.replace(/^https:\/\//, '').split('/')[0]}`],
      handoff_note: `Paste a scoped Bearer token for ${cName.trim() || id} into Nexus Vault, then click Verify.`,
      risk_tier: 'medium',
    });
    setShowCustom(false);
    setCId('');
    setCName('');
    setCUrl('');
  }

  async function saveToken(serverId: string) {
    setStatusMsg('');
    const res = await fetch(`/api/mcp/registry/${encodeURIComponent(serverId)}/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: tokenDraft.trim() }),
    });
    const d = await res.json().catch(() => ({}));
    if (res.ok) {
      setTokenDraft('');
      setStatusMsg(`Saved ${serverId} token privately in Windows Credential Manager.`);
      refresh();
    } else {
      setStatusMsg(d.detail || 'Failed to save token.');
    }
  }

  async function verifyServer(serverId: string, forceRepin = false) {
    setStatusMsg('');
    const res = await fetch(`/api/mcp/registry/${encodeURIComponent(serverId)}/verify?force_repin=${forceRepin}`, {
      method: 'POST',
    });
    const d = await res.json().catch(() => ({}));
    if (d.ok) {
      setTokenTarget(null);
      setStatusMsg(`Verified ${serverId}: ${d.tool_count} tool(s) SHA-256 pinned & active.`);
    } else if (d.status === 'halted') {
      setStatusMsg(`HALTED ${serverId}: ${d.error}`);
    } else {
      setStatusMsg(d.error || `Verification pending for ${serverId}.`);
    }
    refresh();
  }

  async function removeServer(serverId: string) {
    await fetch(`/api/mcp/registry/${encodeURIComponent(serverId)}`, { method: 'DELETE' });
    if (exportData?.id === serverId) setExportData(null);
    setStatusMsg(`Removed ${serverId} and purged its vaulted token.`);
    refresh();
  }

  async function loadExports(serverId: string) {
    const res = await fetch(`/api/mcp/registry/${encodeURIComponent(serverId)}/exports`).then((r) => r.json()).catch(() => null);
    if (res?.exports) setExportData({ id: serverId, exports: res.exports });
  }

  function copyText(val: any, label: string) {
    const text = typeof val === 'string' ? val : JSON.stringify(val, null, 2);
    navigator.clipboard?.writeText(text).then(() => setStatusMsg(`Copied secret-free ${label} config.`)).catch(() => {});
  }

  const allRows = [...catalog, ...customServers];

  return (
    <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 space-y-4">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-white inline-flex items-center gap-2">
            <Wrench className="w-4 h-4 text-red-400" /> Local MCP Connectors (App-Only)
          </h2>
          <p className="text-[11px] text-zinc-400 mt-0.5">
            1-click Add → Permission Review → Vault Token → SHA-256 Pinning. Zero secrets in configs or chat.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowCustom((v) => !v)}
          className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.05] hover:bg-white/10 px-2.5 py-1.5 text-[11px] text-white shrink-0"
        >
          <Plus className="w-3.5 h-3.5" /> Custom
        </button>
      </div>

      {statusMsg && (
        <div className="rounded-lg border border-white/10 bg-[#14141a] px-3 py-2 text-[11px] text-zinc-200">{statusMsg}</div>
      )}

      {showCustom && (
        <form onSubmit={addCustom} className="rounded-xl border border-white/10 bg-[#09090b] p-3 flex flex-col sm:flex-row gap-2">
          <input value={cId} onChange={(e) => setCId(e.target.value)} placeholder="id (e.g. linear)" className="sm:w-28 rounded-lg bg-[#121216] border border-white/10 px-2.5 py-1.5 text-xs text-white" />
          <input value={cName} onChange={(e) => setCName(e.target.value)} placeholder="Name" className="sm:w-32 rounded-lg bg-[#121216] border border-white/10 px-2.5 py-1.5 text-xs text-white" />
          <input value={cUrl} onChange={(e) => setCUrl(e.target.value)} placeholder="https://server.example.com/mcp" className="flex-1 rounded-lg bg-[#121216] border border-white/10 px-2.5 py-1.5 text-xs text-white" />
          <button type="submit" className="rounded-lg bg-red-600 hover:bg-red-500 px-3 py-1.5 text-xs font-medium text-white shrink-0">
            Review
          </button>
        </form>
      )}

      {reviewItem && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-950/20 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-amber-200 inline-flex items-center gap-1.5">
              <ShieldAlert className="w-4 h-4" /> Permission Review — {reviewItem.name}
            </span>
            <span className="text-[10px] font-mono text-amber-300/80">{reviewItem.transport}</span>
          </div>
          <p className="text-[11px] text-zinc-300 font-mono break-all">
            {reviewItem.endpoint || `${reviewItem.command || ''} ${(reviewItem.args || []).join(' ')}`.trim()}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {(reviewItem.requested_permissions || []).map((p) => (
              <span key={p} className="rounded-md border border-amber-500/30 bg-black/30 px-2 py-0.5 text-[10px] font-mono text-amber-100">
                {p}
              </span>
            ))}
          </div>
          <div className="flex gap-2 pt-1">
            <button type="button" onClick={() => approveAndAdd(reviewItem)} className="rounded-lg bg-red-600 hover:bg-red-500 px-3 py-1.5 text-[11px] font-medium text-white">
              Approve & Add
            </button>
            <button type="button" onClick={() => setReviewItem(null)} className="rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-zinc-300 hover:text-white">
              Cancel
            </button>
          </div>
        </div>
      )}

      <div className="space-y-2.5">
        {allRows.map((item) => {
          const st = item.status || 'available';
          const badge = STATUS_BADGE[st] || STATUS_BADGE.available;
          const isOpen = tokenTarget === item.id;
          return (
            <div key={item.id} className="rounded-xl border border-white/[0.07] bg-[#0a0a0e] p-3.5 space-y-2.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-xs font-semibold text-white">{item.name}</span>
                    <span className={`rounded-full border px-2 py-0.5 text-[10px] font-mono ${badge}`}>
                      {st}{item.pinned_tool_count ? ` · ${item.pinned_tool_count} pinned` : ''}
                    </span>
                    {item.has_token && (
                      <span className="inline-flex items-center gap-1 text-[10px] text-emerald-300">
                        <Lock className="w-3 h-3" /> vaulted
                      </span>
                    )}
                  </div>
                  <p className="text-[11px] text-zinc-400 mt-0.5">{item.description || item.endpoint}</p>
                  {item.last_error && <p className="text-[10px] text-red-300 mt-1">{item.last_error}</p>}
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {!item.installed && !customServers.some((c) => c.id === item.id) ? (
                    <button type="button" onClick={() => setReviewItem(item)} className="rounded-lg bg-white/[0.08] hover:bg-red-600 px-3 py-1.5 text-[11px] font-medium text-white transition">
                      Add
                    </button>
                  ) : (
                    <>
                      <button type="button" onClick={() => setTokenTarget(isOpen ? null : item.id)} className="rounded-lg border border-white/10 px-2.5 py-1 text-[11px] text-zinc-200 hover:bg-white/10">
                        Setup
                      </button>
                      <button type="button" onClick={() => verifyServer(item.id, st === 'halted')} className="rounded-lg bg-white/[0.08] hover:bg-emerald-600 px-2.5 py-1 text-[11px] text-white inline-flex items-center gap-1">
                        <CheckCircle2 className="w-3 h-3" /> {st === 'halted' ? 'Re-Pin' : 'Verify'}
                      </button>
                      <button type="button" onClick={() => loadExports(item.id)} className="rounded-lg border border-white/10 px-2 py-1 text-[11px] text-zinc-300 hover:text-white" title="Export secret-free configs">
                        <Copy className="w-3 h-3" />
                      </button>
                      <button type="button" onClick={() => removeServer(item.id)} className="rounded-lg border border-white/10 px-2 py-1 text-[11px] text-zinc-400 hover:text-red-300" title="Remove">
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </>
                  )}
                </div>
              </div>

              {isOpen && (
                <div className="pt-2 border-t border-white/[0.06] space-y-2">
                  {item.handoff_note && (
                    <p className="text-[11px] text-amber-100/90 whitespace-pre-line bg-amber-950/20 border border-amber-500/20 rounded-lg p-2.5">
                      {item.handoff_note}
                    </p>
                  )}
                  <div className="flex flex-col sm:flex-row gap-2">
                    {item.vault_key && (
                      <>
                        <input
                          type="password"
                          value={tokenDraft}
                          onChange={(e) => setTokenDraft(e.target.value)}
                          placeholder={`Paste ${item.token_prefix || ''}token -> Windows Credential Manager`}
                          className="flex-1 rounded-lg bg-[#121216] border border-white/10 px-2.5 py-1.5 text-[11px] text-white"
                        />
                        <button type="button" onClick={() => saveToken(item.id)} className="rounded-lg bg-red-600 hover:bg-red-500 px-3 py-1.5 text-[11px] font-medium text-white shrink-0">
                          Save Token
                        </button>
                      </>
                    )}
                    {item.setup_url && (
                      <a href={item.setup_url} target="_blank" rel="noreferrer" className="inline-flex items-center justify-center gap-1 rounded-lg border border-white/10 px-3 py-1.5 text-[11px] text-zinc-200 hover:bg-white/10 shrink-0">
                        Open Setup <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {exportData && (
        <div className="rounded-xl border border-white/10 bg-[#09090b] p-3.5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-white">Secret-Free Config Exports — {exportData.id}</span>
            <button type="button" onClick={() => setExportData(null)} className="text-[11px] text-zinc-400 hover:text-white">Close</button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(exportData.exports).map(([client, cfg]) => (
              <button
                key={client}
                type="button"
                onClick={() => copyText(cfg, client)}
                className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-[#14141a] hover:bg-white/10 px-2.5 py-1 text-[11px] font-mono text-zinc-200"
              >
                <Copy className="w-3 h-3" /> {client}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
};
