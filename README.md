# SEO_project
# RankSEO
deployed link: https://rankseo-app.onrender.com/
A small SaaS for two jobs:

- **AI visibility.** Ask an AI assistant the questions your buyers ask, then measure how often it names your brand, where in the answer, whether it cites your domain, which competitors it names instead, and which sites it relied on.
- **Keyword research.** Turn a seed phrase into classified keywords (intent, funnel stage, type), grouped so each suggested page has exactly one primary keyword and no two pages compete.

Flask + SQLite on the backend, a no-build vanilla JS frontend, one Docker image.

## What is real and what is not

| Part | Behaviour |
| --- | --- |
| Keyword research | Always real. A rules engine expands, classifies and clusters keywords. With an API key it also asks Claude for conversational queries, related terms and content ideas, then merges them in. |
| AI visibility with `ANTHROPIC_API_KEY` | Real. Each question goes to the Anthropic Messages API with the web search tool on, and mentions, positions and citations are measured from the actual answer and its cited sources. |
| AI visibility without a key | **Demo mode.** Answers are simulated, labelled "Simulated" on every screen, in the report and in the CSV. Use it to demo the product, never to report results. |
| Search volume / keyword difficulty | **Not provided.** `competition` is a heuristic from query length and intent, labelled as such. Plug in a keyword data provider if you need volumes. |

Two honest caveats about the measurements: LLM answers vary between runs, so rates are a sample of the questions you ran, not a ranking. Questions that contain your brand name are shown but excluded from mention rate, share of voice and gaps, because they always mention you.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -c "from app import create_app; create_app().run(port=5000)"
# open http://localhost:5000  (demo mode unless ANTHROPIC_API_KEY is set)
```

With live checks: `export ANTHROPIC_API_KEY=sk-ant-...` before starting.

## Tests

```bash
python -m unittest discover -s tests -v
```

28 tests cover auth, rate limiting, ownership isolation, quotas, intent rules, clustering (no keyword in two clusters, no shared URLs), mention/position/citation analysis, branded-question exclusion, the live path against a mocked Anthropic API, provider failures, CSV formula neutralising, and production config checks.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `production` requires a strong `SECRET_KEY` and turns on secure cookies and HSTS. |
| `SECRET_KEY` | none | At least 32 characters in production. Signs session cookies. |
| `DATABASE_PATH` | `data/rankseo.db` | SQLite file. Put it on a persistent volume. |
| `ANTHROPIC_API_KEY` | empty | Enables live mode. |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Model used for answers and keyword ideas. |
| `ENABLE_WEB_SEARCH` | `true` | Lets the assistant search the web, which is what produces citations. |
| `LLM_MODE` | `auto` | `auto`, `live` (fail to start without a key) or `demo` (never call the API). |
| `MAX_REPORTS_PER_DAY` | `25` | Per-user cap. Each live visibility report makes up to `MAX_PROMPTS` API calls, so this is your cost control. |
| `MAX_PROMPTS` | `12` | Questions per visibility report. |
| `ALLOW_SIGNUP` | `true` | Set `false` once your users have accounts. |
| `TRUST_PROXY_HOPS` | `0` | Number of reverse proxies in front (Caddy or Nginx = 1). |
| `TRUST_CF_HEADER` | `false` | Use `CF-Connecting-IP` for login rate limiting. Only enable behind Cloudflare's proxy. |

## Deploy

All three options expect a domain you control. After any of them, check `https://YOUR_DOMAIN/api/health`; it returns `{"status":"ok","llm":"live"}` (or `demo`).

### A. Docker Compose with Caddy (any VPS with Docker)

```bash
cp .env.example .env     # set SECRET_KEY, DOMAIN, ACME_EMAIL, and ANTHROPIC_API_KEY if you want live mode
docker compose up -d --build
```

Caddy gets and renews the HTTPS certificate on its own. Point the domain's A record at the server first. Data lives in the `rankseo-data` volume; back it up with `docker run --rm -v rankseo_rankseo-data:/data -v $PWD:/out alpine tar czf /out/rankseo-data.tgz /data`.

### B. Ubuntu 24.04 VPS without Docker (Nginx + systemd + Let's Encrypt)

This matches the DigitalOcean + Nginx setup in your milestone report.

```bash
scp -r rankseo root@YOUR_SERVER_IP:/root/
ssh root@YOUR_SERVER_IP
cd rankseo
DOMAIN=example.com EMAIL=you@example.com ANTHROPIC_API_KEY=sk-ant-... bash deploy/vps-setup.sh
```

The script installs Nginx and certbot, creates a `rankseo` system user, a virtualenv and a systemd service, writes `/etc/rankseo.env` with a random `SECRET_KEY`, opens only SSH and HTTP(S) in `ufw`, and requests the certificate. To change settings later, edit `/etc/rankseo.env` and run `systemctl restart rankseo`.

### C. Render

Connect the repo and use `render.yaml`. Set `ANTHROPIC_API_KEY` in the dashboard. The persistent disk requires a paid instance; without it the database resets on every deploy.

### Cloudflare in front

1. Add an `A` record for `@` (and `www`) to your server IP, proxied.
2. SSL/TLS mode: **Full (strict)**. Caddy and certbot both give the origin a valid certificate. If certificate issuance fails while the record is proxied, switch the record to DNS-only, issue, then re-enable the proxy.
3. Set `TRUST_CF_HEADER=true` so login rate limiting sees the visitor's IP rather than Cloudflare's.
4. Optionally restrict ports 80/443 on the server to [Cloudflare's IP ranges](https://www.cloudflare.com/ips/).

The app serves `/` and static assets itself, so no extra caching rules are needed.

### Operating notes

- **One gunicorn worker.** Reports run on an in-process thread pool and are tracked in SQLite. Several workers would race when marking interrupted jobs at startup. Scale up the machine, not the worker count. For more than one server, move jobs to a queue and the database to Postgres.
- **Restarts.** A report running during a restart is marked Failed with a clear message; the user reruns it.
- **Cost.** Live visibility reports use web search. Watch the first few runs in the Anthropic console, then tune `MAX_REPORTS_PER_DAY` and `MAX_PROMPTS`.
- **Backups.** Copy the SQLite file (`sqlite3 rankseo.db ".backup backup.db"` is safe while running).

## Security

Passwords hashed with scrypt (Werkzeug); sessions are signed, `HttpOnly`, `SameSite=Lax` cookies; every write needs an `X-Requested-With` header that browsers cannot send cross-site; login attempts are rate limited per IP and email; all model text is rendered as text nodes, never HTML; source links are limited to `http(s)`; a strict Content-Security-Policy is set; CSV exports neutralise formula injection; reports are scoped to their owner.

## Layout

```
app/            Flask app: config, db, auth, llm client, keywords, visibility, jobs, routes
app/static/     index.html, styles.css, app.js (no build step)
tests/          unit and API tests
deploy/         Caddyfile, Nginx, systemd unit, VPS setup script
Dockerfile, docker-compose.yml, render.yaml, .env.example
```

