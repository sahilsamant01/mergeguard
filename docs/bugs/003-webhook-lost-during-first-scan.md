# Bug 003: A webhook arriving during a slow first scan was lost (status: FIXED by D-021, 2026-12-26)

**Found:** 2026-12-26, by reading the code while writing FAILURE.md. Never seen live: the demo repo scans in
seconds.

## Symptom
- While one PR was being scanned for the first time, a webhook for another PR waited 5 s and got a 500.
- GitHub does not resend a failed webhook by itself, so that PR got no check run. Its CI waited 3 minutes and ran
  the full suite: time lost, no tests skipped.

## Root cause
`analysis.analyze` opened one transaction around the whole read of the PR. SQLite allows one writer at a time, and
the first parsed file saved took the write lock. The lock was then held through every later download. The webhook
receiver, writing over its own connection, gave up after its 5 s busy timeout.

## Reproduction (temporary database, one download slowed to 8 s)
| | webhook during the scan |
|---|---|
| before | 500 after 5.3 s |
| after | 202 at once |

## Fix
The transaction is gone. Each parsed file is saved by its own short write, so no lock is held during a download.
2,000 separate writes, the most one scan can make, took 0.63 s on the laptop.

## Tests
`test_the_store_is_never_locked_during_a_github_call` tries to write from a second connection at every GitHub call;
it failed before the fix. `test_files_parsed_before_an_error_stay_cached` keeps the behaviour the old transaction
was there for.
