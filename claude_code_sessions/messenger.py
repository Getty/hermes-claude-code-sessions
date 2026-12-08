"""The messenger (Bote): one `claude -p` stream-json run per message (docs/architecture.md 6.3).

`start_delivery` starts the messenger on the target's host through the ssh layer
(`remote.spawn`), writes one instruction to its stdin -- SendMessage to the target with exactly
the message, then notify_when_idle on the target -- and reads its stream-json output in a thread
that feeds a `StreamWatch`. A second thread drains stderr, so a chatty messenger or ssh never
blocks on a full pipe. The handle closes itself on the target's reply, on an idle notice, when
the messenger's first turn ends (`result`) without a confirmed send (then `sent` is False), when
the messenger's output ends, or after `timeout_s`. A failed SendMessage alone does not close it:
the messenger may retry in the same turn. Closing means closing stdin (`claude -p` ends on EOF),
a short wait, and `terminate`/`kill` only if it is still running.

"sent" is never assumed: it needs the SendMessage `tool_use` with this recipient and this exact
text and its `tool_result` reporting `"success":true` (6.3 step 6).

Known limits:
- Claude Code 2.1.339 does not emit the `[Cross-session idle notice]` in the stream-json output;
  the messenger's model receives it, the stream does not show it. The idle rule in `StreamWatch`
  stays (it costs nothing and applies if a later stream carries the notice), but in practice the
  handle closes on the reply or after `timeout_s`.
- Behind ssh, killing the local process does not reach the remote messenger; closing stdin does,
  because the EOF travels through ssh and `claude -p` ends on it.
- The reply is matched on `origin.name == target`. Claude Code reports the target's plain name
  there, so a target given with a ` [ref]` suffix would never match.
"""
from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass

from . import remote as _remote
from .remote import Remote

# Measured against 2.1.339: no user settings, hooks or plugins, still logged in and with
# SendMessage. `--bare` reads no OAuth login and has no SendMessage.
ISOLATION = ["--setting-sources", ""]

IDLE_NOTICE = "[Cross-session idle notice]"

# How long close() waits for the messenger to end after stdin is closed, and after terminate.
CLOSE_WAIT_S = 5.0
KILL_WAIT_S = 2.0
# How much of the messenger's stderr is kept for an error message.
STDERR_KEEP = 4000


def messenger_argv(command: str) -> list[str]:
    return [command, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--replay-user-messages", "--model", "haiku",
            "--permission-mode", "dontAsk", "--allowedTools", "SendMessage,ListAgents",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', *ISOLATION]


def instruction(target: str, message: str) -> str:
    to = json.dumps(target, ensure_ascii=False)
    return ("Call SendMessage exactly once with to=%s and message=%s (both are JSON strings; pass "
            "their text unchanged). Then call SendMessage with to=%s and notify_when_idle=true and "
            "no message. Do nothing else and answer only briefly."
            % (to, json.dumps(message, ensure_ascii=False), to))


@dataclass
class Reply:
    name: str
    body: str
    msg_id: str


@dataclass
class Delivery:
    sent: bool
    reply: Reply | None
    idle: bool
    error: str | None


def _text(content) -> str:
    """The text of a message or tool_result content: a string or a list of text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b["text"] for b in content
                       if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _succeeded(block: dict) -> bool:
    if block.get("is_error"):
        return False
    try:
        result = json.loads(_text(block.get("content")))
    except ValueError:
        return False
    return isinstance(result, dict) and result.get("success") is True


class StreamWatch:
    """Reads a messenger's stream-json events: was the message sent, did the target answer.

    `sent` is None until the matching SendMessage has a result, then True or False (a later
    successful retry in the same turn still makes it True). `turn_ended_unsent` is set when the
    messenger's turn ends (`result`) without a confirmed send: nothing more will be sent then.
    Events of an unexpected shape are skipped.
    """

    def __init__(self, target: str, message: str):
        self.target = target
        self.message = message
        self.sent: bool | None = None
        self.reply: Reply | None = None
        self.idle = False
        self.turn_ended_unsent = False
        self._send_ids: set[str] = set()

    def feed(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "result":
            if self.sent is not True:
                self.turn_ended_unsent = True
            return
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "assistant" and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                args = block.get("input")
                if (block.get("name") == "SendMessage" and isinstance(args, dict)
                        and isinstance(block.get("id"), str)
                        and args.get("to") == self.target and args.get("message") == self.message):
                    self._send_ids.add(block["id"])
        elif kind == "user":
            if isinstance(content, list):
                for block in content:
                    if (isinstance(block, dict) and block.get("type") == "tool_result"
                            and isinstance(block.get("tool_use_id"), str)
                            and block["tool_use_id"] in self._send_ids and self.sent is not True):
                        self.sent = _succeeded(block)
            origin = event.get("origin")
            if (self.reply is None and isinstance(origin, dict) and origin.get("kind") == "peer"
                    and origin.get("name") == self.target):
                self.reply = Reply(name=origin["name"], body=str(origin.get("body", "")),
                                   msg_id=str(origin.get("msg_id", "")))
            text = _text(content)
            if text.startswith(IDLE_NOTICE) and ('"%s"' % self.target) in text:
                self.idle = True


class DeliveryHandle:
    """A running messenger. `wait` returns the Delivery once the handle has closed, else None."""

    def __init__(self, proc: subprocess.Popen, watch: StreamWatch, timeout_s: float):
        self._proc = proc
        self._watch = watch
        self._feed_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._finish = threading.Event()  # reply, idle, turn ended unsent, end of output: close now
        self._closed = threading.Event()
        self._delivery: Delivery | None = None
        self._stderr: list[str] = []
        self._readers = [threading.Thread(target=self._read_stdout, daemon=True),
                         threading.Thread(target=self._read_stderr, daemon=True)]
        for t in self._readers:
            t.start()
        threading.Thread(target=self._supervise, args=(timeout_s,), daemon=True).start()

    def _read_stdout(self):
        try:
            for line in self._proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                with self._feed_lock:
                    try:
                        self._watch.feed(event)
                    except Exception:  # one odd event must not end the reading
                        continue
                    watch = self._watch
                    if watch.reply is not None or watch.idle or watch.turn_ended_unsent:
                        self._finish.set()
        except Exception:  # pipe closed under us by close(), or worse: the handle still closes
            pass
        finally:
            self._finish.set()

    def _read_stderr(self):
        try:
            for line in self._proc.stderr:
                self._stderr.append(line)
                while sum(map(len, self._stderr)) > STDERR_KEEP and len(self._stderr) > 1:
                    self._stderr.pop(0)
        except (OSError, ValueError):
            pass

    def _supervise(self, timeout_s: float):
        self._finish.wait(timeout_s)
        self.close()

    def wait(self, seconds: float) -> Delivery | None:
        self._closed.wait(seconds)
        return self._delivery

    def close(self) -> Delivery:
        with self._close_lock:
            if self._delivery is not None:
                return self._delivery
            self._finish.set()
            try:
                self._proc.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                self._proc.wait(CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                self._proc.terminate()
                try:
                    self._proc.wait(KILL_WAIT_S)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait()
            for t in self._readers:
                t.join(1.0)
            with self._feed_lock:
                self._delivery = self._result()
            self._closed.set()
            return self._delivery

    def _result(self) -> Delivery:
        watch = self._watch
        error = None
        if watch.sent is False:
            error = "SendMessage to %s failed" % watch.target
        elif watch.turn_ended_unsent:
            error = "the messenger ended its turn without sending to %s" % watch.target
        elif watch.sent is None:
            error = "the messenger did not confirm sending to %s" % watch.target
            rc = self._proc.returncode
            if rc:
                error += " (exit %d)" % rc
            err = "".join(self._stderr).strip()
            if err:
                error += ": " + err[-500:]
        return Delivery(sent=watch.sent is True, reply=watch.reply, idle=watch.idle, error=error)


def start_delivery(remote: Remote, target: str, message: str, *, command: str,
                   timeout_s: float) -> DeliveryHandle:
    proc = _remote.spawn(remote, messenger_argv(command))
    handle = DeliveryHandle(proc, StreamWatch(target, message), timeout_s)  # readers run from here on
    line = json.dumps({"type": "user", "message": {"role": "user", "content": instruction(target, message)}},
                      ensure_ascii=False)
    try:
        proc.stdin.write(line + "\n")
        proc.stdin.flush()
    except (OSError, ValueError):  # it already ended or was closed; the handle reports it
        pass
    return handle
