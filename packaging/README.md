# KALDRAX packaging entry points

This directory and the CI workflows own every supported way to ship KALDRAX.

## Windows frozen engine — `packaging/windows/`

- `build.ps1` — freezes the Python CLI with pinned PyInstaller into a one-folder
  distribution at `build/windows/kaldrax-engine/` (run on a Windows x64 runner with
  the Python 3.13 toolchain from `requirements-build.txt`).
- `smoke.ps1` — smoke-tests the frozen CLI (`--help`, offline demo, deterministic
  evaluator benchmark) without provider credentials.
- `installer-smoke.ps1` — installs the packaged MSI/NSIS and verifies the bundled
  `kaldrax-engine/` resource resolves inside the installed app.
- `entrypoint.py` — PyInstaller entry point for the frozen CLI.
- The frozen engine is bundled into Windows installers only, via
  `desktop/src-tauri/tauri.windows.conf.json` (see ADR 0014).

## Desktop (Tauri 2) bundles per platform

- Windows: `msi` + `nsis`, CI job `windows-engine-package` in `.github/workflows/ci.yml`
  (`npm run desktop:build -- --bundles msi,nsis`), bundles the frozen engine.
- Linux: `appimage` + `deb`, CI job `desktop-package-linux`
  (`npx tauri build -- --bundles appimage,deb`); no frozen engine — the app uses a
  source checkout / operator-configured engine via `verify_engine`.
- macOS: `dmg` + `app`, CI job `desktop-package-macos`
  (`npx tauri build -- --bundles dmg,app`); same engine story as Linux.
- Artifacts land under `desktop/src-tauri/target/release/bundle/` and are uploaded as
  workflow artifacts. All installers are currently unsigned (ADR 0014).

## Docker verification image — `docker/verification.Dockerfile`

Prebuilt image with Python 3.11 + 3.13 (each with pytest), Node.js/npm, and the locked
desktop frontend dependencies; used by the `full` verification profile
(`kaldrax team --workspace . --verify-module full`) and by the CI Docker sandbox checks.
Build it once from the repository root before starting a full-profile run.

## PyPI — `.github/workflows/release.yml`

On pushes of tags matching `v*.*.*` (or manual `workflow_dispatch`), the workflow builds
the wheel + sdist with `python -m build`, checks them with `twine check`, and publishes
to PyPI via GitHub OIDC trusted publishing (`pypa/gh-action-pypi-publish@release/v1`,
`environment: pypi`, no stored token). Before first use, configure the PyPI project
`kaldrax` with this repository, workflow, and `pypi` environment as a trusted publisher.
