# ADAM test server on Mac Mini 5

One mini runs self-hosted Supabase, the backend and workers, the dashboard and
Caddy. One OpenTunnel URL is the only way in from outside.

**Rules:** test data only. No production keys. Nothing goes to `main`. The URL
is for the team, not for participants or the public.

Settings are in `mini.env` (created from `mini.env.example` on first run).

## 0. Put the code on the mini

```sh
mkdir -p ~/adam && cd ~/adam
git clone --branch next-phase https://github.com/DataScienceSJRI/ADAM-Web.git
cd ADAM-Web && cp deploy/mini/hooks/pre-push .git/hooks/pre-push
```

The hook refuses pushes to `main`. To update later: `git pull`, then
`./deploy/mini/mini.sh up`.

Everything below runs **on the mini**, from `~/adam/ADAM-Web`. SSH is enough:
no screen or auto-login is needed. Install Homebrew first. To have Claude Code do the work,
point it at [handoff_for_machine_setup_agent.md](handoff_for_machine_setup_agent.md).

## 1. Prepare the machine

```sh
./deploy/mini/mini.sh host
```

This starts Colima now. Step 2 makes it start at boot.

## 2. Tunnel and restart test

```sh
./deploy/mini/mini.sh tunnel        # prints the URL and saves it
./deploy/mini/mini.sh boot          # starts both at boot; asks for sudo
```

Open the URL on your phone over mobile data: it should say `adam mini ok`.
Reboot the mini, wait two minutes without touching it, then:

```sh
./deploy/mini/mini.sh tunnel-check
```

`boot` installs `local.adam.colima` and `local.adam.tunnel` in
`/Library/LaunchDaemons`. They run as your user with nobody logged in, and log to
`~/adam/logs/`. Do not also use `brew services` or `opentunnel up`.

**Do not go on until this passes with the same URL.** The app is built with it.

Then back up the tunnel's identity and route names:

```sh
tar czf ~/adam/opentunnel-backup.tgz -C ~ .local/share/opentunnel .config/opentunnel
```

That file is a secret: whoever has it can answer on your URL.

## 3. Supabase

```sh
./deploy/mini/mini.sh supabase
```

## 4. Copy schema and reference data from production

Run this yourself; it asks for the production connection string:

```sh
./deploy/mini/mini.sh db-export
./deploy/mini/mini.sh db-import
```

Use this rather than a backup downloaded from the Supabase dashboard, which
contains participant data. The export takes the public schema (with row level
security), storage rules, and rows from the reference tables listed in
`mini.sh`. It prints which tables had rows exported: **read that list.**

A `supabase db dump` file does not include storage rules. `mini.sh up` adds the
one the app needs to upload meal photos (`storage_policies.sql`).

## 5. Start the apps and create test accounts

```sh
./deploy/mini/mini.sh up
./deploy/mini/mini.sh seed
./deploy/mini/mini.sh check
```

Passwords are written to `mini.env`. Sign in to the dashboard **as the admin**,
open `<URL>/onboarding?participant_id=TEST001` and finish it, so there is a meal
plan to see. (Signing in as the participant files the data under the wrong ID.)

## 6. Phone app

The app (`adam-fe`, branch `v2`) still has the production Supabase URL, key and
OneSignal ID written into the code. **It needs a small change before any test
build**, otherwise it talks to production. After that change, build an Android
APK with `API_BASE=<URL>/ADAM/api/` and the mini's Supabase URL and publishable
key.

The test build has the same app ID as the live app, so remove the live app from
the test phone first.

Expected until the `/api/v2` endpoints exist: swaps show no calories, food
search shows no calories, the "suits your diet" tag, pending photos by date and
the 14-day logging view are wrong or empty. Photos upload, but the AI reading
fails until ADS and OpenAI settings are filled in `mini.env`.

## Handy

**Studio** (never public). From your Mac, then open http://localhost:8800, user
`supabase`, password `DASHBOARD_PASSWORD` in `~/adam/supabase/.env` on the mini:

```sh
ssh -L 8800:127.0.0.1:8000 USER@MINI
```

**Logs:** `./deploy/mini/mini.sh logs backend` (or `plan-worker`, `dashboard`, `caddy`).

**Recipe pictures:** Caddy serves `~/adam/static` at `/static/`. The app asks for
`/static/VD/food_images_large/<Recipe_Code>.webp` (older builds ask for `.jpg`).
Pictures are not in git; copy them from your Mac, no restart needed:

```sh
rsync -av --include='*.webp' --include='*.jpg' --exclude='*' PICTURES/ USER@MINI:adam/static/VD/food_images_large/
```

**Start the database over** (deletes all test data):

```sh
docker compose -f docker-compose.yml -f deploy/mini/compose.override.yml down
(cd ~/adam/supabase && sh run.sh stop && docker volume rm supabase_db-data && sh run.sh start)
./deploy/mini/mini.sh db-import && ./deploy/mini/mini.sh up && ./deploy/mini/mini.sh seed
```

## Tested and not tested

Tested on another Arm Mac: both compose files resolve, the Caddy routing and
blocked paths, and export/import against a throwaway Postgres 17.

Not tested: `host`, `tunnel` and `supabase` on a real mini, the image builds,
the whole stack running together, and the export against your real schema.

## If the Colima image will not download

Some networks reset the download of Colima's VM image. Fetch the file named in
the error, and its `.sha512sum`, on another machine, copy both to
`~/adam/images`, check them with `shasum -a 512 -c`, then run
`colima start --disk-image <file>` with the sizes from `mini.sh host`, and
`mini.sh host` again.

## If the npm registry is blocked

`mini.sh up` uses `deploy/mini/npm-cache` when it holds a `_cacache` folder. On a
machine that can reach the registry, in a copy of `frontend/package.json` and
`package-lock.json`, run
`npm ci --cache ./cache --os=linux --cpu=arm64 --libc=musl --ignore-scripts`,
then copy `cache/_cacache` into that folder.
