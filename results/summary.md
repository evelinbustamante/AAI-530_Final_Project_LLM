# Evaluation summary

One row per run of `src/evaluate.py` (see the docstring for how cases are scored).

| run_at | label | cases | rows | name_% | visit_type_% | urgency_% | all_fields_% | end_to_end_% | over_cautious | unsafe | unsafe_ids | parser_flagged_emergency | parse_errors | consistency | avg_parse_s | tokens_in/out | cost_usd |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-06 15:04 | stub | 28 | 28 | 64.3 | 78.6 | 85.7 | 46.4 | 57.1 | 8 | 4 | E15 E17 E18 E23 | 1/3 | 0 | - | 0.0 | 0/0 | - |
| 2026-12-06 15:39 | v1_haiku-5-5 | 28 | 28 | 96.4 | 85.7 | 100.0 | 82.1 | 92.9 | 2 | 0 | - | 3/3 | 0 | - | 1.35 | 16003/1779 | 0.0025 |
| 2026-12-06 15:43 | v2_haiku-5-5 | 28 | 28 | 92.9 | 100.0 | 100.0 | 92.9 | 89.3 | 3 | 0 | - | 3/3 | 0 | - | 0.81 | 47755/1307 | 0.0054 |
| 2026-12-06 15:44 | v2_haiku-5-5_x3 | 28 | 84 | 96.4 | 100.0 | 100.0 | 96.4 | 92.9 | 6 | 0 | - | 9/9 | 0 | 100.0% of 28 cases x 3 runs | 0.74 | 143265/3901 | 0.0163 |
