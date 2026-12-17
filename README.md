# sshx-mcp

> 简体中文 | [English](README_EN.md)

[![Gitee](https://img.shields.io/badge/Gitee-sshx--mcp-orange?style=flat-square)](https://gitee.com/125765308/sshx-mcp) [![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue?style=flat-square)](https://www.python.org/)

**让 AI 安心、简单地用 SSH。** 一个后端、三个入口（CLI / MCP / HTTP），把 SSH 连接的凭据管理、持久会话、批量编排、超时与编码问题一次解决。

**仓库地址**：https://gitee.com/125765308/sshx-mcp.git

**Topics**：`ssh` `mcp` `mcp-server` `paramiko` `ai-agents` `remote-execution` `devops` `python` `automation` `ssh-client` `llm-tools`

> **命名说明**：项目名 `sshx-mcp`，命令名沿用 `sshx`（如 `python sshx.py exec ...`）、模块名 `sshx.py`、环境变量前缀 `SSHX_*`。仓库里这些标识符是代码接口，保持稳定不随项目名变动。MCP 配置里的 server 别名可自定义，文档示例用 `sshx-mcp`。

用纯 Python（paramiko）实现，不依赖 `ssh.exe`、`plink`、`puttygen`。给 WorkBuddy / Claude Code / Cursor 挂 MCP 即用；给豆包桌面端 / 网页版 AI 走 HTTP；自己用就双击 bat 或命令行。

---

## 为什么做这个

让 AI 帮你操作远程服务器时，通常会撞上五堵墙：

| 痛点 | 常见表现 | sshx 的解法 |
|---|---|---|
| **凭据明文** | 密码写进命令行、进程列表可见；密钥内容塞进配置 | 密码从 `pwfile` 读、不进 argv；密钥只写文件路径 |
| **无持久会话** | 每次命令重连，`cd` / `export` 全丢 | 长驻 shell + 唯一 marker 判定结束，cwd/env 跨命令保持 |
| **批量编排差** | N 台机器要手写循环，退出码汇总靠肉眼 | 线程池并发，按退出码自动分成功/失败 |
| **卡死与乱码** | 网络异常挂死、Windows 中文输出乱码 | 超时控制 + 强制 UTF-8 解码 |
| **AI 不懂参数** | 每个 AI 都要重新教命令格式 | MCP 工具自带 schema，AI 看描述就会用 |

底层选 paramiko 是实测结论：`ssh.exe` 在部分 MCP 子进程环境里会启动即失败（exit 255），plink 读不了 OpenSSH 新格式 ed25519 私钥。paramiko 是纯 Python，绕开这两类问题。

---

## 适合谁

- 用 AI 管服务器、又不敢把生产机写权限直接交出去的人
- 被 plink 凭据明文 / 会话不持久 / 批量编排折磨的运维
- 想给自家 AI Agent 加一个可靠 SSH 能力的开发者

---

## 特性

- 三种入口共用一份核心，改一处三端同步
- 密钥 / 密码 / hostkey 校验全支持
- `readOnly` 主机护栏：生产机默认拦截写操作，防 AI 误删
- 结构化输出：CLI 支持 `--json`，MCP / HTTP 原生 JSON
- 跨平台：Windows / Linux / macOS 均可运行

---

## 安装

需要 Python 3.10+。

```bash
# 核心（CLI 必需）
pip install paramiko

# 要用 MCP 入口
pip install mcp

# 要用 HTTP 入口
pip install fastapi uvicorn

# 或者一次装齐
pip install -r requirements.txt
```

无需编译、无需系统 SSH 客户端。

---

## 快速开始（3 步）

### 1. 配置主机

```bash
copy hosts.example.json hosts.json
```

编辑 `hosts.json`，填你的主机。三种认证示例：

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

密码认证（密码放文件，不写配置）：

```json
"auth": { "type": "password", "pwfile": "secrets/myserver.pwd" }
```

然后在 `secrets/myserver.pwd` 里写密码（单行）。该文件已被 `.gitignore` 排除。

### 2. 测连通

```bash
python sshx.py probe
```

### 3. 用起来

```bash
python sshx.py exec myserver "hostname && uptime"
```

---

## 三种入口

### A. 命令行（CLI）

```bash
# 单台执行
python sshx.py exec myserver "df -h"

# 持久会话：多条命令共享 cwd/env
python sshx.py session myserver "cd /tmp" "pwd" "export X=1" "echo $X"

# 批量并发（3 台，并发数 3）
python sshx.py batch s1,s2,s3 "uptime" -j 3

# 传文件
python sshx.py put myserver ./local.py /tmp/remote.py
python sshx.py get myserver /var/log/app.log ./app.log

# 连通性自检
python sshx.py probe

# 列出主机
python sshx.py list

# 机器可读输出
python sshx.py --json exec myserver hostname
```

### B. MCP Server（给 AI 客户端）

在客户端的 MCP 配置（如 `mcp.json`）里加：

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

注册 6 个工具，AI 看描述就会用：

| 工具 | 作用 |
|---|---|
| `list_hosts` | 列出可用主机与标签 |
| `exec_cmd` | 单台执行命令，返回结构化结果 |
| `session` | 持久会话执行多条命令 |
| `batch` | 多主机并发执行 |
| `probe` | 连通性自检 |
| `transfer` | SFTP 上传/下载 |

### C. HTTP API（给不支持 MCP 的 AI / curl）

只绑本机、Bearer token 鉴权。token 从环境变量读，不写死在代码里。

```bash
set SSHX_HTTP_TOKEN=your_token        # Windows
export SSHX_HTTP_TOKEN=your_token     # Linux/macOS
python sshx_http.py --port 8765
```

```bash
# 列主机
curl -H "Authorization: Bearer your_token" http://127.0.0.1:8765/hosts

# 执行命令
curl -H "Authorization: Bearer your_token" -X POST http://127.0.0.1:8765/exec \
  -H "Content-Type: application/json" \
  -d '{"host":"myserver","command":"hostname"}'

# 批量 / 会话 / 传文件：POST /batch、/session、/transfer
```

要给局域网其他 AI 用才加 `--host 0.0.0.0`，**务必设 token，别公网裸奔**。

---

## 安全设计

工具越强，越要把边界说清楚。

1. **凭据不落库**：`hosts.json`、`secrets/*.pwd`、私钥都在 `.gitignore` 里。仓库里只有 `hosts.example.json` 模板。
2. **密码不进 argv**：`pwfile` 从文件读，命令行和进程列表看不到。
3. **hostkey 校验**：`hostkey` 填真实指纹（`SHA256:xxx`）后，每次连接比对，不符直接拒绝——防中间人。留空则首次自动接受（仅适合内网可信主机）。
4. **readOnly 护栏**：生产机设 `"readOnly": true`，`rm` / `dd` / `chmod` / `sed -i` / 重定向写文件等被拦截。AI 即使抽风也删不掉生产库。确需写入要显式 `force=true`。
5. **不承诺是沙箱**：护栏是正则匹配，防误操作够用，防不了蓄意绕过。生产写操作仍需人工确认。

> 建议：给 AI 用的主机（尤其生产）一律 `readOnly: true`。等它证明可靠了，再对非生产机放开。

---

## 配置项速查

`hosts.json` 每台主机的字段：

| 字段 | 说明 |
|---|---|
| `host` / `port` | 目标地址与 SSH 端口 |
| `user` | 登录用户 |
| `auth.type` | `key`（密钥）或 `password`（密码文件） |
| `auth.keyfile` | 私钥路径（key 类型） |
| `auth.pwfile` | 密码文件路径（password 类型，相对项目目录） |
| `auth.passphrase` | 可选，密钥口令，支持 `env:变量名` 从环境变量读 |
| `hostkey` | 可选，`SHA256:xxx` 指纹，填了就强校验；留空首连自动接受 |
| `defaultCwd` | 默认工作目录（说明用） |
| `readOnly` | `true` 拦截写操作 |
| `tags` | 标签，方便 AI 识别用途 |

---

## 环境变量

| 变量 | 作用 |
|---|---|
| `SSHX_HOSTS_FILE` | 覆盖主机清单路径，可把真实配置放仓库外 |
| `SSHX_HTTP_TOKEN` | HTTP 服务的 Bearer token，未设置则服务拒绝启动 |

---

## 排障

| 现象 | 原因与处理 |
|---|---|
| `主机清单不存在` | 复制 `hosts.example.json` 为 `hosts.json`，或设 `SSHX_HOSTS_FILE` |
| `未知主机 'xxx'` | 先跑 `python sshx.py list` 看有哪些主机 |
| `密码文件不存在` | 在 `secrets/` 建对应 `.pwd`，单行写密码 |
| `无法加载私钥` | 检查 `keyfile` 路径；支持 Ed25519/RSA/ECDSA |
| `hostkey 不匹配` | 主机重装或真遇中间人。人工核实后更新清单，**别直接删校验** |
| `护栏拒绝写操作` | 生产机默认只读；确认授权后加 `force=true` |
| MCP 里命令没返回 | 确认 `pip install mcp`，且客户端正确配置了 python 路径 |

---

## 项目结构

```
sshx-mcp/
  sshx.py              # 核心唯一实现（六命令）
  sshx_mcp.py          # MCP Server 入口
  sshx_http.py         # HTTP Server 入口
  hosts.example.json   # 主机清单模板（可入库）
  hosts.json           # 你的真实清单（本地私有，勿入库）
  requirements.txt     # 依赖
  LICENSE              # MIT
  secrets/             # 密码文件目录（勿入库）
  *.bat                # Windows 双击脚本
```

---

## License

MIT —— 随便用，改了记得署名。

---

## 致谢

基于 paramiko 构建。MCP 协议由 Anthropic 的 Model Context Protocol 定义。
