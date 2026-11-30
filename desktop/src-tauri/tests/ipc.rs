//! Integration tests for the KALDRAX desktop crate.
//!
//! The public `validate` module (pure helpers shared by the Tauri commands)
//! is exercised here from outside the crate, proving the API is exported and
//! behaves correctly. Command-level tests (including the traversal guards used
//! by `get_run_report` and the operation manager) live in `src/lib.rs` under
//! `#[cfg(test)] mod ipc_tests`, where they can call the private command
//! functions directly with a `tauri::test` mock app. Driving the commands
//! through `generate_handler!` from an integration test is not possible
//! without making the command fns `pub`, which collides with the
//! `#[tauri::command]` macro namespace in the lib target (E0255).

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use kaldrax_desktop_lib::validate::{
    clamp_sandbox_limits, is_text_file_allowed, is_valid_run_id, safe_runs_path,
    validate_sandbox_limits, MAX_TEXT_FILE_BYTES,
};

fn temp_dir(tag: &str) -> PathBuf {
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("clock is available")
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("kaldrax-ipc-{tag}-{unique}"));
    fs::create_dir_all(&dir).expect("temp dir is created");
    dir
}

#[test]
fn public_run_id_validation() {
    assert!(is_valid_run_id("run-2026-11"));
    assert!(!is_valid_run_id(""));
    assert!(!is_valid_run_id("../escape"));
    assert!(!is_valid_run_id("a/b"));
}

#[test]
fn public_safe_runs_path_blocks_traversal() {
    let root = temp_dir("traversal");
    let runs = root.join("runs");
    fs::create_dir_all(&runs).unwrap();
    fs::write(root.join("secret.json"), b"{}").unwrap();
    fs::write(runs.join("ok-1.json"), b"{}").unwrap();

    assert!(safe_runs_path(&runs, "ok-1").is_ok());
    let error = safe_runs_path(&runs, "../secret").expect_err("traversal must fail");
    assert!(error.contains("outside the engine artifacts directory"));
    let error = safe_runs_path(&runs, "missing").expect_err("missing must fail");
    assert!(error.contains("not found"));

    fs::remove_dir_all(&root).unwrap();
}

#[test]
fn public_text_file_rules() {
    assert!(is_text_file_allowed(Path::new("a.py"), MAX_TEXT_FILE_BYTES).is_ok());
    assert!(is_text_file_allowed(Path::new("a.py"), MAX_TEXT_FILE_BYTES + 1).is_err());
    assert!(is_text_file_allowed(Path::new("a.bin"), 1).is_err());
}

#[test]
fn public_sandbox_bounds() {
    assert!(validate_sandbox_limits(30, 256, 1.0, 32).is_ok());
    assert!(validate_sandbox_limits(0, 256, 1.0, 32).is_err());
    assert!(validate_sandbox_limits(30, 10, 1.0, 32).is_err());
    assert!(validate_sandbox_limits(30, 256, 9.0, 32).is_err());
    assert!(validate_sandbox_limits(30, 256, 1.0, 999).is_err());
    assert_eq!(clamp_sandbox_limits(10, 0.1, 4), (64, 0.25, 16));
    assert_eq!(clamp_sandbox_limits(9999, 9.9, 9999), (1024, 2.0, 128));
}
