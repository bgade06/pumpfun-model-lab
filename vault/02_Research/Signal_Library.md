# Signal Library

## Signal Categories

### A. Creator Signals

| Signal | Bullish | Bearish |
|---|---|---|
| Prior launches | Prior graduates/winners | Many failed/rugged launches |
| Dev buy | Reasonable initial stake | Tiny stake or instant sell |
| Funding wallet | Clean, established | Linked to rugs |
| Token template | Unique | Reused scam template |
| Socials | Real and active | Fake or missing |

### B. Early Buyer Signals

| Signal | Bullish | Bearish |
|---|---|---|
| Smart wallets | Entering early | Absent |
| Wallet diversity | Many unrelated buyers | Clustered wallets |
| Buy size | Distributed | One whale dominates |
| Repeat buyers | Known successful wallets | Known dumpers |

### C. Market Microstructure Signals

| Signal | Bullish | Bearish |
|---|---|---|
| Bonding curve progress | Steady acceleration | Sudden artificial spike |
| Buy/sell ratio | Healthy demand | Heavy early selling |
| Volume | Organic growth | Wash-like loops |
| Holder count | Growing | Stagnant |
| Market cap | Builds gradually | Pumps instantly then stalls |

### D. Rug Risk Signals

| Signal | Warning |
|---|---|
| Dev sells early | Major red flag |
| Top holder > threshold | High concentration risk |
| Wallet cluster owns large supply | Coordinated dump risk |
| Creator has rug history | Severe warning |
| Liquidity/migration anomalies | Severe warning |

### E. Narrative Signals

| Signal | Bullish |
|---|---|
| Tied to breaking news | Fast attention |
| Clear meme identity | Easier spread |
| Organic X chatter | Positive |
| Repeated by high-quality accounts | Positive |
| Not botted | Positive |

## First Model Features

Start with these:

1. Creator prior launch count.
2. Creator prior graduation count.
3. Creator average peak market cap.
4. Creator early sell rate.
5. Top 1 holder percentage.
6. Top 5 holder percentage.
7. Unique holders after 1 minute.
8. Unique holders after 5 minutes.
9. Buy/sell ratio after 1 minute.
10. SOL volume after 1 minute.
11. Bonding curve progress after 1 minute.
12. Number of smart wallets in first 30 seconds.
13. Smart wallet average ROI.
14. Wallet cluster concentration score.
15. Token name narrative category.
16. Social links present.
17. Metadata originality score.
18. Time of day.
19. Market-wide Pump.fun launch volume.
20. Solana congestion/fees.

---

## Related Notes

- [[Market_Thesis]] — Why these signals matter
- [[Model_Strategy]] — How signals become model features
- [[Wallet_Graph_AI]] — Deep-dive on wallet signals
- [[LLM_Narrative_Engine]] — Deep-dive on narrative signals
- [[Prompt_03_Feature_Engine]] — Build prompt to compute these features
- [[Database_Schema]] — Where features are stored
- [[Trade_Log_Template]] — Use these signals in per-trade checklists
