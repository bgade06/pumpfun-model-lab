# Claude Prompt 01 — Data Ingestion

```text
Build the data ingestion layer for the Pump.fun AI alpha system.

Requirements:
- Python project.
- Connect to a Pump.fun-compatible WebSocket data source.
- Subscribe to new token events.
- Subscribe to token trade events.
- Subscribe to migration events if supported.
- Normalize all payloads into internal event models.
- Store raw payloads in PostgreSQL.
- Log received_at timestamp with millisecond precision.
- Implement reconnect logic.
- Implement heartbeat/ping.
- Do not open one WebSocket per token; use one connection and multiplex subscriptions.
- Add unit tests for payload normalization.

Deliver:
1. file tree
2. Python code
3. database models
4. setup instructions
5. test commands
```
