# ESGweise Revenue Engine

Unified B2B demand-generation and revenue operations engine for three independent commercial workspaces:

1. **ESGweise** — ESG strategy and reporting, carbon management, sustainability advisory, assurance readiness and ISO management systems (GCC and India).
2. **Riskweise** — IFRS 9, ICAAP, stress testing, model validation, internal audit and controls, AML/regulatory advisory and IFRS 18 (GCC).
3. **Corporate Training** — in-house and specialist business/regulatory training (GCC and India, subject to market validation).

## Operating model

One shared engine; three isolated commercial workspaces. Each workspace owns its ICP, personas, offers, account lists, campaigns, prospects, conversations and pipeline reporting. Shared infrastructure must enforce workspace boundaries on every data read and write.

The engine is organised into four layers:

- **Strategy:** ICPs, segments, buying committees, journeys, offers and KPIs.
- **Intelligence:** company discovery, verified buyer information, public signals and prioritisation.
- **Engagement:** coordinated content, LinkedIn, email and nurture preparation.
- **Sales conversion:** reply classification, qualification, meeting workflow, pipeline stages and revenue attribution.

External communications and publishing remain draft/review operations until explicitly authorised. No fabricated prospect facts, claims, references or commercial commitments. No paid API use without explicit configuration and cost visibility.

## Repository structure

```
engine/                    # the shared engine: an add-on to Sellbird, which is installed separately
  rev                      # the only command to use: ./rev <workspace> <command>
  README.md                # how to use it
  revenue_engine/  tests/  examples/
workspaces/                # esgweise, riskweise, training: settings only
docs/architecture/
ROADMAP.md                 # what is done, tested, missing and blocked
```

Research, drafts, databases and keys live inside each workspace folder but are never committed.

## Start

Needs [Sellbird](https://github.com/ethanplusai/sellbird) 0.5.0 installed in `~/sellbird` (or set `SELLBIRD_REPO`).

```bash
cd engine
./rev all pilot                                   # whole workflow on invented companies, nothing sent
./rev esgweise init                               # once per workspace; sending starts paused
./rev esgweise load /full/path/to/accounts.yaml   # format: examples/accounts.example.yaml
./rev esgweise intel                              # who to work on first, why, and what isn't known
```

Tests, from the repository root, in a Python that has Sellbird and pytest:

```bash
PYTHONPATH=engine:$HOME/sellbird python -m pytest engine/tests -q
```

## Reference components

- **Sellbird** (AGPL-3.0): prospect discovery, website signal profiling, buyer enrichment, email verification, drafting/sending gates, reply handling and pipeline dashboard. Preserve its license and notices when incorporating code; assess network-use obligations before deployment.
- **LinkedIn Skills** (MIT): 12 specialised LinkedIn content, engagement and reply workflows. Preserve copyright and license notices. Publishing/reading integrations require their own credentials; skills without credentials are draft-only.
- **B2B Demand Generation skill:** ICP and account targeting, buying committees, integrated campaigns, nurture, offer ladder, handoff SLAs and pipeline measurement.

These are reference components, not proof that every integration is configured or production-ready in this repository. Track implementation and test evidence separately.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the small-step workflow and test expectations. Never commit credentials, personal access tokens, prospect exports containing personal data, or local databases.

## Commercial success measures

Prioritise qualified target accounts, verified decision-makers, buying-intent signals, positive responses, sales-accepted leads, meetings, qualified opportunities, proposals, closed-won revenue, cost per qualified opportunity and campaign-sourced revenue. Do not optimise for impressions or raw lead volume at the expense of pipeline.
