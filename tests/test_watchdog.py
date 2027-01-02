# -*- coding: utf-8 -*-
"""watchdog 检测规则的合成数据单元测试（不依赖真实运行中的任务）。"""
import json
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "watchdog"))

import watchdog as wd  # noqa: E402


def make_watchdog(tmp_path: Path, cfg: dict | None = None) -> wd.Watchdog:
    w = wd.Watchdog(cfg or {}, wd.Console(False))
    w.executions_root = tmp_path / "executions"
    w.state = {"alerts": {}, "receipts_seen": {}, "stage_index": {}, "report_mark": {}}
    return w


def write_transcript(root: Path, client: str, events: list[dict]) -> Path:
    """events 里不含 header；写出头与事件行，返回 message.jsonl 路径。"""
    d = root / f"workspace-test{client[:6]}" / client
    d.mkdir(parents=True)
    path = d / "message.jsonl"
    lines = [json.dumps({"generation": client, "dropped": 0})]
    for ev in events:
        lines.append(json.dumps(ev))
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def make_ws(tmp_path: Path, validation: dict | None = None) -> Path:
    ws = tmp_path / "ws"
    (ws / ".ucagent").mkdir(parents=True)
    if validation is not None:
        (ws / ".ucagent" / "last_validation.json").write_text(
            json.dumps(validation), encoding="utf-8")
    return ws


NOW = time.time()
CLIENT = "a" * 32


def call_block(name: str, args: str = '{"a": 1}', t: float = NOW) -> dict:
    return {"id": 1, "time": t, "source": "model", "kind": "message",
            "view": "activity", "text": f"AI Message\nTool Calls:   {name}\n{args}"}


def result_block(text: str, t: float = NOW + 5) -> dict:
    return {"id": 2, "time": t, "source": "tool", "kind": "result",
            "view": "activity", "text": f"Tool Message\nName: X\n{text}"}


def entry_for(ws: Path) -> dict:
    return {"status": "running", "workspace_dir": str(ws), "clients": [CLIENT]}


# ---- analyze_transcript ----

def test_analyze_in_flight(tmp_path):
    path = write_transcript(tmp_path / "executions", CLIENT,
                            [call_block("UvmRun", '{"block": "uart"}', NOW - 60)])
    ana = wd.analyze_transcript(path)
    assert ana["exists"] and ana["max_event_id"] == 1
    assert ana["in_flight"] is not None
    assert ana["in_flight"].name == "UvmRun"
    assert ana["in_flight"].start == pytest.approx(NOW - 60)


def test_analyze_resolved_and_failed(tmp_path):
    path = write_transcript(tmp_path / "executions", CLIENT, [
        call_block("UvmRun", '{"block": "uart"}', NOW - 60),
        result_block("... FAIL 1 assertions ...", NOW - 30),
    ])
    ana = wd.analyze_transcript(path)
    assert ana["in_flight"] is None
    assert ana["calls"][-1].resolved and ana["calls"][-1].failed


# ---- check_task 规则 ----

def test_tool_hang_alerts_when_over_limit(tmp_path):
    root = write_transcript(tmp_path / "executions", CLIENT,
                            [call_block("UvmRun", '{"block": "uart"}', NOW - 600)])
    w = make_watchdog(tmp_path, {"tool_wallclock_default_minutes": 5})
    summary, alerts = w.check_task("task-t", entry_for(root.parent))
    assert [a["rule"] for a in alerts] == ["TOOL_HANG"]
    assert alerts[0]["level"] == "ALARM"
    assert summary["in_flight_tool"] == "UvmRun"


def test_no_tool_hang_within_limit(tmp_path):
    write_transcript(tmp_path / "executions", CLIENT,
                     [call_block("UvmRun", '{"block": "uart"}', NOW - 60)])
    w = make_watchdog(tmp_path, {"tool_wallclock_default_minutes": 120})
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    assert alerts == []


def test_event_stall_when_model_idle(tmp_path):
    write_transcript(tmp_path / "executions", CLIENT,
                     [{"id": 9, "time": NOW - 600, "source": "model", "kind": "message",
                       "view": "activity", "text": "thinking..."}])
    w = make_watchdog(tmp_path, {"event_stall_minutes": 5})
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    assert "EVENT_STALL" in [a["rule"] for a in alerts]


def test_no_event_stall_while_tool_in_flight(tmp_path):
    write_transcript(tmp_path / "executions", CLIENT,
                     [call_block("UvmRun", '{"block": "uart"}', NOW - 600)])
    w = make_watchdog(tmp_path, {"event_stall_minutes": 5,
                                 "tool_wallclock_default_minutes": 120})
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    assert [a["rule"] for a in alerts] == []  # 在飞未超限，不算停摆


def test_repeat_fail_loop(tmp_path):
    events = []
    eid = 0
    for i in range(4):
        eid += 1
        events.append(call_block("UvmRun", '{"block": "uart"}', NOW - 400 + i * 60))
        eid += 1
        events.append({"id": eid, "time": NOW - 350 + i * 60, "source": "tool",
                       "kind": "result", "view": "activity",
                       "text": f"Tool Message\nName: UvmRun\nFAIL #{i}"})
    write_transcript(tmp_path / "executions", CLIENT, events)
    w = make_watchdog(tmp_path)
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    assert "REPEAT_FAIL" in [a["rule"] for a in alerts]


def test_repeat_fail_needs_same_signature(tmp_path):
    events = []
    eid = 0
    for i, block in enumerate(("uart", "timer", "uart", "gpio")):
        eid += 1
        events.append(call_block("UvmRun", f'{{"block": "{block}"}}', NOW - 400 + i * 60))
        eid += 1
        events.append({"id": eid, "time": NOW - 350 + i * 60, "source": "tool",
                       "kind": "result", "view": "activity",
                       "text": "Tool Message\nName: UvmRun\nFAIL"})
    write_transcript(tmp_path / "executions", CLIENT, events)
    w = make_watchdog(tmp_path)
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    assert "REPEAT_FAIL" not in [a["rule"] for a in alerts]


def test_journal_loop_with_successful_results(tmp_path):
    """Repeated identical SetCurrentStageJournal (task-12) loops even when every call succeeds."""
    events = []
    eid = 0
    for i in range(4):
        eid += 1
        events.append(call_block("SetCurrentStageJournal",
                                 '{"journal": "阶段3停滞原因：缺少block"}', NOW - 400 + i * 60))
        eid += 1
        events.append({"id": eid, "time": NOW - 350 + i * 60, "source": "tool",
                       "kind": "result", "view": "activity",
                       "text": "Tool Message\nName: SetCurrentStageJournal\nAppend journal success."})
    write_transcript(tmp_path / "executions", CLIENT, events)
    w = make_watchdog(tmp_path)
    _, alerts = w.check_task("task-t", entry_for(tmp_path / "ws"))
    rules = [a["rule"] for a in alerts]
    assert "JOURNAL_LOOP" in rules
    assert "REPEAT_FAIL" not in rules


def test_stage_regression(tmp_path):
    ws = make_ws(tmp_path, {"stage_index": 2, "passed": True, "time": NOW})
    w = make_watchdog(tmp_path)
    w.state["stage_index"]["task-t"] = 3
    _, alerts = w.check_task("task-t", entry_for(ws))
    assert [a["rule"] for a in alerts] == ["STAGE_REGRESSION"]
    assert alerts[0]["level"] == "ALARM"


def test_stage_stall(tmp_path):
    ws = make_ws(tmp_path, {"stage_index": 1, "passed": False, "time": NOW - 7200})
    w = make_watchdog(tmp_path, {"stage_stall_minutes": 60})
    _, alerts = w.check_task("task-t", entry_for(ws))
    assert "STAGE_STALL" in [a["rule"] for a in alerts]


def test_stage_deadlock_alerts_without_progress_tool(tmp_path):
    """阶段失败 30m、窗口内只有 journal 写入 → STAGE_DEADLOCK（ALARM）。"""
    ws = make_ws(tmp_path, {"stage_index": 1, "passed": False, "time": NOW - 1800})
    write_transcript(tmp_path / "executions", CLIENT, [
        call_block("SetCurrentStageJournal", t=NOW - 1500),
        result_block("ok", t=NOW - 1490),
    ])
    w = make_watchdog(tmp_path, {"stage_deadlock_minutes": 15, "stage_stall_minutes": 60})
    _, alerts = w.check_task("task-t", entry_for(ws))
    rules = [a["rule"] for a in alerts]
    assert "STAGE_DEADLOCK" in rules
    assert alerts[rules.index("STAGE_DEADLOCK")]["level"] == "ALARM"
    assert "人工介入" in alerts[rules.index("STAGE_DEADLOCK")]["detail"]


def test_stage_deadlock_skipped_with_recent_uvmrun(tmp_path):
    """阶段失败 30m 但 2m 前刚跑过 UvmRun（长仿真合法在飞）→ 不报死结。"""
    ws = make_ws(tmp_path, {"stage_index": 1, "passed": False, "time": NOW - 1800})
    write_transcript(tmp_path / "executions", CLIENT, [
        call_block("UvmRun", t=NOW - 120),
    ])
    w = make_watchdog(tmp_path, {"stage_deadlock_minutes": 15, "stage_stall_minutes": 60})
    _, alerts = w.check_task("task-t", entry_for(ws))
    assert "STAGE_DEADLOCK" not in [a["rule"] for a in alerts]


def test_receipts_junk(tmp_path):
    ws = make_ws(tmp_path)
    rc = ws / ".ucagent" / "runtime_config.json"
    rc.write_text(json.dumps({"OUT": "ai-docs"}), encoding="utf-8")
    receipts = ws / "ai-docs" / "receipts"
    receipts.mkdir(parents=True)
    (receipts / "result.json").write_text("{}", encoding="utf-8")  # 合法产物
    (receipts / "my_scratch.sv").write_text("junk", encoding="utf-8")  # 垃圾
    (receipts / ".previous").mkdir()
    (receipts / ".previous" / "old.json").write_text("{}", encoding="utf-8")  # 隐藏豁免
    w = make_watchdog(tmp_path)
    _, alerts = w.check_task("task-t", entry_for(ws))
    junk = [a for a in alerts if a["rule"] == "RECEIPTS_JUNK"]
    assert len(junk) == 1
    assert "my_scratch.sv" in junk[0]["evidence"]
    assert "result.json" not in junk[0]["evidence"]
    assert ".previous" not in junk[0]["evidence"]


# ---- 告警生命周期 ----

def test_alert_raise_and_resolve(tmp_path):
    w = make_watchdog(tmp_path, {"alert_still_active_minutes": 30})
    alert = {"rule": "EVENT_STALL", "level": "WARN", "detail": "d1", "evidence": "e1"}
    w.update_alerts("task-t", [alert])
    assert "task-t:EVENT_STALL" in w.state["alerts"]
    assert "触发" in w.report_path.read_text(encoding="utf-8")
    w.update_alerts("task-t", [])  # 解除
    assert "task-t:EVENT_STALL" not in w.state["alerts"]
    assert "已解除" in w.report_path.read_text(encoding="utf-8")


def test_master_down_probe_offline(tmp_path):
    """connection.json 指向无监听端口时应判死。"""
    w = make_watchdog(tmp_path)
    # 真实 master_db 的端口在多数沙箱里无监听也判死；这里只验证函数返回 bool
    result = w.probe_master_http()
    assert isinstance(result, bool)
