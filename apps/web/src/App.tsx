import React, { useEffect, useState } from 'react';
import {
  Briefcase,
  FolderLock,
  LayoutDashboard,
  Mail,
  Share2,
  ShieldCheck,
  Users,
} from 'lucide-react';
import { AccountInfo, api, ApprovalItem, HealthInfo, JobItem } from './api/client';
import { AccountsPage } from './pages/AccountsPage';
import { ApprovalsPage } from './pages/ApprovalsPage';
import { JobsPage } from './pages/JobsPage';
import { OverviewPage } from './pages/OverviewPage';
import { RecruitmentPage } from './pages/RecruitmentPage';
import { ShareHubPage } from './pages/ShareHubPage';
import { VaultPage } from './pages/VaultPage';

const TABS = [
  { id: 'overview', label: 'Overview & AI', icon: LayoutDashboard },
  { id: 'vault', label: 'My Vault', icon: FolderLock },
  { id: 'jobs', label: 'Jobs & Resumes', icon: Briefcase },
  { id: 'share', label: 'Share Hub', icon: Share2 },
  { id: 'accounts', label: 'Accounts', icon: Users },
  { id: 'approvals', label: 'Approvals', icon: ShieldCheck },
  { id: 'recruitment', label: 'Inbox', icon: Mail },
];

export function App() {
  const [tab, setTab] = useState('overview');
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [completeness, setCompleteness] = useState(0);

  async function refreshCore() {
    try {
      const [h, acc, app, j, p] = await Promise.all([
        api.health(),
        api.listAccounts(),
        api.listApprovals(),
        api.listJobs(),
        api.getProfile(),
      ]);
      setHealth(h);
      setAccounts(acc);
      setApprovals(app);
      setJobs(j);
      setCompleteness(p.completeness);
    } catch {
      // Backend may still be booting
    }
  }

  useEffect(() => {
    refreshCore();
  }, []);

  const pendingCount = approvals.filter((a) => a.status === 'pending').length;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col md:flex-row">
      <aside className="w-full md:w-64 border-b md:border-b-0 md:border-r border-slate-800 bg-slate-950/90 p-4 flex flex-col gap-6">
        <div>
          <div className="text-lg font-bold tracking-tight text-white">NexusOS</div>
          <div className="text-xs text-slate-400">Personal AI Career & Account Manager</div>
        </div>

        <nav className="flex md:flex-col gap-1 overflow-x-auto">
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm font-medium whitespace-nowrap transition ${
                  active
                    ? 'bg-indigo-600 text-white'
                    : 'text-slate-300 hover:bg-slate-900 hover:text-white'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="w-4 h-4" />
                  {t.label}
                </span>
                {t.id === 'approvals' && pendingCount > 0 && (
                  <span className="rounded-full bg-amber-400 text-slate-950 px-1.5 py-0.2 text-xs font-bold">
                    {pendingCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="hidden md:block mt-auto rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs text-slate-400">
          All personal data stays inside <span className="text-emerald-400 font-mono">personal/</span> (gitignored).
        </div>
      </aside>

      <main className="flex-1 p-5 md:p-8 max-w-6xl w-full mx-auto">
        {tab === 'overview' && (
          <OverviewPage
            health={health}
            accounts={accounts}
            approvals={approvals}
            jobs={jobs}
            completeness={completeness}
            onNavigate={setTab}
          />
        )}
        {tab === 'vault' && <VaultPage onUpdated={refreshCore} />}
        {tab === 'jobs' && <JobsPage onJobsChange={refreshCore} />}
        {tab === 'share' && <ShareHubPage onApprovalQueued={refreshCore} />}
        {tab === 'accounts' && <AccountsPage accounts={accounts} onRefresh={refreshCore} />}
        {tab === 'approvals' && <ApprovalsPage approvals={approvals} onRefresh={refreshCore} />}
        {tab === 'recruitment' && <RecruitmentPage />}
      </main>
    </div>
  );
}

export default App;
