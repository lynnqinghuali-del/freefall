//! Companion-owned Python Runtime Worker process and bounded JSONL IPC.
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, ChildStdin, Command, Stdio},
    sync::Mutex,
    thread,
    time::Duration,
};
use tauri::{AppHandle, Emitter, State};
#[cfg(windows)]
use std::os::windows::process::CommandExt;

const MAX_LINE: usize = 64 * 1024;

#[derive(Default)]
pub struct RuntimeWorkerState {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeWorkerStatus {
    pub connected: bool,
    pub desktop_control_enabled: bool,
    pub permission_mode: String,
    pub detail: String,
}

fn read_bounded_line<R: BufRead>(
    reader: &mut R,
    out: &mut Vec<u8>,
) -> std::io::Result<Option<bool>> {
    out.clear();
    let mut oversized = false;
    loop {
        let available = reader.fill_buf()?;
        if available.is_empty() {
            return if out.is_empty() {
                Ok(None)
            } else {
                Ok(Some(!oversized))
            };
        }
        let newline = available.iter().position(|byte| *byte == b'\n');
        let consumed = newline.map_or(available.len(), |index| index + 1);
        if !oversized {
            if out.len().saturating_add(consumed) <= MAX_LINE {
                out.extend_from_slice(&available[..consumed]);
            } else {
                oversized = true;
                out.clear();
            }
        }
        reader.consume(consumed);
        if newline.is_some() {
            return Ok(Some(!oversized));
        }
    }
}

fn send(stdin: &mut ChildStdin, value: Value) -> Result<(), String> {
    let bytes = serde_json::to_vec(&value).map_err(|_| "runtime_command_encode_failed")?;
    if bytes.len() > MAX_LINE {
        return Err("runtime_command_too_large".into());
    }
    stdin
        .write_all(&bytes)
        .map_err(|e| format!("runtime_command_write_failed: {e}"))?;
    stdin
        .write_all(b"\n")
        .map_err(|e| format!("runtime_command_write_failed: {e}"))?;
    stdin
        .flush()
        .map_err(|e| format!("runtime_command_flush_failed: {e}"))
}

fn reap(
    child: &mut Option<Child>,
    stdin: &mut Option<ChildStdin>,
) -> Result<(), String> {
    let exited = match child.as_mut() {
        Some(process) => process
            .try_wait()
            .map_err(|e| format!("runtime_worker_status_failed: {e}"))?
            .is_some(),
        None => false,
    };
    if exited {
        child.take();
        stdin.take();
    }
    Ok(())
}

#[tauri::command]
pub fn start_runtime_worker(
    app: AppHandle,
    state: State<'_, RuntimeWorkerState>,
    permission_mode: String,
) -> Result<RuntimeWorkerStatus, String> {
    if !matches!(
        permission_mode.as_str(),
        "preview" | "per_action" | "continuous"
    ) {
        return Err("invalid_permission_mode".into());
    }

    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    reap(&mut child, &mut stdin)?;

    if child.is_none() {
        let python = std::env::var("FREEFALL_PYTHON").unwrap_or_else(|_| "python".into());
        let mut command = Command::new(python);
        command
            .args(["-u", "-m", "freefall.runtime.worker"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        #[cfg(windows)]
        command.creation_flags(0x08000000);

        let mut process = command
            .spawn()
            .map_err(|e| format!("runtime_worker_start_failed: {e}"))?;
        let input = process
            .stdin
            .take()
            .ok_or("runtime_worker_stdin_unavailable")?;
        let output = process
            .stdout
            .take()
            .ok_or("runtime_worker_stdout_unavailable")?;
        let event_app = app.clone();

        thread::spawn(move || {
            let mut reader = BufReader::new(output);
            let mut line = Vec::with_capacity(1024);
            loop {
                match read_bounded_line(&mut reader, &mut line) {
                    Ok(None) => break,
                    Ok(Some(false)) => continue,
                    Ok(Some(true)) => {
                        if let Ok(text) = std::str::from_utf8(&line) {
                            if let Ok(value) = serde_json::from_str::<Value>(text.trim()) {
                                if value.get("version").and_then(Value::as_u64) == Some(1) {
                                    match value.get("event").and_then(Value::as_str) {
                                        Some("approval.request") => {
                                            if let Some(data) = value.get("data") {
                                                let _ = event_app
                                                    .emit("xiaoshen://approval-request", data);
                                            }
                                        }
                                        Some("approval.expired") => {
                                            if let Some(data) = value.get("data") {
                                                let _ = event_app
                                                    .emit("xiaoshen://approval-expired", data);
                                            }
                                        }
                                        _ => {}
                                    }
                                    let _ = event_app.emit("xiaoshen://runtime-worker", value);
                                }
                            }
                        }
                    }
                    Err(_) => break,
                }
            }
            let _ = event_app.emit("xiaoshen://runtime-worker-closed", ());
        });

        *stdin = Some(input);
        *child = Some(process);
    }

    let input = stdin
        .as_mut()
        .ok_or("runtime_worker_stdin_unavailable")?;
    send(
        input,
        json!({
            "version": 1,
            "command": "set_permission_mode",
            "mode": permission_mode,
            "scope": "session"
        }),
    )?;
    send(input, json!({"version": 1, "command": "snapshot"}))?;

    Ok(RuntimeWorkerStatus {
        connected: true,
        desktop_control_enabled: false,
        permission_mode,
        detail: "Runtime Worker 已启动；桌面执行仍保持关闭，等待运行状态事件。".into(),
    })
}

#[tauri::command]
pub fn set_runtime_permission_mode(
    state: State<'_, RuntimeWorkerState>,
    mode: String,
) -> Result<(), String> {
    if !matches!(mode.as_str(), "preview" | "per_action" | "continuous") {
        return Err("invalid_permission_mode".into());
    }

    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    reap(&mut child, &mut stdin)?;
    if child.is_none() {
        return Err("runtime_worker_not_connected".into());
    }

    send(
        stdin
            .as_mut()
            .ok_or("runtime_worker_stdin_unavailable")?,
        json!({
            "version": 1,
            "command": "set_permission_mode",
            "mode": mode,
            "scope": "session"
        }),
    )
}

#[tauri::command]
pub fn revoke_runtime_permissions(
    app: AppHandle,
    state: State<'_, RuntimeWorkerState>,
    permissions: State<'_, crate::permissions::PermissionState>,
) -> Result<(), String> {
    *permissions
        .mode
        .lock()
        .map_err(|_| "permission_state_poisoned")? = crate::permissions::PermissionMode::Preview;

    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    reap(&mut child, &mut stdin)?;

    if child.is_none() {
        let _ = app.emit("xiaoshen://runtime-permission-revoked", ());
        return Ok(());
    }

    send(
        stdin
            .as_mut()
            .ok_or("runtime_worker_stdin_unavailable")?,
        json!({"version": 1, "command": "revoke_permissions"}),
    )?;
    let _ = app.emit("xiaoshen://runtime-permission-revoked", ());
    Ok(())
}

pub fn respond_runtime_approval(
    state: State<'_, RuntimeWorkerState>,
    request_id: String,
    approved: bool,
) -> Result<bool, String> {
    if request_id.is_empty() || request_id.len() > 128 {
        return Err("invalid_approval_request_id".into());
    }

    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    reap(&mut child, &mut stdin)?;
    if child.is_none() {
        return Ok(false);
    }

    send(
        stdin
            .as_mut()
            .ok_or("runtime_worker_stdin_unavailable")?,
        json!({
            "version": 1,
            "command": "approval_response",
            "request_id": request_id,
            "approved": approved
        }),
    )?;
    Ok(true)
}

#[tauri::command]
pub fn set_runtime_task(
    state: State<'_, RuntimeWorkerState>,
    task_id: String,
    title: String,
    action: String,
) -> Result<(), String> {
    if task_id.trim().is_empty() || task_id.len() > 128 {
        return Err("invalid_runtime_task_id".into());
    }

    let command = match action.as_str() {
        "start" if !title.trim().is_empty() && title.len() <= 8000 => {
            json!({
                "version": 1,
                "command": "task_start",
                "task_id": task_id,
                "title": title
            })
        }
        "complete" => json!({
            "version": 1,
            "command": "task_complete",
            "task_id": task_id
        }),
        "resume" => json!({
            "version": 1,
            "command": "task_resume",
            "task_id": task_id
        }),
        "interrupt" => json!({
            "version": 1,
            "command": "task_interrupt",
            "task_id": task_id
        }),
        "followup" if !title.trim().is_empty() && title.len() <= 8000 => json!({
            "version": 1,
            "command": "task_followup",
            "task_id": task_id,
            "text": title
        }),
        "start" | "followup" => return Err("invalid_runtime_task_title".into()),
        _ => return Err("invalid_runtime_task_action".into()),
    };

    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    reap(&mut child, &mut stdin)?;
    if child.is_none() {
        return Err("runtime_worker_not_connected".into());
    }

    send(
        stdin
            .as_mut()
            .ok_or("runtime_worker_stdin_unavailable")?,
        command,
    )
}

#[tauri::command]
pub fn stop_runtime_worker(
    state: State<'_, RuntimeWorkerState>,
) -> Result<(), String> {
    let mut child = state
        .child
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "runtime_worker_lock_failed")?;

    if let Some(input) = stdin.as_mut() {
        let _ = send(input, json!({"version": 1, "command": "shutdown"}));
    }
    stdin.take();

    if let Some(mut process) = child.take() {
        let mut exited = false;
        for _ in 0..20 {
            match process.try_wait() {
                Ok(Some(_)) => {
                    exited = true;
                    break;
                }
                Ok(None) => thread::sleep(Duration::from_millis(100)),
                Err(_) => break,
            }
        }
        if !exited {
            let _ = process.kill();
        }
        let _ = process.wait();
    }
    Ok(())
}

impl Drop for RuntimeWorkerState {
    fn drop(&mut self) {
        if let Ok(stdin) = self.stdin.get_mut() {
            stdin.take();
        }
        if let Ok(child) = self.child.get_mut() {
            if let Some(mut process) = child.take() {
                let _ = process.kill();
                let _ = process.wait();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::read_bounded_line;
    use std::io::{BufReader, Cursor};

    #[test]
    fn oversized_line_is_discarded_and_next_line_is_read() {
        let mut bytes = vec![b'x'; 64 * 1024 + 2];
        bytes.extend_from_slice(b"\n{\"version\":1}\n");
        let mut reader = BufReader::new(Cursor::new(bytes));
        let mut line = Vec::new();
        assert_eq!(
            read_bounded_line(&mut reader, &mut line).unwrap(),
            Some(false)
        );
        assert_eq!(
            read_bounded_line(&mut reader, &mut line).unwrap(),
            Some(true)
        );
        assert_eq!(
            std::str::from_utf8(&line).unwrap(),
            "{\"version\":1}\n"
        );
    }
}
