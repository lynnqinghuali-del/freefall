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
            get_recent_tasks
        ])
        .run(tauri::generate_context!())
        .expect("启动小深 Companion 失败");
}
