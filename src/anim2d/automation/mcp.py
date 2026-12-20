"""Model Context Protocol (MCP) server logic, independent of the transport.

Speaks both eras of the protocol, so every assistant can connect:
* 2026-07-28 (stateless): server/discover, protocol version and client info in each request's _meta,
  resultType on every result, ttlMs/cacheScope on list and read results;
* 2024-11-05 to 2025-11-25 (handshake): initialize, notifications/initialized, ping.

Tools are few and generic (anim2d_help, anim2d_inspect, anim2d_run, anim2d_batch, anim2d_view, and
anim2d_python when the user allows scripts): anim2d_run reaches every command in the registry, so the
tool list stays small and stable while the commands grow with the editor. Documentation is also
served as resources (anim2d://docs/...).
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

from .. import __version__
from . import SERVER_NAME
from .registry import ImageResult, to_json

log = logging.getLogger(__name__)

MODERN_VERSIONS = ("2026-07-28",)
HANDSHAKE_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first
SUPPORTED_VERSIONS = MODERN_VERSIONS + HANDSHAKE_VERSIONS
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_SERVER = "io.modelcontextprotocol/serverInfo"

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022
MAX_TEXT = 60_000  # characters of a tool result before it is cut (ask for less with project.get depth/path)

SERVER_INFO = {"name": SERVER_NAME, "title": "Anim2D", "version": __version__,
               "websiteUrl": "https://turtlegameworks.github.io/Anim2D/"}

INSTRUCTIONS = (
    "Anim2D is a 2D skeletal animation editor (Spine-compatible): bones, slots, image and mesh attachments, "
    "weights, skins, IK/transform/path/physics constraints, animations with keys and curves, FX presets, and "
    "export to Spine JSON/binary, game engines, GIF/MP4/PNG and texture atlases. Start with anim2d_help "
    "(overview and every command) and anim2d_inspect (the open project). Change things with anim2d_run "
    "(one command) or anim2d_batch (several, as one undoable step), then look with anim2d_view. "
    "Coordinates are y-up, angles in degrees counter-clockwise, times in seconds. Every change can be undone "
    "in the editor; the user sees your edits live."
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "anim2d_help",
        "title": "Anim2D help",
        "description": "Documentation of Anim2D's automation, from the running app. No topic: the overview, "
                       "conventions and every command by group. topic = a command name (e.g. 'add_bone', "
                       "'export.media') for its full signature and arguments; a group (bones, slots, keys, mesh, "
                       "rigging, physics, animations, export, fx, ...); a guide (concepts, rigging, animating, "
                       "keys, meshes, export, fx, batch, cli, connect); or words to search.",
        "inputSchema": {"type": "object", "properties": {"topic": {"type": "string", "description":
                        "Command, group, guide or search words. Empty for the overview."}},
                        "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "anim2d_inspect",
        "title": "Inspect the project",
        "description": "Read the open project. No path: an outline (bones with parents and transforms, slots "
                       "and attachments, skins, constraints, events, animations with durations, images, "
                       "validation problems, the undo step). With a path: that part of the skeleton data (Spine "
                       "4.0 JSON layout), e.g. 'bones/arm', 'slots/head', 'skins/default/attachments/head', "
                       "'animations/walk/bones/thigh', 'skeleton'. Lists take a name or an index. depth limits "
                       "how far it expands.",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Slash path into the skeleton data; empty for the outline."},
            "depth": {"type": "integer", "minimum": 0, "description": "Levels to expand (deeper ones are summarised)."}},
            "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "anim2d_run",
        "title": "Run an Anim2D command",
        "description": "Run one of Anim2D's ~220 commands: anything the editor can do. Bones (add_bone, set_bone, "
                       "reparent_bone...), slots and attachments (add_slot, set_attachment...), skins, constraints "
                       "(add_ik_with_target, add_transform, physics.add_physics...), meshes and weights "
                       "(mesh.trace_mesh, mesh.bind, mesh.auto_weights, mesh.prune_weights, mesh.optimize...), "
                       "animation (add_animation, set_bone_key, set_slot_key, anim.ease, anim.scale_time, "
                       "anim.bake...), editor state (editor.set_mode, editor.pose_bone), FX (fx.insert), files "
                       "(project.open, project.save) and export (export_spine_json, export.media, export.unity, "
                       "atlas.pack_folder), plus undo/redo. Use anim2d_help topic=<command> to see its arguments. "
                       "Errors explain what was wrong; a failed command changes nothing.",
        "inputSchema": {"type": "object", "properties": {
            "command": {"type": "string", "description": "Command name, e.g. 'add_bone' or 'mesh.auto_weights'."},
            "args": {"type": "object", "description": "Named arguments, e.g. {\"parent\": \"root\", \"name\": "
                                                      "\"arm\", \"y\": 100, \"length\": 60}.",
                     "additionalProperties": True}},
            "required": ["command"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                        "openWorldHint": False},
    },
    {
        "name": "anim2d_batch",
        "title": "Run several Anim2D commands",
        "description": "Run commands in order, e.g. to build a rig or key a whole animation in one go. atomic "
                       "(default true): stops at the first error and rolls back everything the batch did; on "
                       "success the whole batch is one undo step named by label. atomic false: runs every step "
                       "and keeps what worked. Returns each step's result.",
        "inputSchema": {"type": "object", "properties": {
            "steps": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
                "command": {"type": "string"}, "args": {"type": "object", "additionalProperties": True}},
                "required": ["command"]}},
            "atomic": {"type": "boolean", "default": True},
            "label": {"type": "string", "description": "Name of the undo step (e.g. 'Rig the left arm')."}},
            "required": ["steps"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                        "openWorldHint": False},
    },
    {
        "name": "anim2d_view",
        "title": "See the skeleton",
        "description": "A picture to check your work. source 'render' (default): the skeleton's images at a "
                       "moment with the bones drawn and named (works without a window). source 'viewport': "
                       "what the user sees in the editor right now (needs the app window).",
        "inputSchema": {"type": "object", "properties": {
            "source": {"enum": ["render", "viewport"], "default": "render"},
            "animation": {"type": "string", "description": "Animation to pose from; '' for the setup pose; "
                                                           "default: the editor's current one."},
            "time": {"type": "number", "description": "Seconds (default: the editor's time)."},
            "size": {"type": "integer", "minimum": 64, "maximum": 2048, "default": 512},
            "bones": {"type": "boolean", "default": True}},
            "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]

PYTHON_TOOL = {
    "name": "anim2d_python",
    "title": "Run Python in Anim2D",
    "description": "Run Python inside Anim2D for what the commands don't cover (the user turned this on). "
                   "Available: doc (the Document: doc.data is the skeleton in Spine 4.0 JSON layout; call its "
                   "methods to edit, they record undo), state, session, window (None when headless), "
                   "run(name, **args) for any command, anim2d (the package). Set `result` to return a value; "
                   "print() output is returned too.",
    "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"],
                    "additionalProperties": False},
    "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
}

DOC_TOPICS = ("overview", "concepts", "rigging", "animating", "keys", "meshes", "export", "fx", "batch", "cli",
              "connect")


@dataclass
class Reply:
    body: dict[str, Any] | None  # None: a notification, nothing to send back
    status: int = 200  # for HTTP


class McpError(Exception):
    def __init__(self, code: int, message: str, data: Any = None, status: int = 200):
        super().__init__(message)
        self.code, self.message, self.data, self.status = code, message, data, status


class McpServer:
    """Answers JSON-RPC messages. call(fn) runs fn(session) where the session lives (the Qt main thread in
    the app) and returns its result."""

    def __init__(self, call: Callable[[Callable[[Any], Any]], Any], allow_scripts: Callable[[], bool] = lambda: False):
        self.call = call
        self.allow_scripts = allow_scripts

    # --- dispatch ---------------------------------------------------------------------------

    def handle(self, message: Any, header_version: str | None = None) -> Reply:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            if isinstance(message, dict) and "method" not in message and ("result" in message or "error" in message):
                return Reply(None, 202)  # a response to nothing we sent: ignore
            return Reply(_error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST,
                                "Not a JSON-RPC 2.0 request"), 400)
        method = message["method"]
        msg_id = message.get("id")
        params = message.get("params") or {}
        if "id" not in message:
            self._notification(method, params)
            return Reply(None, 202)
        meta = params.get("_meta") if isinstance(params, dict) else None
        version = (meta or {}).get(META_VERSION) if isinstance(meta, dict) else None
        modern = (version or header_version) in MODERN_VERSIONS
        try:
            if version is not None and version not in SUPPORTED_VERSIONS:
                raise McpError(UNSUPPORTED_VERSION, f"Unsupported protocol version {version}",
                               {"supported": list(SUPPORTED_VERSIONS), "requested": version}, 400)
            if header_version and version and header_version != version:
                raise McpError(HEADER_MISMATCH, f"MCP-Protocol-Version header {header_version} does not match "
                                                f"_meta protocol version {version}", status=400)
            if not isinstance(params, dict):
                raise McpError(INVALID_PARAMS, "params must be an object")
            handler = self.METHODS.get(method)
            if handler is None:
                raise McpError(METHOD_NOT_FOUND, f"Method not found: {method}", status=404 if modern else 200)
            result = handler(self, params)
        except McpError as exc:
            return Reply(_error(msg_id, exc.code, exc.message, exc.data), exc.status)
        except Exception as exc:  # a bug: say so instead of dropping the connection
            log.exception("MCP %s failed", method)
            return Reply(_error(msg_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"), 500)
        result.setdefault("resultType", "complete")
        result.setdefault("_meta", {})[META_SERVER] = SERVER_INFO
        return Reply({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _notification(self, method: str, params: Any) -> None:
        pass  # initialized, cancelled, roots changed: nothing to do (calls are short and not cancellable)

    # --- lifecycle ------------------------------------------------------------------------------

    def initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0]
        return {"protocolVersion": version, "capabilities": self.capabilities(), "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS}

    def discover(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"supportedVersions": list(SUPPORTED_VERSIONS), "capabilities": self.capabilities(),
                "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS, "ttlMs": 0, "cacheScope": "private"}

    def capabilities(self) -> dict[str, Any]:
        return {"tools": {"listChanged": False}, "resources": {"listChanged": False, "subscribe": False}}

    def ping(self, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    def set_level(self, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    # --- tools ----------------------------------------------------------------------------------

    def tools(self) -> list[dict[str, Any]]:
        return TOOLS + ([PYTHON_TOOL] if self.allow_scripts() else [])

    def list_tools(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": self.tools(), "ttlMs": 0, "cacheScope": "private"}

    def call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in {t["name"] for t in self.tools()}:
            raise McpError(INVALID_PARAMS, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            raise McpError(INVALID_PARAMS, "arguments must be an object")
        return self.call(lambda session: self._run_tool(session, name, args))

    def _run_tool(self, session, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "anim2d_help":
            outcome = session.run("help", {"topic": str(args.get("topic") or "")})
            return _text_result(outcome.value if outcome.ok else outcome.error, not outcome.ok)
        if name == "anim2d_inspect":
            path = args.get("path") or ""
            outcome = session.run("project.get", {"path": path, "depth": args.get("depth")}) if path else \
                session.run("project.info")
            return _outcome_result(outcome)
        if name == "anim2d_run":
            command = args.get("command")
            if not isinstance(command, str):
                return _text_result("command is required, e.g. {\"command\": \"add_bone\", \"args\": {...}}", True)
            run_args = args.get("args")
            if isinstance(run_args, str):  # some clients send nested objects as JSON text
                try:
                    run_args = json.loads(run_args or "{}")
                except json.JSONDecodeError:
                    return _text_result("args must be an object of named arguments", True)
            return _outcome_result(session.run(command, run_args or {}))
        if name == "anim2d_batch":
            steps = args.get("steps")
            if isinstance(steps, str):
                try:
                    steps = json.loads(steps)
                except json.JSONDecodeError:
                    steps = None
            outcomes = session.batch(steps, bool(args.get("atomic", True)), str(args.get("label") or ""))
            failed = [o for o in outcomes if not o.ok]
            body = {"ok": not failed, "steps": [o.to_json() for o in outcomes]}
            if failed and args.get("atomic", True):
                body["note"] = ("Rolled back: the batch changed nothing. Fix the failing step and run it again."
                                if failed[-1].rolled_back else
                                "Not rolled back: check the project (anim2d_inspect) before running steps again.")
            result = _text_result(_dump(body), bool(failed))
            for o in outcomes:
                for img in o.images:
                    result["content"].append(_image_content(img))
            return result
        if name == "anim2d_view":
            if args.get("source") == "viewport":
                return _outcome_result(session.run("view.screenshot", {"what": "viewport"}))
            view_args = {k: args[k] for k in ("animation", "time", "size", "bones") if k in args}
            return _outcome_result(session.run("view.render", view_args))
        if name == "anim2d_python":
            return _outcome_result(session.run("script.python", {"code": str(args.get("code") or "")}))
        return _text_result(f"Unknown tool {name}", True)

    # --- resources ------------------------------------------------------------------------------

    def list_resources(self, params: dict[str, Any]) -> dict[str, Any]:
        resources = [{"uri": f"anim2d://docs/{t}", "name": f"docs-{t}", "title": f"Anim2D help: {t}",
                      "mimeType": "text/markdown"} for t in DOC_TOPICS]
        resources.append({"uri": "anim2d://commands", "name": "commands", "title": "Every Anim2D command (JSON)",
                          "mimeType": "application/json"})
        resources.append({"uri": "anim2d://project", "name": "project", "title": "The open project's outline",
                          "mimeType": "application/json"})
        return {"resources": resources, "ttlMs": 0, "cacheScope": "private"}

    def list_templates(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"resourceTemplates": [{"uriTemplate": "anim2d://docs/{topic}", "name": "docs",
                                       "title": "Anim2D help on a topic, group or command",
                                       "mimeType": "text/markdown"}], "ttlMs": 0, "cacheScope": "private"}

    def read_resource(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.startswith("anim2d://"):
            raise McpError(INVALID_PARAMS, f"Resource not found: {uri}")
        rest = uri[len("anim2d://"):]

        def read(session):
            if rest.startswith("docs/"):
                outcome = session.run("help", {"topic": rest[5:]})
                return "text/markdown", outcome.value if outcome.ok else outcome.error
            if rest == "commands":
                outcome = session.run("commands", {"detail": True})
                return "application/json", _dump(outcome.value)
            if rest == "project":
                return "application/json", _dump(session.run("project.info").to_json())
            return None, None
        mime, text = self.call(read)
        if text is None:
            raise McpError(INVALID_PARAMS, f"Resource not found: {uri}")
        return {"contents": [{"uri": uri, "mimeType": mime, "text": text}], "ttlMs": 0, "cacheScope": "private"}

    def list_prompts(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"prompts": [], "ttlMs": 0, "cacheScope": "private"}

    METHODS: dict[str, Callable[["McpServer", dict[str, Any]], dict[str, Any]]] = {
        "initialize": initialize, "server/discover": discover, "ping": ping, "logging/setLevel": set_level,
        "tools/list": list_tools, "tools/call": call_tool, "resources/list": list_resources,
        "resources/templates/list": list_templates, "resources/read": read_resource, "prompts/list": list_prompts,
    }


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _dump(value: Any) -> str:
    return json.dumps(to_json(value), ensure_ascii=False, indent=1)


def _cut(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    return (text[:MAX_TEXT] + f"\n... [cut: the result is {len(text):,} characters. Ask for less, e.g. "
            "anim2d_inspect with a narrower path or a depth.]")


def _text_result(text: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": _cut(text)}], "isError": is_error}


def _image_content(img: ImageResult) -> dict[str, Any]:
    return {"type": "image", "data": base64.b64encode(img.png).decode("ascii"), "mimeType": "image/png"}


def _outcome_result(outcome) -> dict[str, Any]:
    if not outcome.ok:
        return _text_result(f"Error in {outcome.command}: {outcome.error}", True)
    if isinstance(outcome.value, str):
        result = _text_result(outcome.value)
    else:
        result = _text_result(_dump(outcome.value))
    for img in outcome.images:
        result["content"].append(_image_content(img))
    return result
