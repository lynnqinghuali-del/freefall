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

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![get_companion_status])
        .run(tauri::generate_context!())
        .expect("启动小深 Companion 失败");
}
