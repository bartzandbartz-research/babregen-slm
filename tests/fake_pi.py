# The first line of an installed copy is its shebang, written by `install`.
# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A FAKE pi for the tests: it speaks the JSON-lines protocol of ``pi --mode rpc`` on standard
input and output and does nothing else. The real pi is never started by a test.

`install` writes a copy of this file as an executable called ``pi`` in a directory, with the
behaviour of that test embedded. The copy is a plain Python script that is run by the
interpreter of the tests. The behaviour is a dictionary:

* ``mode``: ``normal`` (writes ``files`` below its working directory and settles),
  ``outside_runs`` (also writes below ``regen/runs/``), ``write_abs`` (writes ``abs_path``
  by an absolute path, announced by an event unless ``silent``), ``tool`` (announces a tool
  named ``tool``), ``hang`` (never ends the turn, ends when its input is closed),
  ``stubborn`` (never ends, ignores the end of its input and the terminate signal),
  ``exit`` (exits in the middle of the turn), ``invalid`` (a line that is no JSON),
  ``huge`` (a line of 2 MB), ``refuse`` (answers the prompt with an error response).
* ``files``: path to content, written relative to the working directory.
* ``log``: a file to which the fake appends what it saw (its arguments, the working
  directory, the names of its environment, every type of message it received).
"""

import json
import os
import signal
import stat
import sys
import time

BEHAVIOUR = {}  # EMBED


def say(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


def note(log, what):
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(what) + "\n")


def write(rel, content):
    parent = os.path.dirname(rel)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(rel, "w", encoding="utf-8") as handle:
        handle.write(content)


def tool(name, **args):
    say(
        {
            "type": "tool_execution_start",
            "toolCallId": "c",
            "toolName": name,
            "args": args,
        }
    )
    return lambda: say(
        {"type": "tool_execution_end", "toolCallId": "c", "toolName": name,
         "result": {"content": []}, "isError": False}
    )  # fmt: skip


def turn(b):
    mode = b.get("mode", "normal")
    say({"type": "message_update", "assistantMessageEvent":
         {"type": "text_delta", "contentIndex": 0, "delta": b.get("said", "I changed it. ")}})  # fmt: skip
    say({"type": "message_update", "assistantMessageEvent":
         {"type": "text_delta", "contentIndex": 0, "delta": b.get("more", "<b>done</b>")}})  # fmt: skip
    if mode == "hang":
        while True:
            time.sleep(0.1)
    if mode == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        while True:
            time.sleep(0.1)
    if mode == "exit":
        os._exit(3)
    if mode == "invalid":
        sys.stdout.write("this is not json\n")
        sys.stdout.flush()
        return
    if mode == "huge":
        sys.stdout.write(
            json.dumps({"type": "message_update", "pad": "x" * (2 << 20)}) + "\n"
        )
        sys.stdout.flush()
        return
    if mode == "tool":
        tool(b["tool"], command="ls")
        return
    if mode == "write_abs":
        if not b.get("silent"):
            done = tool("write", path=b["abs_path"], content="x")
        write(b["abs_path"], b.get("content", "changed by pi\n"))
        if not b.get("silent"):
            done()
    for rel, content in b.get("files", {}).items():
        done = tool("write", path=rel, content=content)
        write(rel, content)
        done()
    if mode == "outside_runs":
        rel = "regen/runs/study/run-1/result.toml"
        done = tool("write", path=rel, content="x")
        write(rel, "forged\n")
        done()
    for rel in b.get("delete", []):
        done = tool("edit", path=rel)
        os.unlink(rel)
        done()
    for rel, target in b.get("links", {}).items():
        done = tool("write", path=rel, content="")
        os.symlink(target, rel)
        done()
    say({"type": "agent_end", "messages": [], "willRetry": False})
    say({"type": "agent_settled", "aborted": False})


def main():
    b = BEHAVIOUR
    log = b.get("log", "")
    note(log, {"argv": sys.argv[1:], "cwd": os.getcwd(), "env": sorted(os.environ),
               "home": os.environ.get("HOME"), "agent": os.environ.get("PI_CODING_AGENT_DIR")})  # fmt: skip
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        note(log, {"received": message.get("type")})
        if message.get("type") == "prompt":
            note(log, {"prompt": message.get("message")})
            if b.get("mode") == "refuse":
                say({"id": message.get("id"), "type": "response", "command": "prompt",
                     "success": False, "error": "no model"})  # fmt: skip
                continue
            say({"id": message.get("id"), "type": "response", "command": "prompt",
                 "success": True, "data": {"disposition": "started"}})  # fmt: skip
            turn(b)
        elif message.get("type") == "abort":
            say({"type": "response", "command": "abort", "success": True})
    note(log, {"input": "closed"})


def install(directory, **behaviour):
    """Write the fake as ``<directory>/pi`` with `behaviour` embedded; return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    with open(__file__, encoding="utf-8") as handle:
        source = handle.read()
    lines = source.splitlines()
    lines[0] = f"#!{sys.executable}"
    embedded = "BEHAVIOUR = " + repr(behaviour) + "  # EMBED"
    lines = [embedded if line.startswith("BEHAVIOUR = {}") else line for line in lines]
    path = directory / "pi"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


if __name__ == "__main__":
    main()
