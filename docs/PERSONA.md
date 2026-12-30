# Persona 本机接入

v1.4.0-dev.346 在[电脑工具](COMPUTER.md#操作验证)中加入了 [Persona](https://personaside.com/) 入口。运行时基于 [Persona v0.26.0](https://github.com/nwverse/persona/releases/tag/v0.26.0) 的 [Runtime SDK](https://github.com/nwverse/persona/blob/v0.26.0/docs/integrations/runtimes.md)，在 Persona 的 Agents 中显示为 **Lanya · 电脑工具**。页面中的「人设」仍然只负责编辑角色设定。

## 连接与使用

在已配置专用服务的 Windows 设备上，进入控制台的 **电脑工具**。点「检查连接」。如果节点已停止，点「启动并连接」。等待出现本机预览后，可从卡片进入 Persona 或管理页面。首次管理设置请在本机完成，配对码只应在自己的设备之间使用。当前部署仅允许本机回环访问。查看本机预览无需配对手机。

**从 Persona 网页查看**。登录后在侧栏展开 **Agents → 未关联待办**，打开「Lanya · 电脑近况」或「电脑实测」。没有手动分享时，列表可以为空。Persona 自带的主对话有单独的模型设置，查看本项目记录不用给它连接模型。管理员首次设置码与设备配对链接用途不同。只在本机使用一次性链接，不在聊天、问题单或截图里分享。

已有设备可以按[官方配对说明](https://github.com/nwverse/persona/blob/v0.26.0/docs/operations/getting-started.md)授权浏览器。专用回环部署也能在自己的终端运行 `wsl.exe -d Lanya-Persona -u lanya --cd ~ --exec /usr/local/bin/personad hub pair`，在本机登录页面使用刚生成的配对链接。配对对象是整个 Hub，请仅在自己信任的浏览器中使用。本项目只限制自己的运行时，其他 Persona 功能仍由 Hub 自行管理。

如果专用机器没有安装终端引擎，进入 Persona 的 **设置 → 电脑 → 引擎** 取消选中终端宿主，仅使用[独立运行时](https://github.com/nwverse/persona/blob/v0.26.0/docs/integrations/engines.md#host-sets-2576)。这样可避免未安装的终端显示停用提示。已有其他用途的机器应保留自己的选择。

**分享电脑近况**。预览最多八个最近任务各自最后一步的状态和耗时统计。点击「分享这份近况」后，节点显示一份快照。任务变化会要求重新预览。替换和撤回只针对本工作区的上次分享，停止运行时也会清掉这份内存快照。其他设备若已读取，撤回无法抹掉已显示或另存的内容。

**分享测试摘要**。在「操作验证」完成测试后，手动分享最新一轮。单独测试连接不会发送报告。摘要只含时间、目标、项目、轮数、成功与失败次数、耗时分位数和最慢耗时。每项最多五轮，按最近秩计算时 P95 等于最慢的一次，网页正文只列一次。节点保留最近五份，重启后可读。重复提交同一份摘要不会增加副本。节点可读只表明本机运行时已经提供该条目，手机端的展示需要另行核对。

| 操作 | 权限 |
|---|---|
| 刷新控制台、主 QQ 查询状态 | 读本地快照，不启动应用、上传或授权 |
| 手动检查连接 | 检查专用 WSL 节点与 Hub，生成统计预览 |
| 启动、发布、撤回 | 仅同源操作面板，检查工作区、版本和当前预览 |
| 从 Persona 读取 | 仅已分享的统计与验证摘要 |
| 从 Persona 发送指令、代答授权、操作键鼠、打开文件 | 本运行时没有这些能力 |

节点不接收 QQ 正文、账号、对话标识、原始读数、窗口标题、截图、文件路径和任意脚本。保留原本的主 QQ 委托和窗口交接规则。官方另有[完整 DSH 插件](https://github.com/nwverse/persona/blob/v0.26.0/docs/integrations/dsh.md)，可以处理会话内容和交互。本项目没有自动安装它。

## 专用部署条件

普通安装只复制桥接代码。WSL、Persona、数据库、官方 SDK 和账户配置由部署者单独提供。没有这些组件也可以使用本地的其余八项验证。已有其他 Hub 的设备请保留原实例。不要把私人配置拷到源码或分发包里。

参考[上游安装说明](https://github.com/nwverse/persona/blob/v0.26.0/docs/operations/getting-started.md)、[Windows 支持范围](https://github.com/nwverse/persona/blob/v0.26.0/docs/operations/windows.md)与[管理员说明](https://github.com/nwverse/persona/blob/v0.26.0/docs/operations/admin.md)。附带的启动器针对以下固定配置，升级版本时先复核路径、协议、文件清单和散列。

| 组件 | 约定 |
|---|---|
| Windows | 已启用 WSL 2。单独的 Debian x64 发行版名为 `Lanya-Persona`，关闭 Windows 盘自动挂载及跨系统程序调用 |
| 账户 | Linux 普通用户 `lanya` 运行 Hub 和节点，`postgres` 运行专用 PostgreSQL 17。需要 Python 3.11 以上及 `setsid` |
| 数据库 | 数据目录 `/var/lib/postgresql/lanya`，数据库名 `persona`，只使用 `/var/lib/postgresql/socket` 的本地套接字和同名角色身份验证 |
| 二进制 | Linux x64 的 `personad` v0.26.0 与 Node.js 24.14.0 位于 `/usr/local/bin`，由 root 管理。用户的 `~/.persona/bin/personad` 指向该版本 |
| SDK | 从同一官方标签取 `integrations/runtime-sdk` 下的 `index.js`、`package.json`、`lib/` 和 `testing/`，保留目录结构放在 `/opt/lanya/integrations/runtime-sdk`，同时保留上游许可证 |
| 桥接 | 用 LF 换行将本库 `scripts/persona_runtime.mjs` 安装到 `/opt/lanya/scripts/`。运行时和 SDK 文件由 root 管理，用户只读 |
| 本机配置 | 依照官方说明生成 `~/.persona/hub.json`，文件权限 0600，父目录与 `log` 子目录 0700。配置本机节点，关闭节点自动更新和局域网公告。HTTP 使用回环端口 `18660`，可选 TLS 仅回环端口 `18662`。管理端限制本机并启用首次设置码 |

启动器只接受固定实例和本机配置。如果端口被占用、安装文件与校验值不匹配，或有其他工作区的近况，先核对部署，不要绕过检查。启动器不创建开机计划。系统重启后可在控制台重新连接。也可在 Windows 终端的项目目录手动管理服务。

```powershell
python -I -B scripts/persona_service.py status
python -I -B scripts/persona_service.py start
```

需要停止时，先确认没有正在使用此专用实例的设备，再执行 `python -I -B scripts/persona_service.py stop`。这不会停止 QQ、DSH 或其他 WSL 发行版。密钥、初始设置码和用户密码只在本机管理，不填入面板测试字段。

## 可复现验证

仓库内运行 `node --test tests/test_persona_runtime.mjs` 与 `python -B -m unittest discover -s tests -p test_computer_bench.py`。测试使用合成数据。另可在已准备官方 SDK 和二进制的隔离 Linux 环境中运行以下命令，启动一次性节点验证列举、分页、拒绝写入和撤回后的读取。它使用独立的测试目录。

```sh
PERSONA_SDK_DIR=/opt/lanya/integrations/runtime-sdk \
PERSONAD_BIN=/usr/local/bin/personad \
node tests/persona_node_e2e.mjs
```
