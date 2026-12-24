# Showcase fixture projects

Small projects that `README.md`, `docs/showcase.md` and `docs/authoring.md` run joinwright
against. `scripts/update_showcase.py` copies a project to a temporary directory before each session, so these files are never
changed. Edit them, then run `uv run python scripts/update_showcase.py` to regenerate the
documents.

- `starter/`: an empty project, for the built-in `license` generator.
- `local-generators/`: project-local generators, one of which replaces the built-in
  `license`.
- `mistakes/`: generators with deliberate bugs, to show the error messages.
- `formatting/`: formatter commands configured in `pyproject.toml`.
- `editing/`: a small FastAPI app whose `app/main.py` a project-local generator edits. It's also
  what the authoring guide's tutorial builds, tests included.
- `typescript/`: a small Express app whose `src/app.ts` and `src/nav.ts` a project-local generator
  edits.
- `authoring/`: the generators in the authoring guide's reference sections.
- `config/`: a `pyproject.toml`, a `package.json` and a CI workflow that a project-local
  generator edits as data, and a README with a marked region it fills.
- `changing/`: two generators to run again with other options.
- `cleanup/`: a generator with an option to turn off, for `prune` and the checks.
