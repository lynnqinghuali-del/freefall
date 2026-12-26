import test from "node:test";
import assert from "node:assert/strict";

import { createVoiceHandoff } from "../src/voice_handoff.js";

function harness({ activeTaskId = null, failStart = false } = {}) {
  const calls = [];
  const statuses = [];
  const errors = [];
  const stopped = [];
  let currentTaskId = activeTaskId;
  let nextId = 0;

  const handoff = createVoiceHandoff({
    invoke: async (command, args) => {
      calls.push({ command, args });
      if (failStart && args.action === "start") throw new Error("runtime unavailable");
    },
    getActiveTaskId: () => currentTaskId,
    setActiveTaskId: (taskId) => { currentTaskId = taskId; },
    makeTaskId: () => "voice-test-" + (++nextId),
    onStatus: (message) => statuses.push(message),
    onError: (error) => errors.push(String(error)),
    onTaskStopped: (taskId) => stopped.push(taskId)
  });

  return {
    handoff,
    calls,
    statuses,
    errors,
    stopped,
    get activeTaskId() { return currentTaskId; },
    set activeTaskId(value) { currentTaskId = value; }
  };
}

test("actionable intent starts Brain before the final transcript arrives", async () => {
  const h = harness();
  await h.handoff.handleIntent("小深，帮我检查当前屏幕");
  assert.equal(h.activeTaskId, "voice-test-1");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start"]);
  assert.equal(h.calls[0].args.title, "小深，帮我检查当前屏幕");
});

test("identical final transcript does not duplicate the early intent", async () => {
  const h = harness();
  await h.handoff.handleIntent("小深，帮我检查当前屏幕");
  await h.handoff.handleFinal("小深，帮我检查当前屏幕");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start"]);
});

test("final transcript is sent as a correction when it extends the partial intent", async () => {
  const h = harness();
  await h.handoff.handleIntent("小深，帮我检查当前屏幕");
  await h.handoff.handleFinal("小深，帮我检查当前屏幕，并总结右侧窗口");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start", "followup"]);
  assert.equal(h.calls[1].args.task_id, h.calls[0].args.task_id);
  assert.equal(h.calls[1].args.title, "小深，帮我检查当前屏幕，并总结右侧窗口");
});

test("an active task receives early intent and only a changed final correction", async () => {
  const h = harness({ activeTaskId: "task-existing" });
  await h.handoff.handleIntent("再看一下左侧窗口");
  await h.handoff.handleFinal("再看一下左侧窗口的错误日志");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["followup", "followup"]);
  assert.equal(h.calls[0].args.task_id, "task-existing");
  assert.equal(h.calls[1].args.task_id, "task-existing");
});

test("stop intent is not executed until the final transcript confirms it", async () => {
  const h = harness({ activeTaskId: "task-stop" });
  await h.handoff.handleIntent("小深，停止当前任务");
  assert.equal(h.calls.length, 0);
  await h.handoff.handleFinal("小深，停止当前任务");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["interrupt"]);
  assert.equal(h.activeTaskId, null);
  assert.deepEqual(h.stopped, ["task-stop"]);
});

test("late final transcript cannot restart a task that ended after early intent", async () => {
  const h = harness();
  await h.handoff.handleIntent("小深，读取当前文档");
  h.activeTaskId = null;
  await h.handoff.handleFinal("小深，读取当前文档的第三页");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start"]);
  assert.equal(h.activeTaskId, null);
  assert.match(h.statuses.at(-1), /未重复提交/);
});

test("final transcript without an intent event still starts a task", async () => {
  const h = harness();
  await h.handoff.handleFinal("小深，描述当前屏幕");
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start"]);
  assert.equal(h.activeTaskId, "voice-test-1");
});

test("intent and final events are serialized even when delivered back-to-back", async () => {
  const h = harness();
  await Promise.all([
    h.handoff.handleIntent("小深，打开设置"),
    h.handoff.handleFinal("小深，打开系统设置")
  ]);
  assert.deepEqual(h.calls.map((call) => call.args.action), ["start", "followup"]);
});

test("failed early start clears the provisional task id and reports the error", async () => {
  const h = harness({ failStart: true });
  await h.handoff.handleIntent("小深，检查屏幕");
  assert.equal(h.activeTaskId, null);
  assert.equal(h.errors.length, 1);
});
