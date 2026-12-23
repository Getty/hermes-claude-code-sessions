"""Transcript lines as Claude Code writes them (card k137), in either key order, with invented content."""
import json
from datetime import datetime, timedelta, timezone


def stamp(age_s):
    return (datetime.now(timezone.utc) - timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%S.") + "000Z"


def dump(d, order="new"):
    return json.dumps(d, sort_keys=order == "sorted", separators=(",", ":"), ensure_ascii=False)


def user(text, age, **more):
    return {"parentUuid": None, "isSidechain": False, "type": "user",
            "message": {"role": "user", "content": text}, "uuid": "u", "timestamp": stamp(age), **more}


def result(id, age, text="ok", error=None, **more):
    block = {"tool_use_id": id, "type": "tool_result", "content": text}
    if error is not None:
        block["is_error"] = error
    return {"parentUuid": None, "type": "user", "message": {"role": "user", "content": [block]}, "uuid": "u",
            "timestamp": stamp(age), **more}


def said(text, age, stop="end_turn", **more):
    return {"parentUuid": None, "type": "assistant", "timestamp": stamp(age),
            "message": {"model": "m", "id": "msg", "type": "message", "role": "assistant",
                        "content": [{"type": "text", "text": text}], "stop_reason": stop}, **more}


def call(id, name, input, age):
    return {"parentUuid": None, "type": "assistant", "timestamp": stamp(age),
            "message": {"model": "m", "id": "msg", "type": "message", "role": "assistant",
                        "content": [{"type": "tool_use", "id": id, "name": name, "input": input}],
                        "stop_reason": "tool_use"}}
