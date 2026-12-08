# NexusOS

**One intelligent, local-first personal AI manager for your career, accounts, job applications, and professional updates.**

## Core Design Principles

1. **Everything Related to You in One Gitignored Folder (`personal/`):**  
   All personal profile facts, resumes, certificates, encrypted OAuth tokens, API keys, local SQLite database, ChromaDB vector embeddings, tailored job resumes, share history, and audit logs live strictly inside [`personal/`](./personal.example/README.md), which is excluded by [`.gitignore`](./.gitignore).
2. **Job Search Engine + Role-Specific Resume Generation (You Stay in Control):**  
   Searches permitted public ATS boards (Greenhouse, Lever, Ashby) and web search providers to surface direct **Apply Links** ranked against your verified profile, then generates tailored ATS-clean resumes (`.pdf`, `.docx`, `.md`) and cover letters—without browser auto-apply bots or fabricated claims.
3. **Personal Manager for Achievements & Cross-Platform Sharing (LinkedIn & GitHub Focus):**  
   Turns verified projects, GitHub releases, and achievements into professional updates—helping polish GitHub READMEs/summaries and share across LinkedIn and other connected accounts from one unified **Approval Center**.
4. **Human-in-the-Loop Security:**  
   Read & prepare automatically; require explicit user approval before any external action (publishing a post, editing a GitHub file, sending an email, or creating a calendar event).

## Quick Start

### 1. Prerequisites
- Python 3.11+
- Node.js 20+ and npm

### 2. Configure Your Vault
Your personal data stays in `F:\NexusOS\personal\`. Copy `.env.example` to `personal/secrets/.env.local` (or `.env`) and add your preferred LLM key (`GEMINI_API_KEY`, `OPENAI_API_KEY`, or run local `OLLAMA_BASE_URL`).

### 3. Run Locally
```powershell
# Start both API (port 8000) and Web UI (port 5173)
.\scripts\dev.ps1
```

Or run them separately:
```powershell
# Backend
cd apps/api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend
cd apps/web
npm install
npm run dev
```

### 4. Verify Git Privacy Before Pushing
```powershell
.\scripts\verify_gitignore.ps1
```
