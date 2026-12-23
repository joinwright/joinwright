# 0028: A plan can't change its own edits

- **Status:** Accepted (maintainer decision in PR #27)
- **Date:** 2026-12-23
- **Phase:** 9

## Context

A plan could insert `P = []` and then append to `P`. The first run worked. The second compared the
file with what each op had put there, found a list with something in it, and took that for a change
made by hand ([ADR-0017](0017-regeneration-rules.md)). Depending on the ops, it stopped, or warned
that `P = []` had been removed. For config files, following the hint lost data: `--overwrite` put the
empty list back, and later runs left the dependency out as removed by hand.

The author sees nothing wrong until someone runs the generator again, and that may be someone else.
The authoring guide warned about it, but nothing checked.

## Decision

**Such a plan is an error, on the first run and in a dry run.** Nothing is written:

```
Error: 'app.py': the plan changes its own edit. AppendToList ("/users" in ROUTES) changes what
InsertInto (ROUTES = []) put there, and the next run would take that for a change made by hand.
In the generator, make it one operation: give InsertInto the finished code or value.
```

After the last op, the engine checks that each edit is still in place: applying it to the final text
must change nothing. That is what every op already promises about its own output, so the check works
for every backend, a package's too, without knowing the ops.

- **Files the plan creates with `CreateFile` or `Render` aren't checked.** They're produced again on
  every run, with the edits on top, so the runs agree. A file from `CreateOnce` is checked, since
  later runs don't create it. One exception isn't checked: after a change by hand to such a file, a
  run with `--keep` doesn't produce it again, and can warn that an edit was "removed by hand" when a
  later op in the plan changed it.
- **An edit that wasn't in place right after its op isn't checked.** That's one the engine left as the
  user changed it, with `--keep` for example.
- **Two ops that set the same thing** (the same key, region or definition, the second with
  `replace=True`) are an error too, with a message of its own: the first has no effect, so keep only
  the last. Unlike the others, these plans worked on every run.
- **An `AddDependency` that comes too early** is the same mistake from the other side. Before the op
  that creates `[project]`, it was left out with a warning, and the next run added it, or stopped.
  If an op that was left out could be done after the whole plan, that's an error that says which op
  to put it after. If it still can't, the warning stays.
- It applies to `execute()` without a generator too. Without a manifest, a second run would insert
  the code again or stop.

## Alternatives considered

- **Make the second run change nothing**, by recording what the edit looks like after the whole plan.
  The manifest would then hold code that no op gave, so when the generator changes, the engine
  couldn't tell which part of the difference is the generator's and which was made by hand. It would
  need a merge, for something the author can always write as one op.
- **Apply the plan twice in memory and compare.** It finds the same mistakes, but can't say which op
  is to blame.
- **Leave it to `assert_idempotent`.** It finds this only if the author wrote a test and the test
  reaches the case.

## Consequences

- Generators that did this fail on the first run instead of the second. The fix is always in the
  generator: one op with the finished code or value. A generator that set the same thing twice worked
  before, and now has to drop the first op.
- Moving code or markers by hand can look the same to `--overwrite`, so the hint then says to check
  the file first.
- Each edit is applied once more, in memory, if a later op changed the same file.
