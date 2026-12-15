# Eval gate

The V1 harness is stdlib-only. A worker (or the T3 verification thread) runs the fixtures
`broken`, `working`, and `missing`; the frozen holdout key is kept outside the worker's
workspace (copy `evals/holdout/key.example.json` to
`~/.config/t3-workflow/evals/holdout-key.json` or pass `--key`). `evals/run_eval.py --report eval.json` validates the recorded
verdicts, rubric scores (0–2, five criteria, 10/10 required), hard failures, holdout,
budget (3 rounds, 2 workers, 30 minutes) and a different-model judge.

Passing these cases is evidence for the recorded cases, not certification. A failed
holdout is reported and the evaluation must be redesigned before retrying.
