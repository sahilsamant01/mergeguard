# Rollback

MergeGuard never blocks a merge and changes nothing in the target repo's code, so turning it off is always safe.
Start with the smallest step that solves the problem.

## Turn it off

| goal | do this | effect |
|---|---|---|
| Full suite on every PR, now | set `MERGEGUARD_APP_ID: ""` in the workflow | the CI step runs everything at once, with no wait |
| Remove it from CI | replace `python ci/mergeguard_ci.py -q` with `python -m pytest -q` | MergeGuard's check run is ignored |
| Stop the server | Control + C in its terminal | each PR waits 3 minutes, then runs everything |
| Remove it completely | change the workflow, then uninstall the App from the repo | no check runs, no access |

**Change the workflow first.** Stopping the server or uninstalling the App on its own is safe, but every PR then
pays the 3-minute wait.

A workflow change reaches a PR on its next push. Re-running an old job reuses the old commit and the old
workflow.

## Undo a bad selection

1. Set `MERGEGUARD_APP_ID: ""` on the main branch, so new runs use the full suite.
2. Run the full suite on the main branch, to see whether anything slipped through.
3. Find out why the test was left out before turning selection back on.

## Go back to an older version of the server

1. Stop the server.
2. `git revert` the bad commit, or check out the last good one.
3. Start the server again. Jobs that were running are queued again.

If the older code says the app store is "newer than this code", it is refusing to guess at a newer database.
Migrations only go forward, so move `data/app.sqlite` aside and start again. That loses queued jobs, the job
history and the parse cache. PRs whose jobs were lost run the full suite, and the cache refills.

## A leaked secret

| what leaked | do this |
|---|---|
| the App's private key | generate a new key in the App's settings, delete the old one, update the file, restart |
| the webhook secret | set a new one in the App's settings and in `.env`, restart |
| either one, and you are not sure what happened | uninstall the App first, then rotate |

Installation tokens expire within the hour. What each secret can and cannot do is in [THREAT.md](THREAT.md).

## The research data

- **Back up `data/mergeguard.sqlite` before a migration.** It is not in git, migrations only go forward, and the
  sympy replays cannot be repeated while Actions is disabled on that fork.
- **The dev/held-out split and the held-out score are meant to be permanent.** Do not delete them to try again:
  a second score on the same data would not be an honest one.
- **Changing `selector.py` ends the claim.** The held-out numbers belong to the frozen S1. A changed selector
  needs new held-out data.
