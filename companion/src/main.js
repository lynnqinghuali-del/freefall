import "./style.css";
import { invoke } from "@tauri-apps/api/core";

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

try {
  const [appStatus, runtime, history] = await Promise.all([
    invoke("get_companion_status"),
    invoke("get_runtime_snapshot"),
    invoke("get_recent_tasks")
  ]);

  status.textContent = appStatus.message;
  connection.textContent = runtime.connected ? "已连接运行核心" : "尚未连接运行核心";
  statePill.textContent = runtime.connected ? runtime.state : "安全预览模式";
  taskState.textContent = runtime.currentTaskSummary || "尚未连接 Freefall 执行核心";
  taskDetail.textContent = runtime.detail;

  historyCard.querySelector("small").textContent =
    history.available ? `已有 ${history.tasks.length} 条记录` : "历史存储未接入";
} catch {
  status.textContent = "无法读取桌面服务状态";
  connection.textContent = "服务通信异常";
  statePill.textContent = "连接异常";
  taskState.textContent = "暂时无法读取运行状态";
  taskDetail.textContent = "请检查应用服务并重新启动。";
}
