> **Superseded (10 Nov 2026).** See [`../requirements/situation-room-v1.md`](../requirements/situation-room-v1.md) for the current product (PDP Plateau Situation Room), roles and architecture.

# Ballot Insight - Project Overview

## Architecture

Ballot Insight will initially use a modular monolith architecture.

The web platform, mobile application and administrative tools will communicate
with a central API.

## User Groups

1. Public users
2. Polling-unit agents
3. Ward coordinators
4. LGA coordinators
5. State coordinators
6. Verification officers
7. Chief verification officers
8. Election administrators
9. Super administrators

## Submission Workflow

Submitted
  -> Processing
  -> Pending Review
  -> Verified / Rejected / Disputed

OCR output must never silently replace the original evidence.
Human verification is required before publication.

## Agent Capacity

Initial planning capacity: 10,000 registered agents.

Actual concurrent submission capacity must be established through load testing.

## Visual Direction

Hybrid design system:

- Public website: Premium editorial, light interface.
- Operations dashboard: Professional, information-dense interface.
- Agent experience: Mobile-first, focused and accessible.

Avoid generic dashboard templates, excessive gradients and decorative charts.
