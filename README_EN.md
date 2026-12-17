# sshx-mcp

[![GitHub](https://img.shields.io/badge/GitHub-sshx--mcp-black?style=flat-square&logo=github)](https://github.com/zhaihongliang1980/sshx-mcp) [![Gitee](https://img.shields.io/badge/Gitee-sshx--mcp-orange?style=flat-square)](https://gitee.com/125765308/sshx-mcp) [![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue?style=flat-square)](https://www.python.org/)

> [简体中文](README.md) | English

**Make SSH safe and simple for AI.** One backend, three entrypoints (CLI / MCP / HTTP) that solve credential handling, persistent sessions, batch orchestration, timeouts, and encoding in one place.

Built in pure Python (paramiko) — no `ssh.exe`, `plink`, or `puttygen` required. Drop it into WorkBuddy / Claude Code / Cursor as an MCP server; serve it over HTTP for desktop or web-based AI; or just use the CLI / double-click a bat file yourself.

**Repository**: https://github.com/zhaihongliang1980/sshx-mcp.git

**Topics**: `ssh` `mcp` `mcp-server` `paramiko` `ai-agents` `remote-execution` `devops` `python` `automation` `ssh-client` `llm-tools`

> **Naming**: the project is `sshx-mcp`, but the command stays `sshx` (e.g. `python sshx.py exec ...`), the module is `sshx.py`, and env vars use the `SSHX_*` prefix. These are stable code interfaces and do not change with the project name. The MCP server alias is configurable; docs use `sshx-mcp`.

---

## Why this exists

Letting an AI operate your remote servers usually means hitting five walls:

| Pain | Typical symptom | How sshx-mcp solves it |
|---|---|---|
| **Plaintext credentials** | Passwords in argv (visible in process lists); key contents pasted into config | Passwords read from a `pwfile`, never in argv; keys referenced by path only |
| **No persistent session** | Every command reconnects; `cd` / `export` are lost | Long-lived shell + unique marker to detect command end; cwd/env persist across commands |
| **Poor batch orchestration** | Hand-written loops for N hosts; exit codes eyeballed | Thread-pool concurrency, auto-grouped by exit code |
| **Hangs & mojibake** | Network stalls hang forever; Chinese output garbled on Windows | Timeout control + forced UTF-8 decoding |
| **AI doesn't know the args** | Every AI must be re-taught the command format | MCP tools ship with schemas; AI understands them from the description |

The choice of paramiko is an empirical conclusion: `ssh.exe` starts and instantly fails (exit 255) inside some MCP subprocess environments, and plink cannot read modern OpenSSH ed25519 private keys. Being pure Python, paramiko sidesteps both.

---

## Who is it for

- People who let AI manage servers but won't hand it raw write access to production
- Operators tired of plink's plaintext credentials / lost sessions / clumsy batching
- Developers who want to give their own AI agent a reliable SSH capability

---

## Features

- Three entrypoints share one core — change once, all three stay in sync
- Key / password / hostkey verification fully supported
- `readOnly` host guard: production hosts block write operations by default, preventing AI accidents
- Structured output: CLI supports `--json`; MCP / HTTP are native JSON
- Cross-platform: runs on Windows / Linux / macOS

---

## Installation

Requires Python 3.10+.

```bash
# Core (CLI only)
pip install paramiko

# For the MCP entrypoint
pip install mcp

# For the HTTP entrypoint
pip install fastapi uvicorn

# Or install everything
pip install -r requirements.txt
```

No compilation, no system SSH client needed.

---

## Quick start (3 steps)

### 1. Configure hosts

```bash
copy hosts.example.json hosts.json      # Windows
cp hosts.example.json hosts.json        # Linux / macOS
```

Edit `hosts.json` with your hosts. Three auth examples:

```json
{
  "defaults": { "timeout": 20, "port": 22 },
  "hosts": {
    "myserver": {
      "host": "192.0.2.11",
      "port": 22,
      "user": "deploy",
      "auth": { "type": "key", "keyfile": "~/.ssh/id_ed25519" },
      "hostkey": "",
      "readOnly": false,
      "tags": ["web"]
    }
  }
}
```

Password auth (password in a file, not in config):

```json
"auth": { "type": "password", "pwfile": "secrets/myserver.pwd" }
```

Then write the password (single line) in `secrets/myserver.pwd`. That file is excluded by `.gitignore`.

### 2. Test connectivity

```bash
python sshx.py probe
```

### 3. Use it

```bash
python sshx.py exec myserver "hostname && uptime"
```

---

## Three entrypoints

### A. CLI

```bash
# Single host
python sshx.py exec myserver "df -h"

# Persistent session: multiple commands share cwd/env
python sshx.py session myserver "cd /tmp" "pwd" "export X=1" "echo $X"

# Batch (3 hosts, concurrency 3)
python sshx.py batch s1,s2,s3 "uptime" -j 3

# Transfer files
python sshx.py put myserver ./local.py /tmp/remote.py
python sshx.py get myserver /var/log/app.log ./app.log

# Connectivity check
python sshx.py probe

# List hosts
python sshx.py list

# Machine-readable output
python sshx.py --json exec myserver hostname
```

### B. MCP Server (for AI clients)

Add to your client's MCP config (e.g. `mcp.json`):

```json
{
  "mcpServers": {
    "sshx-mcp": {
      "command": "python",
      "args": ["C:/path/to/sshx-mcp/sshx_mcp.py"]
    }
  }
}
```

Six tools are registered — the AI understands them from the descriptions:

| Tool | Purpose |
|---|---|
| `list_hosts` | List available hosts, tags, and read-only status |
| `exec_cmd` | Run one command on a host, return structured results |
| `session` | Run multiple commands in one persistent shell |
| `batch` | Run one command across hosts concurrently |
| `probe` | Read-only connectivity check |
| `transfer` | SFTP upload / download |

### C. HTTP API (for AI without MCP support / curl)

Binds to localhost only, Bearer-token authenticated. The token is read from an environment variable, never hardcoded.

```bash
set SSHX_HTTP_TOKEN=your_token        # Windows
export SSHX_HTTP_TOKEN=your_token     # Linux/macOS
python sshx_http.py --port 8765
```

```bash
# List hosts
curl -H "Authorization: Bearer your_token" http://127.0.0.1:8765/hosts

# Run a command
curl -H "Authorization: Bearer your_token" -X POST http://127.0.0.1:8765/exec \
  -H "Content-Type: application/json" \
  -d '{"host":"myserver","command":"hostname"}'

# Batch / session / transfer: POST /batch, /session, /transfer
```

Only add `--host 0.0.0.0` if you need other machines on the LAN to reach it — **always set a token; never expose it to the public internet**.

---

## Security design

The more powerful the tool, the clearer the boundaries.

1. **No credentials in the repo**: `hosts.json`, `secrets/*.pwd`, and private keys are all in `.gitignore`. The repo ships only the `hosts.example.json` template.
2. **No password in argv**: `pwfile` reads from a file; invisible in the command line and process list.
3. **hostkey verification**: once you set a real fingerprint (`SHA256:xxx`), every connection is checked and mismatches are rejected — man-in-the-middle protection. Leaving it empty auto-accepts on first connect (only for trusted internal hosts).
4. **readOnly guard**: set `"readOnly": true` on production hosts; `rm` / `dd` / `chmod` / `sed -i` / redirect writes are blocked. Even a malfunctioning AI cannot delete your production DB. Explicit `force=true` is required for a real write.
5. **Not a sandbox**: the guard is regex-based — enough to stop accidents, not a deliberate bypass. Production writes still need human confirmation.

> Recommendation: set `readOnly: true` on every host the AI touches (especially production). Loosen it on non-production hosts only after it has proven reliable.

---

## Config reference

Fields for each host in `hosts.json`:

| Field | Meaning |
|---|---|
| `host` / `port` | Target address and SSH port |
| `user` | Login user |
| `auth.type` | `key` (private key) or `password` (password file) |
| `auth.keyfile` | Private key path (key type) |
| `auth.pwfile` | Password file path (password type, relative to project dir) |
| `auth.passphrase` | Optional key passphrase; supports `env:VARIABLE` to read from env |
| `hostkey` | Optional `SHA256:xxx` fingerprint; set to enforce, empty to auto-accept first connect |
| `defaultCwd` | Default working directory (informational) |
| `readOnly` | `true` blocks write operations |
| `tags` | Tags so the AI can identify a host's purpose |

---

## Environment variables

| Variable | Purpose |
|---|---|
| `SSHX_HOSTS_FILE` | Override hosts file path; keep real config outside the repo |
| `SSHX_HTTP_TOKEN` | Bearer token for the HTTP service; the service refuses to start if unset |

---

## Troubleshooting

| Symptom | Cause & fix |
|---|---|
| `hosts file not found` | Copy `hosts.example.json` to `hosts.json`, or set `SSHX_HOSTS_FILE` |
| `Unknown host 'xxx'` | Run `python sshx.py list` to see available hosts |
| `password file not found` | Create the matching `.pwd` in `secrets/` with the password on one line |
| `cannot load private key` | Check the `keyfile` path; supports Ed25519/RSA/ECDSA |
| `hostkey mismatch` | Host was rebuilt, or a real man-in-the-middle. Verify manually and update the config — **don't just remove the check** |
| `guard blocked a write` | Production hosts are read-only by default; add `force=true` after confirming authorization |
| MCP command returns nothing | Ensure `pip install mcp` and that the client has the correct python path configured |

---

## Project structure

```
sshx-mcp/
  sshx.py              # Core, single implementation (six commands)
  sshx_mcp.py          # MCP Server entrypoint
  sshx_http.py         # HTTP Server entrypoint
  README.md            # 简体中文文档
  README_EN.md         # English docs
  hosts.example.json   # Hosts template (safe to commit)
  hosts.json           # Your real config (local private, never commit)
  requirements.txt     # Dependencies
  LICENSE              # MIT
  secrets/             # Password files (never commit)
  *.bat                # Windows double-click scripts
```

---

## License

MIT — use it freely; if you modify it, keep the attribution.

---

## Acknowledgments

Built on paramiko. The MCP protocol is defined by Anthropic's Model Context Protocol.
