pub mod voice_contract;
pub mod voice_protocol;
pub mod voice_worker;
pub mod approval;
pub mod permissions;
pub mod runtime_worker;

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct CompanionStatus {
    app_name: &'static str,
    app_version: &'static str,
    ui_locale: &'static str,
    runtime_connected: bool,
    task_submission_enabled: bool,
    desktop_control_enabled: bool,
    message: &'static str,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct RuntimeSnapshot {
    connected: bool,
    state: &'static str,
    current_task_id: Option<String>,
    current_task_summary: Option<String>,
    detail: &'static str,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct VoiceSetting {
    enabled: bool,
    engine_available: bool,
    message: String,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct RecentTasksResult {
    available: bool,
    tasks: Vec<RecentTask>,
    detail: &'static str,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct RecentTask {
    task_id: String,
    title: String,
    state: String,
}

#[tauri::command]
fn get_companion_status() -> CompanionStatus {
    CompanionStatus {
        app_name: "小深 Companion",
        app_version: env!("CARGO_PKG_VERSION"),
        ui_locale: "zh-CN",
        runtime_connected: false,
        task_submission_enabled: false,
        desktop_control_enabled: false,
        message: "桌面容器已启动；Freefall Runtime 尚未连接，当前处于安全预览模式。",
    }
}

#[tauri::command]
fn get_runtime_snapshot() -> RuntimeSnapshot {
    RuntimeSnapshot {
        connected: false,
        state: "disconnected",
        current_task_id: None,
        current_task_summary: None,
        detail: "当前版本尚未连接 Freefall Runtime，不会执行桌面操作。",
    }
}

#[tauri::command]
fn get_recent_tasks() -> RecentTasksResult {
    RecentTasksResult {
        available: false,
        tasks: Vec::new(),
        detail: "任务历史存储尚未接入。",
    }
}

#[tauri::command]
fn get_voice_setting(state: tauri::State<'_, voice_worker::VoiceWorkerState>) -> VoiceSetting {
    let worker = voice_worker::get_voice_worker_status(state);
    VoiceSetting {
        enabled: worker.running,
        engine_available: worker.running,
        message: worker.detail,
    }
}

#[tauri::command]
fn set_voice_setting(
    app: tauri::AppHandle,
    state: tauri::State<'_, voice_worker::VoiceWorkerState>,
    enabled: bool,
) -> Result<VoiceSetting, String> {
    let worker = if enabled {
        voice_worker::start_voice_worker(app, state, None, Some("zh".into()))?
    } else {
        voice_worker::stop_voice_worker(state)?
    };
    Ok(VoiceSetting {
        enabled: worker.running,
        engine_available: worker.running,
        message: worker.detail,
    })
}

fn main() {
    tauri::Builder::default()
        .manage(voice_worker::VoiceWorkerState::default())
        .manage(approval::ApprovalState::default())
        .manage(permissions::PermissionState::default())
        .manage(runtime_worker::RuntimeWorkerState::default())
        .invoke_handler(tauri::generate_handler![
            get_companion_status,
            get_runtime_snapshot,
            get_recent_tasks,
            get_voice_setting,
            set_voice_setting,
            approval::resolve_approval,
            permissions::get_permission_mode,
            permissions::set_permission_mode,
            runtime_worker::start_runtime_worker,
            runtime_worker::set_runtime_permission_mode,
            runtime_worker::revoke_runtime_permissions,
            runtime_worker::set_runtime_task,
            runtime_worker::stop_runtime_worker,
        ])
        .run(tauri::generate_context!())
        .expect("启动小深 Companion 桌面容器失败");
}
