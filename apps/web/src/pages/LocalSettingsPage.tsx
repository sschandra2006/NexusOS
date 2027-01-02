import React, { useEffect, useState } from 'react';
import { ChevronDown, Cpu, Globe, KeyRound, Link2, Mic, ShieldAlert, Smartphone, Volume2 } from 'lucide-react';
import { McpConnectorsPanel } from '../components/McpConnectorsPanel';

export const LocalSettingsPage: React.FC = () => {
  const [models, setModels] = useState<any>(null);
  const [voice, setVoice] = useState<any>(null);
  const [graph, setGraph] = useState<any>(null);
  const [pair, setPair] = useState<any>(null);
  const [hw, setHw] = useState<any>(null);
  const [relay, setRelay] = useState<any>(null);
  const [relayUrl, setRelayUrl] = useState('');
  const [relayToken, setRelayToken] = useState('');
  const [accounts, setAccounts] = useState<any[]>([]);
  const [activeConnect, setActiveConnect] = useState<string | null>(null);
  const [tokenDraft, setTokenDraft] = useState('');
  const [siteLabel, setSiteLabel] = useState('');
  const [siteUrl, setSiteUrl] = useState('');
  const [showCloud, setShowCloud] = useState(false);
  const [apiKey, setApiKey] = useState('');
  const [msg, setMsg] = useState('');
  const [setupInfo, setSetupInfo] = useState<any>(null);
  const [pairCode, setPairCode] = useState<string>('');

  async function refresh() {
    const [h, m, v, g, p, a, rl, st] = await Promise.all([
      fetch('/api/settings/hardware').then((r) => r.json()).catch(() => null),
      fetch('/api/settings/models').then((r) => r.json()).catch(() => null),
      fetch('/api/voice/status').then((r) => r.json()).catch(() => null),
      fetch('/api/graph/status').then((r) => r.json()).catch(() => null),
      fetch('/api/mobile/pair-info').then((r) => r.json()).catch(() => null),
      fetch('/api/accounts').then((r) => r.json()).catch(() => []),
      fetch('/api/mobile/relay/status').then((r) => r.json()).catch(() => null),
      fetch('/api/settings/setup/status').then((r) => r.json()).catch(() => null),
    ]);
    setHw(h);
    setModels(m);
    setVoice(v);
    setGraph(g);
    setPair(p);
    setAccounts(Array.isArray(a) ? a : []);
    setRelay(rl);
    setSetupInfo(st);
    if (rl?.relay_url && !relayUrl) setRelayUrl(rl.relay_url);
  }

  async function runFirstRunDownload() {
    setMsg('Downloading model into local NexusOS folder...');
    const r = await fetch('/api/settings/setup/download-model', { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    setMsg(r.ok ? `Ready! Downloaded ${d.ollama_tag || 'GGUF model'} locally.` : (d.detail || 'Download not configured yet.'));
    refresh();
  }

  async function unloadAllModels() {
    setMsg('');
    const res = await fetch('/api/settings/hardware/unload', { method: 'POST' }).then((r) => r.json()).catch(() => null);
    setMsg(res?.ok ? 'Unloaded AI models — 0 MB VRAM in use.' : 'Could not unload models.');
    refresh();
  }

  async function saveRelay(e: React.FormEvent) {
    e.preventDefault();
    setMsg('');
    const res = await fetch('/api/mobile/relay/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ relay_url: relayUrl.trim(), relay_token: relayToken.trim() }),
    });
    const d = await res.json().catch(() => ({}));
    if (res.ok) {
      setRelayToken('');
      setRelay(d);
      setMsg('Saved Cloud Relay settings privately in Windows Credential Manager.');
    } else {
      setMsg(d.detail || 'Could not save relay config.');
    }
  }

  async function runStartCheckNow() {
    setMsg('');
    const res = await fetch('/api/mobile/relay/sync', { method: 'POST' }).then((r) => r.json()).catch(() => null);
    if (res?.ok) {
      setMsg(`Start Check complete: pulled ${res.pulled ?? 0} queued mobile command(s).`);
    } else {
      setMsg(`Relay sync skipped/failed: ${res?.reason || 'not configured'}`);
    }
    refresh();
  }

  async function issuePairCode() {
    setMsg('');
    const r = await fetch('/api/mobile/pair/code', { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.code) {
      setPairCode(d.code);
      setMsg(`Pairing code ${d.code} valid for ${Math.round((d.expires_in_sec || 300) / 60)} min (single-use).`);
    } else {
      setMsg(d.detail || 'Could not issue pairing code.');
    }
    refresh();
  }

  async function rotateE2eeKey() {
    setMsg('');
    const r = await fetch('/api/mobile/relay/e2ee/rotate', { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    setMsg(r.ok && d.e2ee_configured ? 'Rotated AES-256-GCM E2EE key in Windows Credential Manager. Re-pair phone to sync.' : (d.detail || 'Could not rotate E2EE key.'));
    refresh();
  }

  useEffect(() => {
    refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh();
    }, 10000);
    return () => window.clearInterval(timer);
  }, []);

  async function testOfflineVoice() {
    setMsg('');
    try {
      const res = await fetch('/api/voice/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: 'NEXUS is online and running completely locally.' }),
      });
      if (!res.ok) throw new Error('TTS unavailable');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
      setMsg('Played offline TTS response.');
    } catch (e: any) {
      setMsg(e.message);
    }
  }

  async function saveKey(e: React.FormEvent) {
    e.preventDefault();
    const res = await fetch('/api/settings/gemini-key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ api_key: apiKey }),
    });
    const d = await res.json();
    if (res.ok) {
      setApiKey('');
      setMsg(`Saved privately in ${d.backend}.`);
      refresh();
    } else {
      setMsg(d.detail || 'Could not save key.');
    }
  }

  async function connectTier1(platform: string) {
    if (!tokenDraft.trim()) return;
    setMsg('');
    const res = await fetch(`/api/accounts/${platform}/connect`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        account_label: platform,
        access_token: tokenDraft.trim(),
        auth_tier: 'scoped_token',
      }),
    });
    const d = await res.json();
    if (res.ok) {
      setTokenDraft('');
      setActiveConnect(null);
      setMsg(`Connected ${platform} privately in Windows Credential Manager (never exposed to LLM).`);
      refresh();
    } else {
      setMsg(d.detail || `Could not connect ${platform}.`);
    }
  }

  async function disconnectAccount(acc: any) {
    await fetch(`/api/accounts/${acc.platform}/disconnect?account_id=${encodeURIComponent(acc.account_id)}`, {
      method: 'POST',
    });
    setMsg(`Disconnected ${acc.account_id}.`);
    refresh();
  }

  async function addBrowserSite(e: React.FormEvent) {
    e.preventDefault();
    if (!siteLabel.trim() || !siteUrl.trim()) return;
    setMsg('');
    const res = await fetch('/api/accounts/browser/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ account_label: siteLabel.trim(), site_url: siteUrl.trim() }),
    });
    const d = await res.json();
    if (res.ok) {
      setSiteLabel('');
      setSiteUrl('');
      setMsg(`Added isolated browser profile '${d.account_id}'. Click Sign In Once to log in manually (with 2FA).`);
      refresh();
    } else {
      setMsg(d.detail || 'Could not add browser site.');
    }
  }

  async function openBrowserLogin(accountId: string) {
    setMsg('');
    const res = await fetch(`/api/accounts/browser/${encodeURIComponent(accountId)}/open-login`, { method: 'POST' });
    const d = await res.json();
    setMsg(d.message || `Opened isolated sign-in window for ${accountId}.`);
  }

  async function panicRevokeAll() {
    const res = await fetch('/api/accounts/panic-revoke', { method: 'POST' });
    const d = await res.json();
    setMsg(`Panic Revoke triggered: froze ${d.frozen_accounts ?? 0} account(s) and purged in-memory tokens.`);
    refresh();
  }

  async function unfreezeAll() {
    await fetch('/api/accounts/panic-unfreeze', { method: 'POST' });
    setMsg('Unfroze connected accounts.');
    refresh();
  }

  return (
    <div className="space-y-5 pb-24 max-w-4xl mx-auto">
      <div>
        <h1 className="text-xl font-semibold text-white">Dashboard</h1>
        <p className="text-xs text-zinc-400">Lightweight shell (0 MB idle VRAM). Heavy models load only when needed and unload automatically.</p>
      </div>

      {msg && (
        <div className="rounded-xl border border-red-500/25 bg-red-950/20 px-4 py-2 text-xs text-zinc-200">{msg}</div>
      )}

      {/* Lazy Hardware & VRAM Controls */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Cpu className="w-4 h-4 text-red-400" /> Local Brain &amp; Lazy Hardware Lifecycle
          </div>
          <button
            type="button"
            onClick={unloadAllModels}
            className="rounded-lg bg-white/[0.06] hover:bg-red-900/60 border border-white/10 px-3 py-1.5 text-xs text-zinc-100 transition"
          >
            Unload Models Now
          </button>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">System 2 Model</div>
            <div className="text-white font-mono mt-0.5">{models?.local?.active_text_model || 'qwen2.5:3b'}</div>
          </div>
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">Ollama (Lazy)</div>
            <div className="text-white mt-0.5">
              {(hw?.ollama?.loaded_models || []).length > 0
                ? 'Loaded in VRAM'
                : hw?.ollama?.ollama_online
                ? 'Standby (0 MB VRAM)'
                : 'Sleeping (0 MB VRAM)'}
            </div>
          </div>
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">Whisper STT (CPU)</div>
            <div className="text-white font-mono text-[11px] mt-0.5">
              {hw?.whisper?.loaded ? `Loaded (${Math.round(hw.whisper.idle_seconds)}s idle)` : 'Sleeping (0 MB)'}
            </div>
          </div>
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">System 1 (0 VRAM)</div>
            <div className="text-white font-mono text-[11px] mt-0.5 truncate">
              {models?.decision?.system1?.active_engine || 'calibrated_system1_local'}
            </div>
          </div>
        </div>
        <div className="text-[11px] font-mono text-zinc-500">
          Installed Ollama models: {models?.local?.ollama_models?.join(', ') || 'sleeping / none'} · Decisions: {models?.decision?.total_decisions ?? 0} · Auto-unload: Whisper 5m / Ollama 10m
        </div>
      </section>

      {/* Local Voice STT + Cloned Reference */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Mic className="w-4 h-4 text-red-400" /> Local Voice (Wispr-Style STT &amp; Your Reference Voice)
          </div>
          <button
            onClick={testOfflineVoice}
            className="inline-flex items-center gap-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] px-3 py-1.5 text-xs text-zinc-200"
          >
            <Volume2 className="w-3.5 h-3.5 text-red-400" /> Test Speech
          </button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">Offline STT (English-only)</div>
            <div className="text-white font-mono text-[11px] mt-0.5">{voice?.stt_engine || 'checking...'}</div>
          </div>
          <div className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3">
            <div className="text-zinc-500">TTS Engine</div>
            <div className="text-white font-mono text-[11px] mt-0.5">{voice?.active_tts_engine || 'checking...'}</div>
          </div>
        </div>
        <p className="text-[11px] text-zinc-500">{voice?.note}</p>
      </section>

      {/* Step-Graph Playwright Browser */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 space-y-2">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <Globe className="w-4 h-4 text-red-400" /> Browser Step-Graph Engine
        </div>
        <div className="text-xs text-zinc-300">
          Playwright: <span className="font-mono text-white">{graph?.playwright_installed ? 'Ready' : 'Missing'}</span> · Cached Chromium:{' '}
          <span className="font-mono text-zinc-400">{graph?.cached_browsers?.join(', ') || 'none'}</span>
        </div>
      </section>

      {/* NEXUS Mobile Companion + Store-and-Forward Cloud Relay */}
      <section className="rounded-2xl border border-red-500/20 bg-[#0f0f12] p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Smartphone className="w-4 h-4 text-red-400" /> NEXUS Mobile &amp; Store-and-Forward Cloud Relay
            </div>
            <div className="text-xs font-mono text-red-400">{pair?.mobile_url_lan || 'http://127.0.0.1:8000/mobile'}</div>
            <div className="text-[11px] text-zinc-500">
              {relay?.configured
                ? `Cloud Start Check active · Last sync: ${relay.last_sync_at ? String(relay.last_sync_at).slice(0, 19).replace('T', ' ') : 'pending'} · Processed: ${relay.total_processed ?? 0}${relay.last_error ? ` · Error: ${relay.last_error}` : ''}`
                : 'Deploy apps/relay (Cloudflare Workers + D1) to queue mobile commands while your PC is OFF.'}
            </div>
          </div>
          <div className="flex gap-2 shrink-0">
            <button
              type="button"
              onClick={runStartCheckNow}
              className="rounded-xl bg-white/[0.07] hover:bg-white/[0.14] px-3.5 py-2 text-xs font-medium text-white"
            >
              Check Queue Now
            </button>
            <a
              href="/mobile"
              target="_blank"
              rel="noreferrer"
              className="rounded-xl bg-red-600 hover:bg-red-500 px-4 py-2 text-xs font-semibold text-white text-center"
            >
              Open Mobile App
            </a>
          </div>
        </div>

        <form onSubmit={saveRelay} className="pt-3 border-t border-white/[0.06] flex flex-col sm:flex-row gap-2">
          <input
            value={relayUrl}
            onChange={(e) => setRelayUrl(e.target.value)}
            placeholder="https://nexus-relay.<you>.workers.dev"
            className="flex-1 rounded-lg bg-[#09090b] border border-white/10 px-3 py-1.5 text-xs text-white"
          />
          <input
            type="password"
            value={relayToken}
            onChange={(e) => setRelayToken(e.target.value)}
            placeholder="DESKTOP_TOKEN only (not MOBILE_TOKEN)"
            className="sm:w-64 rounded-lg bg-[#09090b] border border-white/10 px-3 py-1.5 text-xs text-white"
          />
          <button
            type="submit"
            className="rounded-lg bg-zinc-800 hover:bg-red-600 px-3.5 py-1.5 text-xs font-medium text-white shrink-0 transition"
          >
            Save Relay
          </button>
        </form>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.05] text-[11px]">
          <div className="flex flex-wrap items-center gap-2 text-zinc-400">
            <button
              type="button"
              onClick={issuePairCode}
              className="rounded-lg bg-zinc-800 hover:bg-zinc-700 px-2.5 py-1 text-white font-medium"
            >
              Generate 6-Digit Pair Code
            </button>
            <button
              type="button"
              onClick={rotateE2eeKey}
              className="rounded-lg bg-zinc-800 hover:bg-zinc-700 px-2.5 py-1 text-white font-medium"
            >
              Rotate E2EE Key
            </button>
            {pairCode && (
              <span className="font-mono text-emerald-300 bg-emerald-950/60 border border-emerald-500/30 rounded px-2 py-0.5">
                Code: {pairCode}
              </span>
            )}
            <span>E2EE: <strong className={pair?.e2ee_configured ? 'text-emerald-300' : 'text-zinc-300'}>{pair?.e2ee_configured ? 'ON (AES-256-GCM)' : 'off'}</strong></span>
          </div>
          {relay?.last_error && (
            <span className="font-mono text-red-300 bg-red-950/50 border border-red-500/30 rounded px-2 py-0.5">
              Relay error: {relay.last_error}
            </span>
          )}
        </div>
      </section>

      {/* Connections (Tier 1 WinVaultKeyring + Tier 2 Isolated Browser Profiles) */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Link2 className="w-4 h-4 text-red-400" /> Personal App Connections (Local Vault Only)
            </div>
            <p className="text-[11px] text-zinc-400 mt-0.5">
              Store scoped API tokens in Windows Credential Manager or sign in once via isolated browser profiles. Passwords &amp; tokens are never shown to any LLM.
            </p>
          </div>
          <div className="flex gap-2">
            {accounts.some((a) => a.is_frozen) && (
              <button
                type="button"
                onClick={unfreezeAll}
                className="rounded-lg bg-zinc-800 hover:bg-zinc-700 px-3 py-1.5 text-[11px] font-medium text-white"
              >
                Unfreeze All
              </button>
            )}
            <button
              type="button"
              onClick={panicRevokeAll}
              className="inline-flex items-center gap-1 rounded-lg bg-red-950/70 hover:bg-red-800 border border-red-500/30 px-3 py-1.5 text-[11px] font-medium text-red-200"
            >
              <ShieldAlert className="w-3.5 h-3.5" /> Panic Revoke All
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {accounts.map((acc) => {
            const isBrowser = acc.platform === 'browser';
            const connected = acc.status === 'connected' || acc.status === 'manual_only';
            return (
              <div key={acc.account_id} className="rounded-xl bg-[#09090b] border border-white/[0.06] p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-white capitalize truncate">{acc.account_label || acc.account_id}</div>
                    <div className="text-[10px] font-mono text-zinc-500">
                      {acc.platform} · {acc.status}
                    </div>
                  </div>
                  <div className="flex gap-1.5 shrink-0">
                    {isBrowser ? (
                      <button
                        type="button"
                        onClick={() => openBrowserLogin(acc.account_id)}
                        className="rounded-lg bg-white/[0.07] hover:bg-red-600 px-2.5 py-1 text-[11px] text-white transition"
                      >
                        Sign In Once
                      </button>
                    ) : connected ? (
                      <button
                        type="button"
                        onClick={() => disconnectAccount(acc)}
                        className="rounded-lg bg-zinc-800 hover:bg-zinc-700 px-2.5 py-1 text-[11px] text-zinc-200"
                      >
                        Disconnect
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setActiveConnect(activeConnect === acc.account_id ? null : acc.account_id);
                          setTokenDraft('');
                        }}
                        className="rounded-lg bg-white/[0.07] hover:bg-red-600 px-2.5 py-1 text-[11px] text-white transition"
                      >
                        Connect
                      </button>
                    )}
                  </div>
                </div>
                {activeConnect === acc.account_id && !isBrowser && (
                  <div className="flex gap-1.5 pt-1">
                    <input
                      type="password"
                      value={tokenDraft}
                      onChange={(e) => setTokenDraft(e.target.value)}
                      placeholder={`Scoped ${acc.platform} token -> WinVaultKeyring`}
                      className="flex-1 min-w-0 rounded-lg bg-[#121216] border border-white/10 px-2.5 py-1.5 text-[11px] text-white"
                    />
                    <button
                      type="button"
                      onClick={() => connectTier1(acc.platform)}
                      className="rounded-lg bg-red-600 hover:bg-red-500 px-3 py-1.5 text-[11px] font-medium text-white shrink-0"
                    >
                      Save
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <form onSubmit={addBrowserSite} className="pt-2 border-t border-white/[0.06] flex flex-col sm:flex-row gap-2">
          <input
            value={siteLabel}
            onChange={(e) => setSiteLabel(e.target.value)}
            placeholder="Site label (e.g. LinkedIn, GeeksforGeeks)"
            className="sm:w-48 rounded-lg bg-[#09090b] border border-white/10 px-3 py-1.5 text-xs text-white"
          />
          <input
            value={siteUrl}
            onChange={(e) => setSiteUrl(e.target.value)}
            placeholder="https://www.linkedin.com"
            className="flex-1 rounded-lg bg-[#09090b] border border-white/10 px-3 py-1.5 text-xs text-white"
          />
          <button
            type="submit"
            className="rounded-lg bg-white/[0.08] hover:bg-red-600 px-3.5 py-1.5 text-xs font-medium text-white shrink-0 transition"
          >
            Add Browser Site
          </button>
        </form>
      </section>

      {/* First-Run Setup Wizard (auto-shows only on fresh installs with no local model yet) */}
      {setupInfo?.needs_first_run_setup && (
        <section className="rounded-2xl border border-amber-500/40 bg-amber-950/20 p-5 space-y-2.5">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-amber-100">First-Run Setup — Local Model Needed</h2>
              <p className="text-[11px] text-amber-200/80 mt-0.5">
                Detected: {setupInfo.hardware?.gpu_name || 'CPU-only'} ({setupInfo.hardware?.profile_tier}) · {setupInfo.hardware?.ram_gb || 0} GB RAM · Data: {setupInfo.data_dir}
              </p>
            </div>
            {setupInfo.download_url_configured && (
              <button
                type="button"
                onClick={runFirstRunDownload}
                className="rounded-lg bg-red-600 hover:bg-red-500 px-3 py-1.5 text-xs font-medium text-white shrink-0"
              >
                Download & Setup Model
              </button>
            )}
          </div>
          {!setupInfo.download_url_configured && (
            <p className="text-[11px] text-zinc-300">
              Install Ollama and pull <code className="text-amber-200">{setupInfo.target_model}</code>, or set <code className="text-amber-200">NEXUS_MODEL_DOWNLOAD_URL</code> to your Hugging Face GGUF URL.
            </p>
          )}
        </section>
      )}

      {/* Native 1-Click Local MCP Connectors (Add -> Permission -> Vault -> SHA-256 Pin) */}
      <McpConnectorsPanel />

      {/* Collapsible Optional Cloud Section */}
      <section className="rounded-2xl border border-white/[0.08] bg-[#0f0f12] overflow-hidden">
        <button
          type="button"
          onClick={() => setShowCloud((v) => !v)}
          className="w-full px-5 py-3.5 flex items-center justify-between text-xs text-zinc-400 hover:text-white"
        >
          <span className="inline-flex items-center gap-2">
            <KeyRound className="w-3.5 h-3.5" /> Advanced: Optional Cloud Key (not required for local mode)
          </span>
          <ChevronDown className={`w-4 h-4 transition ${showCloud ? 'rotate-180' : ''}`} />
        </button>
        {showCloud && (
          <form onSubmit={saveKey} className="px-5 pb-5 pt-1 space-y-3 border-t border-white/[0.06]">
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="Optional Google AI Studio Gemini API Key (saved in Windows Credential Manager)"
              className="w-full rounded-xl bg-[#09090b] border border-white/10 px-3 py-2 text-xs text-white"
            />
            <button type="submit" className="rounded-lg bg-zinc-800 hover:bg-zinc-700 px-3.5 py-1.5 text-xs text-white">
              Save to Keyring
            </button>
          </form>
        )}
      </section>
    </div>
  );
};
