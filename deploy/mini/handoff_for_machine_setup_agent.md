# Handoff: set up the ADAM test server on this Mac mini

For a coding agent running on Mac Mini 5. Read all of it before changing anything.
Written 2026-12-24.

## Goal

Make this Mac a self-contained test server for the ADAM study app, so the team
can try the new app version on a phone. One OpenTunnel URL is the only way in.

```
phone or browser
   | HTTPS
OpenTunnel URL
   |
Caddy :8080 (this Mac only)
   |-- /rest/v1  /auth/v1  /storage/v1   -> Supabase (self-hosted)
   |-- /ADAM/*                           -> FastAPI backend, workers, Redis
   `-- everything else                   -> Next.js dashboard
```

**Done when:** `mini.sh check` passes, the same URL and the whole stack come back
after a reboot, and the test participant has a generated meal plan.

**Not your job:** the mobile app, the `/api/v2` endpoints and the photo-reading
change.

## Rules

1. **Never commit to, merge into or push `main`.** Production deploys from it
   while a study is running. Work on `next-phase`.
2. **This repository is public.** Never put these in a commit, a commit message
   or anything else that gets pushed: passwords, keys, the tunnel URL, hostnames
   or IP addresses, database dumps, logs, `mini.env`, `.env`.
3. **Test data only.** You never need a production credential. The owner runs the
   one step that reads production. Do not ask them to give you the connection
   string or password.
4. **This server must not message anyone.** Do not configure OneSignal, WhatsApp
   (WAHA) or `CRON_SECRET`, and do not run the reminder, WhatsApp or watchdog
   workers.
5. **This Mac came out of a cluster.** Do not stop, delete or uninstall anything
   you did not install without the owner's agreement.
6. **Not for the public.** Do not open other ports, add tunnel routes or turn on
   sign-up.

## Things only the owner can do

Ask for one at a time, with the exact instruction, and wait.

- Install Homebrew (needs a password).
- Run the `sudo pmset` command that the `host` step prints.
- Run `mini.sh boot` (needs a password).
- Check the URL from a phone, and reboot the Mac.
- Run `db-export` (needs the production password).
- Onboard the test participant in the dashboard.

## How to work

- Plain SSH is enough. Colima and the tunnel start at boot (`mini.sh boot`), so
  no screen session or auto-login is needed.
- Keep a log at `~/adam/SETUP_LOG.md` (outside the repo). After each step write
  what you did, the result and what comes next. If the file exists, read it first
  and carry on from there. A reboot ends your session, so write the log before
  asking for one.
- Downloads and builds can outlast a command timeout. Run long steps in the
  background and wait for them.
- Run commands from `~/adam/ADAM-Web`. Read `deploy/mini/README.md` and
  `deploy/mini/mini.sh` first. Steps can be re-run, except `db-import`, which
  refuses a database that already has tables.

## Steps

### 0. Look before changing anything

Check the macOS version, chip, RAM, free disk, FileVault, listening ports, and
whatever is already running: Docker or Colima, `brew services`, items in
`~/Library/LaunchAgents` and `/Library/LaunchDaemons`.

Report to the owner. Stop and ask if ports 8000, 8080, 5432 or 6543 are taken,
if old cluster services are still running, or if less than 30 GB of disk is free.

### 1. Repository

Confirm the branch is `next-phase`, then install the hook that blocks pushes to
`main`:

```sh
cp deploy/mini/hooks/pre-push .git/hooks/pre-push
```

### 2. Machine

```sh
./deploy/mini/mini.sh host
```

Then have the owner run the `pmset` command.
**Done when** `docker info` works.

### 3. Tunnel and restart test

```sh
./deploy/mini/mini.sh tunnel
```

Then the owner runs this in their own terminal, so that Colima and the tunnel
start at boot:

```sh
./deploy/mini/mini.sh boot
```

The owner opens the URL on a phone over mobile data; it must show
`adam mini ok`. Write the log, then ask them to reboot, wait two minutes and
start you again. After that:

```sh
./deploy/mini/mini.sh tunnel-check
```

**Hard stop: do not continue until this passes with the same URL.** The app is
built with that URL. If it fails, look at `opentunnel status`, `colima status`,
`~/adam/logs/` and `sudo launchctl print system/local.adam.tunnel`.

Once it passes, back up the tunnel identity and tell the owner the file is a
secret:

```sh
tar czf ~/adam/opentunnel-backup.tgz -C ~ .local/share/opentunnel .config/opentunnel
```

### 4. Supabase

```sh
./deploy/mini/mini.sh supabase
```

**Done when** every container is healthy (`sh run.sh status` in
`~/adam/supabase`), `http://127.0.0.1:8000/auth/v1/.well-known/jwks.json`
mentions `ES256`, and ports 8000, 5432 and 6543 listen on `127.0.0.1` only.

### 5. Schema and reference data

Ask the owner to run this in their own terminal. It asks for the connection
string (Supabase dashboard > Connect > Session pooler) with typing hidden.

```sh
cd ~/adam/ADAM-Web && ./deploy/mini/mini.sh db-export
```

Then check which tables had rows exported:

```sh
grep '^COPY ' deploy/mini/dump/02_reference.sql | cut -d'(' -f1
```

Every one must be in `REF_TABLES` in `mini.sh`. If any other table appears, stop
and tell the owner: it may hold participant data. Then:

```sh
./deploy/mini/mini.sh db-import
```

Expect 0 errors. Investigate any that appear.

### 6. Apps and test accounts

```sh
./deploy/mini/mini.sh up
./deploy/mini/mini.sh seed
./deploy/mini/mini.sh check
```

Then ask the owner to sign in to the dashboard at the URL **as the admin** (email
and password in `deploy/mini/mini.env`), open
`<URL>/onboarding?participant_id=TEST001` and finish it. Signing in as the
participant does not work: participants have no dashboard, and onboarding would
file the data under the wrong ID.

Watch `./deploy/mini/mini.sh logs plan-worker` until the plan job finishes. Fix
it if it fails.

### 7. Restart test of the whole stack

Write the log, ask for a reboot, and after it run `./deploy/mini/mini.sh check`
without starting anything by hand.

### 8. Report to the owner

- The URL.
- `SUPABASE_PUBLISHABLE_KEY` from `~/adam/supabase/.env` (safe for the app build).
- The test participant ID, and where its password is. Do not print passwords.
- The output of `check`.
- Which commits you made and what still fails.

The owner needs the URL and key to build the app on another machine.

## What has and has not been tested

This has never run on a mini. Tested on another Arm Mac only: both compose files
resolve, the Caddy routing, Supabase key generation, and export and import against
a throwaway database. **Not tested:** `host`, `tunnel`, Supabase on Colima, the
image builds, the whole stack together, and the export against the real schema.
Expect to fix things.

## Worth knowing

- The backend is served under `/ADAM` (`ROOT_PATH`), the dashboard at the root.
- The backend uses the legacy `service_role` key on purpose: the pinned Supabase
  library rejects `sb_secret_` keys. Do not upgrade it.
- The database and uploaded files live in Docker volumes, not Mac folders. Keep
  it that way.
- Tunnel state is in `~/.local/share/opentunnel` and `~/.config/opentunnel`.
- App containers need both compose files, from the repo root:
  `docker compose -f docker-compose.yml -f deploy/mini/compose.override.yml ...`
- Photo recognition stays off until ADS and OpenAI settings are in `mini.env`.
  Uploads are saved; the AI reading fails. That is expected.

## Fixing problems

You may change files under `deploy/mini/`. If a fix needs a change in `backend/`,
`frontend/` or the database schema, stop and ask the owner.

Commit fixes to `next-phase`, saying what failed and why. Push only if the owner
has signed this Mac in to GitHub: `git pull --rebase` first, never force-push.
Otherwise tell the owner which commits are waiting.
