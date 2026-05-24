# `/github-app` — GitHub App configuration and client

Holds:

- GitHub App manifest and installation handlers
- The GitHub API client used to fetch diffs and post reviews
- Webhook signature verification helpers (also re-exported from `api/security.py`)

Currently a placeholder; populated in Phase 3.

Note: the hyphenated directory name matches the layout in
[`/CLAUDE.md`](../CLAUDE.md). When Python code lands here it will live in
an `app/` (or similarly-named) subpackage so imports stay clean.
