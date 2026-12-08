import React, { useEffect, useState } from 'react';
import { FileUp, Plus, Save, Trash2 } from 'lucide-react';
import { api, ProfileData } from '../api/client';

export const VaultPage: React.FC<{ onUpdated: () => void }> = ({ onUpdated }) => {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [sections, setSections] = useState<Record<string, any[]>>({});
  const [docs, setDocs] = useState<any[]>([]);
  const [statusMsg, setStatusMsg] = useState('');

  const [newSkill, setNewSkill] = useState('');
  const [projName, setProjName] = useState('');
  const [projDesc, setProjDesc] = useState('');
  const [projTech, setProjTech] = useState('');
  const [projUrl, setProjUrl] = useState('');
  const [achTitle, setAchTitle] = useState('');
  const [achSummary, setAchSummary] = useState('');
  const [docType, setDocType] = useState('resume');

  async function load() {
    const [p, d] = await Promise.all([api.getProfile(), api.listDocuments()]);
    setProfile(p.profile);
    setSections(p.sections);
    setDocs(d);
  }

  useEffect(() => {
    load();
  }, []);

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    if (!profile) return;
    await api.updateProfile(profile);
    setStatusMsg('Profile saved inside personal/profile/profile.json');
    onUpdated();
  }

  async function addSkill(e: React.FormEvent) {
    e.preventDefault();
    if (!newSkill.trim()) return;
    await api.addSectionItem('skills', { name: newSkill.trim(), level: 'intermediate' });
    setNewSkill('');
    await load();
    onUpdated();
  }

  async function addProject(e: React.FormEvent) {
    e.preventDefault();
    if (!projName.trim() || !projDesc.trim()) return;
    await api.addSectionItem('projects', {
      name: projName.trim(),
      description: projDesc.trim(),
      tech_stack: projTech.split(',').map((s) => s.trim()).filter(Boolean),
      repo_url: projUrl.trim(),
      highlights: [],
    });
    setProjName('');
    setProjDesc('');
    setProjTech('');
    setProjUrl('');
    await load();
    onUpdated();
  }

  async function addAchievement(e: React.FormEvent) {
    e.preventDefault();
    if (!achTitle.trim() || !achSummary.trim()) return;
    await api.addSectionItem('achievements', {
      title: achTitle.trim(),
      summary: achSummary.trim(),
    });
    setAchTitle('');
    setAchSummary('');
    await load();
    onUpdated();
  }

  async function removeItem(section: string, idx: number) {
    await api.deleteSectionItem(section, idx);
    await load();
    onUpdated();
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    await api.uploadDocument(file, docType);
    setStatusMsg(`Uploaded & indexed '${file.name}' inside personal/documents/`);
    await load();
    onUpdated();
  }

  if (!profile) return <div className="text-slate-400">Loading personal vault...</div>;

  return (
    <div className="space-y-6">
      {statusMsg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 px-4 py-2.5 text-sm text-emerald-300">
          {statusMsg}
        </div>
      )}

      <form onSubmit={saveProfile} className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-white">Core Personal Profile (Saved in personal/profile/)</h2>
          <button
            type="submit"
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3.5 py-1.5 text-sm font-medium text-white"
          >
            <Save className="w-4 h-4" /> Save Profile
          </button>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <input
            value={profile.full_name}
            onChange={(e) => setProfile({ ...profile, full_name: e.target.value })}
            placeholder="Full Name"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.headline}
            onChange={(e) => setProfile({ ...profile, headline: e.target.value })}
            placeholder="Headline (e.g. AI & Full-Stack Engineer)"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.email}
            onChange={(e) => setProfile({ ...profile, email: e.target.value })}
            placeholder="Email"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.location}
            onChange={(e) => setProfile({ ...profile, location: e.target.value })}
            placeholder="Location (e.g. Bengaluru, India / Remote)"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.linkedin_url}
            onChange={(e) => setProfile({ ...profile, linkedin_url: e.target.value })}
            placeholder="LinkedIn URL"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.github_url}
            onChange={(e) => setProfile({ ...profile, github_url: e.target.value })}
            placeholder="GitHub URL"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <input
            value={profile.target_roles.join(', ')}
            onChange={(e) =>
              setProfile({
                ...profile,
                target_roles: e.target.value.split(',').map((s) => s.trim()).filter(Boolean),
              })
            }
            placeholder="Target Roles (comma-separated)"
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white md:col-span-2"
          />
        </div>
        <textarea
          rows={3}
          value={profile.summary}
          onChange={(e) => setProfile({ ...profile, summary: e.target.value })}
          placeholder="Professional summary grounded in your verified work..."
          className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
        />
      </form>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <h3 className="text-sm font-semibold text-white">Verified Skills</h3>
          <form onSubmit={addSkill} className="flex gap-2">
            <input
              value={newSkill}
              onChange={(e) => setNewSkill(e.target.value)}
              placeholder="Add skill (e.g. Python, FastAPI, React)"
              className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <button type="submit" className="rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-sm text-white">
              <Plus className="w-4 h-4" />
            </button>
          </form>
          <div className="flex flex-wrap gap-2">
            {(sections.skills || []).map((s, idx) => (
              <span
                key={idx}
                className="inline-flex items-center gap-1.5 rounded-full bg-indigo-500/15 border border-indigo-500/30 px-3 py-1 text-xs text-indigo-200"
              >
                {s.name}
                <button onClick={() => removeItem('skills', idx)} className="text-slate-400 hover:text-rose-400">
                  &times;
                </button>
              </span>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <h3 className="text-sm font-semibold text-white">Documents & Master Resumes (personal/documents/)</h3>
          <div className="flex items-center gap-2">
            <select
              value={docType}
              onChange={(e) => setDocType(e.target.value)}
              className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
            >
              <option value="resume">Master Resume</option>
              <option value="certificate">Certificate</option>
              <option value="note">Career Note</option>
            </select>
            <label className="cursor-pointer inline-flex items-center gap-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3.5 py-2 text-sm text-white">
              <FileUp className="w-4 h-4" /> Upload PDF / DOCX / MD
              <input type="file" accept=".pdf,.docx,.md,.txt" className="hidden" onChange={handleFileUpload} />
            </label>
          </div>
          <ul className="space-y-2 text-xs">
            {docs.map((d) => (
              <li key={d.id} className="flex items-center justify-between rounded-lg bg-slate-950 border border-slate-800 px-3 py-2">
                <div>
                  <span className="font-medium text-white">{d.title}</span>
                  <span className="ml-2 text-slate-400">({d.doc_type}, {d.chunk_count} chunks)</span>
                </div>
                <button
                  onClick={async () => {
                    await api.deleteDocument(d.id);
                    await load();
                    onUpdated();
                  }}
                  className="text-slate-400 hover:text-rose-400"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <h3 className="text-sm font-semibold text-white">Verified Projects</h3>
          <form onSubmit={addProject} className="space-y-2">
            <input
              value={projName}
              onChange={(e) => setProjName(e.target.value)}
              placeholder="Project Name"
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <input
              value={projTech}
              onChange={(e) => setProjTech(e.target.value)}
              placeholder="Tech stack (comma-separated)"
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <input
              value={projUrl}
              onChange={(e) => setProjUrl(e.target.value)}
              placeholder="GitHub Repo URL"
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <textarea
              rows={2}
              value={projDesc}
              onChange={(e) => setProjDesc(e.target.value)}
              placeholder="What you built and verified outcomes..."
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <button type="submit" className="rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium text-white">
              Add Project
            </button>
          </form>
          <div className="space-y-2">
            {(sections.projects || []).map((p, idx) => (
              <div key={idx} className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs flex justify-between gap-2">
                <div>
                  <div className="font-semibold text-white">{p.name}</div>
                  <div className="text-slate-400 mt-0.5">{p.description}</div>
                </div>
                <button onClick={() => removeItem('projects', idx)} className="text-slate-500 hover:text-rose-400">
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <h3 className="text-sm font-semibold text-white">Achievements & Milestones</h3>
          <form onSubmit={addAchievement} className="space-y-2">
            <input
              value={achTitle}
              onChange={(e) => setAchTitle(e.target.value)}
              placeholder="Achievement Title (e.g. Shipped NexusOS v1)"
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <textarea
              rows={2}
              value={achSummary}
              onChange={(e) => setAchSummary(e.target.value)}
              placeholder="Summary of achievement..."
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
            />
            <button type="submit" className="rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium text-white">
              Add Achievement
            </button>
          </form>
          <div className="space-y-2">
            {(sections.achievements || []).map((a, idx) => (
              <div key={idx} className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs flex justify-between gap-2">
                <div>
                  <div className="font-semibold text-white">{a.title}</div>
                  <div className="text-slate-400 mt-0.5">{a.summary}</div>
                </div>
                <button onClick={() => removeItem('achievements', idx)} className="text-slate-500 hover:text-rose-400">
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
