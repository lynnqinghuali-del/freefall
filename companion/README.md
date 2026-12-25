# 小深 Companion — P0.3.2 技术验证原型

这是一个隔离的 Tauri 2 + WebView2 + Rust 桌面窗口技术验证，不属于 Freefall 的正式执行客户端，也没有接入 Brain、Runtime、屏幕采集或键鼠控制。

## 原型范围

- 简体中文桌面界面。
- Tauri v2 最小窗口 capability（仅 `core:default`，不授予屏幕采集或输入控制权限）。
- Tauri Rust command IPC（状态、Runtime 快照、任务历史与语音设置）接口验证。
- 中文语音指令设置开关，默认关闭；设置保存在应用配置目录。当前只保存启用意向，语音引擎未接入，因此不会访问麦克风或后台监听。
- 无真实任务提交、无屏幕/音频采集、无鼠标键盘注入。
- 浏览器预览模式可以显示静态界面，但不能证明 Tauri IPC 工作。

## Windows 本地验证

前置条件：Node.js LTS、npm、Rust MSVC 工具链、Visual Studio C++ Build Tools 和 Windows 10/11 WebView2 Runtime。

在仓库根目录执行：

```powershell
cd companion
npm.cmd install
npm.cmd run tauri -- dev
```

验证点：

1. 出现“小深 Companion”独立桌面窗口。
2. 页面底部显示尚未连接 Runtime 的说明；工作状态显示 Runtime 未接入；任务历史显示历史存储未接入。
3. 关闭窗口后进程正常退出。
4. 不应出现 Freefall Brain、屏幕共享提示或任何键鼠动作。

Runtime 和历史存储尚未连接，不会伪造在线状态或历史记录。语音开关目前仅保存用户偏好，不代表语音识别已启动。

前端构建检查：

```powershell
npm.cmd run build
```

Rust/Tauri 编译检查：

```powershell
cd src-tauri
cargo check
```

## 安全边界

- 该原型没有任何 capture/input 权限和命令。
- 不要在本阶段开放 Drive、Background 或真实任务执行。
- 不要把 API key 放入前端代码、localStorage 或日志。
- 后续接入时必须通过 Rust application-service 层和 Freefall Core 的 Consent/Safety 门控。
- `bundle.active` 暂设为 false，尚未准备发行安装包。

## 下一步

先在 Windows 机器验证窗口、IPC、中文输入显示、DPI 和关闭行为，再比较原生 Windows UI 的实现成本，决定是否将 Tauri 作为正式 Companion 技术。


## Windows 原型故障修复记录

针对 Windows 本机首轮启动反馈，本分支已修复：

- 添加 `src-tauri/icons/icon.ico`，并在 `tauri.conf.json` 的 `bundle.icon` 中登记。
- Vite watcher 排除 `**/src-tauri/**`，避免 Cargo 编译期间监听 Rust target 目录导致 Windows EBUSY。
- Vite build target 固定为 `chrome105`，使独立 `npm.cmd run build` 与 Tauri 构建保持一致。
- `companion/.gitignore` 忽略 `node_modules/`、`dist/`、`src-tauri/target/`、`src-tauri/gen/`；保留 npm 与 Cargo lockfile 以便复现依赖。

重新验证时先执行：

```powershell
git fetch origin
git checkout xiaoshen/companion-spike-p0.3.2
git pull origin xiaoshen/companion-spike-p0.3.2
cd companion
npm.cmd run build
cd src-tauri
cargo check
cd ..
npm.cmd run tauri -- dev
```

若 PowerShell 的执行策略拦截 `npm`，使用 `npm.cmd`。本轮修复尚未在用户 Windows 机器上复测。


## Runtime Worker (permission-control milestone)

The desktop shell starts the Python worker with:

```powershell
$env:FREEFALL_PYTHON = "C:\\path\\to\\python.exe"
```

The worker is launched as `python -u -m freefall.runtime.worker` and communicates with Rust over bounded UTF-8 JSONL on stdin/stdout. Install the Freefall package in that interpreter first (for development, `pip install -e ".[dev]"`).

The worker currently provides session permission synchronization, explicit approval round-trips, immediate revoke, and in-memory task lifecycle metadata. It intentionally reports `desktop_control_enabled=false`: the platform capture/input executor and Brain task planner are not yet attached, so this milestone must not be treated as a live desktop-control build.
