
## D3 update: 3.8 Flash is not usable for eval runs

Gemini 3.8 Flash's free tier is **20 requests/day/model**
(`quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier`). A single task
makes far more calls than that, so the free tier cannot drive eval runs; the
preflight quota probe now fails fast on a 429 before a batch starts.

Cross-model plan after this finding:

| Model | Tasks | Cost | Source |
|---|---|---|---|
| gemini-flash-lite-latest | 29 | free (local dev model) | AI Studio, higher RPD |
| claude-opus-5-5 | 29 | Vertex, paid | `kit/model_proxy` |
