# Releasing joinwright

Releases are published by [`.github/workflows/publish.yml`](.github/workflows/publish.yml)
using PyPI [Trusted Publishing](https://docs.pypi.org/trusted-publishers/), so no API
token is stored anywhere.

| Trigger | Uploads to | GitHub environment |
|---|---|---|
| "Run workflow" on the Actions tab (`workflow_dispatch`) | TestPyPI | `testpypi` |
| Publishing a GitHub Release | PyPI | `pypi` (needs approval) |

## Cutting a release

1. **Bump the version** in `pyproject.toml` (`[project].version`), then run `uv lock`
   so `uv.lock` picks up the new version. In 0.x, a release that breaks something public is
   a minor one ([ADR-0029](docs/decisions/0029-the-public-api-and-what-stays-stable-in-0-x.md)).
2. **Update `CHANGELOG.md`** with what changed, breaking changes under *Breaking*, and
   the release's date in its heading.
3. **Open a PR**, let CI pass, and merge it to `main`.
4. **Dry run on TestPyPI** (optional but recommended): Actions → *Publish* →
   *Run workflow* on `main`. Check the result at
   <https://test.pypi.org/project/joinwright/>.
   - TestPyPI never accepts the same file twice, so this only works once per version.
5. **Create the release**: on GitHub, *Releases → Draft a new release*, with a new tag
   `vX.Y.Z` on `main` matching the `pyproject.toml` version exactly (the workflow fails
   if they differ). Publish it.
6. **Approve the deployment**: the *Upload to PyPI* job waits for a required reviewer on
   the `pypi` environment. Open the workflow run and choose *Review deployments →
   Approve*.
7. **Check** <https://pypi.org/project/joinwright/> shows the new version, and that
   `uvx joinwright@X.Y.Z --version` prints it. On the project page, the *Provenance* of each
   file (*Download files* → *view details*) should name the environment `pypi`.

A version on PyPI can't be re-uploaded or replaced. If a release is broken, yank it on
PyPI and release a new version.

## One-time setup

What has to exist outside this repository for publishing to work.

### GitHub

- Environments under *Settings → Environments*:
  - `pypi`, with a required reviewer (a maintainer).
  - `testpypi`, with no rules.

### PyPI and TestPyPI

On each of pypi.org and test.pypi.org, the `joinwright` project has a trusted publisher
(*Manage project → Publishing*) with:

| Field | pypi.org | test.pypi.org |
|---|---|---|
| Owner | `joinwright` | `joinwright` |
| Repository | `joinwright` | `joinwright` |
| Workflow | `publish.yml` | `publish.yml` |
| Environment | `pypi` | `testpypi` |

Setting the environment means only the job running in that environment can publish, so
the required reviewer on `pypi` can't be bypassed.
