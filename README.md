# ON-Team

Windows x64 本地配队助手。支持自由、挑战、试炼和激奏舞台。当前内部验收版为 0.5.9-alpha.6，尚未公开发行。评分、活动收益和推荐队伍依赖当前资料、有效卡池和输入条件。不限时搜索仍可能因随机区间或跨名次证明条件未满足而不能证明全局最优。

## 安装与迁移

- 需要 Windows 11 和 WebView2 Runtime。先用 PowerShell 的 Get-FileHash 对照 SHA256SUMS.txt。
- 安装版运行 win64-setup.exe，选择安装位置。升级前退出程序，重新运行安装器。数据保存在 %LOCALAPPDATA%\io.github.ttzw1001.onteam。卸载默认保留数据。请勿将安装路径指向便携版或用户数据目录。
- 便携版将 win64-portable.zip 完整解压至可写目录，保留 portable.flag，运行 ON-Team.exe。升级时解压到新目录，关闭程序后复制整个 data 目录。不要将自己的 data 目录再打包分发。
- 第一次启动展开“从旧版导入数据”，选 OurNotes 实验版、正式版或手动选择原数据目录（含 state 和 baseline）。先备份并关闭旧程序。迁移会校验卡库、复制养成历史和有效资料，保留已有目标偏好，不覆盖已有卡库。多份档案不会自动合并。便携版同样可从旧版导入。
- 新用户从 OtoNote JSON 建立卡库。首次下载资料需要联网。账号读取需要另外配置，仅在已有卡库中主动触发。Windows 凭据按数据路径隔离，不导出密码、令牌或复制原凭据。更换路径后需要自行重新登录。旧凭据仍在原凭据管理器中。
- 可选组件须自行合法取得，目录需含匹配清单 FILES.sha256.json、runtime 和 sdk.xml 或 sdk.bhk.xml。在源码目录运行 `python install_component.py "组件路径"`，便携版追加 `--portable "解压后的 ON-Team 目录"`。只安装校验过的运行时和配置。卸载后若不再需要记住的账号，请在卸载前使用忘记功能。SDK 和外部 Python 运行时不随包分发。
- 不支持从空白手工建库、任意新增未持有卡牌或完整档案一键导出。备份请退出程序并复制数据目录，妥善保管个人数据。

## 独立构建

Windows x64、VS 2022 C++ 工具链、Rust stable MSVC、Python 3.12、Node.js 22+。在隔离 Python 环境中执行以下命令。首次安装依赖及 Tauri NSIS 工具需要联网。

```powershell
python -m pip install -r requirements.txt
npm ci --prefix web
npm ci --prefix desktop
python -X utf8 build.py
```

构建结果位于 release，单独体验程序须保留旁边的 resources。构建脚本复用 target，默认并发 3，开始每个大型步骤前检查 20 GiB 剩余空间。测试资料不入库。运行 `python prepare_tests.py` 和 `python -m pytest -rs`。准备脚本会按摘要校验并下载缺少的基线，也可以预先将旧版 baseline/public 的两份 JSON 放入 build/baseline/public。完整历史回归另需相应时间点的公开资料快照和外部组件。请参阅 [变更记录](CHANGELOG.md) 和 [第三方声明](THIRD_PARTY_NOTICES.md)。
