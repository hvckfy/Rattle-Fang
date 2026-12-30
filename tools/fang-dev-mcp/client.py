"""Finite transport client using only Python's standard library."""
import http.client
import json
import subprocess
import sys

VERSION = "2026-07-28"
LEGACY = "2025-11-25"
INFO = {"name": "fixture", "version": "1"}


def send(method, values=None, *, status=200, modern=True, extra=None, notify=False, number="r-1"):
    params = dict(values or {})
    body = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notify:
        body["id"] = number
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if modern:
        headers.update({"MCP-Protocol-Version": VERSION, "Mcp-Method": method})
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": VERSION,
                           "io.modelcontextprotocol/clientInfo": INFO,
                           "io.modelcontextprotocol/clientCapabilities": {}}
        if method in ("tools/call", "prompts/get", "resources/read"):
            headers["Mcp-Name"] = params.get("name", params.get("uri"))
    elif method != "initialize":
        headers["MCP-Protocol-Version"] = LEGACY
    headers.update(extra or {})
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", "/mcp", json.dumps(body).encode(), headers)
        res = conn.getresponse()
        data = res.read()
        assert res.status == status, (method, res.status, data[:256])
        if status in (401, 403, 202):
            if status == 202:
                assert not data
            return
        assert res.getheader("Content-Type").startswith("application/json")
        obj = json.loads(data)
        assert obj["jsonrpc"] == "2.0" and obj["id"] == number
        return obj
    finally:
        conn.close()


with subprocess.Popen([sys.argv[1]], stdout=subprocess.PIPE, text=True) as server:
    try:
        host, port = server.stdout.readline().strip().split(":")
        assert host == "127.0.0.1"
        port = int(port)
        init = send("initialize", {"clientInfo": INFO, "capabilities": {},
                                  "protocolVersion": LEGACY}, modern=False, number=0)
        assert init["result"]["protocolVersion"] == LEGACY
        send("notifications/initialized", status=202, modern=False, notify=True)
        assert len(send("tools/list", modern=False)["result"]["tools"]) == 2
        discovery = send("server/discover")["result"]
        assert VERSION in discovery["supportedVersions"]
        assert {"tools", "resources", "prompts"} == set(discovery["capabilities"])
        for group in ("tools", "resources", "prompts"):
            assert send(group + "/list")["result"][group]
        call = {"name": "fang_example", "arguments": {"input": "json"}}
        assert "json_tree" in send("tools/call", call)["result"]["content"][0]["text"]
        res = send("resources/read", {"uri": "fang://docs/index"})["result"]
        assert "GUARANTEES" in res["contents"][0]["text"]
        strange = 'a☃\r\n"\\'
        prompt = send("prompts/get", {"name": "review_contract", "arguments": {"input": strange}})
        assert prompt["result"]["messages"][0]["content"]["text"].endswith(strange)
        send("ping", extra={"Authorization": "Bearer synthetic"}, status=401)
        send("ping", extra={"Origin": "https://invalid.example"}, status=403)
        assert send("ping", extra={"Mcp-Method": "initialize"}, status=400)["error"]["code"] == -32020
        assert send("tools/call", call, extra={"Mcp-Name": "x"}, status=400)["error"]["code"] == -32020
        assert send("unknown", status=404)["error"]["code"] == -32601
        assert send("tools/call", {"name": "unknown"})["error"]["code"] == -32602
        assert send("tools/call", {"name": "fang_example"})["error"]["code"] == -32602
        call["arguments"]["input"] = "x"*4097
        assert send("tools/call", call)["error"]["code"] == -32602
        assert send("ping", number=42)["result"] == {}
        print("MCP loopback scenarios passed")
    finally:
        server.terminate()
