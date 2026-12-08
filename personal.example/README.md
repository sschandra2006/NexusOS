# `personal/` Vault Structure (Example Reference)

All real user data lives in `F:\NexusOS\personal\`, which is ignored by `.gitignore`.  
This `personal.example/` directory documents the layout safely for GitHub without storing any personal information.

```text
personal/
├── config.json          # Personal preferences, autonomy rules, default target roles
├── secrets/
│   ├── .env.local       # Your real API keys and OAuth client secrets
│   ├── oauth_tokens.enc # Encrypted OAuth/PAT tokens for connected accounts
│   └── master.key       # Local Fernet encryption key
├── profile/
│   ├── profile.json     # Identity, headline, links, target roles, locations
│   ├── facts.json       # Verified profile facts with source & verification status
│   ├── skills.json
│   ├── experience.json
│   ├── education.json
│   ├── projects.json
│   └── achievements.json
├── documents/
│   ├── resumes/         # Master resumes (PDF/DOCX/MD)
│   ├── certificates/    # Certificates & transcripts
│   └── notes/           # Career & interview prep notes
├── jobs/
│   ├── searches.json    # Saved job search queries
│   ├── listings.json    # Cached job links & match reports
│   └── applications/    # Role-specific tailored resumes, cover letters & status
├── shares/
│   ├── drafts/          # Pending cross-platform share payloads
│   └── history.json     # Published/manual share history
├── db/
│   ├── nexus.db         # Local SQLite database
│   └── vectors/         # Embedded vector store (ChromaDB / local fallback)
└── logs/
    ├── audit.jsonl      # Approval and external action audit trail
    └── app.log
```
