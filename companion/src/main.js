import "./style.css";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

const app = document.querySelector("#app");

app.innerHTML = `
  <main class="shell">
    <header class="topbar">
      <div class="brand">
        <div class="mark">深</div>
        <div><strong>小深</strong><span>XiaoShen Companion</span></div>
      </div>
      <div class="connection"><i></i><span id="connection-label">桌面界面原型</span></div>
    </header>

    <section class="welcome">
      <p class="eyebrow">YOUR DESKTOP AI ASSISTANT</p>
      <h1>有什么任务需要我帮你完成？</h1>
      <p class="subheading">用自然语言描述目标，小深将先理解任务，再按授权范围执行。</p>
    </section>

    <section class="composer panel">
      <label for="task">任务描述</label>
      <textarea id="task" rows="3" placeholder="例如：打开文件资源管理器，找到今天的工作报告……" disabled></textarea>
      <div class="composer-footer">
        <span>当前原型仅验证界面与 Rust 通信，不会操作电脑。</span>
        <button id="send" disabled>发送任务 <span>→</span></button>
      </div>
    </section>

    <section class="panel voice-panel">
      <div class="section-heading">
        <div><span class="eyebrow">VOICE CONTROL</span><h2>语音指令</h2></div>
        <label class="switch-row" for="voice-enabled">
          <span id="voice-switch-label">关闭</span>
          <input id="voice-enabled" type="checkbox" role="switch" aria-label="启用语音指令" />
          <span class="switch-track"><span class="switch-thumb"></span></span>
        </label>
      </div>
      <p id="voice-description" class="voice-description">语音引擎尚未接入。当前不会访问麦克风，也不会在后台监听。</p>
      <div class="voice-meta"><span class="voice-dot"></span><span id="voice-engine-status">语音服务：尚未接入</span></div>
      <p id="voice-models" class="voice-description">模型配置：等待读取 Freefall 配置</p>
    </section>

    <section class="panel status-panel">
      <div class="section-heading"><div><span class="eyebrow">WORKSPACE</span><h2>工作状态</h2></div><span class="state-pill">等待接入</span></div>
      <div class="empty-state"><div class="empty-icon">⌘</div><strong>尚未连接 Freefall 执行核心</strong><p>下一阶段接入 Runtime、Brain 和任务事件。</p></div>
    </section>

    <section class="quick-links">
      <div class="quick-card"><span class="quick-icon">◷</span><strong>任务历史</strong><small>后续接入</small></div>
      <div class="quick-card"><span class="quick-icon">◇</span><strong>模型管理</strong><small>后续接入</small></div>
      <div class="quick-card"><span class="quick-icon">⚙</span><strong>设置与权限</strong><small>后续接入</small></div>
    </section>
    <footer><span>小深 · 基于 Freefall 深化开发</span><span id="native-status">正在检查桌面容器…</span></footer>
  </main>
`;

const status = document.querySelector("#native-status");
const connection = document.querySelector("#connection-label");
const statePill = document.querySelector(".state-pill");
const taskState = document.querySelector(".empty-state strong");
const taskDetail = document.querySelector(".empty-state p");
const historyCard = document.querySelector(".quick-card");
const voiceToggle = document.querySelector("#voice-enabled");
const voiceLabel = document.querySelector("#voice-switch-label");
const voiceDescription = document.querySelector("#voice-description");
const voiceEngineStatus = document.querySelector("#voice-engine-status");

function renderVoiceSetting(setting) {
  voiceToggle.checked = setting.enabled;
  voiceLabel.textContent = setting.enabled ? (setting.engineAvailable ? "启动中" : "待接入") : "关闭";
  voiceDescription.textContent = setting.message;
  voiceEngineStatus.textContent = setting.engineAvailable
    ? "语音服务：进程已启动，等待麦克风确认"
    : (setting.enabled ? "语音服务：尚未接入" : "语音服务：已关闭");
}

voiceToggle.addEventListener("change", async () => {
  const requested = voiceToggle.checked;
  voiceToggle.disabled = true;
  try {
    const setting = await invoke("set_voice_setting", { enabled: requested });
    renderVoiceSetting(setting);
    if (requested) voiceDescription.textContent = "语音进程已启动，正在初始化。";
  } catch (error) {
    voiceToggle.checked = !requested;
    voiceLabel.textContent = voiceToggle.checked ? "待接入" : "关闭";
    voiceDescription.textContent = String(error || "语音服务启动失败");
    voiceEngineStatus.textContent = "语音服务：启动失败";
  } finally {
    voiceToggle.disabled = false;
  }
});

// Render actual worker state and transcripts; a saved preference is not proof of listening.
listen("xiaoshen://voice-worker", (event) => {
  const message = event.payload || {};
  if (message.event === "state") {
    const active = message.state === "listening" || message.state === "starting";
    voiceToggle.checked = active;
    voiceLabel.textContent = message.state === "listening" ? "正在监听" : active ? "启动中" : "关闭";
    voiceEngineStatus.textContent = "语音服务：" + message.state;
    voiceDescription.textContent = message.state === "listening"
      ? "语音识别已启动。识别文本不会自动执行桌面操作。"
      : message.state === "error" ? "语音服务发生错误，请检查模型、依赖和麦克风权限。" : "语音服务已停止。";
  } else if (message.event === "models") {
    const fmt = (m) => [m?.vendor, m?.model].filter(Boolean).join(":") || "默认";
    document.querySelector("#voice-models").textContent =
      "ASR：" + fmt(message.stt) + " · 意图模型：" + fmt(message.decider) +
      " · 主模型：" + fmt(message.planner);
  } else if (message.event === "intent") {
    // VoicePipeline's decider only checks whether speech is addressed to
    // XiaoShen and complete enough to accept. It is not the task planner.
    voiceDescription.textContent = "语音意图初筛通过（尚未进入任务规划）：" + message.text;
  } else if (message.event === "transcript") {
    voiceDescription.textContent = (message.final ? "识别结果：" : "正在识别：") + message.text;
  } else if (message.event === "error") {
    voiceToggle.checked = false;
    voiceLabel.textContent = "启动失败";
    voiceEngineStatus.textContent = "语音服务：异常";
    voiceDescription.textContent = message.message || "语音服务异常";
  }
}).catch(() => {});

listen("xiaoshen://voice-worker-output-closed", async () => {
  // A closed stdout pipe is not proof that the child exited. Ask Rust to
  // reap/check the actual process before presenting an exit state.
  try {
    const setting = await invoke("get_voice_setting");
    renderVoiceSetting(setting);
    if (!setting.enabled) {
      voiceLabel.textContent = "已停止";
      voiceEngineStatus.textContent = "语音服务：进程已退出";
      voiceDescription.textContent = "语音工作进程已退出。请检查 Python 环境、Freefall 安装和错误日志后重试。";
    }
  } catch (_) {
    voiceDescription.textContent = "语音输出通道已关闭，暂时无法确认工作进程状态。";
  }
}).catch(() => {});

try {
  const [appStatus, runtime, history, voiceSetting] = await Promise.all([
    invoke("get_companion_status"),
    invoke("get_runtime_snapshot"),
    invoke("get_recent_tasks"),
    invoke("get_voice_setting")
  ]);

  status.textContent = appStatus.message;
  renderVoiceSetting(voiceSetting);
  connection.textContent = runtime.connected ? "已连接运行核心" : "尚未连接运行核心";
  statePill.textContent = runtime.connected ? runtime.state : "安全预览模式";
  taskState.textContent = runtime.currentTaskSummary || "尚未连接 Freefall 执行核心";
  taskDetail.textContent = runtime.detail;

  historyCard.querySelector("small").textContent =
    history.available ? `已有 ${history.tasks.length} 条记录` : "历史存储未接入";
} catch {
  voiceToggle.disabled = true;
  voiceDescription.textContent = "无法读取语音设置；当前不会启动麦克风监听。";
  status.textContent = "无法读取桌面服务状态";
  connection.textContent = "服务通信异常";
  statePill.textContent = "连接异常";
  taskState.textContent = "暂时无法读取运行状态";
  taskDetail.textContent = "请检查应用服务并重新启动。";
}
