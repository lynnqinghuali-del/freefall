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
      <p class="subheading">用自然语言描述目标，小深将调用 Freefall Brain 观察屏幕并生成计划；当前阶段仅提供安全预览，不会注入鼠标或键盘。</p>
    </section>

    <section class="composer panel">
      <label for="task">任务描述</label>
      <textarea id="task" rows="3" maxlength="8000" placeholder="例如：分析当前屏幕，帮我找到今天的工作报告……"></textarea>
      <div class="composer-footer">
        <span>当前为安全预览：Brain 可观察屏幕并生成计划，不会注入鼠标或键盘。</span>
        <div class="composer-actions"><button id="cancel-task" type="button" disabled>停止任务</button><button id="send" type="button">发送任务 <span>→</span></button></div>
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


    <section class="panel permission-panel">
      <div class="section-heading">
        <div><span class="eyebrow">PERMISSION CONTROL</span><h2>操作权限</h2></div>
        <span id="permission-state" class="state-pill">安全预览</span>
      </div>
      <label for="permission-mode">授权模式</label>
      <select id="permission-mode">
        <option value="preview">安全预览（只观察和分析）</option>
        <option value="per_action">逐次授权（每次操作询问）</option>
        <option value="continuous">开放全部权限（当前会话持续授权）</option>
      </select>
      <div class="permission-actions">
        <button id="permission-revoke" type="button">立即撤销授权</button>
      </div>
      <p id="permission-description" class="voice-description">默认不执行桌面操作。持续授权仅对普通操作免除重复确认；高风险操作仍需单独确认。</p>
      <p id="permission-runtime-note" class="voice-meta">权限偏好尚未读取。</p>
    </section>

    <section class="panel status-panel">
      <div class="section-heading"><div><span class="eyebrow">WORKSPACE</span><h2>工作状态</h2></div><span class="state-pill">Brain 安全预览</span></div>
      <div class="empty-state"><div class="empty-icon">⌘</div><strong>等待提交任务</strong><p>Runtime 已连接。提交任务后，Brain 将读取屏幕并生成只读执行预览。</p></div>
    </section>

    <section id="recovery-panel" class="panel recovery-panel" hidden>
      <div class="section-heading"><div><span class="eyebrow">TASK RECOVERY</span><h2>可恢复任务</h2></div><span class="state-pill">需重新检查屏幕</span></div>
      <p class="voice-description">恢复不会重放旧操作。小深会先重新观察当前屏幕，再核对历史进度。</p>
      <div id="recovery-list" class="recovery-list"></div>
    </section>

    <section class="quick-links">
      <div class="quick-card"><span class="quick-icon">◷</span><strong>任务历史</strong><small>后续接入</small></div>
      <div class="quick-card"><span class="quick-icon">◇</span><strong>模型管理</strong><small>后续接入</small></div>
      <div class="quick-card"><span class="quick-icon">⚙</span><strong>设置与权限</strong><small>后续接入</small></div>
    </section>
    <footer><span>小深 · 基于 Freefall 深化开发</span><span id="native-status">正在检查桌面容器…</span></footer>
  </main>
`;



// A desktop confirmation is a separate UI surface; no action is approved by
// merely receiving an event. The Rust command must receive an explicit choice.
const approvalOverlay = document.createElement("section");
approvalOverlay.id = "approval-overlay";
approvalOverlay.className = "approval-overlay";
approvalOverlay.hidden = true;
approvalOverlay.innerHTML = `
  <div class="approval-dialog" role="dialog" aria-modal="true" aria-labelledby="approval-title">
    <span class="eyebrow">SAFETY CONFIRMATION</span>
    <h2 id="approval-title">小深请求执行一项操作</h2>
    <p id="approval-summary"></p>
    <p id="approval-reason" class="approval-reason"></p>
    <div class="approval-actions">
      <button id="approval-deny" class="approval-deny" type="button">拒绝</button>
      <button id="approval-allow" type="button">允许本次操作</button>
    </div>
    <small id="approval-expiry"></small>
  </div>
`;
document.body.append(approvalOverlay);

let activeApproval = null;
async function answerApproval(approved) {
  const request = activeApproval;
  if (!request) return;
  activeApproval = null;
  approvalOverlay.hidden = true;
  try {
    await invoke("resolve_approval", {
      response: { requestId: request.request_id, approved }
    });
  } catch (error) {
    console.error("approval response failed", error);
  }
}

document.querySelector("#approval-deny").addEventListener("click", () => answerApproval(false));
document.querySelector("#approval-allow").addEventListener("click", () => answerApproval(true));
const approvalListenerReady = listen("xiaoshen://approval-request", (event) => {
  const request = event.payload || {};
  if (!request.request_id || !request.verb) return;
  // If a second request arrives while a dialog is open, deny the old one.
  if (activeApproval) answerApproval(false);
  activeApproval = request;
  document.querySelector("#approval-summary").textContent =
    request.summary || ("操作类型：" + request.verb);
  document.querySelector("#approval-reason").textContent =
    request.reason || "此操作需要你的确认。";
  document.querySelector("#approval-expiry").textContent =
    "本次确认将在 " + (request.expires_in_s || 90) + " 秒后失效；超时将自动拒绝。";
  approvalOverlay.hidden = false;
  document.querySelector("#approval-deny").focus();
  window.setTimeout(() => {
    if (activeApproval?.request_id === request.request_id) answerApproval(false);
  }, Math.max(1, request.expires_in_s || 90) * 1000);
}).catch(() => {});

const approvalExpiredListenerReady = listen("xiaoshen://approval-expired", (event) => {
  const requestId = event.payload?.request_id;
  if (activeApproval && activeApproval.request_id === requestId) {
    answerApproval(false);
  }
}).catch(() => {});

const status = document.querySelector("#native-status");
const connection = document.querySelector("#connection-label");
const statePill = document.querySelector(".state-pill");
const taskState = document.querySelector(".empty-state strong");
const taskDetail = document.querySelector(".empty-state p");
let activeTaskId = null;
const historyCard = document.querySelector(".quick-card");
const recoveryPanel = document.querySelector("#recovery-panel");
const recoveryList = document.querySelector("#recovery-list");
let recoverableTasks = [];

function renderRecoverableTasks(tasks) {
  recoverableTasks = Array.isArray(tasks) ? tasks.slice(0, 10) : [];
  recoveryList.replaceChildren();
  recoveryPanel.hidden = recoverableTasks.length === 0;
  for (const task of recoverableTasks) {
    const row = document.createElement("div");
    row.className = "recovery-item";
    const details = document.createElement("div");
    details.className = "recovery-details";
    const title = document.createElement("strong");
    title.textContent = task.title || "未命名任务";
    const summary = document.createElement("small");
    summary.textContent = task.summary || ("中断原因：" + (task.interrupt_reason || "未知"));
    details.append(title, summary);
    const resume = document.createElement("button");
    resume.type = "button";
    resume.textContent = "重新检查并恢复";
    resume.addEventListener("click", async () => {
      resume.disabled = true;
      try {
        await invoke("set_runtime_task", { taskId: task.task_id, title: "", action: "resume" });
        activeTaskId = task.task_id;
        document.querySelector("#send").disabled = true;
        document.querySelector("#cancel-task").disabled = false;
        taskState.textContent = task.title || "恢复任务";
        taskDetail.textContent = "正在重新观察当前屏幕，并核对历史进度；不会盲目重复旧操作。";
        renderRecoverableTasks(recoverableTasks.filter(item => item.task_id !== task.task_id));
      } catch (error) {
        summary.textContent = "恢复请求失败：" + String(error);
        resume.disabled = false;
      }
    });
    row.append(details, resume);
    recoveryList.append(row);
  }
}

const runtimeWorkerListenerReady = listen("xiaoshen://runtime-worker", (event) => {
  const message = event.payload || {};
  const data = message.data || {};
  if (message.event === "runtime.ready" || message.event === "runtime.snapshot") {
    connection.textContent = data.connected ? "Runtime Worker 已连接" : "Runtime Worker 已断开";
    status.textContent = data.detail || "Runtime Worker 已连接；Brain 安全预览已就绪。";
    statePill.textContent = data.desktop_control_enabled ? "执行适配器已启用" : "Brain 安全预览";
    taskState.textContent = data.task?.title || "Runtime Worker 已连接";
    taskDetail.textContent = data.task?.summary || data.detail ||
      "Brain 将先观察屏幕并生成安全预览，不会执行鼠标或键盘输入。";
    activeTaskId = data.task?.task_id || null;
    document.querySelector("#send").disabled = Boolean(activeTaskId);
    document.querySelector("#cancel-task").disabled = !activeTaskId;
    renderRecoverableTasks(data.recoverable_tasks);
    const durableCount = data.durable_recent_tasks?.length || 0;
    const recoverableCount = data.recoverable_tasks?.length || 0;
    historyCard.querySelector("small").textContent = durableCount
      ? "已保存 " + durableCount + " 条 · 可恢复 " + recoverableCount + " 条"
      : "暂无已保存任务记录";
    if (data.permission) {
      renderPermissionSetting({
        mode: data.permission.mode,
        message: "Python Runtime 已同步当前会话权限；桌面执行适配器仍关闭。"
      });
    }
  } else if (message.event === "permission.changed") {
    renderPermissionSetting({
      mode: data.mode,
      message: data.granted
        ? "权限已同步到 Python Runtime 当前会话。"
        : "当前会话已回到安全预览模式。"
    });
  } else if (message.event === "runtime.stop_requested") {
    taskDetail.textContent = "权限已撤销：运行时已收到停止与释放输入请求。";
  } else if (message.event === "runtime.input_monitor") {
    permissionRuntimeNote.textContent = data.enabled
      ? "用户接管监控已启用：检测到键盘或鼠标操作时，小深会中断当前任务。Esc 连按两次可触发紧急停止。"
      : "用户接管监控未能启动；当前仍为安全预览模式。" +
        (data.error ? " 原因：" + data.error : "");
  } else if (message.event === "runtime.kill_switch") {
    taskDetail.textContent = "已触发紧急停止（Esc 连按两次）。当前任务已请求中断。";
    document.querySelector("#send").disabled = false;
    document.querySelector("#cancel-task").disabled = true;
    activeTaskId = null;
  } else if (message.event === "task.state") {
    if (data.task?.task_id) activeTaskId = data.task.task_id;
    taskState.textContent = data.task?.title || "当前没有活动任务";
    taskDetail.textContent = "任务状态：" + (data.task?.state || "unknown") +
      (data.task?.summary ? " · " + data.task.summary : "");
    if (["done", "asked", "unverified", "max_turns", "timeout", "stopped", "stuck", "error", "interrupted"].includes(data.task?.state)) {
      document.querySelector("#send").disabled = false;
      document.querySelector("#cancel-task").disabled = true;
      activeTaskId = null;
      const task = data.task;
      if (["interrupted", "error", "timeout", "max_turns", "stuck", "unverified"].includes(task.state)) {
        renderRecoverableTasks([task, ...recoverableTasks.filter(item => item.task_id !== task.task_id)]);
      } else {
        renderRecoverableTasks(recoverableTasks.filter(item => item.task_id !== task.task_id));
      }
    }
    if (Number.isInteger(data.recent_count)) {
      historyCard.querySelector("small").textContent = "当前会话 " + data.recent_count + " 条记录";
    }
  } else if (message.event === "brain.models") {
    permissionRuntimeNote.textContent =
      "Brain 模型：规划 " + (data.planner || "未知") + " · 决策 " + (data.decider || "未知") +
      " · 执行模式：安全预览";
  } else if (message.event === "brain.log") {
    taskDetail.textContent = data.message || "Brain 正在处理任务。";
  } else if (message.event === "brain.voice_followup") {
    voiceDescription.textContent = data.queued_during_startup
      ? "语音补充已排队，将加入当前任务。"
      : "语音补充已加入当前 Brain 任务。";
  } else if (message.event === "brain.completed") {
    taskDetail.textContent = "任务结束：" + (data.status || "unknown") +
      " · 轮次 " + (data.turns || 0) + " · 指令 " + (data.commands || 0) +
      (data.summary ? " · " + data.summary : "");
    document.querySelector("#send").disabled = false;
    document.querySelector("#cancel-task").disabled = true;
  } else if (message.event === "runtime.error") {
    permissionRuntimeNote.textContent = "Runtime Worker：" + (data.error || "未知错误");
    if (data.error === "task_not_current" || data.error === "brain_followup_not_ready") {
      voiceDescription.textContent = "语音补充未能加入当前任务；请重新说出完整任务。";
    }
    document.querySelector("#send").disabled = !activeTaskId;
    document.querySelector("#cancel-task").disabled = !activeTaskId;
  }
}).catch(() => {});

const runtimeWorkerClosedListenerReady = listen("xiaoshen://runtime-worker-closed", () => {
  invoke("revoke_runtime_permissions").catch(() => {});
  connection.textContent = "Runtime Worker 已断开";
  status.textContent = "Runtime Worker 已退出；当前回到安全预览模式。";
  statePill.textContent = "安全预览模式";
  permissionMode.value = "preview";
  permissionState.textContent = "安全预览";
  permissionRuntimeNote.textContent = "Runtime Worker 已退出；权限不再有效。";
  activeTaskId = null;
  document.querySelector("#send").disabled = false;
  document.querySelector("#cancel-task").disabled = true;
}).catch(() => {});
document.querySelector("#send").addEventListener("click", async () => {
  const input = document.querySelector("#task");
  const button = document.querySelector("#send");
  const cancel = document.querySelector("#cancel-task");
  const title = input.value.trim();
  if (!title) {
    input.focus();
    return;
  }
  button.disabled = true;
  const taskId = "companion-" + Date.now().toString(36);
  activeTaskId = taskId;
  try {
    await invoke("set_runtime_task", { taskId, title, action: "start" });
    taskState.textContent = title;
    taskDetail.textContent = "任务已提交给 Freefall Brain，正在初始化安全预览…";
    cancel.disabled = activeTaskId !== taskId;
  } catch (error) {
    taskDetail.textContent = "任务提交失败：" + String(error);
    if (activeTaskId === taskId) activeTaskId = null;
    cancel.disabled = true;
    button.disabled = false;
  }
});

document.querySelector("#cancel-task").addEventListener("click", async () => {
  const cancel = document.querySelector("#cancel-task");
  cancel.disabled = true;
  try {
    if (activeTaskId) {
      await invoke("set_runtime_task", {
        taskId: activeTaskId,
        title: "",
        action: "interrupt"
      });
    }
    taskDetail.textContent = "已发送停止请求，正在取消当前 Brain 任务并释放输入。";
    document.querySelector("#send").disabled = false;
    activeTaskId = null;
  } catch (error) {
    taskDetail.textContent = "停止请求失败：" + String(error);
    cancel.disabled = false;
  }
});

const voiceToggle = document.querySelector("#voice-enabled");
const voiceLabel = document.querySelector("#voice-switch-label");
const voiceDescription = document.querySelector("#voice-description");
const voiceEngineStatus = document.querySelector("#voice-engine-status");

const permissionMode = document.querySelector("#permission-mode");
const permissionState = document.querySelector("#permission-state");
const permissionDescription = document.querySelector("#permission-description");
const permissionRuntimeNote = document.querySelector("#permission-runtime-note");

function renderPermissionSetting(setting) {
  permissionMode.value = setting.mode;
  permissionState.textContent = setting.mode === "continuous"
    ? "持续授权" : setting.mode === "per_action" ? "逐次授权" : "安全预览";
  permissionDescription.textContent = setting.mode === "continuous"
    ? "持续授权偏好已同步到当前会话；当前版本仍处于安全预览，鼠标和键盘注入保持关闭。未来启用实时执行后，高风险操作仍会单独确认。"
    : setting.mode === "per_action"
      ? "逐次授权偏好已同步；当前版本仅做屏幕观察与计划预览，不会执行鼠标和键盘操作。"
      : "只允许观察和分析，不允许执行桌面操作。";
  permissionRuntimeNote.textContent = setting.message;
}

permissionMode.addEventListener("change", async () => {
  permissionMode.disabled = true;
  try {
    const setting = await invoke("set_permission_mode", { mode: permissionMode.value });
    renderPermissionSetting(setting);
  } catch (error) {
    permissionRuntimeNote.textContent = "权限设置失败：" + String(error);
    await loadPermissionSetting();
  } finally {
    permissionMode.disabled = false;
  }
});

async function loadPermissionSetting() {
  try {
    await Promise.all([
      approvalListenerReady,
      approvalExpiredListenerReady,
      runtimeWorkerListenerReady,
      runtimeWorkerClosedListenerReady,
    ]);
    const setting = await invoke("get_permission_mode");
    renderPermissionSetting(setting);
    const worker = await invoke("start_runtime_worker", { permissionMode: setting.mode });
    permissionRuntimeNote.textContent = worker.detail;
  } catch (error) {
    permissionRuntimeNote.textContent = "Runtime Worker 启动失败；桌面执行保持关闭：" + String(error);
  }
}

document.querySelector("#permission-revoke").addEventListener("click", async () => {
  const button = document.querySelector("#permission-revoke");
  button.disabled = true;
  try {
    await invoke("revoke_runtime_permissions");
    permissionMode.value = "preview";
    renderPermissionSetting({
      mode: "preview",
      message: "已发送立即撤销指令；普通执行权限已关闭，输入释放信号已发送。"
    });
  } catch (error) {
    permissionRuntimeNote.textContent = "撤销授权失败：" + String(error);
  } finally {
    button.disabled = false;
  }
});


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
  voiceShutdownRequested = !requested;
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

// Preserve the detailed error event when the following lifecycle event says only state=error.
let lastVoiceError = "";
let lastVoiceErrorCode = "";
let voiceShutdownRequested = false;
// Render actual worker state and transcripts; a saved preference is not proof of listening.
async function submitVoiceTranscript(text) {
  const transcript = String(text || "").trim();
  if (!transcript) return;
  let startedTaskId = null;
  try {
    const normalized = transcript.replace(/[，。！？、,.!?\s]/g, "").replace(/^小深/, "");
    const stopPhrases = new Set(["停止", "停下", "停止任务", "停止当前任务", "取消任务", "停止执行", "立即停止"]);
    if (activeTaskId && stopPhrases.has(normalized)) {
      const taskId = activeTaskId;
      await invoke("set_runtime_task", { taskId, title: "", action: "interrupt" });
      activeTaskId = null;
      document.querySelector("#send").disabled = false;
      document.querySelector("#cancel-task").disabled = true;
      voiceDescription.textContent = "已收到语音停止指令，正在停止当前 Brain 任务。";
      return;
    }
    if (activeTaskId) {
      await invoke("set_runtime_task", {
        taskId: activeTaskId,
        title: transcript,
        action: "followup"
      });
      voiceDescription.textContent = "语音补充已加入当前 Brain 任务：" + transcript;
      return;
    }
    const taskId = "voice-" + Date.now().toString(36);
    startedTaskId = taskId;
    activeTaskId = taskId;
    document.querySelector("#send").disabled = true;
    await invoke("set_runtime_task", { taskId, title: transcript, action: "start" });
    taskState.textContent = transcript;
    taskDetail.textContent = "语音请求已提交给 Freefall Brain，正在初始化安全预览…";
    document.querySelector("#cancel-task").disabled = activeTaskId !== taskId;
  } catch (error) {
    if (startedTaskId && activeTaskId === startedTaskId) {
      activeTaskId = null;
      document.querySelector("#send").disabled = false;
      document.querySelector("#cancel-task").disabled = true;
    }
    voiceDescription.textContent = "语音已识别，但提交给 Brain 失败：" + String(error);
  }
}

const voiceWorkerListenerReady = listen("xiaoshen://voice-worker", (event) => {
  const message = event.payload || {};
  if (message.event === "state") {
    const active = message.state === "listening" || message.state === "starting";
    if (message.state === "starting") {
      lastVoiceError = "";
      lastVoiceErrorCode = "";
      voiceShutdownRequested = false;
    }
    // An error stops microphone capture, not the worker process. Keep the
    // switch ON while that process is alive so the user can still turn it OFF
    // and send the stop command. A pending user stop always wins this race.
    voiceToggle.checked = message.state === "error"
      ? !voiceShutdownRequested
      : active;
    voiceLabel.textContent = message.state === "error"
      ? (voiceShutdownRequested ? "正在停止" : "启动失败 · 可停止")
      : message.state === "listening" ? "正在监听" : active ? "启动中" : "关闭";
    if (message.state !== "error" || !lastVoiceErrorCode) {
      voiceEngineStatus.textContent = "语音服务：" + message.state;
    }
    voiceDescription.textContent = message.state === "listening"
      ? "语音识别已启动。识别文本不会自动执行桌面操作。"
      : message.state === "error"
        ? (lastVoiceError || "语音服务发生错误，请检查模型、依赖和麦克风权限。")
        : "语音服务已停止。";
  } else if (message.event === "models") {
    const fmt = (m) => [m?.vendor, m?.model].filter(Boolean).join(":") || "默认";
    const fallback = message.decider_fallback
      ? "（缺少 API Key，已回退本地模型）"
      : "";
    document.querySelector("#voice-models").textContent =
      "ASR：" + fmt(message.stt) + " · 意图模型：" + fmt(message.decider) + fallback +
      " · 主模型：" + fmt(message.planner);
  } else if (message.event === "intent") {
    // VoicePipeline's decider only checks whether speech is addressed to
    // XiaoShen and complete enough to accept. It is not the task planner.
    voiceDescription.textContent = "语音意图初筛通过（尚未进入任务规划）：" + message.text;
  } else if (message.event === "transcript") {
    voiceDescription.textContent = (message.final ? "识别结果：" : "正在识别：") + message.text;
    if (message.final) submitVoiceTranscript(message.text);
  } else if (message.event === "stopped") {
    voiceShutdownRequested = true;
    voiceToggle.checked = false;
    voiceLabel.textContent = "已停止";
    voiceEngineStatus.textContent = "语音服务：已正常停止";
    voiceDescription.textContent = "语音服务已正常停止。";
  } else if (message.event === "error") {
    lastVoiceError = message.message || "语音服务异常";
    lastVoiceErrorCode = message.code || "";
    // The failed capture task has ended, but the long-lived Python worker
    // is still available for an explicit stop/retry. Keep OFF actionable.
    voiceToggle.checked = !voiceShutdownRequested;
    voiceLabel.textContent = voiceShutdownRequested ? "正在停止" : "启动失败 · 可停止";
    voiceEngineStatus.textContent = message.code === "microphone_init_failed"
      ? "语音服务：麦克风初始化失败"
      : message.code === "stt_key_missing"
        ? "语音服务：缺少识别密钥"
        : message.code === "voice_dependency_missing"
          ? "语音服务：缺少运行依赖"
          : message.code === "voice_model_config_invalid"
            ? "语音服务：模型配置错误"
            : message.code === "voice_model_timeout"
              ? "语音服务：模型初始化超时"
              : "语音服务：启动失败";
    voiceDescription.textContent = lastVoiceError;
  }
}).catch(() => {});

const voiceWorkerOutputClosedListenerReady = listen("xiaoshen://voice-worker-output-closed", async () => {
  // A closed stdout pipe is not proof that the child exited. Ask Rust to
  // reap/check the actual process before presenting an exit state.
  try {
    const setting = await invoke("get_voice_setting");
    renderVoiceSetting(setting);
    if (!setting.enabled) {
      voiceLabel.textContent = "已停止";
      voiceEngineStatus.textContent = "语音服务：进程已退出";
      voiceDescription.textContent = voiceShutdownRequested
        ? "语音工作进程已正常停止。"
        : "语音工作进程意外退出。重新启用语音即可重新启动。";
    }
  } catch (_) {
    voiceDescription.textContent = "语音输出通道已关闭，暂时无法确认工作进程状态。";
  }
}).catch(() => {});

try {
  // Do not start a child until both event subscriptions are installed; the
  // worker can emit ready/state/error immediately after the Tauri command.
  await Promise.all([voiceWorkerListenerReady, voiceWorkerOutputClosedListenerReady]);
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

loadPermissionSetting();
