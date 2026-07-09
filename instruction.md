Step 1 — Set up your .env

cp .env.example .env
Open .env and set at minimum:


ANTHROPIC_API_KEY=sk-ant-your-key-here
Step 2 — Start Redis (required for the queue)
Option A — Docker (easiest):


docker run -d -p 6379:6379 redis:7-alpine
Option B — no Docker, skip Redis (uses in-memory queue):

Set in .env:


REDIS_URL=memory://
The queue manager falls back to in-memory automatically if Redis is unavailable.

Step 3 — Run the API server

uv run uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir api --reload-dir framework --reload-dir config --reload-dir ui
Step 4 — Install Playwright browsers (first time only)

uv run playwright install chromium
Step 5 — Open the dashboard
Go to http://localhost:8000/ui/index.html in your browser.

Or hit the API directly:


# Submit a task
curl -X POST http://localhost:8000/api/tasks/submit \
  -H "Content-Type: application/json" \
  -d '{"goal": "Open Google Chrome and search for AgentUI", "app_type": "browser"}'

# Check health
curl http://localhost:8000/health
If you see any import errors on startup, run:


uv sync --all-extras