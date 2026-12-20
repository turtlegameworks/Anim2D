# AI & automation

Anim2D can be driven by AI assistants (Claude, ChatGPT / Codex, Gemini, Cursor, VS Code Copilot, Windsurf and
any other [MCP](https://modelcontextprotocol.io) client), by scripts, and from the command line. Everything you
can do by hand (rigging, meshes, weights, animating, easing, FX, optimizing, exporting) is a command, and every
command is documented by Anim2D itself, so an assistant can look things up as it works.

## How it works

When Anim2D starts, it runs a small MCP server on your own computer at `http://127.0.0.1:47821/mcp`. Only
programs on this computer can reach it: other machines and web pages are refused. Changes an assistant makes
land in the open project like your own edits: they show up live, and **Ctrl+Z** undoes them (a batch of steps
is one undo step).

The status bar shows **AI ●** while the server is on. It briefly shows the command an assistant just ran.
Click it to open the settings.

## Settings

**Settings → AI & Automation**:

| Setting | What it does |
| --- | --- |
| Let AI assistants and scripts control Anim2D | Turns the server on or off. It is on by default |
| Port | 47821 by default (47822 for dev builds). Change it if another program uses that port; **Default** puts it back. Changes apply right away |
| Allow Python scripts | Lets assistants run Python inside Anim2D (the `anim2d_python` tool). Off by default: only turn it on for assistants you trust |
| Connect an assistant | Pick your assistant to get the exact setup to paste, with a **Copy** button |

## Connecting an assistant

Open **Settings → AI & Automation**, pick your assistant and copy the snippet. For example, Claude Code:

```bash
claude mcp add --transport http anim2d http://127.0.0.1:47821/mcp
```

Assistants that only start servers as programs (stdio) use the command line tool instead:

```json
{"mcpServers": {"anim2d": {"command": "C:\\Users\\you\\AppData\\Local\\Programs\\Anim2D\\anim2d-cli.exe",
                           "args": ["mcp"]}}}
```

`anim2d-cli config <assistant>` prints the same snippets: `claude-code`, `claude-desktop`, `codex`, `cursor`,
`vscode`, `gemini`, `windsurf`, `stdio` or `http`.

If Anim2D isn't open, `anim2d-cli` starts a hidden copy (no window) and uses it.

## Tools

The server keeps a short, generic tool list, so assistants spend little of their context on it:

| Tool | What it does |
| --- | --- |
| `anim2d_help` | Documentation: an overview, any command, a group of commands, or a topic (rigging, animating, keys, meshes, export, fx, batch) |
| `anim2d_inspect` | The project outline, or any part of its data by path, such as `bones/arm` or `animations/walk` |
| `anim2d_run` | Runs one command with JSON arguments |
| `anim2d_batch` | Runs a list of commands as one undo step; stops and rolls back if one fails |
| `anim2d_view` | Renders the pose (any animation, any time) as an image, so the assistant can look at its work |
| `anim2d_python` | Runs Python inside Anim2D, only when **Allow Python scripts** is on |

There are about 220 commands, such as `add_bone`, `set_key`, `anim.ease`, `mesh.optimize`, `fx.insert` and
`export.media`. `anim2d_help` with `commands` lists them all, and a misspelled name suggests the right one.

The documentation is also available as resources (`anim2d://docs/...`) and at
`http://127.0.0.1:47821/llms.txt`.

## Command line

`anim2d-cli` (installed next to Anim2D) runs the same commands from a terminal or script:

```bash
anim2d-cli status
anim2d-cli help rigging
anim2d-cli run add_bone parent=root name=arm y=100 length=60
anim2d-cli run project.open path=hero.anim2d
anim2d-cli batch steps.json
anim2d-cli view --animation walk --time 0.5 --out pose.png
anim2d-cli --json inspect bones/arm
anim2d-cli repl
```

`--new` runs the command in a hidden Anim2D of its own with a fresh project, stopped when the command ends,
instead of the Anim2D you have open. It starts the Anim2D program installed next to anim2d-cli; set the
`ANIM2D_PROGRAM` environment variable to the path of another Anim2D program to start that one. Image results never replace an existing file unless you add `--overwrite`.
`--json` prints machine-readable output. The exit code is 0 on success, 1 when a command fails and 2 when
Anim2D can't be reached. `anim2d-cli skill` prints a `SKILL.md` for agents that use skills.

## Safety

* The server listens on `127.0.0.1` only and refuses requests from other hosts and from web pages
  (DNS rebinding protection).
* Assistants can't run arbitrary code unless you turn on **Allow Python scripts**.
* An assistant can't open or create a project over unsaved changes unless it asks to discard them.
* Commands never replace an existing file (Save As over another project, a copy, an atlas, a Unity export, PSD
  layer images) unless they pass `overwrite`. Saving the open project to its own file needs nothing.
* A batch that writes files can't be atomic (files can't be rolled back): such commands run on their own or in
  a batch with `atomic` off.
* Turn the server off at any time in **Settings → AI & Automation**.
