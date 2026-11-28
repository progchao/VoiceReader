# 贡献指南

## 开发与验证

按[源码构建与开发](docs/DEVELOPMENT.md#开发与测试)建立环境并运行测试。Node.js 用于开发时检查脚本，从源码安装需要 Xcode Command Line Tools 和 Python。

前端改动请验证完整窗口和桌面卡片。语音或接入调整请说明哪些路径在真实软件中验证、哪些使用了模拟数据。提交问题或 PR 时请使用示例文稿，并移除日志中的正文、账户信息、路径和令牌。

## 发布检查

构建预编译安装包时，使用对应架构的 Python，并确保解释器和内置 TLS 库来自仍有安全更新的发行版本。在每种架构的构建环境中执行以下命令。CI 也会生成同结构的 ZIP，命名为 `VoiceReader-版本号-mac-apple-silicon.zip` 和 `VoiceReader-版本号-mac-intel.zip`。

```bash
python3 -m pip install -r requirements.txt pyinstaller==6.16.0
bash macos/build_app.sh --standalone
bash macos/package_test_build.sh dist
```

如果 Python 发行包将第三方许可放在独立归档中，先取出对应版本的许可和来源说明，再通过 `VOICEREADER_RUNTIME_NOTICES_DIR` 指定该目录。安装包会随包附上这些资料。

- 确认源码包只包含项目文件。排除虚拟环境、构建产物、配置、连接凭证、音频缓存和用户导入的语音模型。
- 等待 GitHub Actions 上的 Apple Silicon 与 Intel 检查通过。在全新环境中核对首次安装、系统音色授权、剪贴板朗读和全局快捷键。
- 分发预编译安装包前，分别构建 Apple Silicon 和 Intel 版本，核对随包第三方依赖的许可、声明和源码，附上安装说明（macos/INSTALL.md）及 SHA-256 校验值。将临时签名和公证状态写入发布说明。
- 面向普通用户分发经 Apple 验证的应用包时，完成 Developer ID 签名、公证及票据装订，验证下载副本的 Gatekeeper 检查。[Apple 公证文档](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
