# Contributing

## Working rules

- Work in feature branches; use pull requests so contributors can work concurrently.
- Make small, reviewable changes tied to a working engine capability.
- Preserve upstream license and copyright notices when reusing reference code.
- Never commit secrets, local databases, prospect exports with personal data, or credentials.
- External communications and publishing must remain disabled/draft-only by default.
- Paid discovery or enrichment providers must show estimated cost and require explicit opt-in.
- Every workspace-specific record must carry a workspace identifier and be protected by isolation tests.

## Delivery loop

1. Inspect the relevant implementation and existing tests.
2. Reuse existing code before introducing a new dependency or parallel implementation.
3. Implement the smallest useful change.
4. Add focused tests, including cross-workspace isolation where data boundaries are involved.
5. Run the relevant tests and report exact commands/results.
6. Open a pull request with scope, evidence, limitations and follow-up gaps.

## Current implementation order

1. Three workspace configurations and validation.
2. Shared prospect/account model with enforced workspace isolation.
3. Discovery and verified company/buyer intelligence.
4. Campaign preparation and multi-channel draft orchestration.
5. Reply handling, qualification and pipeline stages.
6. Revenue attribution and reporting.

Do not claim an integration is functional until its credentials, execution path and tests are verified.
