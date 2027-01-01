import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Circle,
  Loader2,
  Mic,
  MicOff,
  Play,
  Square,
  Volume2,
  XCircle,
} from 'lucide-react';
import { NexusOrb, OrbState } from '../components/NexusOrb';

interface GraphStep {
  id: string;
  node: string;
  label: string;
  status: string;
  detail?: string;
}

type VoiceMode = 'instant' | 'whisper';

interface Props {
  onOpenSettings: () => void;
  replayCommand?: string;
  onReplayConsumed?: () => void;
  summonToken?: number;
}

const PAUSE_OPTIONS = [
  { label: '1.5s', ms: 1500 },
  { label: '2.5s', ms: 2500 },
  { label: '4s', ms: 4000 },
  { label: 'Manual', ms: 0 },
];

function pickRecorderMime(): string | undefined {
  if (typeof MediaRecorder === 'undefined') return undefined;
  for (const m of ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus']) {
    if (MediaRecorder.isTypeSupported(m)) return m;
  }
  return undefined;
}

export const CopilotStage: React.FC<Props> = ({
  onOpenSettings,
  replayCommand,
  onReplayConsumed,
  summonToken = 0,
}) => {
  const [orbState, setOrbState] = useState<OrbState>('standby');
  const [activeBrain, setActiveBrain] = useState('Local · Lazy Load');
  const [voiceMode, setVoiceMode] = useState<VoiceMode>(() =>
    localStorage.getItem('nexus_voice_mode') === 'instant' ? 'instant' : 'whisper'
  );
  const [pauseMs, setPauseMs] = useState<number>(() => {
    const saved = localStorage.getItem('nexus_voice_pause_ms');
    if (saved === null || saved === '') return 1500;
    const raw = Number(saved);
    return Number.isFinite(raw) && [0, 1500, 2500, 4000].includes(raw) ? raw : 1500;
  });
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [reply, setReply] = useState('');
  const [provider, setProvider] = useState('');
  const [steps, setSteps] = useState<GraphStep[]>([]);
  const [hint, setHint] = useState('');
  const [finalUrl, setFinalUrl] = useState('');
  const [trace, setTrace] = useState<any>(null);
  const [cacheRef, setCacheRef] = useState<any>(null);
  const [speaking, setSpeaking] = useState(false);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const mediaRecRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const speechRef = useRef<any>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const abortedRef = useRef(false);
  const fetchAbortRef = useRef<AbortController | null>(null);
  const vadCtxRef = useRef<AudioContext | null>(null);
  const vadTimerRef = useRef<number | null>(null);
  const endpointTimerRef = useRef<number | null>(null);
  const orbResetTimerRef = useRef<number | null>(null);

  useEffect(() => {
    Promise.all([
      fetch('/api/settings/models').then((r) => r.json()).catch(() => ({})),
      fetch('/api/settings/hardware').then((r) => r.json()).catch(() => ({})),
    ]).then(([d, hw]) => {
      const model = d?.local?.active_text_model || 'local LLM';
      if (hw?.meshpool?.online) {
        setActiveBrain(`MeshPool · ${hw.meshpool.model || 'Online'}`);
      } else if (hw?.llamacpp?.online) {
        setActiveBrain(`llama.cpp · Laya S1 (Local)`);
      } else if (d?.local?.ollama_online) {
        setActiveBrain(`${model} · Laya S1 (Local)`);
      } else {
        setActiveBrain(`${model} · Standby (0 MB VRAM)`);
      }
    });
    return () => {
      if (orbResetTimerRef.current !== null) {
        window.clearTimeout(orbResetTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    localStorage.setItem('nexus_voice_mode', voiceMode);
  }, [voiceMode]);

  useEffect(() => {
    localStorage.setItem('nexus_voice_pause_ms', String(pauseMs));
  }, [pauseMs]);

  useEffect(() => {
    if (summonToken > 0) {
      inputRef.current?.focus();
      setHint('Ready — tap Mic to speak or type your command.');
    }
  }, [summonToken]);

  const clearEndpointTimer = useCallback(() => {
    if (endpointTimerRef.current !== null) {
      window.clearTimeout(endpointTimerRef.current);
      endpointTimerRef.current = null;
    }
  }, []);

  const cleanupVad = useCallback(() => {
    if (vadTimerRef.current !== null) {
      window.clearInterval(vadTimerRef.current);
      vadTimerRef.current = null;
    }
    if (vadCtxRef.current) {
      vadCtxRef.current.close().catch(() => {});
      vadCtxRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      clearEndpointTimer();
      cleanupVad();
      fetchAbortRef.current?.abort();
      try {
        speechRef.current?.stop();
      } catch {
        // ignore
      }
      try {
        mediaRecRef.current?.stop();
      } catch {
        // ignore
      }
    };
  }, [clearEndpointTimer, cleanupVad]);

  const runCommand = useCallback(
    async (rawText: string) => {
      const q = rawText.trim();
      if (!q) {
        setHint('Type a command or tap Mic to speak.');
        return;
      }
      clearEndpointTimer();
      fetchAbortRef.current?.abort();
      if (orbResetTimerRef.current !== null) {
        window.clearTimeout(orbResetTimerRef.current);
        orbResetTimerRef.current = null;
      }
      const ctrl = new AbortController();
      fetchAbortRef.current = ctrl;

      setHint('');
      setBusy(true);
      setOrbState('thinking');
      setReply('');
      setProvider('');
      setSteps([]);
      setFinalUrl('');
      setTrace(null);
      setCacheRef(null);

      try {
        const res = await fetch('/api/settings/local-command', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ command: q, mode: 'guide' }),
          signal: ctrl.signal,
        });
        const data = await res.json();
        if (ctrl.signal.aborted) return;
        if (!res.ok) {
          setReply(data?.detail || 'Command failed.');
          setOrbState('stopped');
          return;
        }
        setReply(data.reply || 'Done.');
        setProvider(data.provider || 'local');
        setTrace(data.decision_trace || null);
        setCacheRef(data.cache_ref || null);
        if (data.graph_run?.steps) {
          setSteps(data.graph_run.steps);
          setFinalUrl(data.graph_run.final_url || '');
        }
        setOrbState(data.graph_run?.status === 'failed' ? 'stopped' : 'acting');
        if (orbResetTimerRef.current !== null) {
          window.clearTimeout(orbResetTimerRef.current);
        }
        orbResetTimerRef.current = window.setTimeout(() => {
          orbResetTimerRef.current = null;
          setOrbState('standby');
        }, 2200);
      } catch (err: any) {
        if (err?.name === 'AbortError') return;
        setReply('Could not reach NEXUS Desktop backend. Is the app running?');
        setOrbState('stopped');
      } finally {
        if (fetchAbortRef.current === ctrl) {
          fetchAbortRef.current = null;
          setBusy(false);
        }
      }
    },
    [clearEndpointTimer]
  );

  useEffect(() => {
    if (replayCommand) {
      setInput(replayCommand);
      onReplayConsumed?.();
      runCommand(replayCommand);
    }
  }, [replayCommand, onReplayConsumed, runCommand]);

  async function stopActive() {
    abortedRef.current = true;
    clearEndpointTimer();
    cleanupVad();
    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    if (orbResetTimerRef.current !== null) {
      window.clearTimeout(orbResetTimerRef.current);
      orbResetTimerRef.current = null;
    }
    if (audioRef.current) {
      audioRef.current.pause();
      setSpeaking(false);
    }
    setRecording(false);
    setBusy(false);
    setOrbState('stopped');
    try {
      speechRef.current?.stop();
    } catch {
      // ignore
    }
    try {
      mediaRecRef.current?.stop();
    } catch {
      // ignore
    }
    await Promise.all([
      fetch('/api/graph/stop', { method: 'POST' }).catch(() => {}),
      fetch('/api/desktop/stop', { method: 'POST' }).catch(() => {}),
    ]);
    setHint('Stopped active command.');
  }

  async function startWhisperRecording() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setHint('Offline recording unavailable. Switched to Instant voice.');
      setVoiceMode('instant');
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = pickRecorderMime();
      const mr = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      chunksRef.current = [];
      mediaRecRef.current = mr;

      // Silence auto-stop via Web Audio AnalyserNode using configurable pauseMs (0 = Manual)
      if (pauseMs > 0) {
        try {
          const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
          if (AudioCtx) {
            const ctx = new AudioCtx();
            vadCtxRef.current = ctx;
            const src = ctx.createMediaStreamSource(stream);
            const analyser = ctx.createAnalyser();
            analyser.fftSize = 512;
            src.connect(analyser);
            const data = new Uint8Array(analyser.fftSize);
            let sawSpeech = false;
            let lastSpeechTs = Date.now();
            const startTs = Date.now();
            vadTimerRef.current = window.setInterval(() => {
              if (abortedRef.current || mr.state !== 'recording') {
                cleanupVad();
                return;
              }
              analyser.getByteTimeDomainData(data);
              let sum = 0;
              for (let i = 0; i < data.length; i++) {
                const v = (data[i] - 128) / 128;
                sum += v * v;
              }
              const rms = Math.sqrt(sum / data.length);
              if (rms > 0.025) {
                sawSpeech = true;
                lastSpeechTs = Date.now();
              } else if (sawSpeech && Date.now() - lastSpeechTs > pauseMs) {
                cleanupVad();
                setRecording(false);
                setOrbState('thinking');
                mr.stop();
              } else if (!sawSpeech && Date.now() - startTs > 12000) {
                cleanupVad();
                setRecording(false);
                setOrbState('standby');
                abortedRef.current = true;
                mr.stop();
                setHint('No speech detected. Tap Mic and try again.');
              }
            }, 120);
          }
        } catch {
          // Manual stop still works
        }
      }

      mr.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      mr.onerror = () => {
        cleanupVad();
        stream.getTracks().forEach((t) => t.stop());
        setRecording(false);
        setOrbState('standby');
        setHint('Microphone recording error. Try Instant mode or type below.');
      };
      mr.onstop = async () => {
        cleanupVad();
        stream.getTracks().forEach((t) => t.stop());
        if (abortedRef.current) {
          setOrbState('standby');
          return;
        }
        const blob = new Blob(chunksRef.current, { type: mimeType || 'audio/webm' });
        if (blob.size < 400) {
          setOrbState('standby');
          setHint('Recording was too short. Tap Mic and speak clearly.');
          return;
        }
        setHint('Transcribing offline with faster-whisper...');
        try {
          const fd = new FormData();
          fd.append('file', blob, 'command.webm');
          const ac = new AbortController();
          fetchAbortRef.current = ac;
          const r = await fetch('/api/voice/transcribe', { method: 'POST', body: fd, signal: ac.signal });
          const d = await r.json();
          if (abortedRef.current || fetchAbortRef.current !== ac) return;
          fetchAbortRef.current = null;
          if (d.ok && d.text) {
            setInput(d.text);
            setHint('');
            await runCommand(d.text);
          } else {
            setHint(d.note || 'Could not hear speech clearly. Try Instant mode or type below.');
            setOrbState('standby');
          }
        } catch (err: any) {
          if (err?.name === 'AbortError') return;
          setHint('Offline transcription failed. Try Instant mode or type below.');
          setOrbState('standby');
        }
      };

      mr.start();
      setRecording(true);
      setOrbState('listening');
      setHint(
        pauseMs > 0
          ? `Listening offline — waits ${(pauseMs / 1000).toFixed(1)}s after you finish...`
          : 'Listening offline — tap Mic again when finished.'
      );
      return true;
    } catch {
      setHint('Microphone access blocked or unavailable.');
      return false;
    }
  }

  function startInstantSpeech(): boolean {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) return false;
    try {
      const rec = new SR();
      rec.lang = 'en-US';
      rec.interimResults = true;
      // Continuous listening prevents Chrome/Edge from cutting off mid-sentence during brief pauses!
      rec.continuous = true;
      speechRef.current = rec;
      let latest = '';

      const scheduleSubmit = (text: string) => {
        clearEndpointTimer();
        if (pauseMs === 0) {
          setHint('Listening — tap Mic again or click Run when finished.');
          return;
        }
        setHint(`Keep speaking — running in ${(pauseMs / 1000).toFixed(1)}s after pause...`);
        endpointTimerRef.current = window.setTimeout(() => {
          if (abortedRef.current) return;
          endpointTimerRef.current = null;
          setRecording(false);
          try {
            rec.stop();
          } catch {
            // ignore
          }
          if (text.trim()) {
            setHint('');
            runCommand(text.trim());
          }
        }, pauseMs);
      };

      rec.onstart = () => {
        setRecording(true);
        setOrbState('listening');
        setHint(
          pauseMs > 0
            ? `Listening — speak freely (waits ${(pauseMs / 1000).toFixed(1)}s pause before running)...`
            : 'Listening — tap Mic again or click Run when finished.'
        );
      };
      rec.onresult = (ev: any) => {
        if (abortedRef.current) return;
        let finalText = '';
        let interimText = '';
        for (let i = 0; i < ev.results.length; i++) {
          const res = ev.results[i];
          const chunk = res[0]?.transcript || '';
          if (res.isFinal) {
            finalText += chunk + ' ';
          } else {
            interimText += chunk + ' ';
          }
        }
        latest = `${finalText}${interimText}`.replace(/\s+/g, ' ').trim();
        if (latest) {
          setInput(latest);
          scheduleSubmit(latest);
        }
      };
      rec.onerror = (ev: any) => {
        clearEndpointTimer();
        setRecording(false);
        setOrbState('standby');
        if (abortedRef.current) return;
        if (ev?.error === 'not-allowed') {
          setHint('Microphone permission blocked. Allow mic in browser settings.');
        } else if (ev?.error === 'no-speech') {
          setHint('No speech detected. Tap Mic and speak closer.');
        } else {
          setHint(`Voice error (${ev?.error || 'unknown'}). Switch to Offline Whisper or type below.`);
        }
      };
      rec.onend = () => {
        clearEndpointTimer();
        setRecording(false);
        if (!abortedRef.current && latest === '') {
          setOrbState((s) => (s === 'listening' ? 'standby' : s));
        }
      };
      rec.start();
      return true;
    } catch {
      return false;
    }
  }

  async function toggleMic() {
    if (recording) {
      clearEndpointTimer();
      cleanupVad();
      setRecording(false);
      try {
        mediaRecRef.current?.stop();
      } catch {
        // ignore
      }
      try {
        speechRef.current?.stop();
      } catch {
        // ignore
      }
      // Manual stop in Instant mode submits whatever is already in the box!
      if (voiceMode === 'instant' && input.trim()) {
        setHint('');
        await runCommand(input.trim());
      } else {
        setOrbState('thinking');
      }
      return;
    }

    // Tapping Mic while a task is running stops the active task cleanly!
    if (busy) {
      await stopActive();
      return;
    }

    abortedRef.current = false;
    setHint('');
    if (voiceMode === 'instant') {
      const ok = startInstantSpeech();
      if (!ok) {
        await startWhisperRecording();
      }
    } else {
      await startWhisperRecording();
    }
  }

  async function speakReply(text: string) {
    if (!text) return;
    setSpeaking(true);
    try {
      const res = await fetch('/api/voice/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: text.slice(0, 600) }),
      });
      if (!res.ok) throw new Error('TTS unavailable');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      if (audioRef.current) {
        audioRef.current.pause();
      }
      const audio = new Audio(url);
      audioRef.current = audio;
      audio.onended = () => {
        setSpeaking(false);
        URL.revokeObjectURL(url);
      };
      audio.onerror = () => setSpeaking(false);
      await audio.play();
    } catch {
      setSpeaking(false);
      setHint('Offline voice playback unavailable on this device.');
    }
  }

  return (
    <div className="space-y-5 pb-28">
      {/* Calm matte crimson/obsidian hero — zero chips below voice controls */}
      <section className="flex flex-col items-center text-center pt-1 pb-1 space-y-3">
        <div className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-[#121216] px-3 py-1 text-[11px] text-zinc-300">
          <span className={`h-1.5 w-1.5 rounded-full ${busy || recording ? 'bg-red-500 animate-pulse' : 'bg-red-500'}`} />
          <span className="font-mono">{activeBrain}</span>
        </div>

        <NexusOrb state={orbState} size={124} />

        <div className="space-y-1 max-w-xl">
          <h1 className="text-2xl md:text-3xl font-medium tracking-tight text-white">
            What do you want to finish?
          </h1>
          <p className="text-xs text-zinc-400">
            Tap <strong className="text-zinc-200">Mic</strong> to speak freely or type below and click <strong className="text-zinc-200">Run</strong>.
          </p>
        </div>

        {/* Separated Mic (always enabled for barge-in!) + Input + Run/Stop bar */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            clearEndpointTimer();
            runCommand(input);
          }}
          className="w-full max-w-2xl nexus-glass rounded-2xl p-1.5 flex items-center gap-2"
        >
          <button
            type="button"
            onClick={toggleMic}
            title={
              recording
                ? 'Finish & Run'
                : busy
                ? 'Stop active task'
                : voiceMode === 'instant'
                ? 'Speak (Instant)'
                : 'Speak (Offline Whisper)'
            }
            className={`inline-flex items-center justify-center rounded-xl p-2.5 transition shrink-0 ${
              recording || busy
                ? 'bg-red-600 text-white animate-pulse'
                : 'bg-white/[0.06] hover:bg-white/[0.12] text-zinc-200'
            }`}
          >
            {recording ? <MicOff className="w-4 h-4" /> : busy ? <Square className="w-4 h-4 fill-white" /> : <Mic className="w-4 h-4" />}
          </button>

          <input
            ref={inputRef}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              if (hint) setHint('');
            }}
            placeholder="Speak or type any task..."
            className="flex-1 min-w-0 bg-transparent px-2 py-2 text-sm text-white placeholder:text-zinc-500 focus:outline-none"
          />

          {busy ? (
            <button
              type="button"
              onClick={stopActive}
              className="inline-flex items-center gap-1.5 rounded-xl bg-red-700 hover:bg-red-600 px-3.5 py-2 text-xs font-semibold text-white shrink-0"
            >
              <Square className="w-3.5 h-3.5 fill-white" /> Stop
            </button>
          ) : (
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 rounded-xl bg-red-600 hover:bg-red-500 px-4 py-2 text-xs font-semibold text-white transition shrink-0"
            >
              <Play className="w-3.5 h-3.5 fill-white" /> Run
            </button>
          )}
        </form>

        {/* Compact Voice Mode + Pause Delay controls */}
        <div className="flex flex-wrap items-center justify-center gap-2">
          <div className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] bg-[#101014] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setVoiceMode('instant')}
              className={`rounded-full px-3 py-1 transition ${
                voiceMode === 'instant' ? 'bg-red-600 text-white font-medium' : 'text-zinc-400 hover:text-white'
              }`}
            >
              Instant Voice
            </button>
            <button
              type="button"
              onClick={() => setVoiceMode('whisper')}
              className={`rounded-full px-3 py-1 transition ${
                voiceMode === 'whisper' ? 'bg-red-600 text-white font-medium' : 'text-zinc-400 hover:text-white'
              }`}
            >
              Offline Whisper
            </button>
          </div>

          <div className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] bg-[#101014] px-2 py-0.5 text-[11px]">
            <span className="text-zinc-500 pr-1">Pause:</span>
            {PAUSE_OPTIONS.map((opt) => (
              <button
                key={opt.label}
                type="button"
                onClick={() => setPauseMs(opt.ms)}
                className={`rounded-full px-2 py-0.5 transition ${
                  pauseMs === opt.ms ? 'bg-white/15 text-white font-medium' : 'text-zinc-500 hover:text-zinc-200'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {hint && (
          <div className="text-xs text-zinc-300 bg-[#121216] border border-white/10 rounded-lg px-3 py-1.5">
            {hint}
          </div>
        )}
      </section>

      {/* Active thinking indicator */}
      {busy && (
        <div className="max-w-2xl mx-auto rounded-2xl border border-red-500/25 bg-[#101014] p-4 flex items-center gap-3 text-xs text-zinc-300">
          <Loader2 className="w-4 h-4 text-red-400 animate-spin shrink-0" />
          <span>Running locally via Step-Graph / Attention + Laya S1 + qwen2.5:3b...</span>
        </div>
      )}

      {/* Live Step-Graph progress checklist */}
      {steps.length > 0 && (
        <section className="max-w-2xl mx-auto rounded-2xl border border-white/10 bg-[#0f0f12] p-4 space-y-2.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-white">Step-Graph Execution</span>
            <span className="font-mono text-[11px] text-zinc-400">{provider}</span>
          </div>
          <div className="space-y-2">
            {steps.map((s) => (
              <div
                key={s.id}
                className="flex items-start gap-2.5 rounded-xl bg-[#09090b] border border-white/[0.06] px-3 py-2 text-xs"
              >
                {s.status === 'passed' ? (
                  <CheckCircle2 className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                ) : s.status === 'failed' ? (
                  <XCircle className="w-4 h-4 text-rose-500 shrink-0 mt-0.5" />
                ) : s.status === 'running' ? (
                  <Loader2 className="w-4 h-4 text-zinc-300 animate-spin shrink-0 mt-0.5" />
                ) : (
                  <Circle className="w-4 h-4 text-zinc-600 shrink-0 mt-0.5" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="text-zinc-100 font-medium">{s.label}</div>
                  {s.detail && <div className="text-[11px] text-zinc-500 truncate">{s.detail}</div>}
                </div>
              </div>
            ))}
          </div>
          {finalUrl && (
            <a
              href={finalUrl}
              target="_blank"
              rel="noreferrer"
              className="inline-block text-[11px] text-red-400 hover:underline font-mono truncate max-w-full"
            >
              {finalUrl}
            </a>
          )}
        </section>
      )}

      {/* Reply card with offline Voice Playback */}
      {reply && (
        <section className="max-w-2xl mx-auto rounded-2xl border border-red-500/20 bg-[#101014] p-4 space-y-3">
          <div className="flex items-start justify-between gap-3">
            <p className="text-sm text-zinc-100 leading-relaxed whitespace-pre-wrap">{reply}</p>
            <button
              type="button"
              onClick={() => speakReply(reply)}
              disabled={speaking}
              title="Speak offline"
              className="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] px-2.5 py-1.5 text-[11px] text-zinc-200 shrink-0"
            >
              <Volume2 className="w-3.5 h-3.5 text-red-400" />
              {speaking ? 'Speaking' : 'Speak'}
            </button>
          </div>
          {trace && (
            <div className="flex flex-wrap gap-1.5 text-[10px] font-mono text-zinc-400">
              <span className="rounded bg-[#18181d] border border-white/[0.07] px-2 py-0.5">
                S1: {trace.system1_route} ({Math.round((trace.confidence || 0) * 100)}%)
              </span>
              <span className="rounded bg-[#18181d] border border-white/[0.07] px-2 py-0.5">
                risk: {trace.risk_tier}
              </span>
              <span className="rounded bg-[#18181d] border border-white/[0.07] px-2 py-0.5">
                {provider || (trace.escalated_to_system2 ? 'qwen2.5:3b' : 'fast-path')}
              </span>
              {cacheRef && (
                <span className="rounded bg-red-950/40 border border-red-500/30 px-2 py-0.5 text-red-200">
                  cache ref: {cacheRef.skill_id || 'task'}
                </span>
              )}
              <span className="rounded bg-[#18181d] border border-white/[0.07] px-2 py-0.5">
                {trace.total_latency_ms ?? trace.latency_ms} ms
              </span>
            </div>
          )}
        </section>
      )}

      <div className="text-center pt-1">
        <button
          onClick={onOpenSettings}
          className="text-xs text-zinc-500 hover:text-zinc-200 underline underline-offset-4 transition"
        >
          Voice clone, local models &amp; NEXUS Mobile link
        </button>
      </div>
    </div>
  );
};
