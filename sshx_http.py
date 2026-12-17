#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sshx_http.py —— sshx-mcp 的 HTTP 入口（FastAPI）

给不支持 MCP 的 AI（豆包桌面端/网页版）或 curl 调用。
安全：仅绑 127.0.0.1；Bearer token 鉴权；token 由环境变量 SSHX_HTTP_TOKEN 提供，
不写死在代码里。启动前必须设置 token。

启动：
  set SSHX_HTTP_TOKEN=<你的token>
  python sshx_http.py --port 8765

调用：
  curl -H "Authorization: Bearer <token>" http://127.0.0.1:8765/hosts
  curl -H "Authorization: Bearer <token>" -X POST http://127.0.0.1:8765/exec \
       -H "Content-Type: application/json" \
       -d '{"host":"farm158","command":"hostname"}'
"""

import os

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

import sshx

app = FastAPI(title="sshx-mcp HTTP API", version="1.0")


def _check_auth(request: Request) -> None:
    expected = os.environ.get("SSHX_HTTP_TOKEN")
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="服务端未设置 SSHX_HTTP_TOKEN，拒绝启动鉴权。请设置环境变量后重启。",
        )
    header = request.headers.get("Authorization", "")
    if header != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="token 无效")


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error": f"{type(exc).__name__}: {exc}"},
    )


@app.get("/hosts", dependencies=[Depends(_check_auth)])
def hosts():
    """列出可用主机。"""
    cfg = sshx.load_hosts()
    return {
        name: {
            "target": sshx._host_repr(name, h),
            "readOnly": bool(h.get("readOnly")),
            "tags": h.get("tags", []),
        }
        for name, h in cfg["hosts"].items()
    }


@app.post("/exec", dependencies=[Depends(_check_auth)])
def exec_cmd(payload: dict):
    """单台执行。body: {host, command, timeout?, force?}"""
    host = payload.get("host")
    command = payload.get("command")
    if not host or not command:
        raise HTTPException(status_code=400, detail="需要 host 和 command")
    return sshx.exec_cmd(
        host, command,
        int(payload.get("timeout", 20)),
        force=bool(payload.get("force", False)),
    )


@app.post("/session", dependencies=[Depends(_check_auth)])
def session(payload: dict):
    """持久会话。body: {host, commands: [str], timeout?}"""
    host = payload.get("host")
    commands = payload.get("commands")
    if not host or not isinstance(commands, list):
        raise HTTPException(status_code=400, detail="需要 host 和 commands 数组")
    return sshx.session_run(host, commands, int(payload.get("timeout", 20)))


@app.post("/batch", dependencies=[Depends(_check_auth)])
def batch(payload: dict):
    """批量执行。body: {hosts: [str], command, parallel?, timeout?, force?}"""
    hosts_list = payload.get("hosts")
    command = payload.get("command")
    if not isinstance(hosts_list, list) or not command:
        raise HTTPException(status_code=400, detail="需要 hosts 数组和 command")
    return sshx.batch_run(
        hosts_list, command,
        int(payload.get("parallel", 5)),
        int(payload.get("timeout", 20)),
        force=bool(payload.get("force", False)),
    )


@app.post("/probe", dependencies=[Depends(_check_auth)])
def probe(payload: dict | None = None):
    """连通性自检。body 可选: {hosts?: [str], timeout?}"""
    payload = payload or {}
    return sshx.probe(payload.get("hosts") or None,
                      int(payload.get("timeout", 10)))


@app.post("/transfer", dependencies=[Depends(_check_auth)])
def transfer(payload: dict):
    """传文件。body: {host, direction, local_path, remote_path}"""
    host = payload.get("host")
    direction = payload.get("direction")
    local = payload.get("local_path")
    remote = payload.get("remote_path")
    if not all([host, direction, local, remote]):
        raise HTTPException(
            status_code=400,
            detail="需要 host, direction, local_path, remote_path",
        )
    return sshx.transfer(host, direction, local, remote)


if __name__ == "__main__":
    import argparse
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1",
                    help="默认只绑本机；如需局域网访问改为 0.0.0.0（务必设 token）")
    args = ap.parse_args()

    if not os.environ.get("SSHX_HTTP_TOKEN"):
        raise SystemExit(
            "未设置 SSHX_HTTP_TOKEN。请先设置环境变量再启动，例如：\n"
            "  set SSHX_HTTP_TOKEN=<你的token>\n"
            "（token 用占位符，勿用真实密码）"
        )
    uvicorn.run(app, host=args.host, port=args.port)
