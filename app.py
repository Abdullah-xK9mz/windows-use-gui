#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# windows-use-gui-marker v1
"""منفّذ أوامر عن بُعد للجهاز.

مفيش صوت ومفيش مايك ومفيش كلمة تنبيه. البرنامج بيسأل جيتهاب كل شوية لو فيه أمر
مستني، بينفّذه على الجهاز، وبيرجّع النتيجة في نفس المكان اللي جه منه الأمر.

الأوامر بتتكتب في ريبو خاص (pc-bridge) على شكل issues بعنوان CMD، والنتيجة
بتتكتب في نفس الـissue وبعدها بيتقفل.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765

BASE_DIR = Path(__file__).resolve().parent
APP_FILE = BASE_DIR / "app.py"
INDEX_FILE = BASE_DIR / "index.html"
TOKEN_FILE = BASE_DIR / ".bridge_token"
CONF_FILE = BASE_DIR / ".bridge.json"
TRUST_FILE = BASE_DIR / ".update_trust"
LOG_FILE = BASE_DIR / "wug.log"
SHOTS_DIR = BASE_DIR / "screenshots"

# بصمات التحديث: الملفين دول بس اللي بيتنزّلوا من الريبو العام.
APP_MARKER = "# windows-use-gui-marker v1"
INDEX_MARKER = "<!-- windows-use-gui-marker v1 -->"
RAW_BASE = "https://raw.githubusercontent.com/Abdullah-xK9mz/windows-use-gui/main/"
UPDATE_FILES = ("app.py", "index.html")
PIN_PATTERN = re.compile(r"^PIN_INDEX_SHA256\s*=\s*\"([0-9a-f]{64})\"", re.M)
PIN_INDEX_SHA256 = "129f437e547b89f847f7c49ad8af9fbec3c50c0289ff0831a71de8cc209cdb3e"

# قناة الأوامر: ريبو خاص، والبرنامج بيقرا ويكتب فيه بالرمز المحفوظ محليًا.
OWNER = "Abdullah-xK9mz"
REPO = "pc-bridge"
API = "https://api.github.com"
CMD_PREFIX = "CMD"
STOP_WORD = "STOP"
DEFAULT_INTERVAL = 15
MIN_INTERVAL = 5
MAX_INTERVAL = 300
MAX_STEP_TIMEOUT = 600
MAX_OUTPUT = 3000
MAX_HISTORY = 30
AUTO_UPDATE_INTERVAL = 900

_lock = threading.Lock()
_state = {
    "status": "idle",          # idle | running
    "current": None,           # {id, title, step, steps, started}
    "last_check": 0.0,
    "last_ok": 0.0,
    "last_error": "",
    "update": None,            # {pending: {hashes}, short}
    "started": time.time(),
    "awake": False,
}
_cancel = threading.Event()
_poll_now = threading.Event()
_restart = threading.Event()


# ------------------------------------------------------------------ لوج
def log(message: str) -> None:
    line = "%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            try:
                os.replace(str(LOG_FILE), str(LOG_FILE) + ".1")
            except OSError:
                pass
        with open(str(LOG_FILE), "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


# ------------------------------------------------------------------ الإعدادات
def _conf_read() -> dict:
    data = {}
    try:
        data = json.loads(CONF_FILE.read_text(encoding="utf-8") or "{}")
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    conf = {
        "interval": DEFAULT_INTERVAL,
        "keep_awake": True,
        "history": [],
        "done": [],
    }
    conf.update({k: v for k, v in data.items() if k in conf})
    try:
        conf["interval"] = max(MIN_INTERVAL, min(MAX_INTERVAL, int(conf["interval"])))
    except Exception:
        conf["interval"] = DEFAULT_INTERVAL
    if not isinstance(conf["history"], list):
        conf["history"] = []
    if not isinstance(conf["done"], list):
        conf["done"] = []
    return conf


def _conf_write(conf: dict) -> None:
    try:
        CONF_FILE.write_text(json.dumps(conf, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log("config write failed: %s" % exc)


def _token() -> str:
    try:
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _save_token(token: str) -> None:
    token = (token or "").strip()
    if not token:
        try:
            TOKEN_FILE.unlink()
        except OSError:
            pass
        return
    TOKEN_FILE.write_text(token + "\n", encoding="utf-8")
    if os.name == "nt":
        try:
            subprocess.run(["icacls", str(TOKEN_FILE), "/inheritance:r", "/grant:r",
                            "%s:F" % os.environ.get("USERNAME", "")],
                           capture_output=True, timeout=20)
        except Exception:
            pass


# ------------------------------------------------------------------ جيتهاب
class GitHubError(Exception):
    pass


def _api(method: str, path: str, payload=None, timeout: int = 25):
    token = _token()
    if not token:
        raise GitHubError("مفيش رمز اتصال محفوظ")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(API + path, data=data, method=method)
    request.add_header("Authorization", "Bearer " + token)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("User-Agent", "windows-use-gui-bridge")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("message", "")
        except Exception:
            pass
        if exc.code == 401:
            raise GitHubError("الرمز مرفوض (401). اطلب رمز جديد.") from exc
        if exc.code == 404:
            raise GitHubError("الريبو أو الأمر مش موجود (404).") from exc
        raise GitHubError("جيتهاب رد بخطأ %s %s" % (exc.code, detail)) from exc
    except Exception as exc:
        raise GitHubError("مفيش اتصال بجيتهاب") from exc
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def _open_issues(limit: int = 30) -> list:
    path = "/repos/%s/%s/issues?state=open&per_page=%d&sort=created&direction=asc" % (
        OWNER, REPO, limit)
    data = _api("GET", path)
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and "pull_request" not in item]


# ------------------------------------------------------------------ تنفيذ الأوامر
def _write_script(text: str) -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False,
                                         encoding="utf-8-sig", newline="\r\n")
    handle.write(text)
    handle.close()
    return handle.name


def _decode(raw: bytes) -> str:
    if not raw:
        return ""
    for encoding in ("utf-8", "cp1256", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _kill(process) -> None:
    """بيوقف الأمر وكل اللي طالع منه، عشان مايفضلش حاجة شغالة في الخلفية."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           capture_output=True, timeout=15)
        else:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except Exception:
                process.kill()
    except Exception:
        pass


def _run_ps(script: str, timeout: int = 60):
    """بينفّذ سكربت PowerShell ويرجّع (الكود، المخرجات، الأخطاء، بالثواني)."""
    started = time.time()
    if os.name != "nt":
        # على غير ويندوز (اختبارات المطوّر بس) بننفّذ نفس النص في sh.
        process = subprocess.Popen(["/bin/sh", "-c", script], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
    else:
        prefix = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8\n"
                  "$OutputEncoding=[System.Text.Encoding]::UTF8\n"
                  "$ErrorActionPreference='Continue'\n")
        path = _write_script(prefix + script)
        try:
            process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-File", path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
    try:
        out, err = process.communicate(timeout=max(5, min(timeout, MAX_STEP_TIMEOUT)))
        code = process.returncode
    except subprocess.TimeoutExpired:
        _kill(process)
        try:
            out, err = process.communicate(timeout=10)
        except Exception:
            out, err = b"", b""
        return -1, _decode(out), "خلص الوقت (%s ثانية) والأمر اتوقف" % timeout, time.time() - started
    finally:
        if os.name == "nt":
            try:
                os.unlink(path)
            except Exception:
                pass
    return code, _decode(out), _decode(err), time.time() - started


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _run_cmd(script: str, timeout: int = 60):
    started = time.time()
    if os.name != "nt":
        return _run_ps(script, timeout)
    handle = tempfile.NamedTemporaryFile("w", suffix=".bat", delete=False,
                                         encoding="utf-8", newline="\r\n")
    handle.write("@echo off\r\nchcp 65001 >nul\r\n" + script)
    handle.close()
    try:
        process = subprocess.Popen(["cmd.exe", "/c", handle.name],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, err = process.communicate(timeout=max(5, min(timeout, MAX_STEP_TIMEOUT)))
            code = process.returncode
        except subprocess.TimeoutExpired:
            _kill(process)
            out, err = b"", b""
            return -1, "", "خلص الوقت (%s ثانية) والأمر اتوقف" % timeout, time.time() - started
    finally:
        try:
            os.unlink(handle.name)
        except Exception:
            pass
    return code, _decode(out), _decode(err), time.time() - started


def _text_file(text: str) -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8", newline="")
    handle.write(text)
    handle.close()
    return handle.name


def _run_step(step: dict) -> dict:
    kind = str(step.get("type") or step.get("do") or "powershell").strip().lower()
    try:
        timeout = int(step.get("timeout") or 60)
    except Exception:
        timeout = 60
    result = {"type": kind, "ok": False, "out": "", "err": "", "code": None, "ms": 0}
    started = time.time()

    if kind == "note":
        result.update(ok=True, out=str(step.get("text") or ""))
    elif kind == "wait":
        try:
            seconds = float(step.get("seconds") or step.get("s") or 1)
        except Exception:
            seconds = 1.0
        seconds = max(0.0, min(seconds, 120.0))
        time.sleep(seconds)
        result.update(ok=True, out="استنى %.0f ثانية" % seconds)
    elif kind == "powershell" or kind == "shell" or kind == "ps":
        code, out, err, took = _run_ps(str(step.get("script") or ""), timeout)
        result.update(ok=(code == 0 and not err.strip()), out=out, err=err, code=code)
    elif kind == "cmd":
        code, out, err, took = _run_cmd(str(step.get("script") or ""), timeout)
        result.update(ok=(code == 0), out=out, err=err, code=code)
    elif kind == "open":
        target = str(step.get("target") or step.get("url") or step.get("path") or "")
        script = "Start-Process -FilePath %s" % _ps_quote(target)
        code, out, err, took = _run_ps(script, timeout)
        result.update(ok=(code == 0 and not err.strip()), out=out or ("اتفتح: " + target),
                      err=err, code=code)
    elif kind == "window":
        title = str(step.get("title") or step.get("name") or "")
        script = ("$w = New-Object -ComObject WScript.Shell\n"
                  "if (-not $w.AppActivate(%s)) { Write-Error 'النافذة مش موجودة'; exit 1 }\n"
                  % _ps_quote(title))
        code, out, err, took = _run_ps(script, timeout)
        result.update(ok=(code == 0 and not err.strip()), out=out or ("قدّمت: " + title),
                      err=err, code=code)
    elif kind == "keys":
        keys = str(step.get("keys") or "")
        script = ("Add-Type -AssemblyName System.Windows.Forms\n"
                  "[System.Windows.Forms.SendKeys]::SendWait(%s)\n" % _ps_quote(keys))
        code, out, err, took = _run_ps(script, timeout)
        result.update(ok=(code == 0 and not err.strip()), out=out or ("دست: " + keys),
                      err=err, code=code)
    elif kind == "type":
        text = str(step.get("text") or "")
        path = _text_file(text)
        script = (
            "Add-Type -AssemblyName System.Windows.Forms\n"
            "$t = [IO.File]::ReadAllText(%s, [Text.Encoding]::UTF8)\n"
            "Set-Clipboard -Value $t\n"
            "Start-Sleep -Milliseconds 200\n"
            "[System.Windows.Forms.SendKeys]::SendWait('^v')\n" % _ps_quote(path))
        code, out, err, took = _run_ps(script, timeout)
        try:
            os.unlink(path)
        except OSError:
            pass
        result.update(ok=(code == 0 and not err.strip()), out=out or ("اتكتب: %d حرف" % len(text)),
                      err=err, code=code)
    elif kind == "screenshot":
        SHOTS_DIR.mkdir(exist_ok=True)
        target = SHOTS_DIR / ("shot-%s.png" % time.strftime("%Y%m%d-%H%M%S"))
        script = (
            "Add-Type -AssemblyName System.Windows.Forms\n"
            "Add-Type -AssemblyName System.Drawing\n"
            "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds\n"
            "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height\n"
            "$g = [System.Drawing.Graphics]::FromImage($bmp)\n"
            "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)\n"
            "$bmp.Save(%s, [System.Drawing.Imaging.ImageFormat]::Png)\n"
            "$g.Dispose(); $bmp.Dispose()\n" % _ps_quote(str(target)))
        code, out, err, took = _run_ps(script, timeout)
        result.update(ok=(code == 0 and not err.strip()),
                      out=out or ("الصورة اتحفظت: %s" % target), err=err, code=code)
    elif kind == "run":
        # أمر عادي: بنجرب PowerShell الأول، ولو فشل بنجرب cmd.
        code, out, err, took = _run_ps(str(step.get("script") or ""), timeout)
        result.update(ok=(code == 0 and not err.strip()), out=out, err=err, code=code)
    else:
        result.update(err="نوع خطوة مش معروف: %s" % kind)
        took = time.time() - started
    result["ms"] = int((time.time() - started) * 1000)
    result["out"] = (result.get("out") or "")[:MAX_OUTPUT]
    result["err"] = (result.get("err") or "")[:MAX_OUTPUT]
    return result


def _parse_spec(body: str):
    text = body or ""
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = match.group(1) if match else text.strip()
    try:
        spec = json.loads(raw)
    except Exception:
        return None, "الأمر مش JSON سليم"
    if not isinstance(spec, dict):
        return None, "الأمر لازم يكون كائن JSON"
    steps = spec.get("steps")
    if not isinstance(steps, list) or not steps:
        return None, "مفيش خطوات في الأمر"
    clean = [step for step in steps if isinstance(step, dict)]
    if not clean:
        return None, "الخطوات فاضية"
    return {"title": str(spec.get("title") or ""), "steps": clean}, ""


def _remote_stop() -> bool:
    try:
        for issue in _open_issues(10):
            if str(issue.get("title") or "").strip().upper().startswith(STOP_WORD):
                _close_issue(issue, "اتقفل: إيقاف")
                return True
    except Exception:
        pass
    return False


def _close_issue(issue: dict, note: str) -> None:
    try:
        body = (issue.get("body") or "") + "\n\n---\n_" + note + "_"
        _api("PATCH", "/repos/%s/%s/issues/%s" % (OWNER, REPO, issue.get("number")),
             {"body": body[:65000], "state": "closed"})
    except Exception as exc:
        log("close failed: %s" % exc)


def _summary_ar(results: list, ok: bool, seconds: float) -> str:
    head = "%s — %.1f ثانية · %d خطوة" % ("✅ خلص" if ok else "❌ فيه خطوة فشلت",
                                           seconds, len(results))
    lines = ["### " + head, ""]
    for index, item in enumerate(results, 1):
        mark = "✅" if item["ok"] else "❌"
        lines.append("%d. `%s` %s (%.1f ثانية)" % (index, item["type"], mark, item["ms"] / 1000.0))
    for index, item in enumerate(results, 1):
        if not item.get("out") and not item.get("err"):
            continue
        lines.append("")
        lines.append("**%d) %s**" % (index, item["type"]))
        lines.append("```")
        if item.get("out"):
            lines.append(item["out"].rstrip())
        if item.get("err"):
            lines.append("[err] " + item["err"].rstrip())
        lines.append("```")
    return "\n".join(lines)


def _run_issue(issue: dict) -> None:
    number = issue.get("number")
    body = issue.get("body") or ""
    spec, problem = _parse_spec(body)
    title = (spec or {}).get("title") or str(issue.get("title") or "")
    if problem:
        _close_issue(issue, "❌ " + problem)
        _push_history({"id": number, "title": str(issue.get("title") or ""), "ok": False,
                       "at": time.time(), "note": problem, "steps": []})
        return
    steps = spec["steps"]
    with _lock:
        _state["status"] = "running"
        _state["current"] = {"id": number, "title": title, "step": 0, "steps": len(steps),
                             "started": time.time()}
    _cancel.clear()
    log("run #%s: %s (%d steps)" % (number, title, len(steps)))
    started = time.time()
    results = []
    ok = True
    for index, step in enumerate(steps, 1):
        if _cancel.is_set():
            ok = False
            results.append({"type": "stop", "ok": False, "out": "", "err": "اتوقف من البرنامج",
                            "ms": 0})
            break
        if index > 1 and _remote_stop():
            ok = False
            results.append({"type": "stop", "ok": False, "out": "", "err": "إيقاف من جيتهاب",
                            "ms": 0})
            break
        with _lock:
            if _state.get("current"):
                _state["current"]["step"] = index
        result = _run_step(step)
        results.append(result)
        if not result["ok"] and not step.get("continue"):
            ok = False
            break
    seconds = time.time() - started
    note = _summary_ar(results, ok, seconds)
    try:
        _api("PATCH", "/repos/%s/%s/issues/%s" % (OWNER, REPO, number),
             {"body": (body + "\n\n---\n\n" + note)[:65000], "state": "closed"})
    except Exception as exc:
        log("report failed: %s" % exc)
    conf = _conf_read()
    done = conf.get("done") or []
    if number not in done:
        done.append(number)
    conf["done"] = done[-200:]
    conf["history"] = ([{"id": number, "title": title, "ok": ok, "at": time.time(),
                         "seconds": round(seconds, 1), "steps": results}]
                       + (conf.get("history") or []))[:MAX_HISTORY]
    _conf_write(conf)
    with _lock:
        _state["status"] = "idle"
        _state["current"] = None
        _state["last_ok"] = time.time()
    log("run #%s finished: %s" % (number, "ok" if ok else "failed"))


def _push_history(item: dict) -> None:
    conf = _conf_read()
    conf["history"] = ([item] + (conf.get("history") or []))[:MAX_HISTORY]
    _conf_write(conf)


def _poll_once() -> int:
    if not _token():
        with _lock:
            _state["last_error"] = "مفيش رمز اتصال"
        return 0
    ran = 0
    conf = _conf_read()
    done = set(conf.get("done") or [])
    try:
        issues = _open_issues(30)
    except GitHubError as exc:
        with _lock:
            _state["last_error"] = str(exc)
        log("poll: %s" % exc)
        return 0
    with _lock:
        _state["last_check"] = time.time()
        _state["last_error"] = ""
    for issue in issues:
        title = str(issue.get("title") or "").strip()
        upper = title.upper()
        author = str((issue.get("user") or {}).get("login") or "").lower()
        if upper.startswith(STOP_WORD):
            _close_issue(issue, "إيقاف")
            _cancel.set()
            continue
        if not upper.startswith(CMD_PREFIX):
            continue
        if author and author != OWNER.lower():
            log("skip #%s: author %s" % (issue.get("number"), author))
            continue
        if issue.get("number") in done:
            _close_issue(issue, "اتنفّذ قبل كده")
            continue
        _run_issue(issue)
        ran += 1
        if ran >= 5:
            break
    return ran


def _poll_loop() -> None:
    while not _restart.is_set():
        try:
            _poll_once()
        except Exception as exc:                     # noqa: BLE001
            with _lock:
                _state["last_error"] = "خطأ غير متوقع: %s" % exc
            log("poll crashed: %s\n%s" % (exc, traceback.format_exc()))
        interval = _conf_read()["interval"]
        _poll_now.wait(interval)
        _poll_now.clear()


# ------------------------------------------------------------------ التحديث
def _sha256(data: bytes) -> str:
    return hashlib.sha256(data or b"").hexdigest()


def _fetch_remote(name: str) -> bytes:
    request = urllib.request.Request(RAW_BASE + name, headers={"User-Agent": "windows-use-gui"})
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.read()


def _trust_read() -> dict:
    try:
        data = json.loads(TRUST_FILE.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _update_check() -> str:
    """بيشوف لو فيه نسخة جديدة. بيرجع same / pending / error:<السبب>."""
    remote = {}
    try:
        for name in UPDATE_FILES:
            remote[name] = _fetch_remote(name)
    except urllib.error.HTTPError as exc:
        return "error: السيرفر رد %s" % exc.code
    except Exception:
        return "error: مفيش اتصال بالإنترنت"
    try:
        source = remote["app.py"].decode("utf-8-sig")
        compile(source, "app.py", "exec")
    except Exception:
        return "error: الملف اللي نزل مش سليم"
    if APP_MARKER not in source or "def main(" not in source:
        return "error: الملف اللي نزل مش ملف البرنامج"
    pin = PIN_PATTERN.search(source)
    if not pin or pin.group(1) != _sha256(remote.get("index.html") or b""):
        return "error: الملفين مش من نفس النسخة"
    if INDEX_MARKER not in (remote.get("index.html") or b"").decode("utf-8-sig", "replace"):
        return "error: ملف الصفحة مش سليم"
    hashes = {name: _sha256(data) for name, data in remote.items()}
    trust = _trust_read()
    if not trust:
        trust = {}
        for name in UPDATE_FILES:
            try:
                trust[name] = _sha256((BASE_DIR / name).read_bytes())
            except OSError:
                pass
        try:
            TRUST_FILE.write_text(json.dumps(trust), encoding="utf-8")
        except OSError:
            pass
    if all(trust.get(name) == hashes.get(name) for name in UPDATE_FILES):
        with _lock:
            _state["update"] = None
        return "same"
    with _lock:
        _state["update"] = {"pending": hashes, "short": hashes["app.py"][:8]}
    return "pending"


def _update_apply() -> str:
    with _lock:
        pending = (_state.get("update") or {}).get("pending") or {}
    if not pending:
        return "مفيش نسخة جديدة جاهزة"
    remote = {}
    try:
        for name in UPDATE_FILES:
            remote[name] = _fetch_remote(name)
    except Exception:
        return "مش قادر أنزّل النسخة"
    hashes = {name: _sha256(data) for name, data in remote.items()}
    if hashes != pending:
        return "النسخة اتغيّرت على السيرفر، دوس تحديث تاني"
    try:
        for name, data in remote.items():
            target = BASE_DIR / name
            if target.exists():
                (BASE_DIR / (name + ".bak")).write_bytes(target.read_bytes())
            temp = BASE_DIR / (name + ".new")
            temp.write_bytes(data)
            os.replace(str(temp), str(target))
        TRUST_FILE.write_text(json.dumps(hashes), encoding="utf-8")
    except OSError as exc:
        log("update write failed: %s" % exc)
        return "مش قادر أكتب الملفات"
    log("updated to %s" % hashes["app.py"][:8])
    threading.Thread(target=_restart_soon, daemon=True).start()
    return "تمام"


def _quit_soon() -> None:
    """بيقفل البرنامج خالص. الصفحة هي اللي بتطلبه."""
    time.sleep(0.6)
    try:
        _server["ref"].shutdown()
    except Exception:
        pass


def _restart_soon() -> None:
    """بيقفل السيرفر الأول عشان البورت يفضى، وبعدها بيفتح النسخة الجديدة."""
    time.sleep(0.8)
    try:
        _server["ref"].shutdown()
    except Exception:
        pass
    time.sleep(0.6)
    env = dict(os.environ)
    env["WINDOWS_USE_GUI_PORT"] = str(_port["value"])
    env["WINDOWS_USE_GUI_RESTART"] = "1"
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200
    try:
        subprocess.Popen([sys.executable, str(APP_FILE)], cwd=str(BASE_DIR), env=env,
                         creationflags=flags, close_fds=True)
    except Exception as exc:
        log("restart failed: %s" % exc)
        return
    _restart.set()


def _update_loop() -> None:
    while not _restart.is_set():
        time.sleep(AUTO_UPDATE_INTERVAL)
        if _restart.is_set():
            return
        with _lock:
            if _state.get("status") == "running":
                continue
        try:
            _update_check()
        except Exception as exc:
            log("update check failed: %s" % exc)


# ------------------------------------------------------------------ إبقاء الجهاز صاحي
def _awake(on: bool) -> bool:
    if os.name != "nt":
        return False
    try:
        if on:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 | 0x00000001)
        else:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        return True
    except Exception:
        return False


def _awake_loop() -> None:
    while not _restart.is_set():
        wanted = bool(_conf_read().get("keep_awake"))
        if wanted:
            _awake(True)
        with _lock:
            _state["awake"] = wanted and os.name == "nt"
        time.sleep(45)


# ------------------------------------------------------------------ الحالة
def snapshot() -> dict:
    conf = _conf_read()
    with _lock:
        state = dict(_state)
    history = []
    for item in (conf.get("history") or [])[:15]:
        steps = []
        for step in (item.get("steps") or []):
            steps.append({"type": step.get("type"), "ok": step.get("ok"),
                          "out": (step.get("out") or "")[:1200],
                          "err": (step.get("err") or "")[:600]})
        history.append({"id": item.get("id"), "title": item.get("title"),
                        "ok": item.get("ok"), "at": item.get("at"),
                        "seconds": item.get("seconds"), "steps": steps,
                        "note": item.get("note", "")})
    return {
        "status": state.get("status"),
        "current": state.get("current"),
        "last_check": state.get("last_check"),
        "last_ok": state.get("last_ok"),
        "last_error": state.get("last_error"),
        "update": state.get("update"),
        "token_set": bool(_token()),
        "repo": "%s/%s" % (OWNER, REPO),
        "interval": conf.get("interval"),
        "keep_awake": bool(conf.get("keep_awake")),
        "awake": state.get("awake"),
        "history": history,
        "version": PIN_INDEX_SHA256[:8],
        "uptime": int(time.time() - state.get("started", time.time())),
        "host": os.name,
    }


# ------------------------------------------------------------------ السيرفر
class Handler(BaseHTTPRequestHandler):
    server_version = "windows-use-gui"

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                self._send(200, INDEX_FILE.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, "index.html مش موجود جنب app.py".encode("utf-8"),
                           "text/plain; charset=utf-8")
        elif path == "/api/state":
            self._json(200, snapshot())
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        if path == "/api/token":
            token = str(payload.get("token") or "").strip()
            if not token:
                self._json(400, {"error": "الرمز فاضي"})
                return
            _save_token(token)
            with _lock:
                _state["last_error"] = ""
            _poll_now.set()
            self._json(200, snapshot())
        elif path == "/api/config":
            conf = _conf_read()
            if "interval" in payload:
                try:
                    conf["interval"] = max(MIN_INTERVAL, min(MAX_INTERVAL, int(payload["interval"])))
                except Exception:
                    pass
            if "keep_awake" in payload:
                conf["keep_awake"] = bool(payload["keep_awake"])
            _conf_write(conf)
            self._json(200, snapshot())
        elif path == "/api/check":
            _poll_now.set()
            self._json(200, snapshot())
        elif path == "/api/stop":
            _cancel.set()
            self._json(200, snapshot())
        elif path == "/api/install":
            self._json(200, {"message": _update_apply()})
        elif path == "/api/forget":
            try:
                TOKEN_FILE.unlink()
            except OSError:
                pass
            self._json(200, snapshot())
        elif path == "/api/quit":
            self._json(200, {"ok": True})
            threading.Thread(target=_quit_soon, daemon=True).start()
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")


# ------------------------------------------------------------------ التشغيل
_port = {"value": PORT}
_server = {"ref": None}


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen("http://%s:%d/api/state" % (HOST, port), timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return isinstance(data, dict) and "status" in data
    except Exception:
        return False


def _instance_lock():
    path = BASE_DIR / "windows-use-gui.lock"
    for _ in range(40):
        handle = None
        try:
            handle = open(str(path), "a+b")
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except Exception:
            try:
                if handle is not None:
                    handle.close()
            except Exception:
                pass
            time.sleep(0.5)
    return None


def _background() -> bool:
    if "--background" in sys.argv:
        return True
    return os.environ.get("WINDOWS_USE_GUI_BACKGROUND") == "1"


def _browser_exe() -> str:
    if os.name != "nt":
        return ""
    roots = [os.environ.get("LOCALAPPDATA", ""), os.environ.get("PROGRAMFILES", ""),
             os.environ.get("PROGRAMFILES(X86)", "")]
    for name in (("Google", "Chrome", "Application", "chrome.exe"),
                 ("Microsoft", "Edge", "Application", "msedge.exe")):
        for root in roots:
            if not root:
                continue
            candidate = os.path.join(root, *name)
            if os.path.isfile(candidate):
                return candidate
    return ""


def _open_browser(url: str) -> None:
    exe = _browser_exe()
    if exe:
        try:
            subprocess.Popen([exe, url], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             close_fds=True)
            return
        except Exception:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> int:
    log("app: start (%s)" % sys.version.split()[0])
    if not INDEX_FILE.exists():
        print("index.html is missing next to app.py")
        return 1
    restarting = os.environ.get("WINDOWS_USE_GUI_RESTART") == "1"
    try:
        wanted = int(os.environ.get("WINDOWS_USE_GUI_PORT") or PORT)
    except ValueError:
        wanted = PORT
    if not restarting and _already_running(PORT):
        url = "http://%s:%d/" % (HOST, PORT)
        if not _background():
            _open_browser(url)
        return 0
    lock = _instance_lock()
    if lock is None:
        print("windows-use GUI is already running.")
        return 0
    server = None
    port = wanted
    for candidate in [wanted] * 20 + [8766, 8767, 0]:
        try:
            server = ThreadingHTTPServer((HOST, candidate), Handler)
            port = server.server_address[1]
            break
        except OSError:
            time.sleep(0.2)
            continue
    if server is None:
        print("Could not start the local server")
        return 1
    _port["value"] = port
    _server["ref"] = server
    url = "http://%s:%d/" % (HOST, port)
    print("windows-use GUI is running at: %s" % url)
    log("listening on %s" % url)
    threading.Thread(target=_poll_loop, daemon=True).start()
    threading.Thread(target=_awake_loop, daemon=True).start()
    threading.Thread(target=_update_loop, daemon=True).start()
    threading.Thread(target=lambda: _update_check(), daemon=True).start()
    if not _background():
        threading.Timer(0.4, lambda: _open_browser(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _awake(False)
        server.server_close()
    if _restart.is_set():
        log("exiting for restart")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
