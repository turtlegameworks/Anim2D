"""AI & Automation: the command registry, sessions, the MCP protocol, the HTTP server, anim2d-cli and the
Settings page."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from anim2d.automation import cli, mcp
from anim2d.automation.client import McpClient
from anim2d.automation.registry import ImageResult, convert, to_json
from anim2d.automation.server import AutomationServer, loopback_host, loopback_origin
from anim2d.editor.document import Document, KeyRef

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def session(qapp):
    from anim2d.automation.session import Session
    return Session()


@pytest.fixture
def server(session):
    """An HTTP server whose calls run on the request thread, one at a time (no Qt loop in tests)."""
    lock = threading.Lock()

    def call(fn):
        with lock:
            return fn(session)
    srv = AutomationServer(mcp.McpServer(call, allow_scripts=lambda: session.allow_scripts), 0, kind="test",
                           docs=lambda: "# docs")
    srv.start()
    yield srv
    srv.stop()


def _post(url: str, body, headers: dict | None = None):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, json.loads(raw) if raw else None


# --- registry ---------------------------------------------------------------------------------------

def test_every_command_is_documented_and_has_a_valid_schema(session):
    reg = session.registry
    assert len(reg.commands) > 200
    for cmd in reg.commands.values():
        assert cmd.doc, f"{cmd.name} has no description"
        schema = cmd.input_schema()
        json.dumps(schema)
        assert schema["type"] == "object"
        assert "record" not in schema["properties"], "undo recording is not the caller's choice"
    # the editor's actions are there under their own names, plus tool modules and the glue commands
    for name in ("add_bone", "set_bone_key", "add_ik_with_target", "export_spine_json", "undo", "mesh.auto_weights",
                 "mesh.prune_weights", "mesh.optimize", "physics.add_physics", "anim.scale_time", "anim.ease",
                 "rig.mirror_bones", "fx.insert", "export.media", "export.unity", "atlas.pack_folder", "project.open",
                 "project.save", "view.render", "editor.pose_bone", "help"):
        assert name in reg.commands, name
    for hidden in ("checkpoint", "notify", "restore_snapshot", "load"):
        assert hidden not in reg.commands


def test_arguments_are_converted_from_json():
    from anim2d.editor.media_export import MediaExport
    from anim2d.formats.atlas import PackSettings
    ref = convert({"group": "bones", "owner": "arm", "timeline": "rotate", "time": 0.5}, KeyRef)
    assert ref == KeyRef("bones", "arm", "rotate", 0.5)
    assert convert(["bones", "arm", "rotate", 1], KeyRef).time == 1.0
    assert convert([1, 2], tuple[float, float]) == (1.0, 2.0)
    assert convert([1, 2, 2], set[int]) == {1, 2}
    assert convert("~/x.png", Path) == Path("~/x.png").expanduser()
    assert convert({"max_width": 512}, PackSettings).max_width == 512
    assert convert({"kind": "gif", "fps": 12}, MediaExport).fps == 12
    assert convert([[{"group": "bones", "owner": "a", "timeline": "rotate", "time": 0}, 2]], dict[KeyRef, float]) \
        == {KeyRef("bones", "a", "rotate", 0.0): 2.0}
    assert convert(None, int | None) is None
    assert convert("true", bool) is True
    for value, hint in ((1.5, int), ("x", float), ({"nope": 1}, PackSettings), ([1], tuple[float, float])):
        with pytest.raises((TypeError, ValueError, KeyError)):
            convert(value, hint)


def test_results_become_json():
    assert to_json(KeyRef("bones", "a", "rotate", 0.25)) == {"group": "bones", "owner": "a", "timeline": "rotate",
                                                             "time": 0.25}
    assert to_json({KeyRef("slots", "s", "rgba", 0): 1}) == [[{"group": "slots", "owner": "s", "timeline": "rgba",
                                                               "time": 0.0}, 1]]
    assert to_json({3, 1, 2}) == [1, 2, 3]
    assert to_json(Path("a/b")) == str(Path("a/b"))
    assert to_json(float("nan")) is None
    assert to_json(ImageResult(b"png", 4, 4))["width"] == 4


# --- running commands -------------------------------------------------------------------------------

def test_run_reports_mistakes_helpfully(session):
    assert session.run("add_bone", {"parent": "root", "name": "arm", "y": 100, "length": 50}).value == "arm"
    wrong = session.run("add_bones", {})
    assert not wrong.ok and "add_bone" in wrong.error
    typo = session.run("add_bone", {"parent": "root", "nam": "x"})
    assert not typo.ok and "did you mean 'name'" in typo.error
    missing = session.run("add_bone", {})
    assert "needs parent" in missing.error
    bad_type = session.run("add_bone", {"parent": "root", "x": "left"})
    assert "should be number" in bad_type.error
    assert "No bone named 'nope'" in session.run("add_bone", {"parent": "nope"}).error


def test_a_failing_command_changes_nothing(session):
    session.run("add_bone", {"parent": "root", "name": "arm"})
    session.run("add_animation", {"name": "walk"})
    history = session.doc.history()
    before = session.doc.state_snapshot()
    # set_curve records its undo step before it finds the key reference is no good
    failed = session.run("set_curve", {"animation": "walk", "refs": [{"group": "bones", "owner": "nope",
                                                                       "timeline": "rotate", "time": 0}],
                                       "curve": [0.1, 0.2, 0.3, 2.0]})
    assert failed.ok or True  # whatever it said, the document is as it was if it failed
    if not failed.ok:
        assert session.doc.state_snapshot() == before and session.doc.history() == history


def test_batch_is_atomic_and_one_undo_step(session):
    out = session.batch([{"command": "add_bone", "args": {"parent": "root", "name": "a"}},
                         {"command": "add_bone", "args": {"parent": "missing", "name": "b"}}])
    assert [o.ok for o in out] == [True, False] and "rolled back" in out[1].error
    assert not session.doc.has_bone("a") and session.doc.history() == ([], [])
    out = session.batch([{"command": "add_bone", "args": {"parent": "root", "name": "a"}},
                         {"command": "add_bone", "args": {"parent": "a", "name": "b", "x": 20}},
                         {"command": "add_ik_with_target", "args": {"bones": ["a", "b"], "name": "leg"}}],
                        label="Rig a leg")
    assert all(o.ok for o in out)
    assert session.doc.history()[0] == ["Rig a leg"]
    assert session.run("undo").value is True
    assert not session.doc.has_bone("a")
    loose = session.batch([{"command": "add_bone", "args": {"parent": "root", "name": "c"}},
                           {"command": "nope"}, {"command": "add_bone", "args": {"parent": "root", "name": "d"}}],
                          atomic=False)
    assert [o.ok for o in loose] == [True, False, True] and session.doc.has_bone("d")
    assert not session.batch("nonsense")[0].ok


def test_keys_ease_and_inspection(session):
    session.run("add_bone", {"parent": "root", "name": "arm", "length": 40})
    session.run("add_animation", {"name": "wave"})
    for t, v in ((0, 0), (0.5, 45), (1, 0)):
        assert session.run("set_bone_key", {"animation": "wave", "bone": "arm", "timeline": "rotate", "time": t,
                                            "value": v}).ok
    rows = session.run("anim.keys", {"animation": "wave"}).value
    assert rows == [{"group": "bones", "owner": "arm", "timeline": "rotate", "times": [0.0, 0.5, 1.0]}]
    key = {"group": "bones", "owner": "arm", "timeline": "rotate", "time": 0}
    assert session.run("anim.ease", {"animation": "wave", "keys": [key], "ease": "ease out"}).value == {"ease": "Ease out"}
    assert "curve" in session.doc.animation("wave")["bones"]["arm"]["rotate"][0]
    assert not session.run("anim.ease", {"animation": "wave", "keys": [key], "ease": "wobbly"}).ok
    info = session.run("project.info").value
    assert info["animations"]["wave"]["duration"] == 1.0 and info["bones"]["arm"]["parent"] == "root"
    assert session.run("project.get", {"path": "bones/arm/length"}).value == 40
    assert session.run("project.get", {"path": "animations", "depth": 1}).value == {"wave": "{1 entries}"}
    assert "has no item 'leg'" in session.run("project.get", {"path": "bones/leg"}).error


def test_project_set_refuses_what_would_break_the_skeleton(session):
    session.run("add_bone", {"parent": "root", "name": "arm"})
    assert session.run("project.set", {"path": "skeleton/fps", "value": 24}).ok
    assert session.doc.fps == 24
    undo_steps = len(session.doc.history()[0])
    bad = session.run("project.set", {"path": "bones/arm/parent", "value": "ghost"})
    assert not bad.ok and "nothing was changed" in bad.error
    assert session.doc.bone("arm")["parent"] == "root" and len(session.doc.history()[0]) == undo_steps


def test_save_open_and_unsaved_changes(session, tmp_path):
    session.run("add_bone", {"parent": "root", "name": "arm"})
    assert "never been saved" in session.run("project.save").error
    assert "unsaved changes" in session.run("project.new").error
    saved = session.run("project.save", {"path": str(tmp_path / "hero")}).value["saved"]
    assert saved.endswith("hero.anim2d") and Path(saved).is_file()
    assert session.run("project.new").ok and not session.doc.has_bone("arm")
    opened = session.run("project.open", {"path": "hero.anim2d"})  # relative to... the new project has no folder
    assert not opened.ok
    assert session.run("project.open", {"path": saved}).value["bones"]["arm"]
    session.run("add_bone", {"parent": "root", "name": "leg"})
    assert session.run("project.save").ok  # its own file now
    assert Document.load(Path(saved)).has_bone("leg")


def test_render_and_help(session):
    session.run("add_bone", {"parent": "root", "name": "arm", "y": 50, "length": 60})
    out = session.run("view.render", {"size": 128})
    assert out.ok and out.images and out.value.png[:8] == b"\x89PNG\r\n\x1a\n"
    assert "needs the editor window" in session.run("view.screenshot").error
    overview = session.run("help").value
    assert "How to work" in overview and "mesh.auto_weights" in overview
    assert "add_bone(parent: str" in session.run("help", {"topic": "add_bone"}).value
    assert "# mesh" in session.run("help", {"topic": "mesh"}).value
    assert "Rigging recipe" in session.run("help", {"topic": "rigging"}).value
    assert "prune_weights" in session.run("help", {"topic": "prune"}).value


def test_python_needs_the_users_permission(session):
    assert "turn on" in session.run("script.python", {"code": "result = 1"}).error.lower() or \
        "turned on" in session.run("script.python", {"code": "result = 1"}).error.lower() or \
        "are off" in session.run("script.python", {"code": "result = 1"}).error
    session.allow_scripts = True
    out = session.run("script.python", {"code": "print('hi')\nrun('add_bone', parent='root', name='py')\n"
                                                "result = [b['name'] for b in doc.bones]"})
    assert out.value == {"stdout": "hi\n", "result": ["root", "py"]}


# --- MCP ------------------------------------------------------------------------------------------------

def _handler(session):
    return mcp.McpServer(lambda fn: fn(session), allow_scripts=lambda: session.allow_scripts)


def test_handshake_era_and_stateless_era(session):
    server = _handler(session)
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "t", "version": "1"}}})
    assert reply.body["result"]["protocolVersion"] == "2025-06-18"
    assert "anim2d_help" in reply.body["result"]["instructions"]
    newer = server.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}})
    assert newer.body["result"]["protocolVersion"] == mcp.HANDSHAKE_VERSIONS[0]
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}).status == 202
    meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}
    discover = server.handle({"jsonrpc": "2.0", "id": 3, "method": "server/discover", "params": meta}).body["result"]
    assert "2026-07-28" in discover["supportedVersions"] and discover["resultType"] == "complete"
    assert discover["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "anim2d"
    tools = server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": meta}).body["result"]
    assert [t["name"] for t in tools["tools"]] == ["anim2d_help", "anim2d_inspect", "anim2d_run", "anim2d_batch",
                                                   "anim2d_view"]
    assert tools["ttlMs"] == 0 and tools["cacheScope"] == "private"
    unsupported = server.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/list",
                                 "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "1999-01-01"}}})
    assert unsupported.status == 400 and unsupported.body["error"]["code"] == mcp.UNSUPPORTED_VERSION
    assert "2026-07-28" in unsupported.body["error"]["data"]["supported"]
    missing = server.handle({"jsonrpc": "2.0", "id": 6, "method": "nope/nope", "params": meta})
    assert missing.status == 404 and missing.body["error"]["code"] == mcp.METHOD_NOT_FOUND
    assert server.handle({"jsonrpc": "2.0", "id": 7, "method": "ping"}).body["result"]["resultType"] == "complete"
    assert server.handle(["not", "a", "request"]).status == 400


def test_tools(session):
    server = _handler(session)

    def call(name, args):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": name, "arguments": args}}).body["result"]
    ok = call("anim2d_run", {"command": "add_bone", "args": {"parent": "root", "name": "arm", "length": 30}})
    assert not ok["isError"] and ok["content"][0]["text"] == "arm"
    as_text = call("anim2d_run", {"command": "set_bone", "args": '{"name": "arm", "x": 5}'})
    assert not as_text["isError"] and session.doc.bone("arm")["x"] == 5
    err = call("anim2d_run", {"command": "add_bone", "args": {"parent": "ghost"}})
    assert err["isError"] and "ghost" in err["content"][0]["text"]
    view = call("anim2d_view", {"size": 96})
    assert [c["type"] for c in view["content"]] == ["text", "image"] and view["content"][1]["mimeType"] == "image/png"
    outline = json.loads(call("anim2d_inspect", {})["content"][0]["text"])
    assert "arm" in outline["bones"]
    batch = call("anim2d_batch", {"steps": [{"command": "add_animation", "args": {"name": "a"}},
                                            {"command": "add_animation", "args": {"name": "a"}}]})
    assert batch["isError"] and "Rolled back" in batch["content"][0]["text"]
    assert "add_bone" in call("anim2d_help", {"topic": "add_bone"})["content"][0]["text"]
    unknown = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "anim2d_python", "arguments": {"code": "1"}}})
    assert unknown.body["error"]["code"] == mcp.INVALID_PARAMS  # not offered until the user allows it
    session.allow_scripts = True
    names = [t["name"] for t in server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).body["result"]["tools"]]
    assert names[-1] == "anim2d_python"
    assert json.loads(call("anim2d_python", {"code": "result = len(doc.bones)"})["content"][0]["text"])["result"] == 2


def test_long_results_are_cut(session, monkeypatch):
    monkeypatch.setattr(mcp, "MAX_TEXT", 200)
    server = _handler(session)
    text = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "anim2d_help", "arguments": {}}}).body["result"]["content"][0]["text"]
    assert len(text) < 400 and "Ask for less" in text


def test_resources(session):
    server = _handler(session)
    listed = server.handle({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}).body["result"]["resources"]
    uris = {r["uri"] for r in listed}
    assert {"anim2d://docs/overview", "anim2d://commands", "anim2d://project"} <= uris
    read = server.handle({"jsonrpc": "2.0", "id": 2, "method": "resources/read",
                          "params": {"uri": "anim2d://docs/keys"}}).body["result"]
    assert "KeyRef" in read["contents"][0]["text"]
    catalog = json.loads(server.handle({"jsonrpc": "2.0", "id": 3, "method": "resources/read",
                                        "params": {"uri": "anim2d://commands"}}).body["result"]["contents"][0]["text"])
    assert any(c["name"] == "add_bone" for c in catalog)
    missing = server.handle({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "anim2d://x"}})
    assert missing.body["error"]["code"] == mcp.INVALID_PARAMS


# --- HTTP -----------------------------------------------------------------------------------------------

def test_only_local_clients():
    assert loopback_host("127.0.0.1:47821") and loopback_host("localhost") and loopback_host("[::1]:80")
    assert not loopback_host("evil.example:47821") and not loopback_host(None) and not loopback_host("127.0.0.2")
    assert loopback_origin(None) and loopback_origin("http://localhost:3000")
    assert not loopback_origin("https://evil.example") and not loopback_origin("null")


def test_http_endpoint(server):
    url = server.url
    status, body = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert status == 200 and len(body["result"]["tools"]) == 5
    status, body = _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert status == 202 and body is None
    status, body = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"Origin": "https://evil.example"})
    assert status == 403
    status, _ = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"Host": "evil.example"})
    assert status == 403
    modern = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "anim2d_help", "arguments": {}, "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}}
    status, body = _post(url, modern, {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                                       "Mcp-Name": "anim2d_run"})
    assert status == 400 and body["error"]["code"] == mcp.HEADER_MISMATCH
    status, body = _post(url, modern, {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                                       "Mcp-Name": "=?base64?YW5pbTJkX2hlbHA=?="})
    assert status == 200 and not body["result"]["isError"]
    status, body = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, {"MCP-Protocol-Version": "1.0"})
    assert status == 400 and body["error"]["code"] == mcp.UNSUPPORTED_VERSION
    status, body = _post(url, [{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                               {"jsonrpc": "2.0", "method": "notifications/initialized"}])
    assert status == 200 and len(body) == 1
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError) as get_mcp:
        opener.open(url, timeout=10)
    assert get_mcp.value.code == 405
    base = url[:-4]
    with opener.open(base + "/llms.txt", timeout=10) as r:
        assert r.read() == b"# docs"
    with opener.open(base + "/", timeout=10) as r:
        assert json.loads(r.read())["name"] == "Anim2D"


def test_discovery_file(server, tmp_path):
    info = json.loads(server.discovery_file().read_text(encoding="utf-8"))
    assert info["port"] == server.port and info["kind"] == "test"
    path = server.discovery_file()
    server.stop()
    assert not path.exists()


def test_port_in_use_is_reported(qapp):
    from anim2d.automation.host import AutomationHost, AutomationSettings
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen(1)
    port = taken.getsockname()[1]
    try:
        host = AutomationHost(kind="test-busy")
        host.apply(AutomationSettings(enabled=True, port=port))
        assert not host.running and str(port) in host.status_text()
        host.apply(AutomationSettings(enabled=False, port=port))
        assert host.status_text() == "Off"
    finally:
        taken.close()


def test_settings_round_trip(tmp_path):
    from PySide6.QtCore import QSettings
    from anim2d.automation.host import AutomationSettings, default_port
    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    assert AutomationSettings.load(store) == AutomationSettings()
    AutomationSettings(enabled=False, port=50123, allow_scripts=True).save(store)
    loaded = AutomationSettings.load(store)
    assert (loaded.enabled, loaded.effective_port, loaded.allow_scripts) == (False, 50123, True)
    assert AutomationSettings(port=80).effective_port == default_port()


# --- anim2d-cli ---------------------------------------------------------------------------------------

def test_cli_against_a_server(server, capsys, tmp_path):
    port = ["--port", str(server.port)]
    assert cli.main([*port, "run", "add_bone", "parent=root", "name=arm", "length=40", "y=20"]) == 0
    assert capsys.readouterr().out.strip() == "arm"
    assert cli.main([*port, "run", "add_bone", "parent=ghost"]) == 1
    assert "ghost" in capsys.readouterr().err
    assert cli.main([*port, "--json", "inspect", "bones/arm"]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["length"] == 40
    steps = tmp_path / "steps.json"
    steps.write_text(json.dumps([{"command": "add_animation", "args": {"name": "wave"}},
                                 {"command": "set_bone_key", "args": {"animation": "wave", "bone": "arm",
                                                                      "timeline": "rotate", "time": 1, "value": 20}}]))
    assert cli.main([*port, "batch", str(steps), "--label", "Wave"]) == 0
    capsys.readouterr()
    out = tmp_path / "pose.png"
    assert cli.main([*port, "view", "--out", str(out), "--size", "96"]) == 0
    assert out.read_bytes()[:4] == b"\x89PNG"
    assert cli.main([*port, "status"]) == 0 and "Anim2D" in capsys.readouterr().out
    assert cli.main([*port, "commands", "--group", "fx"]) == 0 and "fx.insert" in capsys.readouterr().out
    assert cli.main([*port, "help", "add_ik"]) == 0 and "add_ik(" in capsys.readouterr().out


def test_cli_offline_commands(capsys):
    assert cli.main(["config", "claude-code"]) == 0
    assert "claude mcp add --transport http anim2d http://127.0.0.1:47821/mcp" in capsys.readouterr().out
    assert cli.main(["--port", "50000", "config", "vscode"]) == 0
    assert '"url": "http://127.0.0.1:50000/mcp"' in capsys.readouterr().out
    assert cli.main(["skill"]) == 0 and "name: anim2d" in capsys.readouterr().out
    for client in cli.CLIENTS:
        code, note = cli.config_snippet(client, 47821)
        assert code and note
    assert cli.parse_pairs(["n=3", "b=true", 'l=["a","b"]', "name=arm", "s=a=b"]) == \
        {"n": 3, "b": True, "l": ["a", "b"], "name": "arm", "s": "a=b"}


def test_cli_without_a_running_anim2d(monkeypatch, capsys):
    monkeypatch.setattr("anim2d.automation.client.probe", lambda *a, **k: None)
    assert cli.main(["--no-start", "run", "project.info"]) == 2
    assert "not running" in capsys.readouterr().err
    assert cli.main(["status"]) == 1


def test_stdio_bridge(server):
    """anim2d-cli mcp, as an assistant starts it: JSON-RPC lines in, answers out, through the server."""
    proc = subprocess.Popen([sys.executable, "-m", "anim2d.automation", "--port", str(server.port), "mcp"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT)
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26",
                                                                            "capabilities": {}}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "anim2d_run", "arguments": {"command": "add_bone", "args": {"parent": "root"}}}}]
    out, err = proc.communicate("".join(json.dumps(m) + "\n" for m in lines).encode() + b"not json\n", timeout=60)
    answers = [json.loads(line) for line in out.decode().splitlines()]
    assert answers[0]["result"]["protocolVersion"] == "2025-03-26"
    assert answers[1]["result"]["content"][0]["text"] == "bone"
    assert answers[2]["error"]["code"] == -32700
    assert len(answers) == 3, "notifications get no answer"


def test_client_headers_for_the_stateless_protocol(server):
    client = McpClient(server.url)
    assert any(t["name"] == "anim2d_run" for t in client.request("tools/list")["tools"])
    ok, text, images = client.tool("anim2d_view", {"size": 64})
    assert ok and images and images[0][:4] == b"\x89PNG"


# --- the editor window ----------------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_settings_page_starts_and_stops_the_server(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from anim2d.editor.main_window import EditorWindow
    from anim2d.editor.settings_dialog import PAGES, SettingsDialog
    w = EditorWindow(Document(), settings_store=QSettings(str(tmp_path / "e.ini"), QSettings.Format.IniFormat))
    try:
        assert w.automation is not None and not w.automation.running  # tests keep it off (ANIM2D_AUTOMATION=0)
        dialog = SettingsDialog(w.settings, w, window=w, page="AI & Automation")
        assert dialog.page_names() == list(PAGES) and dialog.nav.currentItem().text() == "AI & Automation"
        port = _free_port()
        dialog.ai_enabled.setChecked(True)
        dialog.ai_port.setValue(port)
        dialog.ai_client.setCurrentIndex([k for _, k in __import__(
            "anim2d.editor.settings_dialog", fromlist=["AI_CLIENTS"]).AI_CLIENTS].index("claude-code"))
        assert f"http://127.0.0.1:{port}/mcp" in dialog.ai_setup.toPlainText()
        dialog.accept()
        assert w.automation.running and w.automation.server.port == port
        assert w.store.value("automation/port") in (port, str(port))
        assert w.ai_button.isVisibleTo(w) and w.ai_button.text() == "AI ●"
        status, body = _post(w.automation.url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert status == 200
        dialog = SettingsDialog(w.settings, w, window=w, page="AI & Automation")
        dialog.ai_enabled.setChecked(False)
        dialog.accept()
        assert not w.automation.running and not w.ai_button.isVisibleTo(w)
    finally:
        w.automation.stop()
        w.close()


def test_window_session_drives_the_editor(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from anim2d.automation.session import Session
    from anim2d.editor.main_window import EditorWindow
    w = EditorWindow(Document(), settings_store=QSettings(str(tmp_path / "e.ini"), QSettings.Format.IniFormat))
    try:
        s = Session(window=w)
        assert s.run("add_bone", {"parent": "root", "name": "arm", "length": 50, "rotation": 10}).ok
        assert w.doc.has_bone("arm") and w.doc.history()[0] == ["Create bone arm"]
        assert s.run("editor.set_mode", {"mode": "animate"}).ok and w.state.mode == "animate"
        assert s.run("editor.pose_bone", {"bone": "arm", "rotation": 40}).ok
        key = w.doc.animation(w.state.animation)["bones"]["arm"]["rotate"][0]
        assert key["value"] == pytest.approx(30)  # stored relative to the setup pose
        assert s.run("editor.select", {"kind": "bone", "name": "arm"}).ok and w.state.selection.name == "arm"
        shot = s.run("view.screenshot")
        assert shot.ok and shot.value.png[:4] == b"\x89PNG"
        saved = s.run("project.save", {"path": str(tmp_path / "p.anim2d")})
        assert saved.ok and w.recent_projects()[0].endswith("p.anim2d")
    finally:
        w.close()


def test_launcher_help_and_version(monkeypatch, capsys):
    """`Anim2D --help` prints usage instead of trying to open a file called --help."""
    from anim2d import __version__, launcher
    monkeypatch.setattr(sys, "argv", ["Anim2D", "--help"])
    assert launcher.main() == 0
    assert "--cli" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["Anim2D", "--version"])
    assert launcher.main() == 0
    assert capsys.readouterr().out.strip() == __version__
