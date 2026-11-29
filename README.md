<div align="center">
  <img src="assets/icon.svg" alt="VoiceReader 图标" width="88" height="88" />
  <h1>VoiceReader</h1>
  <p><strong>开源 macOS 多 AI 统一朗读中枢</strong></p>
  <p>多款 AI 工具回复自动拉取排队朗读 · 任意文本复制一键导入即读 · 主页 / 朗读卡 / 朗读球三形态切换</p>

  <p>
    <code>macOS 12+</code> &nbsp;·&nbsp; <code>Apple Silicon &amp; Intel</code> &nbsp;·&nbsp; <a href="https://github.com/progchao/VoiceReader/releases/latest"><code>v0.0.2</code></a> &nbsp;·&nbsp; <a href="LICENSE"><code>MIT 协议</code></a>
  </p>

  <p>
    <a href="https://github.com/progchao/VoiceReader/releases/latest"><strong>立即下载最新版</strong></a>
    &nbsp;·&nbsp;
    <a href="#核心亮点">核心亮点</a>
    &nbsp;·&nbsp;
    <a href="#三形态桌面体验">三形态体验</a>
    &nbsp;·&nbsp;
    <a href="#三步快速开始">三步上手</a>
    &nbsp;·&nbsp;
    <a href="#连接多款-ai-工具">连接 AI 工具</a>
  </p>

  <br />
  <img src="docs/images/showcase-modes.png" alt="VoiceReader 三形态预览：朗读球、朗读卡与完整主页" width="840" />
  <p><sub>三形态自由切换：朗读球贴边随叫随到 · 朗读卡悬浮看正文 · 完整主页统筹音色与多 AI 队列</sub></p>
</div>

---

## 核心亮点

- **多 AI 统一自动朗读中枢**：同时使用多款 AI 编程与对话工具时，无需各自折腾朗读脚本——所有已连接工具的回复都会**汇入同一个本机入口**，自动拉取、自动排队、依次播报。支持按工具独立开关自动朗读，且**不额外消耗任何模型 Token**。
- **全场景一键导入即读**：网页版 ChatGPT / Claude / Gemini、长文档或任意软件里的文字，复制后按下 **`⌥F`** 或点击导入粘贴按钮，即刻导入并开始朗读。
- **朗读球领衔的三形态体验**：支持**朗读球**、**朗读卡**、**完整主页**随时切换，自动沿用当前文本与朗读进度，兼顾桌面的极简不打扰与完整操控。
- **防断链与当前段重试**：长文本自动分段合成，网络抖动或播放中断时，三种形态均可点击红色重试图标**从当前失败段开头继续**，也可按 `⌥A` 断点续读或点击分段跳播。
- **多源音色自由搭配**：支持 **macOS 系统离线音色**、**Piper 本地离线模型**、**Microsoft Edge 在线神经音色**及自定义 HTTPS 音色目录；所有音色先试听授权后使用。
- **免辅助功能权限快捷键**：`⌥A / ⌥S / ⌥D / ⌥F` 在任意窗口全局生效，无需授予系统辅助功能权限。

---

## 三形态桌面体验

<table>
  <tr>
    <td align="center" width="33%">
      <img src="docs/images/reading-ball.png" alt="VoiceReader 朗读球" width="240" />
      <br />
      <strong>朗读球（日常主力）</strong>
      <br />
      <sub>自由拖动并吸附屏幕左右边缘，闲置时自动收边不挡视野；收到新朗读任务自动唤出，悬停即可展开朗读、重读与导入粘贴。</sub>
    </td>
    <td align="center" width="33%">
      <img src="docs/images/reading-card.png" alt="VoiceReader 朗读卡" width="260" />
      <br />
      <strong>朗读卡（桌面正文）</strong>
      <br />
      <sub>无边框悬浮卡片，实时展示当前朗读正文与核心控制键，支持任意拖动定位，双击非按键区可展开完整主页。</sub>
    </td>
    <td align="center" width="33%">
      <img src="docs/images/main-window.png" alt="VoiceReader 完整主页" width="210" />
      <br />
      <strong>完整主页（全功能中枢）</strong>
      <br />
      <sub>集中管理音色、语速、朗读排队、历史恢复、语音包授权、多 AI 连接状态与在线音频缓存。</sub>
    </td>
  </tr>
</table>

---

## 下载安装包

前往 **[GitHub Releases 最新版本](https://github.com/progchao/VoiceReader/releases/latest)**，在页面底部 `Assets` 中按你的 Mac 芯片选择对应安装包（内置运行环境，解压即用）：

| 你的 Mac 芯片 | 对应安装包 | 系统要求 |
| :--- | :--- | :--- |
| **Apple 芯片**（M1 / M2 / M3 / M4…） | `VoiceReader-版本号-mac-apple-silicon.zip` | macOS 12 及以上（免额外环境） |
| **Intel 芯片** | `VoiceReader-版本号-mac-intel.zip` | macOS 12 及以上（免额外环境） |

> 不确定芯片型号？点击屏幕左上角 ** 苹果图标 → 关于本机**，查看「芯片 / 处理器」一栏即可。

## 三步快速开始

1. 解压下载好的 ZIP，把 **VoiceReader** 拖进「应用程序」文件夹并打开。
2. 在完整主页底栏点击 **「语音包」**，授权至少一个可用音色（如「本机系统」离线音色，或按需启用 Edge 在线音色 / Piper 本地模型）。
3. 在任意软件中复制一段文字，按 **`⌥F`** 即可立刻朗读；点击右上角可随时切换为**朗读球**或**朗读卡**常驻桌面。

> [!TIP]
> **首次打开提示“无法验证开发者”或打不开？**
> 由于独立开源安装包暂未购买 Apple 开发者公证，首次启动若被系统拦截，请打开 **「系统设置 → 隐私与安全性」**，在页面下方点击 **「仍要打开」** 即可（仅需操作一次）。

---

## 连接多款 AI 工具

VoiceReader 原生适配 **Antigravity、Claude Code、Codex、Cursor、Gemini CLI、Qwen Code、Windsurf Cascade、GitHub Copilot、DeepSeek Harness CLI、CodeBuddy Code CLI、Kimi Code CLI、OpenCode（1.x / 2.x）、Cline CLI** 等 13 款工具 / 14 个本机入口，并通过统一的本地接口支持新工具接入：

1. 打开 VoiceReader 底栏的 **「连接提示词」**，一键复制提示词。
2. 粘贴到你正在使用的 AI 工具对话中，按提示完成授权或配置确认。
3. 产生一条真实回复后，**「已连接软件」** 会亮起绿色已连接状态，随后该工具每次回复完成都会自动汇入 VoiceReader 队列朗读。

支持清单与各工具配置详情见 [AI 工具接入说明](docs/INTEGRATIONS.md)。网页版 ChatGPT、Claude、Gemini 等未开放本机 Hook 的界面，复制回复后直接按 **`⌥F`** 即可朗读。

---

## 全局快捷键

在任意软件窗口按下即生效（无需开启辅助功能权限）：

| 快捷键 | 功能 | 说明 |
| :--- | :--- | :--- |
| **`⌥A`**（`Option + A`） | 朗读 / 断点续读 | 开始朗读，或在中断后从断点继续 |
| **`⌥S`**（`Option + S`） | 暂停 / 继续 | 随时暂停或恢复当前播放 |
| **`⌥D`**（`Option + D`） | 从头重读 | 从当前文稿第一段重新朗读 |
| **`⌥F`**（`Option + F`） | 导入剪贴板并朗读 | 读取当前剪贴板文本并立即朗读 |

---

## 文档与社区

- [详细使用说明](docs/USAGE.md)：朗读排队、语音包授权、音频缓存与数据目录说明
- [AI 工具接入说明](docs/INTEGRATIONS.md)：13 款工具适配清单与统一本机 HTTP 接口
- [更新记录](CHANGELOG.md) · [报告问题 / 提出建议](https://github.com/progchao/VoiceReader/issues/new/choose)
- 开发者文档：[源码构建与开发](docs/DEVELOPMENT.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎下载使用、Star 支持与提交 PR。
