import React, { useEffect, useState } from 'react';
import { History, KeyRound, Power, Sparkles } from 'lucide-react';
import { CopilotStage } from './pages/CopilotStage';
import { HistoryPage } from './pages/HistoryPage';
import { LocalSettingsPage } from './pages/LocalSettingsPage';

type TabId = 'nexus' | 'history' | 'settings';

const NAV_ITEMS: Array<{ id: TabId; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: 'settings', label: 'Dashboard', icon: KeyRound },
  { id: 'history', label: 'Chat & History', icon: History },
  { id: 'nexus', label: 'Voice Stage', icon: Sparkles },
];

export function App() {
  const [tab, setTab] = useState<TabId>('settings');
  const [replayCmd, setReplayCmd] = useState('');
  const [hw, setHw] = useState<any>(null);
  const [summonToken, setSummonToken] = useState(0);

  async function refreshHw() {
    try {
      const r = await fetch('/api/settings/hardware');
      if (r.ok) setHw(await r.json());
    } catch {}
  }

  async function unloadNow() {
    try {
      await fetch('/api/settings/hardware/unload', { method: 'POST' });
      refreshHw();
    } catch {}
  }

  useEffect(() => {
    const applySearch = (searchStr: string) => {
      const params = new URLSearchParams(searchStr);
      if (params.get('summon') === '1') {
        setTab('nexus');
        setSummonToken((n) => n + 1);
      } else if (params.get('view') === 'history') {
        setTab('history');
      } else {
        setTab('settings');
      }
    };
    (window as any).__NEXUS_APP_READY = true;
    applySearch(window.location.search);
    const onNavigate = (ev: Event) => {
      const detail = (ev as CustomEvent<{ search?: string }>).detail;
      applySearch(detail?.search ?? window.location.search);
      refreshHw();
    };
    window.addEventListener('nexus:navigate', onNavigate);
    refreshHw();
    const id = setInterval(() => {
      if (!document.hidden) refreshHw();
    }, 20000);
    return () => {
      window.removeEventListener('nexus:navigate', onNavigate);
      clearInterval(id);
    };
  }, []);

  const llmLoaded = (hw?.ollama?.loaded_models || []).length > 0;
  const llamaOnline = Boolean(hw?.llamacpp?.online);
  const meshOnline = Boolean(hw?.meshpool?.online);
  const whisperLoaded = Boolean(hw?.whisper?.loaded);
  const anyLoaded = llmLoaded || llamaOnline || whisperLoaded;
  const hwLabel = meshOnline
    ? `MeshPool · ${hw?.meshpool?.model || 'Online'}`
    : llmLoaded
    ? `${hw.ollama.loaded_models[0]} · Loaded`
    : llamaOnline
    ? 'llama.cpp · Active'
    : whisperLoaded
    ? 'STT RAM · 0 MB VRAM'
    : '0 MB VRAM · Idle';

  return (
    <div className="min-h-screen bg-[#070709] text-zinc-100 flex flex-col">
      {/* Minimal 3-tab top rail — zero bloat, zero cloud clutter */}
      <header className="sticky top-0 z-30 bg-[#0a0a0d]/95 backdrop-blur-md border-b border-white/[0.07]">
        <div className="max-w-5xl mx-auto px-4 md:px-6 h-14 flex items-center justify-between gap-4">
          <button onClick={() => setTab('nexus')} className="flex items-center gap-2 shrink-0">
            <span className="h-2.5 w-2.5 rounded-full bg-red-500 shadow-[0_0_10px_rgba(220,38,38,0.8)]" />
            <span className="text-sm font-semibold tracking-tight text-white">NEXUS</span>
          </button>

          <nav className="flex items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setTab(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    active ? 'bg-white/10 text-white' : 'text-zinc-400 hover:text-white hover:bg-white/[0.04]'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  {item.label}
                </button>
              );
            })}
          </nav>

          <div className="hidden sm:flex items-center gap-2 text-[11px] font-mono text-zinc-400 shrink-0">
            <span
              className={`rounded-full border px-2.5 py-0.5 ${
                llmLoaded
                  ? 'border-amber-500/40 bg-amber-950/30 text-amber-200'
                  : 'border-white/10 bg-[#121216] text-zinc-400'
              }`}
            >
              {hwLabel}
            </span>
            {anyLoaded && (
              <button
                onClick={unloadNow}
                title="Unload AI models to free RAM/VRAM"
                className="inline-flex items-center gap-1 rounded-full border border-red-500/30 bg-red-950/40 hover:bg-red-900/60 px-2.5 py-0.5 text-red-200 transition"
              >
                <Power className="w-3 h-3" /> Unload
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 w-full max-w-5xl mx-auto px-4 md:px-6 pt-5 pb-12">
        {tab === 'nexus' && (
          <CopilotStage
            onOpenSettings={() => setTab('settings')}
            replayCommand={replayCmd}
            onReplayConsumed={() => setReplayCmd('')}
            summonToken={summonToken}
          />
        )}
        {tab === 'history' && (
          <HistoryPage
            onReplay={(cmd) => {
              setReplayCmd(cmd);
              setTab('nexus');
            }}
          />
        )}
        {tab === 'settings' && <LocalSettingsPage />}
      </main>
    </div>
  );
}

export default App;
