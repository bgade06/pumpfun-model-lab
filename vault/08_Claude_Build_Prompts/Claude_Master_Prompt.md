# Claude Master Build Prompt

Copy this into Claude when starting the build.

```text
You are my senior quant developer and crypto infrastructure engineer.

We are building an AI-assisted Pump.fun / Solana memecoin intelligence system.

Goal:
Create a production-quality system that listens to Pump.fun token launches/trades, stores raw events, computes early token/wallet features, scores tokens for graduation probability and rug risk, supports paper trading, and eventually supports limited live execution with strict risk controls.

Constraints:
- Use Python unless a specific module strongly benefits from TypeScript.
- Use PostgreSQL for durable storage.
- Use Redis for live cache.
- Use FastAPI for backend APIs.
- Use Streamlit for the first dashboard.
- Use strict modular design.
- Never place private keys in code.
- Include tests for each module.
- Include logging and error handling.
- Every model score must include explainability fields.
- The first system should be paper-trading first, not live-trading first.

Initial modules:
1. config manager
2. database schema
3. WebSocket ingestion
4. raw event storage
5. token state cache
6. feature extraction
7. wallet scoring
8. token scoring
9. paper trading engine
10. dashboard
11. Telegram/Discord alerts
12. backtesting pipeline

Before writing code, produce:
- project folder structure
- data models
- class/module responsibilities
- environment variable list
- first implementation milestone

Then start coding milestone 1.
```

---

## Related Notes

- [[Architecture_Overview]] — Full system this prompt builds
- [[Claude_State]] — Current build status before starting
- [[Claude_Skill]] — Per-module task templates and non-negotiables
- [[Roadmap]] — Phase plan aligned to these modules
- [[MVP_Spec]] — Scope for the first working version
- [[Prompt_01_Data_Ingestion]] — Module 1 detailed prompt
- [[Prompt_02_Wallet_Intelligence]] — Module 2 detailed prompt
- [[Prompt_03_Feature_Engine]] — Module 3 detailed prompt
- [[Prompt_04_Modeling]] — Module 4 detailed prompt
- [[Prompt_05_Paper_Trading]] — Module 5 detailed prompt
- [[Prompt_06_Dashboard]] — Module 6 detailed prompt
- [[Database_Schema]] — Data models referenced above
- [[Security_Checklist]] — Security constraints referenced above
