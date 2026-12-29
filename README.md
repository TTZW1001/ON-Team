<div align="center">
  <img src="desktop/src-tauri/icons/icon.png" width="100" alt="ON-Team">
  <h1>ON-Team</h1>
  <p>OurNotes 港澳台服 Windows 本地配队助手</p>
  <img alt="版本 0.6.8" src="https://img.shields.io/badge/version-v0.6.8-26734D">
  <a href="LICENSE"><img alt="AGPL-3.0-only" src="https://img.shields.io/badge/license-AGPL--3.0--only-465366"></a>
  <img alt="Windows x64" src="https://img.shields.io/badge/Windows-x64-0078D4">
  <img alt="Tauri 2" src="https://img.shields.io/badge/Tauri-2-25687B">
  <img alt="Rust" src="https://img.shields.io/badge/Rust-core-984724">
  <img alt="Vue 3" src="https://img.shields.io/badge/Vue-3-438568">
</div>

## 下载安装

[下载安装版](https://github.com/TTZW1001/ON-Team/releases/download/v0.6.8/ON-Team-v0.6.8-win64-setup.exe) · [下载便携版](https://github.com/TTZW1001/ON-Team/releases/download/v0.6.8/ON-Team-v0.6.8-win64-portable.zip) · [SHA256 校验文件](https://github.com/TTZW1001/ON-Team/releases/download/v0.6.8/SHA256SUMS.txt) · [版本说明](https://github.com/TTZW1001/ON-Team/releases/tag/v0.6.8)

推荐 Windows 11 x64 和 WebView2 Runtime。选择下列一种即可。下载后可使用 PowerShell 的 `Get-FileHash` 与 `SHA256SUMS.txt` 核对。

- **安装版** 运行 `ON-Team-v0.6.8-win64-setup.exe`，按中文向导选择目录。退出后可覆盖升级。卸载默认保留 `%LOCALAPPDATA%\io.github.ttzw1001.onteam`。安装位置请避开数据目录和便携版目录。
- **便携版** 完整解压 `ON-Team-v0.6.8-win64-portable.zip` 到可写目录，保留 `portable.flag`，启动 `ON-Team.exe`。升级时退出程序，将旧版整个 `data` 文件夹复制到新解压的程序旁。

## 第一次使用

首次准备游戏资料需要联网。已有有效缓存时可继续使用本地资料。

![首次建库](docs/screens/welcome.png)

1. **登录游戏账号** 打开登录页，等待首次自动配置完成，输入港澳台服邮箱和密码，由本人发起读取。此操作可能使游戏客户端退出登录。同步以账号返回的养成为准，未读到的项目保留。未匹配的记录等待资料更新。
2. **导入档案** 选择 OtoNote 导出的 JSON 或 ON-Team 养成档案。
3. **手动创建空白卡库** 按角色、卡名、编号或稀有度筛选，分别勾选成员和留影。新增时留空采用对应最低合法值，批量编辑时留空保留原值。另可设置乐器、角色评级和 TGW。手动建库默认乐器未持有，评级和 TGW 从最低值开始。
4. **从旧版导入数据** 先关闭旧程序并备份，选择实验版、正式版或包含 state 和 baseline 的数据目录。迁移保留养成历史和可用资料，已有偏好优先，已有卡库不会被覆盖。

![卡库批量管理](docs/screens/cards.png)

从「已拥有」进入单卡养成编辑。点击底栏的「添加与管理」，用右上方的「管理」菜单切换添加、批量养成或移除，也可以导出或导入当前养成档案，覆盖成员、留影、乐器、角色评级和 TGW。导入可撤销。需要保留历史、偏好及待映射记录时，请退出后备份完整数据目录。

![已拥有卡牌](docs/screens/owned.png)

<details><summary>深色主题预览</summary>

![深色主题下管理卡牌](docs/screens/cards-dark.png)

</details>

首次建库后程序会在后台缓存成员和留影缩略图，优先加载当前页面。下次打开会复用已校验的本地图片。新版本卡图、已清除或失效的缓存需要联网更新。图片不可用时仍可按名称或编号操作。

## 登录组件

![登录更新](docs/screens/login.png)

安装版和便携版均内置登录运行时，无需另装 Python 或导出工具。第一次打开登录页时，若本机没有配置，程序会从 [上游 GitHub 发行页](https://github.com/stonesver/ournotes-growth-exporter/releases/tag/v0.2.0-alpha.2) 自动获取约 40 KB 的源码压缩包，校验 SHA256，仅取出港澳台渠道配置。不会执行下载的代码，不会向 GitHub 发送账号、密码或卡库。若 GitHub 暂不可用，可稍后重试，或用文件导入和手动建库。

配置保存在 `%LOCALAPPDATA%\ON-Team-Components`，同一 Windows 用户的两个版本共享。组件校验不会登录。密码可选用 Windows 凭据管理器保存，随数据路径隔离，迁移后需重新登录。卸载前可在登录页忘记凭据。

## 配队和限制

自由演出勾选「比较多首歌曲」后，可选择「全部乐队」或单个乐队。等级按所选难度筛选，包含上下限。例如，比较难度选 EXPERT，最低等级选「不限」，最高等级选 Lv.26，即可比较所有 26 级及以下的 EXPERT 谱面。展开「歌曲例外」，可搜索并排除某首 25 级的歌，也能保留某首 27 级的歌。例外按难度保存，仍受乐队筛选限制。选回「按等级」即可取消。曲目较多时可先用限时模式查看候选。

添加至少五张成员和五张留影，补齐必要养成，再选择歌曲、难度、演出模式与目标，开始自动配队。支持自由演出、挑战演出、试炼乐曲和激奏舞台。收益与评级均为模型估算。旧资料或未知规则可能缩小可用卡池。不限时也可能因 LUCK 区间重叠或跨名次搜索范围有限而无法证明全局最优。

选择「活动徽章最多」时，助手会联合搜索成员和留影搭配。无 Miss 时，快速候选会提前显示预计徽章数和道具加成。搜索仍在进行时，候选排名可能变化。

自由演出和挑战演出会同时显示入选队伍的预计活动 PT 和活动徽章，排序仍按所选目标。选择「挑战 PT 获取最多」时也会显示挑战 PT。只有活动资料能确定徽章奖励时才显示徽章数。

从 v0.6.2 起，助手可识别规则表中间插入或重排的记录，校验新歌评级组和已支持的队长技能目标组合。新增技能暂不支持时，相关卡牌的养成会保留，配队页按演出模式提示排除情况。共享计算规则不兼容或资料校验失败时，继续使用上一次有效资料。

资料接口限流时，程序会显示预计重试时间。启动或启用新资料时，程序会用本机保存的养成记录自动补回已收录的卡牌。可撤销本次卡库更新。需要手动重试时，打开「管理卡库 → 登录更新 → 用本机资料重新匹配」，无需再次登录。

## 开源许可

ON-Team 自有代码 © 2026 TTZW1001，采用 [GNU AGPL-3.0-only](LICENSE)。第三方代码按各自许可证使用。Logo、游戏角色、图片、商标、游戏数据和 SDK 不包含在本项目代码授权内。

## 致谢

感谢 [ournotes-deck](https://github.com/empty-sekai/ournotes-deck) 的模拟与搜索、[nnnotes](https://github.com/MetaSekaiLab/nnnotes) 的资料处理、[OtoNote](https://github.com/stonesver/otonote) 和 ournotes-growth-exporter 的档案与读取实现，以及 Moenotes、Haneoka 的资料服务。桌面安装与产品整理参考 GBP-Team。详见[第三方声明](THIRD_PARTY_NOTICES.md)和[读取组件说明](p5/NOTICE.md)。

## 独立构建

仅源码构建需要预备匹配 `p5/component-pin.json` 的独立运行时。将获准使用的 `FILES.sha256.json` 和对应 `runtime` 置于工程根目录的 `local-runtime` 下，不放入 SDK 或账号文件。该目录不纳入 Git。


Windows x64、VS 2022 C++ 工具链、Rust stable MSVC、Python 3.12、Node.js 22+。在隔离 Python 环境中执行以下命令。首次安装依赖及 Tauri NSIS 工具需要联网。

```powershell
python -m pip install -r requirements.txt
npm ci --prefix web
npm ci --prefix desktop
python -X utf8 build.py
```

构建结果位于 release，单独体验程序须保留旁边的 resources。构建脚本复用 target，默认并发 3，开始每个大型步骤前检查 20 GiB 剩余空间。测试资料不入库。运行 `python prepare_tests.py` 和 `python -m pytest -rs`。准备脚本会按摘要校验并下载缺少的基线，也可以预先将旧版 baseline/public 的两份 JSON 放入 build/baseline/public。完整历史回归另需相应时间点的公开资料快照和外部组件。请参阅 [变更记录](CHANGELOG.md) 和 [第三方声明](THIRD_PARTY_NOTICES.md)。
