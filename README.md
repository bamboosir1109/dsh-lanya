<a id="readme-top"></a>
<div align="center">
<p align="center">
  <a href="https://bamboosir1109.github.io/dsh-lanya/">
    <picture>
      <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/cover-mobile-dark.png">
      <source media="(max-width: 600px)" srcset="docs/assets/cover-mobile-light.png">
      <source media="(prefers-color-scheme: dark)" srcset="docs/assets/cover-dark.png">
      <img src="docs/assets/cover-light.png" width="1200" alt="dsh-lanya · 岚娅。戴着薄荷色耳机的岚娅坐在电脑前，窗外飞过一架纸飞机。有记忆，也有自己的日常。">
    </picture>
  </a>
</p>

**可扩展的 DSH QQ 角色集成包**

[主分支 v1.4.1-dev.2](CHANGELOG.md)　·　[鼠标拖放与手机操作](docs/LEISURE.md)　·　[Excel → Python → Word 实测](docs/COMPUTER.md#操作验证)

[![正式版 v1.4.0](docs/assets/badge-release.svg)](https://github.com/bamboosir1109/dsh-lanya/releases/tag/v1.4.0) [![DeepSeek Harness 插件](docs/assets/badge-dsh.svg)](https://github.com/deepseek-ai/deepseek-harness) [![Windows 10 和 11](docs/assets/badge-windows.svg)](docs/INSTALL.md) [![MIT 许可](docs/assets/badge-license.svg)](LICENSE)

**[在线体验](https://bamboosir1109.github.io/dsh-lanya/#demo)**　**[48 秒短片 ▶](https://bamboosir1109.github.io/dsh-lanya/#story)**　**[下载 Windows 版](https://github.com/bamboosir1109/dsh-lanya/releases/tag/v1.4.0)**　**[安装](#quick-start)**　**[文档](#documentation)**

<sub><a href="https://github.com/bamboosir1109/dsh-lanya/releases/tag/v1.4.0">v1.4.0 正式版</a>　·　<a href="CHANGELOG.md">完整更新日志</a>　·　<a href="https://github.com/bamboosir1109/dsh-lanya/releases/download/v1.4.0/SHA256SUMS.txt">SHA-256 校验</a></sub>

</div>

<a id="features"></a>

## 还记得那架纸飞机吗？

> “还记得上次那架总往左偏的纸飞机吗？去 B 站挑个教程，把你看清楚的步骤写成 Word 发给我。”

接好对应组件后，主账号可以在 QQ 私聊里这样委托她。主模型先找回相关记忆，再决定看哪段视频。写进笔记的内容能追溯到画面和来源。用本机 Word 核对文档后，才可以把文件发回这段私聊。

<p align="center">
  <a href="https://bamboosir1109.github.io/dsh-lanya/?view=computer#demo"><img src="docs/assets/showcase-computer.png" width="1050" alt="视频观察到 Word 笔记的四步示意。点击打开电脑工具演示，拖动耗时目标以查看超时项目。"></a>
  <br>
  <sub>点图试一试，拖动耗时目标看看哪些步骤超时。公开演示只用示例数据，不连接 QQ 或你的电脑。</sub>
</p>

### 把一份表格交给她试试

> “用 Excel 看看这几组数据有什么趋势，换个方法验算，画张图整理进 Word。先留在电脑上。”

主分支支持把刚生成的工作表直接交给离线 Python。她可以读回 Word 和 PDF 核对数值，原件保留。没有资料也能试，在 **电脑工具 → 操作验证** 单独勾选「跨应用报告」，用临时样本看三个阶段的耗时。[查看操作和授权范围](docs/COMPUTER.md)

想看看她自己会选什么，可以打开[日常探索](docs/LEISURE.md)。主模型能根据近期进展判断是继续读、玩一局、换个方向，还是就此收工。桌面窗口需要本人明确交出。上方正式版下载仍为 v1.4.0，试用这些新功能请从主分支安装。

<a id="gallery"></a>

<p align="center">
  <a href="https://bamboosir1109.github.io/dsh-lanya/?view=overview#demo">概览</a>　·
  <a href="https://bamboosir1109.github.io/dsh-lanya/?view=activity#demo">B 站</a>　·
  <a href="https://bamboosir1109.github.io/dsh-lanya/?view=memory#demo">记忆日记</a>　·
  <a href="https://bamboosir1109.github.io/dsh-lanya/?view=money#demo">每日花销</a>
</p>

<a id="integrations"></a>

## 先接 QQ，再按需扩展

| 组件 | 接入之后 |
| :--- | :--- |
| **QQ** | [NapCatQQ 或 SnowLuma](docs/QQ-BACKENDS.md) 二选一。支持私聊、群聊、引用文字与图片。她能把连发的几句一起看，也可以安静一会儿。 |
| **记忆** | [可塑记忆](docs/MEMORY.md)用时间、话题和对象找回线索。长期事实能更正、压缩和恢复，日记依据实际经历写成。 |
| **表达** | 接上本机 [GPT-SoVITS](docs/VOICE.md) 合成语音。用一两个标签挑表情，一轮最多一张，可以只发图。 |
| **B 站** | 独立浏览器选片、播放、续看。另行开启[互动工具](docs/CAPABILITIES.md#b站内容与互动)后，她可以选择评论、回复或 @ 管理员。 |
| **探索** | [读文章、玩 2048](docs/LEISURE.md)，或通过 [Android](docs/ANDROID.md) 在已授权应用中看屏幕、操作、再确认结果。 |
| **电脑** | [电脑工具](docs/COMPUTER.md)支持整理资料、离线实验和 Office 文档。八项操作可自选验证。选装 [Persona](docs/PERSONA.md) 可只读查看手动分享的摘要。 |

<a id="how-it-works"></a>

**一个主模型，多个工具。** 模型结合人设、最近的对话和记忆，判断要不要说话、下一步做什么。工具检查权限并返回实际结果。你可以在本地控制台查看活动、日记、回复耗时和每日费用估值。

想接自己的工具？从[组件接入表](docs/INTEGRATIONS.md)开始，按[能力说明](docs/CAPABILITIES.md)提供可用状态、输入和结果。角色、会话和记忆可以沿用。

<a id="quick-start"></a>

## 在 Windows 上开始

[**下载安装向导 EXE**](https://github.com/bamboosir1109/dsh-lanya/releases/download/v1.4.0/dsh-lanya-1.4.0-setup.exe)　·　[Windows ZIP](https://github.com/bamboosir1109/dsh-lanya/releases/download/v1.4.0/dsh-lanya-1.4.0-windows.zip)　·　[DSH 插件包](https://github.com/bamboosir1109/dsh-lanya/releases/download/v1.4.0/dsh-lanya-1.4.0.tgz)　·　[离线查版本](https://github.com/bamboosir1109/dsh-lanya/releases/download/v1.4.0/dsh-lanya-1.4.0-history.html)

准备 Windows 10 / 11、PowerShell 5.1、Node.js 22.13+、Python 3.10+ 和可用的 DSH。QQ 后端、记忆插件与其他配套服务需[单独配置](docs/INSTALL.md#环境与边界)。

**用安装向导。** 在 [GitHub Release](https://github.com/bamboosir1109/dsh-lanya/releases/tag/v1.4.0) 下载正式版，按[安装手册](docs/INSTALL.md)核对哈希。安装向导未签名。打开后选择工作区，点「检查安装」，确认计划再安装。已有角色先备份，选择原工作区并勾选更新。安装器会保留配置和人设，DSH 插件仍需单独接入。

**从主分支安装。** 如果你希望跟进开发，用 Git 取回源码，在 PowerShell 中预览安装。

```powershell
$workspace = Join-Path $env:USERPROFILE 'qq-character-work'
$repo = Join-Path $workspace 'dsh-lanya'
git clone --branch main https://github.com/bamboosir1109/dsh-lanya.git $repo
Set-Location -LiteralPath $repo
.\install.ps1 -Target $workspace -DataDir 'character' -WhatIf
```

**确认目录后再部署。** 把 `desktop` 换成你正在用的 DSH profile。

```powershell
.\install.ps1 -Target $workspace -DataDir 'character'
dsh plugin --profile desktop add ("link:" + $repo)
```

**接通第一条消息。** 安装脚本只复制文件。按[安装手册](docs/INSTALL.md#单独安装-dsh-插件)设置 `workDir`、身份和 QQ 连接，启动本机服务。在控制台的「QQ 接入」核对连接，再从另一个账号发一条私聊并确认收到回复。已有部署请读[升级说明](docs/MAINTENANCE.md)。多工作区可设置独立端口，控制台只连接当前工作区。

> [!TIP]
> 可以先看[免登录演示](https://bamboosir1109.github.io/dsh-lanya/#demo)。只想用 QQ 聊天时，语音、B 站、Android、Office 和 Persona 都可以稍后再装。

<a id="faq"></a>

## 常见问题

<details>
<summary><strong>群里的其他人能操作我的电脑吗？</strong></summary>

本地任务只接受已配置的主账号私聊委托。操作前台需要你临时交出指定窗口。主屏截图、交给模型看图和私聊交接分别开启。开启看图会把画面交给当前模型服务，DSH 可能保留附件。详见[窗口交接与权限](docs/COMPUTER.md)。

</details>

<details>
<summary><strong>她会一直主动发消息吗？记忆存在哪里？</strong></summary>

主模型可以选择不回复。静默、作息、预算和联系间隔也会约束自主活动。身份、记忆和日记留在本机工作区，检索按工作区和对象区分。送到模型服务的上下文由你的插件和模型配置决定。

</details>

<details>
<summary><strong>哪些功能经过了真实验证？</strong></summary>

SnowLuma 的私聊、群聊、引用图片、表情和语音已有客户端验收记录。电脑工具可以在本机复测操作耗时。不同设备、登录和权限会影响结果，QQ 发送回执也不能证明收件窗口已显示。请对照[验收记录](docs/FUNCTIONAL-AUDIT.md)和[已知限制](docs/LIMITATIONS.md)。

</details>

<a id="documentation"></a>

## 文档导航

| 使用 | 开发 | 维护 |
| --- | --- | --- |
| [安装与升级](docs/INSTALL.md) | [系统架构](docs/ARCHITECTURE.md) | [排查与恢复](docs/MAINTENANCE.md) |
| [QQ 后端](docs/QQ-BACKENDS.md) | [主模型决策](docs/DECISIONS.md) | [漏回与延迟](docs/INTERACTION-RELIABILITY.md) |
| [记忆与日记](docs/MEMORY.md) | [组件与扩展](docs/INTEGRATIONS.md) | [更新日志](CHANGELOG.md) |
| [插件目录](docs/STORE.md) | [开发路线](docs/ROADMAP.md) | [开发日志](docs/DEVLOG.md) |

<a id="contributing"></a>

欢迎在 [Issues](https://github.com/bamboosir1109/dsh-lanya/issues) 提交建议或复现步骤。请注明版本、QQ 后端和场景，隐去账号、凭据、私人对话和本机路径。

<details>
<summary><strong>English overview</strong></summary>

dsh-lanya is a modular, self-hosted QQ character kit for DeepSeek Harness on Windows. Choose NapCatQQ or SnowLuma, then connect revisable memory, Bilibili, local GPT-SoVITS speech, Android or desktop tools. One model coordinates conversation and activities. Persona can display read-only summaries that you choose to share. This is a development preview. Companion services require separate setup. The [public demo](https://bamboosir1109.github.io/dsh-lanya/#demo) uses sample data.

</details>

<p align="center">
  <sub>基于 <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a> 构建　·　<a href="LICENSE">MIT</a>　·　上游组件遵循各自许可</sub>
  <br><br><a href="#readme-top">回到顶部 ↑</a>
</p>
