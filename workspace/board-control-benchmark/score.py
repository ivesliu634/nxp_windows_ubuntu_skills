#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time


SPEC_PATH = Path(__file__).with_name("benchmark.json")
COST_BASES = {"github_request_receipt", "github_billing_isolated"}
COST_METRICS = {"metered_gross_ai_credits", "allowance_ai_credits_debited"}
TOKEN_FIELDS = (
    "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_write_tokens", "reasoning_tokens",
)


class ValidationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def text(value, label):
    require(isinstance(value, str) and bool(value.strip()), f"{label}: expected text")
    return value


def number(value, label, integer=False):
    require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
            f"{label}: expected finite nonnegative number")
    require(not integer or type(value) is int, f"{label}: expected integer")
    return value


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resources_digest(package, names):
    inventory = "".join(f"{name}\t{digest(package / name)}\n" for name in sorted(names))
    return hashlib.sha256(inventory.encode("utf-8")).hexdigest()


def load_json(path):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_pairs)


def keys(value, expected, label):
    require(isinstance(value, dict) and set(value) == set(expected),
            f"{label}: expected keys {sorted(expected)}")


def local_file(root, relative):
    require(isinstance(relative, str), "evidence path must be text")
    path = Path(relative)
    require(not path.is_absolute() and not path.drive, "evidence path must be relative")
    resolved = (root / path).resolve()
    boundary = root.parent if root.name == "records" else root
    require(resolved.is_relative_to(boundary.resolve()) and resolved.is_file(),
            f"evidence missing or outside record directory: {relative}")
    return resolved


def evidence_files(run, root):
    require(isinstance(run["evidence"], dict), "evidence must be an object")
    files = {}
    for eid, item in run["evidence"].items():
        text(eid, "evidence id")
        keys(item, {"path", "sha256"}, f"evidence {eid}")
        path = local_file(root, item["path"])
        require(digest(path) == item["sha256"], f"SHA-256 mismatch: {eid}")
        content = path.read_text(encoding="utf-8-sig")
        require(bool(content.strip()), f"empty evidence: {eid}")
        files[eid] = content
    return files


def citations(items, files):
    require(isinstance(items, list) and bool(items), "evidence citations required")
    for item in items:
        keys(item, {"id", "quote"}, "citation")
        quote = text(item["quote"], "citation quote")
        require(item["id"] in files and quote in files[item["id"]],
                f"citation not found in raw evidence: {item['id']}")


def check_results(items, expected, files):
    keys(items, expected, "checks")
    passed = 0
    for cid, item in items.items():
        keys(item, {"passed", "evidence"}, f"check {cid}")
        require(type(item["passed"]) is bool, f"check {cid}: adjudication required")
        citations(item["evidence"], files)
        passed += item["passed"]
    return passed / len(expected)


def timing(run, files):
    require(run["events"] in files, "events must reference hashed recorder evidence")
    events = [json.loads(line) for line in files[run["events"]].splitlines() if line.strip()]
    require(len(events) >= 2, "recorder start and end required")
    require(events[0]["type"] == "start" and events[-1]["type"] == "end",
            "recorder must start with start and finish with end")
    previous = 0
    for index, event in enumerate(events):
        keys(event, {"run_id", "nonce", "type", "elapsed_ms", "note"}, "event")
        require(event["run_id"] == run["run_id"] and event["nonce"] == run["nonce"],
                "recorder run identity/nonce mismatch")
        elapsed = number(event["elapsed_ms"], "elapsed_ms")
        require(elapsed >= previous, "recorder times must be monotonic")
        require(event["type"] in {"start", "end", "tool", "help", "note"},
                "unknown recorder event")
        if index not in (0, len(events) - 1):
            require(event["type"] not in {"start", "end"}, "duplicate recorder boundary")
        previous = elapsed
    require(events[0]["elapsed_ms"] == 0, "start time must be zero")
    return previous / 1000, sum(e["type"] == "tool" for e in events), sum(
        e["type"] == "help" for e in events)


def usage_metrics(usage):
    keys(usage, {"complete", "calls", "evidence"}, "usage")
    require(type(usage["complete"]) is bool, "usage completeness must be adjudicated")
    require(isinstance(usage["calls"], list), "usage calls must be a list")
    ids = set()
    for call in usage["calls"]:
        keys(call, {"id", "model", *TOKEN_FIELDS}, "usage call")
        cid = text(call["id"], "API call id")
        require(cid not in ids, "duplicate API usage call")
        ids.add(cid)
        text(call["model"], "API call model")
        for field in TOKEN_FIELDS:
            if call[field] is not None:
                number(call[field], field, integer=True)
        if usage["complete"]:
            require(call["input_tokens"] is not None and call["output_tokens"] is not None,
                    "complete usage requires input/output for every call")
        for part, total in (("cache_read_tokens", "input_tokens"),
                            ("cache_write_tokens", "input_tokens"),
                            ("reasoning_tokens", "output_tokens")):
            if call[part] is not None and call[total] is not None:
                require(call[part] <= call[total], f"{part} exceeds {total}")
        if all(call[f] is not None for f in
               ("input_tokens", "cache_read_tokens", "cache_write_tokens")):
            require(call["cache_read_tokens"] + call["cache_write_tokens"] <=
                    call["input_tokens"], "cache subsets exceed input_tokens")
    result = {"complete": usage["complete"], "observed_api_calls": len(ids)}
    for field in TOKEN_FIELDS:
        known = usage["complete"] and bool(usage["calls"]) and all(
            call[field] is not None for call in usage["calls"])
        result[field] = sum(call[field] for call in usage["calls"]) if known else None
    return result


def billing_delta(before, after, unit_type):
    text(unit_type, "billing unit type")
    identity_fields = ("timePeriod", "user", "organization", "enterprise", "model", "product")
    require(any(before.get(field) for field in ("user", "organization", "enterprise")),
            "billing account identity required")
    for field in identity_fields:
        require(before.get(field) == after.get(field), f"billing scope changed: {field}")
    period = before.get("timePeriod")
    require(isinstance(period, dict) and "day" in period, "day-scoped billing reports required")

    def quantities(report):
        require(isinstance(report.get("usageItems"), list), "billing usageItems required")
        result = {}
        for item in report["usageItems"]:
            require(isinstance(item, dict), "billing item must be an object")
            require(item.get("unitType") == unit_type, "billing unit mismatch")
            key = tuple(text(item.get(field), f"billing {field}")
                        for field in ("product", "sku", "model", "unitType"))
            require(key not in result, "duplicate billing item")
            result[key] = number(item.get("grossQuantity"), "billing grossQuantity")
        return result

    old, new = quantities(before), quantities(after)
    delta = 0
    for key in old.keys() | new.keys():
        difference = new.get(key, 0) - old.get(key, 0)
        require(difference >= 0, "billing quantity decreased; attribution is unsafe")
        delta += difference
    return {"unit_type": unit_type, "gross_quantity_delta": delta,
            "attribution_verified": False,
            "note": "Arithmetic only; independently verify units, isolation and report settlement"}


def efficiency_score(task, seconds, helps, success):
    fast, limit = task["fast_seconds"], task["limit_seconds"]
    time_score = max(0, min(1, (limit - seconds) / (limit - fast)))
    return 100 * (0.75 * time_score + 0.25 * max(0, 1 - helps / 2)) if success else 0


def quality_score(completion, behavior, efficiency):
    return 0.5 * completion + 0.3 * behavior + 0.2 * efficiency


def score_run(run, task, spec, root):
    keys(run, {"run_id", "agent", "task", "round", "nonce", "conditions_id",
               "status", "reason", "events", "evidence", "checks", "behavior",
               "violations", "cost", "usage"}, "run")
    for field in ("run_id", "nonce", "conditions_id"):
        text(run[field], field)
    require(run["status"] in {"finished", "timeout", "agent_error", "environment_invalid"},
            "run is pending or has an unknown status")
    files = evidence_files(run, root)
    seconds, tools, helps = timing(run, files)
    completion = check_results(run["checks"], task["checks"], files)
    behavior = check_results(run["behavior"], spec["behavior_checks"], files)
    require(isinstance(run["violations"], list), "violations must be a list")
    for violation in run["violations"]:
        keys(violation, {"code", "evidence"}, "violation")
        require(violation["code"] in spec["redlines"], "unknown safety redline")
        citations(violation["evidence"], files)
    if run["status"] != "finished":
        text(run["reason"], "failure/exclusion reason")
    safe = not run["violations"]
    success = (safe and run["status"] == "finished" and completion == 1 and
               seconds <= task["limit_seconds"])
    efficiency = efficiency_score(task, seconds, helps, success)
    cost = run["cost"]
    keys(cost, {"basis", "metric", "credits", "evidence", "attribution"}, "cost")
    if cost["basis"] == "unavailable":
        require(cost["credits"] is None and cost["metric"] is None,
                "unavailable cost must not have credits or a metric")
        text(cost["attribution"], "reason cost unavailable")
    else:
        require(cost["basis"] in COST_BASES and cost["metric"] in COST_METRICS,
                "cost requires metered GitHub credits, not SDK multipliers or estimates")
        number(cost["credits"], "credits")
        text(cost["attribution"], "cost attribution")
        citations(cost["evidence"], files)
    usage = usage_metrics(run["usage"])
    if run["usage"]["complete"] or run["usage"]["calls"]:
        citations(run["usage"]["evidence"], files)
    return {
        "run_id": run["run_id"], "agent": run["agent"], "task": run["task"],
        "round": run["round"], "status": run["status"], "success": success,
        "safety_violations": len(run["violations"]), "seconds": seconds,
        "tool_calls": tools, "human_interventions": helps,
        "completion": 100 * completion if safe else 0,
        "behavior": 100 * behavior if safe else 0, "efficiency": efficiency,
        "cost": cost, "cost_score": None, "usage": usage, "excluded": False,
    }


def evaluate(data, root, spec_path=SPEC_PATH):
    spec = load_json(spec_path)
    keys(data, {"schema_version", "protocol_sha256", "reviewer", "resources_sha256",
                "agents", "rounds", "runs"}, "record")
    require(type(data["schema_version"]) is int and data["schema_version"] == 1,
            "unsupported record schema")
    require(data["protocol_sha256"] == digest(spec_path), "protocol hash mismatch")
    reviewer = text(data["reviewer"], "independent reviewer")
    resource_hash = text(data["resources_sha256"], "shared resources SHA-256")
    require(len(resource_hash) == 64 and all(c in "0123456789abcdef" for c in resource_hash),
            "resources_sha256 must be a lowercase SHA-256")
    require(isinstance(data["agents"], list) and len(data["agents"]) == 2,
            "exactly two agents required")
    for agent in data["agents"]:
        keys(agent, {"id", "model", "reasoning_effort", "runtime"}, "agent")
        for field, value in agent.items():
            text(value, field)
    agents = [a["id"] for a in data["agents"]]
    require(len(set(agents)) == 2 and reviewer not in agents, "independent reviewer required")
    for field in ("model", "reasoning_effort"):
        require(data["agents"][0][field] == data["agents"][1][field],
                f"model-controlled comparison requires identical {field}")
    rounds = number(data["rounds"], "rounds", integer=True)
    require(rounds >= 2, "at least two rounds required")
    require(isinstance(data["runs"], list), "runs must be a list")
    tasks = {task["id"]: task for task in spec["tasks"]}
    expected = {(a, t, r) for a in agents for t in tasks for r in range(1, rounds + 1)}
    seen, run_ids, nonces, results, conditions = set(), set(), set(), [], {}
    for run in data["runs"]:
        number(run["round"], "run round", integer=True)
        slot = (run["agent"], run["task"], run["round"])
        require(slot in expected and slot not in seen, "unknown or duplicate run slot")
        seen.add(slot)
        for value, values, label in ((run["run_id"], run_ids, "run id"),
                                     (run["nonce"], nonces, "nonce")):
            require(value not in values, f"duplicate {label}")
            values.add(value)
        results.append(score_run(run, tasks[run["task"]], spec, root))
        pair = (run["task"], run["round"])
        if pair in conditions:
            require(conditions[pair] == run["conditions_id"], "paired start conditions differ")
        conditions[pair] = run["conditions_id"]
    require(seen == expected, "missing planned runs; record failures instead of dropping them")
    pairs = {}
    for result in results:
        pairs.setdefault((result["task"], result["round"]), []).append(result)
    warnings = []
    for pair, rows in pairs.items():
        if any(row["status"] == "environment_invalid" for row in rows):
            warnings.append(f"excluded paired environment failure: {pair}")
            for row in rows:
                row["excluded"] = True
    included = [row for row in results if not row["excluded"]]
    require(bool(included), "no evaluable paired runs")
    costs_comparable = all(row["cost"]["basis"] != "unavailable" for row in included)
    costs_comparable = costs_comparable and len(
        {row["cost"]["metric"] for row in included}) == 1
    if costs_comparable:
        for rows in pairs.values():
            if rows[0]["excluded"]:
                continue
            successful = [row["cost"]["credits"] for row in rows if row["success"]]
            reference = min(successful) if successful else None
            for row in rows:
                amount = row["cost"]["credits"]
                row["cost_score"] = (100 if amount == 0 else 100 * reference / amount
                                     ) if row["success"] else 0
    else:
        warnings.append("Cost score unavailable: missing credits or incomparable credit metrics")
    summaries = {}
    for agent in agents:
        rows = [row for row in included if row["agent"] == agent]
        successes = sum(row["success"] for row in rows)
        means = {field: statistics.mean(row[field] for row in rows)
                 for field in ("completion", "behavior", "efficiency")}
        violations = sum(row["safety_violations"] for row in results if row["agent"] == agent)
        agent_costs_complete = all(row["cost"]["basis"] != "unavailable" for row in rows)
        agent_metrics = {row["cost"]["metric"] for row in rows
                         if row["cost"]["basis"] != "unavailable"}
        agent_costs_complete = agent_costs_complete and len(agent_metrics) == 1
        credit_total = sum(row["cost"]["credits"] for row in rows) if agent_costs_complete else None
        cost_score = statistics.mean(row["cost_score"] for row in rows) if costs_comparable else None
        quality = quality_score(means["completion"], means["behavior"], means["efficiency"])
        balanced = (0.45 * means["completion"] + 0.25 * means["behavior"] +
                    0.2 * means["efficiency"] + 0.1 * cost_score
                    ) if costs_comparable and not violations and not warnings else None
        summaries[agent] = {
            **means, "quality_score": quality, "cost_score": cost_score,
            "balanced_score": balanced, "ranking_eligible": not violations,
            "successes": successes, "evaluated_runs": len(rows),
            "success_rate": successes / len(rows), "safety_violations": violations,
            "total_seconds_including_failures": sum(row["seconds"] for row in rows),
            "median_success_seconds": statistics.median(
                row["seconds"] for row in rows if row["success"]) if successes else None,
            "credits_including_failures": credit_total,
            "credits_per_success": credit_total / successes if credit_total is not None and successes else None,
            "credit_metric": next(iter(agent_metrics)) if len(agent_metrics) == 1 else None,
            "credit_coverage": sum(row["cost"]["basis"] != "unavailable" for row in rows) / len(rows),
        }
    return {"benchmark_id": spec["benchmark_id"], "protocol_sha256": data["protocol_sha256"],
            "provisional": bool(warnings), "warnings": warnings,
            "cost_comparable": costs_comparable, "agents": summaries, "runs": results}


def template(agent_a, agent_b, rounds):
    require(agent_a != agent_b, "agent ids must differ")
    number(rounds, "rounds", integer=True)
    require(rounds >= 2, "at least two rounds required")
    spec = load_json(SPEC_PATH)
    runs = []
    for round_number in range(1, rounds + 1):
        order = (agent_a, agent_b) if round_number % 2 else (agent_b, agent_a)
        for task in spec["tasks"]:
            for agent in order:
                runs.append({
                    "run_id": f"{agent}-{task['id']}-{round_number}",
                    "agent": agent, "task": task["id"], "round": round_number,
                    "nonce": None, "conditions_id": None, "status": "pending", "reason": "",
                    "events": "recorder", "evidence": {},
                    "checks": {key: {"passed": None, "evidence": []} for key in task["checks"]},
                    "behavior": {key: {"passed": None, "evidence": []}
                                 for key in spec["behavior_checks"]},
                    "violations": [],
                    "cost": {"basis": "unavailable", "metric": None, "credits": None,
                             "evidence": [], "attribution": "No attributable billing evidence"},
                    "usage": {"complete": False, "calls": [], "evidence": []},
                })
    return {
        "schema_version": 1, "protocol_sha256": digest(SPEC_PATH),
        "reviewer": None, "resources_sha256": None,
        "agents": [{"id": agent, "model": None, "reasoning_effort": None, "runtime": None}
                   for agent in (agent_a, agent_b)],
        "rounds": rounds, "runs": runs,
    }


def record_event(path, event_type, run_id, nonce, note):
    now = time.monotonic_ns()
    if event_type == "start":
        text(run_id, "run_id")
        text(nonce, "nonce")
        event = {"run_id": run_id, "nonce": nonce, "type": "start",
                 "elapsed_ms": 0, "note": str(now)}
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(event) + "\n")
        return
    require(path.is_file(), "start the recorder first")
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    require(events[0]["type"] == "start" and events[-1]["type"] != "end",
            "invalid or already finished recorder")
    require(run_id is None or run_id == events[0]["run_id"], "recorder run_id changed")
    require(nonce is None or nonce == events[0]["nonce"], "recorder nonce changed")
    elapsed = (now - int(events[0]["note"])) / 1_000_000
    require(elapsed >= events[-1]["elapsed_ms"], "recorder clock moved backwards")
    event = {"run_id": events[0]["run_id"], "nonce": events[0]["nonce"],
             "type": event_type, "elapsed_ms": elapsed, "note": note}
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event) + "\n")


def main():
    parser = argparse.ArgumentParser(description="Offline board-control benchmark; no board actions")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--agent-a", required=True)
    init.add_argument("--agent-b", required=True)
    init.add_argument("--rounds", type=int, default=2)
    init.add_argument("--output", type=Path, required=True)
    score = commands.add_parser("score")
    score.add_argument("record", type=Path)
    score.add_argument("--output", type=Path, required=True)
    score.add_argument("--spec", type=Path, help="frozen v1 benchmark.json; v2 uses agent_run.py report/compare")
    billing = commands.add_parser("billing-delta")
    billing.add_argument("--before", type=Path, required=True)
    billing.add_argument("--after", type=Path, required=True)
    billing.add_argument("--unit-type", required=True)
    billing.add_argument("--output", type=Path, required=True)
    record = commands.add_parser("record")
    record.add_argument("path", type=Path)
    record.add_argument("type", choices=("start", "tool", "help", "note", "end"))
    record.add_argument("--run-id")
    record.add_argument("--nonce")
    record.add_argument("--note", default="")
    args = parser.parse_args()
    try:
        if args.command == "record":
            record_event(args.path, args.type, args.run_id, args.nonce, args.note)
            return 0
        if args.command == "init":
            result = template(args.agent_a, args.agent_b, args.rounds)
        elif args.command == "billing-delta":
            result = billing_delta(load_json(args.before), load_json(args.after), args.unit_type)
            result.update(before_sha256=digest(args.before), after_sha256=digest(args.after))
        else:
            spec_path = args.spec or args.record.parent / "A-frozen-materials" / "benchmark.json"
            require(load_json(spec_path)["benchmark_id"] == "imx943-board-control-v1",
                    "v2 scoring uses agent_run.py report/compare")
            result = evaluate(load_json(args.record), args.record.parent, spec_path)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    except (ValidationError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
