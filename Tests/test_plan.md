# Phase 1 manual test checklist

- [ ] `GET /health` returns `ok: true`.
- [ ] WebSocket without a valid token is rejected.
- [ ] An authenticated agent can connect.
- [ ] Two authenticated test clients can exchange messages.
- [ ] Oversized messages are rejected.
- [ ] No real API keys or secrets are committed.

Automated tests and persistent message history are planned for the next iteration.
