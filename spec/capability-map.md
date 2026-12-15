# Capability Map: Risk tier × trust level + evidence + eval gate + PR/auto-merge (V1)

| Module id | Responsibility | Depends on |
|---|---|---|
| `policy` | risk tier, protected paths, trust level, auto-merge decision | store/config |
| `verify` | repo-owned verify command, verification PASS/FAIL/BLOCKED | policy/store |
| `evidence` | structured manifest, artifact hashes, report Evidence | store/verify |
| `eval` | minimal eval harness and eval gate for skill/rule/feature-map changes | store/config |
| `pr` | GitHub PR/auto-merge adapter (gh; fake in tests) | policy/evidence |
| `metrics` | event-derived wall-clock/attempt/block/retry/eval/reviewer evidence | store/server |
| `docs` | README, AGENTS, autonomy, usage, report structure, config, ADR | all |

Build order: `policy` → `verify` → `evidence` → `eval` → `pr` → `metrics` → `docs`.
Spec: `spec/SPEC-risk-trust-v1.md`.
