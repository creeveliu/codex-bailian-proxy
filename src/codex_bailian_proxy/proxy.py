"""HTTP proxy that translates Codex Responses API calls into Bailian Chat Completions."""
import json
import os
import socket
import ssl
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

CHAT_ROLES = {"system", "user", "assistant"}


def _make_ssl_context():
    """Build SSL context, preferring certifi CA bundle if available."""
    try:
        import certifi
        ca = certifi.where()
        if ca:
            return ssl.create_default_context(cafile=ca)
    except ImportError:
        pass
    return ssl.create_default_context()


class BailianProxyConfig:
    """Configuration for the Bailian proxy."""

    def __init__(self, upstream_url=None, api_key=None, model=None):
        self.upstream_url = (
            upstream_url
            or os.environ.get("BAILIAN_BASE_URL", "https://coding.dashscope.aliyuncs.com/v1")
        ).rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.model = model or os.environ.get("BAILIAN_MODEL", "qwen3.7-plus")
        self.ssl_context = _make_ssl_context()

    def validate(self):
        if not self.api_key:
            raise SystemExit(
                "Error: API key not set. Pass --api-key or set OPENAI_API_KEY env var."
            )


def _post_json(url, headers, payload, timeout=120, ssl_context=None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout, context=ssl_context) as resp:
            return resp.status, resp.read().decode("utf-8")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _input_to_messages(payload):
    messages = []
    instructions = payload.get("instructions")
    if instructions:
        messages.append({"role": "system", "content": str(instructions)})

    value = payload.get("input", "")
    if isinstance(value, str):
        messages.append({"role": "user", "content": value})
        return messages

    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type == "function_call_output":
                messages.append({
                    "role": "tool",
                    "tool_call_id": item.get("call_id") or item.get("id") or "call_unknown",
                    "content": str(item.get("output") or ""),
                })
                continue
            if item_type == "function_call":
                messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": item.get("call_id") or item.get("id") or "call_unknown",
                        "type": "function",
                        "function": {
                            "name": item.get("name") or "unknown",
                            "arguments": item.get("arguments") or "{}",
                        },
                    }],
                })
                continue
            role = item.get("role", "user")
            if role == "developer":
                role = "system"
            elif role not in CHAT_ROLES:
                role = "user"
            content = item.get("content", "")
            if isinstance(content, list):
                text_parts = []
                for part in content:
                    if isinstance(part, dict):
                        text = part.get("text") or part.get("content") or part.get("input_text") or part.get("output_text")
                        if text:
                            text_parts.append(str(text))
                    else:
                        text_parts.append(str(part))
                content = "\n".join(p for p in text_parts if p)
            elif isinstance(content, dict):
                content = content.get("text") or content.get("content") or json.dumps(content, ensure_ascii=False)
            if content:
                messages.append({"role": role, "content": str(content)})
    return messages or [{"role": "user", "content": ""}]


def _chat_tools(payload):
    tools = []
    for tool in payload.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and "function" in tool:
            tools.append(tool)
            continue
        name = tool.get("name")
        if not name:
            continue
        tools.append({
            "type": "function",
            "function": {
                "name": name,
                "description": tool.get("description") or "",
                "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
            },
        })
    return tools


def _chat_payload(payload, stream, default_model):
    out = {
        "model": payload.get("model") or default_model,
        "messages": _input_to_messages(payload),
        "stream": stream,
    }
    tools = _chat_tools(payload)
    if tools:
        out["tools"] = tools
        out["tool_choice"] = payload.get("tool_choice", "auto")
    if "temperature" in payload:
        out["temperature"] = payload["temperature"]
    if "max_output_tokens" in payload:
        out["max_tokens"] = payload["max_output_tokens"]
    if "max_tokens" in payload:
        out["max_tokens"] = payload["max_tokens"]
    return out


def _tool_call_outputs(message):
    outputs = []
    for call in message.get("tool_calls") or []:
        if call.get("type") != "function":
            continue
        fn = call.get("function") or {}
        outputs.append({
            "id": f"fc_{call.get('id') or int(time.time() * 1000)}",
            "type": "function_call",
            "status": "completed",
            "call_id": call.get("id") or f"call_{int(time.time() * 1000)}",
            "name": fn.get("name") or "unknown",
            "arguments": fn.get("arguments") or "{}",
        })
    return outputs


def _responses_object(model, text, output_items=None):
    rid = f"resp_{int(time.time() * 1000)}"
    output = output_items if output_items is not None else [
        {
            "id": f"msg_{rid}",
            "type": "message",
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }
    ]
    return {
        "id": rid,
        "object": "response",
        "created_at": int(time.time()),
        "status": "completed",
        "model": model,
        "output": output,
        "output_text": text,
    }


def _make_handler(config):
    """Create a request handler class bound to the given config."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def _send_json(self, status, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in {"/v1/models", "/models"}:
                self._send_json(200, {
                    "object": "list",
                    "data": [{"id": config.model, "object": "model"}],
                })
                return
            if path in {"/health", "/healthz"}:
                self._send_json(200, {"status": "ok"})
                return
            self._send_json(404, {"error": {"message": "not found"}})

        def do_POST(self):
            length = int(self.headers.get("content-length", "0"))
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._send_json(400, {"error": {"message": "invalid json"}})
                return

            path = urlparse(self.path).path
            if path not in {"/v1/responses", "/responses"}:
                self._send_json(404, {"error": {"message": "not found"}})
                return

            stream = bool(payload.get("stream"))
            upstream_payload = _chat_payload(payload, stream, config.model)
            headers = {
                "authorization": f"Bearer {config.api_key}",
                "content-type": "application/json",
            }

            try:
                if stream:
                    self._stream_chat(upstream_payload, headers)
                else:
                    status, body = _post_json(
                        f"{config.upstream_url}/chat/completions",
                        headers, upstream_payload, ssl_context=config.ssl_context,
                    )
                    if status >= 400:
                        self._send_json(status, {"error": {"message": body}})
                        return
                    data = json.loads(body)
                    message = data["choices"][0].get("message") or {}
                    tool_outputs = _tool_call_outputs(message)
                    if tool_outputs:
                        self._send_json(200, _responses_object(upstream_payload["model"], "", tool_outputs))
                        return
                    text = message.get("content") or ""
                    self._send_json(200, _responses_object(upstream_payload["model"], text))
            except Exception as exc:
                self._send_json(500, {"error": {"message": str(exc)}})

        def _stream_chat(self, upstream_payload, headers):
            rid = f"resp_{int(time.time() * 1000)}"
            created = int(time.time())

            upstream_is_stream = upstream_payload.get("stream")
            if upstream_payload.get("tools"):
                upstream_payload = dict(upstream_payload)
                upstream_payload["stream"] = False

            data = json.dumps(upstream_payload, ensure_ascii=False).encode("utf-8")
            req = Request(
                f"{config.upstream_url}/chat/completions",
                data=data, headers=headers, method="POST",
            )
            try:
                r = urlopen(req, timeout=120, context=config.ssl_context)
            except HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                self._send_json(exc.code, {"error": {"message": body}})
                return

            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.send_header("connection", "close")
            self.end_headers()

            def event(name, data):
                self.wfile.write(f"event: {name}\n".encode())
                self.wfile.write(("data: " + json.dumps(data, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()

            event("response.created", {
                "type": "response.created",
                "response": {
                    "id": rid, "object": "response", "created_at": created,
                    "status": "in_progress", "model": upstream_payload["model"], "output": [],
                },
            })

            if upstream_payload.get("tools"):
                body = r.read().decode("utf-8")
                data = json.loads(body)
                message = data["choices"][0].get("message") or {}
                tool_outputs = _tool_call_outputs(message)
                if tool_outputs:
                    for index, item in enumerate(tool_outputs):
                        event("response.output_item.added", {"type": "response.output_item.added", "output_index": index, "item": item})
                        event("response.output_item.done", {"type": "response.output_item.done", "output_index": index, "item": item})
                    event("response.completed", {
                        "type": "response.completed",
                        "response": _responses_object(upstream_payload["model"], "", tool_outputs),
                    })
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    self.close_connection = True
                    return
                text = message.get("content") or ""
                item_id = f"msg_{rid}"
                event("response.output_item.added", {"type": "response.output_item.added", "output_index": 0, "item": {"id": item_id, "type": "message", "status": "in_progress", "role": "assistant", "content": []}})
                event("response.content_part.added", {"type": "response.content_part.added", "item_id": item_id, "output_index": 0, "content_index": 0, "part": {"type": "output_text", "text": ""}})
                if text:
                    event("response.output_text.delta", {"type": "response.output_text.delta", "item_id": item_id, "output_index": 0, "content_index": 0, "delta": text})
                event("response.output_text.done", {"type": "response.output_text.done", "item_id": item_id, "output_index": 0, "content_index": 0, "text": text})
                event("response.completed", {"type": "response.completed", "response": _responses_object(upstream_payload["model"], text)})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                self.close_connection = True
                return

            event("response.output_item.added", {"type": "response.output_item.added", "output_index": 0, "item": {"id": f"msg_{rid}", "type": "message", "status": "in_progress", "role": "assistant", "content": []}})
            event("response.content_part.added", {"type": "response.content_part.added", "item_id": f"msg_{rid}", "output_index": 0, "content_index": 0, "part": {"type": "output_text", "text": ""}})

            text = ""
            for raw_line in r:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data: "):
                    continue
                raw = line[6:]
                if raw == "[DONE]":
                    break
                chunk = json.loads(raw)
                delta = chunk.get("choices", [{}])[0].get("delta", {}).get("content") or ""
                if delta:
                    text += delta
                    event("response.output_text.delta", {"type": "response.output_text.delta", "item_id": f"msg_{rid}", "output_index": 0, "content_index": 0, "delta": delta})

            event("response.output_text.done", {"type": "response.output_text.done", "item_id": f"msg_{rid}", "output_index": 0, "content_index": 0, "text": text})
            event("response.completed", {"type": "response.completed", "response": _responses_object(upstream_payload["model"], text)})
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True

    return Handler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    allow_reuse_port = True


def run_server(config, host="127.0.0.1", port=4000):
    """Start the proxy server."""
    config.validate()
    handler = _make_handler(config)
    server = ReusableThreadingHTTPServer((host, port), handler)
    print(f"codex-bailian-proxy v{__import__('codex_bailian_proxy').__version__}")
    print(f"  Upstream : {config.upstream_url}")
    print(f"  Model    : {config.model}")
    print(f"  Listening: http://{host}:{port}/v1")
    print(f"  Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=4000)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--upstream", default=None)
    p.add_argument("--api-key", default=None)
    p.add_argument("--model", default=None)
    args = p.parse_args()
    cfg = BailianProxyConfig(
        upstream_url=args.upstream,
        api_key=args.api_key,
        model=args.model,
    )
    run_server(cfg, host=args.host, port=args.port)
