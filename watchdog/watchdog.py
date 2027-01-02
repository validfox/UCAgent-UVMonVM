#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UCAgent-UVMonVM 驻守看门狗（方案 A：外挂只读观察，零侵入）。

对运行中的 UCAgent 任务做只读监控，检测"卡住"的步骤：
  1. EVENT_STALL      模型无响应：事件流长时间无新事件（非工具在飞）
  2. TOOL_HANG        工具在飞超过墙钟上限（长仿真合法上限默认 120 分钟）
  3. REPEAT_FAIL      同签名工具调用连续失败成环
  4. JOURNAL_LOOP     连续多次写入相同阶段日志（无进展的兜圈）
  5. STAGE_REGRESSION 工作流阶段回退
  5. STAGE_STALL      阶段长期校验失败不前进
  5b. STAGE_DEADLOCK  阶段校验失败且久无实质工具调用（疑似门槛死结，需人工介入）
  7. RECEIPTS_JUNK    ai-docs/receipts 出现允许清单外的垃圾文件
  8. TASK_QUIET       任务标记 running 但 transcript/进程日志全部沉寂（疑似猝死）
  9. MASTER_DOWN      Master HTTP 不可达但仍有 running 任务

告警出口（L1/L2）：
  - 控制台高亮输出（本窗口）
  - log/watchdog/watchdog-status.json   最新一轮检测结果（机器可读）
  - log/watchdog/watchdog-report.md     告警历史（含证据）

用法：
  python watchdog.py            常驻轮询（默认 30 秒一轮）
  python watchdog.py --once     只跑一轮就退出（冒烟测试）
  python watchdog.py --config x.json   用自定义配置覆盖默认值

只读原则：本脚本只读取 UCAgent 落盘文件与 master 只读 sqlite，绝不写入
UCAgent 的工作区；只往自己的 log/watchdog/ 目录写报告。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------- 常量

CONFIG_DEFAULTS = {
    "poll_interval_seconds": 30,
    "event_stall_minutes": 5,          # 模型无响应判定阈值
    "tool_wallclock_default_minutes": 120,  # 长仿真合法上限（用户暂定 2 小时）
    "tool_wallclock_overrides": {},    # {"uvmrun": 120} 按工具名(小写)覆盖
    "repeat_fail_threshold": 4,        # 同签名连续失败次数阈值
    "journal_loop_threshold": 4,       # 连续写入相同阶段日志次数阈值
    "stage_stall_minutes": 60,         # 阶段校验失败停滞阈值
    "stage_deadlock_minutes": 15,      # 阶段校验失败且无实质工具调用的死结判定阈值
    "stage_deadlock_progress_tools": ["UvmRun"],  # 视为"实质推进"的工具名（前缀匹配，不区分大小写）
    "task_quiet_minutes": 30,          # running 任务全日志沉寂阈值
    "alert_still_active_minutes": 30,  # 持续告警的重复上报间隔
    "master_probe_timeout_seconds": 3,
    "max_toolcall_history": 12,        # 参与重复失败判定的最近调用数
}

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = REPO_ROOT / "workspace"
MASTER_DB_DIR = WORKSPACE_DIR / ".ucagent" / "master_db"
LOG_DIR = REPO_ROOT / "log" / "watchdog"

RECEIPT_ALLOWLIST = {  # 与 uvmonvm/checkers/uvm_checkers.py 的 _UVMRUN_RECEIPT_FILES 一致
    "result.json", "grievous.log", "latest_sim.log", "receipt.json",
    "dashboard.html", "gcc_0.log", "gcc_1.log", "failed_run.json",
}

FAIL_KEYWORDS = ('"ok": false', "fail", "error", "exception", "traceback",
                 "mismatch", "refused", "denied", "✗", "❌")
TOOL_CALLS_MARK = "Tool Calls:"
RESULT_NAME_RE = re.compile(r"Name:\s*([A-Za-z_]\w*)")
CALL_NAME_RE = re.compile(r"Tool Calls:\s*([A-Za-z_]\w*)")

# ---------------------------------------------------------------- 工具函数

def now_ts() -> float:
    return time.time()


def fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def fmt_age(minutes: float) -> str:
    if minutes < 1:
        return f"{minutes * 60:.0f}s"
    if minutes < 90:
        return f"{minutes:.1f}m"
    return f"{minutes / 60:.1f}h"


def load_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def atomic_write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def enable_ansi() -> None:
    if os.name == "nt":
        os.system("")  # 让 Win10+ cmd/终端接受 ANSI 转义
    if not sys.stdout.isatty():
        return


class Console:
    RED = "\033[91m"
    YEL = "\033[93m"
    GRN = "\033[92m"
    DIM = "\033[90m"
    RST = "\033[0m"

    def __init__(self, color: bool):
        self.color = color and sys.stdout.isatty()

    def _wrap(self, text: str, code: str) -> str:
        return f"{code}{text}{self.RST}" if self.color else text

    def line(self, text: str) -> None:
        print(text, flush=True)

    def alert(self, level: str, text: str) -> None:
        mark = "!!" if level == "ALARM" else " ~"
        code = self.RED if level == "ALARM" else self.YEL
        print(f"{self._wrap(f'{mark} [{level}]', code)} {text}", flush=True)

    def info(self, text: str) -> None:
        print(f"{self._wrap(text, self.DIM)}", flush=True)


# ---------------------------------------------------------------- 事件流分析

class CallRecord:
    """一次工具调用：模型发出（含签名）→ 工具回执（含成败）。"""

    __slots__ = ("name", "sig", "start", "resolved", "failed", "result_text")

    def __init__(self, name: str, sig: str, start: float):
        self.name = name
        self.sig = sig
        self.start = start
        self.resolved = False
        self.failed = False
        self.result_text = ""


def analyze_transcript(path: Path) -> dict:
    """解析 message.jsonl，返回监控所需的摘要。文件不存在返回 None 型 dict。"""
    out = {
        "exists": False, "max_event_id": 0, "generation": None, "dropped": 0,
        "last_event_time": None, "mtime": None,
        "calls": [],          # 最近的 CallRecord（时间序）
        "in_flight": None,    # CallRecord 或 None
    }
    if not path.is_file():
        return out
    try:
        mtime = path.stat().st_mtime
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    out["exists"] = True
    out["mtime"] = mtime

    calls: list[CallRecord] = []
    max_id, dropped = 0, 0
    last_time = None

    for line in lines:
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if "generation" in ev and "dropped" in ev and "id" not in ev:
            out["generation"] = ev["generation"]
            dropped = int(ev.get("dropped") or 0)
            continue  # 轮转头
        eid = ev.get("id")
        if isinstance(eid, int) and eid > max_id:
            max_id = eid
        t = ev.get("time")
        if isinstance(t, (int, float)):
            last_time = t
        source, kind = ev.get("source"), ev.get("kind")
        text = str(ev.get("text") or "")
        if source == "model" and kind == "message" and TOOL_CALLS_MARK in text:
            m = CALL_NAME_RE.search(text)
            name = m.group(1) if m else "unknown"
            after = text.split(TOOL_CALLS_MARK, 1)[1]
            after = re.sub(r"call_[A-Za-z0-9_]+", "call_#", after)  # 调用 id 每次都变，归一化掉
            norm = re.sub(r"\d+", "#", re.sub(r"\s+", "", after))[:1024]
            rec = CallRecord(name, f"{name}:{norm}", t or now_ts())
            calls.append(rec)
        elif source == "tool" and kind == "result" and calls:
            rec = calls[-1]
            rec.resolved = True
            rec.result_text = text
            low = text.lower()
            rec.failed = any(k in low for k in FAIL_KEYWORDS)

    out["max_event_id"] = dropped + max_id
    out["last_event_time"] = last_time
    out["calls"] = calls[-CONFIG_MAX_HISTORY:]
    out["in_flight"] = next((c for c in reversed(calls) if not c.resolved), None)
    return out


CONFIG_MAX_HISTORY = CONFIG_DEFAULTS["max_toolcall_history"]


# ---------------------------------------------------------------- 监控主体

class Watchdog:
    def __init__(self, config: dict, console: Console):
        self.cfg = {**CONFIG_DEFAULTS, **config}
        global CONFIG_MAX_HISTORY
        CONFIG_MAX_HISTORY = int(self.cfg["max_toolcall_history"])
        self.console = console
        self.executions_root = Path.home() / ".ucagent" / "executions"
        self.state_path = LOG_DIR / "watchdog-state.json"
        self.status_path = LOG_DIR / "watchdog-status.json"
        self.report_path = LOG_DIR / "watchdog-report.md"
        self.state = load_json(self.state_path, {}) or {
            "alerts": {}, "receipts_seen": {}, "stage_index": {},
            "report_mark": {},
        }

    # ---- master 记录 ----
    def read_master(self) -> dict:
        """只读 master sqlite + 任务目录；返回 {task_id: {status, workspace_dir, clients[]}}。

        注意：运行中的任务在 records 里只有 collection='tasks' 状态行，
        'history' 行要到任务结束才写入，因此 client/workspace 一律从磁盘补齐。
        """
        import sqlite3
        tasks: dict[str, dict] = {}
        ws_dir_of: dict[str, str] = {}
        db = MASTER_DB_DIR / "management.sqlite3"
        if db.is_file():
            try:
                con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2)
                try:
                    rows = con.execute(
                        "SELECT collection, key, status, data FROM records").fetchall()
                finally:
                    con.close()
            except Exception:
                rows = []
            for collection, key, status, data in rows:
                if collection == "tasks":
                    tasks[key] = {"status": status, "workspace_dir": "", "clients": []}
                elif collection == "workspaces":
                    try:
                        ws_dir_of[key] = (json.loads(data) or {}).get("workspace_dir", "")
                    except Exception:
                        pass
        # client 目录与 workspace 目录从文件系统补齐
        hist_root = MASTER_DB_DIR / "task_history"
        for tid, entry in tasks.items():
            if hist_root.is_dir():
                run_dirs = [d for d in hist_root.glob(f"{tid}/*") if d.is_dir()]
                run_dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
                entry["clients"] = [d.name for d in run_dirs]
            ws = ws_dir_of.get(tid, "")
            if not ws:
                cand = sorted(WORKSPACE_DIR.glob(f"{tid}@*"))
                ws = str(cand[0]) if cand else ""
            entry["workspace_dir"] = ws
        return tasks

    def probe_master_http(self) -> bool:
        """Master 可达性：拿到任何 HTTP 响应（含 404）都算活；连接拒绝/超时才算死。"""
        conn = load_json(MASTER_DB_DIR / "connection.json", {}) or {}
        port = conn.get("port", 8800)
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/",
                    timeout=self.cfg["master_probe_timeout_seconds"]) as resp:
                return resp.status == 200
        except urllib.error.HTTPError:
            return True  # 有响应即活着（404 等也算）
        except Exception:
            return False

    # ---- transcript 定位 ----
    def find_transcript(self, client_id: str) -> Path | None:
        root = self.executions_root
        if not root.is_dir():
            return None
        for ws_dir in sorted(root.iterdir()):
            cand = ws_dir / client_id / "message.jsonl"
            if cand.is_file():
                return cand
        return None

    # ---- 各类检测 ----
    def check_task(self, task_id: str, entry: dict) -> tuple[dict, list]:
        alerts: list[dict] = []
        summary = {"task_id": task_id, "master_status": entry["status"],
                   "stage": None, "stage_passed": None,
                   "event_age_min": None, "in_flight_tool": None,
                   "in_flight_age_min": None, "alerts": []}
        ws_dir = Path(entry["workspace_dir"]) if entry.get("workspace_dir") else None

        # 1. 事件流
        transcript = None
        newest = None
        for client in entry.get("clients", []):
            cand = self.find_transcript(client)
            if cand and (newest is None or cand.stat().st_mtime > newest.stat().st_mtime):
                newest, transcript = cand, analyze_transcript(cand)
        if entry["status"] == "running" and transcript is not None:
            ana = transcript
            last_t = ana["last_event_time"]
            event_age = (now_ts() - last_t) / 60 if last_t else None
            summary["event_age_min"] = round(event_age, 2) if event_age is not None else None
            in_flight = ana["in_flight"]
            if in_flight:
                age = (now_ts() - in_flight.start) / 60
                summary["in_flight_tool"] = in_flight.name
                summary["in_flight_age_min"] = round(age, 2)
                limit = self.cfg["tool_wallclock_overrides"].get(
                    in_flight.name.lower(), self.cfg["tool_wallclock_default_minutes"])
                if age > limit:
                    alerts.append({
                        "rule": "TOOL_HANG", "level": "ALARM",
                        "detail": (f"工具 {in_flight.name} 自 {fmt_time(in_flight.start)} "
                                   f"在飞 {fmt_age(age)}，超过上限 {fmt_age(limit)}。"
                                   "若确为长仿真可忽略或调大 tool_wallclock；否则疑似仿真挂死。"),
                        "evidence": f"transcript={newest}",
                    })
            elif event_age is not None and event_age > self.cfg["event_stall_minutes"]:
                alerts.append({
                    "rule": "EVENT_STALL", "level": "WARN",
                    "detail": (f"事件流 {fmt_age(event_age)} 无新事件且无工具在飞，"
                               "疑似 LLM 端（Ollama）挂起或 agent 主循环卡死。"),
                    "evidence": f"max_event_id={ana['max_event_id']} transcript={newest}",
                })

            # 2. 重复失败环
            thr = int(self.cfg["repeat_fail_threshold"])
            tail = ana["calls"]
            if len(tail) >= thr:
                window = tail[-thr:]
                if all(c.failed for c in window) and len({c.sig for c in window}) == 1:
                    alerts.append({
                        "rule": "REPEAT_FAIL", "level": "WARN",
                        "detail": (f"工具 {window[0].name} 以相同参数连续失败 {thr} 次，"
                                   "模型陷入重复尝试循环。"),
                        "evidence": f"sig={window[0].sig[:120]}…",
                    })

            # 2b. 重复写相同 journal（成功回执也会成环，REPEAT_FAIL 抓不到）
            jthr = int(self.cfg["journal_loop_threshold"])
            tail = ana["calls"]
            if len(tail) >= jthr:
                window = tail[-jthr:]
                if (all(c.name == "SetCurrentStageJournal" and c.resolved for c in window)
                        and len({c.sig for c in window}) == 1):
                    alerts.append({
                        "rule": "JOURNAL_LOOP", "level": "WARN",
                        "detail": (f"连续 {jthr} 次写入相同内容的阶段日志（"
                                   "SetCurrentStageJournal），模型在原地兜圈、"
                                   "没有调用实质工具推进阶段。"),
                        "evidence": f"sig={window[0].sig[:120]}…",
                    })

        # 3. 阶段状态
        validation = None
        if ws_dir:
            validation = load_json(ws_dir / ".ucagent" / "last_validation.json")
        if isinstance(validation, dict):
            idx, passed, t = validation.get("stage_index"), validation.get("passed"), \
                validation.get("time")
            summary["stage"], summary["stage_passed"] = idx, passed
            prev = self.state.get("stage_index", {}).get(task_id)
            if isinstance(prev, int) and isinstance(idx, int) and idx < prev:
                alerts.append({
                    "rule": "STAGE_REGRESSION", "level": "ALARM",
                    "detail": f"工作流阶段从 {prev} 回退到 {idx}，可能发生了销毁性重跑。",
                    "evidence": f"last_validation.json @ {ws_dir}",
                })
            self.state.setdefault("stage_index", {})[task_id] = idx
            if passed is False and isinstance(t, (int, float)):
                age = (now_ts() - t) / 60
                if age > self.cfg["stage_stall_minutes"]:
                    alerts.append({
                        "rule": "STAGE_STALL", "level": "WARN",
                        "detail": (f"阶段 {idx} 校验失败已停滞 {fmt_age(age)} 未前进。"),
                        "evidence": f"last_validation.json @ {ws_dir}",
                    })
                # 5b. 校验死结：阶段失败已久，且最近没有实质工具调用（如 UvmRun）——
                #     agent 在"写审查文档/写 journal"的层面兜圈，门槛靠它自己走不出去。
                dl_limit = float(self.cfg["stage_deadlock_minutes"])
                if age > dl_limit and transcript is not None:
                    progress = tuple(str(n).lower() for n in self.cfg["stage_deadlock_progress_tools"])
                    last_progress = None
                    for c in transcript.get("calls") or []:
                        if getattr(c, "name", "") and c.name.lower().startswith(progress):
                            last_progress = c
                    desc = None
                    if last_progress is None:
                        since = age
                        desc = "窗口内没有任何实质工具调用"
                    else:
                        since = (now_ts() - last_progress.start) / 60
                        if since > dl_limit:
                            desc = f"最后一次实质工具调用 {last_progress.name} 在 {fmt_age(since)} 前"
                    if desc:
                        alerts.append({
                            "rule": "STAGE_DEADLOCK", "level": "ALARM",
                            "detail": (f"阶段 {idx} 校验失败已停滞 {fmt_age(age)}，且 {desc}——"
                                       "疑似校验死结（门槛无法通过且 agent 无可行动作），需要人工介入："
                                       "调整覆盖率目标/审批 coverage_waiver、修改设计或放宽规则。"),
                            "evidence": f"last_validation.json @ {ws_dir} transcript={newest}",
                        })

        # 4. 回执垃圾
        if ws_dir:
            out_dir = ""
            rc = load_json(ws_dir / ".ucagent" / "runtime_config.json", {}) or {}
            out_dir = rc.get("OUT", "ai-docs")
            receipts = ws_dir / out_dir / "receipts"
            if receipts.is_dir():
                junk = []
                for p in sorted(receipts.rglob("*")):
                    if not p.is_file():
                        continue
                    rel_parts = p.relative_to(receipts).parts
                    if any(part.startswith(".") for part in rel_parts):
                        continue
                    if p.name.lower() in RECEIPT_ALLOWLIST:
                        continue
                    junk.append(p.relative_to(ws_dir).as_posix())
                if junk:
                    alerts.append({
                        "rule": "RECEIPTS_JUNK", "level": "WARN",
                        "detail": f"回执目录出现 {len(junk)} 个非 UvmRun 产物文件。",
                        "evidence": "; ".join(junk[:10]),
                    })

        # 5. 任务沉寂（疑似猝死）
        if entry["status"] == "running":
            quiet_paths = []
            hist_dir = MASTER_DB_DIR / "task_history" / task_id
            for log_name in ("stdout.log", "stderr.log"):
                for run_dir in hist_dir.glob("*"):
                    f = run_dir / log_name
                    if f.is_file():
                        quiet_paths.append(f)
            if transcript and transcript.get("mtime"):
                quiet_paths.append(newest)
            fresh = [p for p in quiet_paths
                     if p.exists() and (now_ts() - p.stat().st_mtime) / 60
                     < self.cfg["task_quiet_minutes"]]
            if quiet_paths and not fresh and newest is None:
                alerts.append({
                    "rule": "TASK_QUIET", "level": "ALARM",
                    "detail": (f"任务标记 running 但找不到任何活跃 transcript，"
                               "且任务日志已沉寂，疑似进程已退出（假活）。"),
                    "evidence": f"log_dir={hist_dir}",
                })

        summary["alerts"] = [a["rule"] for a in alerts]
        return summary, alerts

    # ---- 告警生命周期 ----
    def update_alerts(self, task_id: str, new_alerts: list[dict]) -> None:
        store = self.state.setdefault("alerts", {})
        marks = self.state.setdefault("report_mark", {})
        now = now_ts()
        seen = set()
        for a in new_alerts:
            key = f"{task_id}:{a['rule']}"
            seen.add(key)
            rec = store.get(key)
            if rec is None:
                rec = store[key] = {"first_seen": now, "last_seen": now,
                                    "level": a["level"], "task": task_id,
                                    "rule": a["rule"], "detail": a["detail"],
                                    "evidence": a.get("evidence", "")}
                self.report(task_id, a, "触发")
            else:
                rec["last_seen"] = now
                rec["detail"] = a["detail"]
                rec["evidence"] = a.get("evidence", rec.get("evidence", ""))
                mark = marks.get(key, 0)
                if now - mark > self.cfg["alert_still_active_minutes"] * 60:
                    self.report(task_id, a, "仍持续")
            marks[key] = now
        for key, rec in list(store.items()):
            if rec.get("task") == task_id and key not in seen:
                self.report(task_id, rec, "已解除")
                store.pop(key, None)

    def report(self, task_id: str, alert: dict, status: str) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if not self.report_path.exists():
            self.report_path.write_text(
                "# UCAgent Watchdog 告警报告\n\n", encoding="utf-8")
        with open(self.report_path, "a", encoding="utf-8") as fh:
            fh.write(f"## [{fmt_time(now_ts())}] {task_id} · "
                     f"{alert['rule']} · {alert['level']} · {status}\n")
            fh.write(f"- 详情: {alert['detail']}\n")
            ev = alert.get("evidence") or ""
            if ev:
                fh.write(f"- 证据: {ev}\n")
            fh.write("\n")

    # ---- 单轮 ----
    def cycle(self) -> None:
        tasks = self.read_master()
        active = {tid: e for tid, e in tasks.items() if e.get("status") == "running"}
        master_ok = self.probe_master_http() if active else True
        if active and not master_ok:
            self.update_alerts("(master)", [{
                "rule": "MASTER_DOWN", "level": "WARN",
                "detail": "Master HTTP /api/status 不可达，但仍有 running 任务。",
                "evidence": f"connection.json @ {MASTER_DB_DIR}",
            }])
        else:
            self.update_alerts("(master)", [])  # master 恢复或无任务时清掉告警

        summaries = []
        for tid, entry in sorted(active.items()):
            summary, alerts = self.check_task(tid, entry)
            self.update_alerts(tid, alerts)
            summaries.append(summary)
            for a in alerts:
                self.console.alert(a["level"], f"[{tid}] {a['rule']} — {a['detail']}")
            stage = summary.get("stage")
            stage_s = f"stage={stage}({'✗' if summary.get('stage_passed') is False else '✓'})" \
                if stage is not None else "stage=-"
            tool = summary.get("in_flight_tool")
            tool_s = (f"tool={tool}({fmt_age(summary['in_flight_age_min'])})"
                      if tool else f"idle({fmt_age(summary['event_age_min'] or 0)})")
            self.console.line(
                f"[{fmt_time(now_ts())}] {tid} running {stage_s} {tool_s} "
                f"alerts={len(alerts)}")
        if not summaries:
            self.console.line(f"[{fmt_time(now_ts())}] 无 running 任务，待机。")

        atomic_write_json(self.status_path, {
            "updated": fmt_time(now_ts()),
            "master_http_ok": master_ok,
            "tasks": summaries,
            "active_alerts": [dict(v, key=k) for k, v in
                              self.state.get("alerts", {}).items()],
        })
        atomic_write_json(self.state_path, self.state)

    def run(self, once: bool) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.console.line(
            f"watchdog 启动: repo={REPO_ROOT}  轮询={self.cfg['poll_interval_seconds']}s")
        self.console.line(
            f"告警查看: ①本窗口  ②{self.status_path}  ③{self.report_path}")
        while True:
            try:
                self.cycle()
            except Exception as exc:  # 看门狗自身不能死
                self.console.alert("WARN", f"watchdog 内部异常（下轮重试）: {exc!r}")
            if once:
                break
            time.sleep(self.cfg["poll_interval_seconds"])


# ---------------------------------------------------------------- 入口

def main() -> None:
    enable_ansi()
    ap = argparse.ArgumentParser(description="UCAgent-UVMonVM 驻守看门狗（只读）")
    ap.add_argument("--once", action="store_true", help="只跑一轮就退出")
    ap.add_argument("--config", default=None, help="JSON 配置文件（覆盖默认值）")
    args = ap.parse_args()

    config = load_json(Path(__file__).resolve().parent / "watchdog.json", {}) or {}
    if args.config:
        config.update(load_json(Path(args.config), {}) or {})
    console = Console(color=True)
    Watchdog(config, console).run(once=args.once)


if __name__ == "__main__":
    main()
