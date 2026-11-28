# 贡献指南

## 开发与验证

按 [README](README.md#开发与测试) 建立环境并运行测试。Node.js 用于开发时检查脚本，普通安装需要 Xcode Command Line Tools 和 Python。

前端改动请验证完整窗口和桌面卡片。语音或接入调整请说明哪些路径在真实软件中验证、哪些使用了模拟数据。提交问题或 PR 时请使用示例文稿，并移除日志中的正文、账户信息、路径和令牌。

## 发布检查

- 确认源码包只包含项目文件。排除虚拟环境、构建产物、配置、连接凭证、音频缓存和用户导入的语音模型。
- 等待 GitHub Actions 上的 Apple Silicon 与 Intel 检查通过。在全新环境中核对首次安装、系统音色授权、剪贴板朗读和全局快捷键。
- 公开分发独立应用包前，核对随包第三方依赖的许可、声明和源码提供义务。按 Apple 流程完成 Developer ID 签名、公证及票据装订，验证下载副本的 Gatekeeper 检查。[Apple 公证文档](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
