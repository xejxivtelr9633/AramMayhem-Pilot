# 工程与验收说明

[返回使用说明](../README.md)

## 数据口径

同步流程按 [上游约定](https://github.com/czgreat/aramhex-data/blob/main/AGENTS.md) 从 `latest.json` 读取 `seq` 和 `path`，固定到同一 `data-v{seq}`。检查 `meta.json` 和每张统计表的 SHA-256，核对版本、模式、分段别名和英雄集合。下载源列表在 `backend/sources.py`。

Windows 桌面宿主用后端的标准输入管道通知窗口退出。`backend.refresh` 创建同步子进程时将其标准输入接到 `DEVNULL`，让窗口关闭监听和同步互不阻塞。同步任务通过独立的标准输出管道报告进度。复测时保持桌面宿主的输入管道打开，确认收到首条带来源的进度，再检查取消、重试和窗口退出。

统计下载默认依次尝试 GitHub Raw、[GH-Proxy](https://gh-proxy.com/docs/quick-start) 和 GitHub Contents API。每个文件在每条线路最多尝试一次。只请求固定公开仓库中的清单和指定批次文件，禁止跳转。每份清单最多 512 KiB，每张统计表最多 64 MiB。SHA-256 用于核对数据和清单是否一致，代理提供清单时也需信任该代理。程序更新查询和 CommunityDragon 文件不经过 GH-Proxy。

| 数据 | 合并规则 |
| --- | --- |
| 分段 | 根目录表示 `all`，其余使用 `bands/casual`、`bands/mid` 和 `bands/high`。`top` 为 `high` 的别名。分段切换影响英雄、备战席和符文统计 |
| 强化符文 | 以 `modeName == "KIWI"` 的 `augmentList` 路径尾段对齐 `augmentNameId`。再用数字编号与 `AugmentPlatformId` 及国服统计核对。排除 `meta.excluded_augments` 中的编号 |
| 中文说明 | 当 `summaryDescription` 为空时，以模式定义 `DescriptionTra` 对应国服词条。解析固定值、百分比、随等级变化的端点与可识别的计算项。未求值的属性加成、任务进度和特殊表达式保留提示。只读取数据，不执行表达式 |
| 统计 | `hero_augments[英雄编号][符文编号]` 中的实际 `wins`、`games`、`win_rate`、`low_sample` 分开保留。首选和备选参考用 `(wins + 300 × 英雄分段胜率) / (games + 300)`，可靠样本优先。本局流派和对局面板使用下文的动态评分 |
| 装备 | `items.json` 结合 `item_metadata.json` 的 `complete_equipment`、商店状态、专属限制与鞋类标签确定可购买池。对局中的升级品映射回基础成装。历史条目可用于识别，不能直接加入推荐池 |
| 核心路线 | `core_builds[英雄编号][0].items` 提供三件套。批次 28 的来源已按英雄优先前 5% 样本，部分使用全体。当前四档共用该表，避免虚构四套分段路线 |
| 命运之武器 | `hero_augment_items[英雄编号]["3081"].items[n].item` 表示一个候选首件。按顺序取第一个可用且符合出装约束的候选，缺失时沿用常规核心 |

批次 28 的模式池共 244 项，排除 1337 和 3176 后共 242 项，其中银色 71、金色 99、棱彩 72。装备字典 863 条，满足成装或升级鞋筛选的有 115 条。具体样本限制见 [上游版本元数据](https://github.com/czgreat/aramhex-data/blob/data-v28/patches/16.24/normal/meta.json)。

## 本地计算与状态

### Rust 推荐内核

Windows 发行版从 `backend/engine/_pilot.pyd` 加载 [Rust 内核](../rust/engine/src/port.rs)，入口在 [execution.py](../backend/engine/execution.py)。四个步骤共用一套数据接口。

| 步骤 | 输入与输出 |
| --- | --- |
| `assess` | 根据敌方等级、战绩、物品价值和属性计算物理与魔法占比、四项威胁分和领先敌人 |
| `choose` | 手动锁定优先，其余根据成装和强化判断流派。同分沿用英雄常规路线 |
| `plan` | 按流派核心、已购装备、互斥组和反制需求规划六格，返回装备编号和推荐依据 |
| `rank` | 一次计算本英雄全部可用强化的分数、理由和排序，首页、搜索、三卡和小窗使用同一份结果 |

Python 仍负责中文与拼音索引、英雄编号解析、数据加载、服务、识别和界面通信。拼音词典仅在生成强化索引时加载。静态装备规则、流派、英雄与分段样本在首次使用时转换成 Rust 表，更新数据会重建相关实例。评分缓存按分段、流派、锁定状态、强化、已购物品和敌方威胁区分。

若原生扩展缺失、版本不兼容或返回异常，当前引擎改用 [Python 参考实现](../backend/engine/decisions.py)，立即重算失败的调用。数据更新后新实例会重新尝试加载。排查兼容性时，可在启动进程的环境中设置 `ARAM_MAYHEM_ENGINE=python`。删除该变量即可恢复默认行为。推荐函数不收集玩家账号或密钥。

#### 离线核对

安装测试依赖并准备好获准使用的本地数据后，可运行以下命令。第一行只编译扩展并测试，第二行比较两条路径，第三行轮换 16 组状态测量实际调用耗时。整个过程不启动游戏、窗口或本地服务。

```powershell
python -m tools.build_native
python -m pytest -q tests/test_rust_engine.py tests/test_build_engine.py tests/test_playstyles.py
python -m tools.benchmark_engine
```

额外安装 [Rust Anything 6.3.0](https://github.com/erkamyaman/rust-anything/releases/tag/v6.3.0) 并加入 PATH 后，在 Python 3.12 环境执行 `python -m tools.replay_decisions`。脚本基于离线夹具和本地缓存创建私有录制，验证四个函数的返回值、异常类型和消息，再执行差异检查、门禁、摘要校验和影子对照。脚本会确认重放的 `port.rs` 与正式构建相同。请勿上传 `.build/rust-anything/` 的录制、对局样本或报告。验证工具仅供开发时使用。

可选参数 `--bench` 测量验证工具生成的通用绑定。它在每次调用时转换完整的规则表，出装和流派判断的开销较大。发行版使用[单独的 PyO3 绑定](../rust/engine/src/lib.rs)，重用已准备的表。实际耗时以 `tools.benchmark_engine` 为准，包含入参、计算和返回数据转换，不含截图、游戏轮询及界面绘制。

`backend/runtime.py` 在单个事件循环中维护对局、分段、四至六个已选符文槽和递增版本号。两组采集独立运行。同步进程写入临时文件，校验通过后用原子替换发布缓存。数据变化时以小块传回主进程。WebSocket 每个订阅者只排队最新的完整状态，慢页面不会阻塞其他页面。浏览器本地检索已加载的拼音目录，只有单条搜索结果才向本机请求无副作用的出装预览。

同步进程用空路径区分进度消息与数据库记录，进度通过同一管道及时刷新。清单、文件、数据库、加载、图标和索引各有进度区间，按实际完成量递增。文件池按完成顺序计数。图标处理进度按 200 毫秒间隔合并，末条必发。面板的 `state.sync` 提供 `percent`，运行时还包含 `stage`、`done`、`total`。前端仅在连续收到标记为 `progress_only` 的更新时跳过其他区域的重绘，首次连接和漏帧后仍完整渲染。

- 客户端读取 `GET /lol-gameflow/v1/gameflow-phase`，在就绪时读取 `GET /lol-matchmaking/v1/ready-check`，在选人时读取 `GET /lol-champ-select/v1/session`。备选席支持 `benchChampions` 对象和 `benchChampionIds` 数字列表。令牌只用于回环连接。读取权限错误通过非阻塞横幅提示。
- 首选卡与备选席分开处理。参考[游戏的英雄卡机制](https://support.riotgames.com/zh-cn/league-of-legends/gameplay/aram-game-mode)和[社区维护的 LCU 接口表](https://lcu.kebs.dev/)。检查本人选人动作及座位状态，个人选择期间只读 `GET /lol-lobby-team-builder/champ-select/v1/subset-champion-list`。若不可用，尝试 `GET /lol-champ-select/v1/pickable-champion-ids`，仅接受两三个互异的正整数且排除与备选席重叠的回退结果。选择期间不发放换人票据，不提交首选动作。实际返回依赖区服和客户端版本。
- 首次安装时游戏连接只读。仅在对应功能开启后允许两种客户端写操作。通过 `GET /lol-gameflow/v1/session` 校验 [海克斯大乱斗队列 2400](https://static.developer.riotgames.com/docs/lol/queues.json)。队列尚未分配或就绪检查时会话尚未建立，可从 `GET /lol-lobby/v2/lobby` 复核队列和阶段。拒绝已知的其他队列、自定义或排位，拒绝凭据失效、重定向和未知状态。详情参见 [Riot 关于客户端接口的说明](https://developer.riotgames.com/docs/lol#league-client-api)。
- 自动接受要求就绪状态仍为 `InProgress`，本人响应为 `None`，没有隐藏就绪弹窗的标记。二次检查后每轮最多发送一次 `POST /lol-matchmaking/v1/ready-check/accept`，即使超时也不重发。
- 快速换人要求有效的选人会话票据和明确的面板点击。串行复核本人的座位、当前英雄、选人阶段、队列和目标仍在备选席，发送前撤销票据。仅发送 `POST /lol-champ-select/v1/session/bench/swap/{championId}`。模拟模式只对副本作交换。
- [Live Client Data API](https://developer.riotgames.com/docs/lol#game-client-api) 仅访问 `GET https://127.0.0.1:2999/liveclientdata/allgamedata`。本机游戏连接关闭证书校验，同时禁用代理和重定向。外部数据及远程模型保持 TLS 校验。单次短暂丢包保留上次有效对局。
- `FedWeight = clamp(1 + 0.08 × (击杀 − 死亡) + 0.03 × 助攻 + 0.05 × (等级 − 敌方平均等级), 0.6, 1.8)`，达到 1.35 标记领先。按百分之一为单位累加，避免边界浮点误差。
- 每名敌人的压力为 `(600 + 110 × 等级 + 可见装备总价) × FedWeight`。基础物理占比来自英雄及定位规则。纯物理／法术装备按 86% 装备方向加 14% 英雄先验分摊，混合及防御装备沿用英雄先验。两类加权总和给出威胁条占比。
- 暴击、回复、护盾和坦度依据英雄名单及装备标签得到个人强度 0–1。每项累加 `(18 + 90 × 个人压力占比) × 个人强度`，四舍五入并封顶 100。系数为可审计的启发式参数，不能还原真实伤害或敌方钱包。
- 已购装备占用实际格数。核心、强联动、针对、鞋类和常规补位都经过定位、商店及互斥检查。巨蛇之牙直接针对护盾。当前版本影焰只作为法系低血量爆发备选，面板提示其不削盾。

## 流派和动态评分

- `backend/engine/playstyles.py` 按英雄内部标识和基础定位提供流派。每条路线限定装备、关键成装和相关属性。优先使用英雄专属开局或符合路线的分段核心样本，再用流派内的在售装备补位。角色切换还会同步更新针对装备、预览和参谋白名单。
- 自动判断按每件标志成装 4 点、每个明确的流派强化 3 点比较可选路线。领先路线并列或均无信号时按原英雄基线。手动锁定后保留当前路线，直到解除、英雄改变或本局结束。选人和局内通过英雄编号和本局票据关联，票据失效时拒绝旧面板的请求。
- `backend/engine/synergies.py` 解析物品分类和数值，并补充灼烧、咒刃等效果。仅实际购买的装备计入，形态变化后的装备编号先归一。强化按 `config/rules_tags.json` 的编号关联效果，另列明确冲突和强组合。对旧版用户配置，在内存中合并新版分组并保留旧版默认值以外的增删，无需改写文件。新条目缺乏规则时仍保留统计。
- `backend/engine/offer_advisor.py` 生成一份评分表，供首页、搜索、识别和小窗复用。英雄起分为 50 加上 `clamp(330 × (胜场 − 场数 × 英雄基准胜率) / (场数 + 先验场数), −28, 28)` 的取整结果。通常用 300 场平滑，小样本用元数据中的样本门槛并扣 4 分。英雄样本混合了各种玩法，故自动识别流派后保留起分偏差的 80%，手动锁定后保留 55%。
- 已购装备同属性加分最多 12 分，单件散件只计 2 分，直接满足装备条件加 14 分。已选强化同属性加 7 分，明确强组合加 11 分，明确冲突扣 22 分。敌方威胁达到门槛后只计最相关的一项，按等级折算，最高 12 分。锁定流派的主属性加 15 分、次属性加 8 分，自动推断时分别加 6 分和 3 分。最终限制在 0–100 分。分值为启发式排序依据，统计值另行展示。
- 分段、英雄、流派、已选强化、已购装备或生效的威胁变化会刷新评分。只改变游戏时钟时复用结果。同步成功后新服务拥有独立缓存。状态中的 `top` 给出首页顺序，`recommendations` 携带各稀有度前 12 项的评分明细，`values` 包含所有可搜索未选项的分数。识别组在副本上按原位置高亮，无样本、已选及碰撞组均不参与最高分比较。

## 本地面板接口

服务只绑定回环地址，限制 Host 与浏览器 Origin。面板更改本地设置及测试模型接口时，须提供同源请求头、JSON 正文和当前服务的临时令牌。模型密钥仅保存在本机配置目录的 `.env`，不会返回到面板。变更模型服务地址后不沿用旧密钥。连接测试可在未启用参谋时独立使用。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/state`、`/api/assets` | 完整状态与本地图片索引 |
| GET | `/api/search?q=zghs` | 当前英雄和分段的搜索，支持 `rarity` 和 `limit` |
| GET | `/api/catalog?champion=222&tier=high` | 浏览器的本地搜索目录 |
| GET | `/api/preview/1048` | 临时加入一个符文后的方案，不改变槽位、不触发参谋 |
| GET | `/api/bench/157/preview` | 预览当前备选席中指定英雄的胜率差和三个强化符文 |
| GET | `/api/panel` | 本地面板使用自定义头请求临时会话令牌 |
| POST | `/api/client/settings` | 分别设置 `auto_accept` 和 `quick_swap`，仅接受布尔值，当前状态从 `/api/state` 读取 |
| POST | `/api/bench/swap` | 校验选人票据 `ticket` 和数字 `champion_id` 后申请换人 |
| POST | `/api/playstyle` | 面板令牌、数字 `champion_id`、`state.style.ticket` 对应的 `ticket` 和可选流派的 `style` 编号。`auto` 解除锁定，仅修改本局本地推荐 |
| GET / POST | `/api/vision/settings` | 读取或保存识别、`windows_ocr` 兜底、自动记录开关、显示器与校准位置。校准只传数值标记 |
| GET | `/api/vision/history` | 当前用户配置目录下最近 10 局的时间、英雄和已选强化 |
| POST | `/api/vision/history/clear` | 清空已存历史，保留本局已选槽位 |
| POST | `/api/tier` | `{"tier":"mid"}` |
| POST / DELETE | `/api/augments` / `/api/augments/1048` | 锁定时发送 `{"id":1048}`，移除时仅用路径编号 |
| POST | `/api/sync` | 后台同步游戏资料，重复触发时沿用已有任务 |
| POST | `/api/update/settings` | `{"enabled":false}` 关闭自动检查。正式模式下即时保存，要求面板令牌 |
| POST | `/api/update/check` | `{}` 手动检查一次，要求面板令牌。返回 202 与当前状态，结果通过 WebSocket 推送 |
| POST | `/api/mock/phase` | 仅模拟模式，接受 `{"phase":"CHAMP_SELECT"}` 等四种状态 |
| GET / POST | `/api/coach/settings` | 读取不含密钥的连接摘要，或保存并立即切换参谋 |
| POST | `/api/coach/test` | 不保存草稿，仅使用短测试文字测量首字延迟 |
| POST | `/api/coach/tiebreak` | `{"ids":[1048,3081]}`，候选须互异且未锁定 |
| WS | `/ws` | 首个消息和后续更新均为 `{"revision":数字,"state":完整状态}` |

## 程序版本检查

程序、Windows 文件属性和发布工具共用 `pyproject.toml` 的版本号。正式模式启动约 10 秒后评估检查时间。上次尝试至今不足 24 小时则复用本地记录，连续运行也会定期检查。手动检查可跳过等待，同一时间多个请求共用一次检查。切换自动检查不会改写旧版严格校验的 `settings.json`。退出时取消计时器及未完成的网络请求。

检查任务只读取本仓库的 [GitHub 正式版接口](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)，保留 TLS 校验，禁止重定向，响应上限 256 KiB，总时限 8 秒。只接受含有唯一已上传目标 EXE 的非草稿正式版，按 `v主.次.补丁` 数值比较。状态写入 `state.update`，不触发推荐重算或参谋请求。

### 单文件桌面版的更新流程

- `DesktopUpdate.cs` 只接收本机内置面板发出的固定命令。下载请求限定为数字版本号和预设来源，不接受路径、网址或命令行参数。演示、源码、外部浏览器及文件夹版不能触发替换。没有新增安装或关机 HTTP 接口。
- `backend.upgrade_worker` 由桌面窗口直接启动。它复核本机服务状态，并通过 GitHub 正式版接口重新取得 [发布文件摘要](https://docs.github.com/en/rest/releases/assets#get-a-release-asset)。仅下载指定的更高版本。可选 GH-Proxy 仅传输文件。下载不超过 256 MiB、限时 10 分钟，最多两次跳转到指定的 GitHub HTTPS 文件节点。完成后核对文件长度、SHA-256 及 Windows x64 文件头。校验只能确认与 GitHub 发布文件一致，签名状态见[签名政策](../CODE_SIGNING.md)。
- 用户确认重启后，更新进程复核文件、备份原程序并再次查询本地对局和同步状态。仅在窗口通过私有管道确认并退出后才开始替换。工作进程只处理启动它的父进程对应的 EXE，保留指定端口。新版在首次面板数据就绪后写回加载标志。明确启动失败时尝试回退，无法确认时保留原备份，不强制关闭进程。

更新模块的离线测试可单独运行 `python -m pytest tests/test_updates.py tests/test_upgrade.py`。Windows 管道测试使用独立的回显程序，无需游戏数据，不启动助手。

## 图标与参谋

v0.11.4 针对心之钢等带有彩色光效的卡面，区分暗色卡面轮廓与亮框在背景中形成的孔洞。光效压缩暗区时，按内框宽高比 368∶640 和可见底边估算顶边，再检查上方亮框的宽度和厚度、侧边与暗色背景。验证通过后，用同一组位置截取图标、标题和属性碎片标签。标题区域高度不超过 26 像素时，常规识别无结果可再尝试一次灰度锐化，仍共用每张卡 250 毫秒的文字识别时限。

识别线程按屏幕高度截取中央卡片区域。一次采样包含整排，按暗色内框、顶部亮边、轮廓比例、中心与间距判定三卡或四卡。单张上边缘受遮挡时核对两侧边线和暗色背景。v0.10.1 同时支持遮住一条侧边，要求其余侧边和上下亮边均能验证。若本助手窗口同时盖住图标与标题的中央区域，先按一个完整卡框和标准间距检查居中排列，再逐一核对其他可见位置的边框和底色。至少验证两个可见卡位后才允许给遮住的卡片保留空位，不对空位识别或评分。从 v0.10.2 起，放大的小窗即使打断四卡中两张的顶边，也可用两张完整卡确定位置，再核对其余卡位的侧边、暗底和遮挡范围。不会将整块画面交给文字识别。未找到卡框时，只有用户校准的三卡区域可回退到纯图标匹配。旧版手动校准与已选栏位置仍会保留。

从 v0.10.3 起，检测到四卡后，保存同一画面尺寸下的四个卡框位置。下一帧优先对照原位置和高度检查卡框，避免重抽边缘卡时把偏移半个卡距的三张误认为居中三选一。通常要求至少两个完整轮廓。若有已核实的面板遮挡，也允许一个完整轮廓加独立核实的边框。未核实的卡位保留空格并清空该格匹配结果。相似图标组内的排序变化不打断确认，组内缩小到唯一编号仍须两帧一致。整排短暂消失一至两帧时跳过三卡备用坐标和已选栏检查。第三帧仍无卡框时清除位置。居中的三卡布局可直接替换四卡。

图标先按全池低分辨率特征筛选。边框提示与图案冲突时，在全池中复核。低置信度、相似图案、图标缺失时，若 `windows_ocr_fallback` 生效，在独立采集线程用 Windows.Media.Ocr 简体中文语言包核对标题小图。用标准化卡名与本地模式池做精确匹配，近似匹配仅在已有图标候选内允许一个字符差别，保留有歧义的结果。属性碎片可通过下方标签形状或卡名后缀排除。缺语言包、系统拒绝访问或识别超时时，自动回到图标匹配。系统文字识别不得保存或上传画面，面板仅接收校验后的候选编号与状态。

参谋设置页独立加载。请求带面板自定义头时，同一次本机读取可取得写操作令牌。读取和测试不阻止表单输入与保存。读取、取得令牌、保存确认和测试分别有截止时间，写操作不自动重试。过时的关闭事件和读取结果不能清空已经重开的表单。识别设置与历史并行读取，历史失败不影响开关。

大卡片使用 `augmentLargeIconPath`，已选栏使用 `augmentSmallIconPath`。界面保留三张或四张选项的原始顺序，直接复用本局动态评分。所选分段无样本时查询全体。至少两张身份明确、未选且具有有效样本的卡片才标最高分，碰撞组不参与高亮。

采集要求本局数据有效且核实窗口属于游戏进程，选定显示器的卡片区域需落在游戏窗口内。v0.10.1 允许桌面助手在前台时继续识别。桌面宿主通过子进程环境传递自身 HWND。后端核对父进程、可见性、最小化状态和窗口边界，用 [WindowFromPoint](https://learn.microsoft.com/zh-cn/windows/win32/api/winuser/nf-winuser-windowfrompoint) 与 [GetAncestor](https://learn.microsoft.com/zh-cn/windows/win32/api/winuser/nf-winuser-getancestor) 核对未被遮住的图标与标题采样点属于同一个游戏窗口。采样前后复查前台窗口和遮挡区域，变化时丢弃该帧。遮住的助手区域在定位和识别前被屏蔽。浏览器或其他程序获焦时暂停采集并保留可点击候选，恢复后重新验证。

桌面助手获焦时只检查选项，不读取已选栏或使用额外校准框。游戏获焦且开启自动记录后，选项消失两帧时在左半屏底部 22% 高度的区域中匹配最近候选。检查区域必须在游戏窗口内。已校准时按槽位小框检查图标。原有四格标记符合上三下一布局时，按行距和列距推导另两格，不改写校准文件。手动补记优先，手动移除的编号本局被抑制。识别和保存失败不阻塞核心逻辑。

- 最近 24 秒有候选时，优先根据暗底、长宽比及上、下、左边框定位已选栏。按实际边框尺寸推算上下两排各三格。匹配时保留小图标的半透明纹理，第三、六格分别避开英雄头像圆环和等级徽章。没有定位到已选栏时仍可在限定区域搜索近期候选。通常需要一个新图标和候选相符且连续两帧一致。曾明确识别到「质变：混沌」（1243）且出现两个相邻新图标时，要求已有槽位按序相符、两枚新图标均唯一、互不重复、各自相关度至少 0.94 且连续三帧一致。若两枚图标无法同时确认，不会当作普通单选提交。
- v0.10.2 起，未见选卡或候选超时时，默认每隔约 2 秒在头像左侧小范围复查。查到信号后加速复核，要求完整的小图标库、前面各格与已有记录顺序一致、各新图标相关度至少 0.94、与第二名相差超过 0.025，且连续三帧一致。一次获得两个清晰奖励时按各自格位记录。没有定位到已选栏时不会在任意位置找图标。若使用手动校准，沿用校准框内唯一图标、相关度至少 0.88、连续三帧的规则。
- v0.13.0 起，识别和自动记录均已启用、选项已消失且游戏在前台时，识别线程在原有采样间隙通过 [GetCursorPos](https://learn.microsoft.com/zh-cn/windows/win32/api/winuser/nf-winuser-getcursorpos) 检查光标。命中已验证的槽位才启动一次短复核。连续三帧唯一且相关度均达 0.94 才直接采用。歧义、低分或光标遮挡时只允许用系统中文识别回退，要求连续两个完全匹配的提示标题，且编号也在该格图标候选中。对局、前台、卡位或手动选择变化都会阻止过期修正。
- 已选槽默认四格，确认第五或第六格时展开到六格。记录采用实际格位，保留空槽。没有格位信息的手动锁定和区域搜索从首个空槽填入。所有已选项参与流派、出装、推荐值、历史和可选参谋上下文，屏幕中央候选仍按三卡或四卡处理。

主窗口首次在主屏左上角打开，退出时保存普通窗口的屏幕像素坐标和宽高。若从小窗退出，使用缩小前的位置。重新打开时适配当前显示器可用工作区。小窗和置顶使用仅限同源的 WebView2 消息，互相独立。小窗位于当前屏幕右上方，按屏幕高度和用户设置的 80%–150% 比例调整原生窗口及内容，补偿 WebView2 已应用的系统缩放。高度不足时切换紧凑布局。展开时恢复原有位置和最大化状态。

小窗默认对宿主 HWND 应用 [Windows 分层窗口](https://learn.microsoft.com/zh-cn/windows/win32/winmsg/window-features) 的 `WS_EX_LAYERED | WS_EX_TRANSPARENT`，包括不透明度 100% 时。展开后恢复原窗口样式。识别仍屏蔽置顶穿透小窗，避免将下层窗口命中当成图像无遮挡。`tests/test_window_layout.py` 使用隐藏的独立 Windows 句柄验证样式与透明度，`tests/test_hover_review.py` 使用合成状态栏，不启动助手或游戏。

v0.11.0 起，正式桌面版使用运行时的本次会话对局序号 `match_number` 区分对局。进入对局发送一次 `game-start`，离开时发送 `game-end`。宿主再核对一次当前状态，避免页面重载后覆盖手动展开的选择。普通小窗持续至离开对局，四选一临时避让只在卡片消失时还原自身。开关默认开启，使用独立的本机设置。演示模式不触发自动进游戏缩窗。

小窗复用 `build.slots` 的顺序、已购标记、价格和理由，按 `next_item` 高亮下一件。六个位置均参与界面刷新判断。三卡和四卡选项出现时只改变排版，不截断路线。图标由本地资源清单提供，图片缺失或解码失败时改用名称缩写。

四选一自动避让只使用已有识别范围和已验证的助手窗口矩形。FourCardTracker 连续两帧确认四卡遮挡或露出，连续三帧未见四卡后结束。前台切换和采集中途移动不计为选卡结束。运行时单独发布 vision.four_cards，防止残留候选或待补记录延长避让。桌面版仅在对局中、识别可用、设置已关闭且窗口可见时发起避让。宿主区分手动小窗和临时小窗，移开后不会立刻展开，手动展开会抑制本轮再次避让。

桌面宿主只接受当前本地面板发送的 30–100 整数百分比，使用 [Windows Forms 的 Opacity 属性](https://learn.microsoft.com/en-us/dotnet/api/system.windows.forms.form.opacity?view=netframework-4.8.1) 调整整个窗口。预览不写文件，确认后保存本机值。Windows 测试仅编译独立的偏好类，使用回调验证数值、范围和持久性，不实例化窗口。

图标预处理使用透明度大于 128 的掩码，将有效区域裁至 48×48，叠加在 `#0D1520` 上后转为灰度并计算 Sobel 梯度。另保留一份含原始透明边距的模板以适配完整纹理。按同稀有度紧裁模板之间的归一化相关度生成高于 0.88 的相似对，经卡名核对仍有歧义时由玩家确认。此次快照共 246 对，94 个符文没有同稀有度碰撞。图标资源重复使用会限制仅靠图像可区分的候选数。

采集前设置每显示器 DPI 感知。区域相对屏幕中心定位，仅按屏幕高度缩放，每侧留 15% 空间。1、3、7、11、15 级及相邻一级为每秒 3 帧，检测到候选或核对已选时保持每秒 3 帧，其余每秒 1 帧。标题指纹不变且图标的 64 位差值哈希相差不超过 2 位时复用上一帧计算。先用 HSV 边缘分桶，颜色不确定时查全池。平移低分辨率特征筛选候选，轮廓对齐后做带掩码的 `TM_CCOEFF_NORMED`。初始分数 0.65–0.78 时对前五名细查 0.95 和 1.05 倍缩放，按灰度 0.7、梯度 0.3 合并同一位置的分数。两帧内至少两个不同候选各达到 0.72 才显示。单卡刷新不重算其他未变化的区域。

参谋通过异步 HTTP 流式读取纯文本。仅向已配置的服务发送 `/chat/completions`，连接超时 3 秒，每次读取超时 8 秒，总时限 25 秒。请求正文按字符限制到 1,200 以内。长度紧张时将队友和敌方装备压缩为编号，保留候选、白名单和规则摘要。装备行必须精确匹配当前英雄可购白名单。战术行拒绝装备名、购买指令和链接。后续购买导致回复过期时切回当前本地下一件。不会把未校验的文本片段直接推给面板。

## 自动验收

0.5.1 在 Windows x64 下通过 197 项隔离测试，涵盖三卡与四卡切换、漂移与部分遮挡、同图标换卡、文字识别异常、四卡推荐、已选栏复核和窄窗布局。另用 11 张选卡画面、3 张非选卡画面离线核对检测结果，包含 [aram-augment-advisor 的公开样本与标注](https://github.com/yimfeng6/aram-augment-advisor/tree/main/tests)。测试图不随版本发布。四卡使用合成布局验证，结果不能推算为真实对局成功率。未运行本版助手、游戏或实机采集。可用以下命令运行同一范围的隔离回归。

选后核对另用三种图标在 18 至 50 像素间的 16 种尺寸验证自动扫描和手动校准。只有候选全部明确时，才在多个可能的编号中比较完整小图标的灰度和梯度。使用 0.91 的最低归一化相关度和 0.055 的最小差距。不同稀有度若对应完全相同的小图标，也需结合本轮候选和既有强化排除歧义。刷新后清除上一组选项的识别缓存。

```powershell
python -m pytest -q --ignore=tests/test_desktop.py --ignore=tests/test_browser.py --deselect tests/test_collectors.py::test_real_http_and_multitab_websocket
```

0.4.0 增量验收使用内存传输、模拟客户端、合成画面与隔离的面板组件。未启动助手、游戏或真实采集。测试包含两个独立默认关闭的开关、重复或过期操作、非目标模式、换人目标已失效、权限错误、暂停识别、单张刷新、选后小图标交叉核对、人工纠正、历史清空、跨分辨率校准和置顶小窗布局。已选栏另用 23–42 像素的原生小图标合成 30 个场景。图标坐标与实际国服客户端行为需要在目标电脑验证。

在项目根目录的虚拟环境中安装测试依赖。浏览器回归需要本机已安装 Edge，缺失时只跳过该项。测试使用本地 HTTP、模拟 SSE、模拟显示器和固定数据，不使用真实账号、真实密钥、屏幕捕获或系统输入。

```powershell
python -m pip install -e ".[test,vision,browser]"
python -m pytest -q -s tests/test_data_sync.py tests/test_augment_search.py
python -m pytest -q -s tests/test_build_engine.py
python -m pytest -q -s tests/test_collectors.py tests/test_browser.py
python -m pytest -q -s tests/test_components.py tests/test_preferences.py tests/test_draft.py
python -m pytest -q -s tests/test_client_actions.py tests/test_auto_picks.py
python -m pytest -q -s tests/test_vision_matcher.py
python -m pytest -q -s tests/test_ai_coach.py
python -m pytest -q -s
```

核心耗时只统计内存检索和规则计算，不含客户端轮询、浏览器绘制和网络等待。图标测试从 PNG 独立合成 30 帧，每帧三张非碰撞卡，含随机平移、缩放、稀有度底色和斜向高光，另测 30 帧无边框颜色、10 帧非卡片，以及全部 242 个图标的候选覆盖。另在 720、900、1080、1440、2160 像素屏幕高度上，分别对有边框、无边框的原始透明边距图标各测 470 次。此测试不能代表真实客户端所有分辨率、界面特效或显示器色彩设置。参谋测试包含一次实际等待 8 秒的超时。

### 本机测量记录

Windows x64、Python 3.12.10、16.24 批次 28 的 0.2.0 版验收中，63 项测试通过，包含桌面版启动与退出测试。0.3.0 的增量检查使用隔离的页面组件、内存请求和模拟对局，不启动桌面应用。窗口置顶通过 WebView2 的同源消息驱动 WinForms 的 `TopMost` 属性，正式版和演示版分别将标记保存到配置目录的 `window.pinned` 和 `demo.pinned`。性能因硬件和后台负载而异。可按上面的命令重新测量。

| 场景 | 实测 |
| --- | --- |
| 拼音首字母检索 | 200 次，P95 为 0.063 毫秒 |
| 动态出装 | 500 次，P95 为 0.047 毫秒 |
| 锁定、威胁、出装、推送入队和检索 | 250 次，P95 为 0.125 毫秒 |
| 三卡合成图 | 90/90 首选正确，CPU 均值 6.25 毫秒，耗时 P95 为 6.91 毫秒 |
| 无边框颜色的三卡合成图 | 90/90 首选正确，CPU 均值 11.46 毫秒 |
| 保留原始透明边距的单卡测试 | 有边框 468/470，无边框 465/470。全部 940 次均包含正确候选 |
| 噪声和模拟战斗 | 10 帧中 0 次误报 |
| 参谋模拟服务 | 20 次相同轮询只发 1 次请求，实际读取超时约 8 秒，最大负载用例的提示词为 1,036 字符 |

浏览器回归使用本机 Edge，检查了选人、对局、切换分段、符文搜索与锁定、图标快捷项、参谋及多种窗口宽度。没有连接实际国服对局、使用真实屏幕录制或调用付费模型。

## 前端与 Windows 打包

前端使用原生 JavaScript 和本地 Tailwind 样式。已提供编译好的 CSS，无需 Node 或联网。若修改工具类，可使用 [Tailwind 独立命令行工具](https://github.com/tailwindlabs/tailwindcss/releases/tag/v4.3.5) 重新生成。

```powershell
.\tailwindcss.exe -i web/tailwind.input.css -o web/tailwind.css --minify
python tools/package_windows.py
```

第二行只生成源码包，不包含本机数据。运行源码测试前，请先按[首页](../README.md)准备独立数据目录。上述历史样本数量来自当时的数据批次。新批次可能改变排序、卡池与合成画面测试结果。没有数据也可以运行以下发布检查和编译。

## 从干净的检出构建

使用 Windows x64、.NET Framework 4.x 系统 C# 编译器、带 pip 的 Python 3.11 或更高版本及 Rust 工具链。公开构建使用 Python 3.12、Rust 1.100.1、MSVC x64 和 Windows SDK。请先安装 rustup 和 Visual Studio 的 C++ 桌面开发工具。无须安装游戏、启动助手或提供密钥。

```powershell
rustup toolchain install 1.100.1-x86_64-pc-windows-msvc --profile minimal --component clippy --component rustfmt
$env:RUSTUP_TOOLCHAIN = "1.100.1-x86_64-pc-windows-msvc"
python -m unittest tests.test_release
python tools/build_windows.py
python tools/verify_release.py
```

构建按 `rust/engine/Cargo.lock` 下载依赖，使用冻结依赖运行 Clippy、Rust 单元测试和发布编译。随后用即将随包提供的解释器验证扩展、参考结果和故障回退，仅加载独立测试需要的文件。发布检查同时核验原生扩展架构、稳定接口、标准库声明和依赖许可。源码包仅含 Rust 源码及构建清单，正式程序内含编译好的原生模块。

构建脚本验证 [CPython 3.14.11 Windows x64](https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.zip) 的 SHA-256，把它展开到新的临时目录。从 PyPI 仅安装 [锁定清单](../tools/windows-requirements.txt) 中的 Windows x64 或纯 Python wheel，每个文件都必须满足版本与摘要。随后验证 [WebView2 SDK 1.0.4402.50](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50)，编译自绘图标生成器及宿主。输出位于 dist。源码、用户配置与运行库分开处理。仅 tools/source-files.txt 中的确切文件名可进入源码包。修改发布文件后须人工更新清单，不能把整个工作区打包。

离线构建前请预装上述工具链，在联网环境中执行 `cargo fetch --locked --manifest-path rust/engine/Cargo.toml`，保留 Cargo 缓存。将校验过的 python-3.14.11-amd64.zip 和 webview.nupkg 放入 .build，再使用本地 wheel 目录。

```powershell
python tools/build_windows.py --wheels .build/win-wheels
```

[GitHub Actions 工作流](../.github/workflows/windows.yml) 只支持手动触发，仓库权限只读。它输出供复核的未签名文件，不执行助手、不上传本机资料、不直接发版。构建带有编译时间、文件时间和程序集标识，因此两次独立编译的字节可能不同。发布校验指向具体构建产物，不宣称逐字节可复现。

单文件版先核对内嵌 ZIP，再解压到用户版本目录。以 ARAM_MAYHEM_HOME 指向用户配置目录，以 ARAM_MAYHEM_DATA 指向版本目录之外的 data。首次下载须经用户确认。校验数据和静态字典后可以离线使用。图标未全部到位时可手动同步。识别索引在本机根据可用图标生成。开发阶段可以指定 ARAM_MAYHEM_DATA 引用已获准使用的缓存，无须将它复制到源码仓库。

测试服务端进程、浏览器或桌面握手会启动相应组件。只检查构建时请执行上面的发布检查，不运行 test_desktop、test_browser 或自检 EXE。关于发版与验签请参阅 [Code signing policy](../CODE_SIGNING.md)。
