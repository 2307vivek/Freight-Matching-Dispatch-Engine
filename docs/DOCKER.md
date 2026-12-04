# Running the stack with Docker

The repository ships a production-style Compose stack: PostgreSQL, Redis, a
Gunicorn web container, a Celery worker, and Celery beat. It is intended for
local demonstrations and review, not as a hardened production deployment.

Docker is optional. The native `uv` setup in the main README still works.

## What gets built

| Service | Image | Role |
| --- | --- | --- |
| `db` | `postgres:17-alpine` | Source of truth; named `pgdata` volume |
| `redis` | `redis:8-alpine` | Cache, Celery broker, Celery result backend |
| `migrate` | project image | One-shot `manage.py migrate`, exits before the app starts |
| `web` | project image | Collects static files, then Gunicorn on port `8000` |
| `worker` | project image | Celery worker for optimization and maintenance tasks |
| `beat` | project image | Celery beat scheduler (one instance only) |

The application image is multi-stage: `uv sync --frozen --no-dev` builds the
virtualenv, then a slim runtime image runs as the non-root `app` user. Static
files are served by WhiteNoise, so there is no nginx container.

## Prerequisites

- Docker Desktop or Docker Engine with Compose v2
- On Windows, Docker Desktop with the WSL 2 backend

## Quickstart

```bash
# 1. Create the container environment file
cp .env.docker.example .env.docker

# 2. Replace DJANGO_SECRET_KEY in .env.docker with a long random value
#    (and change POSTGRES_PASSWORD if you want)

# 3. Build and start everything
docker compose --env-file .env.docker up --build -d

# 4. Load the demo marketplace once
docker compose --env-file .env.docker run --rm web \
  python manage.py seed_demo --reset
```

Open:

- Swagger UI: <http://localhost:8000/api/docs/>
- Health: <http://localhost:8000/healthz>
- Readiness: <http://localhost:8000/readyz>
- Admin: <http://localhost:8000/admin/> (`demo@example.com` / `demo12345`)

Seeding is deliberately manual. `up` never overwrites existing data.

## How startup works

```text
db (healthy) ─┐
redis (healthy) ─┴─► migrate ──┬─► web (collectstatic + gunicorn)
                               ├─► worker
                               └─► beat
```

- `migrate` uses `condition: service_completed_successfully`; the other
  application services wait for it.
- `web` runs `collectstatic` on every start and then `exec`s Gunicorn.
- `web` healthchecks `/readyz`, which checks both PostgreSQL and Redis.
- `db` and `redis` are not published to the host by default.

## Environment

`.env.docker` is used twice:

1. Compose reads it for `${POSTGRES_*}` and `${WEB_PORT}` substitution when you
   pass `--env-file .env.docker`.
2. Application containers receive it through `env_file`.

Keep `DATABASE_URL` in sync with `POSTGRES_*`. Service hostnames inside the
network are `db` and `redis`, not `localhost`.

For a local HTTP demo the example file disables SSL redirect and secure cookies.
If you put a TLS-terminating proxy in front of the stack, remove those three
overrides so `config/settings/prod.py` falls back to its secure defaults, and add
your public origin to `DJANGO_CSRF_TRUSTED_ORIGINS`.

## Common commands

```bash
# Status and logs
docker compose --env-file .env.docker ps
docker compose --env-file .env.docker logs -f web worker beat

# Run a management command
docker compose --env-file .env.docker exec web python manage.py shell
docker compose --env-file .env.docker exec web python manage.py createsuperuser

# Open psql inside the database container
docker compose --env-file .env.docker exec db psql -U freight -d freight_match

# Re-run migrations manually
docker compose --env-file .env.docker run --rm migrate

# Re-seed the demo data
docker compose --env-file .env.docker run --rm web \
  python manage.py seed_demo --reset

# Restart one service after a rebuild
docker compose --env-file .env.docker up --build -d web

# Stop, keeping data
docker compose --env-file .env.docker down

# Stop and delete the Postgres/Redis volumes
docker compose --env-file .env.docker down -v
```

If port `8000` is already in use, set `WEB_PORT=8010` in `.env.docker` and
restart; the container still listens on `8000` internally.

## Verifying a build

```bash
docker compose --env-file .env.docker config   # interpolate and validate YAML
docker compose --env-file .env.docker build
docker compose --env-file .env.docker up -d
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz
docker compose --env-file .env.docker logs worker
```

A successful readiness response looks like:

```json
{"status": "ok", "checks": {"database": "ok", "cache": "ok"}}
```

## Production notes and limits

This stack is a reviewable local deployment, not a turnkey production system.

- **TLS:** terminate TLS at a reverse proxy or load balancer and keep the secure
  cookie/redirect defaults enabled.
- **Secrets:** `.env.docker` is gitignored. In a real deployment, inject secrets
  through Docker secrets, a cloud secret manager, or your orchestrator.
- **Managed data services:** use managed PostgreSQL and Redis for backups,
  failover, and patching. The named volumes here are single-host only.
- **Migrations:** the one-shot `migrate` service is safe for this single-host
  stack. In a multi-host deployment, run migrations once as a release step
  rather than from every replica.
- **Beat:** run exactly one beat scheduler. Multiple beat containers duplicate
  periodic tasks.
- **Scaling:** `web` and `worker` can be scaled independently. The recommendation
  cache uses a global epoch, so invalidation is correct across replicas.
- **Seeding:** never run `seed_demo --reset` against data you care about.
- **Images:** pin the Postgres/Redis/uv tags (or digests) if you need
  reproducible rebuilds.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `env file .../.env.docker not found` | `cp .env.docker.example .env.docker` |
| `password authentication failed for user "freight"` | The volume was created with different credentials. Run `down -v` and start again. |
| Port `8000` already allocated | Set `WEB_PORT=8010` in `.env.docker`. |
| `redis:8-alpine` cannot be pulled | Change the image to `redis:7-alpine`; the client code is compatible. |
| `web` is unhealthy | Check `docker compose ... logs web`; confirm `migrate` succeeded and `/readyz` can reach `db` and `redis`. |
| Build fails at `uv sync --frozen` | `uv.lock` is out of date on the host. Run `uv lock`, commit it, and rebuild. |
| Apple Silicon build is slow or fails on SciPy | Try the native arm64 build first; if a wheel is missing, build with `--platform linux/amd64` (slower under emulation). |
| `docker compose` warns about the `version` key | There is no `version` key in `compose.yaml`; upgrade Compose v2. |

## What is intentionally missing

- No nginx/Traefik service: WhiteNoise serves static files for this single-host
  demo. Put a reverse proxy in front for TLS, compression, and rate limiting.
- No HTTPS certificates: that belongs to the hosting environment.
- No CI/CD pipeline: build and run the commands above locally or from your
  platform's deploy job.
