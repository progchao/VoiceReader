# VoiceReader

一款 macOS 朗读工具。复制任意文字，一键朗读；连接 AI 工具后，回复完成自动朗读。

## 下载

前往 **[最新版本](https://github.com/progchao/VoiceReader/releases/latest)**，按你的 Mac 选择：

| 你的 Mac | 下载 |
| --- | --- |
| Apple 芯片（M1 / M2 / M3 / M4…） | `VoiceReader-版本号-mac-apple-silicon.zip` |
| Intel 芯片 | `VoiceReader-版本号-mac-intel.zip` |

不确定？点屏幕左上角的苹果图标 →「关于本机」查看。支持 macOS 12 及以上，无需安装其他软件。

## 三步开始

1. 解压，把 **VoiceReader** 拖进「应用程序」并打开。
2. 在底栏「语音包 → 本机系统」授权一个音色。
3. 在任意应用复制文字，按 `⌥F` 开始朗读。

## 功能

- **两种界面**：完整窗口，或可拖动的桌面浮动卡片
- **多种音色**：macOS 系统音色（离线）、Microsoft Edge 在线音色、Piper 本地模型
- **朗读排队**：新内容自动排队，读完一条接着下一条
- **历史与续读**：随时恢复之前的朗读，从断点继续
- **AI 自动朗读**：支持 Claude Code、Codex、Cursor、Gemini CLI、Antigravity 等 13 款工具

## 快捷键

| 快捷键 | 功能 |
| --- | --- |
| `⌥A` | 朗读 / 续读 |
| `⌥S` | 暂停 / 继续 |
| `⌥D` | 从头重读 |
| `⌥F` | 导入剪贴板并朗读 |

## 连接 AI 工具

在 VoiceReader 底栏点「连接提示词」，复制后粘贴到 AI 工具的对话里，按提示完成即可。连接成功后，「已连接软件」里会显示绿色状态。支持的工具和接入方式见[接入说明](docs/INTEGRATIONS.md)。

网页版 ChatGPT、Claude、Gemini 等：复制回复后按 `⌥F`。

## 更多

- [详细使用说明](docs/USAGE.md)：朗读排队、语音包、音频存储、数据位置
- [更新记录](CHANGELOG.md)
- [问题反馈](https://github.com/progchao/VoiceReader/issues/new/choose)
- 开发者：[源码构建与开发](docs/DEVELOPMENT.md) · [贡献指南](CONTRIBUTING.md)

## 许可

[MIT](LICENSE)
