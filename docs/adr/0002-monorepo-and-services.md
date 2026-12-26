# ADR-0002 Monorepo and services
Layout follows ARCHITECTURE.md. `services/worker` depends on the `stratum` package in `services/api`, so domain code exists once.

Containers: `proxy` (Caddy, serves the web build and `/api`), `api`, `worker` (CPU queues), `worker-gpu`, `scheduler`, `converter` (no network route out, handles untrusted files), `clamav`, `db`, `redis`. Only `proxy` publishes a port, bound to 127.0.0.1 by default for Tailscale Serve.

SQLAlchemy is used synchronously with psycopg 3. FastAPI runs sync endpoints in a thread pool; a personal application has no concurrency need that would justify async complexity.
