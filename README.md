# codex-bailian-proxy

将阿里云百炼 (Bailian) Coding 套餐的 Chat Completions API 桥接为 Codex 所需的 Responses API，一键本地代理。

## 一键安装

```bash
curl -fsSL https://raw.githubusercontent.com/creeveliu/codex-bailian-proxy/main/install.sh | bash
```

或手动下载运行：

```bash
git clone https://github.com/creeveliu/codex-bailian-proxy.git ~/.codex-bailian-proxy
cd ~/.codex-bailian-proxy
pip3 install -e .
```

## 快速开始

```bash
# 1. 设置 API Key（百炼 Coding 套餐的 key）
export OPENAI_API_KEY="sk-your-bailian-key"

# 2. 启动代理（自动配置 Codex）
codex-bailian start

# 3. 重启 Codex 即可使用

# 4. 停止代理（自动恢复 Codex 原始配置）
codex-bailian stop
```

## 命令

| 命令 | 说明 |
|------|------|
| `codex-bailian start` | 启动代理 + 自动配置 Codex |
| `codex-bailian stop` | 停止代理 + 自动恢复原始配置 |
| `codex-bailian status` | 查看代理和 Codex 配置状态 |
| `codex-bailian setup` | 仅更新 Codex 配置（不启动代理） |
| `codex-bailian run` | 前台运行（调试用） |
| `codex-bailian logs` | 查看日志 |
| `codex-bailian uninstall` | 一键卸载（停止代理 + 恢复配置 + 删除文件） |

## 参数

| 参数 | 环境变量 | 默认值 |
|------|----------|--------|
| `--port` | `PORT` | `4000` |
| `--host` | — | `127.0.0.1` |
| `--upstream` | `BAILIAN_BASE_URL` | `https://coding.dashscope.aliyuncs.com/v1` |
| `--api-key` | `OPENAI_API_KEY` | — |
| `--model` | `BAILIAN_MODEL` | `qwen3.7-plus` |

## 工作原理

```
Codex CLI → Responses API → codex-bailian-proxy → Chat Completions → 百炼 API
```

代理在本地监听 `http://127.0.0.1:4000/v1`，将 Codex 发出的 Responses API 请求翻译为百炼支持的 Chat Completions 格式，并将响应转换回 Responses API 格式（包括流式、工具调用等）。

## 配置备份与恢复

- `start` 时自动备份 `~/.codex/config.toml` 到 `~/.codex-bailian-proxy.config.bak`
- `stop` 时自动从备份恢复原始配置
- 备份文件只保存一次，避免覆盖原始配置

## 一键卸载

```bash
codex-bailian uninstall
```

这会：
1. 停止代理进程
2. 恢复 Codex 原始配置
3. 删除日志文件
4. 卸载 pip 包
5. 删除安装目录 `~/.codex-bailian-proxy`
