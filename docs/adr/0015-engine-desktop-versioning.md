# ADR 0015: Declare an Engine–Desktop Version Compatibility Range

- **Status:** Accepted
- **Date:** 2026-11-29

## Context

The desktop shell (`desktop/package.json`) is versioned independently from the Python engine (`src/kaldrax/__init__.py`, currently `__version__ = "0.6.0"`). The desktop is `0.1.0` while the engine is `0.6.0`, and nothing today prevents the desktop from driving an engine whose command/JSON contracts have drifted from what the UI expects.

The Rust bridge's `verify_engine` command already returns an `EngineStatus` that includes `engineVersion`, so the desktop can know exactly which engine build it is talking to. What is missing is a declared, machine-readable policy that says which engine versions this desktop build supports, and UI behavior that surfaces a mismatch instead of failing later with confusing protocol errors.

## Decision

1. The desktop declares the compatible engine versions as a semver range in `desktop/package.json` under a top-level `kaldraxEngine` field:

   ```json
   "kaldraxEngine": {
     "compatibleRange": ">=0.6.0 <0.7.0"
   }
   ```

2. `desktop/src/lib/engine.ts` exports two pure helpers:
   - `engineVersionSatisfies(version: string, range: string): boolean` — a minimal semver comparator supporting ranges of the form `>=X.Y.Z <A.B.C` (any mix of `>=`, `<=`, `>`, `<`, `=`/`==` comparators separated by whitespace) and a bare `X.Y.Z` meaning exact match. Versions are parsed as `[major, minor, patch]` tuples; a leading `v` and prerelease/build suffixes are tolerated and ignored for comparison.
   - `getEngineCompatibleRange(): string` — reads `kaldraxEngine.compatibleRange` from `package.json` (via a JSON import, so the range is declared in exactly one place).

3. The `Kaldrax` page computes compatibility wherever `verify_engine` results are stored:

   ```ts
   const engineCompatible = engineStatus?.connected
     ? engineVersionSatisfies(engineStatus.engineVersion ?? "", getEngineCompatibleRange())
     : true;
   ```

   When the engine is connected but outside the range, the UI shows a persistent, error-styled warning banner at the top of the content area (inline-styled, using the existing `kx-alert kx-alert--error` classes) and fires an error toast through the existing `useToast` system. The banner names the detected version and the supported range.

4. Engine and desktop versions are bumped together per release: desktop `0.1.0` pairs with engine `0.6.x`, and `compatibleRange` is updated in the same commit whenever the engine contract changes in a way the desktop does not support.

## Rationale

- Declaring the range in `package.json` keeps the policy next to the desktop's own version and makes it visible to release tooling; a hardcoded constant inside `engine.ts` would drift silently.
- `verify_engine` already reports `engineVersion`, so the check adds no new IPC surface and runs on every existing verify/poll path.
- A range (`>=0.6.0 <0.7.0`) rather than a pin allows engine patch releases within `0.6.x` while excluding `0.7.0`, where breaking contract changes are expected. The minor-version ceiling encodes "desktop 0.1.0 speaks engine 0.6.x."
- A minimal in-repo comparator avoids adding a semver dependency for two comparators; the accepted range syntax is deliberately restricted (space-separated comparators over `X.Y.Z` literals, or one bare `X.Y.Z`) so the parser stays auditable.

## Consequences

- Unsigned or incompatible engines can still be used in development by ignoring the warning banner/toast; the UI does not hard-block local runs. Packaged builds enforce the policy: the bundled engine is built from the paired engine release, and any mismatch (for example a swapped-in unsigned engine reporting an out-of-range version) is surfaced as a blocking-style warning at startup.
- When the engine contract changes, `compatibleRange` must be bumped in the same release commit as the desktop version; otherwise users see the warning on a legitimately paired engine.
- An empty or missing `compatibleRange` is treated as "no constraint" (compatible) so a malformed manifest degrades to warn-free behavior in dev rather than locking users out.
- The check is client-side only; it is a compatibility guard, not a security boundary. Engine authenticity/signing remains a separate concern (see ADR 0013 packaging notes).
