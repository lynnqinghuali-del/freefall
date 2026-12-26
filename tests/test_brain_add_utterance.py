from __future__ import annotations

from freefall.brain.loop import Brain


def _brain_for_transcript(*, task_from_partial=False, task=""):
    brain = object.__new__(Brain)
    brain.transcript = []
    brain.feedback = []
    brain.task_from_partial = task_from_partial
    brain.task = task
    return brain


def test_final_transcript_upgrades_task_started_from_partial():
    brain = _brain_for_transcript(task_from_partial=True, task="打开")
    brain.add_utterance("打开浏览器并搜索天气")

    assert brain.transcript == ["打开浏览器并搜索天气"]
    assert brain.task == "打开浏览器并搜索天气"
    assert brain.task_from_partial is False
    assert brain.feedback == [
        "The user finished speaking; full request: '打开浏览器并搜索天气'"
    ]


def test_final_transcript_during_active_task_becomes_next_turn_feedback():
    brain = _brain_for_transcript(task="检查当前屏幕")
    brain.add_utterance("再重点检查右侧窗口")

    assert brain.transcript == ["再重点检查右侧窗口"]
    assert brain.task == "检查当前屏幕"
    assert brain.feedback == [
        "The user added a follow-up instruction: '再重点检查右侧窗口'"
    ]


def test_empty_final_transcript_is_ignored():
    brain = _brain_for_transcript()
    brain.add_utterance("  ")

    assert brain.transcript == []
    assert brain.feedback == []
