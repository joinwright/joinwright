# 0034: When a changed statement replaces the old one

- **Status:** Accepted (maintainer decisions in PR #35, and in PR #40 for
  [definitions](#a-definition-that-now-needs-something-below-it))
- **Date:** 2026-12-24
- **Phase:** 11
- **Extended by:** [ADR-0037](0037-comments-that-someone-added-to-a-definition.md) (comments);
  [ADR-0038](0038-updating-a-packages-operations-in-place.md) (packages' operations)

## Context

If a generator changes `app.include_router(x)` to `app.include_router(x, prefix="/v1")`, the new line is
added next to the old one, and the router is registered twice. A record has the old code, but nothing says
that the new line is a new version of it, and not one more line. Replacing the wrong one is a removal nobody
asked for, which a run must never do ([ADR-0032](0032-removing-whats-no-longer-generated.md)).

## Decision

### Both have to be about the same thing

| Op | About the same thing if |
|---|---|
| `InsertInto` of an assignment | Both assign the same name |
| `InsertInto` of a call | Both call the same function, and either both have positional arguments and all those they share are the same, or one of the two has no arguments at all |
| `AddImport` | Name by name: both bind the name, to different things |
| `AppendToArray` of a requirement, in `project.dependencies`, `project.optional-dependencies`, `dependency-groups` or `build-system.requires` | Both are for the same package |

**Nothing else is replaced.** The new one is added, with a warning about the old one, and `prune` removes the
old one. That includes other arrays, every list, other statements such as an `if`, and an `InsertInto` with
several statements. These don't replace:

| Old | New | Why |
|---|---|---|
| `app.add_middleware(Cors)` | `app.add_middleware(Metrics)` | The first argument differs |
| `register(app, users)` | `register(app, billing)` | The second argument differs |
| `app.add_middleware(cls=Cors)` | `app.add_middleware(cls=Metrics)` | They share no positional argument |
| `setup(debug=False)` | `setup(debug=True)` | The same |
| `if settings.debug:` with `app.add_middleware(Cors)` in it | The same `if`, with `app.add_middleware(Metrics)` | It's a block |
| `"E"` in `tool.ruff.lint.select` | `"B"` | It isn't a requirement |

`setup()` does become `setup(debug=True)`, since the first has no arguments.

### When it's replaced

- The old one is exactly as recorded, in the same place (file, op, anchor and position), and the run no longer
  makes it. It may have been marked as no longer generated before, as when a feature is turned off and
  on again.
- The new one isn't in the file yet. So a project that already has both versions, from 0.2.0 or before, isn't
  repaired by a run. `prune` removes the old one.
- Only one old and one new statement match. If more could, nothing is replaced.
- It's written where the old one was, and a comment at the end of the line stays.
- It uses no name that the same body defines below the old one, such as a function that the run has just
  added there. If it does, it's added as before, with the warning about the old one, so nothing is used above
  the place that defines it. That holds if the name is defined above as well, since that may be an old
  version of it, and if it's only used in a `lambda`. In TypeScript, a function or a type below is fine, since
  those are there from the start. `prune` then removes the old one, unless something above the new one
  uses it. *(Added in the review of PR #38.)*
- A statement that was there before joinwright is replaced too, as `SetKey` does with a value, and keeps its
  mark ([ADR-0033](0033-recording-what-was-there-before-joinwright.md)). An import that was there
  before isn't: that's a conflict, as below.
- If another setup of the generator has the old statement too, it's replaced with a warning, as for a shared
  value ([ADR-0030](0030-changing-the-options-of-an-earlier-run.md)). If another generator has it, the
  new one is added next to it, except for an import, which is then a conflict.
- In `regenerate`, a run whose turn is still to come doesn't stand in the way: another setup's statement or
  import, or another generator's import. It has its say then. If two generators both import a name
  from elsewhere now, neither could go first otherwise. If the second one still wants the old import, that's a
  conflict, and nothing is written. *(Added in the review of PR #38.)*
- **Imports go name by name**, so `from a import x, y` can become `from a import x` and `from b import y`. `y`
  is taken out of the old import. Compared as whole statements, these wouldn't match, and the new `y` would
  be a conflict with joinwright's own import.

### An import that changes what a name means is a conflict

If the file already imports the name from somewhere else, or defines it at its top level, `AddImport` is a
`ConflictError`, exit `3`, in Python as it is in TypeScript. `--overwrite` can't fix it, and the message says
so. An import that the run itself made, and no longer makes, is replaced as above.

If someone changed an import of the run by hand, so that the name now comes from elsewhere, that's a hand edit,
and stops the run in both languages. `--keep` leaves it. *(Added in the review of PR #38.)*

If another generator made the import that's there, the message names that generator. Its code uses the name as
it is, so adding the new import next to it would break that code.

These aren't conflicts:

- `import xml.dom` and `import xml.sax`: both bind `xml`, to the same package;
- a name that the file imports in `try` and again in `except ImportError`, such as `import tomllib` and
  `import tomli as tomllib`, when the generator wants one of the two. It counts as there, and nothing is
  added, since an import at the top would fail where the other one is needed. The same goes for the
  branches of an `if`, other than `if TYPE_CHECKING:` *(added in the review of PR #38)*;
- the same import under `if TYPE_CHECKING:`.

### A definition that now needs something below it

*(Accepted in the reviews of PR #40, which built it for Python. What TypeScript needed on top is in
[a section of its own](#what-typescript-adds).)*

A function, a class or a TypeScript `const` is updated where it is, by its name. If `def g():` becomes
`def g(n=LIMIT):`, and `LIMIT` is defined further down, the file fails as soon as it runs. 0.2.0 does this too.
It can't be added next to the old one, as a statement is, since the file would then define the name twice.

**So the definition moves down, to directly below what it needs. If it can't, that's a conflict**, and nothing is
written. Here `g` moves, and leaves nothing behind where it was:

```python
LIMIT = 5


def g(n=LIMIT):
    return n
```

If the file has `x = g()` between the two, it's a conflict: `g` would then be used above the place that defines it.

This is checked only for definitions that the run updates, once all its edits of the file are done. So the order
of the operations in the plan makes no difference. A definition that needs nothing new is updated where it is,
without a move or a warning, so a file that 0.2.0 left in the wrong order isn't repaired. A file that the plan itself
creates is left alone too, since it's written again on every run.

#### What it needs

Only names that are used when the definition itself runs, not when it's called later:

| | Counts | Doesn't count |
|---|---|---|
| Python function | Decorators, defaults of parameters, annotations of parameters and the result | Its body, annotations in quotes or with `from __future__ import annotations`, and the bounds and defaults of type parameters, as in `def g[T: Limit]` |
| Python class | Decorators, base classes, `metaclass=` and other keywords, the code directly in it, and what counts for each method | The bodies of its methods, names that the class itself defines above the use, and type parameters as above |
| TypeScript `const`, `let` or `var` | Its value | Types |
| TypeScript `class` | Decorators, `extends`, static fields and blocks, computed names | Bodies of methods, other fields, and types |
| TypeScript `enum` | The values of its members | |
| TypeScript `function`, `interface` or `type` | Nothing, so it never moves | |

- **"Below" means in the same body**, as for statements above: a module, or the class or function that
  the definition is in. In TypeScript, functions, types and imports that are below are fine, since those are
  there from the start.
- **A name that only exists inside a statement isn't one of the file's**: the target of a comprehension or a generator
  expression. A `:=` in one is. The name after `except … as` is deleted at the end of its block, so that doesn't define it
  for the code below, but deletes it, as `del` does.
- **In a `.pyi` or `.d.ts` file nothing counts**, since it's never run.
- **Its own name never counts**, as in `class N` with `up: N`. No order would change that.
- **A name that the old version of the definition needed as well doesn't count**: the update changes nothing about it.
- **A name that's also defined above does count**, since that may be an old version of it.
- **If a name is defined several times below, the first one is what it needs.** With `LIMIT = 5`, `x = g()` and
  `LIMIT = 6`, it moves to below `LIMIT = 5`. A `try`, an `if` or another block that defines the name counts as one
  statement, so the definition goes below all of it, never into it.

**A function written inside the definition**, such as a `lambda` or an arrow function, runs at once in some places
and later in others:

| The function is | Example | The names in it |
|---|---|---|
| The value itself, or anywhere else that isn't a call | `const f = () => LIMIT`, `def g(key=lambda x: LIMIT)` | Don't count |
| Passed to a call, also inside a list or an object | `ids.map((i) => i * FACTOR)`, `max(ITEMS, key=lambda i: ORDER[i])`, `field(default_factory=lambda: LIMIT)` | *May* be needed |
| Called on the spot | `(() => ({ n: LIMIT }))()` | *May* be needed: an `async` one can get to the name later |

Whether `map` or `field` calls the function at once can't be seen from the file. So for a name that may be needed:

- The definition moves below it if it can. If anything in the next section stands in the way, that's a warning
  and not a conflict, and the definition doesn't move for that name.
- What it needs for certain comes first, and is a conflict if it can't move there. From there it goes on, one
  name at a time, as far as it can.
- If the old version of the definition used the name in such a function too, it doesn't count. Otherwise every
  update of a class with a `default_factory` would move it or warn. If the new version needs the name for certain,
  it does count, unless it's also defined above.

A decorator isn't seen as a call that the decorated function is passed to. `@app.get("/")` would otherwise make
every route's body count.

#### When it moves, and when it's a conflict

It moves to directly below the last thing it needs, and no further. "In between" is everything from its old place to
the new one. It's a conflict if:

| Conflict | Example |
|---|---|
| Something in between uses the definition when it runs | `x = g()`, `@g`, `class D(C):`, `export default lim;` |
| Something in between uses a function or class of the file that leads to the definition, through any number of others | `main()`, where `main` calls `run`, and `run` calls `g` |
| Something in between defines, assigns or deletes the definition's own name | `g = lambda: "mine"`, `del g` |
| Something in between defines, assigns or deletes a name the definition needs, other than the first definition it moves for | `SIZE = 2`, for `def g(a=SIZE, n=LIMIT)` with `SIZE = 1` above it |
| It's in a class, and what it needs is below that class | A method `def size(self, n=LIMIT)`, with `LIMIT` below the class. The class would have to move, and it may be the user's |
| Two or more definitions need each other | `class A(B):` and `class B(A):` |
| It's inside a marked region, and what it needs is below that | The region's content belongs to the run that fills it |

- **A use inside a function's body in between is fine**, as long as nothing in between uses that function.
- **The second row follows every function and class of the file**, wherever it's defined, until nothing new turns up, so
  functions that call each other in a circle are no problem. A name whose value has a function in it is
  followed too, such as `const main = () => g()`.
- **It's on the safe side**: `register(main)` counts too, although it may not call `main`, and so does
  `app.get("/", () => g())`. Whether they do can't be seen from the file.
- **The third and fourth rows aren't about errors.** The file would still run, but `g()` would give something else.
  `import`, `for`, `with … as`, `+=` and `del` count as well as `=`. So does a second value for the name
  it moves for, if the definition has to go below that for the sake of another name.
- **Several definitions are moved from the bottom up**, so two that need the same thing keep their order, and one
  can follow another that it needs. The warning for that one says "which it needs".
- **If what it needs is in a marked region**, it goes below the region's end, never into it.

#### What the user sees

A move gets a warning, since a run moves nothing otherwise, and the order can matter in ways that joinwright
can't see, such as routes that a decorator registers:

```console
$ joinwright run demo
Warning: moved function 'g' in m.py below LIMIT, which it now needs.
modified m.py

Modified 1 file. Updated .joinwright/manifest.toml.
```

For a name that it may need, the warning ends with "which it may now need". If it stays where it is:

```console
Warning: function 'g' in m.py may now need LIMIT, which is defined below it. It wasn't moved, since x = g(), in between, uses g. If m.py fails, move LIMIT above function 'g'.
```

A conflict stops the run with exit `3`, and is listed with any others. It names the definition, what it needs
and what's in the way. Most often, the run was going to add the name itself. It isn't in the file then, so the message
says that, and shows the line:

```console
$ joinwright run demo
Error: 1 definition can't be updated:
  m.py: function 'g' now needs LIMIT, which this run would add below it. It can't move there, since x = g(), in between, uses g.
Nothing was written.
Put this above function 'g' in m.py and run again. --overwrite can't replace it.
  LIMIT = 5
It has to be the same code, or the run still adds its own below. Only spacing, quotes and comments can differ.
[exit 3]
```

If the name is in the file already, there's nothing to match:

```console
$ joinwright run demo
Error: 1 definition can't be updated:
  m.py: function 'g' now needs LIMIT, which is defined below it. It can't move there, since x = g(), in between, uses g.
Nothing was written.
Move LIMIT = 5 above function 'g' in m.py and run again. --overwrite can't replace it.
[exit 3]
```

The other rows say, in place of the last part:

- `since main(), in between, uses main, which leads to g through run` (without `through run` if `main` uses `g` itself)
- `since g = lambda: "mine", in between, gives g a new value` (or `deletes g`)
- `since SIZE = 2, in between, gives SIZE a new value, and g needs that too`
- `since it's in class 'K', which is above LIMIT` (and the hint says "above class 'K'")
- `since class 'B' needs it too` (and the hint says to change the generator, since no order works)
- `since it's in the region 'routes'` (and the hint says "above the region 'routes'")

**After following the hint, the run doesn't stop for this definition again.** For that, the hint names everything
that has to go above, in order:

- each name that the definition needs for certain and that's below it, and what those need in turn;
- all of a name's definitions below, if it has several, since any that's left would count again;
- all the statements of an operation that adds several, since joinwright only finds them if they're in a row;
- the whole region, with its markers, if the name is in one.

A block, or code that's in the file twice, is named with its line, as in
`Move if True: (line 4) and if True: (line 6) above function 'g'`.

If one of those needs the definition itself, no order works, and it says to change the generator.

**It never says to move a name's definitions if that would change what other code gives.** In
`LIMIT = 5`, `page = LIMIT * 2` and `LIMIT = 6`, moving both to above `page` would make that 12 and not 10, without an
error. So if something between them uses the name, also through a function, the hint is another one. The same goes if
the name is also defined above the definition, and something between that one and the last one uses it, or if `del` or
`except … as` would delete a value that's moved to above it:

```console
LIMIT has more than one value in m.py, and page = LIMIT * 2 uses it in between, so moving them would change that. In the generator, give function 'g' a name of its own for what it needs. --overwrite can't replace it.
```

A line that isn't the same doesn't help. In Python, with `LIMIT = 7` or `LIMIT: int = 5` above `g`, the run would
still add `LIMIT = 5` below, so it's the same conflict, with the same line to put there. The message then adds
`The LIMIT = 7 above it isn't the same.` In TypeScript, another `const LIMIT` is already a conflict of its own,
since a file can't have two.

#### What moves with it

| | |
|---|---|
| Decorators | They're part of the definition, so they move, and are updated, with it |
| A comment directly above it, without a blank line in between | Moves with it, also if the user wrote it |
| A comment above that, with a blank line in between | Stays, since it may be a heading for what follows |
| `#!`, an encoding, a license or another header at the top of the file, and the markers of regions | Stay |
| A comment at the end of a `const`'s line | Moves with it |
| Comments inside it | As for any update, moved or not: one that someone added stops the run ([ADR-0037](0037-comments-that-someone-added-to-a-definition.md)). |

The blank lines around it are those of newly inserted code, and none are left behind where it was.

#### What TypeScript adds

| | |
|---|---|
| A field of a class, inserted with `Class("C")` | Its value counts, as a `const`'s does. If it's static, it can need another static field of the class, as `C.base` or `this.base`, and names of the file. If it isn't, only `this.base` counts, since it runs for each instance, but the fields of one run in order |
| `let limit;`, with `limit = 5` further down | The first statement that gives it a value is what's needed. If there's none outside functions, it's the `let` |
| Other code on the same line, as in `const a = 1; const g = make(LIMIT);` | Only whole lines move, so that's a conflict: `since there's other code on its line`. Code after what it needs is no problem, unless it's the closing brace of the body |
| Code without semicolons | A `;` is added where two statements that the move puts next to each other would be read as one |
| `new Promise(…)`, a tagged template, `(function () { … }).call(x)` | They're calls, so a function in them may be needed |
| A function in JSX, as in `<List render={() => LIMIT} />` | Doesn't count, since making an element doesn't call it |
| A `const enum` further down | It counts, as any enum does. Most compilers put its values in place, so nothing would fail, but that depends on how the project is compiled, which the file doesn't show |
| Names in a block | A parameter, a `catch (e)`, a `for (const x …)`, and a `const`, `let`, `class` or `function` in braces aren't names of the file. A `var` in a block is, unless it's in a function |

In messages a `const`, `let`, `var` or field is called `variable 'lim'`, as elsewhere. In the hint, semicolons can
differ as well. The blank lines are those of inserted code in TypeScript: none between two `const` s, and one around a
class.

#### Edits that other runs made

- **In the definition**, such as a line added with `Function("g")` or `Class("C")`: such a run stops as it does today,
  before anything moves. joinwright can't tell another run's edit from a change made by hand, so it's a hand
  edit. `--overwrite` replaces the definition without that edit, and `--keep` leaves it as it is, where it is.
  So no move ever takes along, or loses, an edit that wasn't lost already.
- **Next to it**, such as a statement added with `Function("g")` and `position="after"`: it stays where it is. If it
  uses the definition, it's in the way, and that's a conflict. The run that made it finds it by its
  code and not by its place, so it doesn't add it again.
- **The records don't change** other than for the new code. `status`, `prune` and the next run find the definition
  by its name, wherever it is in the same body.

#### What it doesn't see

- **What a call in the definition reaches.** In `def g(n=load()):`, `load` counts, but not what `load`'s own code needs.
- **A name that's newly used in the body, with a call in between.** With `def g(): return LIMIT`, `x = g()` and
  `LIMIT = 5`, in that order, the file fails, but the definition itself needs nothing. The same goes for a class with
  a new instance field, and `new C()` in between.
- **A use in between that doesn't name the function or class**, such as `app.run()`, where `app` is an object
  whose class uses the definition, or a decorator that calls what it decorates.
- **A value that changes without being assigned**, such as `SIZES.append(3)` in between, or a function in between that
  assigns a `global`.
- **In TypeScript, a `function` that becomes a `const`.** `const g = () => 1` isn't there from the start, so an
  `x = g()` above it now fails. It needs nothing below it, so it's updated where it is.
- **Types that a decorator needs at run time**, with TypeScript's `emitDecoratorMetadata`: a class in the type of a
  constructor's parameter then has to be above. Whether the project uses that isn't in the file.
- **Another run of the same `regenerate`** that adds the name later. Each run looks at the file as it leaves it.
- **A definition that's added for the first time.** Where it goes is up to the generator.
- **A file with syntax that's newer than the Python that runs joinwright.** The definition is then updated where it is.

## Alternatives considered

- **Replace if they're the only old and the only new one**, as the roadmap had it, for every statement or for
  those the table doesn't name. It would replace `Cors` with `Metrics` and `E` with `B`, and does nothing
  for a generator that adds three routers.
- **Replace a block, such as an `if`, that has the same first line.** What's in it may be about something else,
  as with `Cors` and `Metrics`. It can be added once a real generator needs it.
- **The same function and first argument.** Too loose when the first argument is the app.
- **The generator names its statements**: `InsertInto(..., id="router")`. Exact, but every author has to do it
  before the first release that needs it, and the manifest needs a field. It can still be added.
- **Only warn about an import that changes a name.** The file is then already wrong.

For definitions:

- **Move what it needs up instead.** It would often avoid the conflict, but what's needed may be the user's, may need
  other things itself, and would leave the place that the generator chose.
- **Move what's in between too.** That's more and more of the user's code, for an order nobody asked for.
- **Update it in place, with a warning.** The file is then broken, and the warning is easy to miss.
- **Always move it to the end of the file.** Simpler, but more would be in between, so more conflicts.
- **Carry over the edits that other runs made in it.** It would solve more than this, but it's the 3-way merge.
- **Count every function that's passed to a call as needed for certain, or none.** The first would stop runs for
  each `default_factory`, and the second would leave files broken without a word.
- **Accept any definition of the name above it, whatever its value.** The hint would be simpler to follow, but the
  run would still add its own below, and the definition would use the other one.

## Consequences

- It's a rule that authors have to know, so the authoring guide gets the table.
- A generator that changes a keyword of a call without positional arguments leaves two calls, with a warning,
  until someone runs `prune`.
- Runs that pass today can stop at an import, so it goes under **Breaking** in the changelog, in a minor
  release.
- For definitions: a generator that adds a constant for a definition it already has should insert it with
  `Module()` and `position="start"`. It's then above the definition, and nothing moves. The authoring guide says
  so. A run that passes today, and leaves a broken file, can stop, so it goes under **Breaking** too.
