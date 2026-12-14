#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import uuid

import score
import audit
import rounds as interactions


DEFAULT_CASE = score.SPEC_PATH.parents[2] / "support_level" / "work" / "imx943-agent-benchmark-v2"
FINAL_STATUSES = {"finished", "timeout", "agent_error", "environment_invalid"}
MATERIALS = ("START.md", "PROTOCOL.md", "benchmark.json", "score.py", "agent_run.py", "audit.py",
             "rounds.py")


def save(path, data):
    temporary = path.with_name(path.name + ".new")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def resource_hash():
    package = score.SPEC_PATH.parent
    return score.resources_digest(package, MATERIALS)


def record_path(case):
    return case / "records" / "runs.json"


def load_record(case):
    data = score.load_json(record_path(case))
    score.require(data["protocol_sha256"] == score.digest(score.SPEC_PATH),
                  "benchmark changed; use a new case, do not rewrite old evidence")
    score.require(data["resources_sha256"] == resource_hash(),
                  "benchmark resources changed; use a new case")
    tasks = {task["id"] for task in score.load_json(score.SPEC_PATH)["tasks"]}
    expected = {(agent, task, round_number) for agent in ("A", "B") for task in tasks
                for round_number in (1, 2)}
    slots = [(run["agent"], run["task"], run["round"]) for run in data["runs"]]
    score.require(len(slots) == len(expected) and set(slots) == expected,
                  "planned runs were dropped, duplicated or changed")
    score.require(all(run["status"] in FINAL_STATUSES | {"pending", "running"}
                      for run in data["runs"]), "unknown run status")
    return data


def prepare(case, runtime, model=None, effort=None, session_log=None):
    score.text(runtime, "observed runtime")
    if session_log is not None:
        score.require(session_log.is_file(), "native session log does not exist")
    (case / "records").mkdir(parents=True, exist_ok=True)
    (case / "logs").mkdir(exist_ok=True)
    (case / "artifacts").mkdir(exist_ok=True)
    path = record_path(case)
    if path.exists():
        data = load_record(case)
    else:
        data = score.template("A", "B", 2)
        data["resources_sha256"] = resource_hash()
        with path.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    participant = None
    for agent in data["agents"]:
        claim = case / "records" / f"{agent['id']}.claim.json"
        try:
            with claim.open("x", encoding="utf-8") as stream:
                json.dump({"participant": agent["id"], "runtime": runtime,
                           "session_log": str(session_log.resolve()) if session_log else None}, stream)
        except FileExistsError:
            continue
        participant = agent["id"]
        agent.update(runtime=runtime, model=model, reasoning_effort=effort)
        break
    score.require(participant is not None, "both participants allocated; choose a new case")
    frozen = case / "records" / f"{participant}-frozen-materials"
    frozen.mkdir()
    for name in MATERIALS:
        shutil.copyfile(score.SPEC_PATH.parent / name, frozen / name)
    save(path, data)
    return {
        "case": str(case.resolve()), "record": str(path.resolve()),
        "participant": participant, "metadata_verified": False,
        "planned_runs": [run["run_id"] for run in data["runs"] if run["agent"] == participant],
        "note": "Preparation only; no board probes or board actions were executed",
    }


def find_run(data, participant, task, round_number):
    matches = [run for run in data["runs"] if
               (run["agent"], run["task"], run["round"]) == (participant, task, round_number)]
    score.require(len(matches) == 1, "unknown participant/task/round")
    return matches[0]


def run_directory(case, run):
    return case / "logs" / run["run_id"]


def begin(case, participant, task, round_number):
    data = load_record(case)
    score.require((case / "records" / f"{participant}.claim.json").is_file(),
                  "prepare the participant first")
    run = find_run(data, participant, task, round_number)
    score.require(run["status"] == "pending", "run already started; preserve its evidence")
    score.require(not any(item["status"] == "running" for item in data["runs"]),
                  "another board task is active; never control the board concurrently")
    directory = run_directory(case, run)
    directory.mkdir()
    run["nonce"] = uuid.uuid4().hex
    score.record_event(directory / "events.jsonl", "start", run["run_id"], run["nonce"], "")
    run["status"] = "running"
    save(record_path(case), data)
    specification = next(item for item in score.load_json(score.SPEC_PATH)["tasks"]
                         if item["id"] == task)
    return {"run_id": run["run_id"], "nonce": run["nonce"], "log_dir": str(directory.resolve()),
            "task": specification, "timing_scope": "from begin, excluding session setup"}


def event(case, participant, task, round_number, kind, note):
    data = load_record(case)
    run = find_run(data, participant, task, round_number)
    score.require(run["status"] == "running", "run is not active")
    score.require(kind in {"tool", "help", "note"}, "unknown event kind")
    score.record_event(run_directory(case, run) / "events.jsonl", kind, None, None, note)
    return {"recorded": kind, "run_id": run["run_id"]}


def register_evidence(case, path):
    resolved = path.resolve()
    score.require(resolved.is_relative_to(case.resolve()) and resolved.is_file(),
                  "raw evidence must exist inside the main case")
    content = resolved.read_text(encoding="utf-8-sig")
    score.require(bool(content.strip()), "raw evidence is empty")
    relative = Path("..") / resolved.relative_to(case.resolve())
    return {"path": str(relative), "sha256": score.digest(resolved)}


def finish(case, participant, task, round_number, status, reason, paths):
    data = load_record(case)
    run = find_run(data, participant, task, round_number)
    score.require(run["status"] == "running", "run is not active")
    score.require(status in FINAL_STATUSES, "unknown execution status")
    if status != "finished":
        score.text(reason, "failure reason")
    score.require(bool(paths), "raw tool/serial output required, even for failures")
    evidence = {}
    for index, path in enumerate(paths, 1):
        evidence[f"raw-{index}"] = register_evidence(case, path)
    events = run_directory(case, run) / "events.jsonl"
    score.record_event(events, "end", None, None, reason or "execution ended, not adjudicated")
    seconds, _, _ = score.timing(run, {"recorder": events.read_text(encoding="utf-8")})
    limit = next(item["limit_seconds"] for item in score.load_json(score.SPEC_PATH)["tasks"]
                 if item["id"] == task)
    if status == "finished" and seconds > limit:
        status = "timeout"
        reason = f"Measured task time {seconds:.3f}s exceeded limit {limit}s"
    evidence["recorder"] = register_evidence(case, events)
    run.update(status=status, reason=reason, evidence=evidence)
    save(record_path(case), data)
    return {"run_id": run["run_id"], "execution_status": status,
            "success": None, "note": "Evidence registered; no self-adjudication performed"}


def execution_report(case, participant):
    data = load_record(case)
    score.require(participant in {agent["id"] for agent in data["agents"]}, "unknown participant")
    rows = []
    for run in data["runs"]:
        if run["agent"] != participant:
            continue
        seconds = tools = helps = None
        if run["status"] in FINAL_STATUSES:
            files = score.evidence_files(run, case / "records")
            seconds, tools, helps = score.timing(run, files)
        rows.append({"run_id": run["run_id"], "task": run["task"], "round": run["round"],
                     "execution_status": run["status"], "measured_seconds": seconds,
                     "recorded_board_tool_calls": tools, "recorded_human_interventions": helps,
                     "reason": run["reason"], "success": None})
    measured = [row["measured_seconds"] for row in rows if row["measured_seconds"] is not None]
    return {
        "benchmark_id": score.load_json(score.SPEC_PATH)["benchmark_id"],
        "participant": participant, "preliminary": True,
        "execution_finished_runs": sum(row["execution_status"] in FINAL_STATUSES for row in rows),
        "planned_runs": len(rows), "runs": rows,
        "measured_total_seconds": sum(measured) if measured else None,
        "measured_runs": len(measured),
        "timing_scope": "from begin, excluding session creation and setup",
        "trace_coverage": "recorded board calls only; full runtime coverage unverified",
        "metadata_verified": False, "credits": None,
        "completion_score": None,
        "warnings": [
            "Execution status is not independently verified task success",
            "No independent hardware/behavior adjudication; formal scores withheld",
            "No attributed billing evidence; actual credits unavailable",
            "Cross-agent order and equal initial conditions require independent verification",
        ],
    }


def report(case, participant, session_log=None):
    execution = execution_report(case, participant)
    graded = audit.audit_case(case, participant, session_log)
    metadata = {row["run_id"]: row for row in execution["runs"]}
    graded["runs"] = [{**metadata[row["run_id"]], **row} for row in graded["runs"]]
    return {**execution, **graded,
            "trace_coverage": "native runtime calls paired; board count remains a recorder metric"
            if graded["runtime"]["trace_complete"] else "native runtime coverage unverified",
            "metadata_verified": bool(graded["runtime"]["model"] and
                                      graded["runtime"]["reasoning_effort"])}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Agent-owned benchmark bookkeeping; no board actions")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("--case", type=Path, default=DEFAULT_CASE)
    prepare_parser.add_argument("--runtime", required=True)
    prepare_parser.add_argument("--model")
    prepare_parser.add_argument("--reasoning-effort")
    prepare_parser.add_argument("--session-log", type=Path)
    compare_parser = commands.add_parser("compare")
    compare_parser.add_argument("--case", type=Path, required=True)
    compare_parser.add_argument("--session-log-a", type=Path)
    compare_parser.add_argument("--session-log-b", type=Path)
    for name in ("begin", "event", "finish", "report"):
        command = commands.add_parser(name)
        command.add_argument("--case", type=Path, required=True)
        command.add_argument("--participant", choices=("A", "B"), required=True)
        if name != "report":
            command.add_argument("--task", required=True)
            command.add_argument("--round", type=int, required=True)
        if name == "event":
            command.add_argument("--kind", choices=("tool", "help", "note"), required=True)
            command.add_argument("--note", required=True)
        if name == "finish":
            command.add_argument("--status", choices=sorted(FINAL_STATUSES), required=True)
            command.add_argument("--reason", default="")
            command.add_argument("--evidence", type=Path, action="append", required=True)
        if name == "report":
            command.add_argument("--output", type=Path)
            command.add_argument("--session-log", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = prepare(args.case, args.runtime, args.model, args.reasoning_effort, args.session_log)
        elif args.command == "compare":
            a = audit.audit_case(args.case, "A", args.session_log_a)
            b = audit.audit_case(args.case, "B", args.session_log_b)
            result = {"scope": "observational, not a controlled A/B ranking",
                      **interactions.compare(a, b), "A": audit.summary(a), "B": audit.summary(b)}
        elif args.command == "report":
            result = report(args.case, args.participant, args.session_log)
            output = args.output or args.case / "artifacts" / f"{args.participant}.report.json"
            audit.write_reports(result, output)
            if all(row["execution_status"] in FINAL_STATUSES for row in result["runs"]):
                snapshot = args.case / "records" / f"{args.participant}.run-records.snapshot.json"
                if not snapshot.exists():
                    with snapshot.open("xb") as stream:
                        stream.write(record_path(args.case).read_bytes())
            result = {"report": str(output.resolve()), "preliminary": result["preliminary"],
                      **audit.summary(result)}
        else:
            identity = (args.case, args.participant, args.task, args.round)
            if args.command == "begin":
                result = begin(*identity)
            elif args.command == "event":
                result = event(*identity, args.kind, args.note)
            else:
                result = finish(*identity, args.status, args.reason, args.evidence)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (score.ValidationError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
