"""End-to-end: run `python main.py "<task>"` against a local fake OpenAI-compatible server.

Exercises the real OpenAI SDK, SSE parsing, streamed tool-call chunks, tool execution,
the CLI renderer and auto-save in a subprocess, with no external network.
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sse(obj):
    return f"data: {json.dumps(obj)}\n\n".encode()


def delta_chunk(delta, finish=None):
    return {
        "id": "x", "object": "chat.completion.chunk", "created": 0, "model": "fake",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


USAGE = {
    "id": "x", "object": "chat.completion.chunk", "created": 0, "model": "fake", "choices": [],
    "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
}


class FakeLLM(BaseHTTPRequestHandler):
    requests: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLLM.requests.append(body)
        if not any(m["role"] == "tool" for m in body["messages"]):
            # one tool call whose JSON arguments arrive in three pieces
            parts = ['{"pa', 'th": "', '."}']
            events = [delta_chunk({"role": "assistant", "tool_calls": [
                {"index": 0, "id": "call_1", "type": "function",
                 "function": {"name": "list_dir", "arguments": parts[0]}}]})]
            events += [delta_chunk({"tool_calls": [{"index": 0, "function": {"arguments": p}}]}) for p in parts[1:]]
            events.append(delta_chunk({}, finish="tool_calls"))
        else:
            tool_output = next(m["content"] for m in body["messages"] if m["role"] == "tool")
            events = [delta_chunk({"role": "assistant", "content": "E2E-DONE "}),
                      delta_chunk({"content": f"saw_marker={'marker.txt' in tool_output}"}, finish="stop")]
        events.append(USAGE)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for e in events:
            self.wfile.write(sse(e))
        self.wfile.write(b"data: [DONE]\n\n")


def test_cli_single_run_with_streamed_tool_call(tmp_path):
    work = tmp_path / "proj"
    work.mkdir()
    (work / "marker.txt").write_text("x")
    FakeLLM.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = dict(os.environ)
        env.update({
            "API_KEY": "test",
            "BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "HOME": str(tmp_path / "home"),
            "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
            "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        })
        # keep tiktoken offline inside the subprocess too
        bootstrap = (
            "import sys, runpy, tiktoken;"
            "E=type('E',(),{'encode':lambda s,t:t.split()});"
            "tiktoken.encoding_for_model=lambda m:E();tiktoken.get_encoding=lambda n:E();"
            f"sys.argv=['main.py','--cwd',{str(work)!r},'list the files'];"
            f"sys.path.insert(0,{str(ROOT)!r});"
            f"runpy.run_path({str(ROOT / 'main.py')!r}, run_name='__main__')"
        )
        proc = subprocess.run([sys.executable, "-c", bootstrap], env=env, capture_output=True,
                              text=True, timeout=60, cwd=work)
    finally:
        server.shutdown()

    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "E2E-DONE saw_marker=True" in out, out
    assert len(FakeLLM.requests) == 2
    first = FakeLLM.requests[0]
    assert first["stream_options"] == {"include_usage": True}
    assert any(t["function"]["name"] == "list_dir" for t in first["tools"])
    assistant = next(m for m in FakeLLM.requests[1]["messages"] if m.get("tool_calls"))
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"path": "."}
    # auto-save wrote the session under the (temporary) user data folder
    saved = list((tmp_path).rglob("sessions/*.json"))
    assert len(saved) == 1, out
