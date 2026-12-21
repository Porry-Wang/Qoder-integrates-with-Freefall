"""Qoder 侧发起的 freefall drive 完整闭环验证（自定义 WS 客户端）。

协议角色 = "假 app"：
  session.create 声明 modes=["drive"...] + drive_consent=true
  → 两道闸: gate1 drive∈modes(交集) ✓  gate2 consent = owner or cfg.drive_allowed=true ✓
眼睛: 本进程 mss 截屏 -> 二进制帧 (HEADER ">BdI": kind=1, client_ts, seq) + media.frame.meta
任务: input.text.append -> session.start(text, user=True), mode 已是 drive
手:   收 computer.commands{cmds:[{cmd_id,line,...}]} -> parse_line+Executor(QuartzBackend).execute
      -> 回 computer.command.results{results:[{cmd_id,ok,at}]}
必须从 Terminal 启动（TCC 归因），serve 已在跑（127.0.0.1:8765）。
"""

import asyncio
import json
import struct
import sys
import time

from websockets.asyncio.client import connect

from freefall.capture.backends import make_backend
from freefall.capture.capturer import Capturer
from freefall.capture.displays import pick_display
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.act.executor import Executor
from freefall.act.quartz import QuartzBackend
from freefall.commands import Command, parse_line
from freefall.safety.killswitch import KillSwitch

HEADER = struct.Struct(">BdI")
# 前台是这些应用时绝不注入（防把 URL 打进 Qoder / 把键敲进终端）
# open 动词不受此闸约束：它的作用就是把目标应用带到前台
GUARD_BUNDLES = {
    "com.qodercn.app",
    "com.apple.Terminal",
    "com.tencent.xinWeChat",
    "com.apple.finder",
}
MUTATING_VERBS = {"click", "double", "drag", "type", "press", "hold", "scroll", "move"}
URL = "ws://127.0.0.1:8765/v1/session"
TASK = (
    sys.argv[1]
    if len(sys.argv) > 1
    else "打开 Chrome，地址栏输入 example.com 回车"
)


async def main():
    clock = SessionClock()
    loop = asyncio.get_running_loop()
    offset = 0.0  # 与 brain 端 session clock 的对齐量，session.created 后校正

    display = pick_display(0)
    backend = make_backend("mss", [])
    frames_out: asyncio.Queue = asyncio.Queue()

    def on_frame(f):  # capturer 线程回调 -> 主循环
        loop.call_soon_threadsafe(frames_out.put_nowait, f)

    capturer = Capturer(
        backend, display, clock, FrameRing(64), fps=3.0, on_frame=on_frame
    )
    killswitch = KillSwitch()
    executor = Executor(QuartzBackend(), clock, killswitch, live=True)
    loop_ref = {"idle": lambda: float("inf")}

    def on_kill():  # Esc x2：monitor 已触发 killswitch；这里放手 + 通知 brain 停任务
        loop.call_soon_threadsafe(lambda: asyncio.create_task(_kill_now()))

    async def _kill_now():
        executor.release_all()
        await send({"type": "computer.input.nack", "data": {"scope": "escape"}})
        print("[tap] KILL SWITCH: Esc x2，已停手并通知 brain 停止任务", flush=True)

    def on_user(kind, keycode=None, at=None):  # 有真人动静：exec_one 里会等空闲
        pass

    from freefall.act.interrupt import UserInputMonitor

    monitor = UserInputMonitor(killswitch, on_user_input=on_user, on_kill=on_kill).start()
    loop_ref["idle"] = monitor.idle_for
    if monitor.error:
        print(f"[tap] 警告: {monitor.error}; 急停/暂停不可用", flush=True)
    else:
        print("[tap] 已开启: 双 Esc 急停；你动鼠标键盘时 agent 自动等待", flush=True)
    ws = await connect(URL, max_size=2**23)

    async def send(obj):
        await ws.send(json.dumps(obj, allow_nan=False))

    print(f"[ws] connected, display={display.display_id} "
          f"{display.width_pt:.0f}x{display.height_pt:.0f}pt @{display.scale:g}x", flush=True)
    await send({
        "type": "session.create",
        "data": {
            "modes": ["drive", "background", "dry-run"],
            "drive_consent": True,
            "mode": "drive",
            "platform": "macos",
            "displays": [{
                "id": display.display_id,
                "origin": [display.x, display.y],
                "width_pt": display.width_pt,
                "height_pt": display.height_pt,
                "scale": display.scale,
            }],
        },
    })

    seq = 0
    latest = None

    async def pump_frames():
        nonlocal seq, latest
        while True:
            f = await frames_out.get()
            seq += 1
            latest = f
            ts = f.t + offset  # 对齐到 brain 的会话时钟
            await ws.send(HEADER.pack(1, ts, seq) + f.jpeg)
            await send({"type": "media.frame.meta", "data": {
                "seq": seq, "display": display.display_id, "captured": ts,
            }})

    from AppKit import NSWorkspace

    def frontmost():
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return (app.bundleIdentifier() or "", app.localizedName() or "") if app else ("", "")

    async def exec_one(item):
        line = item.get("line", "")
        f = latest
        cmd_id = item.get("cmd_id")
        if f is None:
            return {"cmd_id": cmd_id, "ok": False, "error": "no frame yet"}
        cmd = parse_line(line, width=f.width, height=f.height)
        if cmd is None:
            return {"cmd_id": cmd_id, "ok": False, "error": "unparsable line"}
        if killswitch.stopped:
            return {"cmd_id": cmd_id, "ok": False, "error": "stopped"}
        # 让路：有人刚动过鼠标键盘，等空闲 1.5s 再注入（同 CLI live 的仲裁）
        while monitor.idle_for() < 1.5:
            if killswitch.stopped:
                return {"cmd_id": cmd_id, "ok": False, "error": "stopped"}
            print("  .. 检测到你在操作，等待空闲 1.5s", flush=True)
            await asyncio.sleep(0.4)
        # 前台守卫：注入类动词执行前确认目标应用在最先（open 本身就是切前台，不拦）
        if cmd.verb in MUTATING_VERBS:
            for _ in range(12):
                bid, name = frontmost()
                if bid not in GUARD_BUNDLES:
                    break
                print(f"  .. 前台是 {name}，不注入；等目标应用回前台", flush=True)
                await asyncio.sleep(0.5)
            else:
                bid, name = frontmost()
                print(f"  !! 放弃 {line}：前台仍是 {name}", flush=True)
                return {"cmd_id": cmd_id, "ok": False,
                        "error": f"target app not in front ({name}); nothing was sent"}
        # 模型把回车嵌进 type 字符串：unicode 注入里 \n 不会变成 Return 键，
        # 拆成"逐段 type + 真 press return"兑现其本意
        if cmd.verb == "type" and "\n" in cmd.args.get("text", ""):
            parts = cmd.args["text"].split("\n")
            ret_cmd = parse_line("press return", width=f.width, height=f.height)
            for j, part in enumerate(parts):
                if part:
                    sub = Command("type", {"text": part}, f'{cmd.raw} (split {j + 1})', cmd.index)
                    r = await executor.execute(sub, f)
                    if r.error:
                        return {"cmd_id": cmd_id, "ok": False, "error": r.error}
                if j < len(parts) - 1 and ret_cmd is not None:
                    r = await executor.execute(ret_cmd, f)
                    if r.error:
                        return {"cmd_id": cmd_id, "ok": False, "error": r.error}
            print(f"  >> {line!r} 拆段输入 + {len(parts) - 1} 次真回车", flush=True)
            return {"cmd_id": cmd_id, "ok": True, "at": clock.now() + offset}
        if cmd.verb == "open":  # app 客户端专属动词：我们用 /usr/bin/open 兑现
            what = cmd.args["text"]
            import glob
            import pathlib
            import subprocess

            if what.startswith(("http", "file:", "~", "/")):
                argv = ["open", what]
            else:
                argv = ["open", "-a", what]
                r0 = subprocess.run(argv, capture_output=True, text=True)
                if r0.returncode != 0:  # 模糊解析：/Applications 里名字包含所求词的应用
                    cands = [
                        p for d in ("/Applications", str(__import__("pathlib").Path.home() / "Applications"))
                        for p in glob.glob(d + "/*.app")
                        if what.lower().strip() in pathlib.Path(p).stem.lower()
                    ]
                    if cands:
                        argv = ["open", "-a", pathlib.Path(cands[0]).stem]
            r = subprocess.run(argv, capture_output=True, text=True, timeout=10)
            at = clock.now() + offset
            ok = r.returncode == 0
            print(f"  >> open {what} -> {'ok' if ok else r.stderr.strip()}", flush=True)
            return {"cmd_id": cmd_id, "ok": ok, "at": at, **({} if ok else {"error": r.stderr.strip() or "open failed"})}
        res = await executor.execute(cmd, f)
        at = clock.now() + offset
        if res.error:
            print(f"  !! {line} -> {res.error}", flush=True)
            return {"cmd_id": cmd_id, "ok": False, "error": res.error, "at": at}
        if res.injected or res.events:
            print(f"  >> {line}  ({len(res.events)} events)", flush=True)
        else:
            print(f"  -- {line}", flush=True)
        return {"cmd_id": cmd_id, "ok": True, "at": at}

    frames_task = asyncio.create_task(pump_frames())
    task_sent = False

    async def send_task_when_frames_flow():
        nonlocal task_sent
        for _ in range(80):  # 最多等 8s，等第一帧进 brain 的 ring
            if latest is not None:
                await asyncio.sleep(0.25)  # 让 meta 事件先落地
                await send({"type": "input.text.append",
                            "data": {"text": TASK}})
                print(f"[task] 已提交 (mode=drive): {TASK}", flush=True)
                print("!!! 手离开鼠标键盘；双 Esc 急停；关终端窗口即中止 !!!", flush=True)
                task_sent = True
                return
            await asyncio.sleep(0.1)
        err = capturer.last_error or "no exception seen"
        print(f"[task] 超时：一帧都没截到 | grabs={capturer.stats['grabs']} "
              f"errors={capturer.stats['errors']} | last_error: {err}", flush=True)
        sys.exit(1)  # 没眼睛就不该挂着占采集队列

    async for raw in ws:
        if isinstance(raw, (bytes, bytearray)):
            continue  # kind=3 agent 语音等，忽略
        evt = json.loads(raw)
        kind = evt.get("type")
        d = evt.get("data") or {}
        if kind == "session.created":
            if isinstance(evt.get("ts"), (int, float)):
                offset = evt["ts"] - clock.now()
            print(f"[session.created] brain={d.get('brain')} "
                  f"provider={d.get('provider')}", flush=True)
            capturer.start()
            asyncio.create_task(send_task_when_frames_flow())
        elif kind == "computer.commands":
            results = []
            for item in d.get("cmds", []):
                results.append(await exec_one(item))
            await send({"type": "computer.command.results",
                        "data": {"results": results}})
        elif kind == "confirm.request":
            print(f"[confirm] {d.get('summary')} -> 自动同意（本测试）", flush=True)
            await send({"type": "confirm.reply",
                        "data": {"confirm_id": d.get("confirm_id"),
                                 "approved": True}})
        elif kind == "computer.label.updated":
            print(f"[state] {d.get('label')}", flush=True)
        elif kind == "task.updated":
            st = d.get("state")
            print(f"[task.updated] {json.dumps(d, ensure_ascii=False)[:200]}", flush=True)
            if st in ("done", "stopped", "finished"):
                print(f"[exit] 任务终态: {st}，客户端退出释放采集队列", flush=True)
                break
        elif kind == "error":
            print(f"[error] {d}", flush=True)
        else:
            print(f"[{kind}] {json.dumps(d, ensure_ascii=False)[:200]}", flush=True)
    frames_task.cancel()
    capturer.stop()


try:
    asyncio.run(main())
except KeyboardInterrupt:
    print("中断退出", flush=True)
