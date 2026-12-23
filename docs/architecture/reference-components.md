# Reference components and reuse boundaries

This is an implementation inventory of the three selected source materials. It does not claim that their integrations are configured in this repository.

## Sellbird

Source: the attached `sellbird-main.zip` snapshot (upstream project identifies itself as version 0.5.0).

Observed in its README, configuration and pipeline documentation:

- Company discovery through OpenStreetMap and optional paid providers.
- Website-based buying-signal profiling.
- Buyer/person enrichment from company-owned pages.
- Email pattern inference and address verification.
- Campaign writing and outbound email through configured mailbox providers.
- Reply classification/drafting, opt-out handling and handoff.
- Dashboard views for accounts/people, outbound, inbound, calendar and pipeline metrics.
- Configurable LinkedIn channel settings are present, but this alone does not prove an operational LinkedIn connection.
- Local per-installation configuration and database; workspace multi-tenancy for ESGweise must be separately designed and tested.

Reuse approach: adopt working modules/adapters where their interfaces fit; do not fork or copy the whole dashboard/application as a parallel system without a demonstrated need. First build and test a small adapter boundary around workspace-scoped account/prospect/campaign data.

In use: `engine/` is an add-on that Sellbird loads. No Sellbird file is copied into this repository. Because the add-on runs inside Sellbird, take advice on AGPL terms before giving it to anyone else or offering it over a network.

License: upstream carries GNU AGPL-3.0. Preserve LICENSE, copyright and notices for any copied/modified code. Review AGPL obligations, including network interaction obligations, before distributing or operating modified software as a service. Keep provenance of imported files.

## LinkedIn Skills

Source: attached `linkedin-skills-main.zip` snapshot.

Observed in its root skill catalog and file layout:

- 12 focused workflows: post writer, comment drafter, reply handler, humanizer/audit, hook extractor, content planner, thread monitor, engager analytics, profile optimizer, employee advocacy, repurposer and interviewer.
- Supporting references define voice rules, operating rules, precedence, untrusted content handling and optional memory.
- Publishing integration uses Publora when configured; Apify credentials/connectors enable certain reading workflows. Without keys, the documented fallback is draft-only/copy-paste.
- Individual skill folders include their own `SKILL.md` references.

Reuse approach: integrate relevant skills as engagement-preparation workflows, starting with content planning, post drafting, comment/reply drafting and audit. Maintain draft-only operation; do not enable publishing or scraping by simply copying the package.

In use: nothing copied. Its skills run separately for drafting.

License: upstream carries MIT. Preserve copyright and license notices in substantial copies.

## B2B Demand Generation skill

Source: repository's attached `b2b-demand-gen-SKILL.md`.

Core concepts and workflow include buying committees, the engaged-account-to-closed-won funnel, integrated channel programs, intent signals, sales/marketing alignment, nurture and offer ladders. Its practical workflow defines ICP/targets, buyer journey, integrated campaigns, launch alignment, nurture and pipeline measurement. It specifically prioritises sales-accepted leads and pipeline/revenue over raw lead counts.

Reuse approach: translate those workflows into workspace configuration and executable campaign/pipeline gates, not into an isolated strategy document.

## Status vocabulary

- **Implemented and tested:** code path exists and cited tests pass in this repository.
- **Implemented, untested:** code path exists but no relevant test evidence.
- **Partially implemented:** some parts work; dependencies or acceptance criteria remain.
- **Not implemented:** no code path found or built.
- **External dependency:** needs provider account, credential, plan or integration configuration.

Use this status vocabulary in future delivery reports. Avoid inferring readiness from upstream documentation alone.
