# ADR 0014: Cross-Platform Desktop Packaging and PyPI Distribution

- **Status:** Accepted
- **Date:** 2026-11-29

## Context

ADR 0013 shipped a Windows x64 prototype that bundles a PyInstaller-frozen Python engine as a Tauri resource (`../../build/windows/kaldrax-engine/` → `kaldrax-engine/`). That resource mapping lived in the base `desktop/src-tauri/tauri.conf.json`, which meant every platform build — including Linux and macOS — required the Windows-only frozen engine directory to exist, and `bundle.targets` was hard-coded to `["msi", "nsis"]`.

The desktop app is a Tauri 2 application whose Rust bridge (`verify_engine` in `desktop/src-tauri/src/lib.rs`) already supports two engine modes: a packaged engine resolved from the Tauri resource directory when present, and a developer/operator mode that runs a selected source checkout with a selected Python interpreter (`engine_path` + `python_executable`). The frozen engine is currently only built for Windows (see `packaging/windows/`); PyInstaller output is platform-specific.

The Python package itself (`pyproject.toml`) had no PyPI classifiers or project URLs, and there was no release workflow publishing it to PyPI.

## Decision

1. **Bundle targets per platform.** Set `bundle.targets` to `"all"` in the base `tauri.conf.json`; each CI job passes explicit `--bundles` for its platform:
   - Windows CI: `--bundles msi,nsis` (unchanged, see `windows-engine-package` in `.github/workflows/ci.yml`)
   - Linux CI (`desktop-package-linux`, `ubuntu-latest`): `--bundles appimage,deb`
   - macOS CI (`desktop-package-macos`, `macos-latest`): `--bundles dmg,app`

2. **Windows-only engine resource via platform config.** Move the frozen-engine resource mapping out of the base config into a new `desktop/src-tauri/tauri.windows.conf.json`, which Tauri v2 automatically merges over the base config on Windows only:
   ```json
   { "bundle": { "resources": { "../../build/windows/kaldrax-engine/": "kaldrax-engine/" } } }
   ```
   The base config keeps only the cross-platform `benchmarks/` resource (`../../benchmarks/` → `benchmarks/`). On macOS/Linux the packaged app therefore has no bundled engine; `verify_engine` falls back to a source checkout or an operator-configured engine path, which is the existing supported behavior. Linux/macOS packaging jobs no longer require `build/windows/kaldrax-engine/`.

3. **WebView2 install mode.** Set `bundle.windows.webviewInstallMode` to `{ "type": "downloadBootstrapper", "silent": true }` explicitly in the base config (previously the implicit default; the Tauri v2 config field is the object form of `webviewInstallMode`). Target users are engineers on Windows 10/11 where the WebView2 runtime is preinstalled or fetched quickly at install time. The fully-offline `offlineInstaller` mode remains a documented opt-in build variant; it embeds the WebView2 bootstrapper/installer payload and adds roughly 127 MB to the installer, so it is not the default.

4. **PyPI distribution via trusted publishing.** Add `.github/workflows/release.yml` that triggers on pushes of tags matching `v*.*.*` and on `workflow_dispatch`. It builds the wheel+sdist with `python -m build`, validates them with `twine check`, and publishes with `pypa/gh-action-pypi-publish@release/v1` using GitHub OIDC trusted publishing (`id-token: write`, no stored password/token) into a GitHub environment named `pypi`. Before first use the PyPI project must be configured with this repository, workflow, and environment as a trusted publisher.

## Rationale

- Tauri v2's `tauri.<platform>.conf.json` merge keeps platform-specific payloads out of cross-platform builds; keeping the frozen engine Windows-only lets Linux/macOS CI package the desktop shell without a Windows PyInstaller artifact.
- `bundle.targets: "all"` plus explicit `--bundles` per CI job means each runner only builds bundles it can actually produce, instead of failing on foreign targets.
- `downloadBootstrapper` keeps default installer size small for the expected Windows 10/11 engineer audience; `offlineInstaller` stays available as an opt-in for offline/air-gapped deployments at ~+127 MB.
- OIDC trusted publishing removes long-lived PyPI tokens from GitHub secrets and lets the `pypi` environment enforce protection rules on production publishes.

References:
- Tauri v2, [Configuration Files — platform-specific config](https://v2.tauri.app/develop/configuration-files/) (`tauri.<platform>.conf.json` merge).
- Tauri v2, [Windows Configuration — webviewInstallMode](https://v2.tauri.app/develop/msi-vs-nsis/): config key is `bundle.windows.webviewInstallMode`.
- PyPI, [Trusted Publishers](https://docs.pypi.org/trusted-publishers/).

## Consequences

- The frozen Python engine remains Windows-only; on macOS/Linux the packaged desktop resolves the engine from a source checkout or an operator-configured path through the existing `verify_engine` flow. Freezing the engine for macOS/Linux (PyInstaller one-folder builds on those platforms, added via `tauri.macos.conf.json` / `tauri.linux.conf.json`) is future work.
- Windows installers still ship MSI+NSIS; Linux ships AppImage+deb; macOS ships dmg+app. Each platform's artifacts are uploaded by its own CI job.
- All installers remain **unsigned**; code-signing (Windows Authenticode, macOS Developer ID + notarization, Linux signing keys) is a separate future decision.
- WebView2 `downloadBootstrapper` requires network access at install time on machines without the WebView2 runtime; operators needing fully offline installs can build with `offlineInstaller` (+~127 MB).
- The first `v*.*.*` tag publish requires manual PyPI trusted-publisher configuration for the GitHub repository/workflow/`pypi` environment; until then the `publish` job will fail closed.
- `pyproject.toml` gained only metadata (classifiers, URLs); dependencies and version are unchanged, and no `license` field was added because the repository has no LICENSE file.
