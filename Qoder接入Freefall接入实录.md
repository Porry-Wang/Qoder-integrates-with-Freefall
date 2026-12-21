# Qoder 接入 Freefall 实录：从自研客户端到官方通道

这篇文章记录 2026-12-20 到 21 日我们把 Freefall 接进 Qoder 的完整过程：想做什么、先试了什么、在哪里撞墙、怎么把墙拆开的、最后停在哪一步。主体是九个卡点的放大回顾，每个卡点都先把场景和问题本身讲清楚——当时看到了什么、为什么难判断、一度以为是什么——然后才给排查过程、解决措施和方案分析。读完你应该能清楚回答三件事：这条链路每个组件各自干什么；过程中哪些结论是错的、被什么证据推翻；以及如果换一台 Mac 重做，哪些坑可以提前绕开。

配套的逐步操作说明在同目录 `README.md`，链路技术栈与承重设计的原理展开在《Qoder接入Freefall技术与设计文档.md》。本文不重复命令清单，只在故事需要时贴出当时真正跑过的命令和日志。

## 一、想做什么

Qoder 是对话式 agent：能写代码、跑 shell、读文件，但碰不了图形界面。Freefall（walidboulanouar/freefall）是一个 macOS 桌面自动化项目：它截屏、把屏幕交给模型规划、再把模型输出的命令用真实键鼠事件打回去。我们想要的组合很明确——Qoder 负责编排和验收，Freefall 负责看屏幕和动手，中间用 Freefall 自带的 MCP bridge 连接。这也是用户点名的原则：宿主 agent 只做编排，执行能力来自被集成的专业客户端，而不是自己再造一套截屏加注入。

模型后端用用户的 OpenLUX 网关跑 DeepSeek flash（`openai-compatible:deepseek-v4.1-flash`，base URL `https://api.openlux.ai/v1`）。密钥有一条硬规矩：值只存在于用户 shell 环境里，配置文件中只写环境变量名 `OPENLUX_API_KEY`，对话、日志、文档里永不出现值。另一条硬规矩是任务里的 URL 必须是真实目标地址（本例 baidu.com 由用户给定），不允许猜地址、不允许用代理地址顶替。这两条约束后来直接决定了启动方式：GUI 进程不继承 shell 环境，所以 serve 和 app 都必须从带 key 的终端里起。

## 二、先认识 Freefall 的三件套

Freefall 装好后是三个东西，理解它们的分工是后面所有权限问题的钥匙。

`Freefall.app` 是菜单栏常驻的 GUI 进程，负责屏幕采集（ScreenCaptureKit）、键鼠注入（CGEvent）、drive 同意开关、确认胶囊这些和用户直接打交道的部分。`freefall serve` 是 brain：一个 Python 进程，在 `ws://127.0.0.1:8765/v1/session` 上开 WebSocket 服务，收帧、调模型、过安全闸、下发命令、记时钟。`freefall mcp` 是 bridge：把 brain 的能力包成 MCP 工具（run_task、observe、task_status 等九个），供 Qoder 调用。

关键在于 brain 独立成进程：模型密钥、规划逻辑、安全策略都在 brain 侧，app 和 bridge 都只是它的 WS 客户端。于是"谁能干什么"不取决于你是谁，而取决于你连上 8765 之后声明了什么 modes、有没有 drive 同意。这一点我们在自研客户端上第一次验证：bridge 自己的 session 不声明 drive modes，所以经 bridge 只能 dry-run；而一个自定义客户端在 `session.create` 里声明 modes 加 drive_consent，就能拿到真驱动权限。当时跑通的握手长这样（摘自 `assets/freefall_drive_ws.py`）：

```json
{"type": "session.create",
 "data": {"modes": ["drive", "background", "dry-run"],
          "drive_consent": true, "mode": "drive", "platform": "macos",
          "displays": [{"id": 1, "origin": [0, 0],
                        "width_pt": 1512, "height_pt": 945, "scale": 2}]}}
```

服务端有两道闸：请求的 mode 必须在客户端声明与服务端允许的交集里；drive 同意要么来自 owner 证明，要么来自 config.toml 的 `drive_allowed=true`。屏幕帧走二进制：13 字节头 `struct(">BdI")`（kind=1、客户端时间戳、序号）加 JPEG 字节，随后补一条 `media.frame.meta` 告诉 brain 这帧的序号和采集时间。命令逐条下发（`computer.commands`，30 秒超时），执行完回 `computer.command.results{cmd_id, ok, at}`；需要人批准的动作走 `confirm.request` / `confirm.reply`；双 Esc 急停是 `computer.input.nack{scope:"escape"}`。这套协议后来在官方通道上原样复用，没有第二套。

## 三、两条路线：先假 app 证链路，再回官方通道

开工时的现实是：Qoder CN 自己没有屏幕录制权限（辅助功能后来才放开），而 bridge 又只能 dry-run。要证明"协议 + 模型 + 注入"整条链可行，最快的路是借 Terminal 这个已经双授权的宿主，跑一个自研 WS 客户端冒充 app：自己截屏推帧，自己收命令注入。这就是路线 A，十三枪测试都走这条路。它证完了链路，也顺便量出了模型和注入层的边界（卡点二、三、四）。

链路证明后回到用户要求的形态——路线 B：app 开着当眼睛和手，Qoder 经 bridge 发任务。前半程是入口配置（卡点五、六），过完后 observe 验帧通过：真实 JPEG、mode=drive、label=Listening，帧里窗口内容齐全。然后连发三枪任务（3155088289800001/2/3），全部停在同一个地方：`press return` 的确认。history.json 里已执行的步全 ok=true，press return 从未执行，终态都是 "Task stopped: command failed or denied"。这就是卡点七的悬案现场，也是全程最曲折的一段。

路线 A 还留下一个顺带的测量：brain 每条命令结束会发 `clock.report`，把耗时拆成七段。第十三枪里真实的一条是：

```json
{"cmd_id": "c_000000000010", "obs": 1133.4, "net": 13955.2,
 "inf": 5621.4, "line": 190.6, "disp": 1.0, "app": null, "fb": null}
```

obs 是帧从采集到发起请求的新鲜度，net 是请求发出到模型首字节（TTFB），inf 是首字节到首行命令，line 是命令行流式传输，disp 是下发延迟。这条里 net 13.9 秒、inf 5.6 秒，其余全是毫秒级——单命令耗时的约九成在模型网关往返，不在 Freefall 链路。而且 TTFB 从 9.7 秒涨到 17.1 秒，与每轮重发的上下文体积增长同向：请求每轮整体重建重发，滚动历史窗口（已执行命令、反馈、笔记）随任务推进填满，截图每轮都在。结论是慢在网关和上下文体积，缓解靠短任务和减少循环，优化链路本身没有意义。

## 四、卡点回顾

以下九个卡点按过程先后排列。每个卡点先还原场景与问题，再给排查与解决，最后是方案分析——为什么是这个解法、否掉了什么、代价和边界在哪。

### 卡点一：截屏"看起来正常"，画面里却没有窗口

**场景与问题。** 路线 A 之前要先回答一个问题：Qoder 自己能不能当采集宿主？早期探针从 Qoder 的子进程截了一张图，图上有颜色、有菜单栏、有真实像素，看起来完全正常，我们据此下了"Qoder 能截屏"的结论。直到第二张截图出来：明明开着的 Qoder 窗口，画面里一个都没有，整张图只有壁纸和菜单栏。更添乱的是，当时辅助功能权限刚放开，`AXIsProcessTrusted()` 返回 True，注入测试也正常——"注入能用"进一步强化了"权限齐全"的错觉。整个过程没有任何报错：截屏 API 正常返回，帧协议正常推送，序号和时钟都健康。坏的不是链路，是像素内容，而内容降级是静默的。

**排查与解决。** 对照 macOS TCC 机制才看清：授权主体是启动进程所在的宿主 App，子进程继承宿主权限；屏幕录制没授时，ScreenCaptureKit 不报错，而是返回一张只有壁纸的降级画面。Terminal 双授权齐全所以路线 A 借它；Qoder 缺屏幕录制，它的子进程截到的就是壁纸。判据由此修正：不是"有没有真实像素"，而是"画面里有没有窗口内容"。路线 B 的形态也由此定死：眼睛交给 Freefall.app 自己（它双授权齐全），Qoder 只通过 observe 看 app 推来的帧。

**方案分析。** 这个陷阱的根源是 macOS 的隐私设计：无权限时给降级画面而不是报错，防止应用靠错误信息探测权限状态。代价是排障者必须拿"窗口可见性"当判据，任何"截到了图"的断言都要再看一眼图里有什么。被否的路线是"让 Qoder 替 app 截屏"：给 Qoder 授全权限后它的子进程确实能采集注入（用户也表态缺权限会自己去系统设置开），但这不是协议要求，只是 TCC 宿主选择；在用户当前的权限状态下，借已授权宿主是最短路径。这条教训后来回写进长期记忆的 TCC 排障条目。

### 卡点二：每次截屏卡 30 秒——两个采集进程互挤

**场景与问题。** 路线 A 调试期间，自研客户端的截屏开始规律性卡顿：每次 grab 卡 30.05~30.08 秒才返回，数值稳定得像某种超时。第一反应是模型慢或链路慢，但 clock 七段里异常的是 obs（帧新鲜度）而不是 net（网关 TTFB）——慢在采集端，不在规划端。当时 Freefall.app 也开着，它的 ScreenCaptureKit 采集流还在推帧。

**排查与解决。** 两个采集主体同时抢屏幕采集队列，互相挤压出固定的 30 秒拥塞指纹。解法是互斥：同一时刻只允许一个采集主体。自研客户端的启动器（`assets/freefall_drive_ws.command`）加了双开守卫，用 pgrep 查残留采集进程，有就先 kill；任务到终态立刻退出释放采集队列，不挂着占位。pgrep 的模式要用括号技巧（如 `[f]reefall`）防自匹配——否则守卫把自己也算进去，永远判"有残留"。

**方案分析。** 30 秒这个数值本身就是诊断线索：它太规整了，不像负载波动，像某种资源仲裁的超时周期。区分"采集慢"和"网关慢"靠的是 clock 的分段归因——obs 异常指向采集，net 异常指向网关，两者不会互相伪装。被否的做法是"两个采集并存、各取所需"：SCK 的采集队列不是为多客户端并发设计的，并存必然互挤；协议层面 brain 也只认一条帧流，双采集没有意义。守卫的代价是调试时要记得先关 app 的采集（或退出 app），这个纪律写进了 README 的排障表。

### 卡点三：字打进去了，回车没发生

**场景与问题。** 路线 A 早期一枪，模型输出 `type "example.com\n"`，把回车嵌进了字符串。执行后屏幕上地址栏确实出现了 example.com，但页面没有跳转——字打进去了，Return 键没有按下。任务停在那里等一个永远不会发生的导航。同一时期还有另一个能力缺口：模型发 `open "Chrome"`，Python 侧 Executor 在 live 模式直接拒绝（"open needs the Freefall app client"），命令根本执行不了。

**排查与解决。** 翻注入端源码（`B/act/quartz.py`）找到根源：type 走 unicode 路径，`CGEventKeyboardSetUnicodeString(ev, len(text.encode("utf-16-le"))//2, text)`，事件的键码参数是 0——它送的是字符本身，不产生真实键码事件，字符串里的 `\n` 只是一个字符，不会按下 Return 键。客户端补偿：把含换行的 type 拆成逐段 type，段间插独立的 `press return`（走键码路径，真按键）。第十枪验证了这个修复：执行行里出现独立的 `press return (2 events)`，任务终态 done。open 的补偿是改用 `/usr/bin/open` 兑现：URL 形式直接打开，应用名形式 `-a` 启动，失败再对 `/Applications` 做模糊 glob 匹配（模型爱发"Chrome"这种短名）。另加前台守卫：注入类动词执行前检查前台应用黑名单（Qoder、Terminal、微信、Finder），防止把 URL 打进聊天框、把键敲进终端；open 豁免，因为它本身就是切前台动作，拦了就死锁。

**方案分析。** 注入有两条刻意分开的路径：unicode 送字符，不依赖键盘布局，中文和特殊符号都能进，但没有键码语义；press 走布局表查键码，产生真实 key down/up，快捷键和 Return 必须走这条。模型把回车嵌进 type 是它的输出习惯，协议没有义务替它兑现，客户端补偿是路线 A 的本分。app 通道不需要这个补偿——模型在 app 会话里会独立发 press return。被否的做法是"让 unicode 路径识别 \n 转成 Return"：那会改变注入语义，影响所有走 type 的场景，不如在解析层拆段来得局部。open/copy 是 app 专属动词（workspace 激活与粘贴板权限），Executor 显式拒绝而不是假装执行，这个能力边界后来也写进了设计文档第 3 节。

### 卡点四：点击"系统性偏底"——一个被第十三枪推翻的结论

**场景与问题。** 路线 A 第十、十一枪，模型的 click 坐标 y≈800/831（帧高），换算成全局点坐标约 945pt，正好落在屏幕最底那条 Dock 带；第十枪 x=128 命中 Dock 第二格，也就是 Safari——这解释了用户看到的"中途为什么开了 Safari"。两枪都偏底，我们一度怀疑默认浏览器设置，查了 https handler 是 Chrome，排除；然后下了一个重结论："垂直坐标系统性偏底，点击类任务不可托付。"这个结论当时看起来证据充分：多次采样、方向一致、还排除了一个干扰假设。

**排查与解决。** 第十三枪换了文案：给强位置锚点（"点击页面正中间的搜索框"）并加 `wait 2000` 等页面加载。模型发出 `click 640 250`，换算 (756pt, 295pt) 精确命中百度搜索框，任务 done。同一个模型、同一条链路，坐标从 Dock 带跳到了页面正中——"系统性偏移"不成立，真实结论是高方差：弱文案下点击落点散布大，强锚点加等待能把它稳定住。纯键盘任务（第十二枪）则一直可靠。

**方案分析。** 误判的根源是小样本加确认偏误：两枪偏底就归纳出"系统性"，而方差大的分布里连续两次落在同一区域并不罕见。推翻它靠的是改变输入条件（锚点强度）再观察，而不是继续在同一条件下采样。这个修正有实际后果：任务文案必须给强位置锚点（"页面正中间的搜索框"比"搜索框"命中率高得多），页面要加载就让模型 wait；点击类任务不是不可托付，是要喂对文案。旧结论当时已写进长期记忆，用户确认后回写修正——错误结论留在记忆里会误导下一次集成，这比结论本身错了更危险。

### 卡点五：app 拒认我们起的 serve

**场景与问题。** 路线 B 第一步，从终端起好 `freefall serve`，日志确认在听 `ws://127.0.0.1:8765/v1/session`，然后打开 app 准备连接。app 拒绝了，提示文案是："Another program is answering on the brain's port and could not prove it is the brain Freefall started"。困惑点在于：端口上跑的明明就是 freefall serve，代码同一个 bundle 里的，怎么就"不是 Freefall 起的 brain"了？而且 serve 日志一切正常，observe 经 bridge 也能通——链路没坏，是 app 单方面不认。

**排查与解决。** 翻 `B/server/__init__.py:40-90` 看清信任机制：app 自己启动 brain 时会生成一次性 owner token，只经环境变量传给子进程，握手用 HMAC nonce 双向证明（源码注释写明 never logged、never written anywhere）。我们从终端起的 serve 没有这个 token，证明不了"我是 app 起的"，拒认是设计生效而不是 bug。但 app 同时支持收编外部 brain，二进制里的另一段文案是："Using the brain already running at ws://127.0.0.1:8765/v1/session … this brain was started outside the app and uses its own environment"。触发收编的操作：重启 app，点菜单栏面板里的 brain 连接项，接受收编提示。收编后 app 以非 owner 客户端身份连入，drive 同意靠 config 的 `drive_allowed=true` 过第二道闸，再在 Settings 里开 "Allow Drive mode"（落盘 plist `driveConsent=1`、`mode=drive`）。中间还踩了一个小坑：残留的 `~/.freefall/control-8765.sock` 会挡路，重启 serve 前要删。

**方案分析。** 被否的路线是"让 app 自己启动 brain"：那样 token 齐全、全自动，但 brain 的环境由 app 决定，而 GUI 进程不继承 `~/.zshrc`，密钥进不去（卡点六）；调试形态也需要手动控制 serve 的启停与探针注入。收编路径的代价是 app 以非 owner 身份接入，安全性依赖 loopback + 用户级同意 + "外部客户端只能把设置改得更严"的约束，而不是 token 证明。这个取舍在设计文档第 4 节展开。control sock 残留是 unix socket 的常见坑：进程死了套接字文件还在，新进程 bind 同路径会失败，删文件即解。

### 卡点六：missing key——密钥明明在环境里

**场景与问题。** 收编完成后发任务，app 自有会话报 missing key。困惑点很直接：`~/.zshrc` 里 export 了 `OPENLUX_API_KEY`，config.toml 的 `[keys]` 也写了环境变量名映射，终端里 echo 得到值（存在性确认，不打印值），为什么还缺 key？而且 bridge 经手的 dry-run 任务不报这个错，偏偏 app 会话报。

**排查与解决。** 查出来是两个独立原因叠加。其一，模型选择有两层：app Settings > Models 的选择优先于 config.toml 的 planner，而 app 里当时选着 `openrouter:anthropic/claude-haiku-5.5`，OpenRouter 的 key 根本没存——报 missing key 的是这个被选中的 provider，不是我们配好的 deepseek。改选与 config 一致的 `openai-compatible:deepseek-v4.1-flash` 后对齐。其二，环境继承面：从 Finder/Dock 启动的 GUI 进程看不到 `~/.zshrc` 的环境变量，app 和它起的子进程都拿不到 key。所以 app 也要从带 key 的终端起（`/Applications/Freefall.app/Contents/MacOS/Freefall >/dev/null 2>&1 &`），serve 则用 `zsh -ic 'nohup … -m freefall serve … &'`——`zsh -ic` 的 `-i` 强制交互模式加载 `~/.zshrc`，普通 nohup 不继承。

**方案分析。** 两个原因对应两条独立的排查线：配置覆盖顺序（app UI > config）和环境继承面（GUI vs shell）。missing key 这个报错本身不区分"没配"和"配了但进程看不到"，必须两侧都查。被否的做法是"把 key 写进 config 文件"：违反密钥硬规矩（值只存 shell 环境，config 只写变量名），而且写进文件就多一个泄露面。`zsh -ic` 是 GUI 不继承 shell 环境这个 macOS 常识的直接推论，不是 Freefall 特有的要求；任何需要 shell 环境的 GUI 进程都适用。这条后来固化成 README 的第 4、5 步。

### 卡点七：确认 3 秒秒拒——猜错两次之后上探针

**场景与问题。** 路线 B 前三枪（3155088289800001/2/3）全部停在同一个地方：`press return` 的确认。history.json 里已执行的步全 ok=true，press return 从未执行，终态都是 "Task stopped: command failed or denied"。用户这边看到的场景是：确认胶囊弹出来了，标签变 "Waiting for you"，然后任务就死了。第一次猜错：第二枪时用户在确认框上按了回车，以为回车等于批准——实际上 app 的确认语义是"只认点按钮"，任何别的输入都不算批准。第二次猜错：第三枪用户准备用鼠标点 Allow，任务却在确认后 1~2 秒就死了，我们一度怀疑是用户动作慢或输入触发拒绝。但时序不支持"用户慢"：1~2 秒不够一个人反应，更不够完成"看到胶囊→移动鼠标→点击"。也不支持简单归因于用户——需要看 app 到底回了什么。

**排查与解决。** 先翻 app 二进制的 strings，找到一组设置键和文案：`confirmations / confirmCountdown / autoConfirm`，描述是 "How long a confirmation waits. If you don't choose Now, Freefall does not do it."，选项里有 "Detect automatically"；另有接管相关的 `interruptOnUserInput / pointerTolerance`，文案 "A short pointer move stops a task."。线索够了，但还不够定罪——strings 只能证明有这些机制，不能证明本次走了哪条。于是停止猜测，上探针：不改 app 包，写一个 `fflog.py`（见 assets），在 serve 进程内 monkey-patch `Session.receive` 和 `Session.request`，把每笔 confirm 往返和命令结果记到 `/tmp/freefall_confirm.log`；用带探针的脚本（`assets/restart_serve.sh`）重启 serve，app 会自动重连，不需要再点菜单栏。第三枪（1487373755100003）探针第一次拍到完整确认往返：

```
[20:07:33] >confirm.request  {"summary": "press return (the focused element is unknown)",
                              "countdown_s": 60, "timeout": 60}
[20:07:36] =confirm result   {"result": false, "waited_s": 3.04}
```

brain 给了 60 秒窗口，app 在 3.04 秒就自动回了拒绝——人根本来不及反应。真凶是 app 确认等待默认 "Detect automatically"，自动替用户拒了，与用户快慢无关。解法：把等待改成固定值，用户在 Settings 里改完后 plist 落盘 `countdown = 10`。第四枪（…004）验证：

```
[20:16:35] >confirm.request  press return …
[20:16:42] =confirm result   {"result": true, "waited_s": 6.75}
[20:16:42] <computer.command.results
```

用户点的 "Now" 被批准（等了 6.75 秒），history 里 `press return | ok=True | via=hid-events`——官方通道第一次完成"确认→批准→真注入"闭环。

**方案分析。** 机制是两层策略切分：brain 负责"问多久上限"和 fail-closed（`dispatch.py:168-190` 的 asyncio Future 超时 60 秒，超时返回 None，`ask()` 返回 `approved is True`，None 即拒绝），app 负责"以什么策略等用户"（UserDefaults `countdown`，默认自动档约 3 秒替用户拒）。切分的代价是两层可能不一致——brain 以为给了 60 秒，app 3 秒就拒——排障必须同时看两侧，这正是探针同时挂 request 与 receive 的价值。被否的假设两个：回车等于批准（app 只认点按钮，且按回车本身是真人输入，会触发接管，见卡点八）；用户动作慢（3.04 秒的自动拒与人的反应速度无关）。方法论上最值得记的是转折本身：猜错两次就停止猜，进程内 monkey-patch 拿原始回包，不改被集成方的包。探针只在 serve 进程内生效，app 二进制一个字节没动，重启即恢复原状。

### 卡点八：任务被"掐停"——两个场景，同一个机制

**场景与问题。** 探针上完之后，两枪任务死于非命，死法一样但场景不同。第一枪（1487373755100001）：0 步执行即 stopped，任务刚发出去就死了，连一条命令都没跑。当时用户正在 Qoder 聊天框里打字回复我（内容是"没有"，回答上一轮的问题）。第二枪（…004）：就是卡点七第四枪，批准成功、press return 真注入完成，然后同一秒会话停了，模型没拿到"看结果页→宣布 done"的那一轮。用户当时的动作是点完 Now 之后移动了鼠标。observe 此时 label=Paused、帧黑屏——会话停止后采集停摆，属预期，不是又一个 bug。两个场景看起来毫无关系：一个在任务开头，一个在批准之后；一个在打字，一个在动鼠标。

**排查与解决。** 探针把两枪的死因都记下来了：第一枪 20:02:00 一条 `computer.input.nack`，第二枪 20:16:42 批准回包之后同秒一条 nack。机制是同一个：运行中任何真人键鼠输入都被 app 判为接管，发 nack 掐停会话（`session.py:838-841` 收到即 stop）。strings 里的 `pointerTolerance` 文案 "A short pointer move stops a task." 说的就是第二枪：点完 Now 后的鼠标移动被指针容差判为接管。解法不是改机制，是操作协议：发枪后双手离开键鼠，全程只看，连在 Qoder 聊天框打字都不行；胶囊出现时鼠标一次到位点 Now，按回车、点别处都不算批准；点完 Now 立刻双手离开，再等 10~30 秒让模型看完结果屏幕宣布 done；双 Esc 是无条件急停，任何时刻可用。

**方案分析。** 为什么任何真人输入都停：键鼠是独占物理设备，agent 与人同时注入会产生交错事件流，后果不可预测；app 的选择是让人随时收回控制权，而不是尝试仲裁共存。路线 A 的自研客户端做过更细的让路仲裁（UserInputMonitor 检测真人动静，注入前等空闲 1.5 秒），但官方 app 通道用的是更保守的 nack 停会话——短暂打扰也让路，代价是任务终止。这个取舍对"用户就在屏幕前"的场景是合理的：宁可停掉任务，不可交错注入。两个场景的教训因此合并成一条纪律：drive 任务运行期间，人不要碰键鼠，包括聊天打字；批准动作本身要一次到位，点完立刻离开。黑屏帧的判读也顺带修正：会话停止后 observe 拿到黑屏是采集停摆的预期表现，不是权限或链路问题，先看 label 和 task_status 再下结论。

### 卡点九：模型原地 open 循环——ok=true 却任务失败

**场景与问题。** 第二枪（1487373755100002）跑了 99.5 秒、16 条命令结果后 stopped，终态 "command failed or denied"。history 还原现场：`open "Google Chrome"` 重复六次，全部 ok=true，via=workspace。困惑点正在这里：每一步都执行成功了，任务却失败了；而且 Chrome 明明开着，模型为什么反复发同一条 open？最后一跳是模型升级成 `open "/Applications/Google Chrome.app"`（路径形式），被 app 判 ok=false，killswitch 触发。

**排查与解决。** 两个原因叠加。其一，动词语义错位：app 的 workspace 通道对 `open "应用名"` 只激活应用、不导航，Chrome 本来就开着，激活后画面纹丝不动。模型预期 open 会"打开页面"，看到屏幕没变化就重发，六次之后换路径形式再试，失败即终态。其二，flash 的循环倾向：路线 A 也见过 open/cmd+l 原地循环，弱文案下模型容易陷入"重复上一个动作"而不是换路。解法是文案侧：给真实 URL（让模型走地址栏输入或 URL 形式 open，而不是应用名 open）、给强位置锚点、页面要加载就让模型 wait。导航本身用 cmd+l 聚焦地址栏 + type URL + press return 完成，第三枪的执行链（open → cmd+l → type "baidu.com"）证明这条路是通的。

**方案分析。** 这个卡点最值得记的认知是：ok=true 只表示"命令执行了"，不表示"目标达成了"。闭环的事实来源是像素（下一帧画面变没变），不是返回码——模型看屏幕没变化就重发，恰恰说明它在正确地读像素，只是读到的世界没变。错的是动词语义与模型预期的错位，以及文案没给可导航的目标。被否的做法是"在客户端把 open 应用名改成导航"：那会篡改动词的协议语义，而且 app workspace 通道的行为是闭源 Swift 侧的，客户端补偿只能做能力兑现（路线 A 的 /usr/bin/open），不能做语义重定义。设计文档第 2 节"变化帧反馈"和第 3 节"动词语义"展开的就是这层道理。killswitch 的终止路径也顺带看清：命令失败不可恢复（recoverable 判定）才触发终态，可恢复错误会回喂模型换路，六次 open 循环耗尽的是模型的耐心而不是重试预算。

## 五、停在哪一步，以及带走了什么

截至 12-21 上午，逐环节验证状态是：Qoder→bridge→brain 发任务通；app 采集→observe 看帧通；brain 规划→app 执行通；确认→用户点 Now→批准→真注入通。唯一没拿到的是任务自然走到 done 的终态声明——差的就是卡点八第二场景之后那一次"点完 Now 立刻离开、等模型自己看完屏幕"的操作。收尾协议因此很简单：发枪前确认 observe 是 Listening（Paused 就点菜单栏恢复）；发枪后双手离开；胶囊出现一次到位点 Now；点完立刻再离开等 10~30 秒；用 task_status 验收 done。

把全程的技术点收拢成一张清单，方便读完核对认知：

1. Freefall 三件套分工：app 是眼睛和手兼审批 UI，serve 是大脑兼 WS 服务端，mcp 是 Qoder 的入口；权限由 session 声明与同意决定，不由进程身份决定。
2. WS 协议：10 秒内首条 session.create；drive 双闸（modes 交集 + owner 或 drive_allowed）；二进制帧头 `>BdI` + JPEG + meta；commands/results、confirm 往返、nack 急停。
3. TCC 归因于宿主 App；无屏幕录制时截屏降级为壁纸-only 画面，判据是"有无窗口"而非"有无像素"（卡点一）。
4. 采集互斥：双采集进程互挤产生 30 秒采集税指纹（obs 异常而非 net 异常）；pgrep 守卫用括号技巧防自匹配（卡点二）。
5. 注入两条路径：type 走 unicode 送字符不送键码，内嵌 \n 不产生 Return，拆段插真 press return 补偿；open/copy 是 app 专属动词，路线 A 用 /usr/bin/open 兑现（卡点三）。
6. flash 点击高方差而非系统偏移（曾误判，第十三枪推翻）；强位置锚点 + wait 可稳定；键盘任务一直可靠（卡点四）。
7. owner token 只经 env 传递；外部 serve 靠 app 收编流程接入；残留 control sock 会挡路（卡点五）。
8. app Settings > Models 覆盖 config.toml；GUI 不继承 shell env，serve 与 app 都要从带 key 的终端起（zsh -ic）（卡点六）。
9. 确认两层策略：brain 给 60 秒上限并 fail-closed，app 侧默认 "Detect automatically" 约 3 秒自动拒绝，改固定 countdown 才等人；批准只认点胶囊按钮（卡点七）。
10. 运行中任何真人键鼠输入触发 nack 掐停，包括聊天打字与点完 Now 之后的鼠标移动；会话停后 observe 黑屏属预期（卡点八）。
11. app workspace 通道的 open 应用名只激活不导航；ok=true 不等于目标达成，闭环事实来源是像素；导航靠 URL 形式 open 或地址栏输入（卡点九）。
12. clock.report 七段耗时里 net（模型 TTFB）占约九成，随每轮重发的上下文体积增长递增；慢在网关不在链路。
13. 排障方法论：猜两次错就停止猜，进程内 monkey-patch 上探针拿原始回包；不改被集成方的包。

长期记忆里两条旧结论已按用户确认回写修正：点击"系统性偏底"改为高方差（卡点四）；TCC 排障补壁纸判据与宿主归因（卡点一）。换机器重做的完整逐步操作见 `README.md`；本文提到的所有脚本固化在 `assets/`，运行期日志路径与源码行号索引在 README 与设计文档第 6 节查。