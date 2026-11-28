# Contributing to HorneroOS Playground

Thank you for helping improve how people try HorneroOS.

## Scope & Boundaries

Keep changes cleanly separated across the HorneroOS repositories:

- **Put in `HorneroOS/playground`:** VM launcher scripts, hypervisor templates, demo guest overlays, presenter CLI, browser session orchestrator, WebRTC/noVNC streaming glue, web launcher UI, DistroSea/Quickget metadata, and Terraform modules.
- **Do NOT duplicate here:**
  - Package pins or ISO build pipelines (belong in `HorneroOS/installer`).
  - Edition package catalogues or `horneroctl` CLI code (belong in `HorneroOS/hornero`).
  - Automated acceptance scenarios, QMP drivers, or visual anchors (belong in `HorneroOS/qa`).
  - VM-specific environment hacks inside production desktop defaults (belong in `demo/` here, never `HorneroOS/config`).

## Coding Standards

- **English only** for code, comments, commit messages, documentation, and templates.
- **Python (`browser/orchestrator/`):** Python 3.12+, type annotations, **stdlib-only runtime dependencies**, zero shell interpolation (`subprocess.run([...], shell=False)`), strict path-traversal and input validation.
- **Shell scripts:** `#!/usr/bin/env bash` with `set -euo pipefail`, double-quoted expansions, clean `--help` and `--dry-run` flags where applicable, and zero `shellcheck` warnings.
- **No fake simulations:** Never mock out real HorneroOS behavior in user-facing UIs. Use explicit `--dry-run` flags for testability and report real hardware/hypervisor caveats honestly.
- **No hardcoded secrets:** Never commit API keys, Turnstile secrets, TURN passwords, or private keys.

## Local Verification

Run the full check suite before opening a pull request:

```bash
python3 -m pytest -q
ruff check .
shellcheck launchers/*/*.sh launchers/quickemu/quickget-horneroos.snippet.sh \
  demo/apply-demo-overlay.sh demo/hornero-presenter \
  browser/streaming/webrtc/guest-stream-agent.sh \
  browser/streaming/novnc/start-wayvnc-bridge.sh
terraform fmt -check -recursive infra/terraform
```

## Commit Style

Use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat(launchers): add VirGL auto-detection fallback`
- `fix(orchestrator): enforce sliding-window rate limit cleanup`
- `docs(readme): update Hetzner slot sizing`
- `ci: add terraform fmt check`
