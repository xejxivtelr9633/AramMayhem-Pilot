# Code signing policy

## 状态

当前公开 EXE 未签名。项目申请使用 SignPath Foundation 的开源计划。以下是获批后才适用的签名说明，不能用作任何历史版本已签名的证明。

> Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

For approved builds only. Earlier binaries and any release explicitly marked unsigned do not carry a SignPath signature.

## 维护与批准

| Role | Responsible maintainer |
| --- | --- |
| Authors / Committers · 代码提交 | [@xejxivtelr9633](https://github.com/xejxivtelr9633) |
| Reviewers · 外部贡献审查 | [@xejxivtelr9633](https://github.com/xejxivtelr9633) |
| Approvers · 逐次签名批准 | [@xejxivtelr9633](https://github.com/xejxivtelr9633) |

维护者须为 GitHub 和 SignPath 启用多因素验证。外部贡献必须先审查。每次签名均需上述批准人核对提交、发布内容和来源后手动批准。禁止将签名权限授予外部合并请求或自动批准请求。项目必须遵守 [SignPath Foundation 条款](https://signpath.org/terms)。

## 发行流程

1. 从公开提交手动触发 [Windows 构建](.github/workflows/windows.yml)。固定构建工具版本、依赖摘要和源码文件清单。构建不访问游戏接口，不读取个人目录或游戏缓存。
2. 按 [发布检查](tools/verify_release.py) 核对版本、项目名、依赖许可、归档与嵌入内容。仅申请给本项目从源码编译的 AramMayhem-Pilot.exe 签名。不得把用户数据、游戏资产或独立上游二进制交给项目证书签名。
3. 基金会批准并建立可信构建集成后，限制产品名为 AramMayhem-Pilot，产品版本与文件版本对齐到同一次构建。只允许已审核的公开提交和可追溯的构建产物。当前工作流只生成未签名文件，无签名密钥或发布权限。
4. 已签名的发行物必须核对 Authenticode 信任链、发布者、时间戳并对最终文件重新计算 SHA-256。每个版本在 Releases 单独注明状态。如果未获批、没有可验证的签名或遇到验签失败，禁止以已签名版本发布。

## 用户核实

在 PowerShell 中读取文件属性即可，无需启动程序。

```powershell
Get-AuthenticodeSignature -LiteralPath .\AramMayhem-Pilot.exe | Select-Object Status,SignerCertificate,TimeStamperCertificate
Get-FileHash -Algorithm SHA256 -LiteralPath .\AramMayhem-Pilot.exe
```

校验值可用来比较文件内容。签名状态以实际文件为准。历史未签名版本会显示 `NotSigned`。

[Privacy policy · 隐私说明](PRIVACY.md) · [Third-party notices · 第三方内容](THIRD_PARTY.md)
