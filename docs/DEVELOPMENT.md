# 源码构建与开发

## 从源码安装

- **系统**：构建目标为 macOS 12 或更新版本，欢迎在 Intel 和 Apple Silicon 上提交兼容性反馈。
- **工具**：[Xcode Command Line Tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools) 和 [Python 3.10 或更新版本](https://www.python.org/downloads/macos/)，Python 需要包含 `venv`。
- **网络**：安装时需要访问 PyPI，合成新的在线语音时需要访问所选在线服务。

下载并解压源码，或克隆仓库。在项目根目录运行：

```bash
bash scripts/install.sh
```

脚本创建专用 Python 环境、构建应用并打开完整窗口。默认安装到 `/Applications/VoiceReader.app`，目录不可写时使用 `~/Applications/VoiceReader.app`。可通过 `--app-dir` 指定其他目录，通过 `VOICEREADER_PYTHON` 指定 Python 解释器。

首次启动时，底栏第三项「语音包」会打开。至少授权一个本机或在线音色后，才能在主页选择音色并点击「试听」。也可以在任意应用复制一段文字，按 `⌥F` 导入并朗读。点击完整窗口底栏的「连接提示词」可选配自动朗读。

从早期 Antigravity 原型升级时，使用 `bash scripts/install.sh --migrate-legacy --antigravity`。脚本复制旧配置、断点、历史和音频缓存，停用并备份旧启动代理。已有的 VoiceReader 数据优先保留，原型数据仍可用于备份恢复。

## 开发与测试

贡献流程和发布检查见[贡献指南](../CONTRIBUTING.md)。参与讨论请遵守[社区行为准则](../CODE_OF_CONDUCT.md)。安全漏洞请按[安全报告指引](../SECURITY.md)提交。

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
node --check frontend/app.js
bash macos/build_app.sh
codesign --verify build/VoiceReader.app
```

Node.js 仅用于检查前端脚本。构建结果在 `build/VoiceReader.app`。源码构建使用临时签名，常规构建的 Python 依赖由安装脚本配置。可用下列命令构建自带运行环境的本机架构安装包。第三方许可和预编译包发布流程见贡献指南。

```bash
python3 -m pip install -r requirements.txt pyinstaller==6.16.0
bash macos/build_app.sh --standalone
```

如需在测试目录安装，可使用 `--app-dir` 和 `--no-launch`。开发测试可设置绝对路径 `VOICEREADER_DATA_DIR`，安装和从终端运行应用可执行文件时都需设置同一个值。测试副本和普通副本使用同一个本机端口，启动前请先退出正在运行的副本。

## 源码

| 目录 | 内容 |
| --- | --- |
| `macos/` | AppKit 窗口、程序坞和菜单栏、全局热键、应用构建 |
| `frontend/` | 主页、朗读卡、朗读球、共享播放控制和矢量图标 |
| `backend/` | 本机 HTTP 服务、分段、顺序预取、重试、断点和缓存 |
| `integrations/` | 本机 AI 回复 Hook |
| `assets/` | 矢量应用图标与图标构建脚本 |
| `scripts/` | 安装及旧版数据迁移 |
| `tests/` | 本地服务、持久化和钩子回归测试 |

`frontend/app.js` 负责主页和共享状态刷新，`reading-controls.js` 提供三种形态共用的播放命令及失败段重试。朗读卡字幕、拖动和朗读球动效集中在 `floating-views.js`，两种浮窗的布局在 `floating-views.css`。合成、播放和重试的权威状态由后端维护。

VoiceReader 源码采用 [MIT 协议](../LICENSE)。[edge-tts](https://pypi.org/project/edge-tts/) 和 [tomlkit](https://pypi.org/project/tomlkit/) 由安装脚本从 PyPI 下载，适用各自的上游许可证。Piper 引擎和模型由用户另外安装，模型许可随来源而异。
