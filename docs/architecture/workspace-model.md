# Workspace model (initial contract)

## Goal

Run one reusable B2B revenue engine across ESGweise, Riskweise and Corporate Training while keeping commercial data and configuration separate.

## Workspace registry

Each workspace has a stable slug:

| Slug | Market | Service scope |
|---|---|---|
| `esgweise` | GCC, India | ESG strategy/reporting, carbon management, sustainability advisory, assurance readiness, ISO management systems |
| `riskweise` | GCC | IFRS 9, ICAAP, stress testing, model validation, internal audit/controls, AML/regulatory advisory, IFRS 18 |
| `corporate-training` | GCC, India (validate) | In-house corporate training, professional development, specialist business/regulatory training |

## Separation requirements

The following belong to an individual workspace: ICPs, personas, excluded segments, geography, offers, value propositions, account lists, buyer records, campaign plans, content drafts, outreach drafts, conversations, qualification outcomes, opportunities and attribution.

Shared services may include discovery adapters, website profiling, identity/email verification, deduplication primitives, orchestration, audit logging and analytics code. Sharing code does not mean sharing prospect data.

Every persisted commercial entity must be scoped by `workspace_id`. Enforce the scope in repository/service methods and database constraints; do not rely only on UI filters. Cross-workspace queries must be explicitly privileged and audited. A company appearing in two workspaces must have separate workspace-account associations and workspace-specific engagement histories.

## Required acceptance tests

- A workspace A user/service cannot read, update, delete or export workspace B prospects, buyers, campaigns or conversations.
- Same company may be independently associated with multiple workspaces without overwriting workspace-specific fit scores or notes.
- Campaigns, offers and pipeline stages are workspace-scoped.
- Shared deduplication may identify a common company identity but must not leak another workspace's activity or buyer data.
- Reports and exports are workspace-scoped by default.
- Missing or invalid workspace context fails closed; never fall back to a global dataset.

## Implementation status

This document is a target contract, not evidence that the enforcement is implemented. The code and tests must establish each acceptance criterion before a capability is marked complete.
