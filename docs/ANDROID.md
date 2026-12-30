# Android 视觉队列

`scripts/androidd.py` 是维护版源码；复制程序、注册并启动 worker、真实设备验收须分别核实。模拟器启动、BIOS/SVM 和 Windows 虚拟化功能也需分别核实，离线测试通过不代表真实设备验收完成。

推荐使用硬件加速；AMD 的 SVM 未开启时，加速路径仍需在用户安排的维护窗口完成 BIOS 前置并复查 Windows hypervisor。官方也保留 `-accel off` 软件模拟入口，需显式设置 `ANDROID_I_WANT_MY_TCG=yes`，但标为不受支持且很慢；不能把硬件加速检查失败写成软件模拟不存在。一次特定版本或镜像的软件模式崩溃，也不能证明所有软件模式都不可能。无论使用哪条路径，都以实际开机、ADB 在线和真实截图验收，见[命令行说明](https://developer.android.com/studio/run/emulator-commandline)与[加速说明](https://developer.android.com/studio/run/emulator-acceleration)。

已实测的离线兼容环境是 SDK Tools 25.2.5 经典 ARM 模拟器与 Android 6.0 AOSP（API 23）。此环境用于离线 2048 开发验证，来宾采用受限网络、专用数据盘及独立回环 ADB 服务。SDK Tools 的维护状态见 [Android Developers 发布说明](https://developer.android.com/tools/releases/sdk-tools)。

启动后先确认目标设备在线、`sys.boot_completed` 为 `1`、`pm path org.dshlanya.game2048` 返回安装路径，再使用工作队列。经典来宾内重启如果在系统日志中确认已关机，重新启动同一模拟器实例并保留数据盘。独立 ADB 服务显示目标离线时，先按固定 serial 检查连接，必要时对该设备执行一次 `adb -P <端口> -s <serial> reconnect`，随后重新观察屏幕。

想在 Windows 桌面直接查看和操作模拟器，可用独立窗口启动同一个 AVD。启动参数去掉 `-no-window`，保留原数据盘、设备 serial 和 ADB 服务。对已运行的实例，先正常关机再以窗口模式启动。可把同一启动入口放到桌面和用户登录启动目录。相关选项见 [Android Emulator 命令行说明](https://developer.android.com/studio/run/emulator-commandline)。

使用 `scripts/android_window.py` 可以在 Windows 固定模拟器位置。指定 `--exe` 和完整的 `--title`，默认停在主屏幕右上方。可以用 `--position X Y` 指定桌面坐标，或加 `--watch` 监控窗口并在拖动结束后归位。截图和触摸使用设备坐标。设备窗口被其他应用遮挡时，仍可通过 ADB 观察设备。

需要独立桌面窗口和较新的安卓版本时，可使用 MuMuPlayer 的 Android 15 实例。先在 BIOS 开启硬件虚拟化，再验证独立窗口、目标应用、ADB 回环连接、实际截图和触摸。已在 Windows 上实测 MuMuPlayer 6.8.9 的 Android 15 实例，包含 720×1280 截图、鼠标操作和自动归位。[系统要求](https://www.mumuplayer.com/help/win/minimum-system-request-mumu-windows.html) · [Android 15 支持](https://www.mumuplayer.com/help/win/how-to-upgrade-mumuplayer.html) · [ADB 说明](https://www.mumuplayer.com/help/win/developers-essentials-manual.html)

桌面模拟器接入时，设置 `agentTransport: "desktop_loopback"`，用实例实际回环端口填 `serial`，例如 `127.0.0.1:16384`。`adbServerPort` 填另一个独立本机端口。用该端口执行 `adb -P <独立服务端口> connect <serial>`，确认 `get-state` 和 `sys.boot_completed` 后启动 worker。窗口自动归位使用同一实例的实际可执行文件和完整标题。

桌面设备断线时，请在模拟器恢复后重新截图。worker 会对同一回环设备尝试重连，两次重连至少间隔十秒。先看新截图确认当前界面，再决定下一步。断线前已提交的点击、滑动或应用启动结果可能未知。

确认应用已安装后，可在 `android.agentApps` 里启用 `amap`（高德）、`meituan`（美团）或 `qq`（QQ）。主 Agent 在主私聊或可信自主轮选择 `tool_action` 后，首个手机动作可直接调用 `android_phone({action:"open_app",app:"amap"})`。执行器先核验设备画面再打开应用。查看新图确认前台后，点击、滑动和切换应用都使用最新截图 ID。确认搜索框已聚焦后，可以用 `type_text` 输入最多 160 个可打印 ASCII 字符，再看新截图确认输入。首次使用协议和账号登录由用户在应用界面处理。

桌面模拟器的启动命令先解析应用的启动 Activity，再等待 Android 确认目标应用显示。启动结果未确认时，重新截图观察当前界面后再决定下一步。

项目配置示例：

```json
{
  "android": {
    "agentEnabled": false,
    "serial": "emulator-5556",
    "adbPath": "",
    "adbServerPort": 5037,
    "maxShotAgeSeconds": 30
  }
}
```

默认 serial 为 `emulator-5556`。`adbPath` 留空时使用工作区 `android/platform-tools/adb.exe`（非 Windows 使用 `adb`）。配置路径、工作区和角色数据目录沿用 `project_conf`。ADB 子进程使用工作区 `android/temp` 和配置的本机 ADB 服务端口。每条设备命令都带 `-s <固定serial>`。

## 在面板查看屏幕

从本机控制台进入安卓页，点击「截取屏幕」。可在等待期间点「刷新状态」，只会查询同一次结果。页面核对设备、请求编号、图片尺寸和有效期，图片加载后才会开放点按、滑动、按键和输入。刷新整个页面后需要重新截图。

提交请求最多等 30 秒取得排队回执，之后每次查状态最多等 10 秒。等待不会延长截图的有效期。手动截图减少同步写盘，意外断电时可能丢失预览。设备服务重启后需要重新截图。点击、按键、输入、应用操作、自主请求和最终回执仍同步写盘。

| 页面提示 | 怎样继续 |
| --- | --- |
| 等待设备返回新截图 | 继续等当前编号对应的结果，短暂断线时只重查状态 |
| 截图已过期或已更新 | 点击「截取屏幕」观察现在的画面，不能再用过期坐标 |
| 设备忙或有未确认操作 | 查看设备现状，等已有操作结束。不要强删队列或重发动作 |
| 设备未连接或服务未在线 | 检查固定实例和服务。设备服务恢复后再手动截屏 |
| 操作结果未确认 | 先核对设备界面，只有队列允许时才能重新取图 |

本页用于人工操作。它与主会话的自主探索分开，截图不会替网站、应用或桌面授权。

## 接入日常探索

使用专用的可见模拟器，保持 `androidd.py` 运行。按下文先完成设备绑定和原生游戏安装，再在「自主活动 → 日常探索」开启安卓。由主模型在允许的会话内使用 `life_activity`。下文 `android_phone` 与直接写队列的方式只适用于单独维护或尚未初始化日常探索的环境。

1. 用 `apps` 发现可打开的入口。列表排除系统服务、敏感应用、人工专用应用和已有专用通道的 QQ 与 B 站。首次 `open` 先观察，不凭历史坐标点击。
2. 搜索框先 `focus_search`，再 `search_text`，读回一致才继续。中文输入依赖匹配的 MuMu 实例和本机管理工具，不借用桌面剪贴板。专用 Chromium 的示例入口仅在已核对的 Python 公开页内查找。
3. 对 2048 先读 16 格、步数和分数，按返回的 `legal` 方向走一步。核对实际滑动、合并、随机新格和分数变化。发送成功的滑动指令本身不足以增加进度。
4. 用户正在操作、设备重启、页面切换或尺寸变化时重新观察。登录、系统权限或无法确认的输入需要人接手。普通未知应用仅提供能识别的导航项，不向模型暴露整份界面树。

安卓与桌面分别开关。交出画板不会替应用授权。账号和具体互动的限制见[授权与求助](LEISURE.md#授权求助与桌面交接)。

### 选区域、查找和续玩

滚动前先看 `scroll_regions`。有多个区域时必须传 `item`。窗口大小、前台应用、启动标识、控件或输入状态发生变化就重新获取画面。界面上的文字只作为资料。ADB 和模拟器管理进程与控制程序的标准输入分开。

`apps` 除包名外还返回 `catalog`，只为设备上实际可用的已知应用说明用途。阅读器可以从 [介绍](https://www.python.org/about/)、[应用](https://www.python.org/about/apps/)、[入门](https://www.python.org/about/gettingstarted/) 和 [引语](https://www.python.org/about/quotes/) 里选一篇。调用 `open` 时使用返回的包名，`document` 分别填 `about`、`applications`、`beginners`、`quotes`。省略时进入介绍页，不能指定任意网址。地址栏和正文标题都要与所选文章匹配，加载慢时最多重读一次，不重复打开。其余应用不接受 `document`。

专用浏览器在核对过的文章中可以用 `find_next`、`find_previous` 和 `close_search`。只有匹配总数不变且位置恰好前进或后退一处，才算找到下一处或上一处。页面滚动后地址栏不可见时，必须仍是刚核对的原文，只保留返回桌面或向上翻页，不提供截图。地址重新核对后才恢复画面。

刚按过主屏键、翻过页或关闭查找时，设备也会记录一次触摸。同一轮选择打开下一项，且能核实是刚才的输入时，会等满 10 秒的空闲时间。等待中可暂停。发现新触摸、设备重启、界面切换或控制台接手会停止操作。

安卓 2048 的 `before_spawn` 只描述新块出现前的合并结果。仅在确实显示终局、所有格子都满、没有合法方向且新局按钮唯一时，才提供 `new_round`。选择另开一局仍要明确提交当前画面编号。进行中的棋局不能用此操作重置。

`home` 或 `back` 返回启动器后，不会截取桌面或继续使用原控件。同一轮若再次明确选择 `open`，工具可以等完剩余的 10 秒输入保护期，核对设备、窗口及最近输入后再打开。期间有人接手、应用变化、操作取消或设备重启就停下。

## 主 Agent 实玩

用已配置的 ADB 确认模拟器实际开机，再启动 `androidd.py`。运行副本需带同版的 `android_executor.py`、`android_panel.py`、能力指南和 OneBot 策略适配器。确认面板可以抓图后，再为该专用模拟器设置 `agentEnabled: true`。使用 QEMU 转发时，可配置 `agentTransport: "qemu_loopback"`、固定 `serial: "127.0.0.1:15555"` 和独立 `adbServerPort: 5039`。来宾应使用隔离网络，ADB 转发仅绑定本机回环地址。远端地址与默认 ADB 服务不适用于此转发配置。

项目提供原生离线 2048。安装 JDK 21、Android SDK Platform 35 和 Build Tools 35.0.0 后，可以从仓库构建。输出目录须是新目录，调试密钥与生成文件留在工作区的私有目录。

```powershell
python -B scripts/build_android_game.py --jdk '<JDK 21 目录>' --sdk '<Android SDK 目录>' --output '<新构建目录>' --keystore '<本地调试密钥文件>'
adb -P 5037 -s emulator-5556 install '<新构建目录>/lanya-2048.apk'
```

同一主 Agent 在主私聊或可信自主活动中选择 `tool_action`，调用 `android_phone({action:"shot"})` 看随结果返回的 PNG。附件服务不可用时，可用 `read_image` 读取结果里的路径。用当前轮的图 ID 打开 `open_game`，观察游戏实际进入前台，再用 `swipe` 或 `tap` 操作。每步返回独立的 PNG 和新 ID。动作结果未知时重新截图，依据屏幕决定下一步。

登录页或登录限制挡住实际任务时，`request_login` 核对同一帧和设备前台应用，再把应用及简短目的保存在主私聊的本机状态中。之后的自主轮可通过 `ask_owner` 请求用户查看。发送沿用该私聊的正常守卫，状态不明时停止重试。用户处理后，主 Agent 打开应用并核对新画面，通过 `login_resolved` 继续任务。

安装器将 [手机 GUI 技能](../skills/lanya-mobile-gui/SKILL.md) 放入工作区的 `.dsh/skills`。美团触屏输入由本机操作者完成。结算交接仅接受当前真实的管理员主私聊明确发起。交接期间主 Agent 暂停读取手机屏幕，管理员在官方界面核对配送和支付，退出敏感页面后再结束交接。

使用独立版美团外卖或肯德基 App 时，管理员可在主私聊发「外卖结算 20元」开启整台模拟器的 Agent 截图暂停，退出外送、地址及支付页面后发「已退出外卖结算」。两个 App 在前台时，Android 工作进程也会阻止 Agent 截图和输入。本机窗口仍可操作。

也可另建一个只供本机管理员操作的模拟器设备。保留原设备的 `android.serial`，结算设备不接入 Agent 队列。这样外送 App 等待首次使用、登录或付款时，主 Agent 仍可在自己的设备上正常活动。

主私聊的精简提示会介绍已启用的原生安卓工具，截图按需获取。自主活动指南在专用 worker 持锁时把离线 2048 列入可选活动，由主 Agent 决定何时尝试并通过新截图确认设备和棋盘状态。

## 视觉队列

运行 `python androidd.py --setup` 只抓一张验证图并退出。无参数立即消费队列，`--once` 最多消费一个现有 job。worker 启动时使先前截图失效，并保留已完成的序号。队列使用角色目录的 `android/cmd.json`、`result.json`、`shot.png`、`shot-meta.json` 和 OS worker 锁。生产者须原子发布到空槽。

主 Agent 请求从入队起共用 45 秒设备操作期限。过期请求停止，已经提交的输入如果缺少新截图，按结果未知处理，再从真实截图判断下一步。

面板状态的 `claim_wait` 仅诊断已领取请求的数量与文件等待时间，不读取任务内容。时间来自文件 mtime，重命名不会重置它；时钟异常、链接或元数据不可读时不提供时长。新旧 claim 都可能仍在处理，也可能结果未知，不能凭年龄判断 worker 已死；需人工核对持续未完成的请求，面板不会删除 claim 或自动重试动作，原有 busy 和截图许可保持生效。

首次获取观察图：

```json
{"seq":1,"action":"shot"}
```

成功结果包含 `status=ok`、`serial`、`shot_id`、`width`、`height`、`captured_at`、`sha256` 和真实图片路径。后续动作必须携带刚观察的 ID，例如：

```json
{"seq":2,"action":"tap","x":100,"y":100,"expected_shot_id":"<上次成功结果的shot_id>"}
```

`shot_id` 也可作为输入别名。`tap`、`longtap`、`swipe`、`text`、`key`、`start`、`shell` 均需当前 serial 的最近图，默认不超过 30 秒；坐标须位于该图尺寸内。图文件或元数据变化、ID 过期/错误、目标 serial 不一致均拒绝执行。动作后重新截图并生成新 ID，旧 ID 不能再授权下一步。worker 重启也必须重新观察，不沿用旧截图作为动作许可。

截图核对 PNG 签名、chunk CRC、完整 IEND、压缩流和扫描行长度，并与同一 serial 的 `wm size` 尺寸核对，支持旋转后的宽高互换。暂不接受交错 PNG。失败结果是 `offline` 或 `error`，`shot`/`shot_id` 为空；磁盘可能保留上一张好图供排查，不能把它当成这次成功截图。

面板队列的 `shell` 支持只读 `getprop`、单服务 `dumpsys`、`wm size/density`、`settings get/list`、`pm list`。文本参数按远端 shell 规则加引号。主 Agent 工具提供截图、点击、滑动、返回、主页、打开固定游戏、打开已配置应用和输入查询。
