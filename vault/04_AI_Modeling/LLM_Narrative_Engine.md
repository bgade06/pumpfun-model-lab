# LLM Narrative Engine

## Purpose

The LLM should convert messy unstructured information into structured signals.

It should not directly execute trades.

## Inputs

- Token name.
- Symbol.
- Description.
- Image alt/metadata.
- Website.
- X profile.
- Telegram.
- Recent X posts.
- Related news.
- Similar past tokens.
- Market-wide meme trends.

## Outputs

```json
{
  "narrative_category": "AI / animal / politics / celebrity / ecosystem / absurdist / other",
  "meme_strength_score": 0-100,
  "originality_score": 0-100,
  "social_authenticity_score": 0-100,
  "bot_likelihood_score": 0-100,
  "scam_language_score": 0-100,
  "breaking_news_relevance": 0-100,
  "summary": "One sentence explanation."
}
```

## Prompt Template

```text
You are analyzing a newly launched Solana memecoin.

Token:
Name: {{name}}
Symbol: {{symbol}}
Description: {{description}}
Social links: {{links}}
Recent social posts: {{posts}}

Return only valid JSON with:
- narrative_category
- meme_strength_score
- originality_score
- social_authenticity_score
- bot_likelihood_score
- scam_language_score
- breaking_news_relevance
- summary

Do not recommend buying or selling.
Only classify the token's narrative and authenticity.
```

## LLM Rules

- Never send private keys.
- Never let the LLM execute trades.
- Never trust free-text LLM output.
- Always parse strict JSON.
- Store prompt version.
- Store model version.
- Store raw response.

---

## Related Notes

- [[Model_Strategy]] — How LLM outputs become model features
- [[Signal_Library]] — Narrative signals category
- [[Market_Thesis]] — Why narrative velocity matters
- [[Prompt_04_Modeling]] — ML pipeline that uses these features
- [[Security_Checklist]] — Key safety rules referenced here
