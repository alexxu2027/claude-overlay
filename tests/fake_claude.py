"""A stand-in for `claude` used by the tests.

It speaks the same stream-json protocol the overlay uses: reads user messages
and interrupt requests as JSON lines on stdin, and writes init, text deltas and
a result for each prompt. A prompt containing "slow" streams for a long time so
Stop can be tested.
"""

import json
import queue
import sys
import threading
import time
import uuid

if "--input-format" not in sys.argv:
    print("fake claude: expected --input-format stream-json", file=sys.stderr)
    sys.exit(2)

SESSION = uuid.uuid4().hex
if "--resume" in sys.argv:
    SESSION = sys.argv[sys.argv.index("--resume") + 1]

out_lock = threading.Lock()


def emit(obj):
    with out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


inbox = queue.Queue()
interrupt = threading.Event()


def reader():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        if msg.get("type") == "control_request":
            emit({"type": "control_response", "response": {
                "subtype": "success", "request_id": msg.get("request_id")}})
            interrupt.set()
        else:
            inbox.put(msg)
    inbox.put(None)


threading.Thread(target=reader, daemon=True).start()
turns = 0
while True:
    msg = inbox.get()
    if msg is None:
        break
    turns += 1
    interrupt.clear()
    prompt = msg["message"]["content"]
    emit({"type": "system", "subtype": "init", "session_id": SESSION})
    emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"description": "Fake tool call"}}]}})
    pieces = [f"Echo: {prompt} ", f"(turn {turns})"]
    if "slow" in prompt:
        pieces = [f"{i} " for i in range(600)]
    stopped = False
    for piece in pieces:
        if interrupt.is_set():
            stopped = True
            break
        emit({"type": "stream_event", "parent_tool_use_id": None, "event": {
            "type": "content_block_delta",
            "delta": {"type": "text_delta", "text": piece}}})
        time.sleep(0.05 if "slow" in prompt else 0)
    if stopped:
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True})
    else:
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": "".join(pieces)})
