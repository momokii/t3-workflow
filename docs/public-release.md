# Public release: license, history rewrite, tags and T3 checkpoint refs

This is the **owner's** procedure for the last release-hygiene step of
[production-readiness-research.md](production-readiness-research.md) §3.2: the old internal
`HANDOFF.md` and `REVIEW.md` are gone from `HEAD` but were still reachable in the published history
when this was written. It is a runbook, not an automation: **nothing here is run by CI, by the watcher,
or by an implementing agent.** The force-push step is destructive and requires an explicit owner decision
every time it is run.

The owner executed this runbook once on 2026-12-03; the evidence is in the
[Execution record](#execution-record) at the end, because the page stays the procedure for the next
rewrite (a new tag, or a future leak) as well as the record of that run.

Every number below was measured in this checkout while writing this file; the only commands in this
page that were ever run against GitHub are listed in the Execution record.

## 0. Gate

Stop and get an explicit owner "yes" before step 5. The other steps are read-only or local.

| Question | Answer for this runbook |
|---|---|
| What changes? | Published commit SHAs on `main`, on any pushed `ticket/*` branch, and on the tags, via `git push --force --mirror` |
| Is it reversible? | Only from the backup made in step 2. GitHub, forks and everyone who already cloned keep the old objects |
| Does it remove secrets? | No. It removes context. If a token was ever pasted into a captured terminal, rotate it — a rewrite does not un-leak it |
| Do you need extra tools? | `git-filter-repo` (step 3). It is a release-host tool for the owner; it is never added to the repository, `make check` or CI |
| Can CI do it? | No. `.github/workflows/check.yml` has `permissions: contents: read`, so its token cannot push |

## 1. License — already done, forward-only

The license is a **forward** commit, not a rewrite: `LICENSE` holds the MIT text
("Copyright (c) 2026 Kelana Chandra Helyandika"), `README.md` has a `## License` section, and
`SECURITY.md` covers vulnerability reporting. `tests/test_docs.py` asserts all three, so a future
regression fails `make check`.

A license added at `HEAD` covers the code from that commit on. Old snapshots in the history still show
no license; that is why the history item below is tracked separately and does not block the license.

If the owner later changes the license: replace `LICENSE`, update the README line, update the MIT
assertion in `tests/test_docs.py`, and commit `docs: change the license to <name>`. Never edit a
published history to add a license retroactively.

## 2. Back up first — this is the only rollback

```bash
set -euo pipefail
STAMP=$(date -u +%Y%m%d-%H%M%S)
BACKUP="$HOME/releases/t3-workflow-backup-$STAMP"
install -d -m 700 "$BACKUP"

# Every published ref, every tag, every branch.
git clone --mirror https://github.com/momokii/t3-workflow.git "$BACKUP/public.git"
# This checkout, including refs/t3/* that origin does not have. A mirror clone copies committed
# refs only, so commit or stash local work first.
git clone --mirror "$PWD" "$BACKUP/local.git"
# One file that survives losing the folder.
git -C "$BACKUP/public.git" bundle create "$BACKUP/public.bundle" --all
( cd "$BACKUP" && sha256sum public.bundle > SHA256SUMS )
git -C "$BACKUP/public.git" tag -l > "$BACKUP/tags.txt"
git -C "$BACKUP/public.git" for-each-ref --format='%(objectname) %(refname)' > "$BACKUP/refs.txt"
git -C "$BACKUP/public.git" for-each-ref --format='%(refname)' | sort > "$BACKUP/refnames.txt"
```

Verify before continuing — all four must succeed:

```bash
git -C "$BACKUP/public.git" fsck --full
cat "$BACKUP/tags.txt"            # must list every published tag (v0.1.0, v0.1.1, …)
git ls-remote --refs --heads --tags origin | awk '{print $2}' | sort > "$BACKUP/origin-refnames.txt"
diff "$BACKUP/refnames.txt" "$BACKUP/origin-refnames.txt"   # backup == what GitHub serves
( cd "$BACKUP" && sha256sum -c SHA256SUMS )
```

Keep the folder (or at least the bundle) until the release is done, and copy it off this host: a
backup on the same disk is not a backup.

## 3. Install `git-filter-repo` (owner-only)

```bash
python3 -m pip install --user git-filter-repo     # or: pipx install git-filter-repo
git filter-repo --version                          # must print a version
```

It is not installed on the board host by default and is not a repository dependency: the runtime stays
standard-library only. Do not add it to `Makefile`, `check.yml` or a test.

## 4. Rewrite in a fresh mirror clone — never in a working checkout

```bash
cd "$BACKUP"
git clone --mirror "$BACKUP/public.git" rewrite.git
cd rewrite.git
git filter-repo --invert-paths --path HANDOFF.md --path REVIEW.md
```

Why a fresh **mirror** clone instead of this checkout:

- `--mirror` carries the tags and every remote branch, so `filter-repo` rewrites the tags too. Measured:
  `REVIEW.md` is still reachable from both published tags (`v0.1.0`, `v0.1.1`), while `HANDOFF.md` lives
  only in the `main` history (54 of its commits); a rewrite that covered only `main` would leave
  `REVIEW.md` readable from the tags.
- A working checkout also holds the local `refs/t3/orchestration-v2/checkpoints/…` refs (step 6). Keeping
  the rewrite in a clone keeps T3's checkpoint objects out of the operation entirely.

`filter-repo` refuses to run on a non-fresh clone unless forced; the clone above is fresh, so do not
add `--force` to override that guard. It writes a `filter-repo/commit-map` (old SHA → new SHA) — keep it
next to the backup as the record of what was rewritten.

Verify the rewrite before any push:

```bash
git log --all --oneline --diff-filter=D --name-only | grep -E 'HANDOFF\.md|REVIEW\.md' || echo "clean"
git for-each-ref --format='%(refname)' refs/tags          # every tag still present
git for-each-ref --format='%(objectname) %(refname)' refs/tags   # tag SHAs are new
git for-each-ref --format='%(refname)' | sort > /tmp/rewrite-refnames.txt
diff "$BACKUP/refnames.txt" /tmp/rewrite-refnames.txt    # same refs, new SHAs
git rev-list --all --count                               # near the backup count; a small drop is
                                                          # expected where a commit only touched the
                                                          # two files, a large drop is a bug
git fsck --full
```

"clean", identical ref names and a near-identical commit count is the acceptance test for this step.

## 5. Force-push — destructive, explicit owner approval

```bash
# filter-repo may have removed the remote it was cloned from, to prevent accidental pushes.
git remote remove origin 2>/dev/null || true
git remote add origin https://github.com/momokii/t3-workflow.git
git push --force --mirror origin
```

Do **not** run `git fetch origin` in the rewrite clone first: its mirror refspec
(`+refs/*:refs/*`) would pull the old refs back over the rewritten ones and the push would restore the
history you just removed.

What this destroys, and what it does not:

- **Destroys:** the published SHA history. Open pull requests, forks and every T3 thread, ticket report
  or comment that recorded an old SHA now point at commits that no longer exist on `origin`.
- **Requires collaborators to reclone.** `git pull` fails with "refusing to merge unrelated histories";
  `git reset --hard` still leaves the old objects locally. A fresh clone is the only clean state.
- **Does not un-publish.** Anyone who already cloned or fetched keeps the old blobs, and GitHub keeps
  them reachable for a while (cached views, forks, API). Treat the item as context/privacy hygiene, not
  secret removal; rotate the board token and the Telegram bot token if there is any doubt that either
  was ever in a captured terminal session.
- **Never run it from the board checkout,** and never use `--mirror` for a normal ticket push: the
  release stage pushes only `ticket/T-xxxx-…` (`AGENTS.md`, invariant 7).

Verify after the push, from a fresh directory:

```bash
git clone https://github.com/momokii/t3-workflow.git /tmp/t3-workflow-verify
git -C /tmp/t3-workflow-verify log --all --oneline -- HANDOFF.md REVIEW.md   # expect: no output
git -C /tmp/t3-workflow-verify tag -l                                        # every tag present
git -C /tmp/t3-workflow-verify ls-remote --tags origin                       # new tag SHAs
make -C /tmp/t3-workflow-verify check                                        # green on the rewritten tree
curl -s https://api.github.com/repos/momokii/t3-workflow | grep '"license"'   # key is present
```

## 6. T3 checkpoint refs — the local second copy

Measured on this checkout: **157** refs under `refs/t3/orchestration-v2/checkpoints/…`, and **97** of
those trees still contain `HANDOFF.md` (**98** contain `REVIEW.md`). By the 2026-12-03 run the same
checkout held **237** such refs with the same 97/98 split (see the Execution record). They are local:
`git ls-remote origin` does not list `refs/t3/*`, and a normal `git push` never sends them. But they
keep the old blobs alive in this repository, so "the clone looks clean" is not proof that this
checkout does.

Choose one, as the owner:

- **Preferred — do not touch them.** Run public work from a fresh clone and leave T3's checkpoints
  alone: T3 owns them (`AGENTS.md`, invariant 9), and they are the harness's own restore points, not
  project history.
- **If the local copies must go:** have T3 drop the threads/checkpoints through T3 itself, then expire
  the local objects:

  ```bash
  git reflog expire --expire=now --all
  git gc --prune=now
  for ref in $(git for-each-ref --format='%(refname)' refs/t3); do
    git cat-file -e "$ref:HANDOFF.md" 2>/dev/null && echo "still present: $ref"
  done
  git count-objects -v      # unreachable/dangling counts should end near zero
  ```

  The loop must print nothing. `gc` only drops objects nothing references, so it cannot clean a
  checkpoint ref that T3 still points at — that is the point of doing it through T3 first.

- **Never** `git push --mirror` from a checkout that has `refs/t3/*`: it would try to publish those refs
  to `origin`. That is why step 5 runs in the rewrite clone.

## 7. Rollback

The backup mirror restores everything, including tags and every branch:

```bash
git -C "$BACKUP/public.git" remote set-url origin https://github.com/momokii/t3-workflow.git
git -C "$BACKUP/public.git" push --force --mirror origin
```

For one bad ref instead of everything: push that single ref back from the backup
(`git -C "$BACKUP/public.git" push --force origin <sha>:refs/tags/v0.1.1`). Restore the bundle with
`git clone "$BACKUP/public.bundle" <dir>` if the mirror folder is lost.

## 8. What this procedure does not do

- It does not change repository visibility, delete releases or touch GitHub settings.
- It does not rewrite history on anyone else's machine, and it cannot recall copies already fetched.
- It does not delete attachments, reports or the ticket database; those live outside git.
- It does not run in CI. No workflow, test or make target invokes any command from this page.

## Checklist

- [ ] Owner approved the rewrite and the force-push (step 0).
- [ ] Backup mirror, bundle, checksum and `fsck` verified; copy stored off-host (step 2).
- [ ] `git-filter-repo` installed on the release host only, not in the repository (step 3).
- [ ] Rewrite done in a fresh mirror clone; `commit-map` kept (step 4).
- [ ] `HANDOFF.md` / `REVIEW.md` absent from `git log --all`; tags rewritten; count unchanged (step 4).
- [ ] Force-push done, fresh clone verified, `make check` green on the rewritten tree (step 5).
- [ ] Collaborators told to reclone; tokens rotated if there is any doubt (step 5).
- [ ] Decision recorded for the local T3 checkpoint refs (step 6).

The checklist stays unticked on purpose: it belongs to the next run. The 2026-12-03 run ticked every
item, with the evidence below.

## Execution record

One run, 2026-12-03 (UTC stamp `20261203-160549`), on the owner's explicit authorization. The steps ran
in the order written above; nothing here was run by CI or by an implementing agent.

| Item | Evidence from that run |
|---|---|
| Backup | `~/releases/t3-workflow-backup-<UTC stamp>/` — `public.git` and `local.git` mirrors, `public.bundle`, `SHA256SUMS`, `tags.txt`, `refs.txt`, `origin-refnames.txt`, and the filter-repo `commit-map` |
| Rewrite | `git filter-repo --invert-paths --path HANDOFF.md --path REVIEW.md` in `rewrite.git`, a fresh mirror clone; the `commit-map` maps the old tip `fb6bbd2` to `b51c76f` |
| Force-push | `git push --force --mirror origin` completed; `origin` now serves `b51c76f` for `main` and `hardening/production-readiness` |
| Tags | `v0.1.0` and `v0.1.1` were rewritten and re-pushed: new tag objects (`5cd8254…`, `97e113c…`) pointing at new commits (`310e3d2…`, `167d0d1…`) instead of the pre-rewrite `365306a…`, `f48ac9c…` |
| Fresh clone | `git clone https://github.com/momokii/t3-workflow.git` heads `b51c76f`, lists both tags, and prints nothing for `git log --all --oneline -- HANDOFF.md REVIEW.md` |
| Local T3 refs | **Retained by design** (step 6, preferred option): 237 refs under `refs/t3/orchestration-v2/checkpoints/…`, 97 of their trees still holding `HANDOFF.md` and 98 holding `REVIEW.md`, so this checkout keeps the old objects. T3 owns them; clearing them would go through T3, not through this page |

This checkout's own `refs/tags/*` still resolve to the pre-rewrite tag objects, because a normal fetch
does not move an existing tag; `git fetch --tags --force` is what updates them. That is not the
published state — `git ls-remote --tags origin` is the source of truth.

What the record does **not** claim: GitHub may keep pre-rewrite objects reachable for a while, and
forks, old clones, cached views and every recorded SHA keep their own copy. Collaborators still need to
reclone, and the board token and the Telegram bot token should be rotated if either was ever captured
in a terminal session. The rewrite removed context from the published history; it did not recall a
secret.
