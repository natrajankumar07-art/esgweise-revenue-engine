# Please check pull request #4 on your Mac

Pull request: https://github.com/natrajankumar07-art/esgweise-revenue-engine/pull/4
Branch: `fix/known-defects` (two commits on top of `main`)

The fixes were written on a Windows laptop without Sellbird, so **none of the tests has been run**. Every file was syntax-checked only. Your Mac is the only place the suite has ever passed, so the check has to happen there.

Nothing below touches your real workspaces: the tests and the pilot work on temporary copies with invented companies and a stand-in mailbox.

## 1. Get the branch

```bash
git fetch origin
git checkout fix/known-defects
```

## 2. Run the tests

From the repository root, in the Python that has Sellbird and pytest:

```bash
PYTHONPATH=engine:$HOME/sellbird python -m pytest engine/tests -q
```

`main` had 214 passing. This branch adds ten tests and several parametrised cases, so the count should be higher and nothing should fail.

## 3. Run the pilot

```bash
cd engine
./rev all pilot
```

It should end with `PILOT PASSED`.

## 4. Three things only you can look up

1. **Sellbird's full commit id.** The roadmap gives `b9787e4`. It is needed to set up automatic tests on GitHub.

   ```bash
   git -C ~/sellbird rev-parse HEAD
   ```

2. **Sellbird's command names.** `rev` used to let any command that merely starts with `post`, `intro`, `intel`, `report` or `candidates` skip the "typed by a person" check. Does Sellbird have any such command?

   ```bash
   ~/sellbird/.venv/bin/sellbird --help
   ```

3. **How Sellbird writes `updated_at` in its outbox:** with a space (`2026-06-01 10:00:00`) or with a T (`2026-06-01T10:00:00`). Only the format matters. Look in Sellbird's code (`sellbird/state.py`) rather than in a real database.

## 5. One defect that is not fixed

The fifth known defect on the roadmap branch: after someone replies and is closed, the screens can say a colleague waits for a first email that Sellbird will not write. It could not be traced without Sellbird's code. If you can say which steps produce it (on invented data), it can be fixed with a test.

## What to send back

Please reply on the pull request with:

- the last line of the pytest run (for example `228 passed`);
- for each failure: the test name and its error text;
- the last line of the pilot;
- the answers to the three questions in section 4;
- your macOS and Python versions (`sw_vers -productVersion`, `python --version`).

**The repository is public.** Paste only test output on invented `example.com` data. No real company, person, address or figure from your workspaces.

## Decisions that are yours

- **Merge #4** once the tests pass. Some of the new tests may need a small correction on their first run; send the failures and they will be fixed on the branch.
- **`docs/roadmap-milestones`:** worth merging. It lists the defects this pull request fixes.
- **`feat/workspace-config-foundation`:** do not merge. Its commit deletes `.gitignore`, `README.md` and `CONTRIBUTING.md`, and `main` already supersedes it.
- **`feat/account-intelligence`:** identical to `main`; safe to delete.
- **Licence:** the repository is public with no licence file, and the engine imports Sellbird, which is AGPL-3.0.
