<div align="center">
  <img src="assets/icon.svg" alt="VoiceReader 图标" width="88" height="88" />
  <h1>VoiceReader</h1>
  <p><strong>开源 macOS 桌面朗读工具</strong> · 复制任意文字一键朗读，支持兼容 AI 工具回复完成自动朗读</p>

  <p>
    <a href="https://github.com/progchao/VoiceReader/releases/latest">
      <img src="https://img.shields.io/github/v/release/progchao/VoiceReader?style=flat-square&label=最新版本&color=2563eb" alt="最新版本" />
    </a>
    <img src="https://img.shields.io/badge/macOS-12%2B%20(Apple%20Silicon%20%26%20Intel)-111827?style=flat-square&logo=apple&logoColor=white" alt="macOS 12+" />
    <a href="https://github.com/progchao/VoiceReader/actions/workflows/ci.yml">
      <img src="https://img.shields.io/github/actions/workflow/status/progchao/VoiceReader/ci.yml?style=flat-square&label=构建检查" alt="CI 状态" />
    </a>
    <a href="LICENSE">
      <img src="https://img.shields.io/github/license/progchao/VoiceReader?style=flat-square&label=协议&color=7c3aed" alt="MIT 协议" />
    </a>
  </p>

  <p>
    <a href="https://github.com/progchao/VoiceReader/releases/latest"><strong>立即下载最新版</strong></a>
    &nbsp;·&nbsp;
    <a href="#三步开始">三步上手</a>
    &nbsp;·&nbsp;
    <a href="#连接-ai-工具">连接 AI 工具</a>
    &nbsp;·&nbsp;
    <a href="docs/USAGE.md">详细使用说明</a>
  </p>

  <br />
  <img src="docs/images/desktop-card.png" alt="VoiceReader 桌面浮动卡片" width="240" />
  <p><sub>桌面浮动卡片（待机状态）· 任意拖动定位，双击顶部声波可展开完整窗口</sub></p>
</div>

---

## 下载

前往 **[最新版本（Releases）](https://github.com/progchao/VoiceReader/releases/latest)**，在页面底部 `Assets` 中按你的 Mac 芯片选择安装包：

| 你的 Mac 芯片 | 对应安装包 | 系统要求 |
| :--- | :--- | :--- |
| **Apple 芯片**（M1 / M2 / M3 / M4…） | `VoiceReader-版本号-mac-apple-silicon.zip` | macOS 12 及以上（免额外环境） |
| **Intel 芯片** | `VoiceReader-版本号-mac-intel.zip` | macOS 12 及以上（免额外环境） |

> 不确定自己的芯片型号？点击屏幕左上角 ** 苹果图标 → 关于本机**，查看「芯片 / 处理器」一栏即可。

## 三步开始

1. 解压下载好的压缩包，把 **VoiceReader** 拖进「应用程序」文件夹并打开。
2. 在完整窗口底栏点击 **「语音包 → 本机系统」**，授权至少一个可用音色（也可按需添加 Edge 在线音色或 Piper 本地模型）。
3. 在任意软件中复制一段文字，按 **`⌥F`** 即可立刻朗读。

> [!TIP]
> **首次打开提示“无法验证开发者”或打不开？**
> 由于独立开源安装包暂未购买 Apple 开发者公证，首次启动若被系统拦截，请打开 **「系统设置 → 隐私与安全性」**，在页面下方点击 **「仍要打开」** 即可（仅需操作一次）。

## 核心功能

- **双形态界面**：支持功能完整的独立主窗口，也可一键切换为极简无边框**桌面浮动卡片**，常驻桌面随时操控。
- **多源音色可选**：支持 **macOS 系统音色**（纯离线）、**Microsoft Edge 在线神经音色**、**Piper 本地离线模型**及自定义 HTTPS 音色目录。
- **防断链与断点续读**：长文本自动分段顺序合成，网络异常中断后按 `⌥A` 直接从中断节点接续朗读，支持点击任意分段跳播。
- **朗读排队与历史恢复**：朗读期间新收到的回复自动排队依次播放；随时从历史记录恢复朗读，支持本地缓存管理。
- **AI 工具自动朗读**：原生兼容 **Claude Code、Codex、Cursor、Gemini CLI、Antigravity、Windsurf、GitHub Copilot、OpenCode** 等 13 款工具，回复完成自动朗读。

## 全局快捷键

在任意软件窗口按下即生效（无需开启辅助功能权限）：

| 快捷键 | 功能 |
| :--- | :--- |
| **`⌥A`**（`Option + A`） | 朗读 / 断点续读 |
| **`⌥S`**（`Option + S`） | 暂停 / 继续 |
| **`⌥D`**（`Option + D`） | 从头重读 |
| **`⌥F`**（`Option + F`） | 导入剪贴板并朗读 |

## 连接 AI 工具

1. 打开 VoiceReader 底栏的 **「连接提示词」**，一键复制提示词。
2. 粘贴到你常用的 AI 工具对话中并按提示完成授权。
3. 产生一条真实回复后，**「已连接软件」** 会显示绿色已连接状态，后续即可按工具独立开关自动朗读。

支持的工具清单与接入协议见 [接入说明](docs/INTEGRATIONS.md)。网页版 ChatGPT、Claude、Gemini 等暂未开放本机 Hook 的界面，复制回复后直接按 **`⌥F`** 即可朗读。

## 文档与反馈

- [详细使用说明](docs/USAGE.md)：朗读排队、语音包授权、音频存储与数据目录位置
- [AI 工具接入说明](docs/INTEGRATIONS.md)：13 款工具适配清单与统一接入接口
- [更新记录](CHANGELOG.md) · [问题反馈 / 建议](https://github.com/progchao/VoiceReader/issues/new/choose)
- 开发者入口：[源码构建与开发](docs/DEVELOPMENT.md) · [贡献指南](CONTRIBUTING.md)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
