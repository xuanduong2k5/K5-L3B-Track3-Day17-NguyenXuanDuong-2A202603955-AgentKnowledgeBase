# Benchmark results

25 questions · generator = MODEL_STRONG (`gpt-4o`) · judge = same model, judge cost excluded

prices (USD per 1M tokens in / out, as recorded per row): strong 2.5 / 10 · fast 0.15 / 0.6

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 20% | 0% | 1.85 | 1.0 | 52 / 76 | 0.0009 | 0 |
| flat | 92% | 93% | 1.31 | 1.0 | 1005 / 64 | 0.0031 | 0 |
| agentic | 80% | 92% | 3.32 | 2.2 | 2354 / 112 | 0.0015 | 0 |
| wiki | 64% | 94% | 1.33 | 1.0 | 1126 / 45 | 0.0033 | 0 |
| graph | 74% | 75% | 1.34 | 1.0 | 2379 / 45 | 0.0064 | 0 |
| hybrid | 84% | 96% | 1.35 | 1.0 | 2531 / 56 | 0.0069 | 0 |

## Accuracy by question type

| type | closed_book | flat | agentic | wiki | graph | hybrid |
|---|---|---|---|---|---|---|
| aggregation (n=2) | 25% | 75% | 50% | 75% | 75% | 75% |
| conflict (n=1) | 0% | 50% | 50% | 100% | 50% | 50% |
| cross_component (n=3) | 0% | 100% | 50% | 33% | 17% | 50% |
| multi_hop (n=4) | 25% | 100% | 75% | 75% | 62% | 75% |
| single_hop (n=13) | 27% | 92% | 92% | 58% | 88% | 96% |
| unanswerable (n=2) | 0% | 100% | 100% | 100% | 100% | 100% |

## One-off indexing cost

| index | LLM calls | tokens in / out | LLM time (s) | cost (USD) |
|---|---|---|---|---|
| wiki | 132 | 202529 / 34291 | 488.2 | 0.2703 |
| graph | 110 | 147124 / 74525 | 682.0 | 1.1131 |

## Per-question scores

| id | type | closed_book | flat | agentic | wiki | graph | hybrid |
|---|---|---|---|---|---|---|---|
| q01 | single_hop | 0.0 | 1.0 | 1.0 | 0.0 | 1.0 | 1.0 |
| q02 | single_hop | 0.0 | 0.5 | 1.0 | 0.5 | 1.0 | 1.0 |
| q03 | single_hop | 0.5 | 1.0 | 1.0 | 0.5 | 1.0 | 1.0 |
| q04 | single_hop | 0.5 | 1.0 | 0.0 | 0.0 | 1.0 | 1.0 |
| q05 | single_hop | 0.5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q06 | multi_hop | 0.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 |
| q07 | aggregation | 0.5 | 0.5 | 1.0 | 0.5 | 0.5 | 0.5 |
| q08 | single_hop | 0.5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q09 | cross_component | 0.0 | 1.0 | 0.5 | 0.5 | 0.5 | 0.5 |
| q10 | cross_component | 0.0 | 1.0 | 1.0 | 0.0 | 0.0 | 0.0 |
| q11 | conflict | 0.0 | 0.5 | 0.5 | 1.0 | 0.5 | 0.5 |
| q12 | single_hop | 0.0 | 1.0 | 1.0 | 0.5 | 1.0 | 0.5 |
| q13 | single_hop | 0.0 | 0.5 | 1.0 | 1.0 | 0.5 | 1.0 |
| q14 | cross_component | 0.0 | 1.0 | 0.0 | 0.5 | 0.0 | 1.0 |
| q15 | single_hop | 0.0 | 1.0 | 1.0 | 0.0 | 1.0 | 1.0 |
| q16 | single_hop | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q17 | multi_hop | 0.5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q18 | multi_hop | 0.0 | 1.0 | 1.0 | 0.5 | 0.5 | 1.0 |
| q19 | single_hop | 0.0 | 1.0 | 1.0 | 0.0 | 0.0 | 1.0 |
| q20 | single_hop | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q21 | aggregation | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1.0 |
| q22 | single_hop | 0.5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q23 | multi_hop | 0.5 | 1.0 | 0.0 | 0.5 | 1.0 | 1.0 |
| q24 | unanswerable | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| q25 | unanswerable | 0.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |

Prices come from PRICE_* in .env at run time (placeholders unless you set them); indexing cost is priced when the index is built. Latency = max(wall time, recorded LLM time): cache hits replay the original call latency.
