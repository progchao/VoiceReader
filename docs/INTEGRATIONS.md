# 接入说明

## 连接 AI

每张软件卡片有独立的自动朗读开关。开启的回复进入自动队列。关闭的回复在朗读区等待手动播放。自动队列优先，自动内容播完后朗读区可恢复等待中的手动回复。读完或尚未播放的文本通常在三分钟后归档，手动暂停后为五分钟；也可点击「清空朗读」立即归档。

1. 打开底栏「连接提示词」，复制提示词并粘贴到希望自动朗读的会话。保持 VoiceReader 运行。在「已连接软件」查看各入口的连接状态。
2. 目标工具确认当前会话入口和版本，依据官方机制登记并配置回复回传。需要权限时，按目标工具提示执行最少的授权或重启步骤。Codex 需要在 CLI 的 `/hooks` 或桌面版「设置 → Hooks」中信任 VoiceReader 条目。
3. 从同一个入口产生一条真实回复。VoiceReader 收到后，该入口显示绿色「已连接」，并先播报连接成功，再朗读回复。

以下内置适配器仍可兼容已有配置。新入口可自行登记，只有收到该入口的有效回传后才会显示连接卡片并加入朗读列表。出现断联时保留卡片。点击卡片的 × 会撤销登记，再次连接需要重新验证。登记接口不会安装第三方脚本，配置回传需要目标工具公开相应能力。

下表列出默认配置位置。实际位置可能因工具版本、当前会话和用户设置而异，请以目标工具确认的入口为准。

| 本机工具 | 回复事件 | 默认配置位置 |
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

## 自定义在线语音格式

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
