use std::env;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use tauri::async_runtime::Mutex;
use tauri::State;
use tokio::process::Command;
use tokio::time::timeout;

const PYTHON_OVERRIDE_ENV: &str = "PERSONAL_AI_OS_DESKTOP_UI_PYTHON";
const RUNTIME_DIR_ENV: &str = "PERSONAL_AI_OS_DESKTOP_UI_RUNTIME_DIR";
const BRIDGE_TIMEOUT_SECONDS: u64 = 10;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiCommandError {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub technical_detail: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BridgeIssue {
    pub component: String,
    pub code: String,
    pub message: String,
    pub severity: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DesktopLifecycleResult {
    pub operation: String,
    pub ok: bool,
    pub detail: String,
    pub status: Option<serde_json::Value>,
    #[serde(default)]
    pub errors: Vec<BridgeIssue>,
}

#[derive(Debug, Clone)]
struct ProcessOutput {
    exit_code: i32,
    stdout: String,
    stderr: String,
}

trait BridgeProcessRunner: Send + Sync + 'static {
    async fn run(
        &self,
        python_executable: &Path,
        repo_root: &Path,
        runtime_dir: &Path,
        command_name: &str,
        timeout_duration: Duration,
    ) -> Result<ProcessOutput, UiCommandError>;
}

#[derive(Clone, Default)]
struct SystemProcessRunner;

impl BridgeProcessRunner for SystemProcessRunner {
    async fn run(
        &self,
        python_executable: &Path,
        repo_root: &Path,
        runtime_dir: &Path,
        command_name: &str,
        timeout_duration: Duration,
    ) -> Result<ProcessOutput, UiCommandError> {
        let mut child = Command::new(python_executable);
        child
            .current_dir(repo_root)
            .arg("-m")
            .arg("apps.worker_agent_desktop_bridge.main")
            .arg("--runtime-dir")
            .arg(runtime_dir)
            .arg(command_name)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let output = timeout(timeout_duration, child.output())
            .await
            .map_err(|_| UiCommandError {
                code: "BRIDGE_TIMEOUT".to_string(),
                message: "The desktop bridge did not respond in time.".to_string(),
                technical_detail: Some(format!(
                    "command={command_name} timeout_seconds={}",
                    timeout_duration.as_secs()
                )),
            })?
            .map_err(|error| UiCommandError {
                code: "BRIDGE_LAUNCH_FAILED".to_string(),
                message: "The desktop bridge could not be launched.".to_string(),
                technical_detail: Some(error.to_string()),
            })?;

        Ok(ProcessOutput {
            exit_code: output.status.code().unwrap_or(-1),
            stdout: String::from_utf8_lossy(&output.stdout).to_string(),
            stderr: String::from_utf8_lossy(&output.stderr).to_string(),
        })
    }
}

#[derive(Clone)]
struct DesktopBridgeBoundary<R: BridgeProcessRunner> {
    repo_root: PathBuf,
    runtime_dir: PathBuf,
    runner: R,
    timeout_duration: Duration,
    operation_lock: Arc<Mutex<()>>,
}

impl<R: BridgeProcessRunner> DesktopBridgeBoundary<R> {
    fn new(repo_root: PathBuf, runtime_dir: PathBuf, runner: R) -> Self {
        Self {
            repo_root,
            runtime_dir,
            runner,
            timeout_duration: Duration::from_secs(BRIDGE_TIMEOUT_SECONDS),
            operation_lock: Arc::new(Mutex::new(())),
        }
    }

    async fn get_status(&self) -> Result<serde_json::Value, UiCommandError> {
        self.run_json_command("status").await
    }

    async fn start_worker(&self) -> Result<DesktopLifecycleResult, UiCommandError> {
        self.run_serialized_lifecycle_command("start").await
    }

    async fn stop_worker(&self) -> Result<DesktopLifecycleResult, UiCommandError> {
        self.run_serialized_lifecycle_command("stop").await
    }

    async fn restart_worker(&self) -> Result<DesktopLifecycleResult, UiCommandError> {
        self.run_serialized_lifecycle_command("restart").await
    }

    async fn run_diagnostics(&self) -> Result<DesktopLifecycleResult, UiCommandError> {
        self.run_serialized_lifecycle_command("run-diagnostics")
            .await
    }

    async fn run_serialized_lifecycle_command(
        &self,
        command_name: &str,
    ) -> Result<DesktopLifecycleResult, UiCommandError> {
        let guard = self.operation_lock.try_lock().map_err(|_| UiCommandError {
            code: "OPERATION_IN_PROGRESS".to_string(),
            message: "Another desktop operation is already running.".to_string(),
            technical_detail: None,
        })?;
        let result = self.run_json_command(command_name).await;
        drop(guard);
        deserialize_payload(result)
    }

    async fn run_json_command(
        &self,
        command_name: &str,
    ) -> Result<serde_json::Value, UiCommandError> {
        let python_executable = resolve_python_executable(&self.repo_root)?;
        let output = self
            .runner
            .run(
                &python_executable,
                &self.repo_root,
                &self.runtime_dir,
                command_name,
                self.timeout_duration,
            )
            .await?;

        if output.exit_code != 0 {
            return Err(UiCommandError {
                code: "BRIDGE_EXIT_NON_ZERO".to_string(),
                message: "The desktop bridge exited with an error.".to_string(),
                technical_detail: Some(format!(
                    "command={command_name} exit_code={} stderr={}",
                    output.exit_code,
                    truncate(&output.stderr)
                )),
            });
        }

        serde_json::from_str(&output.stdout).map_err(|error| UiCommandError {
            code: "BRIDGE_MALFORMED_JSON".to_string(),
            message: "The desktop bridge returned malformed JSON.".to_string(),
            technical_detail: Some(format!(
                "command={command_name} parse_error={error} stdout={}",
                truncate(&output.stdout)
            )),
        })
    }
}

fn deserialize_payload<T: DeserializeOwned>(
    payload: Result<serde_json::Value, UiCommandError>,
) -> Result<T, UiCommandError> {
    let value = payload?;
    serde_json::from_value(value).map_err(|error| UiCommandError {
        code: "BRIDGE_SCHEMA_MISMATCH".to_string(),
        message: "The desktop bridge returned an unexpected payload.".to_string(),
        technical_detail: Some(error.to_string()),
    })
}

fn resolve_python_executable(repo_root: &Path) -> Result<PathBuf, UiCommandError> {
    if let Some(override_path) = env::var_os(PYTHON_OVERRIDE_ENV) {
        let path = PathBuf::from(override_path);
        if path.is_file() {
            return Ok(path);
        }
        return Err(UiCommandError {
            code: "PYTHON_EXECUTABLE_MISSING".to_string(),
            message: "The configured Python executable does not exist.".to_string(),
            technical_detail: Some(format!("{PYTHON_OVERRIDE_ENV}={}", path.display())),
        });
    }

    let preferred = repo_root.join(".venv/bin/python");
    if preferred.is_file() {
        return Ok(preferred);
    }

    Err(UiCommandError {
        code: "PYTHON_EXECUTABLE_MISSING".to_string(),
        message: "A repository-local Python executable is required.".to_string(),
        technical_detail: Some(preferred.display().to_string()),
    })
}

fn resolve_runtime_dir() -> PathBuf {
    env::var_os(RUNTIME_DIR_ENV)
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            let home = env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."));
            home.join(".local/state/personal-ai-os")
        })
}

fn truncate(value: &str) -> String {
    const LIMIT: usize = 500;
    if value.len() <= LIMIT {
        return value.to_string();
    }
    format!("{}…", &value[..LIMIT])
}

struct AppState {
    boundary: DesktopBridgeBoundary<SystemProcessRunner>,
}

#[tauri::command]
async fn get_status(state: State<'_, AppState>) -> Result<serde_json::Value, UiCommandError> {
    state.boundary.get_status().await
}

#[tauri::command]
async fn start_worker(
    state: State<'_, AppState>,
) -> Result<DesktopLifecycleResult, UiCommandError> {
    state.boundary.start_worker().await
}

#[tauri::command]
async fn stop_worker(state: State<'_, AppState>) -> Result<DesktopLifecycleResult, UiCommandError> {
    state.boundary.stop_worker().await
}

#[tauri::command]
async fn restart_worker(
    state: State<'_, AppState>,
) -> Result<DesktopLifecycleResult, UiCommandError> {
    state.boundary.restart_worker().await
}

#[tauri::command]
async fn run_diagnostics(
    state: State<'_, AppState>,
) -> Result<DesktopLifecycleResult, UiCommandError> {
    state.boundary.run_diagnostics().await
}

pub fn run() {
    let repo_root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../.."));
    let runtime_dir = resolve_runtime_dir();
    let boundary = DesktopBridgeBoundary::new(repo_root, runtime_dir, SystemProcessRunner);

    tauri::Builder::default()
        .manage(AppState { boundary })
        .invoke_handler(tauri::generate_handler![
            get_status,
            start_worker,
            stop_worker,
            restart_worker,
            run_diagnostics
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;

    #[derive(Clone)]
    struct FakeRunner {
        results: Arc<Mutex<VecDeque<Result<ProcessOutput, UiCommandError>>>>,
        delays_ms: Arc<Mutex<VecDeque<u64>>>,
    }

    impl FakeRunner {
        fn new(results: Vec<Result<ProcessOutput, UiCommandError>>, delays_ms: Vec<u64>) -> Self {
            Self {
                results: Arc::new(Mutex::new(results.into())),
                delays_ms: Arc::new(Mutex::new(delays_ms.into())),
            }
        }
    }

    impl BridgeProcessRunner for FakeRunner {
        async fn run(
            &self,
            _python_executable: &Path,
            _repo_root: &Path,
            _runtime_dir: &Path,
            _command_name: &str,
            _timeout_duration: Duration,
        ) -> Result<ProcessOutput, UiCommandError> {
            let delay = self.delays_ms.lock().await.pop_front().unwrap_or(0);
            if delay > 0 {
                tokio::time::sleep(Duration::from_millis(delay)).await;
            }
            self.results
                .lock()
                .await
                .pop_front()
                .unwrap_or_else(|| panic!("missing fake runner result"))
        }
    }

    fn temp_repo_root() -> tempfile::TempDir {
        let directory = tempfile::tempdir().unwrap();
        let venv_bin = directory.path().join(".venv/bin");
        std::fs::create_dir_all(&venv_bin).unwrap();
        std::fs::write(venv_bin.join("python"), "").unwrap();
        directory
    }

    #[tokio::test]
    async fn command_success_deserializes_status() {
        let repo = temp_repo_root();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(
                vec![Ok(ProcessOutput {
                    exit_code: 0,
                    stdout: "{\"schema_version\":1,\"bridge_version\":\"1.0.0\"}".to_string(),
                    stderr: String::new(),
                })],
                vec![],
            ),
        );

        let status = boundary.get_status().await.unwrap();
        assert_eq!(status["schema_version"], 1);
    }

    #[tokio::test]
    async fn missing_python_returns_typed_error() {
        let repo = tempfile::tempdir().unwrap();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(vec![], vec![]),
        );

        let error = boundary.get_status().await.unwrap_err();
        assert_eq!(error.code, "PYTHON_EXECUTABLE_MISSING");
    }

    #[tokio::test]
    async fn malformed_json_returns_typed_error() {
        let repo = temp_repo_root();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(
                vec![Ok(ProcessOutput {
                    exit_code: 0,
                    stdout: "{not-json}".to_string(),
                    stderr: String::new(),
                })],
                vec![],
            ),
        );

        let error = boundary.get_status().await.unwrap_err();
        assert_eq!(error.code, "BRIDGE_MALFORMED_JSON");
    }

    #[tokio::test]
    async fn timeout_error_is_returned() {
        let repo = temp_repo_root();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(
                vec![Err(UiCommandError {
                    code: "BRIDGE_TIMEOUT".to_string(),
                    message: "The desktop bridge did not respond in time.".to_string(),
                    technical_detail: Some("command=status timeout_seconds=10".to_string()),
                })],
                vec![],
            ),
        );

        let error = boundary.get_status().await.unwrap_err();
        assert_eq!(error.code, "BRIDGE_TIMEOUT");
    }

    #[tokio::test]
    async fn non_zero_exit_returns_typed_error() {
        let repo = temp_repo_root();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(
                vec![Ok(ProcessOutput {
                    exit_code: 2,
                    stdout: String::new(),
                    stderr: "boom".to_string(),
                })],
                vec![],
            ),
        );

        let error = boundary.get_status().await.unwrap_err();
        assert_eq!(error.code, "BRIDGE_EXIT_NON_ZERO");
    }

    #[tokio::test]
    async fn operation_serialization_rejects_overlap() {
        let repo = temp_repo_root();
        let boundary = DesktopBridgeBoundary::new(
            repo.path().to_path_buf(),
            repo.path().join("runtime"),
            FakeRunner::new(
                vec![
                    Ok(ProcessOutput {
                        exit_code: 0,
                        stdout: "{\"operation\":\"start\",\"ok\":true,\"detail\":\"ok\",\"status\":null,\"errors\":[]}".to_string(),
                        stderr: String::new(),
                    }),
                    Ok(ProcessOutput {
                        exit_code: 0,
                        stdout: "{\"operation\":\"stop\",\"ok\":true,\"detail\":\"ok\",\"status\":null,\"errors\":[]}".to_string(),
                        stderr: String::new(),
                    }),
                ],
                vec![50, 0],
            ),
        );

        let first_boundary = boundary.clone();
        let first = tokio::spawn(async move { first_boundary.start_worker().await });
        tokio::time::sleep(Duration::from_millis(5)).await;

        let second = boundary.stop_worker().await.unwrap_err();
        assert_eq!(second.code, "OPERATION_IN_PROGRESS");
        let first_result = first.await.unwrap().unwrap();
        assert!(first_result.ok);
    }
}
