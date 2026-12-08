import React, { useEffect, useState } from 'react';
import { Mail, RefreshCw } from 'lucide-react';
import { api } from '../api/client';

export const RecruitmentPage: React.FC = () => {
  const [items, setItems] = useState<any[]>([]);
  const [sender, setSender] = useState('');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [msg, setMsg] = useState('');

  async function load() {
    setItems(await api.listRecruitment());
  }

  useEffect(() => {
    load();
  }, []);

  async function handleAnalyze(e: React.FormEvent) {
    e.preventDefault();
    if (!subject.trim() || !body.trim()) return;
    await api.analyzeRecruitment({ sender, subject, body });
    setSender('');
    setSubject('');
    setBody('');
    setMsg('Classified message and prepared draft reply.');
    await load();
  }

  async function handleSyncGmail() {
    setMsg('');
    try {
      const res = await api.syncGmail();
      setMsg(`Synced ${res.synced} recruitment emails from Gmail.`);
      await load();
    } catch (e: any) {
      setMsg(`Gmail sync note: ${e.message}`);
    }
  }

  return (
    <div className="space-y-6">
      {msg && (
        <div className="rounded-lg border border-indigo-500/40 bg-indigo-950/30 px-4 py-2 text-sm text-indigo-200">
          {msg}
        </div>
      )}

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Mail className="w-5 h-5 text-indigo-400" />
            <h2 className="text-base font-semibold text-white">Recruitment Inbox & Interview Extractor</h2>
          </div>
          <button
            onClick={handleSyncGmail}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium text-white"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Sync Gmail
          </button>
        </div>

        <form onSubmit={handleAnalyze} className="space-y-2">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            <input
              value={sender}
              onChange={(e) => setSender(e.target.value)}
              placeholder="Recruiter Email (optional)"
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <input
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              placeholder="Email Subject (e.g. Interview Invitation — AI Engineer)"
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
          </div>
          <textarea
            rows={3}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder="Paste a recruitment email to classify stage, extract meeting link, and draft a reply..."
            className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <button
            type="submit"
            className="rounded-lg bg-indigo-600 hover:bg-indigo-500 px-4 py-1.5 text-sm font-medium text-white"
          >
            Analyze & Draft Reply
          </button>
        </form>
      </div>

      <div className="space-y-3">
        {items.map((it) => (
          <div key={it.id} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-2 text-xs">
            <div className="flex items-center justify-between">
              <div className="font-semibold text-white">{it.subject}</div>
              <span className="rounded-full bg-indigo-500/20 px-2.5 py-0.5 text-indigo-300 uppercase">
                {it.stage}
              </span>
            </div>
            {it.sender && <div className="text-slate-400">From: {it.sender}</div>}
            {it.meeting_link && (
              <div>
                Meeting Link:{' '}
                <a href={it.meeting_link} target="_blank" rel="noreferrer" className="text-emerald-400 hover:underline">
                  {it.meeting_link}
                </a>
              </div>
            )}
            {it.draft_reply && (
              <div className="rounded bg-slate-950 border border-slate-800 p-2.5 text-slate-200 whitespace-pre-wrap">
                <div className="text-slate-400 mb-1">Draft Reply:</div>
                {it.draft_reply}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
