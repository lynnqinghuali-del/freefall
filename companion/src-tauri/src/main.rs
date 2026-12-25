#[tauri::command]
fn health_check() -> &'static str {
    "桌面容器已启动；当前为安全原型，尚未连接执行核心。"
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![health_check])
        .run(tauri::generate_context!())
        .expect("启动小深 Companion 失败");
}
