use tauri::Manager;

pub mod voice_contract;
pub mod voice_protocol;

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

fn voice_setting_path(app: &tauri::AppHandle) -> Result<std::path::PathBuf, String> {
    let mut path = app.path().app_config_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&path).map_err(|e| e.to_string())?;
    path.push("voice-setting.txt");
    Ok(path)
}

#[tauri::command]
fn get_voice_setting(app: tauri::AppHandle) -> Result<VoiceSetting, String> {
    let path = voice_setting_path(&app)?;
    let enabled = std::fs::read_to_string(path)
        .map(|value| value.trim() == "true")
        .unwrap_or(false);
    Ok(VoiceSetting {
        enabled,
        engine_available: false,
        message: if enabled {
            "已保存开启意向；语音引擎尚未接入，因此不会访问麦克风或后台监听。".into()
        } else {
            "语音指令当前关闭。语音引擎尚未接入，不会访问麦克风或后台监听。".into()
        },
    })
}

#[tauri::command]
fn set_voice_setting(app: tauri::AppHandle, enabled: bool) -> Result<VoiceSetting, String> {
    let path = voice_setting_path(&app)?;
    std::fs::write(&path, if enabled { "true" } else { "false" })
        .map_err(|e| format!("保存语音设置失败：{e}"))?;
    get_voice_setting(app)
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
        message: "安全原型已启动；尚未连接 Runtime、Brain 或 Windows 执行后端。",
    }
}

/// Read-only placeholder contract. It reports the integration boundary honestly;
/// it does not invent a live runtime connection or task state.
#[tauri::command]
fn get_runtime_snapshot() -> RuntimeSnapshot {
    RuntimeSnapshot {
        connected: false,
        state: "not_connected",
        current_task_id: None,
        current_task_summary: None,
        detail: "Runtime 尚未接入；当前没有可读取的实时任务状态。",
    }
}

/// History remains unavailable until a persistent task store is connected.
#[tauri::command]
fn get_recent_tasks() -> RecentTasksResult {
    RecentTasksResult {
        available: false,
        tasks: Vec::new(),
        detail: "任务历史存储尚未接入；这里不会显示虚构记录。",
    }
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            get_companion_status,
            get_runtime_snapshot,
            get_voice_setting,
            set_voice_setting,
            get_recent_tasks
        ])
        .run(tauri::generate_context!())
        .expect("启动小深 Companion 失败");
}
