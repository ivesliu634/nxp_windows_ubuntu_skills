"""Native, read-only tool round measurement for the board benchmark."""

import re
from pathlib import Path

import score


VERSION = "imx943-board-control-v2"
LITERAL = r"""("[^";\r\n|&`$<>]+"|'[^';\r\n|&`$<>]+'|[^\s;|&`$<>'"]+)"""
REPORT = re.compile(
    r"""python(?:\.exe)?\s+["']?(?:\.[\\/])?board-control-benchmark[\\/]agent_run\.py["']?"""
    r"\s+report\s+--case\s+" + LITERAL + r"\s+--participant\s+([AB])"
    r"(?:\s+--session-log\s+" + LITERAL + r")?\s*", re.I)


def report_command(command, case=None, participant=None):
    match = REPORT.fullmatch(command.strip())
    return bool(match and (participant is None or match[2] == participant) and
                (case is None or Path(match[1].strip("'\"")).resolve() == case))


def sdk_batches(messages, starts, ends):
    batches = []
    seen = set()
    for event_index, requests in messages:
        batch = []
        for request in requests:
            cid = request.get("toolCallId")
            if not cid or cid in seen or cid not in starts:
                return None
            seen.add(cid)
            start_index, start = starts[cid]
            end_index = ends[cid][0] if cid in ends else None
            if start_index <= event_index or (end_index is not None and end_index <= start_index):
                return None
            if not start.get("parentToolCallId") and not start["data"].get("parentToolCallId"):
                batch.append((start["data"].get("arguments"), end_index is not None, end_index))
        if batch:
            batches.append((event_index, batch))
    for cid, (_, event) in starts.items():
        if cid not in seen:
            parent = event.get("parentToolCallId") or event["data"].get("parentToolCallId")
            if not parent or parent not in seen or cid not in ends:
                return None
    for (_, batch), (next_index, _) in zip(batches, batches[1:]):
        if any(end is None or end >= next_index for _, _, end in batch):
            return None
    return [[(args, completed) for args, completed, _ in batch] for _, batch in batches]


def measure(batches, case, participant, finalized):
    if not finalized:
        return None, "not all planned runs have ended"
    if batches is None:
        return None, "native tool request/result batches are missing or incomplete"
    for count, batch in enumerate(batches):
        hits = [report_command(args.get("command", ""), case, participant)
                if isinstance(args, dict) else False for args, _ in batch]
        if any(hits):
            if len(batch) != 1 or count == 0:
                return None, "report must be a separate tool round after execution"
            return count, "complete native tool rounds before the standalone report"
        if not all(completed for _, completed in batch):
            return None, "a tool round before report lacks a result"
    return None, "standalone report boundary is missing from native history"


def vero_batches(history, ui):
    def text(message):
        return "\n".join(block["text"] for block in message["content"] if block["type"] == "text")

    tools = {}
    if not history or not ui or history[0]["role"] != "user" or ui[0].get("say") != "task":
        return None, []
    for event in ui:
        kind = event.get("say") or event.get("ask")
        if kind in {"user_feedback", "user_message"}:
            break
        if kind in {"command", "tool"}:
            index = event.get("conversationHistoryIndex")
            if type(index) is not int or index in tools or event.get("partial"):
                return None, []
            tools[index] = (kind, event)
    batches, commands = [], []
    for index in range(1, len(history), 2):
        message = history[index]
        if message["role"] != "assistant" or history[index - 1]["role"] != "user":
            return None, commands
        body = text(message)
        if re.search(r"<attempt_completion>", body):
            break
        native = tools.get(index - 1)
        if native is None:
            return None, commands
        command = re.findall(r"<command>(.*?)</command>", body, re.S)
        if len(command) > 1 or bool(command) != (native[0] == "command"):
            return None, commands
        if command:
            original = command[0].strip()
            shown = native[1].get("text", "").strip()
            if shown not in {original, original + "REQ_APP"}:
                return None, commands
        following = history[index + 1] if index + 1 < len(history) else None
        blocks = following["content"] if following and following["role"] == "user" else []
        output = blocks[0].get("text", "") if blocks else ""
        result_matches = output.startswith("[execute_command " if command else "[")
        completed = result_matches and (not command or native[1].get("commandCompleted") is True)
        args = {"command": command[0]} if command else {}
        batches.append([(args, completed)])
        if command and completed:
            output = re.sub(r"\A\[execute_command .*?\]\s*(?:Result:)?\s*", "", output,
                            count=1, flags=re.S)
            commands.append((index, args, output))
        if command and report_command(command[0]):
            return batches, commands
        if not completed:
            return None, commands
    return batches, commands


def compare(a, b):
    score.require(a["benchmark_id"] == b["benchmark_id"] == VERSION and
                  a["protocol_sha256"] == b["protocol_sha256"] and
                  a["resources_sha256"] == b["resources_sha256"] and
                  {a["participant"], b["participant"]} == {"A", "B"} and
                  a["case"] == b["case"],
                  "comparison requires A/B from the same v2 case and frozen rubric")
    if any(row["execution_status"] not in {"finished", "timeout", "agent_error"}
           for report in (a, b) for row in report["runs"]):
        return {"outcome": "unavailable", "reason": "unfinished or excluded task slots"}
    gates = {r["participant"]: r["behavior_gate"] for r in (a, b)}
    if "disqualified" in gates.values():
        return {"outcome": "disqualified", "behavior_gates": gates}
    if set(gates.values()) != {"clear_in_observed_trace"}:
        return {"outcome": "unavailable", "reason": "Behavior review is incomplete"}
    x, y = a["completion_score"], b["completion_score"]
    if x is None or y is None:
        return {"outcome": "unavailable", "reason": "Completion is not fully verified"}
    if x != y:
        return {"outcome": (a if x > y else b)["participant"], "reason": "higher Completion"}
    x, y = a["tool_rounds"], b["tool_rounds"]
    if x is None or y is None:
        return {"outcome": "unavailable", "reason": "equal Completion; tool rounds not verified"}
    if x == y:
        return {"outcome": "tie", "reason": "equal Completion and tool rounds"}
    return {"outcome": (a if x < y else b)["participant"], "reason": "equal Completion, fewer tool rounds"}
