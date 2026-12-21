# Qoder × Freefall 接入套件

让 Qoder 在对话里驱动真实 macOS 桌面：开浏览器、点搜索框、输入、回车。Qoder 只负责发任务和验收，看屏幕和动手交给 Freefall 自带的采集与注入能力，中间经 Freefall 的 MCP bridge 连接。

本仓库是一份可迁移的接入说明加配套脚本：照下面的步骤在一台新 Mac 上从零做到能发 drive 任务，不需要读源码。过程复盘（为什么是这些步骤、踩过哪些坑）见《Qoder接入Freefall接入实录.md》。

## 工作原理

```
Qoder CN ──MCP stdio──▶ freefall mcp (bridge) ──WS──▶ freefall serve (brain)
                                                        │  模型规划 / 安全闸 / 确认
                                                        │  WS :8765
Freefall.app ◀──────────────────────────────────────────┘
  眼睛: ScreenCaptureKit 采集推帧
  手:   CGEvent HID 注入执行命令
  审批: 确认胶囊，用户点 Now 批准
```

brain（serve）是独立 Python 进程：收帧、调模型、过安全闸、下发命令。app 和 bridge 都是它的 WS 客户端。drive 权限由两件事决定：session 声明的 modes，以及 drive 同意（app 的 Allow Drive mode 开关 + config 的 `drive_allowed`）。

已验证能力：发任务、observe 看真实帧、open/click/type/press 执行、确认→点 Now→批准→真注入闭环。已知未完成项：任务自然走到 done 需要严格执行下文操作协议（点完 Now 后双手离开）。

## 环境要求

- macOS（Apple Silicon 或 Intel），已安装 `/Applications/Freefall.app`
- 一个 OpenAI-compatible 网关与模型（示例用 OpenLUX 网关的 `deepseek-v4.1-flash`）
- Qoder CN，或任何支持 stdio MCP 的宿主
- 终端 shell 为 zsh（示例命令按 zsh 写）

## 安装与配置

### 第 1 步：给 Freefall.app 授权

打开系统设置 > 隐私与安全性，把**屏幕录制、辅助功能、输入监控**三项授给 Freefall.app（首次运行 app 会引导）。

注意授权主体是 app 自己，不是 Qoder 也不是 Terminal：macOS 的 TCC 权限归因于启动进程的宿主 App。不要试图让 Qoder 替 app 截屏——无权限时截屏不报错，只返回没有窗口的壁纸画面，很难察觉。

### 第 2 步：把网关密钥写进 shell 环境

在 `~/.zshrc` 末尾加一行（值换成你自己的）：

```zsh
export OPENLUX_API_KEY="你的密钥"
```

然后 `source ~/.zshrc`。密钥只放在这里：配置文件只写环境变量名，任何文档、日志、仓库都不出现值。

### 第 3 步：写 brain 配置

创建 `~/.config/freefall/config.toml`：

```toml
provider = "openai-compatible:deepseek-v4.1-flash"
decider = "local"
# brain 由终端启动、app 非 owner；开此开关才接受 app 会话的 drive 同意
drive_allowed = true

[base_urls]
openai-compatible = "https://api.openlux.ai/v1"

[keys]
# 只写环境变量名，密钥值不落盘
openai-compatible = "OPENLUX_API_KEY"
```

换网关/模型时改 provider 与 base_urls 两行；`[keys]` 的值永远是环境变量名。

### 第 4 步：启动 brain serve

```zsh
zsh -ic 'nohup /Applications/Freefall.app/Contents/Resources/brain/python/bin/python \
  -m freefall serve >> /tmp/freefall_brain.log 2>&1 &'
```

用 `zsh -ic` 是为了加载 `~/.zshrc` 里的密钥（GUI 和普通 nohup 不继承）。预期结果：

```zsh
tail -2 /tmp/freefall_brain.log
# brain listening on ws://127.0.0.1:8765/v1/session (provider=openai-compatible:deepseek-v4.1-flash decider=local)
```

如果端口被旧 serve 占用：`pgrep -fl "freefall serve"` 找到 pid，`kill <pid>`，再 `rm -f ~/.freefall/control-8765.sock`（残留控制套接字会挡路），然后重跑本步。

### 第 5 步：从终端启动 Freefall.app

```zsh
zsh -ic '/Applications/Freefall.app/Contents/MacOS/Freefall >/dev/null 2>&1 &'
```

必须从带密钥的终端起：从 Finder/Dock 启动的 GUI 进程看不到 `~/.zshrc` 的环境变量。app 已在跑就先 Cmd+Q 退出再执行本步。

### 第 6 步：app 内四个设置

点菜单栏的 Freefall 图标打开面板：

1. **收编外部 brain**：点面板里的 brain 连接项，接受提示 "Using the brain already running at ws://127.0.0.1:8765/v1/session"。若提示 "could not prove it is the brain Freefall started"，说明收编没触发：确认第 4 步 serve 在听、删 control sock、重启 app 再点。
2. **开 Allow Drive mode**（Settings 里，描述为 "Drive uses your real mouse and keyboard. Press Esc twice to stop."）。
3. **Settings > Models** 选 `openai-compatible:deepseek-v4.1-flash`，与 config.toml 保持一致。app 界面的选择会覆盖 config 的 planner，选错会报 missing key。
4. **确认等待时长改固定值**：找描述为 "How long a confirmation waits. If you don't choose Now, Freefall does not do it." 的设置项，选 10 秒或 60 秒这类固定档，**不要选 "Detect automatically"**——默认自动档会在约 3 秒内替你拒绝确认，人来不及点。

核对落盘（可选）：`defaults read ai.freefall.app` 应见 `mode=drive; driveConsent=1; countdown=10`（或你选的秒数）`model="openai-compatible:deepseek-v4.1-flash"`。

### 第 7 步：在 Qoder 注册 MCP bridge

编辑 `~/.qoder-cn/settings.json`，在 `mcpServers` 里加：

```json
"freefall": {
  "command": "/Applications/Freefall.app/Contents/Resources/brain/python/bin/python",
  "args": ["-m", "freefall", "mcp"]
}
```

重连 MCP 后应能看到九个 `freefall_*` 工具（run_task、observe、task_status、tasks、act、decide、point、set_mode、stop）。

### 第 8 步：验链路

在 Qoder 里调 `freefall_observe {}`。预期：`mode:"drive"`、`label:"Listening"`、返回一张 JPEG 帧且**帧里能看到窗口内容**。

- 帧只有壁纸没有窗口 → 屏幕录制授权不对，回第 1 步。
- label 不是 Listening（如 Paused）→ 点菜单栏 Freefall 图标恢复会话。
- 报 drive 不可用 → 回第 6 步核对 Allow Drive mode 与 config 的 `drive_allowed`。

到这里接入完成。

## 日常使用

### 发一个任务

```
freefall_run_task {
  "text": "打开 Chrome 访问 baidu.com，页面加载后点击页面正中间的搜索框，输入 Porry 并按回车搜索",
  "mode": "drive"
}
```

文案三要点：给真实 URL（不要猜地址）；给强位置锚点（"页面正中间的搜索框"比"搜索框"命中率高得多）；页面要加载就让模型 wait。返回 task_id 后任务开始跑。

### 操作协议（不遵守会被掐停）

1. 发枪后**双手离开键鼠**，全程只看。运行中任何真人输入（包括在 Qoder 聊天框打字）都会触发 `computer.input.nack`，会话立即停止。
2. 执行到需批准的动作（如焦点未知时的 press return）会弹确认胶囊，标签变 "Waiting for you"。
3. 鼠标**一次到位**点胶囊上的 **Now**。按回车、点别处都不算批准。
4. **点完 Now 立刻双手离开**，再等 10~30 秒：模型要看结果屏幕才会宣布 done，这期间动鼠标会再次触发 nack。
5. 双 Esc 是原生急停，任何时刻可用。

### 验收

- `freefall_task_status {"id": <task_id>}`：state=done 即完成；stopped 时看 notes 里的原因。
- 步级现场：`~/Library/Application Support/Freefall/history.json`，每步有 line / ok / via（workspace=应用激活类，hid-events=真注入，noop=wait/inspect）。
- 屏幕现状：`freefall_observe {}`。

## 排障速查

| 症状 | 原因与处理 |
|---|---|
| run_task 报 drive 不可用 | Allow Drive mode 没开，或 config 缺 `drive_allowed=true`（第 6 步） |
| app 拒认 serve / 不连接 | control sock 残留；serve 没在听；收编没触发（第 4、6 步） |
| missing key | app Settings 模型与 config 不一致；serve/app 没从带 key 的 shell 起（第 2、4、5 步） |
| observe 帧只有壁纸 | 屏幕录制授权主体不对（第 1 步） |
| 确认约 3 秒自动拒绝 | 确认等待是 "Detect automatically"，改固定秒数（第 6 步第 4 项） |
| 任务 0 步即 stopped | 运行中打了字/动了鼠标：nack 接管（操作协议第 1 条） |
| 批准成功后立刻 stopped | 点完 Now 动了鼠标（操作协议第 4 条） |
| stopped + "command failed or denied" | 看 history 最后一步：ok=false 是执行失败；confirm 被拒是确认问题；open 重复多次是模型循环（换文案锚点重发） |
| 单命令 10~20 秒 | 模型网关 TTFB 占耗时约九成，随历史重发递增；属预期，短任务可缓解 |
| 截屏卡约 30 秒 | 两个采集进程互挤；pgrep 查残留客户端并 kill（自研客户端与 app 不能同时采集） |

更深的定位用探针：`assets/fflog.py` + `assets/restart_serve.sh`（先把脚本里 kill 的 pid 改成当前 serve pid）。重启后每笔 confirm 往返与命令结果落在 `/tmp/freefall_confirm.log`，能看到 app 回的是 approved=true/false、等了多久、有没有 nack。探针只在 serve 进程内 monkey-patch，不改 app 包。

## 可选路线：自研 WS 客户端

宿主没有屏幕录制权限、或 bridge 版本不声明 drive modes 时，可借已授权宿主（Terminal）跑 `assets/freefall_drive_ws.command`（双击即跑）：它冒充 app 真截屏真注入，含双开守卫与终态退出。协议与补偿语义见实录第二、三节。注意它与 Freefall.app 不能同时采集。

## 已知限制

- 模型（deepseek-v4.1-flash）点击坐标高方差：强锚点 + wait 可稳定，弱文案可能点偏；爱原地重复 open 循环；type 内嵌换行不产生 Return（app 通道由模型独立发 press return 规避）。
- app workspace 通道 `open "应用名"` 只激活不导航；导航用 URL 形式 open 或地址栏输入。
- 网关 TTFB 9~17 秒且随上下文增长，任务整体偏慢属预期。
- 同一时刻只能有一个采集主体（app 或自研客户端）。

## 安全约定

- 密钥值只存 shell 环境；config 只写环境变量名；文档与日志不出现值。
- 任务 URL 必须真实且与目标一致，不猜地址、不用代理顶替。
- drive 用真实键鼠：跑任务时人不要抢方向盘；双 Esc 急停始终可用。

## 目录结构

```
.
├── README.md                          本说明
├── Qoder接入Freefall接入实录.md         过程复盘与技术点清单
├── Qoder接入Freefall技术与设计文档.md    链路技术栈与三个承重设计的原理展开
└── assets/
    ├── freefall_drive_ws.py           自研 WS 客户端（路线 A）
    ├── freefall_drive_ws.command      Terminal 双击启动器（含双开守卫）
    ├── fflog.py                       serve 进程内 confirm/结果探针
    └── restart_serve.sh               带探针重启 serve（kill pid 按现场改）
```

运行期日志：`/tmp/freefall_brain.log`（serve 输出与任务终态）、`/tmp/freefall_confirm.log`（探针）、`/tmp/freefall_drive_ws.log`（路线 A 每枪）、`~/Library/Application Support/Freefall/history.json`（app 步级历史）。
