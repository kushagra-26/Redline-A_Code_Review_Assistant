# `/api` — FastAPI surface

The HTTP layer. Two responsibilities:

1. Receive webhooks from GitHub and (later) GitLab. Verify HMAC, enqueue
   a review job, return within 10 seconds. **Never call the LLM here.**
2. Serve the dashboard endpoints used by [`/web`](../web/).

Today this is just a `/health` endpoint. Webhook routes land in Phase 3.

Run locally with `uv run uvicorn api.main:app --reload`.
