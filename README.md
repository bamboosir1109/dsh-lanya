<a id="readme-top"></a>

<div align="center">

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/readme-hero-integrations-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/readme-hero-integrations-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme-hero-integrations-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/readme-hero-integrations-light.svg">
  <img src="docs/assets/readme-hero-integrations-light.svg" width="1120" alt="dsh-lanya · 岚娅 — 可扩展的 DSH QQ 角色集成包：NapCatQQ / SnowLuma、B 站互动、GPT-SoVITS 语音与可塑记忆。">
</picture>

# dsh-lanya

**在 QQ 里认真接话，也会安静待着。**

**面向 DeepSeek Harness 的可扩展 QQ 角色集成包。**<br>
把 QQ 接入、B 站、语音、记忆与自主活动接到同一个角色，按需组合自己的工具与服务。

**NapCatQQ / SnowLuma** &nbsp; · &nbsp; **B 站浏览与互动** &nbsp; · &nbsp; **GPT-SoVITS 语音** &nbsp; · &nbsp; **可塑记忆与日记**

[![Development preview](docs/assets/badge-preview.svg)](CHANGELOG.md)
[![DeepSeek Harness plugin](docs/assets/badge-dsh.svg)](https://github.com/deepseek-ai/deepseek-harness)
[![Windows 10 and 11](docs/assets/badge-windows.svg)](docs/INSTALL.md)
[![MIT License](docs/assets/badge-license.svg)](LICENSE)

**[观看 48 秒卡通短片 ▶](https://bamboosir1109.github.io/dsh-lanya/#story)** &nbsp; · &nbsp; **[体验控制台](https://bamboosir1109.github.io/dsh-lanya/#demo)** &nbsp; · &nbsp; **[开始部署](#quick-start)** &nbsp; · &nbsp; **[阅读文档](#documentation)** &nbsp; · &nbsp; **[反馈问题](https://github.com/bamboosir1109/dsh-lanya/issues)**

<sub>v1.4.0-dev.346 · 一个主 LLM 统一决策 · 工具与服务按需集成 · Windows 本地控制台</sub>

</div>

<br>

<p align="center">原创无声卡通短片：走过去接消息、翻书找记忆、说话挥手、看 B 站、玩游戏再休息。支持暂停与拖动进度。<br><a href="https://bamboosir1109.github.io/dsh-lanya/#story">▶ 打开短片</a></p>

<a href="https://bamboosir1109.github.io/dsh-lanya/">
  <img src="docs/assets/showcase-overview.png" width="1120" alt="控制台交互演示：自主活动、近期片段与日记。全部为示例数据，不连接 QQ。">
</a>

<p align="center"><sub>↑ 无需登录，点击体验。画面全部使用示例数据，不代表真实活动或发送结果。</sub></p>

> [!NOTE]
> **v1.4.0-dev.346 开发预览** · [电脑工具](docs/COMPUTER.md#操作验证)可以按项目、轮数和耗时目标实测 Windows 操作。查看每轮结果，核对真实按键、Excel 计算、Word 导出和独立浏览器。选装 [Persona](docs/PERSONA.md) 后，可预览并分享任务统计，或在已配对设备上阅读验证摘要。没有选装也能使用其他电脑工具。
>
> **好友私聊** · QQ 在线时也会分批核对普通好友的近期来信。遇到漏收，主模型结合原会话判断是否还要回答。已答过、明确选择安静或发送结果不明时不重发。控制台可以查看[最近一次巡检](docs/INTERACTION-RELIABILITY.md#在线好友私聊)。
>
> **留一份草稿** · 从主 QQ 让她把一句原文填进前台编辑器，留给你检查。刚收到主屏截图时，下一条私聊可以直接指图中的空框。不会覆盖已有草稿或按发送。[支持范围和示例](docs/COMPUTER.md)
>
> **从选片到交稿** · 在主 QQ 私聊说想看什么，或让她自己挑。她可以从公开视频卡片打开 [B 站官方播放器](https://player.bilibili.com/)，对照播放中的画面写下具体观察，再用本机 Word 核对排版。你明确要文件时，她可以把 [观看笔记](docs/COMPUTER.md#从公开视频整理文档) 发回原私聊。需开启独立浏览器和电脑工具，核对排版需安装桌面版 Word。
>
> 交出 Word 窗口后，可以说「阅读比例还是调回上次舒服的大小吧」。如果上文提到 110%，她可以先[核对当前比例](docs/COMPUTER.md#核对窗口读数)，再决定要放大、缩小或停下。只是讨论做法时不需要交出窗口。
>
> 什么时候逛 B 站、选哪条视频、看多久，都由主模型结合当下的兴趣和进度决定。说「刚才那个还没看完」，她可以在打开浏览器后[找回上次的播放位置](docs/LEISURE.md#续玩与故障恢复)。遇到跳转被拦、弹窗遮挡时，她可以结束，或在原页可用时重新看看再做决定。[事实日记](docs/MEMORY.md#每日第一人称日记)会保留没办成的部分。点开视频和实际播放分开记录。本人私聊还可以请她把看过的片段[整理成带来源的文档](docs/COMPUTER.md#从公开视频整理文档)。
>
> 在[电脑工具](docs/COMPUTER.md)里一键安装 OpenSky 的 Windows 组件和离线 Python 环境。主 QQ 可以委托她整理资料、做实验、用 Excel 复核、写报告。[主屏截图与模型看图](docs/COMPUTER.md#主屏截图)分别开启。开启看图后，截图会交给当前模型服务，DSH 会保留附件。请核对[安装条件](docs/INSTALL.md)和[主分支版本](https://github.com/bamboosir1109/dsh-lanya/tree/main)。
>
> 日常探索支持独立网页、安卓应用和专用画板。要操作前台窗口，可在控制台[开启私聊交接](docs/COMPUTER.md#窗口交接和故障恢复)，每次由本人点名并委托。可用计算器、Word、Excel 和部分 QQ、浏览器导航控件。另见[开启与暂停](docs/LEISURE.md)、[安卓屏幕](docs/ANDROID.md#在面板查看屏幕)、[说话与发布](docs/INTERACTION-RELIABILITY.md)和[记忆与日记](docs/MEMORY.md)。
>
> 这是插件与配套服务的集成包，QQ 后端、B 站及语音引擎需分别安装配置，详见[组件接入表](docs/INTEGRATIONS.md)。
>
> 已进入[社区插件目录](https://awesome-dsh-plugin.com/p/bamboosir1109/dsh-lanya/)和 [1024Store 目录](https://github.com/imsai-sh/awesome-deepseek-harness-plugins/blob/main/catalog/plugins/bamboosir1109--dsh-lanya.json)，两方实时索引均已返回本项目。
>
> 其他目录正在审核，见[多渠道收录与投稿进度](docs/STORE.md)。完整部署仍需配置配套服务。

<details>
<summary><strong>目录 · 找到你关心的部分</strong></summary>

- [能做什么](#features)
- [界面一览](#gallery)
- [如何组成](#how-it-works)
- [按需集成与扩展](#integrations)
- [开始部署](#quick-start)
- [常见问题](#faq)
- [文档导航](#documentation)
- [参与项目](#contributing)

</details>

<br>

<a id="features"></a>
## 不只接话，也有自己的日常

可以使用岚娅的风格，也可以换成你自己的角色。同一个主 LLM 带着人设、近期对话和记忆，选择回应、调用工具或安排下一件事。

<table>
  <tr>
    <td width="50%" valign="top"><h3>💬 两种 QQ 接入后端</h3>支持 <strong>NapCatQQ / SnowLuma</strong>，选择一套连接自己的 QQ。群聊、私聊、引用消息与图片共用角色和会话策略，切换后端保留同一套人设与记忆。<br><br><a href="docs/QQ-BACKENDS.md">了解双后端接入 →</a></td>
    <td width="50%" valign="top"><h3>📺 B 站内容与互动</h3>主 LLM 自己选视频和操作播放器，根据看到的画面与字幕决定是否评论、回复他人或 <strong>@ 管理员</strong>，控制台保留内容来源与互动结果。<br><br><a href="docs/CAPABILITIES.md#b站内容与互动">了解 B 站能力 →</a></td>
  </tr>
  <tr>
    <td valign="top"><h3>🎙 GPT-SoVITS 语音</h3>接入本机语音引擎，由当前主 LLM 选择要说的话。合成、音频校验和 QQ 发送分别核对，支持真实可播放语音回复。<br><br><a href="docs/VOICE.md">了解语音接入 →</a></td>
    <td valign="top"><h3>📓 可塑记忆与日记</h3>短期上下文、长期事实、可塑更正、压缩与第一人称日记。对话检索结合主题、时间、标签和来源；按工作区与对象隔离，保留版本和恢复依据。<br><br><a href="docs/MEMORY.md">了解记忆与检索 →</a></td>
  </tr>
  <tr>
    <td valign="top"><h3>🎭 真实表情与自然接话</h3>按已有标签选择真实表情，可只发图，一轮最多一张。合并近期输入判断接话或安静，支持引用理解、持续静默和恢复。<br><br><a href="docs/INTERACTION-RELIABILITY.md">了解会话链路 →</a></td>
    <td valign="top"><h3>🌤 自主活动与工具</h3>从最近的兴趣出发，读文章、在模拟器里探索应用，或继续一局 2048。控制台能看到实际棋盘、动作结果和待办，随时可以暂停。<br><br><a href="docs/LEISURE.md">了解日常探索 →</a></td>
  </tr>
  <tr>
    <td valign="top"><h3>🖥️ 电脑操作验证</h3>八项可选测试，自己定轮数和耗时目标。看每次是否真的完成，区分执行错误和耗时超标。<br><br><a href="docs/COMPUTER.md#操作验证">查看操作与结果 →</a></td>
    <td valign="top"><h3>📱 Persona 只读接入</h3>通过官方 Runtime SDK 在本机展示已分享的检查报告和电脑任务统计。发布前先预览，近况可撤回。<br><br><a href="docs/PERSONA.md">了解安装和隐私范围 →</a></td>
  </tr>
  <tr>
    <td valign="top"><h3>🧩 按需组合与扩展</h3>DSH 插件、QQ 连接、本机执行器与外部插件分别接入。复用同一主 LLM、可信能力上下文和会话边界，为自己的角色增添工具与服务。<br><br><a href="#integrations">查看集成方式 →</a></td>
    <td valign="top"><h3>🪟 一处查看运行过程</h3>在本地控制台查看连接、部件、活动、B 站内容与回复、记忆日记和每日人民币费用估值，缺少资料与未知结果明确保留。<br><br><a href="https://bamboosir1109.github.io/dsh-lanya/">体验界面演示 →</a></td>
  </tr>
</table>

组件配置决定实际可用能力。B 站评论、回复和提及需本机启用；字幕或画面读取不等于完整播放，接口接受也不等于公开可见。[接入条件与功能边界 →](docs/INTEGRATIONS.md)

<a id="gallery"></a>
## 一扇看见日常的窗口

<table>
  <tr>
    <td width="50%" valign="top"><strong>自主活动</strong><br><sub>看过的内容、做出的决定与结果分开记录。</sub><br><br><a href="docs/assets/showcase-activity.png"><img src="docs/assets/showcase-activity.png" alt="自主活动示例：视频内容摘录、评论决定和分享决定。"></a></td>
    <td width="50%" valign="top"><strong>记忆日记</strong><br><sub>从时间、对象与来源，找回相关的人和事。</sub><br><br><a href="docs/assets/showcase-memory.png"><img src="docs/assets/showcase-memory.png" alt="记忆检索示例：兴趣、交流偏好与待办，均保留示例时间和来源。"></a></td>
  </tr>
</table>

<details>
<summary><strong>再看看每日花销</strong> · 按天查看人民币估值</summary>

<br>

<img src="docs/assets/showcase-money.png" width="1120" alt="费用演示：人民币每日花销柱状图。金额全部为示例估值，不是服务商账单。">

费用依据本机价表与记录估算，**不等于服务商实际扣款**。真实控制台保留待核算轮次与覆盖范围，不将缺少记录显示成零元。

</details>

<p align="center"><sub>以上均为示例数据演示，无真实账号、私人对话或本机 API。实际功能与外观以所装版本为准。</sub></p>

<a id="how-it-works"></a>
## 一套角色，两部分程序

**DSH 插件**提供角色提示词、调度和控制台入口；**Windows 配套服务**连接 QQ、记忆、表情、B 站等能力。外部插件与服务按需配置。

```text
                人设 · 最近对话 · 记忆
                          │
QQ 群 / 私聊 ── QQ 后端 ── 主 LLM ── 工具与自主活动
                          │
                     本地控制台
                活动 · 记忆日记 · 费用
```

在商店安装插件后，仍需完成本机服务和账号配置。自主行为可以选择不执行，设备离线或发送结果未知时不会编造完成状态。

<a id="integrations"></a>
## 按需组合，继续扩展

把它作为自己的角色集成底座：先接上 QQ 与记忆，再按需要加入 B 站、语音、浏览器或其他工具。各组件分别配置，同一主 LLM 使用已有上下文决定何时调用。

| 组件 | 当前集成方式 |
|---|---|
| QQ 平台连接 | **NapCatQQ / SnowLuma** 二选一，通过共用 OneBot v11 边界接入 |
| 记忆与日记 | 对接 **memento**，支持同会话追问、主私聊按日期回忆日记、可塑注释、筛选与可恢复整理 |
| B 站 | 独立浏览器访问公开页面，实测播放位置。配合 **dsh-bili-scroll** 查看互动通知和回复 |
| 语音表达 | 对接本地 **GPT-SoVITS**，合成校验后再发送到当前 QQ 会话 |
| 网页与游戏 | 专用 Chromium 阅读公开网页，2048 校验棋盘与得分，重开后按可靠存档继续 |
| 安卓与桌面 | [可见的 Android 模拟器](docs/ANDROID.md)、中文输入回读、应用授权与撤销、需本人交接的 Windows 画板 |

扩展沿用 DSH 的插件与工具机制，结合本项目的可信能力说明、本机执行器和活动记录接入。新的平台动作仍需实现对应适配并验证权限、结果与故障处理；没有默认附带任意插件的自动兼容。

**[组件接入表与扩展步骤 →](docs/INTEGRATIONS.md)** &nbsp; · &nbsp; [架构说明](docs/ARCHITECTURE.md) &nbsp; · &nbsp; [能力上下文](docs/CAPABILITIES.md)

<a id="quick-start"></a>
## 从自己的工作区开始

| 必需环境 | 接入方式 |
|---|---|
| Windows 10 / 11 · PowerShell 5.1 | 本机运行配套服务 |
| Node.js 22.13+ · Python 3.10+ · 可用的 DSH | 插件与服务分别部署 |
| NapCatQQ **或** SnowLuma | 二选一，使用自己的 QQ 账号与凭据 |

语音、B 站与 Android 按需接入；Android 模拟器还需要系统虚拟化条件。[完整环境与安装说明 →](docs/INSTALL.md)

### 01 · 获取预览，部署服务

在 PowerShell 中执行，先预览将复制的文件：

```powershell
$workspace = Join-Path $env:USERPROFILE 'qq-character-work'
$repo = Join-Path $workspace 'dsh-lanya'
git clone --branch main https://github.com/bamboosir1109/dsh-lanya.git $repo
Set-Location -LiteralPath $repo
.\install.ps1 -Target $workspace -DataDir 'character' -WhatIf
.\install.ps1 -Target $workspace -DataDir 'character'
```

### 02 · 接入自己的 DSH

```powershell
dsh plugin --profile desktop add ("link:" + $repo)
```

`desktop` 换成实际使用的 profile。按[插件配置说明](docs/INSTALL.md#单独安装-dsh-插件)设置 `workDir`，选择一种调度方式，再完成依赖、身份与 QQ 连接配置。模型和凭据使用自己的 DSH 配置。

### 03 · 启动，核对真实收件

按安装手册启动，在 `http://127.0.0.1:19388/lanya-panel.html` 打开控制台。在「QQ 接入」查看连接，在「部件与插件 → QQ 回复耗时」分开查看管理员私聊、好友私聊和群里 @ 的等待时间。实际显示请用收件端 QQ 核对。

安装器只复制文件。**拉取源码 → 部署本机服务 → 加载 DSH 插件**需要分别完成，刷新页面不会升级常驻进程。升级前阅读[维护手册](docs/MAINTENANCE.md)，保留自己的身份、人设与运行配置。

<a id="faq"></a>
## 你可能还想知道

<details>
<summary><strong>现在可以直接装好使用吗？</strong></summary>

这是开发预览，需要配置自己的 DSH、QQ 后端、外部插件与本机服务。公开演示可以直接访问，但不会连接 QQ，也不读取本机数据。商店收录、正式发布和完整部署是不同步骤，见[商店说明](docs/STORE.md)。

</details>

<details>
<summary><strong>哪些场景已经实际验证？</strong></summary>

SnowLuma 的私聊、群聊、引用图片、真实表情图和可播放语音已有实际客户端验收。这不代表全部平台动作、机器或版本都通过验收。说说、签名与 B 站评论等真实写入按次记录，源码、实际加载与客户端可见分别核对，见[功能核查](docs/FUNCTIONAL-AUDIT.md)与[已知限制](docs/LIMITATIONS.md)。

</details>

<details>
<summary><strong>她会不停发消息吗？记忆放在哪里？</strong></summary>

主 LLM 可以回复、保持安静或选择自主活动，休息、静默、预算与联系间隔仍会约束执行。自主额度和休息时间由使用者配置，公开默认值不会替代你现有的配置。

人设、身份、记忆和日记保存在本机。首次部署不附带作者的私人数据；对话使用自己配置的模型服务，具体数据处理以所选服务和插件为准。

</details>

<a id="documentation"></a>
## 按需阅读

| 我想…… | 入口 |
|---|---|
| 安装并接入 QQ | [安装与升级](docs/INSTALL.md) · [QQ 后端](docs/QQ-BACKENDS.md) |
| 组合组件或扩展工具 | [集成与扩展](docs/INTEGRATIONS.md) · [能力上下文](docs/CAPABILITIES.md) |
| 理解接话、自主与并发 | [主 LLM 决策](docs/DECISIONS.md) · [交互可靠性](docs/INTERACTION-RELIABILITY.md) |
| 调整记忆或接入媒体 | [记忆](docs/MEMORY.md) · [语音](docs/VOICE.md) · [Android](docs/ANDROID.md) |
| 看结构、排故与恢复 | [架构](docs/ARCHITECTURE.md) · [维护](docs/MAINTENANCE.md) · [已知限制](docs/LIMITATIONS.md) |
| 了解进度与下一步 | [更新日志](CHANGELOG.md) · [开发日志](docs/DEVLOG.md) · [路线图](docs/ROADMAP.md) |
| 查找与分享项目 | [多渠道收录与投稿进度](docs/STORE.md) · [组件接入表](docs/INTEGRATIONS.md) |

<a id="contributing"></a>
## 一起把日常打磨好

欢迎在 [Issues](https://github.com/bamboosir1109/dsh-lanya/issues) 留下复现步骤或改进建议。附上版本、QQ 后端、场景和时间即可，日志请先去掉账号、token、私人对话和本机路径。

项目使用 [MIT](LICENSE) 许可。感谢 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 与 QQ 接入及配套插件的上游贡献者；各程序独立维护，需另行安装并遵循各自许可。

<details>
<summary><strong>English overview</strong></summary>

A modular, self-hosted QQ character integration kit for DeepSeek Harness on Windows. Choose NapCatQQ or SnowLuma, connect Bilibili content and interactions, local GPT-SoVITS voice, and revisable memory with scoped retrieval and diaries. One main LLM coordinates conversation and autonomous tools; DSH plugins and local executors provide extension points. Companion services require separate installation and configuration. This is a development preview; all public demo screenshots use synthetic data.

</details>

<br>

<p align="center"><strong>有记忆，也有自己的日常。</strong><br><sub>dsh-lanya · MIT · Built with DeepSeek Harness</sub><br><br><a href="#readme-top">回到顶部 ↑</a></p>
