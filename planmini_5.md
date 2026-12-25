# Staging server on one Mac mini

## Goal
A basic server for testing our apps: one Mac mini, several containers, one public connection.
No account or signup is needed for the tunnel.

Staging only. No participant data, no production keys.

## Layout

```
Testers / Flutter app
        |  HTTPS
   OpenTunnel URL          (one connection, dials out, no router changes)
        |
   Caddy :8080             (single entry point)
        |-- /rest /auth /storage /functions /realtime  -> Supabase containers
        |-- /py/*                                      -> FastAPI (solver)
        |-- /app/*                                     -> Node app
        `-- anything else                              -> 404 (keeps Studio private)
```

Not included: standby machine, replication, public IP, VPN, Coolify.

## 1. Prepare the mini

```sh
brew install git colima docker docker-compose anomalyco/tap/opentunnel
# follow the note Homebrew prints so that `docker compose` finds the plugin
colima start --cpu 4 --memory 8 --disk 60     # adjust to the mini
brew services start colima
sudo pmset -a sleep 0 autorestart 1           # no sleep, restart after power cut
```

Colima runs Docker without an account.

## 2. Create the public URL

```sh
opentunnel route add 8080
```

Note the URL it prints. It is called `<URL>` below.
Back up `~/.local/share/opentunnel/`, which holds the tunnel's identity and keeps the URL the same.

## 3. Supabase

```sh
git clone --depth 1 --branch self-hosted/v0.8.7 https://github.com/supabase/supabase
mkdir supabase-project
cp -rf supabase/docker/. supabase-project
cd supabase-project && cp .env.example .env
printf 'ref=self-hosted/v0.8.7\n' > .supabase-version
docker compose pull
sh utils/generate-keys.sh --update-env
sh utils/add-new-auth-keys.sh --update-env
```

In `.env`:

```
SUPABASE_PUBLIC_URL=<URL>
API_EXTERNAL_URL=<URL>/auth/v1
SITE_URL=<URL>/app
DISABLE_SIGNUP=true
```

Then `sh run.sh start`. Create test users yourself in Studio at `http://localhost:8000`, on the mini only.

## 4. Our apps and the entry point

Put this in a separate folder, `apps/`, with the FastAPI code in `api/` and the Node code in `web/`, each with a Dockerfile.

`apps/compose.yml`

```yaml
services:
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports: ["127.0.0.1:8080:8080"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile:ro"]
    extra_hosts: ["host.docker.internal:host-gateway"]
  api:
    build: ./api          # listens on 8000 inside its container
    restart: unless-stopped
    env_file: ./api/.env
  web:
    build: ./web          # listens on 3000, built with base path /app
    restart: unless-stopped
    env_file: ./web/.env
```

`apps/Caddyfile`

```
:8080 {
	@supabase path /rest/v1/* /auth/v1/* /storage/v1/* /functions/v1/* /realtime/v1/* /graphql/v1/*
	handle @supabase {
		reverse_proxy host.docker.internal:8000
	}
	handle_path /py/* {
		reverse_proxy api:8000
	}
	handle /app* {
		reverse_proxy web:3000
	}
	handle {
		respond 404
	}
}
```

Start with `docker compose up -d --build`.

## 5. Point the Flutter app at it

- Supabase URL: `<URL>`
- Key: the publishable key from the new `.env`
- Solver API: `<URL>/py/`

## Rules
- Test data only.
- New keys, never copied from production.
- The URL is public. Keep row level security on, and have FastAPI check the Supabase login token.
- Secrets stay in `.env` files, out of git.
- If the mini is on the institute network, get IT's approval first.

## Done when
- [ ] Login, a database read, a file upload and a realtime update work from a phone on mobile data
- [ ] The solver answers on `<URL>/py/`
- [ ] Studio does not open through `<URL>`
- [ ] After a reboot, containers and tunnel come back on their own, with the same URL

## Not yet tested
- This setup as a whole has not been run.
- Supabase's Docker stack on Colima.
- Whether OpenTunnel restarts by itself after a reboot. If not, add a launchd job.
- Realtime (WebSockets) through the tunnel.
- OpenTunnel is young and pre-1.0, so its commands may change.
