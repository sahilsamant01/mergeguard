# Setting up the MergeGuard GitHub App (step 6e, D-019)

Everything here is free. You do the steps that touch your GitHub account or secrets; Claude never sees
the webhook secret or the private key.

## 1. Get a webhook relay URL (smee.io)
GitHub needs a public URL to send webhooks to; smee.io forwards them to your laptop.

1. Open https://smee.io/new.
2. Copy the URL it shows, for example `https://smee.io/AbC123xyz`. Keep this tab open.

Anyone who knows this URL can see the demo repo's webhook payloads and send fake ones. The fakes fail
MergeGuard's signature check. Use it only for the demo repo.

## 2. Make a webhook secret (in your own terminal)
```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```
Copy the output. You paste it in two places: the App settings (step 3) and `.env` (step 5).

## 3. Register the App
Open https://github.com/settings/apps/new and fill in:

| field | value |
|---|---|
| GitHub App name | something unique, e.g. `mergeguard-dev-<anything>` |
| Homepage URL | `https://github.com/<your-username>` |
| Callback URL, Setup URL, Device flow | leave empty / unticked |
| Webhook: Active | ticked |
| Webhook URL | your smee URL from step 1 |
| Webhook secret | the secret from step 2 |
| SSL verification | Enable |

**Repository permissions** (leave everything else at "No access"):

| permission | access |
|---|---|
| Checks | Read and write |
| Contents | Read-only |
| Pull requests | Read-only |
| Metadata | Read-only (set automatically) |

**Subscribe to events:** tick **Pull request** only.

**Where can this GitHub App be installed?** Only on this account.

Click **Create GitHub App**. On the next page, note the **App ID** (a number near the top).

## 4. Download the private key, and keep it outside the project
1. On the App's page, scroll to **Private keys** and click **Generate a private key**. A `.pem` file
   downloads.
2. Move it out of Downloads into a private folder:
```bash
mkdir -p ~/.mergeguard && mv ~/Downloads/*.private-key.pem ~/.mergeguard/mergeguard.pem && chmod 600 ~/.mergeguard/mergeguard.pem
```
MergeGuard refuses to load a key that sits inside the project folder.

## 5. Create `.env` in the project folder
`.env` is git-ignored. Create it with these lines and your own values:
```
GITHUB_WEBHOOK_SECRET=<the secret from step 2>
GITHUB_APP_ID=<the App ID from step 3>
GITHUB_APP_PRIVATE_KEY_PATH=/Users/<you>/.mergeguard/mergeguard.pem
```

## 6. Create the demo repository
The files are ready in `demo/mergeguard-demo/`:
- a tiny package with 8 modules and 8 test files;
- `ci/mergeguard_ci.py`;
- `.github/workflows/tests.yml`.

It must be **public**, so Actions minutes are free.

Before pushing, put your App ID in `.github/workflows/tests.yml`, in place of
`REPLACE_WITH_YOUR_APP_ID`. The App ID isn't secret, so Claude can do this.

## 7. Install the App on the demo repo only
1. On the App's page, click **Install App**, then **Install** next to your account.
2. Choose **Only select repositories**, pick `mergeguard-demo`, and click **Install**.

## 8. Run it (two terminals, from the project folder)
Terminal 1, the relay:
```bash
npx smee-client --url https://smee.io/<your-channel> --target http://127.0.0.1:8000/webhook
```
Terminal 2, MergeGuard. The shell loads your `.env`:
```bash
set -a; source .env; set +a; uv run uvicorn --factory mergeguard.app.webhook:app_from_env --host 127.0.0.1 --port 8000
```

## 9. Try it
On the demo repo, open a pull request that changes only `calc/text.py`, for example the `"!"` to
`"!!"`, with the test updated to match. Within seconds, the PR shows a **MergeGuard** check run:
"Run 1 of 8 test files · risk …". The **tests** workflow then runs only `tests/test_text.py`.

Then try a PR that changes `calc/__init__.py`, `pyproject.toml` or only the README. Each one runs the
full suite, and the check run says why.

## Stopping
Press Ctrl+C in both terminals. Queued jobs wait in `data/app.sqlite`. If MergeGuard is off, the
workflow waits 3 minutes and then runs the full suite.
