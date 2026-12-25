//! Session-scoped permission preference state for Companion.
use serde::Serialize;
use std::sync::Mutex;
use tauri::State;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PermissionMode {
    Preview,
    PerAction,
    Continuous,
}

impl PermissionMode {
    fn as_str(self) -> &'static str {
        match self {
            Self::Preview => "preview",
            Self::PerAction => "per_action",
            Self::Continuous => "continuous",
        }
    }

    fn parse(value: &str) -> Result<Self, String> {
        match value {
            "preview" => Ok(Self::Preview),
            "per_action" => Ok(Self::PerAction),
            "continuous" => Ok(Self::Continuous),
            _ => Err("invalid_permission_mode".into()),
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PermissionSetting {
    pub mode: &'static str,
    pub scope: &'static str,
    pub runtime_connected: bool,
    pub message: &'static str,
}

#[derive(Default)]
pub struct PermissionState {
    pub(crate) mode: Mutex<PermissionMode>,
}

impl Default for PermissionMode {
    fn default() -> Self {
        Self::Preview
    }
}

#[tauri::command]
pub fn get_permission_mode(
    state: State<'_, PermissionState>,
) -> Result<PermissionSetting, String> {
    let mode = *state
        .mode
        .lock()
        .map_err(|_| "permission_state_poisoned")?;
    Ok(PermissionSetting {
        mode: mode.as_str(),
        scope: "session",
        runtime_connected: false,
        message: "权限模式仅在当前会话有效；桌面执行能力以 Runtime 实际连接状态为准。",
    })
}

#[tauri::command]
pub fn set_permission_mode(
    state: State<'_, PermissionState>,
    mode: String,
    runtime: State<'_, crate::runtime_worker::RuntimeWorkerState>,
) -> Result<PermissionSetting, String> {
    let parsed = PermissionMode::parse(&mode)?;
    *state
        .mode
        .lock()
        .map_err(|_| "permission_state_poisoned")? = parsed;

    // The in-memory preference is authoritative before the worker starts;
    // once connected, mirror every change into Python Runtime immediately.
    let runtime_result = crate::runtime_worker::set_runtime_permission_mode(runtime, mode);
    if let Err(error) = runtime_result {
        if error != "runtime_worker_not_connected" {
            return Err(error);
        }
    }
    get_permission_mode(state)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mode_parser_accepts_only_supported_modes() {
        assert_eq!(
            PermissionMode::parse("preview").unwrap(),
            PermissionMode::Preview
        );
        assert_eq!(
            PermissionMode::parse("per_action").unwrap(),
            PermissionMode::PerAction
        );
        assert_eq!(
            PermissionMode::parse("continuous").unwrap(),
            PermissionMode::Continuous
        );
        assert!(PermissionMode::parse("unrestricted").is_err());
    }

    #[test]
    fn preview_is_the_default_mode() {
        assert_eq!(PermissionMode::default(), PermissionMode::Preview);
    }
}
