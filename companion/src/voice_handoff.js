const STOP_PHRASES = new Set([
  "停止", "停下", "停止任务", "停止当前任务", "取消任务",
  "取消当前任务", "停止执行", "立即停止", "终止任务"
]);

export function normalizeVoiceCommand(text) {
  return String(text || "")
    .trim()
    .replace(/[，。！？、,.!?\\s]/g, "")
    .replace(/^小深/, "");
}

export function isVoiceStopPhrase(text) {
  return STOP_PHRASES.has(normalizeVoiceCommand(text));
}

/**
 * Bridge VoicePipeline's early actionable-intent event and final transcript
 * into one ordered Runtime task stream.
 *
 * The early event starts/follows up the Brain. The final transcript is not
 * blindly submitted a second time: it is sent only when it corrects/extends
 * the early text. If the original task has ended or changed before the final
 * arrives, the final is discarded rather than accidentally starting a second task.
 */
export function createVoiceHandoff({
  invoke,
  getActiveTaskId,
  setActiveTaskId,
  onTaskStarted = () => {},
  onTaskStopped = () => {},
  onStatus = () => {},
  onError = () => {},
  makeTaskId = () => "voice-" + Date.now().toString(36)
}) {
  if (typeof invoke !== "function"
    || typeof getActiveTaskId !== "function"
    || typeof setActiveTaskId !== "function") {
    throw new TypeError("voice_handoff_requires_runtime_callbacks");
  }

  let queue = Promise.resolve();
  let pendingIntent = null;

  function enqueue(operation) {
    const result = queue.then(operation);
    queue = result.catch((error) => {
      onError(error);
    });
    return queue;
  }

  async function startTask(text) {
    const taskId = makeTaskId();
    setActiveTaskId(taskId);
    onTaskStarted(taskId, text);
    try {
      await invoke("set_runtime_task", { taskId, title: text, action: "start" });
      return taskId;
    } catch (error) {
      if (getActiveTaskId() === taskId) setActiveTaskId(null);
      throw error;
    }
  }

  async function sendFollowup(taskId, text) {
    await invoke("set_runtime_task", { taskId, title: text, action: "followup" });
  }

  async function interruptTask(taskId) {
    await invoke("set_runtime_task", { taskId, title: "", action: "interrupt" });
    if (getActiveTaskId() === taskId) setActiveTaskId(null);
    onTaskStopped(taskId);
    onStatus("已收到语音停止指令，正在停止当前 Brain 任务。");
  }

  async function routeIntent(rawText) {
    const text = String(rawText || "").trim();
    if (!text) return;

    const currentTaskId = getActiveTaskId();
    if (isVoiceStopPhrase(text)) {
      pendingIntent = { text, taskId: currentTaskId, stop: true };
      onStatus("已识别到停止意图，等待完整语音确认。");
      return;
    }

    if (currentTaskId) {
      await sendFollowup(currentTaskId, text);
      pendingIntent = { text, taskId: currentTaskId, stop: false };
      onStatus("语音指令已提前加入当前 Brain 任务。");
      return;
    }

    const taskId = await startTask(text);
    pendingIntent = { text, taskId, stop: false };
    onStatus("已提前提交语音意图给 Freefall Brain，正在理解并观察屏幕。");
  }

  async function routeFinal(rawText) {
    const text = String(rawText || "").trim();
    if (!text) return;

    const pending = pendingIntent;
    pendingIntent = null;

    if (isVoiceStopPhrase(text)) {
      const currentTaskId = getActiveTaskId();
      const targetTaskId = pending ? pending.taskId : currentTaskId;
      if (targetTaskId && targetTaskId === currentTaskId) {
        await interruptTask(targetTaskId);
      } else if (pending) {
        onStatus("停止语音到达时，原任务已结束或切换；未影响其他任务。");
      } else {
        onStatus("已识别停止指令，但当前没有运行中的任务。");
      }
      return;
    }

    if (pending) {
      const currentTaskId = getActiveTaskId();
      if (!pending.taskId || pending.taskId !== currentTaskId) {
        onStatus("最终识别结果到达时，原任务已结束或切换；为避免误启动新任务，本次未重复提交。");
        return;
      }
      if (pending.stop) {
        await sendFollowup(currentTaskId, text);
        onStatus("最终识别结果已加入当前 Brain 任务。");
        return;
      }
      if (normalizeVoiceCommand(text) === normalizeVoiceCommand(pending.text)) {
        onStatus("语音请求已提交给 Freefall Brain。");
        return;
      }
      await sendFollowup(currentTaskId, text);
      onStatus("最终识别结果已补充到当前 Brain 任务。");
      return;
    }

    const currentTaskId = getActiveTaskId();
    if (currentTaskId) {
      await sendFollowup(currentTaskId, text);
      onStatus("语音补充已加入当前 Brain 任务。");
      return;
    }
    await startTask(text);
    onStatus("语音请求已提交给 Freefall Brain，正在理解并观察屏幕。");
  }

  return {
    handleIntent(text) {
      return enqueue(() => routeIntent(text));
    },
    handleFinal(text) {
      return enqueue(() => routeFinal(text));
    }
  };
}
