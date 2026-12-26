# 第三方内容与授权边界

[MITNC-1.1](LICENSE) 仅适用于本项目作者有权许可的源码、文档、规则和自绘标志。许可文本采用 [The Shop 发布的 MIT + No Capture 模板](https://github.com/the-shop/mitnc/blob/8dea197056e82416279401cd7223d6ff8ad0f198/LICENSE)，仅替换版权署名。遵守该许可的非排除方可以商用原创代码。第三方软件、统计、商标及游戏素材分别遵循原权利人的条款。使用本仓库的源代码、构建和运行发布检查均无需下载游戏数据。

## 统计和出装

[czgreat/aramhex-data](https://github.com/czgreat/aramhex-data) 的国服统计由 czgreat 提供，适用 [CC BY-NC 4.0 署名—非商业性使用](https://creativecommons.org/licenses/by-nc/4.0/)。保留来源、许可链接和修改说明，限非商业用途。商业用途请另行取得权利人许可。署名不表示作者为助手背书。

用户主动准备资料时，程序按照 [上游说明](https://github.com/czgreat/aramhex-data/blob/main/AGENTS.md) 获取清单，按 data-v 批次核对 SHA-256。程序在本机筛选常规模式、剔除排除项、归一 ID、合并国服字典、计算拼音索引。推荐时会平滑排序，并结合独立规则生成出装建议。处理过的统计仍遵循来源条款。缓存中的 patch、seq、snapshot_at 和 credit 可追溯版本及来源。历史版本使用过 [16.24 批次 28](https://github.com/czgreat/aramhex-data/blob/data-v28/patches/16.24/normal/meta.json)。

## 游戏静态资料与图标

静态字典、技能文本及图标的获取渠道是 [CommunityDragon](https://www.communitydragon.org/)，具体路径见 [backend/sources.py](backend/sources.py) 和 [backend/assets.py](backend/assets.py)。游戏文本、图案、英雄及装备形象等权利归 Riot Games 及相应权利人所有。CommunityDragon 提供访问渠道，不构成向本项目授予再许可权。图标经过本机缩放、灰度和梯度处理生成的匹配模板也不在项目许可范围内。

从 v0.6.0 起，Git 源码、源码包和公开构建均不携带统计快照、游戏图标、由图标生成的模板、含游戏图像的界面截图或实机样本。代码中的名称和编号用于识别接口字段、规则和测试。测试对局为模拟数据。旧版发布物中已有的数据和素材仍适用各自原有条款。不要将私人缓存、截图或游戏安装文件提交到仓库、工单或签名流程。

使用或再发布前请核实 [Riot 开发者通用政策](https://developer.riotgames.com/policies/general)、[英雄联盟政策](https://developer.riotgames.com/docs/lol)、[Riot 粉丝创作条款](https://www.riotgames.com/en/legal)及所在区服运营方的规定。面向玩家提供产品涉及开发者登记和审核，客户端接口、自动接受等功能的允许范围需单独核实。请仅在有权使用时获取资料和启用功能。未获许可时请勿使用或分发相关资源。将资源留在本机不会授予额外权利。本项目没有声称获得 Riot Games 或腾讯的登记、许可、赞助或安全认证。

AramMayhem-Pilot isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

## 前端和运行时

- 项目标志由 web/mark.svg 和 tools/windows/BuildIcon.cs 的几何图形生成。游戏人物、卡面或官方标志没有用作项目图标。
- [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss) 生成本地样式，保留 [MIT 许可](web/TAILWIND-LICENSE.txt)。可用 web/tailwind.input.css 重建。
- Windows 发行物使用 [CPython](https://www.python.org/downloads/windows/)，运行时许可见 runtime/LICENSE.txt。保留官方解释器、标准库和必要的 Windows 运行库，省略安装工具及开发文件，增加隔离路径文件。
- [Rust 推荐内核](rust/engine/)通过 [PyO3](https://github.com/PyO3/pyo3) 连接本机解释器。[Cargo.lock](rust/engine/Cargo.lock) 记录依赖版本和校验值。构建时保留各依赖的原始许可、Unicode 声明和标准库版权信息，见解包目录中的 `runtime/RUST-NOTICES.txt` 和 `runtime/rust/COPYRIGHT-library.html`。
- 迁移验证使用 [Rust Anything 6.3.0](https://github.com/erkamyaman/rust-anything/tree/v6.3.0)（[MIT](https://github.com/erkamyaman/rust-anything/blob/v6.3.0/LICENSE-MIT)）。工具、生成的验证绑定、录制文件和本地重放报告均留在开发环境。
- [WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50) 中用于加载系统 WebView2 的组件保留 desktop/LICENSE.txt 和 desktop/NOTICE.txt。浏览器运行环境由 Windows 或用户另行提供。
- 依赖版本及 wheel 的 SHA-256 见 [锁定清单](tools/windows-requirements.txt)。每个发行依赖的原始许可和随附声明保存在 runtime/Lib/site-packages 对应的 dist-info 目录或包目录。包括 FastAPI、Uvicorn、httpx、psutil、pypinyin、Pydantic、Python-dotenv、PyWinRT、Pillow、NumPy、OpenCV、mss 及间接依赖。以各包内原文为准。可在 [PyPI](https://pypi.org/) 按清单中的名称、版本获取对应源码。构建会检查许可文件是否保留。
- 单文件版解包后，在本地应用数据目录下的 AramMayhem-Pilot/versions 对应版本目录可查阅这些文件。第三方组件不使用项目证书单独签名。

如需报告授权问题，请在[仓库](https://github.com/xejxivtelr9633/AramMayhem-Pilot/issues)提供文件路径、版本和权利来源。请勿公开个人资料。
