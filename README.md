# VoiceReader for macOS

VoiceReader 是一款 macOS 朗读工具。复制任意应用中的文字，就能通过桌面卡片或全局快捷键开始朗读。支持的 AI 工具可以通过本机 Hook 在回复完成时直接同步文本。

使用 macOS 系统音色可以离线朗读。在线音色、Piper 和 AI 自动朗读均可按需配置。版本变更见[更新记录](CHANGELOG.md)。

## 预编译测试版

在 [GitHub Releases](https://github.com/progchao/VoiceReader/releases) 选择与你的 Mac 对应的测试包。解压后，将 `VoiceReader.app` 拖到「应用程序」并打开。[首次打开与权限说明](macos/TEST-BUILD.md)

## 从源码安装

- **系统**：构建目标为 macOS 12 或更新版本，欢迎在 Intel 和 Apple Silicon 上提交兼容性反馈。
- **工具**：[Xcode Command Line Tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools) 和 [Python 3.10 或更新版本](https://www.python.org/downloads/macos/)，Python 需要包含 `venv`。
- **网络**：安装时需要访问 PyPI，合成新的在线语音时需要访问所选在线服务。

下载并解压源码，或克隆仓库。在包含本 README 的目录运行：

```bash
bash scripts/install.sh
```

脚本创建专用 Python 环境、构建应用并打开完整窗口。默认安装到 `/Applications/VoiceReader.app`，目录不可写时使用 `~/Applications/VoiceReader.app`。可通过 `--app-dir` 指定其他目录，通过 `VOICEREADER_PYTHON` 指定 Python 解释器。

首次启动时，底栏第三项「语音包」会打开。至少授权一个本机或在线音色后，才能在主页选择音色并点击「试听」。也可以在任意应用复制一段文字，按 `⌥F` 导入并朗读。点击完整窗口底栏的「连接提示词」可选配自动朗读。

从早期 Antigravity 原型升级时，使用 `bash scripts/install.sh --migrate-legacy --antigravity`。脚本复制旧配置、断点、历史和音频缓存，停用并备份旧启动代理。已有的 VoiceReader 数据优先保留，原型数据仍可用于备份恢复。

## 使用

完整窗口底栏依次为「已连接软件」「连接提示词」「语音包」「音频存储」。

- **完整窗口**在启动时打开，包含音色、语速、自动朗读，以及「朗读区」「朗读排队」「历史朗读」三个视图。
- 点击**切换为桌面卡片**打开紧凑浮动卡片。方形卡片内使用同一个按钮播放和暂停，另有重读和剪贴板导入。按住卡片任意位置拖动可移动，位置会记住。
- 双击卡片顶部的声波或点击程序坞图标可返回完整窗口。切换时沿用当前朗读进度与文本。关闭主窗口后，程序坞和菜单栏仍可唤回应用。
- 通过按钮或快捷键导入成功后，导入按钮亮绿并在 30 秒内逐渐恢复。
- 普通应用可用剪贴板导入。完成接入后，可在「已连接软件」中单独设置各软件的自动朗读。
- 朗读区有文稿时，点击右下角「清空朗读」可停止朗读并将当前文稿移入历史。桌面小卡仍可通过红叉清空当前朗读。
- 文本分段合成。播放失败后用「朗读」从当前段继续，用「重读」从第一段开始。

| 全局快捷键 | 功能 |
| --- | --- |
| `⌥A` | 朗读或续读 |
| `⌥S` | 暂停或继续 |
| `⌥D` | 从头重读 |
| `⌥F` | 导入剪贴板并朗读 |

## 朗读排队

完整窗口的「朗读排队」默认开启。朗读、合成或暂停期间，新收到的回复和导入的文本会进入「朗读排队」。当前内容正常读完后会按到达顺序播放下一条允许自动朗读的文本。

- 排队项保留文本来源，点击 × 后会立即移到「历史朗读」并标记「已取消」。
- 点击「朗读区」的任一分段，从该段开头继续顺序朗读。
- 连接成功提示和对应测试回复属于同一条队列项，提示会先播。遇到合成失败时，先保留当前内容和队列，可用合并后的播放按钮继续。
- 关闭排队后，新内容可以立即开始朗读。已有待朗读内容仍可从队列继续。重开软件时可在「朗读排队」查看保留的队列，并手动继续。
- 朗读文稿卡片右下角随视图显示「清空朗读」「清空排队」或「清空历史」。前两项把取消的文稿移入历史。「清空历史」仅删除历史条目，音频仍可在「音频存储」管理。

## 连接 AI

每张软件卡片有独立的自动朗读开关。开启的回复进入自动队列。关闭的回复在朗读区等待手动播放。自动队列优先，自动内容播完后朗读区可恢复等待中的手动回复。读完或尚未播放的文本通常在三分钟后归档，手动暂停后为五分钟；也可点击「清空朗读」立即归档。

1. 打开底栏「连接提示词」，复制提示词并粘贴到希望自动朗读的会话。保持 VoiceReader 运行。在「已连接软件」查看各入口的连接状态。
2. 目标工具确认当前会话入口和版本，依据官方机制登记并配置回复回传。需要权限时，按目标工具提示执行最少的授权或重启步骤。Codex 需要在 CLI 的 `/hooks` 或桌面版「设置 → Hooks」中信任 VoiceReader 条目。
3. 从同一个入口产生一条真实回复。VoiceReader 收到后，该入口显示绿色「已连接」，并先播报连接成功，再朗读回复。

以下内置适配器仍可兼容已有配置。新入口可自行登记，只有收到该入口的有效回传后才会显示连接卡片并加入朗读列表。出现断联时保留卡片。点击卡片的 × 会撤销登记，再次连接需要重新验证。登记接口不会安装第三方脚本，配置回传需要目标工具公开相应能力。

| 本机工具 | 回复事件 | 用户配置 |
| --- | --- | --- |
| [Antigravity](https://antigravity.google/docs/hooks) | `Stop` | `~/.gemini/config/hooks.json` |
| [Claude Code](https://code.claude.com/docs/en/hooks#stop) | `Stop` | `~/.claude/settings.json` |
| [Codex](https://learn.chatgpt.com/docs/hooks) | `Stop` | `~/.codex/hooks.json` |
| [Gemini CLI](https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md) | `AfterAgent` | `~/.gemini/settings.json` |
| [Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/) | `Stop` | `~/.qwen/settings.json` |
| [Cursor](https://cursor.com/docs/hooks) | `afterAgentResponse` | `~/.cursor/hooks.json` |
| [Windsurf Cascade](https://docs.windsurf.com/de/windsurf/cascade/hooks) | `post_cascade_response` | `~/.codeium/windsurf/hooks.json` |
| [GitHub Copilot](https://docs.github.com/en/copilot/reference/hooks-reference) | `agentStop` | `~/.copilot/hooks/voicereader-reply.json` |
| [DeepSeek Harness CLI](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md) | 无头任务完成 | `~/.local/bin/voicereader-dsh` |
| [CodeBuddy Code CLI](https://www.codebuddy.ai/docs/cli/hooks) | `Stop` | `~/.codebuddy/settings.json` |
| [Kimi Code CLI](https://moonshotai.github.io/kimi-code/en/customization/hooks) | `Stop` | `~/.kimi-code/config.toml` |
| [OpenCode 1.x](https://opencode.ai/docs/migrate-v1/) | `session.idle` | `~/.config/opencode/plugins/voicereader-v1.js` |
| [OpenCode 2.x](https://opencode.ai/docs/build/plugins/server) | `session.execution.succeeded` | `~/.config/opencode/plugins/voicereader/` |
| [Cline CLI](https://github.com/cline/cline/blob/main/sdk/examples/hooks/TaskComplete.sh) | `agent_end` | `~/.cline/hooks/agent_end.sh` |

安装和首次打开 VoiceReader 时，系统不会自动写入第三方工具的配置。完成配置后，由对应入口在回复完成时回传正文。已有旧版 Antigravity Hook 的用户可直接启用。可在卡片上撤销登记。旧版由 VoiceReader 写入的 Hook 会尝试移除，新版由目标工具配置的 Hook 可在其设置中清理。OpenCode 请选择与本机安装相符的版本。组织管理策略、远程或云端会话等可能限制本机 Hook。

ChatGPT、Claude、Gemini 网页版及客户端等未适配 Hook 的界面，可以复制回复后按 `⌥F` 朗读。Gemini CLI 的 Hook 单独配置。

### 新工具的统一接入格式

本机接口统一使用 `http://127.0.0.1:18765`。它与 VoiceReader 安装目录无关，仅能从运行应用的电脑访问。用 `GET /api/health` 确认服务已启动。

- 用户在 VoiceReader 复制提示词，在目标工具的本机对话粘贴并按需授权。VoiceReader 收到真实测试回复后显示绿色「已连接」并播报。
- 新入口调用 `POST /api/integrations/register`，发送 `product`、`surface`、`version` 和 `mechanism`。响应提供 `provider` 和独立的本机 `token`，请存入用户私有配置。
- 回复完成后，通过 `POST /api/integrations/reply` 发送 `provider`、`token`、`text` 和可选的 `message_id`。`message_id` 可选。提供稳定标识时，VoiceReader 可对重复事件去重。
- 支持状态上报的适配器可调用 `POST /api/integrations/state`，发送 `provider`、`token` 和 `connected`。长驻适配器可在上线时附带 `heartbeat_seconds`（15–300 秒），超过三个周期未收到状态或回复会标记断联。按需运行的适配器可以只上报明确的断联事件。
- DeepSeek Harness CLI 需先在当前终端完成官方无头模式的模型配置。连接后用 `"$HOME/.local/bin/voicereader-dsh" "你的任务"` 执行，成功退出才会朗读最终答案。Harness 桌面和浏览器对话使用独立入口。
- CodeBuddy Code CLI 需在 `Stop` 事件提供 `stop_reason` 和 `last_assistant_message`（已核对 2.187.0 发行包）。使用自定义 `CODEBUDDY_CONFIG_DIR` 时，VoiceReader 与 CodeBuddy 应使用同一个目录。
- Kimi Code CLI 需支持在 `Stop` 事件提供 `response_text`。使用自定义 `KIMI_CODE_HOME` 时，VoiceReader 与 Kimi CLI 应使用同一个目录。

## 语音包

- **本机系统**显示 macOS 可调用的音色，包括系统设置额外下载的 Apple 音色。这些音色可在本机逐个授权使用。
- **本机下载**可导入用户自行下载的 [Piper](https://github.com/OHF-Voice/piper1-gpl#installation) 模型。先安装本机 Piper 引擎（例如有 pipx 时运行 `pipx install piper-tts`）。把 `.onnx` 与同名的 `.onnx.json` 放在同一目录，在「本机下载」点「打开文件夹」，选择模型并点击「导入」。VoiceReader 会用固定文本离线试读，将通过验证的模型保存在应用数据的 `voice_models/`。Piper 引擎也可通过 `VOICEREADER_PIPER` 指定绝对路径。「卸载 Piper」只在 VoiceReader 内停用引擎，保留原文件、导入副本和授权。
- **在线语音**是默认标签。Microsoft Edge 通过 [edge-tts](https://github.com/rany2/edge-tts) 接入 Microsoft Edge 在线 TTS 服务，点击「搜寻音色」才获取实时目录。可以在同一页输入支持下文格式的 HTTPS 网站或目录 URL。
- 音色需单独授权。点击授权后会用该音色播放确认句。正在朗读的内容会在试听播完后从原位置接续。使用在线音色朗读时，待合成文本会发送给对应服务。主页音色菜单汇总所有已授权且当前可用的音色。

### 自定义在线语音格式

VoiceReader 接受 **VoiceReader JSON v1** 音色目录。输入网站根网址时查询 `/.well-known/voicereader-voices.json`，也可直接输入公开目录的完整 HTTPS 地址。支持下列格式，路径可以是相对于目录地址的路径，合成和授权地址须使用同一域名。

```json
{
  "version": 1,
  "name": "示例语音服务",
  "synthesis_url": "/synthesize",
  "authorization_url": "/account/tokens",
  "authentication": "bearer",
  "voices": [{"id": "demo-zh", "name": "示例音色", "locale": "zh-CN", "version": "1"}]
}
```

- 名称优先取目录的 `name`，留空时显示网站域名。音色的 `locale` 和 `version` 可选。
- 查询只读取公开 JSON 目录。合成接口在用户授权并朗读时接收 HTTPS POST JSON，例如 `{"voice":"demo-zh","text":"你好","rate":"+0%"}`。响应须为 MP3，并标明 `Content-Type: audio/mpeg`。
- `authorization_url` 和 `authentication` 可省略。若标明 `"authentication": "bearer"`，用户在网站取得访问令牌后，可在 VoiceReader 填写。本机只在本次运行内存中保留令牌，并通过 `Authorization: Bearer …` 发往已登记的同域合成接口。

## 音频存储

底栏第四项「音频存储」列出在线朗读的音频缓存及容量。本机音色（macOS、Piper）播放时使用临时音频，播完后清理；历史保留原文、分段、音色和语速，清空音频存储时保留。恢复本机历史时，用仍可用的已授权本机音色重新合成。删除历史朗读会清理其专属音频，共用音频会保留给其他文稿。删除分段缓存会同步在朗读区、排队和历史标红；整篇分段的音频全部移除时，从对应视图移除文稿。本机语音或尚无缓存的文稿保留。点击历史卡片后选择「恢复朗读」，可按原顺序播放剩余音频，缺失段落标红并跳过。正在朗读时，恢复的文稿会加入队列。缓存最多保留 300 个文件和 64 MiB，超限时优先清理最久未使用的音频。

## 数据与联网

运行时配置、断点、历史、音频缓存、错误日志与 Python 虚拟环境位于 `~/Library/Application Support/VoiceReader/`。桌面卡片位置由 macOS 应用偏好保存。卸载前可在连接卡片断开已配置的 Hook，再退出应用并移除应用包和数据目录。手动配置的旧 Antigravity Stop 条目可在其原配置中移除。

在线模式使用 Microsoft Edge 语音服务或用户登记的兼容 HTTPS 合成接口。待合成的文本会发送给所选服务。本机模式不会重用在线语音缓存。本项目不随源码或本地构建包分发语音模型。已缓存的同音色、同语速片段可直接播放。VoiceReader 不会为朗读额外发起大模型请求。

## 常见问题

| 现象 | 检查方式 |
| --- | --- |
| 构建提示缺少编译工具 | 运行 `xcode-select --install` 并完成安装，再重试。 |
| 首次启动无法连接服务 | 确认安装脚本成功结束，且本机 `127.0.0.1:18765` 没有被其他应用占用。 |
| 安装依赖时报 TLS 证书错误 | 核对 Python 的证书设置。安装脚本在系统证书包可读时使用它，也接受为你的网络配置的 `PIP_CERT`。 |
| 试听失败或朗读中断 | 检查联网状态。完整窗口会显示错误，合成日志位于数据目录的 `tts_errors.log`。可重新连接后从断点续读。 |
| 全局快捷键没有反应 | 确认 VoiceReader 正在运行，且对应组合键没有被其他应用占用。也可直接用窗口或菜单栏操作。 |

## 开发与测试

贡献流程和发布检查见[贡献指南](CONTRIBUTING.md)。参与讨论请遵守[社区行为准则](CODE_OF_CONDUCT.md)。安全漏洞请按[安全报告指引](SECURITY.md)提交。

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
node --check frontend/app.js
bash macos/build_app.sh
codesign --verify build/VoiceReader.app
```

Node.js 仅用于检查前端脚本。构建结果在 `build/VoiceReader.app`。源码构建使用临时签名，常规构建的 Python 依赖由安装脚本配置。可用下列命令构建自带运行环境的本机架构测试包。第三方许可和预编译包发布流程见贡献指南。

```bash
python3 -m pip install -r requirements.txt pyinstaller==6.16.0
bash macos/build_app.sh --standalone
```

如需在测试目录安装，可使用 `--app-dir` 和 `--no-launch`。开发测试可设置绝对路径 `VOICEREADER_DATA_DIR`，安装和从终端运行应用可执行文件时都需设置同一个值。测试副本和普通副本使用同一个本机端口，启动前请先退出正在运行的副本。

## 源码

| 目录 | 内容 |
| --- | --- |
| `macos/` | AppKit 窗口、程序坞和菜单栏、全局热键、应用构建 |
| `frontend/` | 完整及紧凑布局、矢量图标、播放控制 |
| `backend/` | 本机 HTTP 服务、分段、顺序预取、重试、断点和缓存 |
| `integrations/` | 本机 AI 回复 Hook |
| `assets/` | 矢量应用图标与图标构建脚本 |
| `scripts/` | 安装及旧版数据迁移 |
| `tests/` | 本地服务、持久化和钩子回归测试 |

VoiceReader 源码采用 [MIT 协议](LICENSE)。[edge-tts](https://pypi.org/project/edge-tts/) 和 [tomlkit](https://pypi.org/project/tomlkit/) 由安装脚本从 PyPI 下载，适用各自的上游许可证。Piper 引擎和模型由用户另外安装，模型许可随来源而异。
