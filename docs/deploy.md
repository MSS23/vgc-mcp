# Deployment Guide

Comprehensive guide for deploying the VGC MCP Server on various platforms.

The existing HTTP process serves `/share` and the published `/example`
snapshot. Neither route needs a database, background job or additional
service. Check both routes after deployment alongside `/health` and `/mcp`.

## Table of Contents

- [Deployment Options Overview](#deployment-options-overview)
- [Local Deployment (stdio)](#local-deployment-stdio)
- [Docker Deployment](#docker-deployment)
- [Fly.io Deployment](#flyio-deployment)
- [Render Deployment](#render-deployment)
- [Self-Hosted HTTP Server](#self-hosted-http-server)
- [Health Checks & Monitoring](#health-checks--monitoring)
- [Scaling Considerations](#scaling-considerations)

---

## Deployment Options Overview

| Option | Use Case | Difficulty | Cost |
|--------|----------|------------|------|
| **Local (stdio)** | End users, development | Easy | Free |
| **Docker** | Containerized deployment | Medium | Hosting costs |
| **Fly.io** | Production, auto-scaling | Medium | ~$5-20/month |
| **Render** | Quick deployment, simple setup | Easy | Free tier available |
| **Self-hosted** | Full control, on-premises | Hard | Infrastructure costs |

### When to Use Each Option

- **Local**: Best for individual users, fastest performance, works on free Claude Desktop
- **Docker**: Best for reproducible deployments, multi-environment consistency
- **Fly.io**: Best for production, auto-scaling, global distribution
- **Render**: Best for quick prototyping, free tier for testing
- **Self-hosted**: Best for organizations with existing infrastructure, compliance requirements

---

## Local Deployment (stdio)

**For end users** - See the [user guide](user-guide.md#connect-2-minutes) for step-by-step setup.

**Quick Setup:**

```bash
# Install
pip install -e .

# Add to Claude Desktop config
# Windows: %APPDATA%\Claude\claude_desktop_config.json
# Mac: ~/Library/Application Support/Claude/claude_desktop_config.json
{
  "mcpServers": {
    "vgc": {
      "command": "python",
      "args": ["-m", "vgc_mcp"]
    }
  }
}

# Restart Claude Desktop
```

**Advantages:**
- ✅ Free (works on free Claude Desktop)
- ✅ Fast (no network latency)
- ✅ Private (data stays local)

**Disadvantages:**
- ❌ Requires Python installation
- ❌ Manual updates

---

## Docker Deployment

### Prerequisites

- Docker installed: https://docs.docker.com/get-docker/
- Docker Compose (included with Docker Desktop)

### Using the Provided Dockerfile

**Build the image:**

```bash
docker build -t vgc-mcp .
```

**Run the container:**

```bash
docker run -p 8000:8000 vgc-mcp
```

**With environment variables:**

```bash
docker run -p 8000:8000 \
  -e PORT=8000 \
  -e LOG_LEVEL=info \
  vgc-mcp
```

### Using Docker Compose

**docker-compose.yml:**

```yaml
version: '3.8'

services:
  vgc-mcp:
    build: .
    ports:
      - "8000:8000"
    environment:
      - PORT=8000
      - LOG_LEVEL=info
    volumes:
      - cache-data:/app/data/cache
    restart: unless-stopped

volumes:
  cache-data:
```

**Start the service:**

```bash
docker-compose up -d
```

**View logs:**

```bash
docker-compose logs -f vgc-mcp
```

**Stop the service:**

```bash
docker-compose down
```

### Cache Persistence

**Important**: Mount a volume for cache persistence to avoid re-fetching API data:

```bash
docker run -p 8000:8000 \
  -v vgc-cache:/app/data/cache \
  vgc-mcp
```

Without volume mounts, cache is lost when container restarts.

### Multi-Stage Build (Production)

**Optimized Dockerfile:**

```dockerfile
# Build stage
FROM python:3.11-slim as builder

WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir build && \
    python -m build

# Runtime stage
FROM python:3.11-slim

WORKDIR /app
COPY --from=builder /app/dist/*.whl .
RUN pip install --no-cache-dir "uvicorn>=0.30.0" "starlette>=0.38.0" && \
    pip install --no-cache-dir ./*.whl

CMD ["vgc-mcp-http"]
```

**Build:**

```bash
docker build -t vgc-mcp:prod -f Dockerfile.prod .
```

---

## Fly.io Deployment

### Prerequisites

- Fly.io account: https://fly.io/app/sign-up
- Fly CLI installed: https://fly.io/docs/hands-on/install-flyctl/

### Setup

1. **Login to Fly.io:**

   ```bash
   flyctl auth login
   ```

2. **Create app (if not using provided fly.toml):**

   ```bash
   flyctl launch
   ```

   Or use the provided `fly.toml`:

   ```toml
   # fly.toml
   app = "vgc-mcp"
   primary_region = "sjc"

   [build]
     dockerfile = "Dockerfile"

   [http_service]
     internal_port = 8000
     force_https = true
     auto_stop_machines = true
     auto_start_machines = true
     min_machines_running = 0

   [[vm]]
     cpu_kind = "shared"
     cpus = 1
     memory_mb = 1024
   ```

3. **Deploy:**

   ```bash
   flyctl deploy
   ```

4. **Get your app URL:**

   ```bash
   flyctl info
   ```

   Your MCP endpoint will be: `https://YOUR_APP.fly.dev/mcp`

### Configure Claude Desktop

```json
{
  "mcpServers": {
    "vgc": {
      "url": "https://YOUR_APP.fly.dev/mcp"
    }
  }
}
```

### Scaling

**Scale up:**

```bash
flyctl scale count 2  # Run 2 instances
flyctl scale vm shared-cpu-2x  # Upgrade to 2 CPU cores
flyctl scale memory 2048  # Increase to 2GB RAM
```

**Auto-scaling** is configured in fly.toml:

```toml
[http_service]
  auto_stop_machines = true  # Stop when idle
  auto_start_machines = true  # Start on request
  min_machines_running = 0  # Cost optimization
```

### Monitoring

**View logs:**

```bash
flyctl logs
```

**Check status:**

```bash
flyctl status
```

**View metrics:**

```bash
flyctl dashboard
```

### Custom Domain

```bash
flyctl certs add yourdomain.com
flyctl certs show yourdomain.com
```

Add DNS records as instructed, then:

```json
{
  "mcpServers": {
    "vgc": {
      "url": "https://yourdomain.com/mcp"
    }
  }
}
```

---

## Render Deployment

### Prerequisites

- Render account: https://render.com/
- GitHub repository

### One-Click Deploy

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy)

### Manual Setup

1. **Create new Web Service** on Render dashboard

2. **Configure service:**
   - Name: `vgc-mcp`
   - Environment: `Python 3`
   - Build Command: `python -m pip install -e ".[remote]"`
   - Start Command: `vgc-mcp-http`

3. **Set environment variables:**
   - Render supplies `PORT` automatically; do not hardcode it.
   - Optional: `VGC_MCP_API_KEY` to require bearer authentication.
   - Optional: `VGC_MCP_RATE_LIMIT` and `VGC_MCP_RATE_WINDOW` for per-IP limits.
   - Optional: `VGC_MCP_PROFILE=full` to serve every tool at `/mcp` instead of
     the 44-tool core profile. `/mcp/full` always serves every tool.
   - Optional: `VGC_MCP_TRUSTED_PROXY_HOPS` (default 1) — how many proxies
     append to `X-Forwarded-For`. The limiter keys on that hop, never the
     client-supplied leftmost entry.

4. **Deploy**

### Using render.yaml

**render.yaml:**

```yaml
services:
  - type: web
    name: vgc-mcp
    runtime: python
    plan: free
    branch: main
    buildCommand: python -m pip install -e ".[remote]"
    startCommand: vgc-mcp-http
    healthCheckPath: /health
    envVars:
      - key: PYTHON_VERSION
        value: "3.12"
    autoDeployTrigger: off
```

Push to GitHub, then connect repository in Render dashboard.

### Manual deploys

`autoDeployTrigger: off` means a Git push never deploys. Start a deploy of `main`
from the Render dashboard, only on the owner's explicit yes. Then confirm the live revision and tool surface:

```bash
python scripts/verify_production.py --expected-sha "$(git rev-parse origin/main)"
```

See [ci-cd.md](ci-cd.md) for the full pipeline.

### Get Your URL

After deployment, Render provides URL: `https://vgc-mcp.onrender.com`

MCP endpoints: `https://vgc-mcp.onrender.com/mcp` (core profile) and
`https://vgc-mcp.onrender.com/mcp/full` (every tool). `/health` reports
`profile`, `tools` (served at `/mcp`) and `tools_total`.

### Staying awake on the free tier

Render's free plan sleeps after 15 minutes without traffic, and waking takes
20-60 seconds. The repo used to keep it awake with a GitHub Actions workflow
(`keep-alive.yml`). That workflow was removed to cut Actions minutes, so the
free service now sleeps when idle and the first request after a pause is slow.

To keep it awake, point an external 5-minute monitor at
`https://vgc-mcp.onrender.com/health` (see [Uptime Monitoring](#uptime-monitoring)).
One always-on free service uses ~744 of the 750 free instance-hours a month,
so keep only one free service on the account. A paid plan (`plan: starter`)
never sleeps.

Sleeping also ends every MCP session: sessions live in the process's memory,
so after a spin-down or a redeploy a client's cached `Mcp-Session-Id` is
unknown. The server no longer answers those requests with 404 (unknown id) or
400 (no id). `SessionTolerantMCP` (`src/vgc_mcp/http_middleware.py`) serves
them through a stateless session manager and logs one line per request:
`session-rescue reason=missing|unknown method=<method> ua=<user agent>`. A
rescued request has no session state (team, builds, session regulation), so
the client should re-initialize; an `initialize` sent with a stale id opens a
fresh session. A tool that asks for the team, build or battle state on a
rescued request gets a `session_lost` error (reconnect and import the team
again, or use a tool that takes the paste, such as `prepare_team`) instead of
a fresh empty team: the session registry refuses the lookup and
`guard_session_lost` turns it into the error. Tools that take everything in
their arguments still answer. `/stats` counts `session_lost` under
`error_types`. `/health` reports `started_at` and `uptime_seconds`, so a cold
start is visible from a plain GET. A cold start still stalls the first
request for 12-60 seconds until the plan changes or a pinger keeps the
instance awake.

The `Wake Render` workflow (`.github/workflows/wake.yml`) GETs `/health` at
06:40 and 06:55 UTC, with retries, so the instance is up before the morning;
an external pinger (cron-job.org) keeps it warm for the rest of the day.

Clients that try the MCP 2026-07-28 `server/discover` probe (one JSON-RPC
2.0 request with a string or integer id) get JSON-RPC -32601 with the supported protocol versions (`LegacyDiscoverMiddleware` in
`http_middleware.py`), so they fall back to `initialize` at once. Each probe
logs `discover-legacy ua=<user agent>`.

### Troubleshooting a Render deploy

Run Render's exact commands locally first:

```bash
python -m pip install -e ".[remote]"
vgc-mcp-http
curl http://localhost:8000/health
```

| Log error | Fix |
|-----------|-----|
| `ModuleNotFoundError` | Add the dependency to `pyproject.toml` |
| `vgc-mcp-http: command not found` | The build step failed; read the build log |
| Port binding failed | Read `PORT` from the environment; never hardcode it |
| Health check fails | `/health` must answer 200 within Render's timeout |

To roll back, pick the last good deploy in the Render dashboard and choose
**Rollback**.

---

## Self-Hosted HTTP Server

### Prerequisites

- Linux server (Ubuntu 22.04+ recommended)
- Python 3.11+
- Nginx (for reverse proxy)
- Certbot (for SSL certificates)

### Installation

1. **Install dependencies:**

   ```bash
   sudo apt update
   sudo apt install python3.11 python3.11-venv nginx certbot python3-certbot-nginx
   ```

2. **Clone repository:**

   ```bash
   cd /opt
   sudo git clone https://github.com/MSS23/vgc-mcp.git
   cd vgc-mcp
   ```

3. **Create virtual environment:**

   ```bash
   sudo python3.11 -m venv venv
   sudo venv/bin/pip install -e ".[remote]"
   ```

4. **Create systemd service:**

   **/etc/systemd/system/vgc-mcp.service:**

   ```ini
   [Unit]
   Description=VGC MCP Server
   After=network.target

   [Service]
   Type=simple
   User=www-data
   WorkingDirectory=/opt/vgc-mcp
   Environment="PATH=/opt/vgc-mcp/venv/bin"
   ExecStart=/opt/vgc-mcp/venv/bin/vgc-mcp-http
   Restart=always
   RestartSec=10

   [Install]
   WantedBy=multi-user.target
   ```

5. **Start service:**

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable vgc-mcp
   sudo systemctl start vgc-mcp
   ```

6. **Check status:**

   ```bash
   sudo systemctl status vgc-mcp
   ```

### Nginx Reverse Proxy

**/etc/nginx/sites-available/vgc-mcp:**

```nginx
server {
    listen 80;
    server_name vgc.yourdomain.com;

    location / {
        proxy_pass http://localhost:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # SSE-specific headers
        proxy_buffering off;
        proxy_cache off;
        proxy_set_header Connection '';
        chunked_transfer_encoding off;
    }
}
```

**Enable site:**

```bash
sudo ln -s /etc/nginx/sites-available/vgc-mcp /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

### SSL/TLS with Let's Encrypt

```bash
sudo certbot --nginx -d vgc.yourdomain.com
```

Certbot will automatically:
- Obtain SSL certificate
- Update Nginx config
- Set up auto-renewal

**Test renewal:**

```bash
sudo certbot renew --dry-run
```

### Performance Tuning

**Run multiple workers (Uvicorn):**

```bash
uvicorn --factory vgc_mcp.server:create_http_app --host 0.0.0.0 --port 8000 --workers 4
```

**Update systemd service:**

```ini
ExecStart=/opt/vgc-mcp/venv/bin/uvicorn --factory vgc_mcp.server:create_http_app --host 0.0.0.0 --port 8000 --workers 4
```

**Nginx worker processes:**

```nginx
# /etc/nginx/nginx.conf
worker_processes auto;
worker_connections 1024;
```

---

## Health Checks & Monitoring

### Health Endpoint

All HTTP deployments expose a health check endpoint:

```bash
curl https://your-server.com/health
```

**Response:**

```json
{
  "status": "healthy",
  "service": "vgc-mcp",
  "tool_modules": 53,
  "tools": 216,
  "active_sessions": 0
}
```

### Usage stats endpoint

`GET /stats` returns per-tool `calls`, `errors`, `error_types`, `stale_data`,
`p50_ms` and `p95_ms` plus totals by profile, since the last start:

```json
{"since": "2026-12-14T13:20:47Z", "uptime_seconds": 1,
 "note": "in-memory since last start; resets on Render spin-down",
 "tools": {"get_pokemon_stats": {"calls": 1, "errors": 0, "error_types": {}, "stale_data": 0, "p50_ms": 86, "p95_ms": 86}},
 "totals": {"calls": 1, "errors": 0, "stale_data": 0, "tools_used": 1, "by_profile": {"core": 1}, "p50_ms": 86, "p95_ms": 86}}
```

Three things to watch:

- **Failed calculations**: `errors` and `error_types` (counts by error code,
  such as `pokemon_not_found` or `ValidationError`; a free-text error is
  counted as `error`, never named).
- **Outdated usage data**: `stale_data` counts answers built on an older
  regulation's Smogon file or on a cached Limitless snapshot whose refresh
  failed. It is expected while a new regulation has no Smogon file yet. It reads the
  result's `data_source` flags, so an answer that names its source only in
  prose is not counted.
- **Unavailable sprites**: the player's browser loads sprites, so the server
  cannot count misses. `python scripts/check_sprites.py` walks the card's
  fallback chain for every species and Mega legal today and exits 1 when one
  has no image. The wake workflow runs it on Mondays.

It is in memory only (percentiles over each tool's last 1000 calls) and resets
on spin-down or redeploy. When `VGC_MCP_API_KEY` is set it needs the bearer
token like every other non-health route, and it is rate limited.

Every tool call on the HTTP server also writes one JSON line to stdout (search
Render logs for `"event": "tool_call"`):

```json
{"event": "tool_call", "tool": "get_pokemon_stats", "profile": "core", "ms": 86, "ok": true, "error_type": null, "result_bytes": 1318, "stale_data": false}
```

The line has no arguments, results, session ids, IPs or user agents. An
unknown tool name is logged as `<unknown>`. The stdio server is never
instrumented, because its stdout carries the protocol.

### Uptime Monitoring

**UptimeRobot (free):**

1. Go to https://uptimerobot.com/
2. Add new monitor:
   - Type: HTTP(S)
   - URL: `https://your-server.com/health`
   - Interval: 5 minutes
3. Configure alerts (email, Slack, etc.)

**Healthchecks.io:**

```bash
# Add to cron or systemd timer
curl https://hc-ping.com/YOUR-UUID-HERE
```

### Logging

**Fly.io:**

```bash
flyctl logs --tail
```

**Render:**

View logs in Render dashboard

**Self-hosted (systemd):**

```bash
sudo journalctl -u vgc-mcp -f
```

**Self-hosted (file):**

```python
# Update logging config
import logging

logging.basicConfig(
    filename='/var/log/vgc-mcp.log',
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
```

### Error Alerting

**Sentry (error tracking):**

```bash
pip install sentry-sdk
```

```python
# server.py
import sentry_sdk

sentry_sdk.init(
    dsn="YOUR_SENTRY_DSN",
    traces_sample_rate=0.1
)
```

---

## Scaling Considerations

### Cache Persistence

**Problem**: Each instance has its own cache, leading to redundant API calls.

**Solution**: Use shared cache (Redis):

```bash
pip install redis
```

```python
# api/cache.py
import redis

cache = redis.Redis(host='localhost', port=6379, db=0)

def cached_get(key, fetch_func, ttl=604800):
    value = cache.get(key)
    if value:
        return json.loads(value)

    value = fetch_func()
    cache.setex(key, ttl, json.dumps(value))
    return value
```

### Load Balancing

**Nginx load balancing:**

```nginx
upstream vgc_mcp {
    server 127.0.0.1:8000;
    server 127.0.0.1:8001;
    server 127.0.0.1:8002;
}

server {
    location / {
        proxy_pass http://vgc_mcp;
    }
}
```

### Rate Limiting

**Protect public MCP endpoints from abuse:** set `VGC_MCP_RATE_LIMIT` to the
maximum requests per client IP in each `VGC_MCP_RATE_WINDOW` (60 seconds by
default). For example, `VGC_MCP_RATE_LIMIT=120`. Health and root endpoints are
always exempt so Render monitoring remains reliable.

### Database for State

**For persistent team storage across instances:**

```bash
pip install sqlalchemy asyncpg
```

```python
# Use PostgreSQL for team_manager instead of in-memory
from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine("postgresql+asyncpg://user:pass@localhost/vgc")
```

---

## Summary

| Deployment | Setup Time | Best For | Cost |
|------------|------------|----------|------|
| **Local** | 5 min | Individual use, development | Free |
| **Docker** | 10 min | Reproducible deploys | Hosting |
| **Fly.io** | 15 min | Production, auto-scale | $5-20/mo |
| **Render** | 10 min | Quick prototyping | Free tier |
| **Self-hosted** | 30-60 min | Full control, compliance | Infrastructure |

**Recommended**:
- **End users**: Local deployment (free, fast)
- **Small teams**: Render (easy, free tier)
- **Production**: Fly.io (reliable, scalable)
- **Enterprise**: Self-hosted (full control)

---

**Questions?** See [FAQ.md](faq.md) or open an issue on GitHub!
