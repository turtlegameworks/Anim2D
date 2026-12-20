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

    @session.registry.command("test.half_done", "test")
    def half_done(session):
        """Changes the skeleton (with and without an undo step), then fails."""
        session.doc.add_bone("root", name="half")
        session.doc.data["skeleton"]["fps"] = 12
        raise ValueError("stopped half way")
    failed = session.run("test.half_done", {})
    assert not failed.ok and "half way" in failed.error
    assert session.doc.state_snapshot() == before and session.doc.history() == history


def test_every_change_is_one_undo_step(session):
    session.allow_scripts = True
    doc = session.doc
    assert session.run("script.python", {"code": "doc.data['skeleton']['fps'] = 24"}).ok  # edited without a step
    assert doc.dirty and doc.undo_label() == "Python script"
    assert session.run("undo", {}).ok and doc.fps == 30
    assert session.run("redo", {}).ok and doc.fps == 24  # undo / redo commands keep the history as is

    @session.registry.command("test.two_steps", "test")
    def two_steps(session):
        """Two recorded edits."""
        session.doc.add_animation("extra")
        session.doc.add_bone("root", name="two")
    before = len(doc._undo)
    assert session.run("test.two_steps", {}).ok and len(doc._undo) == before + 1
    assert session.run("undo", {}).ok and not doc.has_bone("two") and "extra" not in doc.data["animations"]


def test_hidden_parameters_are_refused(session):
    out = session.run("set_bone", {"name": "root", "x": 20, "record": False})
    assert not out.ok and "record" in out.error and session.doc.bone("root").get("x", 0) == 0


def test_batches_roll_back_the_whole_project(session, tmp_path):
    doc = session.doc
    out = session.batch([{"command": "add_skeleton", "args": {"name": "extra", "switch": False}},
                         {"command": "nope"}])
    assert out[-1].rolled_back and not doc.other_skeletons and not doc.dirty
    out = session.batch([{"command": "add_bone", "args": {"parent": "root"}},
                         {"command": "project.save", "args": {"path": "x.anim2d"}}])
    assert len(out) == 1 and not out[0].ok and "atomic" in out[0].error and len(doc.bones) == 1
    out = session.batch([{"command": "add_bone", "args": {"parent": "root"}},
                         {"command": "project.save_copy", "args": {"path": str(tmp_path / "copy.anim2d")}}],
                        atomic=False)  # not atomic: file writes are fine
    assert [o.ok for o in out] == [True, True] and (tmp_path / "copy.anim2d").is_file()


def test_rollback_and_one_step_at_the_undo_limit(session):
    from anim2d.editor.document import UNDO_LIMIT
    doc = session.doc
    for i in range(UNDO_LIMIT + 3):
        doc.add_bone("root", name=f"b{i}")
    assert len(doc._undo) == UNDO_LIMIT
    out = session.batch([{"command": "add_bone", "args": {"parent": "root", "name": "z1"}},
                         {"command": "add_bone", "args": {"parent": "root", "name": "z2"}}], label="Two")
    assert out[-1].ok and doc.undo_label() == "Two" and len(doc._undo) <= UNDO_LIMIT
    out = session.batch([{"command": "add_bone", "args": {"parent": "root", "name": "z3"}}, {"command": "nope"}])
    assert out[-1].rolled_back and not doc.has_bone("z3") and doc.undo_label() == "Two"


def test_atlas_outputs_with_their_own_extension_are_protected(session, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "hero.json").write_text("keep")
    result = session.run("atlas.pack_folder", {"input_dir": str(tmp_path), "output_dir": str(out), "name": "hero",
                                               "settings": {"atlas_extension": ".json"}})
    assert not result.ok and "overwrite" in result.error and (out / "hero.json").read_text() == "keep"


def test_saving_never_uses_a_file_that_is_already_there(tmp_path):
    doc = Document()
    stray = tmp_path / ".hero.anim2d.tmp"
    stray.write_text("someone else's")
    doc.save_copy(tmp_path / "hero.anim2d")
    assert stray.read_text() == "someone else's" and (tmp_path / "hero.anim2d").is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == [".hero.anim2d.tmp", "hero.anim2d"]


def test_automation_waits_for_dialogs_and_stops_when_turned_off(qapp):
    from PySide6.QtWidgets import QDialog
    from anim2d.automation import host as host_mod
    from anim2d.automation.host import AutomationHost
    from anim2d.automation.mcp import McpError
    host = AutomationHost()
    with pytest.raises(McpError, match="turned off"):
        host._guarded(lambda session: "ran", None)
    # A call that arrives while the user has a dialog open waits until it is closed.
    import time
    dialog = QDialog()
    dialog.setModal(True)
    dialog.show()
    qapp.processEvents()
    assert host_mod._modal_open()
    done = []
    worker = threading.Thread(target=lambda: done.append(host.executor.call(lambda: "ran")))
    worker.start()
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        qapp.processEvents()
    assert not done
    dialog.close()
    end = time.monotonic() + 5
    while not done and time.monotonic() < end:
        qapp.processEvents()
    worker.join(5)
    assert done == ["ran"]
    import shiboken6
    shiboken6.delete(dialog)  # now, not at interpreter exit after the application is gone
    shiboken6.delete(host)


def test_files_are_only_replaced_when_asked(session, tmp_path):
    session.run("add_bone", {"parent": "root", "name": "arm"})
    taken = tmp_path / "other.anim2d"
    taken.write_text("keep me")
    out = session.run("project.save", {"path": str(taken)})
    assert not out.ok and "overwrite" in out.error and taken.read_text() == "keep me"
    assert session.run("project.save_copy", {"path": str(taken)}).error.startswith("Already there")
    assert session.run("project.save", {"path": str(taken), "overwrite": True}).ok
    assert session.run("project.save", {}).ok  # its own file: plain Save
    images = tmp_path / "unpacked"
    images.mkdir()
    (images / "a.png").write_bytes(b"png")
    out = session.run("atlas.unpack", {"atlas_file": str(tmp_path / "x.atlas"), "output_dir": str(images)})
    assert not out.ok and "overwrite" in out.error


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
    assert cli.main([*port, "view", "--out", str(out), "--size", "96"]) == 1  # never replaced unasked
    assert "--overwrite" in capsys.readouterr().err
    assert cli.main([*port, "view", "--out", str(out), "--size", "96", "--overwrite"]) == 0
    assert cli.main([*port, "view", "--out", str(tmp_path), "--overwrite"]) == 1  # a folder: a readable error
    assert "could not write" in capsys.readouterr().err
    assert cli.main([*port, "run", "project.info", "--args", "null"]) == 2
    assert "JSON object" in capsys.readouterr().err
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


def test_settings_page_starts_and_stops_the_server(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from anim2d.editor.main_window import EditorWindow
    from anim2d.editor.settings_dialog import PAGES, SettingsDialog
    w = EditorWindow(Document(), settings_store=QSettings(str(tmp_path / "e.ini"), QSettings.Format.IniFormat))
    try:
        assert w.automation is not None and not w.automation.running  # tests keep it off (ANIM2D_AUTOMATION=0)
        monkeypatch.delenv("ANIM2D_AUTOMATION")  # a run that allows it: Settings turn it on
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


def test_web_pages_and_a_stopped_server_are_refused(server):
    request = urllib.request.Request(server.url, data=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
                                     method="POST", headers={"Content-Type": "text/plain"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError) as err:
        opener.open(request, timeout=30)
    assert err.value.code == 415  # a browser's simple POST, which skips the CORS preflight
    conn = __import__("http.client").client.HTTPConnection("127.0.0.1", server.port, timeout=30)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    conn.request("POST", "/mcp", body, {"Content-Type": "application/json"})
    assert conn.getresponse().read() and True
    httpd = server.httpd
    server.httpd = None  # as stop() does first; the kept-alive connection is still open
    try:
        conn.request("POST", "/mcp", body, {"Content-Type": "application/json"})
        assert conn.getresponse().status == 503
    finally:
        server.httpd = httpd
        conn.close()


def test_discovery_skips_files_that_vanish_and_stays_in_its_channel(monkeypatch, tmp_path):
    from anim2d.automation import client
    monkeypatch.setattr(client, "_discovery_dir", lambda: tmp_path)
    (tmp_path / "app.json").write_text(json.dumps({"port": 1, "kind": "app"}))
    real_stat = Path.stat

    def stat(self, *a, **k):
        if self.name == "app.json":
            raise FileNotFoundError(self)
        return real_stat(self, *a, **k)
    monkeypatch.setattr(Path, "stat", stat)
    assert client.discovered() == []
    monkeypatch.setattr(Path, "stat", real_stat)
    tried = []
    monkeypatch.setattr(client, "probe", lambda base, timeout=0: tried.append(base))
    monkeypatch.setattr("anim2d.resources.is_dev_build", lambda: True)
    client.find_server()
    assert "http://127.0.0.1:47822" in tried and "http://127.0.0.1:47821" not in tried


def test_headless_start_gives_up_at_the_deadline(monkeypatch):
    from anim2d.automation import client
    monkeypatch.setattr(client, "server_command", lambda: [sys.executable, "-c", "import time; time.sleep(30)"])
    import time
    start = time.monotonic()
    with pytest.raises(client.ClientError, match="in time"):
        client.start_headless(timeout=1.0)
    assert time.monotonic() - start < 10


def test_launcher_help_and_version(monkeypatch, capsys):
    """`Anim2D --help` prints usage instead of trying to open a file called --help."""
    from anim2d import __version__, launcher
    monkeypatch.setattr(sys, "argv", ["Anim2D", "--help"])
    assert launcher.main() == 0
    assert "--cli" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["Anim2D", "--version"])
    assert launcher.main() == 0
    assert capsys.readouterr().out.strip() == __version__


def test_a_script_that_edits_before_its_first_checkpoint_undoes_in_one_step(session):
    session.allow_scripts = True
    doc = session.doc
    code = "doc.data['skeleton']['fps'] = 24\ndoc.add_bone('root', name='late')\ndoc.data['skeleton']['fps'] = 12"
    assert session.run("script.python", {"code": code}).ok and doc.undo_label() == "Python script"
    assert session.run("undo", {}).ok
    assert doc.fps == 30 and not doc.has_bone("late")


def test_rollback_after_switching_skeletons_keeps_the_bindings(session):
    doc = session.doc
    doc.extra_bound_bones = {("default", "slot", "mesh"): {"root"}}
    doc.bind_poses = {("default", "slot", "mesh"): {"root": {"x": 1}}}
    out = session.batch([{"command": "add_skeleton", "args": {"name": "extra", "switch": True}}, {"command": "nope"}])
    assert out[-1].rolled_back and doc.skeleton_name != "extra"
    assert doc.extra_bound_bones == {("default", "slot", "mesh"): {"root"}}
    assert doc.bind_poses == {("default", "slot", "mesh"): {"root": {"x": 1}}}


def test_fx_insert_is_not_part_of_an_atomic_batch(session):
    out = session.batch([{"command": "add_bone", "args": {"parent": "root"}},
                         {"command": "fx.insert", "args": {"preset": "x"}}])
    assert len(out) == 1 and "atomic" in out[0].error and len(session.doc.bones) == 1


def test_atlas_names_are_compared_without_case(session, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "HERO.json").write_text("keep")
    result = session.run("atlas.pack_folder", {"input_dir": str(tmp_path), "output_dir": str(out), "name": "hero",
                                               "settings": {"atlas_extension": ".json"}})
    assert not result.ok and "overwrite" in result.error and (out / "HERO.json").read_text() == "keep"


def test_a_request_still_arriving_when_the_server_stops_is_not_run(server, session):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "anim2d_run", "arguments": {"command": "add_bone",
                                                                     "args": {"parent": "root", "name": "late"}}}})
    import time
    with socket.create_connection(("127.0.0.1", server.port), timeout=30) as conn:
        conn.sendall((f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {len(body)}\r\n\r\n").encode())
        time.sleep(0.3)  # the server has passed its checks and waits for the body
        httpd = server.httpd
        server.httpd = None  # as stop() does first
        try:
            conn.sendall(body.encode())
            reply = conn.recv(4096).decode()
        finally:
            server.httpd = httpd
    assert reply.startswith("HTTP/1.0 503") or reply.startswith("HTTP/1.1 503")
    assert not session.doc.has_bone("late")


def test_headless_start_stops_a_server_that_closes_its_output(monkeypatch):
    from anim2d.automation import client
    script = "import os, time; os.close(1); time.sleep(30)"
    monkeypatch.setattr(client, "server_command", lambda: [sys.executable, "-c", script])
    started = []
    real_popen = subprocess.Popen

    def popen(*a, **k):
        started.append(real_popen(*a, **k))
        return started[-1]
    monkeypatch.setattr(client.subprocess, "Popen", popen)
    with pytest.raises(client.ClientError, match="exited"):
        client.start_headless(timeout=20)
    assert started and started[0].poll() is not None  # stopped and reaped, not left running


def test_the_program_to_start_can_be_chosen(monkeypatch, tmp_path):
    from anim2d.automation import client
    program = tmp_path / "Anim2D-test"
    program.write_text("")
    monkeypatch.setenv("ANIM2D_PROGRAM", str(program))
    assert client.server_command() == [str(program), "--automation-server"]
    monkeypatch.setenv("ANIM2D_PROGRAM", str(tmp_path / "missing"))
    with pytest.raises(client.ClientError, match="ANIM2D_PROGRAM"):
        client.server_command()


def test_settings_keep_the_server_off_for_a_run_that_turned_it_off(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from anim2d.automation.host import AutomationSettings
    from anim2d.editor.main_window import EditorWindow
    monkeypatch.setenv("ANIM2D_AUTOMATION", "0")
    w = EditorWindow(Document(), settings_store=QSettings(str(tmp_path / "e.ini"), QSettings.Format.IniFormat))
    try:
        w.set_automation(AutomationSettings(enabled=True, port=_free_port()))
        assert not w.automation.running and w.automation.settings.enabled  # saved as on, off for this run
    finally:
        w.close()


def test_a_call_from_a_replaced_server_does_not_run(qapp):
    """A call queued while Settings is open doesn't run on the server Settings put in its place."""
    import time
    import shiboken6
    from PySide6.QtWidgets import QDialog
    from anim2d.automation.host import AutomationHost, AutomationSettings
    from anim2d.automation.mcp import McpError
    host = AutomationHost()
    dialog = QDialog()

    def spin(until, seconds):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            qapp.processEvents()

    def start_call(mcp):
        done = []

        def work():
            try:
                done.append(mcp.call(lambda session: "ran"))
            except McpError as exc:
                done.append(exc)
        worker = threading.Thread(target=work)
        worker.start()
        return done, worker
    try:
        host.apply(AutomationSettings(enabled=True, port=_free_port()))
        old = host.mcp
        dialog.setModal(True)
        dialog.show()  # Settings is open: calls wait
        qapp.processEvents()
        queued, worker = start_call(old)
        spin(lambda: False, 0.3)
        assert not queued  # still waiting for the dialog
        host.apply(AutomationSettings(enabled=True, port=_free_port()))  # Settings moved it to another port
        assert host.running and host.mcp is not old
        dialog.close()
        spin(lambda: queued, 5)
        worker.join(5)
        assert len(queued) == 1 and isinstance(queued[0], McpError)  # queued for the old server: refused
        fresh, worker = start_call(host.mcp)
        spin(lambda: fresh, 5)
        worker.join(5)
        assert fresh == ["ran"]  # the new one still works
    finally:
        host.stop()
        shiboken6.delete(dialog)
        shiboken6.delete(host)
