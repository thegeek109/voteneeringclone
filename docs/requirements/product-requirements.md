> **Superseded (10 Nov 2026).** This describes the earlier "independent monitoring platform" concept. The product is now the **PDP Plateau Situation Room**; see [`situation-room-v1.md`](situation-room-v1.md), which wins wherever the two disagree. Kept for reference only.

# Ballot Insight
## Product Requirements Specification (PRS)

**Version:** 1.0  
**Status:** Initial Development Specification  
**Platform:** Independent Nigerian Election Monitoring and Results Verification  
**Initial Coverage:** One selected Nigerian state  
**Initial Capacity:** Up to 10,000 registered field agents  
**Project Type:** Web-based platform with a shared backend and future native mobile applications

---

# 1. Product Overview

## 1.1 Purpose

Ballot Insight is an independent election monitoring and results verification platform designed to collect, organise, analyse and present election-related information from polling units across Nigeria.

The platform will enable authorised field agents to submit polling-unit observations, result sheets and incident reports. Election operations personnel will monitor submissions, assess evidence, investigate discrepancies and verify reports through a controlled review process.

The public portal will present appropriately classified election information, monitoring coverage and verified findings.

Ballot Insight is an independent monitoring platform. It must clearly distinguish independently collected observations from information obtained from INEC and officially declared election results.

## 1.2 Vision

To provide a reliable, transparent and evidence-based picture of election activities at polling-unit level.

## 1.3 Core Objectives

1. Improve visibility into polling-unit election activities.
2. Enable secure and reliable collection of field reports.
3. Preserve original evidence and submission history.
4. Detect inconsistencies, duplicate submissions and suspicious reporting patterns.
5. Establish a structured human-led verification process.
6. Provide operational visibility through a central Situation Room.
7. Present verified monitoring information through a public portal.
8. Support expansion from one state to nationwide coverage.

## 1.4 Guiding Principles

- Evidence before publication.
- Human accountability in verification.
- Preservation of original submissions.
- Clear identification of information sources.
- Security and privacy by design.
- Geographic accountability.
- Transparent correction and audit history.
- No misrepresentation of unofficial observations as official results.

---

# 2. Product Scope

Ballot Insight will operate through one central backend and database, supporting three primary web interfaces.

## 2.1 Public Portal

The public-facing website will provide:

- Election overview.
- Election monitoring coverage.
- Polling-unit search.
- Geographic exploration.
- Published results and monitoring observations.
- Candidate and political-party information.
- Verified incident summaries where publication is authorised.
- Election activity timeline.
- Methodology and verification standards.
- Source and provenance labels.

The public portal must not expose confidential agent information, restricted evidence or internal operational records.

## 2.2 Field Agent Portal

The agent portal will allow authorised field agents to:

- Sign in securely.
- View assigned polling units.
- View election-day instructions and checklists.
- Submit polling-unit observations.
- Enter result figures.
- Capture or upload result-sheet photographs.
- Submit incident reports.
- Review submission history.
- Track submission and verification status.
- Receive instructions and operational messages.

The initial MVP will provide a responsive web-based agent experience.

Native Android and iOS applications will be introduced as a later phase and will use the same backend, authentication system, assignments and submission workflows.

## 2.3 Situation Room and Administration Portal

The internal operations portal will provide:

- Election monitoring dashboard.
- Polling-unit coverage monitoring.
- Agent and supervisor management.
- Result submission monitoring.
- Verification and reconciliation queues.
- Discrepancy management.
- Incident and alert management.
- Results and collation analytics.
- Reporting and exports.
- Audit trail.
- Election configuration.

The Command Centre will be a dedicated operational view within this portal, not a separate application.

---

# 3. Geographic Coverage and Election Configuration

## 3.1 Geographic Structure

The system must support the following hierarchy:

Nigeria
- State
  - Local Government Area (LGA)
    - Ward / Registration Area
      - Polling Unit

The initial deployment will cover one selected state but the database and application architecture must support all 36 states and the Federal Capital Territory.

## 3.2 Polling-Unit Master Data

Each polling unit must have:

- Unique internal identifier.
- Official polling-unit code.
- Polling-unit name.
- State.
- LGA.
- Ward / Registration Area.
- Address or location description, where available.
- Geographic coordinates, where available.
- Active or inactive status.

Polling-unit codes must be stored as strings, not integers, to preserve leading zeroes.

Polling-unit information must be imported from an authoritative source and validated before activation.

The system must detect duplicate codes, missing relationships and invalid geographic assignments.

## 3.3 Election Configuration

Administrators must be able to configure:

- Election name.
- Election type.
- Election date.
- Election status.
- Participating political parties.
- Candidates.
- Ballot positions.
- Geographic coverage.
- Expected polling units.
- Reporting stages.
- Submission deadlines.
- Verification rules.
- Result calculation rules.

The architecture must accommodate presidential, gubernatorial, senatorial, House of Representatives, state assembly and other relevant election types.

---

# 4. User Roles and Access Control

The platform must implement role-based access control (RBAC), with geographic and functional restrictions.

## 4.1 Defined Roles

### Public User
- View published information.
- Search polling units.
- View public election reports.
- Access published statistics.

### Polling Unit Agent
- View assigned polling units.
- Submit observations and results.
- Upload supporting evidence.
- Report incidents.
- View personal submission history.

### Ward Coordinator
- Monitor assigned ward agents.
- View submissions within assigned wards.
- Escalate incidents.
- Monitor reporting coverage.

### LGA Coordinator
- Monitor assigned LGA.
- Supervise ward coordinators.
- Review operational activity.
- Escalate unresolved issues.

### State Coordinator
- Monitor state-wide operations.
- Review coverage and performance.
- Coordinate LGA operations.
- Escalate critical issues.

### Verification Officer
- Review assigned submissions.
- Inspect evidence.
- Record verification findings.
- Request corrections.
- Verify or reject submissions within assigned authority.

### Chief Verification Officer
- Supervise verification operations.
- Review escalated discrepancies.
- Approve sensitive verification decisions.
- Monitor verification quality.

### Election Administrator
- Configure elections.
- Manage candidates and political parties.
- Manage polling-unit coverage.
- Manage assignments and reporting deadlines.
- Access operational reports.

### Super Administrator
- Manage platform-wide configuration.
- Manage privileged accounts and roles.
- Control system-wide settings.
- Access authorised audit and security functions.

## 4.2 Access Control Requirements

- Agents must only access their authorised assignments.
- Coordinators must only access their geographic scope.
- Verification officers must only access authorised review queues.
- Privileged accounts must use multi-factor authentication.
- Administrative actions must be logged.
- Access must be revocable.
- Role changes must be recorded.
- Sensitive evidence must not be publicly accessible.
- Users must not be able to approve their own submissions where segregation of duties applies.

---

# 5. Field Agent Management

The system must provide tools for managing field agents and supervisors.

## 5.1 Agent Registration and Management

Administrators must be able to:

- Create individual agent accounts.
- Import agents in bulk.
- Assign agents to polling units.
- Assign supervisors.
- Activate or deactivate accounts.
- Reset or initiate account recovery.
- Reassign polling units.
- Review agent activity.
- View assignment history.

## 5.2 Assignment Management

Each assignment must include:

- Agent.
- Election.
- Assigned polling unit.
- Geographic location.
- Supervisor.
- Assignment date.
- Assignment status.
- Reporting deadlines.

The system must prevent conflicting active assignments unless explicitly authorised.

Changes to assignments must be recorded in the audit trail.

## 5.3 Agent Activity Monitoring

The operations dashboard should show:

- Active agents.
- Inactive agents.
- Agents yet to submit.
- Agents with overdue reports.
- Agents with failed uploads.
- Agents with unresolved issues.
- Last recorded activity.

Activity indicators must not be presented as proof that an agent is physically present at a polling unit.

---

# 6. Election-Day Agent Workflow

## 6.1 Agent Dashboard

After authentication, agents should see:

- Assigned polling unit.
- Election details.
- Reporting checklist.
- Submission status.
- Pending uploads.
- Previous submissions.
- Operational instructions.
- Supervisor contact information.

## 6.2 Election-Day Checklist

The checklist must be configurable for each election.

Suggested stages:

1. Agent arrival.
2. Availability of election materials.
3. Commencement of accreditation.
4. Commencement of voting.
5. Completion of voting.
6. Counting of votes.
7. Availability of result sheet.
8. Submission of result information.
9. Evidence upload.

Each stage should capture the relevant timestamp and supporting observations.

## 6.3 Result Submission

An agent must be able to:

1. Select the relevant election and assigned polling unit.
2. Enter registered voter figures, where applicable.
3. Enter accredited voter figures.
4. Enter votes cast.
5. Enter valid votes.
6. Enter rejected or invalid votes.
7. Enter candidate and political-party vote totals.
8. Upload the result-sheet photograph.
9. Review the information.
10. Submit the report.

The system must preserve the original evidence.

## 6.4 Result Validation

The system should perform automated arithmetic and consistency checks.

Examples:

- Valid votes must equal the sum of candidate votes.
- Votes cast should equal valid votes plus rejected votes.
- Votes cast must not exceed accredited voters without an explicit exception.
- Accredited voters must not exceed registered voters without an explicit exception.
- Candidate entries must be checked for missing values.
- Duplicate submissions must be detected.
- Polling-unit and election assignments must be validated.

An inconsistency must create a warning or review case.

Automated validation must not silently alter submitted figures or automatically certify a result.

Where an exception exists, the submission must be retained and routed for review.

## 6.5 Incident Reporting

Agents must be able to report incidents including:

- Delayed election materials.
- Relocation of polling units.
- Voting interruption.
- Violence or intimidation.
- Restrictions on observers.
- Equipment failure.
- Result-sheet discrepancies.
- Other election-related incidents.

Incident records should contain:

- Incident category.
- Location.
- Date and time.
- Description.
- Severity.
- Reporting agent.
- Supporting evidence.
- Assigned officer.
- Current status.
- Resolution notes.

---

# 7. Evidence Management

## 7.1 Evidence Capture and Upload

The platform must support:

- Image uploads.
- Camera capture through supported devices.
- Multiple evidence files per submission.
- Secure evidence storage.
- Upload progress.
- Interrupted upload recovery.
- Retry mechanisms.
- File validation.

Original evidence must be preserved.

## 7.2 Evidence Integrity

The system should generate cryptographic hashes for uploaded evidence to help establish whether a stored file has changed after ingestion.

A file hash does not prove that a photograph is authentic or that it was captured at the claimed location or time.

The platform must distinguish file integrity from evidence authenticity.

## 7.3 Evidence Access

- Evidence must be stored outside publicly accessible application directories.
- Access must be controlled by authenticated permissions.
- Evidence viewing and downloading must be logged.
- Public users must not access restricted original evidence.
- Evidence retention policies must be configurable.

## 7.4 OCR and Image Processing

OCR may be introduced to extract figures from uploaded result sheets.

The OCR process must:

- Preserve the original image.
- Store extracted values separately.
- Record extraction confidence where supported.
- Identify uncertain or unreadable values.
- Allow agents or authorised reviewers to confirm extracted figures.
- Compare extracted values with manually entered figures.

OCR output must never automatically replace the agent's original submission or independently publish a result.

---

# 8. Submission and Verification Workflow

## 8.1 Submission Lifecycle

The system must distinguish the following statuses:

- Draft: Submission created but not submitted.
- Saved Locally: Stored on the device and not yet acknowledged by the server.
- Uploading: Evidence or submission is being transferred.
- Submitted: User has initiated submission.
- Received: Server has acknowledged receipt.
- Processing: Automated checks are running.
- Pending Review: Awaiting human review.
- Discrepancy Flagged: An inconsistency requires investigation.
- Correction Requested: Reviewer has requested additional information or correction.
- Verified: An authorised officer has completed verification.
- Rejected: Submission has been rejected with a recorded reason.
- Disputed: Submission or verification is under formal dispute.
- Reconciled: Submission has been included in an approved reconciliation process.

Client-side transfer statuses such as Saved Locally and Uploading must be distinguished from server-confirmed statuses.

## 8.2 Verification Process

The standard workflow should be:

1. Agent submits a report.
2. Server receives and records the submission.
3. Automated validation checks are performed.
4. Potential discrepancies are identified.
5. Submission enters the appropriate review queue.
6. Authorised verification officer reviews the figures and evidence.
7. Officer verifies, rejects or requests correction.
8. Any correction creates a new version.
9. Previous versions remain accessible to authorised reviewers.
10. Verified information becomes eligible for approved reporting and reconciliation.

## 8.3 Verification Records

Each verification action must capture:

- Submission identifier.
- Reviewer.
- Review date and time.
- Decision.
- Verification notes.
- Discrepancies identified.
- Evidence reviewed.
- Previous status.
- New status.

A reviewer must not be able to erase the original submission.

---

# 9. Discrepancy Detection and Reconciliation

The platform must provide a discrepancy detection engine.

## 9.1 Automated Checks

The engine should identify:

- Candidate vote totals that do not match valid votes.
- Votes cast exceeding accredited voters.
- Accredited voters exceeding registered voters.
- Missing candidate entries.
- Duplicate polling-unit submissions.
- Conflicting reports from the same polling unit.
- Differences between manual entries and OCR extraction.
- Differences between available independent reports and authorised external records.
- Missing polling-unit reports.
- Unusual reporting patterns.

## 9.2 Review Cases

Every identified discrepancy must create or update a review case.

A case should contain:

- Case identifier.
- Related election.
- Polling unit.
- Related submissions.
- Discrepancy category.
- Severity.
- Description.
- Assigned reviewer.
- Status.
- Resolution notes.
- Supporting evidence.
- Audit history.

The system must preserve all conflicting submissions rather than silently choosing one.

## 9.3 Reconciliation

The platform should support comparisons between:

- Agent-submitted figures.
- Independently collected observations.
- OCR-extracted values.
- Available authorised INEC information.
- Other authorised collation records.

The platform must identify the source of every figure.

Officially declared results must be recorded separately from independent monitoring observations.

---

# 10. Situation Room Dashboard

The Situation Room is the central operational monitoring interface.

## 10.1 Election Overview

The dashboard should display:

- Configured polling units.
- Expected polling-unit reports.
- Agents assigned.
- Active agents.
- Inactive agents.
- Reports received.
- Reports pending review.
- Verified reports.
- Discrepancy-flagged reports.
- Open incidents.
- Critical alerts.
- Latest submission activity.
- System and synchronisation status.

## 10.2 Coverage Calculation

Polling-unit reporting coverage must be calculated as:

Coverage (%) = (Polling Units with Reports Received / Expected Polling Units) × 100

Coverage must not be calculated using raw report counts where multiple reports may exist for the same polling unit.

The dashboard must distinguish:

- No report received.
- Report received.
- Report under review.
- Report verified.
- Report disputed.
- Report reconciled.

## 10.3 Geographic Monitoring

The dashboard must support drill-down navigation:

State → LGA → Ward → Polling Unit

Selecting a polling unit should provide access to:

- Polling-unit information.
- Assigned agent.
- Submission history.
- Evidence records.
- Verification status.
- Incidents.
- Discrepancies.

## 10.4 Operational Status Indicators

Suggested visual classifications:

- Grey: No report.
- Blue: Submitted or received.
- Green: Verified.
- Orange: Discrepancy flagged.
- Red: Critical incident.
- Purple: Under review.

Status must always include text labels and must not rely on colour alone.

## 10.5 Results and Collation Analytics

The dashboard should support analysis of:

- Registered voters.
- Accredited voters.
- Votes cast.
- Valid votes.
- Rejected votes.
- Candidate totals.
- Turnout.
- Reporting coverage.
- Candidate margins.
- Geographic comparisons.

All figures must retain their source and verification status.

The dashboard must clearly distinguish agent-reported, received, verified, reconciled and officially declared information.

## 10.6 Command Centre

A dedicated Command Centre view should provide:

- Overall election coverage.
- State and LGA performance.
- Critical incidents.
- Verification backlog.
- Agent activity.
- Delayed reporting.
- Connectivity and upload issues.
- Live operational timeline.

---

# 11. Incidents, Alerts and Escalation

## 11.1 Alert Categories

The platform should generate alerts for:

- Overdue reports.
- Inactive agents.
- Duplicate submissions.
- Result discrepancies.
- Critical incidents.
- Failed uploads.
- Unresolved verification cases.
- Unusual operational activity.

## 11.2 Incident Management

Incident records must support:

- Assignment.
- Severity classification.
- Escalation.
- Investigation.
- Resolution.
- Closure notes.
- Evidence attachment.
- Full history.

## 11.3 Escalation Structure

The default escalation structure should be:

Polling Unit Agent
→ Ward Supervisor
→ LGA Coordinator
→ State Coordinator
→ Situation Room

Escalation rules and notification channels must be configurable.

## 11.4 Communication

The platform should eventually support:

- Operational broadcasts.
- Direct supervisor communication.
- Agent assistance requests.
- Emergency notifications.
- Delivery status.
- Acknowledgement tracking.

---

# 12. Public Results and Information Portal

## 12.1 Public Information

The public portal may publish:

- Election coverage.
- Polling-unit monitoring reports.
- Verified observations.
- Approved candidate totals.
- Geographic summaries.
- Incident summaries.
- Methodology and verification explanations.

## 12.2 Data Provenance

Every published figure must identify its source and status.

Required classifications include:

- Independently reported.
- Received from an agent.
- OCR extracted.
- Human verified.
- Reconciled.
- Sourced from INEC.
- Officially declared.

The platform must not describe independent agent reports as official INEC results.

## 12.3 Publication Controls

Only authorised roles may approve information for public release.

Sensitive incident details, personal information and restricted evidence must remain private unless publication is explicitly authorised.

---

# 13. Audit Trail and Accountability

The system must maintain a comprehensive audit trail.

Audit events should include:

- User authentication events.
- Account and role changes.
- Agent assignments.
- Submission creation.
- Submission changes and corrections.
- Evidence uploads and downloads.
- Verification decisions.
- Incident updates.
- Election configuration changes.
- Publication approvals.
- Data exports.
- Administrative actions.

Each audit record should include:

- Actor.
- Action.
- Affected record.
- Timestamp.
- Relevant previous and new values.
- Additional context where appropriate.

Audit records must be protected against ordinary user modification and deletion.

Corrections must create new versions rather than overwrite historical records.

---

# 14. Reporting and Analytics

The platform should provide reports covering:

- Polling-unit coverage.
- Agent performance.
- Submission status.
- Verification activity.
- Discrepancies.
- Incidents.
- Election results.
- Audit activity.
- Operational timelines.

Export formats should include:

- CSV.
- Excel.
- PDF.

Exports must be permission-controlled and logged.

---

# 15. Security Requirements

Security must be incorporated throughout the application lifecycle.

Minimum requirements:

1. HTTPS/TLS for all application communication.
2. Secure authentication and password handling.
3. Multi-factor authentication for privileged roles.
4. Role-based and geographic access control.
5. Session expiry and revocation.
6. Rate limiting and abuse protection.
7. Server-side input validation.
8. Secure evidence storage.
9. Encryption at rest where supported by the hosting platform.
10. Protected audit records.
11. Secure account recovery.
12. Regular dependency and vulnerability checks.
13. Backup and recovery procedures.
14. Tested restoration procedures.
15. Security monitoring and alerting.
16. Protection against common web application vulnerabilities.
17. Logged access to sensitive information.
18. Separation of administrative and verification responsibilities.

The platform must not collect voters' individual voting choices.

The platform must not expose information that could enable intimidation, coercion or unauthorised targeting of voters.

---

# 16. Technical Architecture

## 16.1 Architectural Approach

Ballot Insight will initially use a modular monolithic architecture.

The web application, API and supporting services will be logically separated but operate as one coordinated platform.

Microservices will not be introduced during the initial MVP unless a demonstrated technical requirement justifies the additional complexity.

## 16.2 Technology Stack

| Component | Technology |
|---|---|
| Web frontend | Next.js |
| Frontend language | TypeScript |
| Styling | Tailwind CSS |
| Backend API | Python / FastAPI |
| Database | PostgreSQL |
| Geographic database support | PostGIS |
| Mobile applications | Flutter |
| API documentation | OpenAPI |
| Evidence storage | Cloudflare R2 or equivalent object storage |
| OCR | PaddleOCR and OpenCV, later phase |
| Source control | GitHub |
| CI/CD | GitHub Actions |
| Backend testing | Pytest |
| Web testing | Playwright |
| Mobile testing | Flutter testing framework |

## 16.3 Repository Structure

The planned monorepo structure is:

    ballot-insight/
      apps/
        web/
        api/
        mobile/
      packages/
        contracts/
      docs/
        architecture/
        requirements/
        database/
        security/
        api/
        testing/
        decisions/
      infrastructure/
      scripts/

## 16.4 Core Data Entities

The initial data model should account for:

- Users.
- Roles.
- Permissions.
- States.
- LGAs.
- Wards.
- Polling units.
- Elections.
- Political parties.
- Candidates.
- Agent assignments.
- Submissions.
- Result images.
- Extracted results.
- Result entries.
- Verification records.
- Discrepancy cases.
- Incidents.
- Audit logs.
- External integrations.

The database design must preserve historical relationships and support multiple elections over time.

---

# 17. External Integrations

## 17.1 INEC / iReV

The platform may integrate with publicly accessible or formally authorised INEC information sources.

Integration must only use technically supported and authorised access methods.

The project must not assume that an unrestricted iReV API exists.

No access-control bypass, unauthorised scraping or circumvention of technical restrictions is permitted.

Where direct integration is unavailable, the platform must support authorised manual or file-based ingestion, with source and timestamp recorded.

## 17.2 Notifications

Future integrations may include:

- Email.
- SMS.
- Push notifications.
- Messaging platforms.

Notification providers must be selected based on reliability, cost, security and operational suitability.

---

# 18. Non-Functional Requirements

## 18.1 Scalability

The initial system must be designed for:

- Up to 10,000 registered field agents.
- One selected state.
- Expansion to nationwide coverage.
- Multiple election types.
- Multiple elections over time.

Load testing must establish actual peak concurrent usage and submission throughput.

Registered agent volume must not be treated as equivalent to simultaneous active users.

## 18.2 Performance

Initial performance targets:

- Common API requests: p95 response time below 500 milliseconds under agreed test conditions.
- Efficient polling-unit search.
- Responsive dashboards.
- Background processing for large uploads and intensive operations.
- Pagination for large datasets.

These are engineering targets, not guaranteed service levels until tested under representative workloads.

## 18.3 Availability and Resilience

The platform should target 99.9% availability during agreed operational periods, subject to hosting, infrastructure and funding.

The design must account for:

- Interrupted uploads.
- Network instability.
- Database unavailability.
- Object-storage failures.
- Retry mechanisms.
- Duplicate request protection.
- Backup and restoration.
- Operational recovery.

## 18.4 Usability

- Responsive web interfaces.
- Mobile-first agent workflows.
- Clear submission statuses.
- Accessible status indicators.
- Simple evidence upload.
- Minimal unnecessary steps.
- Consistent design across the platform.

## 18.5 Data Integrity

- Preserve original submissions.
- Maintain version history.
- Prevent duplicate processing.
- Record important state transitions.
- Maintain auditability.
- Distinguish source data from derived calculations.

---

# 19. Implementation Phases

## Phase 1: Core MVP

Priority: Deliver a functional end-to-end web platform.

Features:

- Public homepage and portal foundation.
- Authentication.
- User roles and basic permissions.
- Election configuration.
- Geographic master data.
- Agent registration and assignment.
- Agent web dashboard.
- Result submission.
- Evidence upload.
- Basic arithmetic validation.
- Situation Room overview.
- Basic incident reporting.
- Submission history.
- Basic verification queue.
- Audit trail foundation.

## Phase 2: Operational Monitoring

Features:

- Interactive polling-unit coverage map.
- Advanced agent monitoring.
- Ward and LGA supervision.
- Full discrepancy management.
- Improved verification workflow.
- Correction and version management.
- Offline-capable mobile application.
- Notifications and escalation.
- Advanced incident management.
- Improved reporting and exports.

## Phase 3: Advanced Intelligence

Features:

- OCR and image processing.
- Advanced reconciliation engine.
- Authorised external data integrations.
- Advanced analytics.
- Command Centre enhancements.
- Audit exports.
- Enhanced anomaly detection.
- Advanced operational intelligence.

## Phase 4: Production Readiness and Expansion

Features:

- Independent security assessment.
- Penetration testing.
- Load and stress testing.
- Disaster recovery exercises.
- Production monitoring.
- Operational runbooks.
- Infrastructure scaling.
- Nationwide geographic expansion.
- Formal operational readiness assessment.

Native Android and iOS applications will share the central backend and can be developed alongside or after Phase 2, depending on project priorities.

---

# 20. MVP Acceptance Criteria

The initial MVP will be considered functionally complete when the following can be demonstrated:

1. An administrator can configure an election.
2. Authorised geographic master data can be imported.
3. An administrator can create agents and assign polling units.
4. An agent can authenticate and view assigned polling units.
5. An agent can submit polling-unit observations.
6. An agent can enter candidate and voter figures.
7. An agent can upload supporting evidence.
8. The server acknowledges successful submissions.
9. The system performs basic arithmetic validation.
10. The system identifies duplicate and inconsistent submissions.
11. A verification officer can review a submission.
12. A reviewer can verify, reject or request correction.
13. Corrections preserve the previous submission version.
14. The Situation Room displays reporting coverage and submission statuses.
15. Administrators can view agents, incidents and outstanding reviews.
16. Important actions are recorded in the audit trail.
17. The public portal displays only information approved for publication.
18. The public portal distinguishes independent observations from official declarations.
19. The application builds and passes its automated tests.
20. The system can demonstrate a complete workflow from agent submission to authorised verification.

---

# 21. Important Product Decisions

The following decisions are mandatory design constraints:

1. Ballot Insight is an independent election monitoring platform.
2. One central backend and database will serve all application interfaces.
3. The initial deployment covers one selected state.
4. The initial design accommodates up to 10,000 registered agents.
5. Polling-unit codes are stored as strings.
6. Original evidence must be preserved.
7. OCR must not independently verify or publish results.
8. Automated discrepancy detection must not silently modify submitted figures.
9. Corrections must preserve previous versions.
10. Officially declared results must be distinguished from independent observations.
11. The Situation Room is part of the administration portal.
12. Native mobile applications will share the same backend and identity system.
13. The initial architecture will be a modular monolith.
14. Production deployment requires security, load and recovery testing.
15. No unauthorised access method will be used to obtain INEC or iReV information.

---



## 17.3 SMS-Based Emergency Submission

Ballot Insight must support SMS as an alternative reporting channel for field agents experiencing internet connectivity problems.

The SMS submission service will allow authorised agents to transmit structured polling-unit observations and election result figures through registered mobile phone numbers.

### Requirements

- Support inbound SMS through a two-way SMS gateway.
- Restrict submissions to registered and authorised agent phone numbers.
- Associate every SMS submission with the correct election, agent and polling unit.
- Define a standard SMS message format for result figures and incident reports.
- Parse and validate incoming messages automatically.
- Detect malformed messages, duplicate submissions and invalid polling-unit references.
- Apply the same arithmetic and consistency checks used for web and mobile submissions.
- Generate a unique submission reference for each accepted message.
- Send SMS acknowledgements indicating whether a message was received, rejected or requires correction.
- Record the sender, receipt timestamp, message content and processing outcome.
- Display SMS submissions separately in the Situation Room.
- Route SMS submissions into the standard verification workflow.
- Link subsequently uploaded photographs or supporting evidence to the original SMS submission.

### Security and Integrity

SMS must not be treated as inherently secure or sufficient proof of an agent's identity. Additional authentication and validation controls must be implemented.

SMS submissions must never be automatically classified as verified or officially declared results.

Original inbound messages and processing records must be retained according to the platform's audit and retention policies.

### Operational Limitations

SMS can transmit structured text information but cannot replace image-based evidence submission.

Where mobile data is unavailable, agents may submit figures through SMS and upload supporting photographs when connectivity is restored.

Where cellular SMS coverage is also unavailable, agents must retain their reports for later submission or follow an approved alternative reporting procedure.

### Integration

The SMS gateway must connect to the central Ballot Insight backend. SMS submissions must use the same election records, agent identities, polling-unit assignments, verification records and audit history as submissions received through the web and mobile applications.

**Document owner:** Ballot Insight Project  
**Document version:** 1.0  
**Review status:** Initial development baseline