# Security Checklist

## Private Keys

- Never paste private keys into Claude.
- Never commit `.env`.
- Never log private keys.
- Never store seed phrases.
- Use a separate low-balance wallet.
- Use local signing where possible.
- Rotate API keys.

## Infrastructure

- Use environment variables.
- Validate all API responses.
- Rate-limit requests.
- Use retries with backoff.
- Monitor WebSocket disconnects.
- Keep audit logs.

## Trading Safety

- Set max trade size.
- Set max daily loss.
- Set max open positions.
- Set slippage cap.
- Set kill switch.
- Disable live mode by default.

## Ethical/Platform Rules

Do not build:
- Wash trading systems.
- Fake volume bots.
- Spam launchers.
- Manipulative shilling automation.
- Systems that deceive other users.

Build:
- Analytics.
- Risk scoring.
- Research tools.
- Alerting.
- Transparent execution.

---

## Related Notes

- [[Risk_Rules]] — Trading safety rules
- [[Execution_Engine]] — Where these rules are applied
- [[Architecture_Overview]] — Full system this checklist protects
- [[LLM_Narrative_Engine]] — LLM safety rules referenced here
