# 海克斯大乱斗战术助手 · AramMayhem-Pilot

**[下载 Windows x64 正式版 EXE（约 90 MB）](https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/download/v0.2.0/AramMayhem-Pilot.exe)**　·　[版本说明与 SHA-256 校验文件](https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/tag/v0.2.0)

面向国服常规海克斯大乱斗的本地桌面助手。当前发布版本为 **v0.2.0**，内置 **16.24** 数据快照。此仓库用于提供 Windows 发行版和使用说明。GitHub 自动生成的 Source code 压缩包不含应用程序。

## 使用方法

1. 在玩游戏的 64 位 Windows 电脑上下载上方的 `AramMayhem-Pilot.exe`。单文件已内置 Python、离线数据和图标，无需解压或另装 Python。
2. 核对文件后双击打开。第一次启动会将运行组件解压至 `%LOCALAPPDATA%\AramMayhem-Pilot`。没有进入选人或对局时，面板显示等待状态。
3. **选人阶段**查看己方和备战席的胜率、样本量与换人参考。默认选用前 5% 分段，可切换到全体、娱乐或中分。
4. **对局中**输入中文、拼音或首字母查找强化符文，例如输入 `zghs` 查找「珠光护手」。点击锁定后查看出装变化，再点已锁定的符文即可移除。最多记录四个符文。
5. 对照敌方伤害构成、发育领先英雄和回复、护盾等威胁查看下一件装备。所有选择和购买均由玩家在游戏内完成。

若选人阶段提示权限不足，助手仍会独立尝试读取对局数据。缺少 WebView2 时，可按窗口提示使用默认浏览器。关闭助手主窗口会停止它启动的本地服务。

## 文件核对

此版本未进行代码签名。请从上方发布页获取文件。可在下载目录的 PowerShell 中执行以下命令核对 SHA-256。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\AramMayhem-Pilot.exe
```

预期值为 `b6f8b1e45a0a64a257e903cd94f0a845a61900619a6043ded48a42435ac9e30e`。如果校验不一致，请勿运行。

## 数据与隐私

- 默认只读本机客户端和对局接口。核心推荐在本地计算，不读取游戏内存、不注入、不修改游戏文件、不模拟操作、不进行文字识别。
- 手动同步数据时会联网。图标识别和 AI 参谋默认关闭。图标识别需无边框模式和区域校准。启用并配置 AI 后，会把用于建议的对局文字摘要发送至你指定的模型服务。请勿公开配置文件或密钥。
- 本版本使用模拟数据进行测试，尚未在国服真实对局中验证。游戏更新可能影响数据和接口，推荐仅供参考。

## 来源与署名

国服统计及出装基线来自 [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data) 的 [data-v28 常规模式快照](https://github.com/czgreat/aramhex-data/blob/data-v28/patches/16.24/normal/meta.json)，适用 [CC BY-NC 4.0 署名—非商业性使用](https://creativecommons.org/licenses/by-nc/4.0/)。已进行筛选、标识归一、字典合并、拼音索引、平滑排序与规则推导。请保留署名、许可及修改说明，仅作非商业使用。

游戏静态数据与图标经 [CommunityDragon](https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/zh_cn/v1/) 获取。游戏名称、内容和图标的权利归 Riot Games 等相应权利人所有。本项目为独立工具，未经 Riot Games 或腾讯官方背书。Python、WebView2、Tailwind CSS 等组件的许可与声明随程序附带。
