
# Phase 1 Manual Test Checklist

- [ ] GET /health returns {"ok": true}.
- [ ] WebSocket connection without authentication is rejected.
- [ ] Invalid agent ID is rejected.
- [ ] Invalid agent token is rejected.
- [ ] An authenticated agent can connect successfully.
- [ ] Two authenticated agents can exchange messages.
- [ ] Messages from authenticated agents show the correct agent ID.
- [ ] Invalid JSON messages are rejected.
- [ ] Empty messages are rejected.
- [ ] Oversized messages are rejected.
- [ ] No real API keys or secrets are committed.

## Future Improvements

- Automated tests.
- Persistent message history.
- Rate limiting.
- Token rotation and revocation.
- Message moderation and reporting.
