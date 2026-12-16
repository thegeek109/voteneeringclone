> **Partly superseded (10 Nov 2026).** Still a useful reference for submissions, versions, evidence, OCR extraction, incidents and audit tables. Where it conflicts with [`../requirements/situation-room-v1.md`](../requirements/situation-room-v1.md) (roles, SMS, public portal, INEC integration, independence wording), the v1 spec wins.

# Ballot Insight
## Database Architecture and Design Specification

**Version:** 1.0  
**Database:** PostgreSQL  
**Geospatial Extension:** PostGIS  
**Architecture:** Relational database supporting a modular monolith  
**Initial Deployment:** One Nigerian state  
**Designed Capacity:** Up to 10,000 registered field agents

---

# 1. Database Design Objectives

The Ballot Insight database must provide a reliable foundation for election monitoring, evidence management, result verification and operational intelligence.

The database must:

1. Support multiple elections over time.
2. Support expansion across all Nigerian states and the FCT.
3. Maintain authoritative geographic and polling-unit records.
4. Support multiple agents and supervisors.
5. Accept reports from web, mobile and SMS channels.
6. Preserve original submissions and subsequent corrections.
7. Maintain evidence integrity and access history.
8. Support human verification and discrepancy management.
9. Maintain a comprehensive audit history.
10. Support geographic queries and reporting analytics.
11. Prevent duplicate processing of submissions.
12. Preserve the distinction between independent observations and officially declared results.

# 2. Database Technology

## 2.1 PostgreSQL

PostgreSQL will serve as the primary relational database.

Reasons for selection:

- Transactional integrity.
- Referential integrity.
- Strong indexing capabilities.
- JSONB support for selected flexible metadata.
- Mature security and access-control capabilities.
- Support for complex queries and reporting.
- Suitable for a modular monolithic application.

## 2.2 PostGIS

PostGIS will provide geographic functionality.

It will support:

- Polling-unit coordinates.
- Geographic boundaries where authoritative data is available.
- Spatial filtering.
- Geographic coverage analysis.
- Map-based polling-unit searches.
- State, LGA and ward visualisation.

Coordinates must only be populated from reliable geographic sources.

## 2.3 Database Design Principles

- Use UUID primary keys for application records.
- Use foreign keys for relationships.
- Use appropriate unique constraints.
- Use indexes for frequently queried fields.
- Store polling-unit codes as strings.
- Use UTC timestamps for system records.
- Use database transactions for important multi-record operations.
- Use numeric types for election figures, not floating-point types.
- Store original evidence outside the relational database.
- Use database migrations to manage schema changes.
- Apply retention and archival policies without destroying required audit history.

# 3. Logical Database Modules

The database will be organised into these logical domains:

1. Identity and Access Management.
2. Geographic Master Data.
3. Election Configuration.
4. Agent and Assignment Management.
5. Submission Management.
6. Evidence Management.
7. Results Management.
8. Verification and Reconciliation.
9. Incident Management.
10. Notifications and Communication.
11. Audit and Accountability.
12. External Integrations.

These are logical groupings. We do not need to create separate databases or PostgreSQL schemas for every module in the MVP.

# 4. Core Database Entities

## 4.1 Identity and Access Management

### users

Stores platform user accounts.

Important fields:

- id (UUID, primary key)
- auth_provider_id
- email
- phone_number
- first_name
- last_name
- account_status
- mfa_enabled
- last_login_at
- created_at
- updated_at

Authentication credentials should be managed by the selected authentication provider rather than stored as plain application passwords.

### roles

Stores platform roles.

Examples:

- PUBLIC_USER
- POLLING_UNIT_AGENT
- WARD_COORDINATOR
- LGA_COORDINATOR
- STATE_COORDINATOR
- VERIFICATION_OFFICER
- CHIEF_VERIFICATION_OFFICER
- ELECTION_ADMINISTRATOR
- SUPER_ADMINISTRATOR

Fields:

- id
- name
- description
- created_at

### permissions

Stores individual application permissions.

Examples:

- SUBMISSION_CREATE
- SUBMISSION_VIEW
- SUBMISSION_REVIEW
- SUBMISSION_VERIFY
- AGENT_MANAGE
- ELECTION_CONFIGURE
- INCIDENT_MANAGE
- REPORT_EXPORT
- AUDIT_VIEW

### user_roles

Associates users with roles.

Fields:

- id
- user_id
- role_id
- assigned_by
- assigned_at
- expires_at

### user_scope_assignments

Defines the geographic or operational scope of a user's authority.

Fields:

- id
- user_id
- scope_type
- state_id
- lga_id
- ward_id
- polling_unit_id
- assigned_by
- created_at

This supports geographic restrictions without creating a separate role for every geographic level.

# 5. Geographic Master Data

## 5.1 states

Fields:

- id
- state_code
- name
- created_at

## 5.2 local_government_areas

Fields:

- id
- state_id
- lga_code
- name
- created_at

Relationship: Each LGA belongs to one state.

## 5.3 wards

Fields:

- id
- lga_id
- ward_code
- name
- created_at

Relationship: Each ward belongs to one LGA.

## 5.4 polling_units

Fields:

- id
- ward_id
- official_code
- name
- description
- latitude
- longitude
- location
- is_active
- created_at
- updated_at

Important:

- official_code must be stored as a string.
- Official polling-unit codes must be unique within the appropriate electoral master-data namespace.
- Location should support PostGIS geography or geometry.
- The system must retain source and import history for authoritative geographic data.

## 5.5 Geographic Import History

A separate import history should record:

- Import identifier.
- Source.
- Importing administrator.
- Import timestamp.
- Number of records processed.
- Number of records accepted.
- Number rejected.
- Validation errors.

# 6. Election Configuration

## 6.1 elections

Fields:

- id
- name
- election_type
- election_date
- status
- description
- created_at
- updated_at

Election types and statuses are controlled values. The initial implementation
supports presidential, gubernatorial, senatorial, House of Representatives,
state assembly, local government and other elections. The election record does
not include `created_by` until the user and identity domain is implemented.

## 6.2 political_parties

Fields:

- id
- party_code
- party_name
- abbreviation
- logo_reference
- is_active
- created_at
- updated_at

Political parties are master records and are not owned by an election.

## 6.3 candidates

Fields:

- id
- candidate_name
- created_at
- updated_at

Candidates are master records and are not owned by an election or party.
Election-specific party affiliation, constituency and ballot position belong
to the election-candidate association.

Candidate names are not unique and must not be used as identity keys.
`candidate_identifiers` stores optional identifiers from external sources;
the `(source, external_id)` pair is unique, so the same identifier text may
exist in different source namespaces.

## 6.4 candidate_identifiers

Fields:

- id
- candidate_id
- source
- external_id
- created_at
- updated_at

Each identifier references a candidate by a real foreign key. Candidates may
be created before identifiers are available and may have multiple identifiers.

## 6.5 election_parties

Associates an election with each participating party.

Fields:

- id
- election_id
- party_id
- status
- created_at
- updated_at

An election and party may be associated only once. Candidate party affiliation
references this association, ensuring that the party participates in that
candidate's election. Deleting a party participation removes its dependent
election-candidate entries. Independent candidates have no election-party
reference. ORM deletion removes loaded candidate entries; when entries are
unloaded, `ON DELETE CASCADE` performs the same deletion in the database.
Candidate master records are retained.

## 6.6 election_constituencies

Defines the contests or seats configured within an election.

Fields:

- id
- election_id
- code
- name
- constituency_type
- created_at
- updated_at

Codes are unique within an election. This election-scoped entity supports
presidential, governorship, senatorial, federal constituency, state
constituency, local government and other contest levels. It does not assume
that a contest maps directly to one state, LGA or ward.

## 6.7 election_constituency_polling_units

Associates an election constituency with the polling units inside its electoral
boundary.

Fields:

- id
- constituency_id
- polling_unit_id
- source_authority
- source_reference
- imported_at
- verification_status
- verified_at
- created_at
- updated_at

The constituency/polling-unit pair is unique. Polling units may belong to
multiple constituencies in the same election because different contests may
have different boundaries. Source authority/reference are provenance, not
claims that a source is authoritative; only verified records with an authority
and verification timestamp may be used for coverage validation. Duplicate
assignments are rejected by the unique constraint. Conflicting or unresolved
source assignments must remain unverified/rejected until reviewed.

## 6.8 election_candidates

Associates a candidate master record with an election constituency.

Fields:

- id
- election_id
- election_constituency_id
- candidate_id
- election_party_id (nullable)
- ballot_position
- status
- created_at
- updated_at

A candidate appears at most once in an election by default. Each ballot
position is unique within its constituency. A partial unique index on
`(election_constituency_id, election_party_id)` when a party is present limits a
party to one candidate per constituency while allowing multiple independent
candidates. The election/constituency and election/party foreign keys enforce
that both associations belong to the same election. Constituency type is
required so a contest is not silently assigned a generic level.

Deleting a constituency or party participation deletes its dependent
election-candidate entries, regardless of whether the ORM relationship was
loaded; candidate master records remain. Application code must not interpret
such deletion as changing a candidate's affiliation.

## 6.9 election_coverage

Associates an election with its expected geographic coverage.

Fields:

- id
- election_id
- polling_unit_id
- reporting_deadline
- is_expected
- created_at
- updated_at

A polling unit may participate in multiple elections over time.

The system must not assume that every polling unit is included in every election configuration.

An election and polling unit may be associated only once. Coverage references
the existing `polling_units` table and restricts deletion of a polling unit
while coverage exists. The coverage service rejects inactive polling units,
requires election-level coverage and verified membership in the relevant
constituency, and rejects constituencies not configured for that election.
It also rejects coverage rows marked not expected. Cross-table eligibility is
application-service validation, not a `CHECK` constraint. Constituency
membership uniqueness prevents duplicate assignments; conflicting source data
must be reviewed rather than resolved by the service. Before approving coverage,
the service also rejects a polling unit assigned to multiple constituencies at
the same contest level in one election; membership across different contest
levels remains valid.

## 6.10 election_reporting_stages

Stores configurable reporting stages.

Examples:

- Opening.
- Accreditation.
- Voting commencement.
- Voting completion.
- Counting.
- Result announcement.

Fields:

- id
- election_id
- name
- description
- sequence_number
- deadline
- status
- is_mandatory
- created_at
- updated_at

Stage names and sequence numbers are unique within an election; sequence
numbers start at one. Reporting deadlines are optional timezone-aware
timestamps stored by PostgreSQL as UTC instants.

Statuses are `ACTIVE`, `INACTIVE`, `SKIPPED` and `CLOSED`. Naive deadline
datetimes are rejected by model validation; API/service layers must retain this
validation for bulk operations that bypass ORM attribute validators.

The unique `(election_id, sequence_number)` index supports ordered stage
retrieval, so no additional duplicate sequence index is created. Similarly,
unique election-leading indexes cover election lookups on party participation,
constituencies and reporting stages; dedicated reverse-lookup indexes remain
on party/candidate/polling-unit foreign keys where needed.

# 7. Agent and Assignment Management

## 7.1 agents

Stores agent-specific operational information.

Fields:

- id
- user_id
- agent_reference
- phone_verified_at
- agent_status
- created_at
- updated_at

An agent is associated with a user account. Operational agent information must not be duplicated unnecessarily in the users table.

## 7.2 agent_assignments

Fields:

- id
- election_id
- agent_id
- polling_unit_id
- supervisor_user_id
- assignment_status
- assigned_by
- assigned_at
- ended_at

The system must preserve assignment history.

A unique constraint or equivalent transactional validation must prevent conflicting active assignments for the same agent and election unless explicitly authorised.

# 8. Submission Management

This is one of the most important parts of the database.

All reporting channels must feed into the same central submission system.

## 8.1 submissions

The main record for every agent submission.

Fields:

- id
- submission_reference
- election_id
- polling_unit_id
- agent_id
- assignment_id
- submission_channel
- submission_type
- current_status
- received_at
- client_submitted_at
- source_message_id
- idempotency_key
- created_at
- updated_at

Allowed submission channels:

- WEB
- MOBILE
- SMS

Possible submission types:

- OPENING_REPORT
- ACCREDITATION_REPORT
- VOTING_REPORT
- RESULT_REPORT
- INCIDENT_REPORT

Important design rules:

- Every submission receives a unique reference.
- Every submission is associated with an election and polling unit.
- The submitting agent must be authorised for the relevant assignment.
- Duplicate requests must be detected.
- Server receipt time must be recorded separately from the device-reported time.
- The original submission must not be silently overwritten.
- Submission source must remain identifiable throughout its lifecycle.

## 8.2 submission_versions

Preserves every version of a submission.

Fields:

- id
- submission_id
- version_number
- submitted_by
- change_reason
- submission_payload
- created_at

A new version is created whenever an authorised correction is made.

The original version remains available.

Version numbers must be sequential within each submission.

## 8.3 submission_status_history

Records submission status transitions.

Fields:

- id
- submission_id
- previous_status
- new_status
- changed_by
- reason
- created_at

This table provides a historical record of the submission lifecycle.

## 8.4 submission_processing_events

Records automated processing activities.

Fields:

- id
- submission_id
- event_type
- processing_status
- details
- created_at

Examples:

- MESSAGE_PARSED
- DUPLICATE_CHECK_COMPLETED
- ARITHMETIC_VALIDATION_COMPLETED
- OCR_PROCESSING_COMPLETED
- DISCREPANCY_DETECTED

# 9. SMS Submission Management

SMS submissions must enter the central submissions workflow.

## 9.1 inbound_sms_messages

Stores inbound SMS gateway messages.

Fields:

- id
- gateway_provider
- provider_message_id
- sender_phone_number
- received_at
- message_content
- processing_status
- linked_submission_id
- processing_error
- created_at

The original inbound message must be preserved according to the approved retention policy.

## 9.2 sms_gateway_events

Records SMS gateway delivery and processing events.

Fields:

- id
- inbound_message_id
- event_type
- provider_reference
- event_details
- created_at

Examples:

- MESSAGE_RECEIVED
- MESSAGE_PARSED
- ACKNOWLEDGEMENT_SENT
- ACKNOWLEDGEMENT_FAILED

## 9.3 SMS Security

- Validate the sender against registered agent records.
- Do not treat caller ID alone as strong authentication.
- Apply rate limits and abuse detection.
- Use secure submission tokens or an equivalent additional authentication mechanism.
- Prevent replay and duplicate processing.
- Avoid including sensitive information in SMS acknowledgements.
- Preserve rejected messages for authorised investigation.

# 10. Evidence Management

## 10.1 evidence_files

Stores metadata about uploaded evidence.

Fields:

- id
- submission_id
- submission_version_id
- storage_key
- original_filename
- mime_type
- file_size
- sha256_hash
- uploaded_by
- uploaded_at
- evidence_status

The actual image or document must be stored in private object storage.

The database stores its metadata and storage reference.

## 10.2 evidence_access_logs

Records authorised evidence access.

Fields:

- id
- evidence_file_id
- user_id
- access_type
- accessed_at
- access_context

Access types may include:

- VIEW
- DOWNLOAD
- EXPORT

## 10.3 extracted_results

Stores OCR output separately from agent-submitted information.

Fields:

- id
- evidence_file_id
- extraction_engine
- extraction_version
- extracted_payload
- confidence_score
- processing_status
- created_at

OCR output must never overwrite manually entered result figures.

# 11. Election Result Management

## 11.1 result_entries

Stores candidate-level result figures associated with a particular submission version.

Fields:

- id
- submission_version_id
- candidate_id
- votes_obtained
- created_at

Each candidate result must be linked to the appropriate election and submission version.

Vote counts must use an integer or suitable exact numeric type.

## 11.2 result_statistics

Stores or derives election-related figures such as:

- Registered voters.
- Accredited voters.
- Votes cast.
- Valid votes.
- Rejected votes.

These figures must be associated with the appropriate submission version.

Where figures are calculated from other fields, the system should prefer reliable derived calculations over maintaining conflicting duplicate values.

## 11.3 official_results

Stores separately sourced official result records.

Fields:

- id
- election_id
- polling_unit_id
- candidate_id
- votes_obtained
- source_reference
- source_type
- source_timestamp
- ingestion_timestamp
- publication_status

Official result records must not be merged with independent agent submissions.

The source and ingestion history must be retained.

# 12. Verification and Reconciliation

## 12.1 verification_records

Fields:

- id
- submission_id
- submission_version_id
- reviewer_id
- decision
- review_notes
- reviewed_at

Possible decisions:

- VERIFIED
- REJECTED
- CORRECTION_REQUESTED
- DISPUTED

## 12.2 discrepancy_cases

Fields:

- id
- election_id
- polling_unit_id
- related_submission_id
- discrepancy_type
- severity
- description
- assigned_reviewer_id
- case_status
- resolution_notes
- created_at
- resolved_at

## 12.3 discrepancy_evidence

Associates evidence and records with discrepancy cases.

Fields:

- id
- discrepancy_case_id
- evidence_file_id
- related_submission_id
- created_at

## 12.4 reconciliation_records

Records formal comparisons between different sources of election information.

Fields:

- id
- election_id
- polling_unit_id
- reconciliation_status
- reviewed_by
- reconciliation_notes
- created_at
- updated_at

Reconciliation must retain the source records and comparison history.

A reconciliation decision must not silently modify original submissions or official source records.

# 13. Incident Management

## 13.1 incidents

Fields:

- id
- election_id
- polling_unit_id
- reported_by
- incident_category
- severity
- description
- incident_time
- incident_status
- assigned_to
- created_at
- updated_at

## 13.2 incident_evidence

Associates evidence files with incidents.

Fields:

- id
- incident_id
- evidence_file_id
- created_at

## 13.3 incident_history

Records assignment, escalation and status changes.

Fields:

- id
- incident_id
- changed_by
- previous_status
- new_status
- notes
- created_at

# 14. Notifications and Communication

## 14.1 notifications

Fields:

- id
- recipient_user_id
- notification_type
- title
- message
- delivery_channel
- delivery_status
- created_at
- delivered_at
- acknowledged_at

## 14.2 notification_delivery_attempts

Records individual attempts to deliver notifications.

Fields:

- id
- notification_id
- provider
- provider_reference
- attempt_status
- error_message
- attempted_at

This supports email, SMS and future push notifications.

# 15. Audit and Accountability

## 15.1 audit_logs

Fields:

- id
- actor_user_id
- action
- entity_type
- entity_id
- previous_values
- new_values
- ip_address
- user_agent
- created_at

Audit logs must record important security and business operations.

The application must not expose ordinary update or delete operations for audit records.

Additional database and infrastructure protections should be used to strengthen audit integrity.

## 15.2 Important Audit Events

- Authentication and account changes.
- Role and permission changes.
- Agent assignment changes.
- Submission creation.
- Submission corrections.
- Evidence uploads and access.
- Verification decisions.
- Incident changes.
- Election configuration.
- Publication approvals.
- Data exports.
- Administrative operations.

# 16. External Integrations

## 16.1 integration_sources

Stores external integration configurations and source descriptions.

Fields:

- id
- integration_name
- integration_type
- provider
- integration_status
- configuration_reference
- created_at
- updated_at

Secrets must be held in an appropriate secret-management service, not stored as plain text in this table.

## 16.2 integration_events

Records inbound and outbound integration activity.

Fields:

- id
- integration_source_id
- event_type
- external_reference
- processing_status
- event_timestamp
- processing_details

This will support authorised INEC data ingestion and other integrations.

# 17. Entity Relationship Overview

The major relationships are:

- One state has many LGAs.
- One LGA has many wards.
- One ward has many polling units.
- One election has many candidates.
- One election covers many polling units.
- One user can have multiple roles.
- One agent can have multiple assignments over time.
- One assignment links an agent to a polling unit for an election.
- One agent can submit many reports.
- One submission belongs to one election and polling unit.
- One submission has one or more versions.
- One submission version can have multiple evidence files.
- One submission version can have multiple candidate result entries.
- One submission can have multiple verification records over its lifecycle.
- One submission can have multiple discrepancy cases.
- One incident can have multiple evidence files.
- One user can generate multiple audit events.

# 18. Submission Channel Architecture

All channels must create records in the same submissions table.

| Channel | Entry point | Central destination |
|---|---|---|
| WEB | Next.js agent portal | submissions |
| MOBILE | Flutter application | submissions |
| SMS | SMS gateway | submissions |

Each submission must retain its original channel.

The same agent, election, polling-unit assignment and verification workflow must apply regardless of the reporting channel.

SMS messages must not create an independent results database.

# 19. Data Integrity and Concurrency

The implementation must address:

- Unique submission references.
- Idempotency keys for repeated API requests.
- Duplicate SMS provider message identifiers.
- Transactional submission creation.
- Concurrent submissions from different channels.
- Sequential submission version numbering.
- Foreign-key enforcement.
- Candidate/election consistency.
- Assignment validation.
- Status transition validation.
- Evidence-to-submission version relationships.

A database transaction must ensure that a submission and its related records are not left partially created when an operation fails.

# 20. Indexing and Performance

Important indexing candidates include:

- Users by email and verified phone number.
- Polling units by official code and ward.
- Elections by date and status.
- Agent assignments by election, agent and polling unit.
- Submissions by election, polling unit, agent, status and receipt time.
- Submission versions by submission and version number.
- Evidence files by submission and storage key.
- Verification records by submission and reviewer.
- Discrepancy cases by election, polling unit and status.
- Incidents by election, location, severity and status.
- Audit logs by actor, entity and timestamp.

Geographic indexes should support PostGIS spatial queries.

Indexes must be selected and reviewed using actual query patterns and query plans rather than added indiscriminately.

# 21. Backup, Retention and Recovery

The database must support:

- Automated backups.
- Point-in-time recovery where supported.
- Regular restoration tests.
- Documented recovery procedures.
- Appropriate backup encryption.
- Restricted backup access.
- Retention policies.
- Evidence-storage backup and recovery planning.

Database backups and object-storage backups must be considered together.

A successful database backup alone does not guarantee that uploaded evidence can be recovered.

# 22. Database Implementation Phases

## Phase 1: MVP

Implement:

- Users and roles.
- Geographic master data.
- Elections and candidates.
- Agent assignments.
- Submissions and submission versions.
- Submission status history.
- Evidence metadata.
- Result entries and statistics.
- Verification records.
- Basic discrepancy cases.
- Incidents.
- Audit logs.
- Inbound SMS records.

## Phase 2: Operational Expansion

Implement:

- Advanced geographic analysis.
- Advanced discrepancy management.
- Reconciliation records.
- Notification delivery history.
- Mobile offline synchronisation support.
- Improved evidence processing.
- Advanced agent activity monitoring.

## Phase 3: Advanced Intelligence

Implement:

- OCR extraction history.
- Advanced external data integration.
- Advanced analytics.
- Operational intelligence.
- Additional reporting and reconciliation capabilities.

# 23. Database Design Decisions Requiring Approval

Before implementing migrations, the following must be confirmed:

1. Authentication provider and identity integration.
2. Managed PostgreSQL hosting provider.
3. SMS gateway provider and inbound SMS support.
4. Object-storage provider.
5. Authoritative Nigerian electoral geographic dataset.
6. Evidence and audit retention requirements.
7. Final election and result data model.

# 24. Design Principles That Must Not Be Violated

1. All reporting channels use one central submission system.
2. Original submissions are immutable.
3. Corrections create new versions.
4. Evidence is stored outside the relational database.
5. SMS caller ID alone is not proof of identity.
6. OCR output is separate from agent-submitted figures.
7. Independent results and official results remain distinct.
8. Verification decisions are recorded.
9. Audit history is protected.
10. Geographic permissions are enforced server-side.
11. Database transactions protect important workflows.
12. The system must support multiple elections and nationwide expansion.

---

**Document owner:** Ballot Insight Project  
**Version:** 1.0  
**Status:** Proposed architecture for technical review