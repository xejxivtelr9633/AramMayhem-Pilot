# AramMayhem-Pilot · 海克斯大乱斗战术助手

Windows x64 本地桌面助手，面向国服常规海克斯大乱斗。选人阶段比较队内和备选英雄，局内按分段检索强化符文、评估阵容威胁并给出六格出装。界面使用简体中文。

**[版本下载与 SHA-256](https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases)** · [使用指南](docs/guide.md) · [构建与测试](docs/engineering.md) · [隐私](PRIVACY.md) · [MITNC-1.1](LICENSE) · [第三方授权](THIRD_PARTY.md) · [Code signing policy](CODE_SIGNING.md)

## 下载与首次使用

**组队测试版 [v0.16.0-beta.2](https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/tag/v0.16.0-beta.2)** 单独下载，不会通过正式版更新推送。所有成员使用同一测试版，选择相同的连接方式，用 6 位数字码直连房主，房主可设 2～10 人。每人独立开启阵亡伤害记录并设置系数，房间只汇总各自读到的输出。详见[组队操作和网络限制](docs/guide.md#组队伤害测试版)。测试版同样未签名，请保留原版 EXE 并核对测试版发布页的摘要。

从 [GitHub 正式版](https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/latest)下载 `AramMayhem-Pilot.exe`。下载困难时可用 [GH-Proxy 备用下载](https://gh-proxy.org/https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/latest/download/AramMayhem-Pilot.exe)。EXE 未签名，运行前请用 PowerShell 计算 SHA-256，并与 GitHub 发布页上的对应版本核对。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\AramMayhem-Pilot.exe
```

1. 对照该版本公布的摘要。若文件不匹配，请勿运行。旧版 v0.5.1 及更早的安装包包含第三方资料，重新分发这些资料须遵循原权利人的条款。
2. 运行单文件版时，先查看数据使用条件。确认有权使用后选择「是」，联网准备国服统计、中文静态字典和图标。选择「否」可以阅读授权说明，取消则退出。首次准备可能需要几分钟。后续核心推荐离线运行。
3. 新版将数据保存在 `%LOCALAPPDATA%\AramMayhem-Pilot\data`。已有同结构且有权使用的本地数据时，可以在首次运行前把 `cache` 和 `assets` 放在该目录下。不要从其他人处接收可执行文件或私有配置。
4. 对局时使用无边框模式。主窗口首次在左上角打开。点击顶部「调整小窗」，拖动预览窗标题栏移动，拖动边框或四角改变大小。松手自动保存，两种窗口分别记忆。进游戏时默认切到小窗，首次在右上角，之后按你的布局显示。结算时恢复主窗口。小窗默认开启鼠标穿透，点「展开」或系统托盘图标可恢复主窗口。可在「设置 → 客户端」恢复右上角、调整自动小窗、穿透、缩放和不透明度。置顶单独控制。海克斯识别、识别后记录、自动接受对局、手动点击快速换人及 AI 参谋均默认关闭，可在设置中分别启用。请先核实所在区服规则。

## 程序更新

**v0.12.0 起，Windows 单文件正式版支持在程序内更新。** 打开「设置 → 程序更新」，点击「立即检查」。有新版时点击「下载更新」，核对通过后点击「重启并更新」。助手会备份原文件，退出、替换并重新打开，保留原有设置、识别校准和游戏缓存。下载过程中可取消。确认匹配、选人、对局和同步数据时暂缓重启。

**从 v0.11.4 或更早版本升级**，需要按上方下载说明手动换一次 EXE。自动检查默认每 24 小时一次，只提示新版本，不会自行下载或重启。「同步数据」只更新游戏资料。关于备用下载、校验和恢复，请参阅[程序更新说明](docs/guide.md#检查程序更新)。

## 核心功能

- v0.16.0-beta.2 将组队码缩短为 6 位数字，支持异地直连与局域网直连。异地配对使用公共信令及 STUN 服务，仅在直连成功时同步，不提供中继。大窗显示成员的伤害系数、折算本次、折算累计和记录次数。小窗轮播折算累计。改系数后全房同步重算，本机原始伤害和游戏数据保持不变。

- v0.15.2 修复选海克斯时评分条随卡框光效反复收缩的问题。三选一和四选一都保持整排位置稳定，重抽后按新卡更新推理值和胜率。

- v0.15.1 修复底部已选栏的质变奖励漏记。打开「Windows 中文识别兜底」，把鼠标停在游戏底部对应图标上约一秒。遇到「已质变：点亮他们！」这类提示，助手会核对实际获得的海克斯。同图标的奖励需要逐格悬停复核。

- v0.15.0 新增[个人阵亡伤害](docs/guide.md#个人阵亡伤害)。在「设置 → 海克斯识别」单独开启「自动记录阵亡伤害」，默认关闭。阵亡时用 Windows 自带 OCR 核对左上角死亡回放中的金色本人行。小窗显示本次和累计，展开主窗口可看单次最高和本局明细。累计只含读到的战斗，存活脱战的输出可能漏记。

- Windows 版默认使用 Rust 计算敌方威胁、判断流派、规划六格装备并给海克斯评分。扩展缺失或计算报错时，助手会用 Python 重新计算本次请求。无需另装 Rust，原有设置、识别校准和本地缓存可继续使用。

- 「首选英雄」按客户端返回顺序展示个人的两张或三张卡，列出胜率、样本及强化参考。请在游戏客户端选择。选定后自动收起个人卡片，继续显示队伍和公共备选席。四个数据分段均可切换。WeGame 权限不足时保留局内数据采集。
- v0.11.3 修复了 Windows 桌面版同步时卡在「检查数据版本 · 0/2」的问题。统计数据从 GitHub 原站下载，失败时依次尝试 GH-Proxy 和 GitHub 官方接口。版本检查限时 15 秒，可取消，失败后仍可用本地数据。文件下载和图标补齐另计进度，详见[同步说明](docs/guide.md#查看数据同步进度)。
- 选定英雄后，在「本局流派」点选并锁定玩法。以韦鲁斯为例，可选穿甲、特效、法强爆发、法强特效或暴击。默认根据已购成装和已选强化自动判断。换英雄或本局结束后重置。
- 首页「本局推荐」、识别卡片和小窗共用同一套推荐分。已购装备、已选强化、流派和敌方威胁都会影响评分。悬停可查看每一项加减分，旁边的百分比为历史持有胜率。锁定强化后，核心装备与后续针对装一同更新。
- 正式桌面版开启识别后，三选一、四选一的每张已确认卡片底部会显示「推理值」和「胜率」。推理值就是面板里的本局推荐分，满分 100。薄荷绿标出优选。数值条按每张卡片下部的左右内边对齐，整排等高，不拦截鼠标，重抽时只更新对应卡位，选完自动隐藏。可以在「设置 → 海克斯识别」单独关闭卡片显示。
- 已选栏默认显示四格。遇到「质变：混沌」或场地效果等额外奖励，记录第五或第六个海克斯时自动扩为六格。主窗口、小窗、出装、推荐值及最近对局记录同步更新。支持中文、编号、拼音和首字母检索。输入 `zghs` 可查找「珠光护手」并预览选择后的出装。
- 开启「识别海克斯选项」和「自动记录已选海克斯」后，助手会核对游戏底部已选栏。将鼠标停在英雄头像左侧的某个海克斯图标上约一秒，即可单独复核这一格，六格已满也有效。手动锁定或移除的选择优先。图标相似时可用 Windows 中文识别复核提示标题，无法确认就保留原记录。
- 小窗从左到右显示整套六件出装，已购打勾，下一件有亮框。关闭「小窗鼠标穿透」后，可拖动小窗、点击卡片、悬停查看装备详情。购买装备、锁定流派、选择海克斯或敌方换装后，整条路线随主窗口更新。
- 四选一时，若主窗口或自定义小窗挡住图标或卡名，助手会临时切到右上角小窗，选完恢复原布局。在游戏里重抽一张时保留四格，按原位置更新新卡。可在「设置 → 客户端」关闭自动避让。遇到漏识别时请参考[识别状态说明](docs/guide.md#海克斯识别推荐值与自动记录)。
- 动态出装结合核心路线、已买装备、阵容和发育情况，每个调整都带原因。规则在 [config/rules_tags.json](config/rules_tags.json)。
- 本地接口默认只读。仅在对应开关开启时，才可能向本机客户端发送就绪接受请求或由用户点击发起的备选英雄交换请求。局内数据始终只读。程序不注入、不读取游戏内存、不修改游戏文件、不模拟键鼠。
- 可选参谋使用用户配置的兼容接口发送精简对局文本。API 密钥保存在本机明文 `.env`，请勿公开。

## 从源码使用

使用 Python 3.11 及以上版本即可检验源码包。构建完整 Windows EXE 还需 Rust、Cargo 和 Windows x64 编译环境，详见[构建与测试](docs/engineering.md#从干净的检出构建)。这两项操作都不需要游戏资源。

```powershell
git clone https://github.com/xejxivtelr9633/AramMayhem-Pilot.git
Set-Location AramMayhem-Pilot
python -m unittest tests.test_release
python tools/build_windows.py
```

如需运行源码，创建虚拟环境。源码默认可以直接用 Python 计算，如需本地 Rust 扩展，请在安装依赖后运行 `python -m tools.build_native`。阅读[数据使用条件](THIRD_PARTY.md)和[隐私说明](PRIVACY.md)，确认有权按非商业条件使用资料后，再执行含 `--accept-data-terms` 的准备步骤。可附加 `--without-icons` 跳过图标，仅使用文字检索和规则推荐。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[vision,test]"
.\.venv\Scripts\python.exe -m backend.prepare_data --accept-data-terms
.\.venv\Scripts\python.exe -m backend.main --mock --open
```

去掉 `--mock` 使用本机客户端。默认监听 `http://127.0.0.1:8765/`。在面板点击「同步数据」会重新访问数据源和补齐图标。文件损坏时可用 `python -m backend.data_sync --check` 检查。请使用与数据准备相同的解释器和目录。

## 项目许可与数据署名

自 v0.13.1 起，项目原创代码、文档、规则和自绘标志采用 [MITNC-1.1 · MIT + No Capture](LICENSE)。第 2 条按模型训练、研究限制和访问权限等行为界定受限主体，并规定例外。未被排除的使用者可依约使用、修改、分发和商用。复制或分发时须保留版权声明、完整许可、SPDX 标识和适用的权利管理信息。受许可约束的衍生材料在再分发或转授权时仍须遵守该许可。完整条件见 [LICENSE](LICENSE)。

这是源码公开的自定义许可，标识为 `LicenseRef-MITNC-1.1`。它不符合 [OSI 开源定义第 5 条](https://opensource.org/osd)。此前发布的版本保留各自的许可，v0.11.1 至 v0.13.0 采用 [MITNC-1.0](https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/v0.13.0/LICENSE)，[v0.11.0](https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/v0.11.0/LICENSE) 等更早版本按原 MIT 许可发布。

**第三方资料单独授权。** 统计来自 [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data)，遵循 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)，在本机筛选、归一、合并并建立索引，仅供非商业使用。游戏静态资料来自 [CommunityDragon](https://www.communitydragon.org/)，权利归 Riot Games 等相应权利人所有。仓库及新版构建不分发统计快照、游戏图标、派生模板或游戏截图。详见[第三方声明](THIRD_PARTY.md)。

本项目独立开发，未获 Riot Games 或腾讯官方背书。提供产品或使用可选客户端操作时须遵守适用的登记、审核和平台规则。

AramMayhem-Pilot isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

## Code signing policy

**当前发布物未签名。** MITNC-1.1 不满足 [SignPath Foundation 免费签名计划](https://signpath.org/terms)对 OSI 认可许可证的要求。

[签名政策和批准人](CODE_SIGNING.md) · [Privacy policy](PRIVACY.md) · [公开构建记录](https://github.com/xejxivtelr9633/AramMayhem-Pilot/actions/workflows/windows.yml)

欢迎通过 [Issues](https://github.com/xejxivtelr9633/AramMayhem-Pilot/issues) 提交脱敏的复现步骤。提交贡献前请阅读[贡献说明](CONTRIBUTING.md)。
