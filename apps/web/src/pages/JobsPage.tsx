import React, { useEffect, useState } from 'react';
import { Download, ExternalLink, FileText, Link2, Search } from 'lucide-react';
import { api, ApplicationItem, JobItem } from '../api/client';

export const JobsPage: React.FC<{ onJobsChange: () => void }> = ({ onJobsChange }) => {
  const [query, setQuery] = useState('AI Engineer');
  const [location, setLocation] = useState('');
  const [remoteOnly, setRemoteOnly] = useState(false);
  const [importUrl, setImportUrl] = useState('');
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [apps, setApps] = useState<ApplicationItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [generatingId, setGeneratingId] = useState<number | null>(null);
  const [previewResume, setPreviewResume] = useState<{
    title: string;
    resume_md: string;
    cover_letter: string;
    missing_skills: string[];
  } | null>(null);
  const [error, setError] = useState('');

  async function refresh() {
    const [j, a] = await Promise.all([api.listJobs(), api.listApplications()]);
    setJobs(j);
    setApps(a);
    onJobsChange();
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    setSearching(true);
    try {
      await api.searchJobs({
        query,
        location,
        remote_only: remoteOnly,
        limit: 15,
        boards: ['web', 'greenhouse', 'lever'],
      });
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSearching(false);
    }
  }

  async function handleImportUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!importUrl.trim()) return;
    setError('');
    setSearching(true);
    try {
      await api.importJobUrl(importUrl.trim());
      setImportUrl('');
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSearching(false);
    }
  }

  async function handleGenerateResume(job: JobItem) {
    setGeneratingId(job.id);
    setError('');
    try {
      const res = await api.generateResume({
        job_id: job.id,
        role_title: job.title,
        company: job.company,
        apply_url: job.apply_url,
        job_description: job.description,
        include_cover_letter: true,
      });
      setPreviewResume({
        title: `${job.title} @ ${job.company}`,
        resume_md: res.resume_md,
        cover_letter: res.cover_letter,
        missing_skills: res.missing_skills,
      });
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setGeneratingId(null);
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-4 py-2 text-sm text-rose-300">
          {error}
        </div>
      )}

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-white">Job Search Engine (Direct Apply Links + Match Score)</h2>
          <p className="text-xs text-slate-400">
            Searches across web search & public ATS boards (Greenhouse, Lever) and returns direct apply links—no auto-apply bots.
          </p>
        </div>

        <form onSubmit={handleSearch} className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Role (e.g. AI Engineer Intern)"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white md:col-span-2"
          />
          <input
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            placeholder="Location (optional, e.g. India)"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <button
            type="submit"
            disabled={searching}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-2 text-sm font-medium text-white"
          >
            <Search className="w-4 h-4" /> {searching ? 'Searching...' : 'Search Jobs'}
          </button>
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={remoteOnly}
              onChange={(e) => setRemoteOnly(e.target.checked)}
            />
            Remote only
          </label>
        </form>

        <form onSubmit={handleImportUrl} className="flex gap-2 pt-2 border-t border-slate-800">
          <input
            value={importUrl}
            onChange={(e) => setImportUrl(e.target.value)}
            placeholder="Or paste any job link directly to analyze & generate a tailored resume..."
            className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
          />
          <button
            type="submit"
            disabled={searching}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 px-3.5 py-1.5 text-sm text-white"
          >
            <Link2 className="w-4 h-4" /> Import URL
          </button>
        </form>
      </div>

      {previewResume && (
        <div className="rounded-xl border border-indigo-500/40 bg-slate-900 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-indigo-300">
              Generated Role-Specific Resume & Cover Letter: {previewResume.title}
            </h3>
            <button onClick={() => setPreviewResume(null)} className="text-xs text-slate-400 hover:text-white">
              Close
            </button>
          </div>
          {previewResume.missing_skills.length > 0 && (
            <div className="text-xs text-amber-300">
              Missing skills flagged (not fabricated): {previewResume.missing_skills.join(', ')}
            </div>
          )}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <pre className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap max-h-80 overflow-y-auto">
              {previewResume.resume_md}
            </pre>
            <pre className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap max-h-80 overflow-y-auto">
              {previewResume.cover_letter}
            </pre>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 space-y-3">
          <h3 className="text-sm font-semibold text-white">Matched Roles & Direct Apply Links ({jobs.length})</h3>
          {jobs.length === 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-400">
              Run a search or paste a job URL above to discover direct apply links.
            </div>
          )}
          {jobs.map((job) => (
            <div key={job.id} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-2.5">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="font-semibold text-white">{job.title}</div>
                  <div className="text-xs text-slate-400">
                    {job.company} &bull; {job.location} &bull; <span className="uppercase">{job.source_name}</span>
                  </div>
                </div>
                <span className="rounded-full bg-indigo-500/20 border border-indigo-500/40 px-2.5 py-0.5 text-xs font-semibold text-indigo-300">
                  {job.match_score}% Match
                </span>
              </div>
              {job.match_explanation?.missing_skills && job.match_explanation.missing_skills.length > 0 && (
                <div className="text-xs text-amber-300">
                  Gaps: {job.match_explanation.missing_skills.join(', ')}
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <a
                  href={job.apply_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> Open Apply Link
                </a>
                <button
                  onClick={() => handleGenerateResume(job)}
                  disabled={generatingId === job.id}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <FileText className="w-3.5 h-3.5" />
                  {generatingId === job.id ? 'Generating...' : 'Generate Tailored Resume'}
                </button>
              </div>
            </div>
          ))}
        </div>

        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-white">My Role Applications ({apps.length})</h3>
          {apps.map((app) => (
            <div key={app.id} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-2 text-xs">
              <div className="font-semibold text-white">{app.role_title}</div>
              <div className="text-slate-400">{app.company}</div>
              <div className="flex items-center justify-between gap-2">
                <select
                  value={app.stage}
                  onChange={async (e) => {
                    await api.updateApplicationStage(app.id, e.target.value);
                    await refresh();
                  }}
                  className="rounded bg-slate-950 border border-slate-700 px-2 py-1 text-xs text-white"
                >
                  <option value="resume_ready">Resume Ready</option>
                  <option value="applied">Applied by Me</option>
                  <option value="interviewing">Interviewing</option>
                  <option value="offer">Offer</option>
                  <option value="rejected">Rejected</option>
                </select>
                {app.apply_url && (
                  <a href={app.apply_url} target="_blank" rel="noreferrer" className="text-emerald-400 hover:underline">
                    Apply URL
                  </a>
                )}
              </div>
              <div className="flex flex-wrap gap-2 pt-1">
                {app.has_pdf && (
                  <a
                    href={`/api/applications/${app.id}/download/pdf`}
                    className="inline-flex items-center gap-1 rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-slate-200"
                  >
                    <Download className="w-3 h-3" /> PDF
                  </a>
                )}
                {app.has_docx && (
                  <a
                    href={`/api/applications/${app.id}/download/docx`}
                    className="inline-flex items-center gap-1 rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-slate-200"
                  >
                    <Download className="w-3 h-3" /> DOCX
                  </a>
                )}
                {app.has_cover_letter && (
                  <a
                    href={`/api/applications/${app.id}/download/cover_letter`}
                    className="inline-flex items-center gap-1 rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-slate-200"
                  >
                    <Download className="w-3 h-3" /> Cover Letter
                  </a>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
