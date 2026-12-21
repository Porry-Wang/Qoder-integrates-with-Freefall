"""Instrument the freefall serve: log every confirm round-trip and
command result the app client sends, to /tmp/freefall_confirm.log.
Non-invasive: monkey-patches Session.receive/request in this process only."""
import json
import time

LOG_PATH = "/tmp/freefall_confirm.log"


def _log(tag, obj):
    try:
        s = json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        s = repr(obj)
    with open(LOG_PATH, "a") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] {tag} {s[:1500]}\n")


def install():
    from freefall.server import session as S

    orig_receive = S.Session.receive

    async def receive(self, msg):
        d = msg
        if isinstance(d, (str, bytes)):
            try:
                d = json.loads(d)
            except Exception:
                d = {}
        if isinstance(d, dict):
            k = d.get("type", "")
            if k in ("confirm.reply", "computer.command.results",
                     "computer.input.nack", "session.state"):
                keep = {kk: d.get(kk) for kk in
                        ("type", "approved", "confirm_id", "scope",
                         "mode", "drive_consent", "label", "state")
                        if d.get(kk) is not None}
                if "results" in d:
                    keep["results"] = [
                        {kk: r.get(kk) for kk in ("cmd_id", "ok", "error", "at")
                         if isinstance(r, dict) and r.get(kk) is not None}
                        for r in d["results"] if isinstance(r, dict)]
                sid = getattr(self, "session_id", None) or getattr(self, "id", "?")
                _log(f"<recv s={sid}", keep)
        return await orig_receive(self, msg)

    S.Session.receive = receive

    orig_request = S.Session.request

    async def request(self, key, kind, timeout, **data):
        if kind != "confirm.request":
            return await orig_request(self, key, kind, timeout, **data)
        sid = getattr(self, "session_id", None) or getattr(self, "id", "?")
        _log(f">confirm.request s={sid}",
             {"confirm_id": key, "cmd_id": data.get("cmd_id"),
              "summary": data.get("summary"),
              "countdown_s": data.get("countdown_s"), "timeout": timeout})
        t0 = time.monotonic()
        result = await orig_request(self, key, kind, timeout, **data)
        _log("=confirm result",
             {"confirm_id": key, "result": result,
              "waited_s": round(time.monotonic() - t0, 2)})
        return result

    S.Session.request = request
    _log("instrument installed", {"pid": __import__("os").getpid()})
