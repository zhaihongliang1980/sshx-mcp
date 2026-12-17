#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sshx.py —— SSH 统一封装核心（paramiko 后端）

单一实现，CLI / MCP / HTTP 三个入口共用本模块。

设计原则：
  1. 后端只用 paramiko（纯 Python）——实测 plink 0.85 读不了 OpenSSH ed25519
     私钥、ssh.exe 在 MCP 子进程里会 255，paramiko 无此问题。
  2. 密码不明文：从 pwfile 读取，不进 argv；密钥走文件路径引用。
  3. 持久会话：invoke_shell + 唯一 marker 判定命令结束，cwd/env 跨命令保持。
  4. 批量：ThreadPoolExecutor 并发，按退出码汇总。
  5. 编码：输出强制 UTF-8 解码（errors=replace），杜绝 Windows 乱码。
  6. 只读护栏：hosts.json 标 readOnly 的主机拦截写操作，防误伤生产。

依赖：pip install paramiko
用法见 README.md。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as _dt
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

try:
    import paramiko
    import logging as _logging

    # paramiko 默认把 Connected/Authentication 写到 stderr，静默掉以免刷屏。
    # 走 stderr 不会污染 MCP 的 stdio 协议流，但 HTTP 服务日志会很难看。
    _logging.getLogger("paramiko").setLevel(_logging.WARNING)
except ImportError:
    sys.stderr.write(
        "缺少依赖 paramiko。请执行: python -m pip install paramiko\n"
    )
    raise

BASE_DIR = Path(__file__).resolve().parent
# 配置查找顺序：环境变量 SSHX_HOSTS_FILE > 项目内 hosts.json（本地私有，勿入库）
# 这样真实主机清单可放仓库外，开源仓库只提交 hosts.example.json 模板。
HOSTS_FILE = Path(
    os.environ.get("SSHX_HOSTS_FILE") or (BASE_DIR / "hosts.json")
)

# ---------- 高危命令护栏 ----------
# readOnly 主机上命中这些模式的命令会被拒绝。仅做防护，不追求完备沙箱。
_WRITE_PATTERNS = [
    r"\b(rm|rmdir|unlink|shred)\b",
    r"\b(mv|cp|install|dd|tee)\b",
    r"\b(sed\s+-i|perl\s+-pi|awk.*>\s*)",
    r"\b(chmod|chown|chgrp)\b",
    r"\b(mkdir|touch|truncate)\b",
    r"\b(systemctl|service)\s+(stop|restart|disable|mask)",
    r"\b(kill|pkill|killall)\b",
    r"\b(apt|apt-get|yum|dnf|pip|npm)\s+(install|remove|uninstall|update|upgrade)",
    r"\b(reboot|shutdown|halt|poweroff)\b",
    r"\b(mysql|psql|redis-cli).*\b(delete|drop|update|insert|truncate)\b",
    r">\s*/?[^|\s]",              # 输出重定向到文件
    r"\b(curl|wget).*\|\s*(ba)?sh",  # 管道执行远程脚本
]
_WRITE_RE = re.compile("|".join(_WRITE_PATTERNS), re.IGNORECASE)


def is_write_command(cmd: str) -> bool:
    return bool(_WRITE_RE.search(cmd or ""))


# ---------- 配置加载 ----------
def load_hosts(path: Path | str | None = None) -> dict[str, Any]:
    p = Path(os.path.expandvars(str(path))) if path else HOSTS_FILE
    if not p.exists():
        raise FileNotFoundError(
            f"主机清单不存在: {p}\n"
            "首次使用请复制模板: "
            f"copy \"{BASE_DIR / 'hosts.example.json'}\" \"{BASE_DIR / 'hosts.json'}\" "
            "然后按你的主机填写；或用环境变量 SSHX_HOSTS_FILE 指向已有清单。"
        )
    with p.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    if "hosts" not in cfg or not isinstance(cfg["hosts"], dict):
        raise ValueError("hosts.json 缺少 'hosts' 对象")
    return cfg


def resolve_host(host: str, cfg: dict[str, Any]) -> dict[str, Any]:
    hosts = cfg["hosts"]
    if host not in hosts:
        raise KeyError(f"未知主机 '{host}'。可用: {', '.join(sorted(hosts))}")
    return hosts[host]


def _host_repr(host: str, h: dict[str, Any]) -> str:
    return f"{h.get('user', '?')}@{h.get('host', '?')}:{h.get('port', 22)}"


# ---------- 连接 ----------
def _fingerprint_of(key) -> str:
    """paramiko 公钥指纹 -> OpenSSH 风格 SHA256:xxx"""
    import base64
    import hashlib
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _build_auth(h: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """组装 paramiko.connect 的认证参数。密码/密钥内容不落地、不进 argv。"""
    auth = h.get("auth", {})
    atype = auth.get("type", "key")
    kw: dict[str, Any] = {
        "allow_agent": False,
        "look_for_keys": False,
    }
    if atype == "password":
        pwfile = auth.get("pwfile")
        if not pwfile:
            raise ValueError(f"主机 {h.get('host')} auth.type=password 但缺 pwfile")
        pwpath = Path(pwfile)
        if not pwpath.is_absolute():
            pwpath = BASE_DIR / pwpath
        if not pwpath.exists():
            raise FileNotFoundError(
                f"密码文件不存在: {pwpath}（请创建并填入密码，文件勿入库）"
            )
        kw["password"] = pwpath.read_text(encoding="utf-8").strip()
    elif atype == "key":
        keyfile = auth.get("keyfile")
        if not keyfile:
            raise ValueError(f"主机 {h.get('host')} auth.type=key 但缺 keyfile")
        kp = Path(os.path.expandvars(keyfile))
        if not kp.is_absolute():
            kp = BASE_DIR / kp
        if not kp.exists():
            raise FileNotFoundError(f"私钥文件不存在: {kp}")
        passphrase = auth.get("passphrase")  # 可选：从环境变量展开
        if passphrase and passphrase.startswith("env:"):
            passphrase = os.environ.get(passphrase[4:]) or None
        kw["pkey"] = _load_key(kp, passphrase)
    else:
        raise ValueError(f"不支持的认证类型: {atype}")
    return kw


def _load_key(path: Path, passphrase: str | None = None):
    """依次尝试常见私钥格式（ed25519/rsa/ecdsa）。"""
    loaders = [
        ("Ed25519", paramiko.Ed25519Key),
        ("RSA", paramiko.RSAKey),
        ("ECDSA", paramiko.ECDSAKey),
    ]
    last: Exception | None = None
    for name, cls in loaders:
        try:
            if passphrase:
                return cls.from_private_key_file(str(path), password=passphrase)
            return cls.from_private_key_file(str(path))
        except Exception as e:  # noqa: BLE001 - 逐个格式尝试
            last = e
    raise ValueError(f"无法加载私钥 {path}（已试 Ed25519/RSA/ECDSA）: {last}")


def connect(host: str, cfg: dict[str, Any] | None = None,
            timeout: int | None = None) -> paramiko.SSHClient:
    """建立连接并校验 hostkey 指纹（清单里配了才校验）。"""
    cfg = cfg or load_hosts()
    h = resolve_host(host, cfg)
    kw = _build_auth(h, cfg)
    client = paramiko.SSHClient()
    # 默认 AutoAddPolicy：首次连接需清单里不配 hostkey；生产机应填 hostkey 固化。
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=h["host"],
            port=int(h.get("port", 22)),
            username=h["user"],
            timeout=timeout or int(cfg.get("defaults", {}).get("timeout", 20)),
            **kw,
        )
    except Exception:
        client.close()
        raise

    expected = h.get("hostkey")
    if expected:
        remote_key = client.get_transport().get_remote_server_key()
        actual = _fingerprint_of(remote_key)
        if actual != expected.strip():
            client.close()
            raise SecurityError(
                f"hostkey 不匹配 {host}: 期望 {expected}, 实际 {actual}。"
                "可能遭遇中间人攻击或主机重装，请人工核实后再更新清单。"
            )
    return client


class SecurityError(Exception):
    pass


# ---------- 执行：一次性 ----------
def _run(client: paramiko.SSHClient, cmd: str, timeout: int) -> dict[str, Any]:
    started = time.time()
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    return {
        "ok": rc == 0,
        "exit_code": rc,
        "stdout": out,
        "stderr": err,
        "elapsed": round(time.time() - started, 3),
    }


def exec_cmd(host: str, cmd: str, timeout: int = 20,
             cfg: dict[str, Any] | None = None,
             force: bool = False) -> dict[str, Any]:
    """单台一次性执行。readOnly 主机拦截写操作（force=True 可覆盖）。"""
    cfg = cfg or load_hosts()
    h = resolve_host(host, cfg)
    if h.get("readOnly") and is_write_command(cmd) and not force:
        return {
            "ok": False, "exit_code": -1, "stdout": "",
            "stderr": f"[护栏] 主机 '{host}' 标记为 readOnly，已拒绝写操作。确需执行请显式 force。",
            "host": host, "target": _host_repr(host, h), "elapsed": 0,
        }
    client = connect(host, cfg, timeout=timeout)
    try:
        res = _run(client, cmd, timeout)
    finally:
        client.close()
    res["host"] = host
    res["target"] = _host_repr(host, h)
    return res


# ---------- 执行：持久会话 ----------
class Session:
    """长驻交互 shell，cwd/env 跨命令保持。marker 判定命令结束。"""

    def __init__(self, host: str, cfg: dict[str, Any] | None = None,
                 timeout: int = 20):
        self.cfg = cfg or load_hosts()
        self.host = host
        self.h = resolve_host(host, self.cfg)
        self.timeout = timeout
        self.client = connect(host, self.cfg, timeout=timeout)
        self.chan = self.client.invoke_shell()
        self.chan.settimeout(timeout)
        # 吃掉初始 banner / prompt
        time.sleep(0.4)
        self._drain()
        # 关闭回显 + 清空提示符 + 关掉 bracketed-paste（避免 \x1b[?2004h/l 污染输出）
        self.chan.send(
            "stty -echo 2>/dev/null; export PS1=''; "
            "bind 'set enable-bracketed-paste off' 2>/dev/null\n"
        )
        time.sleep(0.3)
        self._drain()

    def _drain(self) -> str:
        buf = ""
        while self.chan.recv_ready():
            try:
                buf += self.chan.recv(65536).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                break
        return buf

    def run(self, cmd: str) -> dict[str, Any]:
        if self.h.get("readOnly") and is_write_command(cmd):
            return {
                "ok": False, "exit_code": -1, "stdout": "",
                "stderr": "[护栏] readOnly 主机拒绝写操作。", "elapsed": 0,
            }
        marker = f"__SSHX_DONE_{uuid.uuid4().hex}__"
        started = time.time()
        # 用 printf 输出 marker + 退出码；stty -echo 减少回显干扰
        self.chan.send(cmd + "\n")
        self.chan.send(f"printf '{marker}:%s\\n' $?\n")
        collected = ""
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if self.chan.recv_ready():
                collected += self.chan.recv(65536).decode("utf-8", "replace")
                if marker in collected:
                    break
            time.sleep(0.05)
        else:
            return {
                "ok": False, "exit_code": -1, "stdout": collected,
                "stderr": "[超时] 等待 marker 超时，命令可能仍在执行。",
                "elapsed": round(time.time() - started, 3),
            }
        # 提取 marker 前的输出与退出码
        head, _, tail = collected.rpartition(marker)
        m = re.search(r":(\d+)", tail)
        rc = int(m.group(1)) if m else 0
        # 兜底：剥离残留的 ANSI/控制序列（bracketed-paste、颜色等），AI 只读纯文本
        head = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", head)
        lines = [ln for ln in head.splitlines() if ln.strip()]
        return {
            "ok": rc == 0,
            "exit_code": rc,
            "stdout": "\n".join(lines).strip() + "\n" if lines else "",
            "stderr": "",
            "elapsed": round(time.time() - started, 3),
        }

    def close(self) -> None:
        try:
            self.chan.close()
        finally:
            self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def session_run(host: str, commands: list[str], timeout: int = 20,
                cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """在同一持久会话里顺序执行多条命令（验证 cwd/env 保持）。"""
    results = []
    with Session(host, cfg, timeout) as s:
        for c in commands:
            results.append({"cmd": c, **s.run(c)})
    return {"host": host, "results": results}


# ---------- 批量 ----------
def batch_run(hosts: list[str], cmd: str, parallel: int = 5,
              timeout: int = 20, cfg: dict[str, Any] | None = None,
              force: bool = False) -> dict[str, Any]:
    """并发多主机执行，按成功/失败汇总。"""
    cfg = cfg or load_hosts()
    unknown = [h for h in hosts if h not in cfg["hosts"]]
    if unknown:
        raise KeyError(f"未知主机: {', '.join(unknown)}")
    out: dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, min(parallel, len(hosts)))
    ) as ex:
        futs = {
            ex.submit(exec_cmd, h, cmd, timeout, cfg, force): h for h in hosts
        }
        for fut in concurrent.futures.as_completed(futs):
            h = futs[fut]
            try:
                out[h] = fut.result()
            except Exception as e:  # noqa: BLE001
                out[h] = {
                    "ok": False, "exit_code": -999, "stdout": "",
                    "stderr": f"{type(e).__name__}: {e}",
                    "host": h, "elapsed": 0,
                }
    ok = [h for h, r in out.items() if r.get("ok")]
    fail = [h for h, r in out.items() if not r.get("ok")]
    return {
        "cmd": cmd, "total": len(hosts), "succeeded": ok, "failed": fail,
        "results": out,
    }


# ---------- 文件传输（SFTP） ----------
def transfer(host: str, direction: str, local: str, remote: str,
             cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """direction: 'put' 本地->远端, 'get' 远端->本地。"""
    cfg = cfg or load_hosts()
    h = resolve_host(host, cfg)
    if h.get("readOnly") and direction == "put":
        return {
            "ok": False,
            "stderr": f"[护栏] 主机 '{host}' 为 readOnly，拒绝上传。",
        }
    client = connect(host, cfg)
    try:
        sftp = client.open_sftp()
        if direction == "put":
            sftp.put(os.path.expandvars(local), remote)
            action = f"{local} -> {_host_repr(host, h)}:{remote}"
        elif direction == "get":
            sftp.get(remote, os.path.expandvars(local))
            action = f"{_host_repr(host, h)}:{remote} -> {local}"
        else:
            raise ValueError("direction 只能是 put 或 get")
        sftp.close()
        return {"ok": True, "action": action, "stdout": action, "stderr": ""}
    finally:
        client.close()


# ---------- 连通性自检 ----------
def probe(hosts: list[str] | None = None, timeout: int = 10,
          cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_hosts()
    targets = hosts or list(cfg["hosts"].keys())
    out: dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, min(10, len(targets)))
    ) as ex:
        futs = {ex.submit(exec_cmd, h, "hostname", timeout, cfg): h
                for h in targets}
        for fut in concurrent.futures.as_completed(futs):
            h = futs[fut]
            try:
                r = fut.result()
                out[h] = {
                    "ok": r["ok"],
                    "hostname": r["stdout"].strip().splitlines()[0]
                    if r["stdout"].strip() else "",
                    "elapsed": r["elapsed"],
                    "error": r["stderr"].strip() if not r["ok"] else "",
                }
            except Exception as e:  # noqa: BLE001
                out[h] = {"ok": False, "hostname": "", "elapsed": 0,
                          "error": f"{type(e).__name__}: {e}"}
    return {"checked": len(targets), "results": out}


# ---------- CLI ----------
def _fmt(res: dict[str, Any]) -> str:
    if "results" in res and isinstance(res["results"], dict):  # batch
        lines = [
            f"批量: {res['total']} 台 | 成功 {len(res['succeeded'])} "
            f"| 失败 {len(res['failed'])}",
            f"命令: {res['cmd']}",
        ]
        if res["failed"]:
            lines.append("失败主机: " + ", ".join(res["failed"]))
        for h, r in res["results"].items():
            tag = "OK " if r.get("ok") else "ERR"
            lines.append(f"\n[{tag}] {h} ({r.get('exit_code')}) {r.get('elapsed')}s")
            if r.get("stdout"):
                lines.append(r["stdout"].rstrip())
            if r.get("stderr"):
                lines.append("STDERR: " + r["stderr"].rstrip())
        return "\n".join(lines)
    if "results" in res and isinstance(res["results"], list):  # session
        lines = [f"会话: {res['host']}"]
        for r in res["results"]:
            lines.append(f"\n$ {r['cmd']}  [{r['exit_code']}]")
            if r.get("stdout"):
                lines.append(r["stdout"].rstrip())
            if r.get("stderr"):
                lines.append("STDERR: " + r["stderr"].rstrip())
        return "\n".join(lines)
    if "checked" in res:  # probe
        lines = [f"探测 {res['checked']} 台主机:"]
        for h, r in res["results"].items():
            mark = "OK " if r["ok"] else "ERR"
            detail = r["hostname"] if r["ok"] else r["error"]
            lines.append(f"  [{mark}] {h:12} {detail} ({r['elapsed']}s)")
        return "\n".join(lines)
    # exec / transfer
    parts = [f"[{res.get('host', '?')}] exit={res.get('exit_code', 0)} "
             f"elapsed={res.get('elapsed', 0)}s"]
    if res.get("stdout"):
        parts.append(res["stdout"].rstrip())
    if res.get("stderr"):
        parts.append("STDERR: " + res["stderr"].rstrip())
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="sshx", description="SSH 统一封装（paramiko 后端）"
    )
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_exec = sub.add_parser("exec", help="单台执行命令")
    p_exec.add_argument("host")
    p_exec.add_argument("command")
    p_exec.add_argument("--timeout", type=int, default=20)
    p_exec.add_argument("--force", action="store_true", help="覆盖 readOnly 护栏")

    p_sess = sub.add_parser("session", help="持久会话执行多条命令")
    p_sess.add_argument("host")
    p_sess.add_argument("commands", nargs="+", help="按顺序执行的多条命令")
    p_sess.add_argument("--timeout", type=int, default=20)

    p_batch = sub.add_parser("batch", help="多主机批量执行")
    p_batch.add_argument("hosts", help="逗号分隔的主机名")
    p_batch.add_argument("command")
    p_batch.add_argument("-j", "--parallel", type=int, default=5)
    p_batch.add_argument("--timeout", type=int, default=20)
    p_batch.add_argument("--force", action="store_true")

    p_put = sub.add_parser("put", help="上传本地文件到远端")
    p_put.add_argument("host")
    p_put.add_argument("local")
    p_put.add_argument("remote")

    p_get = sub.add_parser("get", help="下载远端文件到本地")
    p_get.add_argument("host")
    p_get.add_argument("remote")
    p_get.add_argument("local")

    p_probe = sub.add_parser("probe", help="连通性自检")
    p_probe.add_argument("hosts", nargs="*", help="不填则探测全部")
    p_probe.add_argument("--timeout", type=int, default=10)

    sub.add_parser("list", help="列出主机清单")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "exec":
            res = exec_cmd(args.host, args.command, args.timeout, force=args.force)
        elif args.cmd == "session":
            res = session_run(args.host, args.commands, args.timeout)
        elif args.cmd == "batch":
            res = batch_run(
                [h.strip() for h in args.hosts.split(",") if h.strip()],
                args.command, args.parallel, args.timeout, force=args.force,
            )
        elif args.cmd == "put":
            res = transfer(args.host, "put", args.local, args.remote)
        elif args.cmd == "get":
            res = transfer(args.host, "get", args.remote, args.local)
        elif args.cmd == "probe":
            res = probe(args.hosts or None, args.timeout)
        elif args.cmd == "list":
            cfg = load_hosts()
            res = {
                "hosts": {
                    name: {
                        "target": _host_repr(name, h),
                        "readOnly": bool(h.get("readOnly")),
                        "auth": h.get("auth", {}).get("type"),
                        "tags": h.get("tags", []),
                    }
                    for name, h in cfg["hosts"].items()
                }
            }
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return 0
            for name, info in res["hosts"].items():
                ro = " [readOnly]" if info["readOnly"] else ""
                print(f"  {name:12} {info['target']:32} "
                      f"auth={info['auth']}{ro}")
            return 0
        else:
            ap.error("未知子命令")
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            sys.stderr.write(res["error"] + "\n")
        return 2

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_fmt(res))
    # exec/batch/transfer 用 ok 判定；probe/session 逐项判定
    if isinstance(res, dict) and res.get("ok") is False:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
