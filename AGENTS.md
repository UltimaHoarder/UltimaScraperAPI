# Notes for coding agents

`ultima-scraper-api` is the site client library behind UltimaScraper: sign-in,
profiles, posts, messages, media and DRM for each supported site. Its main
consumer is `ultima-scraper-backend`; UltimaScraper's notes
(`../UltimaScraper/AGENTS.md`) cover how the repositories fit together.

## Code

- Python 3.13 or newer; the package passes strict pyright (`typings/` holds
  stubs).
- Each site builds its URLs from its `urls.py` `APIRoutes`, and is registered
  once in `SITE_APIS`. `apis/site_contract.py` is what the backend reads from every
  site API, and the tests check every site against it.
- The `iter_*` methods page through `apis/pagination.py`; reuse it for new ones.
- DRM keys and player secrets are read at run time, never stored in the
  repository.

## Tests and docs

- `uv run pytest -q tests`. Test files are named `*_test.py`. Tests mock the
  sites: never make requests to a real site from a test.
- Requests to real sites with real accounts need the owner's OK first, and
  must be paced: sites suspend accounts that look automated.
- Docs are the Zensical site in `docs/` (`uv run --only-group docs zensical
  build --strict`). Each release adds a section to `docs/about/changelog.md`.

## Working here

- More than one agent may edit this checkout at the same time. Commit only
  your own files (`git commit -- <paths>`); never commit, stash, revert or
  check out changes you didn't make. Prepare releases in a detached worktree
  from `origin/main`.
- Never log or print credentials, cookies, tokens or signed media URLs. Use
  made-up values in tests and docs (`192.0.2.x`, `example.test`).

## Releases

Tags and PyPI uploads need the maintainer's approval.

- A release is a "Release X.Y.Z" commit (the version in `pyproject.toml` and
  `uv lock`), then an annotated tag `vX.Y.Z` pushed to GitHub. `publish.yml`
  builds it with `uv build --no-sources` and publishes it to PyPI through
  trusted publishing.
- Order: DB archive and API, then the backend (raising its minimums), then
  UltimaScraper, which pins the release commits in
  `release/components.lock.json` for its images.
- Sibling packages come from git in `[tool.uv.sources]`. Plain `uv lock`
  keeps the commits already locked: use `uv lock -P <package>` to move one.
- A new third-party dependency breaks UltimaScraper's image build until this
  package is released and UltimaScraper is relocked.
