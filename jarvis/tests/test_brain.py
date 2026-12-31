import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import brain as brain_module
from jarvis.actions import Action
from jarvis.brain import Brain
from jarvis.engine import ActionError, Stopped


def call(name, **args):
    return {"tool_calls": [{"function": {"name": name, "arguments": args}}], "content": ""}


@pytest.fixture
def model(monkeypatch):
    """A stand-in for Ollama that plays back replies."""

    class Server(ThreadingHTTPServer):
        replies, requests, hang, old_gpu = [], [], False, False

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append(request)
            if self.server.hang:
                time.sleep(3)
            if self.server.old_gpu and "num_gpu" not in request["options"]:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error":"llama-server process has terminated: CUDA error"}')
                return
            self.send_response(200)
            self.end_headers()
            line = {"message": self.server.replies.pop(0), "done": True}
            self.wfile.write(json.dumps(line).encode() + b"\n")

        def log_message(self, *_):
            pass

    server = Server(("127.0.0.1", 0), Handler)
    server.replies, server.requests = [], []
    monkeypatch.setattr(brain_module, "PORT", server.server_port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def test_runs_tools_until_done(model):
    model.replies = [call("find_files", query="invoice"), {"content": "Found it."}]
    did = []
    reply = Brain("m").run("find it", lambda a: did.append(a) or "C:/invoice.pdf", threading.Event())
    assert reply == "Found it."
    assert did == [Action("find_files", {"query": "invoice"})]
    assert model.requests[1]["messages"][-1] == {
        "role": "tool", "tool_name": "find_files", "content": "C:/invoice.pdf",
    }


def test_invented_actions_are_refused_and_explained(model):
    model.replies = [call("hack_nasa"), call("set_volume", level="loud"), {"content": "I can't do that."}]
    did = []
    Brain("m").run("x", did.append, threading.Event())
    assert did == []
    results = [m["content"] for m in model.requests[2]["messages"] if m["role"] == "tool"]
    assert "no action called" in results[0] and "must be a number" in results[1]


def test_a_loop_is_cut_short(model):
    model.replies = [call("scroll", direction="down") for _ in range(9)]
    did = []
    reply = Brain("m").run("x", lambda a: did.append(a) or "ok", threading.Event())
    assert "stuck" in reply and len(did) == 2


def test_remembers_the_last_exchange(model):
    model.replies = [{"content": "Hello."}, {"content": "Yes."}]
    b = Brain("m")
    b.run("hi", None, threading.Event())
    b.run("again", None, threading.Event())
    assert [m["content"] for m in model.requests[1]["messages"][1:]] == ["hi", "Hello.", "again"]


def test_stop_interrupts_a_slow_model(model):
    model.hang = True
    b, stopped = Brain("m"), threading.Event()
    threading.Timer(0.2, lambda: (stopped.set(), b.cancel())).start()
    start = time.monotonic()
    with pytest.raises(Stopped):
        b.run("x", None, stopped)
    assert time.monotonic() - start < 1


def test_moves_to_the_processor_when_the_graphics_card_crashes(model):
    model.old_gpu = True
    model.replies = [{"content": "Hello."}, {"content": "Hi."}]
    noticed = []
    b = Brain("m", on_cpu_only=lambda: noticed.append(1))
    assert b.run("hi", None, threading.Event()) == "Hello."
    assert b.run("hi", None, threading.Event()) == "Hi."
    assert noticed == [1]
    assert [r["options"].get("num_gpu") for r in model.requests] == [None, 0, 0]


def test_says_so_when_ollama_is_not_running(monkeypatch):
    monkeypatch.setattr(brain_module, "PORT", 1)
    with pytest.raises(ActionError, match="Ollama is not running"):
        Brain("m").run("x", None, threading.Event())
