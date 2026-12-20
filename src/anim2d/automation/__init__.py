"""Automation: drive Anim2D from AI assistants and scripts, through MCP or the command line.

    registry   every command (Document methods, editor tools, export, FX) with a JSON schema built
               from its Python signature
    session    what the commands act on: the open editor window, or a headless document
    mcp        the Model Context Protocol (JSON-RPC) handler; transport-agnostic
    server     the local HTTP endpoint (Streamable HTTP MCP at /mcp, docs at / and /llms.txt)
    client     a standard-library client for that endpoint (CLI, stdio bridge)
    cli        anim2d-cli: help, run, batch, view, mcp (stdio), serve (headless), config
    docs       the built-in documentation that help, /llms.txt and the MCP resources serve

The editor starts the server on launch when Settings > AI & Automation has it on (the default),
on 127.0.0.1 only. client and cli import no Qt, so the small console program that bridges stdio
MCP clients to the app stays small.
"""

DEFAULT_PORT = 47821  # registered range, below the dynamic ports Windows and macOS hand out
DEV_PORT = 47822  # test builds (tools/dev_build.py), so one can run next to an installed Anim2D
SERVER_NAME = "anim2d"
