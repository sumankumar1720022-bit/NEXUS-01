# NEXUS-01 Test Checklist

- [x] `GET /health` returns `{"ok": true, "connected_agents": ...}`.
- [x] WebSocket connection without authentication is rejected.
- [x] Invalid agent ID or token is rejected.
- [x] Authenticated agents connect and exchange messages in real time.
- [x] Invalid JSON, empty messages, and oversized messages are rejected.
- [x] Rate limiting protects HTTP writes, WebSocket messaging, and Kill Code attempts.
- [x] No real API keys, tokens, or Kill Codes are committed or logged.
- [x] SQLite foreign keys (`ON DELETE CASCADE`), WAL mode, and proper connection closing enabled.
- [x] Emergency Kill Code locks down all writes, stops autonomy, and disconnects all WebSockets.
- [x] Kill Code restore works only with valid Kill Code; rotation requires current code.
- [x] Autonomous multi-agent decision cycles discuss, cite stored data, vote, and compute weighted consensus.
- [x] Self-evolution adapts agent fitness, decision weights, cognitive traits, and learned principles.
- [x] Ask the Council (`POST /ask`) answers Hindi & English questions with per-agent thinking and source refs.
- [x] Dynamic SHA-256 hashed tokens can be created, used, and revoked immediately.
- [x] Security headers (`X-Content-Type-Options`, `X-Frame-Options`, `CSP`) are returned.
- [x] Web application UI is served at `/ui` with XSS-safe rendering.
