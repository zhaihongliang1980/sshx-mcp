#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sshx_mcp.py —— sshx-mcp 的 MCP Server（stdio）

Git Bash / WorkBuddy / Claude Code / Cursor 等挂上即用，注册 6 个工具。
后端复用 sshx.py（paramiko），核心逻辑只有一份。

接入配置（mcp.json）：
{
  "mcpServers": {
    "sshx-mcp": {
      "command": "python",
      "args": ["C:/path/to/sshx-mcp/sshx_mcp.py"]
    }
  }
}
"""

import functools
import json

try:
    # mcp 2.x（FastMCP 更名为 MCPServer）
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

import sshx

mcp = _Server("sshx-mcp")


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _guard(fn):
    """把工具异常转成结构化 JSON，避免 AI 只收到 'Error executing tool'。"""
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            return _j({
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "hint": "先调用 list_hosts 确认主机名；未知主机/密码文件缺失/"
                        "密钥路径错误都会在这里说明。",
            })
    return wrapped


@mcp.tool()
@_guard
def list_hosts() -> str:
    """列出所有可用主机及其用途标签、是否只读。调用其他工具前先看这里。"""
    cfg = sshx.load_hosts()
    out = {
        name: {
            "target": sshx._host_repr(name, h),
            "readOnly": bool(h.get("readOnly")),
            "tags": h.get("tags", []),
        }
        for name, h in cfg["hosts"].items()
    }
    return _j(out)


@mcp.tool()
@_guard
def exec_cmd(host: str, command: str, timeout: int = 20, force: bool = False) -> str:
    """在单台主机执行一次命令，返回 stdout/stderr/退出码。

    请优先使用只读命令（hostname/uptime/df -h/cat/tail 等）。
    readOnly 标记的主机（生产机）会拦截写操作；确需写入必须显式 force=True，
    且要先得到用户明确授权。安全网关生产机严禁未经授权写入。
    """
    return _j(sshx.exec_cmd(host, command, timeout, force=force))


@mcp.tool()
@_guard
def session(host: str, commands: list[str], timeout: int = 20) -> str:
    """在同一持久 shell 里顺序执行多条命令，cwd/环境变量跨命令保持。

    适合需要先 cd 再操作、或依赖前面 export 变量的场景。逐条返回结果。
    """
    return _j(sshx.session_run(host, commands, timeout))


@mcp.tool()
@_guard
def batch(hosts: list[str], command: str, parallel: int = 5,
          timeout: int = 20, force: bool = False) -> str:
    """在多台主机并发执行同一命令，按成功/失败分组汇总。

    生产机（readOnly）默认拦截写操作，批量写务必先确认授权再 force=True。
    """
    return _j(sshx.batch_run(hosts, command, parallel, timeout, force=force))


@mcp.tool()
@_guard
def probe(hosts: list[str] | None = None, timeout: int = 10) -> str:
    """对所有（或指定）主机做只读连通性自检（hostname），返回在线状态与耗时。"""
    return _j(sshx.probe(hosts, timeout))


@mcp.tool()
@_guard
def transfer(host: str, direction: str, local_path: str, remote_path: str) -> str:
    """SFTP 传文件。direction='put' 本地->远端，'get' 远端->本地。

    readOnly 主机拒绝 put。路径用绝对路径；local_path 可含 %ENV% 变量。
    """
    return _j(sshx.transfer(host, direction, local_path, remote_path))


if __name__ == "__main__":
    mcp.run()
