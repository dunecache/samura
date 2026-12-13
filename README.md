# Samura

OpenCode embedded in a stripped Termux fork for Android — a single-purpose
app (applicationId `dev.samura`) with a custom minimal bootstrap, no
terminal, and OpenCode driven over the Agent Client Protocol by a
service-owned subprocess.

## Repositories

| Repo | Role |
|---|---|
| `dunecache/samura` (this repo) | Design specs, implementation plans, ACP spike fixtures, captured reference artifacts |
| [`dunecache/samura-app`](https://github.com/dunecache/samura-app) | termux-app fork — the Android app (`dev.samura`); own repo seeded from upstream `termux/termux-app` history |
| [`dunecache/samura-packages`](https://github.com/dunecache/samura-packages) | termux-packages fork — builds the stripped bootstrap, published as GitHub releases |

## Design

- Spec: [`docs/superpowers/specs/2026-12-13-acp-backend-restructure-design.md`](docs/superpowers/specs/2026-12-13-acp-backend-restructure-design.md)
- Plan: [`docs/superpowers/plans/2026-12-13-acp-backend-restructure.md`](docs/superpowers/plans/2026-12-13-acp-backend-restructure.md)

Backend: the app service owns exactly one `opencode acp` process (musl
loader, stdio pipes, no PTY) plus its Python proxy on port 18080. The
product UI is a later project on top of that backend.
