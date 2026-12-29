# 第三方来源与许可边界

本项目通过独立适配层调用第三方算法；保留所用上游源码及许可，精简未参与构建的目录。完整许可证保留在各检出内。以下说明不替代完整许可证，也不授予游戏内容或官方服务访问权限。

| 组件 | 固定版本/来源 | 源码许可 |
|---|---|---|
| ournotes-deck / ournotes-sim / ournotes-search | `79323938022a1a586e259376de5fb60c6c688c8b`（ON-Team v0.6.4 修改了 ournotes-search 的活动徽章搜索路径选择，v0.6.6 修改了 ournotes-sim 和 ournotes-search 的歌曲乐队条件及判定条件剪枝，v0.6.8 修正了活动奖励乘法和搜索上界），https://github.com/empty-sekai/ournotes-deck | MIT OR Apache-2.0，保留原 LICENSE-MIT / LICENSE-APACHE |
| nnnotes 0.3.0（公开数据投影、谱面及歌曲时长元数据读取） | `3bf0cd4dffe3ed61af332249c0d26c7cc5614e15`，https://github.com/MetaSekaiLab/nnnotes | MIT；原源码未修改，相关许可随包保留 |
| NumPy 1.26.4 / PyCryptodome 3.23.0 / Pillow 10.4.0 / PyYAML 6.0.3 / setuptools | nnnotes 导入所需的本机运行依赖 | BSD、公共领域/BSD、HPND/MIT 等各自许可；完整声明在 resources/licenses 下 |
| OtoNote（格式与工具研究） | `6140b80cb515c518a754b29ee79ae90400113bb5`，https://github.com/stonesver/otonote | MIT |
| Vue、Vite、TypeScript 与构建依赖 | `web/package-lock.json` 固定安装解析结果 | 各依赖 LICENSE；Vue/Vite 为 MIT、TypeScript 为 Apache-2.0 |
| psutil 7.2.2 | `requirements.txt` | BSD-3-Clause |
| WanaKana 5.3.1 | https://github.com/WaniKani/WanaKana ，锁定于 `web/package-lock.json` | MIT；仅将公开假名机械转写为罗马音，不推断汉字读法或翻译 |
| Tauri 2.12.5 / wry / tao / Tauri CLI 2.12.4 | `desktop/src-tauri/Cargo.lock`、`desktop/package-lock.json` | MIT OR Apache-2.0 等各自许可；完整声明随包保留 |
| CPython 3.12.6 / psutil 7.2.2 | 通过 PyInstaller 6.19.0 打包本机数据适配层 | Python PSF 及附带组件许可、BSD-3-Clause；PyInstaller 采用其完整 GPL 与 bootloader exception 声明 |


随包 resources/licenses 收录许可文本、部分对应源码与组件清单。第三方 Rust 引擎位于 third_party/ournotes-deck，资料投影使用 third_party/nnnotes。登录桥和养成解码所用 MIT 来源及修改见 p5/NOTICE.md。安装钩子参考同作者 GBP-Team 的安装保护。

游戏 Master、曲谱、图片及名称权利归原权利方。运行时按需访问 Moenotes 和 Haneoka 数据源，不将游戏数据、图像、SDK 配置或私人凭据随包分发。Logo 为项目方提供的原图，仅转换为 Windows 多尺寸图标，README 截图仅用于展示界面。图标和截图中的游戏素材不包含在上游代码许可中。ON-Team 自有代码 © 2026 TTZW1001，采用 GNU AGPL-3.0-only，许可全文见仓库 LICENSE 或随包 resources/licenses/ON-Team-AGPL-3.0-only.txt。Logo、游戏数据和 SDK 不在此授权内。对应源代码及构建说明见 https://github.com/TTZW1001/ON-Team/tree/v0.6.1 。

## 0.6.0 登录运行时

随包 resources/auth-runtime/runtime 保留 CPython 3.13 的 LICENSE.txt，以及 cffi、cryptography、grpcio、pycparser 和 typing_extensions 的 dist-info 许可文件。roots.pem 是 gRPC 的公开信任根证书。运行时来自独立导出工具的哈希清单。源码 MIT 许可未授权分发官方 SDK 与应用配置，安装包和便携包均不包含此 XML。无配置时，登录页从 https://github.com/stonesver/ournotes-growth-exporter/releases/tag/v0.2.0-alpha.2 获取 ournotes-growth-source.zip，校验固定摘要后只读取 sdk.bhk.xml。配置保存在本机，不随用户档案导出。
