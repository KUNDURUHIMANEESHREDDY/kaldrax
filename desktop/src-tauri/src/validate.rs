//! Pure validation helpers shared by the KALDRAX desktop commands.
//!
//! Everything in this module is free of Tauri runtime state so it can be
//! unit-tested directly (and from `tests/ipc.rs` through the public crate
//! API). `lib.rs` delegates to these helpers to keep the command layer thin.

use std::path::{Path, PathBuf};

/// Maximum size (in bytes) accepted for a staged text file: 1 MB.
pub const MAX_TEXT_FILE_BYTES: u64 = 1_000_000;

/// File extensions the desktop bridge is willing to read or stage as text.
pub const SUPPORTED_TEXT_EXTENSIONS: &[&str] = &[
    "py", "txt", "md", "json", "toml", "yaml", "yml", "xml", "csv", "tsv", "rs", "ts", "tsx", "js",
    "jsx", "mjs", "cjs", "css", "scss", "less", "html", "htm", "svg", "ini", "cfg", "conf", "lock",
    "sh", "bash", "zsh", "ps1", "bat", "cmd", "sql", "c", "h", "cpp", "hpp", "cc", "java", "kt",
    "go", "rs", "vue", "svelte", "env", "gitignore", "dockerfile",
];

/// Sandbox resource bounds enforced by the desktop bridge.
pub const SANDBOX_MIN_TIMEOUT_SECONDS: u8 = 1;
pub const SANDBOX_MAX_TIMEOUT_SECONDS: u8 = 120;
pub const SANDBOX_MIN_MEMORY_MB: u16 = 64;
pub const SANDBOX_MAX_MEMORY_MB: u16 = 1024;
pub const SANDBOX_MIN_CPU_COUNT: f32 = 0.25;
pub const SANDBOX_MAX_CPU_COUNT: f32 = 2.0;
pub const SANDBOX_MIN_PIDS_LIMIT: u16 = 16;
pub const SANDBOX_MAX_PIDS_LIMIT: u16 = 128;

/// Sandbox limits after they have passed validation.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SandboxLimits {
    pub timeout_seconds: u8,
    pub memory_mb: u16,
    pub cpu_count: f32,
    pub pids_limit: u16,
}

/// A run identifier may only contain ASCII alphanumerics and dashes.
///
/// This is the check used by `get_run_report` before any filesystem access.
pub fn is_valid_run_id(id: &str) -> bool {
    !id.is_empty()
        && id.chars()
            .all(|character| character.is_ascii_alphanumeric() || character == '-')
}

/// Resolve `<runs_dir>/<run_id>.json` and guarantee the canonical path stays
/// inside `runs_dir` (path-traversal guard used by `get_run_report`).
///
/// The base directory is canonicalized as well: on Windows the uncanonical
/// form can differ in case or use a short (8.3) name, which would make a
/// correct `starts_with` check fail spuriously.
pub fn safe_runs_path(runs_dir: &Path, run_id: &str) -> Result<PathBuf, String> {
    let base = runs_dir
        .canonicalize()
        .map_err(|_| "Run report directory was not found.".to_string())?;
    let candidate = base.join(format!("{run_id}.json"));
    let canonical = candidate
        .canonicalize()
        .map_err(|_| "Run report was not found.".to_string())?;
    if !canonical.starts_with(&base) {
        return Err("Run report path is outside the engine artifacts directory.".to_string());
    }
    Ok(canonical)
}

/// Check the 1 MB size cap and the supported text suffix for a staged file.
///
/// Used by repository apply staging and sandbox input staging.
pub fn is_text_file_allowed(path: &Path, size: u64) -> Result<(), String> {
    if size > MAX_TEXT_FILE_BYTES {
        return Err(format!(
            "File exceeds the 1 MB limit ({size} bytes): {}",
            path.display()
        ));
    }
    let extension = path
        .extension()
        .and_then(|extension| extension.to_str())
        .map(|extension| extension.to_ascii_lowercase());
    match extension.as_deref() {
        Some(extension) if SUPPORTED_TEXT_EXTENSIONS.contains(&extension) => Ok(()),
        _ => Err(format!(
            "Unsupported file type for staged text file: {}",
            path.display()
        )),
    }
}

/// Reject sandbox limits outside the supported ranges.
///
/// Mirrors the inline range check previously in `start_sandbox_run`.
pub fn validate_sandbox_limits(
    timeout_seconds: u8,
    memory_mb: u16,
    cpu_count: f32,
    pids_limit: u16,
) -> Result<SandboxLimits, String> {
    if !(SANDBOX_MIN_TIMEOUT_SECONDS..=SANDBOX_MAX_TIMEOUT_SECONDS).contains(&timeout_seconds)
        || !(SANDBOX_MIN_MEMORY_MB..=SANDBOX_MAX_MEMORY_MB).contains(&memory_mb)
        || !(SANDBOX_MIN_CPU_COUNT..=SANDBOX_MAX_CPU_COUNT).contains(&cpu_count)
        || !(SANDBOX_MIN_PIDS_LIMIT..=SANDBOX_MAX_PIDS_LIMIT).contains(&pids_limit)
    {
        return Err("Sandbox limits are outside the supported ranges.".to_string());
    }
    Ok(SandboxLimits {
        timeout_seconds,
        memory_mb,
        cpu_count,
        pids_limit,
    })
}

/// Clamp sandbox resource limits into the supported ranges.
///
/// Returns `(memory_mb, cpu_count, pids_limit)` after clamping to
/// 64–1024 MB, 0.25–2.0 CPU and 16–128 PIDs.
pub fn clamp_sandbox_limits(memory_mb: u16, cpu_count: f32, pids_limit: u16) -> (u16, f32, u16) {
    (
        memory_mb.clamp(SANDBOX_MIN_MEMORY_MB, SANDBOX_MAX_MEMORY_MB),
        cpu_count.clamp(SANDBOX_MIN_CPU_COUNT, SANDBOX_MAX_CPU_COUNT),
        pids_limit.clamp(SANDBOX_MIN_PIDS_LIMIT, SANDBOX_MAX_PIDS_LIMIT),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_dir(tag: &str) -> PathBuf {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("clock is available")
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("kaldrax-validate-{tag}-{unique}"));
        fs::create_dir_all(&dir).expect("temp dir is created");
        dir
    }

    #[test]
    fn run_ids_accept_alphanumerics_and_dashes() {
        assert!(is_valid_run_id("abc-123"));
        assert!(is_valid_run_id("ABC"));
        assert!(is_valid_run_id("0"));
        assert!(is_valid_run_id("a-b-c-d"));
    }

    #[test]
    fn run_ids_reject_empty_and_special_characters() {
        assert!(!is_valid_run_id(""));
        assert!(!is_valid_run_id("../evil"));
        assert!(!is_valid_run_id("a/b"));
        assert!(!is_valid_run_id("a\\b"));
        assert!(!is_valid_run_id("with space"));
        assert!(!is_valid_run_id("under_score"));
        assert!(!is_valid_run_id("dot.json"));
        assert!(!is_valid_run_id("üñí"));
        assert!(!is_valid_run_id("C:\\absolute"));
    }

    #[test]
    fn safe_runs_path_resolves_existing_report_inside_runs_dir() {
        let root = temp_dir("runs-ok");
        let runs = root.join("runs");
        fs::create_dir_all(&runs).unwrap();
        fs::write(runs.join("abc-1.json"), b"{}").unwrap();

        let resolved = safe_runs_path(&runs, "abc-1").expect("existing report resolves");
        let runs_canonical = runs.canonicalize().unwrap();
        assert!(resolved.starts_with(&runs_canonical));
        assert_eq!(resolved, runs.join("abc-1.json").canonicalize().unwrap());

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn safe_runs_path_rejects_missing_report() {
        let root = temp_dir("runs-missing");
        let runs = root.join("runs");
        fs::create_dir_all(&runs).unwrap();

        let error = safe_runs_path(&runs, "does-not-exist").expect_err("missing report fails");
        assert!(error.contains("not found"), "unexpected error: {error}");

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn safe_runs_path_blocks_dotdot_traversal_to_existing_file() {
        let root = temp_dir("runs-dotdot");
        let runs = root.join("runs");
        fs::create_dir_all(&runs).unwrap();
        // A file that exists OUTSIDE the runs directory.
        fs::write(root.join("evil.json"), b"{}").unwrap();

        let error = safe_runs_path(&runs, "../evil").expect_err("traversal must be rejected");
        assert!(
            error.contains("outside the engine artifacts directory"),
            "unexpected error: {error}"
        );

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn safe_runs_path_blocks_absolute_path_escape() {
        let root = temp_dir("runs-abs");
        let runs = root.join("runs");
        fs::create_dir_all(&runs).unwrap();
        let outside = root.join("outside.json");
        fs::write(&outside, b"{}").unwrap();
        // An absolute run_id makes `runs_dir.join(...)` replace the base path.
        let absolute_id = outside
            .to_string_lossy()
            .trim_end_matches(".json")
            .to_string();

        let error = safe_runs_path(&runs, &absolute_id).expect_err("absolute escape must fail");
        assert!(
            error.contains("outside the engine artifacts directory"),
            "unexpected error: {error}"
        );

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn text_file_allows_supported_suffix_within_size_cap() {
        assert!(is_text_file_allowed(Path::new("script.py"), 100).is_ok());
        assert!(is_text_file_allowed(Path::new("notes.TXT"), MAX_TEXT_FILE_BYTES).is_ok());
        assert!(is_text_file_allowed(Path::new("report.MD"), 0).is_ok());
    }

    #[test]
    fn text_file_rejects_oversize_content() {
        let error = is_text_file_allowed(Path::new("big.py"), MAX_TEXT_FILE_BYTES + 1)
            .expect_err("oversize file must fail");
        assert!(error.contains("1 MB"), "unexpected error: {error}");
    }

    #[test]
    fn text_file_rejects_unsupported_or_missing_suffix() {
        assert!(is_text_file_allowed(Path::new("program.exe"), 10).is_err());
        assert!(is_text_file_allowed(Path::new("no-extension"), 10).is_err());
        assert!(is_text_file_allowed(Path::new("archive.zip"), 10).is_err());
    }

    #[test]
    fn sandbox_limits_accept_boundary_values() {
        let limits = validate_sandbox_limits(1, 64, 0.25, 16).expect("lower bounds are valid");
        assert_eq!(limits.memory_mb, 64);
        assert_eq!(limits.cpu_count, 0.25);
        assert_eq!(limits.pids_limit, 16);
        assert_eq!(limits.timeout_seconds, 1);

        let limits = validate_sandbox_limits(120, 1024, 2.0, 128).expect("upper bounds are valid");
        assert_eq!(limits.memory_mb, 1024);
        assert_eq!(limits.cpu_count, 2.0);
        assert_eq!(limits.pids_limit, 128);
        assert_eq!(limits.timeout_seconds, 120);
    }

    #[test]
    fn sandbox_limits_reject_out_of_range_values() {
        assert!(validate_sandbox_limits(0, 512, 1.0, 64).is_err());
        assert!(validate_sandbox_limits(121, 512, 1.0, 64).is_err());
        assert!(validate_sandbox_limits(60, 63, 1.0, 64).is_err());
        assert!(validate_sandbox_limits(60, 1025, 1.0, 64).is_err());
        assert!(validate_sandbox_limits(60, 512, 0.1, 64).is_err());
        assert!(validate_sandbox_limits(60, 512, 2.5, 64).is_err());
        assert!(validate_sandbox_limits(60, 512, f32::NAN, 64).is_err());
        assert!(validate_sandbox_limits(60, 512, 1.0, 15).is_err());
        assert!(validate_sandbox_limits(60, 512, 1.0, 129).is_err());

        let error = validate_sandbox_limits(0, 512, 1.0, 64)
            .expect_err("out-of-range limits must fail");
        assert!(
            error.contains("outside the supported ranges"),
            "unexpected error: {error}"
        );
    }

    #[test]
    fn clamp_sandbox_limits_pulls_values_into_range() {
        assert_eq!(clamp_sandbox_limits(10, 0.1, 4), (64, 0.25, 16));
        assert_eq!(clamp_sandbox_limits(2000, 5.0, 500), (1024, 2.0, 128));
        assert_eq!(clamp_sandbox_limits(512, 1.0, 64), (512, 1.0, 64));
    }
}
