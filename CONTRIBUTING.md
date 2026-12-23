# Contributing to papaia-work

Thanks for considering a contribution to papaia-work! This document describes how to file issues, propose changes, and what is expected from contributors.

## Code of Conduct

Please follow common sense: be kind, assume good intent, and keep discussions focused on the project.

## Where to ask questions

- **General questions, ideas, brainstorming** → [GitHub Discussions](https://github.com/Fidonis/papaia-work/discussions)
- **Bugs, feature requests, documentation issues** → [GitHub Issues](https://github.com/Fidonis/papaia-work/issues), using the [issue templates](https://github.com/Fidonis/papaia-work/issues/new/choose)
- **Security vulnerabilities** → use [Private vulnerability reporting](https://github.com/Fidonis/papaia-work/security/advisories/new) instead of a public issue

## Reporting bugs and requesting features

We use GitHub Issue Forms. When you click *New issue*, you'll see these entry points:

- **Bug report** — for reproducible bugs
- **Feature request** — for new functionality or enhancements
- **Documentation** — for missing, wrong, or unclear docs
- **Question / Discussion** (link) — redirects to Discussions

Each form prefills the right labels and structure, so please use them rather than blank issues.

## Pull request workflow

1. Open or comment on the issue you intend to work on, so duplicate effort can be avoided.
2. Create a feature branch from `main` (or from the milestone branch `releases/<x.y.z>` the change is meant for). Branch naming:
   - `feat/<short-name>` — new features
   - `fix/<short-name>` — bug fixes
   - `docs/<short-name>` — documentation
   - `refactor/<short-name>` — refactoring without behavior change
   - `test/<short-name>` — adding or fixing tests
   - `ci/<short-name>` — CI/CD changes
   - `chore/<short-name>` — maintenance
3. Make your change in small, reviewable commits.
4. Open a pull request. The PR template is filled in automatically; please complete each section, especially **Linked issues**, **Type of change**, and **Test plan**.
5. CI runs the YAML lint (Yamllint), the back end's lint, type check and tests (Ruff, Mypy, Pytest), the front end's lint, type check, tests and build (Web), the Dockerfile lint (Hadolint), the license check, the scan of the images (Image scan, see [docs/release.md](docs/release.md#image-scans-before-a-release)) and the PR-title check. Address any failures. Once green, request a review.
6. PRs are merged via **Squash & Merge**. The PR title becomes the squash commit message — make sure it follows Conventional Commits (see below). Only the integration of a milestone branch into `main` at release time is a merge commit, so the squash commits of its pull requests stay visible.

## Commit and PR title convention

We use [Conventional Commits](https://www.conventionalcommits.org/) for PR titles, which are squashed into the merge commit.

Format: `<type>[(<scope>)][!]: <subject>`

| Type | Use for |
|---|---|
| `feat` | New user-facing feature (minor version bump) |
| `fix` | Bug fix (patch version bump) |
| `docs` | Documentation changes |
| `refactor` | Code change that neither fixes a bug nor adds a feature |
| `perf` | Performance improvement |
| `style` | Formatting only, no code change |
| `test` | Adding or fixing tests |
| `ci` | CI configuration |
| `build` | Build system / dependencies |
| `chore` | Maintenance tasks |
| `revert` | Reverts a previous commit |

Useful scopes are `bff`, `web`, `analysis`, `chat` and `settings`. A `!` after the type or scope marks a **breaking change** and triggers a major version bump.

The subject must be lowercase, in imperative mood (*"add"*, not *"added"* or *"adds"*), without a trailing period.

## Code style

- **Python (work-bff)** — [`ruff`](https://docs.astral.sh/ruff/) for linting, import order and formatting, [`mypy`](https://mypy-lang.org/) in strict mode, [`pytest`](https://docs.pytest.org/) for the tests. ruff's settings are in `ruff.toml` at the root (back end, tests and scripts), mypy's and pytest's in `src/work-bff/pyproject.toml`; the tests are in `tests/work-bff`.
- **TypeScript (work-web)** — ESLint with the React hooks rules, `tsc` in strict mode, [Vitest](https://vitest.dev/) with Testing Library for the tests in `tests/work-web`. The front end, its tests and ESLint form one npm workspace at the repository root.
- **YAML** — [`yamllint`](https://yamllint.readthedocs.io/) with the project `.yamllint`.
- **Dockerfiles** — [`hadolint`](https://github.com/hadolint/hadolint); the images run as the numeric user `999:999`.

Run the checks locally before pushing:

```bash
# From the repository root
uvx yamllint .
uv run --project src/work-bff ruff check .
uv run --project src/work-bff ruff format --check .

# Back end
cd src/work-bff
uv run mypy
uv run pytest -q
cd ../..

# Front end (npm workspace at the root)
npm ci
npm run lint
npm run typecheck
npm test
npm run build
```

## Local development

The [README](README.md) describes how to run the back end and the front end side by side
(`WORK_AUTH_MODE=dev` signs you in without an identity provider) and how to start the
containers.

## Add or change a text of the interface

The texts of the front end are in `src/work-web/src/i18n/de.ts` (German, formal "Sie") and
`src/work-web/src/i18n/en.ts` (English). German is the source: a new key goes into `de.ts`
first, and the type check fails until `en.ts` has it as well. The texts the model gets
(the base instructions and the analysis context) are in `src/work-bff`, in German and English
side by side; change both.

## Update the license list

`THIRD_PARTY_LICENSES.md` lists the dependencies of both components and of the browser
checks (`scripts/browser/package-lock.json`) with their licenses, checked against the shared
license policy of papaia-kit. CI fails when it no longer matches the lock files; a pull
request that changes a dependency regenerates it from the repository root with

```bash
uv run --project src/work-bff papaia-kit licenses render --python-project src/work-bff \
  --npm-lock package-lock.json --npm-lock scripts/browser/package-lock.json \
  --output THIRD_PARTY_LICENSES.md
```

A package whose license is allowed only with an exception, or whose metadata is empty or
ambiguous, needs an entry in `license-exceptions.toml`.

## License of your contributions (Inbound = Outbound)

This project is published under the [MIT license](LICENSE). By submitting a pull request, comment with a code suggestion, or any other contribution to this repository, **you agree that your contribution is licensed under the same MIT license** that the project itself uses ("Inbound = Outbound"). No separate Contributor License Agreement (CLA) is required.

You also confirm that:

- You have the right to license the contribution under MIT.
- Your contribution does not knowingly infringe a third party's copyright, patent or trademark.

### Copyleft licenses are not accepted

To keep the project freely redistributable under MIT, **contributions containing or directly depending on code under a copyleft license are not accepted** without prior written approval from the Fidonis management. This includes (non-exhaustive list):

- GNU General Public License (GPL), any version
- GNU Lesser General Public License (LGPL), any version
- GNU Affero General Public License (AGPL), any version
- Mozilla Public License (MPL) 2.0 when used in a way that would make the project a covered work
- Server Side Public License (SSPL)
- European Union Public Licence (EUPL)

## Trademarks

"Fidonis" and "papaia-work" are trademarks of Fidonis GmbH. See [TRADEMARK.md](TRADEMARK.md) for the rules on how you may and may not use them.

---

Thanks again for contributing!
