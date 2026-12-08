# NEXUS --- Personal AI Operating System

## Product Requirements Document (PRD)

**Document version:** 1.0\
**Status:** Initial requirements specification\
**Product type:** Personal AI career, professional-presence, and
productivity platform\
**Primary user:** Individual professional / student\
**Working name:** NEXUS\
**Tagline:** One intelligent system for your professional life.

------------------------------------------------------------------------

## 1. Product Overview

NEXUS is a personalized AI operating system that brings a user's
professional identity, social presence, job discovery, applications,
communications, calendar, projects, and career development into one
coordinated workspace.

The system maintains a structured understanding of the user and uses
that context to recommend and prepare relevant actions across connected
platforms.

NEXUS combines: - A central personal knowledge base. - A conversational
AI assistant. - Specialized workflow agents. - Integrations with
supported external services. - Scheduled background monitoring and task
execution. - Human approval for consequential external actions.

NEXUS is not intended to be an unrestricted bot that independently
controls every account. It must operate within each platform's official
APIs, permissions, terms, and automation rules.

### 1.1 Product vision

Build one reliable system that understands the user's professional
goals, helps maintain a credible online presence, discovers relevant
opportunities, prepares high-quality applications, organizes recruitment
communications, and recommends actions that support long-term career
growth.

### 1.2 Core product principle

**Automate research and preparation; require user approval for
consequential actions.**

Examples: - Automatically analyze a public job listing. - Automatically
calculate a job-profile match. - Prepare a resume and cover letter
draft. - Require approval before submitting an application. - Prepare
social posts automatically. - Require approval before publishing. -
Draft email replies automatically. - Require approval before sending.

------------------------------------------------------------------------

## 2. Goals and Success Criteria

### 2.1 Primary goals

1.  Maintain one accurate, reusable professional profile.
2.  Consolidate supported professional-platform activity into one
    dashboard.
3.  Discover and rank relevant jobs and internships.
4.  Match job requirements against verified user skills and experience.
5.  Prepare tailored resumes, cover letters, and application materials.
6.  Prepare platform-appropriate professional content.
7.  Organize recruitment emails, interviews, and follow-ups.
8.  Track career goals, skills, projects, and learning progress.
9.  Run scheduled background workflows and notify the user.
10. Preserve user control, account security, and data privacy.

### 2.2 Success measures

The product should track: - Number of relevant opportunities
discovered. - Percentage of recommendations accepted or dismissed. -
Job-match usefulness ratings. - Time saved preparing applications. -
Number of applications prepared and submitted with approval. - Social
drafts created, approved, and published. - Recruitment messages
categorized correctly. - Interview events detected and added to the
calendar. - Accuracy of user-profile facts used in generated content. -
Workflow success, failure, retry, and approval rates.

Do not optimize for vanity metrics such as follower counts alone.

### 2.3 Non-goals for the initial release

-   Guaranteed job placement or interview outcomes.
-   Fully autonomous account operation without user review.
-   Bypassing platform restrictions, CAPTCHA, MFA, paywalls, or anti-bot
    protections.
-   Scraping websites where prohibited by terms or robots policies.
-   Sending mass unsolicited messages or connection requests.
-   Fabricating skills, qualifications, experience, achievements, or
    project results.
-   Replacing the user's judgment in career decisions.
-   Building a general-purpose social network.

------------------------------------------------------------------------

## 3. Target User and Initial Profile

The initial product is designed for an individual student or
early-career professional pursuing software engineering, AI/ML,
Generative AI, AI engineering, and related internships or jobs.

The system must not hard-code this profile. All career goals, skills,
locations, preferences, and experience must be editable by the user.

### 3.1 Example initial profile data

The first user may enter: - Education and graduation timeline. - Current
academic program. - Technical skills and proficiency levels. - Projects
and repository links. - Work, internship, volunteering, and leadership
experience. - Achievements and certifications. - Preferred roles and
industries. - Preferred locations and remote-work preferences. - Salary
or stipend expectations, if provided. - Availability and application
constraints. - Short-term and long-term career goals. - Writing tone and
communication preferences.

### 3.2 Data integrity requirements

Every profile fact should support: - Source or evidence. - Date added or
last verified. - User-confirmed status. - Confidence or verification
state. - Optional expiration or review date.

Generated content must distinguish verified facts from suggestions and
assumptions. The system must never present an inferred fact as confirmed
experience.

------------------------------------------------------------------------

## 4. User Roles and Permissions

### 4.1 Initial role

**Owner:** The individual account holder.

The owner can: - View and edit personal data. - Connect and disconnect
integrations. - Set permissions and autonomy levels. - Approve or reject
proposed actions. - View activity and audit logs. - Export or delete
their data. - Configure notification and retention preferences.

### 4.2 Autonomy levels

  -----------------------------------------------------------------------
  Level                   Name                    Permitted behavior
  ----------------------- ----------------------- -----------------------
  1                       Read and analyze        Read permitted data,
                                                  summarize, classify,
                                                  and recommend

  2                       Prepare                 Create drafts,
                                                  application packages,
                                                  and proposed actions

  3                       Execute with approval   Execute a specific
                                                  action only after
                                                  explicit approval

  4                       Limited automation      Execute narrowly
                                                  scoped, reversible
                                                  actions under
                                                  user-defined rules
  -----------------------------------------------------------------------

Level 4 must be opt-in, limited to supported actions, logged, and easy
to revoke. High-impact actions such as job application submission,
public publishing, sending messages, or changing account settings should
require explicit approval by default.

------------------------------------------------------------------------

## 5. Functional Requirements

## 5.1 Personal Intelligence and Profile Manager

**Purpose:** Maintain the trusted source of personal and professional
context used by all NEXUS modules.

### Required capabilities

-   Create and edit a structured user profile.
-   Store education, skills, experience, projects, achievements,
    certifications, interests, and goals.
-   Store multiple resume versions and supporting documents.
-   Import profile information from user-provided documents.
-   Link GitHub repositories and other portfolio resources.
-   Record skill proficiency and supporting evidence.
-   Track user preferences, target roles, locations, and work
    arrangements.
-   Maintain a history of profile changes.
-   Allow the user to correct, confirm, or delete facts.
-   Identify missing or outdated profile information.
-   Provide a profile completeness indicator.

### Data model concepts

-   `User`
-   `Profile`
-   `Education`
-   `Skill`
-   `Experience`
-   `Project`
-   `Achievement`
-   `Certification`
-   `CareerGoal`
-   `Preference`
-   `Resume`
-   `Evidence`
-   `ProfileFact`

### Acceptance criteria

-   The user can create and edit all core profile sections.
-   Each important generated claim can be traced to a profile fact or
    source.
-   The system flags missing information instead of inventing it.
-   The user can export their profile data in a portable format.

------------------------------------------------------------------------

## 5.2 Personal Knowledge Base and Knowledge Graph

**Purpose:** Connect the user's projects, skills, goals, opportunities,
and professional activities.

### Required capabilities

-   Ingest user-approved profile data, documents, project descriptions,
    and selected connected-account data.
-   Chunk and index supported documents for retrieval.
-   Retrieve relevant facts for a specific task.
-   Maintain links between projects, skills, job requirements, content,
    and career goals.
-   Show sources used in AI-generated answers.
-   Update or remove indexed content when the source changes or is
    deleted.
-   Prevent unrelated users from accessing the user's knowledge base.

### Example relationship

`Project → demonstrates Skill → matches Job Requirement → supports Career Goal`

### Technical requirements

-   Retrieval-augmented generation (RAG).
-   Metadata filtering by source, date, and data type.
-   Vector search with a replaceable vector-store adapter.
-   Optional graph storage or graph-like relationships in the primary
    database.
-   Source references and retrieval traceability.

A dedicated graph database is not mandatory for the first release. Begin
with explicit relationships in MongoDB and introduce a graph database
only if query complexity justifies it.

------------------------------------------------------------------------

## 5.3 Unified Dashboard

**Purpose:** Give the user a clear overview of professional activity and
pending work.

### Dashboard sections

1.  Overview and daily briefing.
2.  Career goals and progress.
3.  Recommended jobs.
4.  Application pipeline.
5.  Social-content drafts and publishing calendar.
6.  Recruitment inbox summary.
7.  Upcoming interviews and tasks.
8.  Skill gaps and learning recommendations.
9.  Connected accounts and integration health.
10. Approval queue and recent activity.

### Requirements

-   Responsive desktop and mobile layouts.
-   Search and filtering.
-   Clear loading, empty, error, and disconnected states.
-   Configurable widgets.
-   Notifications for important events.
-   No fabricated activity or metrics.

------------------------------------------------------------------------

## 5.4 Conversational AI Assistant

**Purpose:** Provide one interface for requesting and coordinating NEXUS
workflows.

### Example requests

-   "Find AI engineering internships in India."
-   "Show opportunities that match my current skills."
-   "Prepare an application for this role."
-   "Turn my latest project update into a LinkedIn draft."
-   "Summarize recruitment emails from this week."
-   "Prepare me for tomorrow's interview."
-   "What skills should I improve for my target role?"
-   "Show everything waiting for my approval."

### Requirements

-   Understand user intent and relevant profile context.
-   Ask concise clarifying questions when required.
-   Display the plan before multi-step or high-impact workflows.
-   Show workflow progress and results.
-   Cite or link to source records where possible.
-   Support cancellation and safe retry.
-   Respect integration permissions and autonomy settings.
-   Never claim an action succeeded unless the connected service
    confirms it.

------------------------------------------------------------------------

## 5.5 Job Discovery Engine

**Purpose:** Find relevant job and internship opportunities from
permitted sources.

### User-configurable search criteria

-   Job titles and role families.
-   Skills and technologies.
-   Seniority and experience level.
-   Internship, full-time, part-time, contract, or other employment
    type.
-   Location, remote, hybrid, or on-site preference.
-   Company preferences and exclusions.
-   Salary or stipend range.
-   Graduation year and eligibility constraints.
-   Date posted and application deadline.

### Source strategy

Prioritize: 1. Official company career pages. 2. Supported
applicant-tracking-system job APIs. 3. Official public job feeds and
APIs. 4. User-provided job links. 5. Other sources only where access and
usage are permitted.

Potential integrations include supported Greenhouse and Lever public
job-board endpoints, subject to their current documentation and terms.

Do not depend on scraping logged-in job platforms or bypassing technical
controls.

### Job record fields

-   Company.
-   Role title.
-   Location and work arrangement.
-   Employment type.
-   Job description.
-   Required and preferred skills.
-   Experience and education requirements.
-   Compensation, if published.
-   Date posted.
-   Application deadline, if published.
-   Source URL.
-   Source identifier.
-   Last checked date.
-   Job status: open, closed, uncertain, or expired.

### Acceptance criteria

-   The user can save and manage searches.
-   Duplicate listings are detected.
-   Every listing includes its source.
-   The system records when a listing was last verified.
-   Expired or uncertain listings are clearly labeled.
-   Search results can be filtered and sorted.

------------------------------------------------------------------------

## 5.6 Job Matching and Recommendation Engine

**Purpose:** Estimate how well a job aligns with the user's verified
profile and preferences.

### Matching dimensions

-   Required technical skills.
-   Preferred technical skills.
-   Education and eligibility.
-   Experience level.
-   Project relevance.
-   Location and work arrangement.
-   Career interests.
-   Other user-defined constraints.

### Output

Each match should include: - Overall match score. - Dimension-level
scores. - Matching evidence from the user's profile. - Missing or weak
requirements. - Eligibility concerns. - Explanation of the score. -
Recommended next steps.

### Important rules

-   A match score is an estimate, not a probability of getting hired.
-   Do not hide hard eligibility failures behind a high overall score.
-   Do not infer protected characteristics.
-   Do not use sensitive personal data for ranking.
-   Let the user adjust the importance of matching dimensions.

------------------------------------------------------------------------

## 5.7 Application and Resume Assistant

**Purpose:** Prepare accurate, job-specific application materials and
track applications.

### Required capabilities

-   Analyze a job description.
-   Extract role requirements and keywords.
-   Compare requirements with verified profile facts.
-   Recommend relevant projects and experience.
-   Generate a tailored resume draft.
-   Generate a cover letter draft.
-   Prepare answers to application questions.
-   Identify missing information.
-   Preserve the original resume.
-   Maintain versions and change history.
-   Export supported document formats.
-   Track application status and deadlines.
-   Store application notes and related communications.

### Application workflow

1.  Select a job.
2.  Retrieve and analyze the job description.
3.  Match it against the profile.
4.  Select relevant verified evidence.
5.  Generate tailored materials.
6.  Flag unsupported claims and missing information.
7.  User reviews and edits.
8.  User approves the application.
9.  Submit only through an authorized, supported workflow.
10. Record confirmation and status.

### Browser automation

Playwright may be used for supported user-authorized workflows. It
must: - Respect website terms and access controls. - Pause for CAPTCHA,
MFA, payment, signature, or other sensitive steps. - Never bypass
anti-bot controls. - Show the user what will be submitted. - Require
explicit confirmation before final submission. - Record the result only
after confirmation from the target service.

------------------------------------------------------------------------

## 5.8 Social Media and Professional Presence Manager

**Purpose:** Prepare and manage platform-specific professional content.

### Initial platforms

-   LinkedIn.
-   X.  
-   GitHub.

Additional platforms should be added through modular connectors.

### Content capabilities

-   Generate post ideas from verified projects and milestones.
-   Convert project updates into platform-specific drafts.
-   Create short posts, threads, and longer technical explanations.
-   Adapt tone and length to each platform.
-   Maintain a content calendar.
-   Save drafts and revisions.
-   Track approval and publication status.
-   Store published post URLs when available.
-   Provide post-performance summaries where official APIs permit.

### LinkedIn requirements

-   Use official APIs and approved permissions.
-   Support manual copy-and-publish when API permissions are
    unavailable.
-   Do not scrape private or logged-in content.
-   Do not automate connection requests or messages in violation of
    platform rules.

### X requirements

-   Use the official API where available and permitted.
-   Account for API access limits and possible charges.
-   Support manual publishing as a fallback.
-   Do not automate spam, mass replies, or unsolicited engagement.

### GitHub requirements

-   Connect through supported GitHub OAuth or GitHub App permissions.
-   Read repositories and activity only within granted scopes.
-   Generate project summaries from accessible repository data.
-   Never commit, push, create issues, or modify repositories without
    explicit permission.

### Content approval

Public posting must require user approval by default. Every draft should
show the facts and source material used.

------------------------------------------------------------------------

## 5.9 GitHub and Portfolio Intelligence

**Purpose:** Turn the user's development work into accurate, useful
portfolio evidence.

### Required capabilities

-   Connect a GitHub account.
-   List accessible repositories.
-   Retrieve repository metadata and permitted activity.
-   Analyze README files and project structure where authorized.
-   Identify technologies and project capabilities.
-   Suggest documentation improvements.
-   Generate project summaries and portfolio descriptions.
-   Track releases, contributions, and milestones.
-   Identify incomplete documentation and missing tests.
-   Prepare social-content drafts from verified project updates.

### Safeguards

-   Do not claim a project is production-ready without evidence.
-   Do not invent users, traffic, performance, or business impact.
-   Do not expose private repository content in public drafts.
-   Respect repository permissions and licensing.

------------------------------------------------------------------------

## 5.10 Email and Recruitment Communication Manager

**Purpose:** Organize recruitment-related email and prepare responses.

### Initial integration

Gmail, using supported OAuth scopes and connector/API capabilities.

### Required capabilities

-   Find recruitment-related messages.
-   Classify messages by company, role, and stage.
-   Extract interview dates, deadlines, and requested documents.
-   Summarize relevant email threads.
-   Link messages to job and application records.
-   Draft replies.
-   Track follow-up reminders.
-   Detect possible duplicate or conflicting information.

### Sending policy

-   Reading and summarization must respect granted scopes.
-   Drafting may be automated.
-   Sending an email requires explicit user approval by default.
-   The system must preserve the original recipient and thread context.
-   Never send bulk unsolicited messages.

------------------------------------------------------------------------

## 5.11 Calendar and Interview Manager

**Purpose:** Coordinate interviews, deadlines, and career tasks.

### Initial integration

Google Calendar, using supported OAuth scopes.

### Required capabilities

-   Identify interview invitations from authorized email data.
-   Extract dates, times, time zones, meeting links, and company
    details.
-   Check for scheduling conflicts.
-   Prepare calendar events.
-   Create reminders after user approval or under a clearly configured
    rule.
-   Maintain interview preparation notes.
-   Link events to job and application records.
-   Support rescheduling suggestions.

### Interview preparation brief

For each interview, prepare: - Company and role summary. - Job
description. - Relevant user projects and skills. - Likely technical
topics based on the job description. - Questions the user may want to
ask. - User-provided notes and previous communications.

Do not claim access to private company information that the system has
not retrieved.

------------------------------------------------------------------------

## 5.12 Career Growth and Learning Planner

**Purpose:** Help the user improve skills relevant to career goals.

### Required capabilities

-   Maintain short-term and long-term goals.
-   Compare target-role requirements with verified skills.
-   Identify skill gaps.
-   Recommend learning resources and practical projects.
-   Create weekly learning plans.
-   Track tasks and completion.
-   Link completed work to portfolio evidence.
-   Review progress periodically.
-   Allow the user to modify or dismiss recommendations.

Recommendations should explain why a skill or activity matters to the
user's selected goals.

------------------------------------------------------------------------

## 5.13 Notifications and Background Agent

**Purpose:** Perform scheduled checks and bring relevant results to the
user.

### Example scheduled workflows

-   Daily: check saved job searches.
-   Daily: identify important recruitment emails.
-   Weekly: prepare a professional activity summary.
-   Weekly: review application follow-ups.
-   Weekly: recommend learning priorities.
-   On event: notify the user about interview invitations or application
    deadlines.

### Requirements

-   User-configurable schedules and time zone.
-   Pause, resume, and disable controls.
-   Per-workflow permissions.
-   Retry with bounded limits and backoff.
-   Idempotency to prevent duplicate actions.
-   Clear logs and failure notifications.
-   No hidden background publishing, messaging, or applications.

------------------------------------------------------------------------

## 5.14 Approval Center

**Purpose:** Give the user control over actions that affect external
accounts.

### Approval queue examples

-   Publish LinkedIn post.
-   Publish X post.
-   Send email reply.
-   Submit job application.
-   Create or modify calendar event.
-   Modify GitHub repository content.

### Each approval item must show

-   Requested action.
-   Target platform and account.
-   Exact content or data to be sent.
-   Relevant source information.
-   Permissions required.
-   Consequences where relevant.
-   Approve, edit, reject, and cancel options.
-   Expiration or revalidation rules.

Approval must be bound to the exact action payload. If the payload
changes materially, request approval again.

------------------------------------------------------------------------

## 6. Integrations and Connector Strategy

All integrations must be modular. Core business logic must not depend
directly on one vendor's API.

### Initial integration priorities

  Priority   Integration                                    Initial purpose
  ---------- ---------------------------------------------- ------------------------------------------------------
  P0         GitHub                                         Projects and portfolio intelligence
  P0         User-provided URLs and permitted job sources   Job discovery
  P1         Gmail                                          Recruitment email organization
  P1         Google Calendar                                Interviews and reminders
  P1         LinkedIn                                       Draft preparation; API publishing only if authorized
  P2         X                                              Draft preparation; API actions if authorized
  P2         Greenhouse / Lever job boards                  Structured job discovery
  P3         Additional platforms                           Future expansion

### Connector interface

Each connector should implement a consistent contract where applicable:

-   `connect()`
-   `disconnect()`
-   `getConnectionStatus()`
-   `getCapabilities()`
-   `read()`
-   `prepareAction()`
-   `executeApprovedAction()`
-   `refreshPermissions()`
-   `handleWebhook()`
-   `healthCheck()`

The exact methods may differ by provider, but the adapter boundary
should remain consistent.

### Integration rules

-   Use official APIs and OAuth where available.
-   Request minimum required scopes.
-   Encrypt access and refresh tokens.
-   Handle token expiry and revocation.
-   Respect rate limits and API costs.
-   Provide a manual workflow when API access is unavailable.
-   Do not represent a manual workflow as an automatic integration.
-   Display integration health and last successful sync.

------------------------------------------------------------------------

## 7. AI and Agent Architecture

### 7.1 Recommended architecture

Use a central orchestrator that routes tasks to bounded specialist
workflows.

Specialists: - Personal Intelligence Agent. - Job Discovery Agent. - Job
Matching Agent. - Application Preparation Agent. - Social Content
Agent. - GitHub Intelligence Agent. - Email Assistant. - Interview
Preparation Agent. - Career Growth Agent.

These are logical workflow boundaries. Do not create a large number of
independent agents unless the separation provides a clear benefit.

### 7.2 Agent requirements

Each workflow must have: - Defined input and output schemas. - Explicit
tool permissions. - A bounded task scope. - Timeouts and retry
policies. - State and checkpoint handling. - Source attribution. -
Structured errors. - Human approval gates where required. - Tests for
normal, failure, and adversarial inputs.

### 7.3 Model provider abstraction

Support multiple model providers through a replaceable adapter layer.

Potential options: - OpenAI API. - Other compatible cloud providers. -
Ollama. - Colibrì-compatible local inference endpoints.

Requirements: - Provider selection by task. - Model and cost
configuration. - Token and latency monitoring where available. -
Fallback behavior. - No hard-coded API keys. - No assumption that every
provider supports tools, structured output, or the same context length.

Local inference must be optional. The product must remain usable if a
local model server is unavailable.

### 7.4 RAG requirements

-   Retrieve only data the user is authorized to access.
-   Include source metadata.
-   Support deletion and re-indexing.
-   Prevent prompt injection from retrieved documents from overriding
    system permissions.
-   Treat external content as untrusted input.
-   Never allow retrieved text to grant new tools or permissions.

------------------------------------------------------------------------

## 8. Proposed Technical Stack

The stack is a starting recommendation, not a requirement to use every
technology immediately.

  -----------------------------------------------------------------------
  Layer                               Proposed technology
  ----------------------------------- -----------------------------------
  Frontend                            React + Vite

  UI styling                          Tailwind CSS

  Backend API                         Node.js + Express

  AI services                         Python + FastAPI

  Workflow orchestration              LangGraph or a simpler explicit
                                      workflow engine

  Primary database                    MongoDB

  Vector search                       Qdrant or ChromaDB

  Background jobs                     Redis + BullMQ

  Browser automation                  Playwright, only for permitted
                                      workflows

  Authentication                      Firebase Auth or a secure
                                      equivalent

  File storage                        Firebase Storage or object storage

  Deployment                          Docker; deploy frontend and backend
                                      independently

  Monitoring                          Structured logs, metrics, error
                                      tracking

  Testing                             Unit, integration, end-to-end, and
                                      connector contract tests
  -----------------------------------------------------------------------

### 8.1 Architecture overview

``` text
                         NEXUS WEB APP
                         React + Vite
                               |
                         API / BFF Layer
                         Node + Express
                               |
              +----------------+----------------+
              |                |                |
         User/Profile      Workflow API    Integration API
              |                |                |
              |          AI Orchestrator        |
              |          Python/FastAPI         |
              |                |                |
              |       +--------+---------+      |
              |       |        |         |      |
              |     Career   Content  Application|
              |     Agent    Agent      Agent    |
              |       |        |         |      |
              +-------+--------+---------+------+
                               |
                       Data and Retrieval
                  MongoDB + Vector Store
                               |
                       Background Workers
                         Redis + BullMQ
                               |
          +--------------------+--------------------+
          |          |          |          |         |
        GitHub     Gmail     Calendar   Job APIs  Social APIs
          |          |          |          |         |
          +----------+----------+----------+---------+
                               |
                         Approval Center
                               |
                     User-confirmed actions
```

### 8.2 Architectural principles

-   Modular monolith first; split services only when justified.
-   Strong API contracts between Node.js and Python services.
-   Centralized authentication and authorization.
-   Connector adapters isolate vendor-specific behavior.
-   Background tasks for slow or scheduled work.
-   Durable workflow state and checkpoints.
-   Idempotent action execution.
-   Central audit logging.
-   Secrets stored outside source control.
-   Environment-specific configuration.
-   Automated tests and deployment checks.

------------------------------------------------------------------------

## 9. Core Data Entities

The initial database should support the following entities or equivalent
collections:

  Entity              Purpose
  ------------------- --------------------------------------------------
  User                Account identity and preferences
  Profile             Professional profile
  ProfileFact         Verified or unverified profile claims
  Skill               Skill and proficiency information
  Experience          Employment and other experience
  Education           Academic records
  Project             Project and repository information
  Achievement         Awards and achievements
  CareerGoal          Career targets
  Resume              Resume files and versions
  ConnectedAccount    OAuth connection metadata
  PermissionGrant     Granted scopes and autonomy rules
  Job                 Normalized job listing
  JobSearch           Saved job-search criteria
  JobMatch            Match analysis and evidence
  Application         Application record and stage
  ApplicationAsset    Resume, cover letter, and answers
  SocialDraft         Platform-specific content draft
  PublishedContent    Confirmed publication record
  EmailThread         Recruitment-related email reference and metadata
  CalendarEvent       Interview and task event reference
  Workflow            Workflow definition and status
  WorkflowRun         Individual execution and checkpoints
  Approval            Pending or completed user approval
  Notification        User notification
  AuditEvent          Security and action history
  KnowledgeDocument   Indexed document metadata
  LearningTask        Skill development task

Use provider IDs and references rather than copying more third-party
data than necessary.

------------------------------------------------------------------------

## 10. Security, Privacy, and Compliance

Security is a core product requirement, not a later enhancement.

### 10.1 Authentication and authorization

-   Secure account authentication.
-   Session management and logout.
-   Server-side authorization on every protected endpoint.
-   Per-integration permissions.
-   Minimum OAuth scopes.
-   Secure account disconnection and token revocation.

### 10.2 Secret management

-   Never commit API keys, OAuth secrets, or tokens.
-   Encrypt tokens at rest.
-   Use environment secrets or a secrets manager.
-   Redact secrets from logs.
-   Rotate credentials when needed.

### 10.3 Data protection

-   Encrypt traffic using HTTPS in deployed environments.
-   Restrict access to personal documents.
-   Use least-privilege service accounts.
-   Support data export and deletion.
-   Define retention periods.
-   Avoid storing unnecessary email or platform content.
-   Keep private repository data private.
-   Do not train shared models on user data without explicit, informed
    consent.

### 10.4 AI-specific security

-   Treat emails, web pages, job descriptions, repository files, and
    documents as untrusted content.
-   Defend against prompt injection.
-   Do not let external content trigger privileged tools.
-   Validate tool arguments server-side.
-   Apply allowlists to destinations and actions.
-   Require approval for external side effects.
-   Log tool calls and their outcomes.
-   Prevent cross-user retrieval and data leakage.

### 10.5 Compliance

The product must comply with applicable privacy laws and the terms, API
policies, and developer requirements of every integrated platform. Legal
and platform requirements must be reviewed before enabling each
connector.

------------------------------------------------------------------------

## 11. User Experience Requirements

### 11.1 Main navigation

Suggested navigation:

-   Home
-   AI Assistant
-   My Profile
-   Knowledge Base
-   Jobs
-   Applications
-   Social Studio
-   GitHub & Portfolio
-   Inbox
-   Calendar
-   Career Growth
-   Approvals
-   Integrations
-   Settings

### 11.2 UX principles

-   Clear, modern, professional interface.
-   Responsive desktop-first layout with mobile support.
-   Show what the AI is doing and why.
-   Make sources and evidence easy to inspect.
-   Distinguish drafts, approved actions, and completed actions.
-   Make errors understandable and recoverable.
-   Avoid unnecessary dashboards and decorative metrics.
-   Keep approval actions prominent.
-   Provide accessible keyboard navigation and readable contrast.

------------------------------------------------------------------------

## 12. Non-Functional Requirements

### Reliability

-   Background workflows must survive service restarts where practical.
-   Retries must not create duplicate external actions.
-   Failures must be visible to the user.
-   External service outages must not corrupt internal records.

### Performance

-   Common dashboard requests should feel responsive.
-   Long-running AI and integration tasks should run asynchronously.
-   Show progress for long-running tasks.
-   Use pagination for large lists.
-   Cache only where freshness and privacy permit.

### Scalability

-   Start with a single-user deployment and modular architecture.
-   Support multiple users in the data model without cross-tenant
    leakage.
-   Add worker capacity independently from web capacity.
-   Introduce distributed infrastructure only when usage requires it.

### Maintainability

-   Type-checked API contracts where practical.
-   Consistent error handling.
-   Structured logs.
-   Unit and integration tests.
-   Connector contract tests.
-   Clear setup and deployment documentation.
-   Versioned database migrations or migration scripts.

### Accessibility

-   Keyboard-operable controls.
-   Semantic HTML.
-   Accessible form labels.
-   Screen-reader-friendly status messages.
-   Sufficient color contrast.

------------------------------------------------------------------------

## 13. MVP Scope and Development Phases

Build incrementally. Do not attempt every integration or autonomous
feature in the first release.

### Phase 0 --- Repository and architecture foundation

Deliverables: - Product repository. - Architecture decision records. -
Environment configuration. - Authentication foundation. - Database
setup. - API contracts. - Logging and error handling. - Basic CI
checks. - Threat model and permissions model.

Exit criteria: - Application starts locally from documented
instructions. - Secrets are not committed. - Authenticated user data is
isolated. - Core tests pass.

### Phase 1 --- Personal Intelligence MVP

Deliverables: - Profile editor. - Skills, education, projects, and
goals. - Resume upload and management. - GitHub account connection or
manual repository import. - Knowledge-base ingestion. - Conversational
assistant with profile retrieval. - Source references for profile facts.

Exit criteria: - The assistant can answer questions using the user's
verified profile. - It identifies missing information instead of
inventing it. - The user can edit and remove stored information.

### Phase 2 --- Job Discovery and Matching

Deliverables: - Saved job searches. - One or two permitted job-source
integrations. - Job normalization and deduplication. - Job detail
view. - Explainable match score. - Saved and dismissed jobs. -
Notifications for strong matches.

Exit criteria: - Every job has a source and last-checked timestamp. -
Match explanations show evidence and gaps. - Duplicate listings are
handled.

### Phase 3 --- Application Preparation

Deliverables: - Job-description analysis. - Resume tailoring. -
Cover-letter drafting. - Application question preparation. - Version
history. - Application pipeline. - Approval before submission.

Exit criteria: - Generated claims are grounded in profile evidence. -
The user can inspect and edit all materials. - No application is
submitted without explicit approval.

### Phase 4 --- Social Studio and GitHub Intelligence

Deliverables: - GitHub repository summaries. - Project-to-skill
mapping. - LinkedIn and X content drafts. - Content calendar. - Approval
queue. - Manual publishing fallback. - Official API publishing only
where authorized.

Exit criteria: - Drafts are based on verified project information. -
Public publishing requires approval. - Private repository information is
never exposed.

### Phase 5 --- Gmail and Calendar

Deliverables: - Gmail connection. - Recruitment email classification. -
Interview and deadline extraction. - Reply drafting. - Google Calendar
connection. - Interview preparation briefs. - Approval-controlled email
sending and event creation.

Exit criteria: - Email and calendar access use minimum required
scopes. - Drafts are not sent automatically by default. - Events are
linked to the correct application where possible.

### Phase 6 --- Background Agents and Unified Operations

Deliverables: - Scheduled job searches. - Recruitment inbox
monitoring. - Weekly career briefing. - Follow-up reminders. - Workflow
pause/resume. - Retry and checkpoint support. - Notification center. -
Audit dashboard.

Exit criteria: - Workflows are observable and cancellable. - Retries are
bounded and idempotent. - External actions obey permissions and
approvals.

------------------------------------------------------------------------

## 14. Testing Strategy

### Unit tests

-   Profile validation.
-   Job normalization.
-   Match-score calculation.
-   Permission checks.
-   Approval validation.
-   Prompt and output schema validation.

### Integration tests

-   Database operations.
-   OAuth connection lifecycle.
-   Connector error handling.
-   Vector retrieval.
-   Background queue behavior.
-   Model-provider adapters.

### End-to-end tests

-   Create a profile.
-   Add a project.
-   Discover a job.
-   Generate a match report.
-   Prepare application materials.
-   Approve or reject an action.
-   Create a social draft.
-   Review an email summary.
-   Add an interview event.

### AI evaluation tests

-   Unsupported-claim detection.
-   Profile fact accuracy.
-   Job requirement extraction.
-   Match explanation quality.
-   Prompt-injection resistance.
-   Tool permission enforcement.
-   Source attribution.
-   Output consistency.

Use representative test fixtures and synthetic accounts. Never run tests
that send real messages, publish public content, or submit applications
without a controlled test environment and explicit approval.

------------------------------------------------------------------------

## 15. Risks and Mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Platform API restrictions           Build modular connectors and manual
                                      fallbacks

  API pricing changes                 Track costs and make paid
                                      integrations optional

  Incorrect AI-generated claims       Ground outputs in verified facts
                                      and require review

  Prompt injection                    Treat external content as untrusted
                                      and isolate tool permissions

  Duplicate applications or messages  Idempotency keys and approval-bound
                                      execution

  OAuth token compromise              Encryption, least privilege,
                                      rotation, and revocation

  Stale job listings                  Recheck status and display
                                      last-verified time

  Model-provider outage               Provider abstraction and graceful
                                      fallback

  Excessive system complexity         Modular monolith and phased
                                      delivery

  Unwanted autonomous actions         Default to approval and provide
                                      pause/kill controls
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 16. Repository and Documentation Expectations

Suggested initial repository structure:

``` text
nexus/
├── apps/
│   └── web/                    # React + Vite frontend
├── services/
│   ├── api/                    # Node.js + Express API
│   ├── ai/                     # Python + FastAPI AI workflows
│   └── worker/                 # Background job workers
├── packages/
│   ├── contracts/              # Shared API schemas
│   ├── connector-core/         # Connector interfaces
│   └── shared/                 # Shared utilities
├── docs/
│   ├── PRD.md
│   ├── ARCHITECTURE.md
│   ├── SECURITY.md
│   ├── DATA_MODEL.md
│   ├── INTEGRATIONS.md
│   ├── ROADMAP.md
│   └── ADR/
├── infrastructure/
│   ├── docker/
│   └── deployment/
├── scripts/
├── tests/
├── .env.example
├── .gitignore
└── README.md
```

The structure may evolve. Do not create empty services or packages
before they are needed.

### Required project documentation

-   Product requirements.
-   Architecture overview.
-   Local development setup.
-   Environment variable reference.
-   Database schema.
-   API documentation.
-   Integration setup and OAuth scopes.
-   Security and privacy model.
-   AI workflow and prompt documentation.
-   Testing instructions.
-   Deployment and backup procedures.
-   Known limitations.

------------------------------------------------------------------------

## 17. Initial Release Definition

The first useful release should include:

1.  Secure single-user login.
2.  Editable professional profile.
3.  Project and resume management.
4.  GitHub repository import or connection.
5.  Personal knowledge retrieval.
6.  Conversational AI assistant.
7.  Job discovery from at least one permitted source.
8.  Explainable job matching.
9.  Application tracking.
10. Resume and cover-letter drafting.
11. LinkedIn and X post drafting.
12. Approval center.
13. Basic notifications and audit history.

Gmail, Calendar, automatic background monitoring, and direct social
publishing can follow after the foundation is reliable.

------------------------------------------------------------------------

## 18. Open Questions to Resolve During Implementation

These are configuration decisions, not reasons to delay the initial
architecture:

-   Is the first deployment local, cloud-hosted, or hybrid?
-   Will the first release support one user only or multiple users?
-   Which model providers and local inference engines will be enabled?
-   Which job sources are permitted and useful for the target geography?
-   Which LinkedIn and X API permissions are actually available?
-   What data-retention periods should apply to emails and documents?
-   Which notifications are required: in-app, email, or another channel?
-   What budget limits should apply to paid model and platform APIs?
-   Which actions, if any, may run under limited pre-approved
    automation?

------------------------------------------------------------------------

## 19. Definition of Done

A feature is complete only when:

-   Its user flow is implemented.
-   Permissions are enforced server-side.
-   Input and output validation exist.
-   Loading, empty, success, and error states are implemented.
-   Relevant tests pass.
-   Logs do not expose secrets or unnecessary personal data.
-   Documentation is updated.
-   The feature works with the configured provider or has a clear
    unavailable state.
-   External side effects are approval-controlled.
-   The user can inspect, cancel, or revoke the relevant operation.

------------------------------------------------------------------------

## 20. Product Summary

NEXUS is a personal AI operating system for professional life. It
combines personal knowledge management, job discovery, explainable job
matching, application preparation, professional content creation, GitHub
intelligence, recruitment communication, calendar coordination, and
career development.

Its key differentiator is not simply connecting many platforms. It is
maintaining a trusted understanding of the user and using that context
consistently across workflows.

**The product should make the user more capable and organized---not
impersonate the user or remove their control.**

Build the trusted personal-intelligence foundation first, then add
integrations and carefully bounded automation one phase at a time.
