use tauri::Manager;

pub mod voice_contract;
pub mod voice_protocol;
pub mod voice_worker;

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

