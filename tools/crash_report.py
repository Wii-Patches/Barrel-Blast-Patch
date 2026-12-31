"""Anonymous crash and problem reports for the patcher window.

When the patcher hits an error nobody planned for, or shows an error dialog, a short report goes to the developer's
Sentry so the problem can be fixed: what went wrong and where in the program, this build's name, the operating system
and Python versions, and the last lines of the window's log. Disc image names are kept, folders and user names are
not, and neither are addresses or anything you typed. Nothing is sent while everything works.

It uses only the standard library, runs in the background, gives up after a few seconds and can never stop the patcher
from starting or working. To switch it off, set the environment variable DO_NOT_TRACK=1 (or NO_CRASH_REPORT=1), or
create an empty file called .wii-patches-no-crash-report in your home folder.
"""

import json
import os
import platform
import re
import sys
import threading
import time
import uuid

DSN = "https://8c7baa5d3df41c4682394e218a9da7af@o107347.ingest.us.sentry.io/4512606802935808"
SDK = {"name": "wii-patches.crash_report", "version": "1", "settings": {"infer_ip": "never"}}

# Error dialogs that are a slip of the user's, not a problem with the patcher.
QUIET_TITLES = ("Not a file", "Nothing selected")
# Trouble with the user's disc or computer that the dialog already explains: nothing to fix in the patcher.
QUIET_PARTS = (
    "[Errno 28]",  # the drive is full
    "[WRITE FILE FAILED]",
    "[WRONG FILE TYPE]",
    "already has a patch in it",
    "already in this disc",
    "is not a Wii disc image",
    "release this patcher knows",
    "[READ FILE FAILED]",
    "wd_open_disc()",
    "No valid source file",
    "is not the stock",
    "no display name and no $DISPLAY",
)
MAX_REPORTS = 6  # per run

_state = {"app": "Wii-Patches", "sent": 0, "seen": set(), "installed": False}
_threads = []


def opted_out():
    if any(os.environ.get(v) not in (None, "", "0") for v in ("DO_NOT_TRACK", "NO_CRASH_REPORT")):
        return True
    try:
        return os.path.exists(os.path.join(os.path.expanduser("~"), ".wii-patches-no-crash-report"))
    except Exception:
        return False


def scrub(text, limit=600):
    """Keep what helps (messages, disc ids, file names); drop where things live and who owns them."""
    text = str(text)
    # a home folder name (it can have spaces in it, and error messages double the backslashes) goes first
    text = re.sub(r"(?i)(?<!\w)(?:[a-z]:[\\/]+users[\\/]+|/users/|/home/)[^\\/\r\n]+", "", text)
    # any other absolute path (/tmp/x/disc.wbfs, C:\\Games\\disc.wbfs) shrinks to its file name
    text = re.sub(
        r"(?<![\w.~)])(?:[A-Za-z]:[\\/]+|[\\/]+)(?:[^\s'\"<>|:*?\\/]+[\\/]+)+([^\s'\"<>|:*?\\/]*)", r"\1", text
    )
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "x.x.x.x", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", text)
    return text[:limit]


def build_name():
    try:
        from build_info import BUILD  # written by the release workflow

        return str(BUILD)
    except Exception:
        return "dev"


def _context():
    frozen = bool(getattr(sys, "frozen", False))
    system = platform.system()
    if system == "Darwin":
        os_ctx = {"name": "macOS", "version": platform.mac_ver()[0] or platform.release()}
    elif system == "Windows":
        os_ctx = {"name": "Windows", "version": platform.version()}
    else:
        os_ctx = {"name": system or "unknown", "version": platform.release()}
    return {
        "os": os_ctx,
        "runtime": {"name": "CPython", "version": platform.python_version()},
        "device": {"arch": platform.machine()},
    }, frozen


def _log_lines(count=25):
    """The last lines of the window's log box, if it has one."""
    try:
        import tkinter

        root = getattr(tkinter, "_default_root", None)
        if root is None:
            return []
        todo = [root]
        while todo:
            w = todo.pop()
            if isinstance(w, tkinter.Text):
                lines = w.get("1.0", "end").strip().splitlines()[-count:]
                return [scrub(line, 200) for line in lines]
            todo.extend(w.winfo_children())
    except Exception:
        pass
    return []


def _base_event(level):
    ctx, frozen = _context()
    build = build_name()
    return {
        "event_id": uuid.uuid4().hex,
        "timestamp": time.time(),
        "platform": "python",
        "level": level,
        "release": "%s@%s" % (_state["app"], build),
        "environment": "production" if frozen else "source",
        "tags": {"patcher": _state["app"], "build": build, "frozen": str(frozen).lower()},
        "contexts": ctx,
        "sdk": SDK,
    }


def exception_event(exc_type, exc, tb, handled=False, mechanism="excepthook"):
    import traceback

    event = _base_event("error" if handled else "fatal")
    frames = []
    for filename, line, func, _text in traceback.extract_tb(tb)[-40:]:  # oldest call first, as Sentry wants it
        name = os.path.basename(filename)
        frames.append(
            {
                "filename": name,
                "function": func,
                "lineno": line,
                "in_app": not ("site-packages" in filename or name.startswith(("tkinter", "threading", "runpy"))),
            }
        )
    event["exception"] = {
        "values": [
            {
                "type": exc_type.__name__,
                "module": exc_type.__module__,
                "value": scrub(exc),
                "mechanism": {"type": mechanism, "handled": handled},
                "stacktrace": {"frames": frames},
            }
        ]
    }
    lines = _log_lines()
    if lines:
        event["extra"] = {"log": lines}
    return event


def problem_event(title, text):
    event = _base_event("error")
    title = scrub(title or "Problem", 80)
    text = scrub(text or "", 1500)
    rows = [line for line in text.splitlines() if line.strip()] or [""]
    first = (
        " ".join(rows[:2]) if rows[0].rstrip().endswith(":") and len(rows) > 1 else rows[0]
    )  # "extract failed:" + what failed
    event["logentry"] = {"formatted": ("%s: %s" % (title, first))[:300]}
    event["fingerprint"] = ["problem", title, re.sub(r"\d+", "N", first)[:120]]
    event["tags"]["dialog"] = title
    event["extra"] = {"message": text}
    lines = _log_lines()
    if lines:
        event["extra"]["log"] = lines
    return event


def envelope(event):
    body = json.dumps(event).encode("utf-8")
    head = {"event_id": event["event_id"], "sent_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return (
        (json.dumps(head) + "\n" + json.dumps({"type": "event", "length": len(body)}) + "\n").encode("utf-8")
        + body
        + b"\n"
    )


def _ssl_context():
    import ssl

    ctx = ssl.create_default_context()
    try:
        if ctx.cert_store_stats().get("x509_ca"):
            return ctx
    except Exception:
        pass
    # a frozen macOS or Linux build can come without CA certificates of its own: use the system's
    for cafile in (
        "/etc/ssl/cert.pem",
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/pki/tls/certs/ca-bundle.crt",
        "/etc/ssl/ca-bundle.pem",
    ):
        if os.path.exists(cafile):
            return ssl.create_default_context(cafile=cafile)
    return ctx


def send(event):
    import urllib.request

    key, rest = DSN[len("https://") :].split("@", 1)
    host, project = rest.split("/", 1)
    auth = "Sentry sentry_version=7, sentry_client=wii-patches-crash-report/1, sentry_key=" + key
    req = urllib.request.Request(
        "https://%s/api/%s/envelope/" % (host, project),
        data=envelope(event),
        headers={
            "Content-Type": "application/x-sentry-envelope",
            "X-Sentry-Auth": auth,
            "User-Agent": "wii-patches-crash-report/1",
        },
    )
    urllib.request.urlopen(req, timeout=5, context=_ssl_context()).read()


def _dispatch(event, wait=False):
    """Send in the background so the window never waits; `wait` is for a crash, which is about to end the program."""
    try:
        if opted_out() or _state["sent"] >= MAX_REPORTS:
            return
        key = json.dumps(event.get("fingerprint") or event.get("exception", {}).get("values", [{}])[0].get("value"))
        if key in _state["seen"]:
            return
        _state["seen"].add(key)
        _state["sent"] += 1

        def work():
            try:
                send(event)
            except BaseException:
                pass  # offline, old TLS, anything: a report that can't be sent changes nothing else

        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join(6)
        else:
            _threads.append(t)
    except BaseException:
        pass


def report_exception(exc_type, exc, tb, handled=False, wait=False, mechanism="excepthook"):
    try:
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit, BrokenPipeError)):
            return
        _dispatch(exception_event(exc_type, exc, tb, handled, mechanism), wait)
    except BaseException:
        pass


def report_problem(title, text):
    try:
        if title in QUIET_TITLES or any(p in str(text) for p in QUIET_PARTS):
            return
        _dispatch(problem_event(title, text))
    except BaseException:
        pass


def install(app):
    """Name this patcher and hook the places errors surface: the program, its threads, Tk callbacks and error dialogs."""
    try:
        if _state["installed"]:
            return
        _state["app"] = str(app)
        if opted_out():
            return
        _state["installed"] = True

        previous = sys.excepthook

        def excepthook(exc_type, exc, tb):
            try:
                previous(exc_type, exc, tb)
            finally:
                report_exception(exc_type, exc, tb, wait=True)

        sys.excepthook = excepthook

        if hasattr(threading, "excepthook"):
            previous_thread = threading.excepthook

            def thread_hook(args):
                try:
                    previous_thread(args)
                finally:
                    report_exception(args.exc_type, args.exc_value, args.exc_traceback, mechanism="threading")

            threading.excepthook = thread_hook

        import tkinter
        from tkinter import messagebox

        original_callback = tkinter.Tk.report_callback_exception

        def report_callback_exception(self, exc, val, tb):
            try:
                original_callback(self, exc, val, tb)
            finally:
                report_exception(exc, val, tb, mechanism="tkinter")

        tkinter.Tk.report_callback_exception = report_callback_exception

        original_showerror = messagebox.showerror

        def showerror(title=None, message=None, **options):
            report_problem(title, message)
            return original_showerror(title, message, **options)

        messagebox.showerror = showerror
    except BaseException:
        pass  # reporting is optional: the patcher starts either way


def _selftest():
    assert any(p in "Patch failed: [Errno 28] No space left on device" for p in QUIET_PARTS)
    ev = problem_event(
        "Patch failed", "extract failed:\n/Users/bob/Games/Disc One.wbfs not found at 192.168.1.4 (bob@example.com)"
    )
    text = json.dumps(ev)
    for leak in ("/Users", "bob", "192.168", "Games/"):
        assert leak not in text, leak
    assert "Disc One.wbfs" in text and ev["tags"]["dialog"] == "Patch failed"
    for raw in (
        "C:\\Users\\Bob Smith\\Desktop\\x.iso",
        "C:\\\\Users\\\\Bob Smith\\\\Desktop\\\\x.iso",
        "/Users/Jane Doe/Games/x.iso",
        "/home/pat/.cache/t/x.iso",
        "'D:\\Games\\x.iso'",
    ):
        cleaned = scrub("failed: " + raw)
        assert cleaned.endswith("x.iso") or cleaned.endswith("x.iso'"), (raw, cleaned)
        assert not any(w in cleaned for w in ("Bob", "Jane", "pat", "Users", "Desktop", "Games", "home")), (
            raw,
            cleaned,
        )
    assert scrub("USA/Europe/Japan and a/b") == "USA/Europe/Japan and a/b"
    assert ev["fingerprint"][0] == "problem"
    try:
        raise RuntimeError(r"could not read C:\Users\bob\Desktop\x.iso")
    except RuntimeError:
        ev2 = exception_event(*sys.exc_info())
    text = json.dumps(ev2)
    assert "bob" not in text and "x.iso" in text and ev2["level"] == "fatal"
    assert ev2["exception"]["values"][0]["stacktrace"]["frames"][-1]["function"] == "_selftest"
    head, item, body = envelope(ev2).split(b"\n", 2)
    assert (
        json.loads(item.decode())["length"] == len(body) - 1
        and json.loads(body.decode())["event_id"] == ev2["event_id"]
    )
    old = os.environ.get("DO_NOT_TRACK")
    os.environ["DO_NOT_TRACK"] = "1"
    assert opted_out()
    if old is None:
        del os.environ["DO_NOT_TRACK"]
    else:
        os.environ["DO_NOT_TRACK"] = old
    print("crash_report selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
