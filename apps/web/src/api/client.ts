export interface HealthInfo {
  status: string;
  vault_dir: string;
  llm: {
    configured_mode: string;
    active_provider: string;
    gemini_configured: string;
    openai_configured: string;
    ollama_url: string;
  };
  vectors: {
    total_chunks: number;
    total_sources: number;
  };
}

export interface ProfileData {
  full_name: string;
  headline: string;
  email: string;
  phone: string;
  location: string;
  linkedin_url: string;
  github_url: string;
  portfolio_url: string;
  summary: string;
  target_roles: string[];
  preferred_locations: string[];
  work_preferences: string[];
  graduation_year: string;
  writing_tone: string;
}

export interface JobItem {
  id: number;
  title: string;
  company: string;
  location: string;
  work_mode: string;
  employment_type: string;
  source_name: string;
  apply_url: string;
  description: string;
  required_skills: string[];
  match_score: number;
  match_explanation: {
    overall_score?: number;
    matched_skills?: string[];
    missing_skills?: string[];
    matching_evidence?: string[];
    note?: string;
  };
  status: string;
  last_checked_at: string;
}

export interface ApplicationItem {
  id: number;
  job_id: number | null;
  role_title: string;
  company: string;
  apply_url: string;
  stage: string;
  missing_skills: string[];
  notes: string;
  has_pdf: boolean;
  has_docx: boolean;
  has_cover_letter: boolean;
  updated_at: string;
}

export interface AccountInfo {
  platform: string;
  account_label: string;
  status: string;
  scopes: string[];
  capabilities: Record<string, boolean>;
  last_sync_at: string | null;
  last_error: string | null;
}

export interface ApprovalItem {
  id: number;
  action_type: string;
  target_platform: string;
  target_account: string;
  summary: string;
  payload: Record<string, unknown>;
  payload_hash: string;
  source_refs: string[];
  status: string;
  result: Record<string, unknown>;
  created_at: string;
  decided_at: string | null;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export const api = {
  health: () => request<HealthInfo>('/api/health'),
  getProfile: () =>
    request<{
      profile: ProfileData;
      sections: Record<string, any[]>;
      completeness: number;
    }>('/api/profile'),
  updateProfile: (profile: ProfileData) =>
    request<{ profile: ProfileData }>('/api/profile', {
      method: 'PUT',
      body: JSON.stringify(profile),
    }),
  addSectionItem: (section: string, item: Record<string, unknown>) =>
    request<{ items: any[] }>(`/api/profile/sections/${section}`, {
      method: 'POST',
      body: JSON.stringify(item),
    }),
  deleteSectionItem: (section: string, index: number) =>
    request<{ items: any[] }>(`/api/profile/sections/${section}/${index}`, {
      method: 'DELETE',
    }),
  listDocuments: () => request<any[]>('/api/documents'),
  uploadDocument: async (file: File, docType: string) => {
    const form = new FormData();
    form.append('file', file);
    form.append('doc_type', docType);
    const res = await fetch('/api/documents/upload', { method: 'POST', body: form });
    if (!res.ok) throw new Error('Upload failed');
    return res.json();
  },
  deleteDocument: (id: number) => request(`/api/documents/${id}`, { method: 'DELETE' }),
  chatAssistant: (message: string) =>
    request<{ reply: string; provider: string; sources: any[] }>('/api/assistant/chat', {
      method: 'POST',
      body: JSON.stringify({ message, include_documents: true }),
    }),
  listAccounts: () => request<AccountInfo[]>('/api/accounts'),
  connectAccount: (platform: string, payload: Record<string, unknown>) =>
    request(`/api/accounts/${platform}/connect`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  disconnectAccount: (platform: string) =>
    request(`/api/accounts/${platform}/disconnect`, { method: 'POST' }),
  listGithubRepos: () => request<{ items: any[] }>('/api/github/repos'),
  polishGithubReadme: (repo_full_name: string, goal: string) =>
    request<{ proposed_readme: string; provider: string; approval_id: number }>(
      '/api/github/polish-readme',
      { method: 'POST', body: JSON.stringify({ repo_full_name, goal }) }
    ),
  searchJobs: (payload: {
    query: string;
    location: string;
    remote_only: boolean;
    limit: number;
    boards: string[];
  }) =>
    request<{ count: number; jobs: JobItem[] }>('/api/jobs/search', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  importJobUrl: (url: string) =>
    request<JobItem>('/api/jobs/import-url', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),
  listJobs: () => request<JobItem[]>('/api/jobs'),
  generateResume: (payload: {
    job_id?: number;
    role_title: string;
    company: string;
    apply_url: string;
    job_description: string;
    include_cover_letter: boolean;
  }) =>
    request<{
      application: ApplicationItem;
      resume_md: string;
      cover_letter: string;
      matched_skills: string[];
      missing_skills: string[];
    }>('/api/jobs/generate-resume', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listApplications: () => request<ApplicationItem[]>('/api/applications'),
  updateApplicationStage: (id: number, stage: string, notes?: string) =>
    request(`/api/applications/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ stage, notes }),
    }),
  composeShare: (payload: {
    source_type: string;
    title: string;
    details: string;
    url: string;
    platforms: string[];
  }) =>
    request<{ items: Array<{ platform: string; title: string; content: string; provider: string }> }>(
      '/api/shares/compose',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  queueShare: (payload: {
    source_type: string;
    source_title: string;
    raw_input: string;
    items: Array<{ platform: string; title: string; content: string }>;
  }) =>
    request<{ batch_id: number; queued: any[] }>('/api/shares/queue', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listShares: () => request<any[]>('/api/shares'),
  listApprovals: (status?: string) =>
    request<ApprovalItem[]>(status ? `/api/approvals?status=${status}` : '/api/approvals'),
  decideApproval: (id: number, decision: string, edited_payload?: Record<string, unknown>) =>
    request<{ id: number; status: string; result: Record<string, unknown> }>(
      `/api/approvals/${id}/decide`,
      { method: 'POST', body: JSON.stringify({ decision, edited_payload }) }
    ),
  listAudit: () => request<any[]>('/api/audit'),
  listRecruitment: () => request<any[]>('/api/recruitment'),
  syncGmail: () => request<{ synced: number }>('/api/recruitment/sync-gmail', { method: 'POST' }),
  analyzeRecruitment: (payload: { sender: string; subject: string; body: string }) =>
    request('/api/recruitment/analyze', { method: 'POST', body: JSON.stringify(payload) }),
};
