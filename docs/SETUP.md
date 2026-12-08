# Setup guide (Phase 0)

From a Mac with Python and Git to: every tool installed, every free account
created, `.env` filled in, the database migrated and seeded, and CI green.
Budget about 60 to 90 minutes. Do the steps in order.

Install commands and sign-up flows were checked against each vendor's docs on
7 December 2026. Dashboards move buttons around; if a label differs, look for
the closest match ("API keys", "Connect").

> **Golden rule for keys.** A key goes in exactly one place: your local `.env`
> file. Never in code, never in a commit, never in a chat or screenshot. If a
> key ever leaks, revoke it in the vendor dashboard and make a new one. That
> takes one minute; leaving it takes your free credit.

---

## Step 1. Install the command-line tools

You need [Homebrew](https://brew.sh). Check with `brew --version`. If it's
missing, install it with the one-line command on brew.sh, then come back.

```bash
brew install uv                         # Python versions, virtualenvs, dependencies
brew install livekit-cli                # `lk`: deploys the agent to LiveKit Cloud
brew install supabase/tap/supabase      # `supabase`: applies database migrations
```

(If you prefer not to use Homebrew for uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`.)

Check they all work:

```bash
uv --version
lk --version
supabase --version
git --version
```

**Why these and nothing else:** every AI model (speech-to-text, LLM,
text-to-speech, embeddings) runs in the cloud. Your Mac only needs tools that
edit, check and ship code. We don't install Docker: the Supabase CLI only
needs it to run a *local* database, and we use the cloud one.

**Why uv:** it installs the right Python version for this project by itself
(it reads `.python-version`, which says 3.13) and makes a lockfile, so your Mac,
CI and the cloud image all get identical package versions. You don't need to
touch the Python you already have.

---

## Step 2. Open the project and install dependencies

**2.0 Move six config files into place (one time).** Claude can't write files
that run code automatically (CI workflows, git hooks, the Makefile, editor
settings) into your folder remotely. That's a deliberate safety rule: a
person should read them before they become active. Five are waiting in
`setup/manual-install/`; the `Makefile` comes as a download in the chat.
Read them, put the downloaded `Makefile` in the project root, then run:

```bash
cd "/Users/droobapp/Documents/Software Engineer to AI Engineer/AI Voice Agent"
mv setup/manual-install/pre-commit-config.yaml .pre-commit-config.yaml
mkdir -p .github/workflows .vscode
mv setup/manual-install/github/workflows/*.yml .github/workflows/
mv setup/manual-install/vscode/*.json .vscode/
rm -r setup
ls -a      # you should now see Makefile, .pre-commit-config.yaml, .github, .vscode
```

**2.1 Install and check.**

```bash
uv sync                       # creates .venv/ with everything in uv.lock
uv run pre-commit install     # runs the quality checks on every commit
make check                    # lint + types + tests + data validation
```

`make check` should end with all tests passing and
`Clinics accepted: 300 ... Dry run: nothing written.`

In **Antigravity**: open the folder, then choose the Python interpreter at
`.venv/bin/python` (Command Palette, "Python: Select Interpreter"). Install the
**Ruff** extension so formatting matches what CI checks.

The first `git commit` after `pre-commit install` takes a minute or two
longer than usual: pre-commit downloads its hooks once (including gitleaks,
the secret scanner). After that it takes a few seconds.

---

## Step 3. Put the project in Git and on GitHub

The folder isn't a Git repository yet.

```bash
git init -b main
git status                    # .env must NOT appear in this list
git add .
git commit -m "Phase 0: repo skeleton, schema, seed loader, CI"
```

Then on GitHub: **New repository**, name it `ai-voice-receptionist`, set it to
**Private**, and *don't* add a README or .gitignore (we have them). GitHub shows
you the commands to push an existing repository; they look like:

```bash
git remote add origin https://github.com/<your-username>/ai-voice-receptionist.git
git push -u origin main
```

Open the **Actions** tab on GitHub. The `CI` workflow runs three jobs (checks,
database, Docker build). All three should go green. That's the "CI runs"
exit criterion for Phase 0.

**Why private:** the data is synthetic, but private-by-default is the habit
you want. You can make it public later for your portfolio.

---

## Step 4. Create the free accounts and collect the keys

First make your `.env` file. Open it in Antigravity and fill it in as you go:

```bash
cp .env.example .env
```

### 4.1 LiveKit Cloud (realtime audio + agent hosting)

1. Sign up at **https://cloud.livekit.io** and create a project (name:
   `ai-voice-receptionist`). The free **Build** plan needs no card.
2. In the project: **Settings → API keys → Create key**.
3. Copy into `.env`:
   - `LIVEKIT_URL`: the `wss://<project>.livekit.cloud` URL shown with the key
   - `LIVEKIT_API_KEY`: starts with `API...`
   - `LIVEKIT_API_SECRET`: the long secret (shown once; copy it now)
4. Link the CLI to your account (needed for deploying in Phase 2):
   ```bash
   lk cloud auth
   ```
   A browser window opens; approve it.

### 4.2 Deepgram (speech-to-text and text-to-speech)

1. Sign up at **https://console.deepgram.com**. New accounts get **$200 of free
   credit**, no card.
2. **API Keys → Create a New API Key**. Name: `receptionist-dev`.
   Permission **Member** is enough. Expiration: none for now.
3. Copy the key into `DEEPGRAM_API_KEY` (shown once).

### 4.3 Groq (primary LLM)

1. Sign up at **https://console.groq.com**.
2. **API Keys → Create API Key**, name `receptionist-dev`.
3. Copy into `GROQ_API_KEY` (starts with `gsk_`, shown once).
4. Leave `GROQ_MODEL=openai/gpt-oss-20b`. The key checker confirms the model
   exists on your account and lists alternatives if not.

The free tier is rate-limited (see **Settings → Limits** in the console).
That is the real bottleneck of this project, as the design doc explains in
section 10.1.

### 4.4 Google Gemini (fallback LLM, embeddings later)

1. Go to **https://aistudio.google.com/apikey** and sign in with a Google account.
2. **Create API key** (let it create a new Google Cloud project if it asks).
3. Copy into `GOOGLE_API_KEY` (starts with `AIza`).
4. `GEMINI_MODEL` is set to `gemini-3.8-flash`, Google's current recommended
   Flash model. If the checker says it isn't available, it prints the Flash
   models you *can* use; paste one of those.

> On the free tier Google may use prompts to improve its products. That is
> fine here because all data is synthetic, and it's one reason this setup is
> a demo, not something for real patients (design doc, section 14).

### 4.5 Supabase (Postgres database + Clinic API)

1. Sign up at **https://supabase.com/dashboard** and click **New project**.
   - Name: `ai-voice-receptionist`
   - **Database password:** click *Generate*, then save it in your password
     manager. You need it in a minute and it's hard to see again.
   - **Region: Central EU (Frankfurt).** The database is called by the agent
     worker in the cloud, not by your Mac, and LiveKit's agent hosting runs in
     `eu-central`. Putting them next to each other saves a network round trip
     on every tool call (a latency decision, design doc section 6). If the
     dashboard doesn't offer Frankfurt, any EU region (e.g. Ireland) is fine:
     it adds only about 20 ms.
2. Wait about 2 minutes for the project to start.
3. **Project URL:** click **Connect** (top bar), or **Settings → Data API**.
   Copy it into `SUPABASE_URL` (`https://<project-ref>.supabase.co`). The
   `<project-ref>` part is your project's ID; you need it in step 6.
4. **Secret key:** **Settings → API Keys**. Copy the **secret** key
   (`sb_secret_...`) into `SUPABASE_SECRET_KEY`. If you only see "Legacy API
   keys", open the other tab and create a secret key.
   - Never use the secret key in a browser or a mobile app: it bypasses Row
     Level Security. It's for server-side code only, like our agent.
   - The *publishable* key (`sb_publishable_...`) is the safe one for browsers.
     We don't need it yet.
5. **Database URL:** **Connect → Connection string → Session pooler**. Copy the
   URI into `SUPABASE_DB_URL` and replace `[YOUR-PASSWORD]` with the password
   from step 1. If the password has symbols like `@ # ? &`, they must be
   percent-encoded (for example `@` becomes `%40`), or generate a password
   with only letters and digits.
   - **Why the session pooler:** the "direct connection" is IPv6-only on the
     free plan and many home networks are IPv4. The session pooler works on both.

> The free plan **pauses a project after about 7 days without activity**.
> Step 7 sets up a small weekly ping so that doesn't happen.

### 4.6 Langfuse (observability, EU region)

1. Sign up at **https://cloud.langfuse.com** (this is the EU region; the US one
   is `us.cloud.langfuse.com`). Create an organisation and a project called
   `ai-voice-receptionist`.
2. **Project Settings → API Keys → Create new API keys**.
3. Copy into `.env`:
   - `LANGFUSE_PUBLIC_KEY` (`pk-lf-...`)
   - `LANGFUSE_SECRET_KEY` (`sk-lf-...`, shown once)
   - Leave `LANGFUSE_BASE_URL=https://cloud.langfuse.com`.

---

## Step 5. Check every key

```bash
make keys          # same as: uv run python scripts/check_keys.py
```

Each check makes one cheap, read-only request (list models, list rooms, list
projects), so it spends no credit. A good result looks like:

```
[OK  ] LiveKit Cloud  connected to wss://...livekit.cloud (0 active rooms) (412 ms)
[OK  ] Deepgram       1 project(s) visible (380 ms)
[OK  ] Groq           key works; model openai/gpt-oss-20b available (295 ms)
[OK  ] Gemini         key works; model gemini-3.8-flash available (330 ms)
[OK  ] Supabase API   REST API reachable (clinics table not created yet: run the migration) (240 ms)
[OK  ] Supabase DB    connected; Postgres 17.x (610 ms)
[OK  ] Langfuse       project: ai-voice-receptionist (450 ms)
```

| What you see | Likely cause |
|---|---|
| `SKIP ... not set` | That line in `.env` is empty, or `.env` isn't in the folder you ran from. |
| `HTTP 401` / `403` | Typo, extra space, or a key from a different project. Make a new key. |
| Gemini/Groq: `model ... not available` | Pick one of the models the message lists and update `.env`. |
| Supabase DB: `password authentication failed` | Wrong DB password, or a symbol that wasn't percent-encoded. |
| Supabase DB: timeout | You copied the *direct* connection; use the **Session pooler** string. |
| Langfuse `401` | Keys from the US region with the EU URL (or the other way round). |

---

## Step 6. Create the database schema and load the data

```bash
supabase login                              # opens the browser once
supabase init                               # creates supabase/config.jsonc; answer "N" to the VS Code/IntelliJ questions
supabase link --project-ref <project-ref>   # from step 4.5; asks for the DB password
supabase db push                            # applies supabase/migrations/*.sql to the cloud DB
make seed                                   # validates data/ and loads it
```

`supabase init` won't touch the existing `supabase/migrations/` folder.
Commit the new `supabase/config.jsonc` and `supabase/.gitignore`.

`make seed` prints a data-quality report before it loads anything. Expect
**300 clinics accepted, 1 rejected item, about 24 flagged**. Read the report:
each line is a decision. For example `DXB-DC-0119 missed_call_rate_pct: 182.0
is impossible` is loaded as NULL rather than a fake number, and `SV-032 (IV
sedation)` is not loaded because a service with no duration can't be booked.
Running `make seed` again is safe: it updates rows instead of duplicating them.

Check it in the dashboard: **Table Editor → clinics** shows 300 rows; `dentists`
shows 7; `clinic_services` shows 24. Then `make keys` again: the Supabase API
line now says `clinics table exists`.

**Why `db push` and not the SQL editor:** the schema lives in git as a
migration file. Every environment (CI, a new project, a teammate) is built by
replaying the same files. Clicking tables together in a dashboard can't be
reviewed or reproduced.

---

## Step 7. Keep the free database awake (optional but recommended)

The repo includes `.github/workflows/keepalive.yml`, which pings Supabase every
3 days so the free project isn't paused. It needs two GitHub secrets
(**GitHub repo → Settings → Secrets and variables → Actions → New repository secret**):

- `SUPABASE_URL`: same as in `.env`
- `SUPABASE_PUBLISHABLE_KEY`: the **publishable** key (`sb_publishable_...`)
  from **Settings → API Keys** in Supabase

It uses the publishable key on purpose: a scheduled job only needs to say
"hello", so it gets the weakest key that can do that (least privilege). With
Row Level Security on, that key can't read any table.

---

## Phase 0 exit checklist

- [ ] `uv --version`, `lk --version`, `supabase --version` all work
- [ ] `make check` passes locally
- [ ] Code is on GitHub (private) and the **CI** workflow is green
- [ ] `make keys` shows 7 × `OK`
- [ ] `supabase db push` applied the migration
- [ ] `make seed` loaded 300 clinics; you've read the data-quality report
- [ ] Keep-alive secrets are set (optional)

Next, read [PROJECT_MAP.md](PROJECT_MAP.md) for a tour of every folder and file.

When all boxes are ticked, Phase 0 is done and we can start Phase 1 (the
receptionist working in text, with real tools against this database).
