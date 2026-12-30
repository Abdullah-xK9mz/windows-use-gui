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
PIN_INDEX_SHA256 = "f12ac64d69bb2c9f632e7b7462e95fdda3317403e5b52af65c0ef1da0870af6b"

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
    """بيقرا مخرجات PowerShell مهما كان الترميز اللي كتبت بيه."""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        text = raw.decode("utf-8")
        if "\x00" in text:                 # ملف UTF-16 من غير علامة في الأول
            try:
                return raw.decode("utf-16-le")
            except UnicodeDecodeError:
                return text
        return text
    except UnicodeDecodeError:
        pass
    for encoding in ("cp1256", "cp1252"):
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


# ------------------------------------------------------------------ PowerShell
# الحاجات اللي محتاجينها جوه كل سكربت: إحضار نافذة قدام بالعافية، دوسة ماوس
# جوه النافذة، وكتابة الحروف عن طريق SendInput (SendKeys مش بيوصل لنوتة
# ويندوز ١١، والكليبورد كمان لأ).
PREAMBLE = r'''$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
[StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
[StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL; public ushort wParamH; }
[StructLayout(LayoutKind.Explicit)] public struct INPUTUNION { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public HARDWAREINPUT hi; }
[StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION u; }
[StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
public class WUG {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern void keybd_event(byte b, byte s, uint f, IntPtr e);
  [DllImport("user32.dll", SetLastError=true)] public static extern uint SendInput(uint n, INPUT[] p, int cb);
  public static string[] Find(int pid) {
    var list = new List<string>();
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      uint p; GetWindowThreadProcessId(h, out p);
      if (p == (uint)pid && IsWindowVisible(h)) {
        var sb = new StringBuilder(300); GetWindowText(h, sb, 300);
        if (sb.Length > 0) list.Add(h.ToInt64().ToString() + "|" + sb.ToString());
      }
      return true;
    }, IntPtr.Zero);
    return list.ToArray();
  }
  public static bool Front(IntPtr h) {
    ShowWindow(h, 9);
    System.Threading.Thread.Sleep(150);
    keybd_event(0x12, 0, 0, IntPtr.Zero);
    keybd_event(0x12, 0, 2, IntPtr.Zero);
    SetForegroundWindow(h);
    System.Threading.Thread.Sleep(350);
    return GetForegroundWindow().ToInt64() == h.ToInt64();
  }
  public static bool IsFront(IntPtr h) { return GetForegroundWindow().ToInt64() == h.ToInt64(); }
  public static void Click(int x, int y) {
    SetCursorPos(x, y);
    System.Threading.Thread.Sleep(120);
    mouse_event(0x0002, 0, 0, 0, IntPtr.Zero);
    System.Threading.Thread.Sleep(60);
    mouse_event(0x0004, 0, 0, 0, IntPtr.Zero);
  }
  public static void KeyWithMods(int mods, int vk) {
    var list = new List<INPUT>();
    if ((mods & 1) != 0) list.Add(Mk(0x12, 0));
    if ((mods & 2) != 0) list.Add(Mk(0x11, 0));
    if ((mods & 4) != 0) list.Add(Mk(0x10, 0));
    list.Add(Mk(vk, 0));
    list.Add(Mk(vk, 2));
    if ((mods & 4) != 0) list.Add(Mk(0x10, 2));
    if ((mods & 2) != 0) list.Add(Mk(0x11, 2));
    if ((mods & 1) != 0) list.Add(Mk(0x12, 2));
    SendInput((uint)list.Count, list.ToArray(), Marshal.SizeOf(typeof(INPUT)));
  }
  static INPUT Mk(int vk, uint flags) {
    INPUT a = new INPUT();
    a.type = 1; a.u.ki.wVk = (ushort)vk; a.u.ki.dwFlags = flags;
    return a;
  }
  public static uint Text(string s) {
    uint sent = 0;
    foreach (char c in s) {
      INPUT[] a = new INPUT[2];
      a[0].type = 1; a[0].u.ki.wScan = (ushort)c; a[0].u.ki.dwFlags = 0x0004;
      a[1].type = 1; a[1].u.ki.wScan = (ushort)c; a[1].u.ki.dwFlags = 0x0006;
      sent += SendInput(2, a, Marshal.SizeOf(typeof(INPUT)));
      System.Threading.Thread.Sleep(12);
    }
    return sent;
  }
}
"@
$global:__hwnd = [IntPtr]::Zero
function Get-WindowHandle([string]$match) {
  if ($match -like 'proc:*') {
    $name = $match.Substring(5)
    foreach ($p in (Get-Process $name -ErrorAction SilentlyContinue)) {
      $rows = [WUG]::Find($p.Id)
      if ($rows.Length -gt 0) { return [IntPtr][int64]($rows[0].Split('|')[0]) }
    }
    return [IntPtr]::Zero
  }
  foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {
    foreach ($row in [WUG]::Find($p.Id)) {
      $parts = $row.Split('|', 2)
      if ($parts[1] -like "*$match*") { return [IntPtr][int64]($parts[0]) }
    }
  }
  return [IntPtr]::Zero
}
function Focus-Window([string]$match) {
  $h = Get-WindowHandle $match
  if ($h -eq [IntPtr]::Zero) { throw "مفيش نافذة مطابقة: $match" }
  $ok = $false
  for ($i = 0; $i -lt 6; $i++) { if ([WUG]::Front($h)) { $ok = $true; break } }
  if (-not $ok) { throw "مش قادر أجيب النافذة قدام: $match" }
  $r = New-Object RECT
  [void][WUG]::GetWindowRect($h, [ref]$r)
  $cx = [int](($r.Left + $r.Right) / 2)
  $cy = [int]($r.Top + (($r.Bottom - $r.Top) * 0.65))
  [WUG]::Click($cx, $cy)
  Start-Sleep -Milliseconds 400
  if (-not [WUG]::IsFront($h)) { throw "النافذة رجعت لورا بعد الدوسة: $match" }
  $global:__hwnd = $h
  return "قدّمت النافذة: $match"
}
function Type-Text([string]$text) {
  $sent = [WUG]::Text($text)
  if ($sent -lt ($text.Length * 2)) { throw "الحروف مااتكتبتش كلها ($sent)" }
  return "اتكتب: $($text.Length) حرف"
}
function Send-Keys([string]$spec) {
  $map = @{ 'ENTER' = 0x0D; 'TAB' = 0x09; 'ESC' = 0x1B; 'SPACE' = 0x20; 'BACKSPACE' = 0x08;
            'DELETE' = 0x2E; 'UP' = 0x26; 'DOWN' = 0x28; 'LEFT' = 0x25; 'RIGHT' = 0x27;
            'HOME' = 0x24; 'END' = 0x23; 'PGUP' = 0x21; 'PGDN' = 0x22; 'CTRL' = 0x11;
            'ALT' = 0x12; 'SHIFT' = 0x10; 'F1' = 0x70; 'F2' = 0x71; 'F3' = 0x72; 'F4' = 0x73;
            'F5' = 0x74; 'F6' = 0x75; 'F7' = 0x76; 'F8' = 0x77; 'F9' = 0x78; 'F10' = 0x79;
            'F11' = 0x7A; 'F12' = 0x7B }
  $mods = 0
  $i = 0
  $done = 0
  while ($i -lt $spec.Length) {
    $ch = [string]$spec[$i]
    if ($ch -eq '^') { $mods = $mods -bor 2; $i++; continue }
    if ($ch -eq '%') { $mods = $mods -bor 1; $i++; continue }
    if ($ch -eq '+') { $mods = $mods -bor 4; $i++; continue }
    if ($ch -eq '{') {
      $end = $spec.IndexOf('}', $i)
      if ($end -lt 0) { throw "قوس مش مقفول في: $spec" }
      $name = $spec.Substring($i + 1, $end - $i - 1).ToUpper()
      $i = $end + 1
      if (-not $map.ContainsKey($name)) { throw "مفتاح مش معروف: $name" }
      $vk = $map[$name]
    } else {
      $vk = [int][char]$ch.ToUpper()
      $i++
    }
    [WUG]::KeyWithMods($mods, $vk)
    $mods = 0
    $done++
    Start-Sleep -Milliseconds 60
  }
  return "دست: $spec ($done)"
}
function Save-Screen([string]$path) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
  $g.Dispose()
  $bmp.Dispose()
  return "الصورة اتحفظت: $path"
}
'''

PREAMBLE_LINES = PREAMBLE.count("\n") + 1


def _num(value, default: int, low: int, high: int, name: str):
    """بيحوّل أي رقم جاي من الأمر لعدد صحيح، وبيرفض اللي مش رقم برسالة واضحة."""
    if value is None or value == "":
        return default, ""
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None, "%s مش رقم: %r" % (name, value)
    return max(low, min(high, number)), ""


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _step_script(step: dict):
    """بيحوّل الخطوة لسكربت PowerShell. None معناها خطوة مالهاش تنفيذ (note)."""
    kind = str(step.get("type") or step.get("do") or "powershell").strip().lower()
    timeout, problem = _num(step.get("timeout"), 60, 5, MAX_STEP_TIMEOUT, "timeout")
    if problem:
        return None, "", 60, "bad:" + problem
    if kind == "note":
        return None, str(step.get("text") or ""), timeout, "note"
    if kind == "wait":
        raw = step.get("seconds") if step.get("seconds") is not None else step.get("s")
        if raw is None or raw == "":
            millis = 1000
        else:
            try:
                millis = int(float(str(raw).strip()) * 1000)
            except (TypeError, ValueError):
                return None, "", timeout, "bad:seconds مش رقم: %r" % (raw,)
            millis = max(0, min(millis, 120000))
        return None, "استنى %.1f ثانية" % (millis / 1000.0), timeout, "wait:%d" % millis
    if kind in ("powershell", "shell", "ps", "run"):
        return str(step.get("script") or ""), "", timeout, ""
    if kind == "cmd":
        return "& cmd.exe /c %s" % _ps_quote(str(step.get("script") or "")), "", timeout, ""
    if kind == "open":
        target = str(step.get("target") or step.get("url") or step.get("path") or "")
        return ("Start-Process -FilePath %s" % _ps_quote(target),
                "اتفتح: " + target, timeout, "")
    if kind in ("window", "focus"):
        title = str(step.get("title") or step.get("name") or step.get("match") or "")
        return ("Focus-Window %s" % _ps_quote(title), "", timeout, "")
    if kind == "keys":
        keys = str(step.get("keys") or "")
        parts = []
        target = str(step.get("window") or "")
        if target:
            parts.append("Focus-Window %s" % _ps_quote(target))
        parts.append("Send-Keys %s" % _ps_quote(keys))
        return "\n".join(parts), "", timeout, ""
    if kind == "type":
        text = str(step.get("text") or "")
        parts = []
        target = str(step.get("window") or "")
        if target:
            parts.append("Focus-Window %s" % _ps_quote(target))
        parts.append("Type-Text %s" % _ps_quote(text))
        return "\n".join(parts), "", timeout, ""
    if kind == "screenshot":
        SHOTS_DIR.mkdir(exist_ok=True)
        target = SHOTS_DIR / ("shot-%s.png" % time.strftime("%Y%m%d-%H%M%S"))
        return ("Save-Screen %s" % _ps_quote(str(target)), "", timeout, "")
    if kind in ("detach", "start", "background"):
        command = str(step.get("command") or step.get("script") or "").strip()
        if not command:
            return None, "", timeout, "bad:خطوة detach محتاجة command"
        return None, "اتشغّل مفصول: " + command, timeout, "detach:" + command
    return None, "", timeout, "bad:نوع خطوة مش معروف: " + kind


def _exec_ps(script: str, timeout: int):
    """بينفّذ سكربت PowerShell ويرجّع (الكود، المخرجات، الأخطاء، الثواني)."""
    started = time.time()
    path = None
    if os.name != "nt":
        # على غير ويندوز (اختبارات المطوّر بس) بننفّذ نفس النص في sh.
        process = subprocess.Popen(["/bin/sh", "-c", script], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
    else:
        path = _write_script(script)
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
        if path:
            try:
                os.unlink(path)
            except Exception:
                pass
    return code, _decode(out), _decode(err), time.time() - started


DETACH_FLAGS = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _exec_detached(command: str, cwd=None) -> dict:
    """بيشغّل أمر ويسيبه يشتغل لوحده: مفيش pipes ولا استنظار، فمش بيعطّل البرنامج.

    ده اللي بيتستخدم لأي حاجة طويلة العمر (خادم، listener، برنامج خلفية):
    العملية بتتفصل تمامًا، والبرنامج بيكمّل على طول.
    """
    started = time.time()
    try:
        if os.name != "nt":
            subprocess.Popen(["/bin/sh", "-c", command], cwd=(str(cwd) if cwd else None),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            flags = DETACH_FLAGS | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(command, cwd=(str(cwd) if cwd else None),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        return {"type": "detach", "ok": True, "out": "اتشغّل مفصول: " + command, "err": "",
                "code": 0, "ms": int((time.time() - started) * 1000)}
    except Exception as exc:                          # noqa: BLE001
        return {"type": "detach", "ok": False, "out": "", "err": "مش قادر أشغّله: %s" % exc,
                "code": 1, "ms": int((time.time() - started) * 1000)}


def _run_step(step: dict) -> dict:
    """خطوة واحدة في عملية لوحدها (الطريق الاحتياطي)."""
    body, label, timeout, special = _step_script(step)
    started = time.time()
    if special.startswith("detach:"):
        return _exec_detached(special.split(":", 1)[1], step.get("cwd"))
    if special.startswith("wait:"):
        time.sleep(int(special.split(":", 1)[1]) / 1000.0)
        return {"type": "wait", "ok": True, "out": label, "err": "", "code": 0,
                "ms": int((time.time() - started) * 1000)}
    if special.startswith("bad:"):
        return {"type": str(step.get("type") or ""), "ok": False, "out": "", "code": 1,
                "err": special.split(":", 1)[1], "ms": 0}
    if body is None:
        return {"type": str(step.get("type") or "note"), "ok": True, "out": label, "err": "",
                "code": 0, "ms": 0}
    script = (PREAMBLE + "\n" if os.name == "nt" else "") + body + "\n"
    code, out, err, _took = _exec_ps(script, timeout)
    ok = (code == 0) and not err.strip()
    return {"type": str(step.get("type") or "powershell"), "ok": ok, "out": (out or label)[:MAX_OUTPUT],
            "err": (err or "")[:MAX_OUTPUT], "code": code,
            "ms": int((time.time() - started) * 1000)}


BATCH_START = "##WUG-%d-START##"
BATCH_END = "##WUG-%d-END:%s##"
BATCH_MARKS = re.compile(r"##WUG-(\d+)-(START|END:(?:ok|fail))##")


def _run_batch(steps: list, timeout: int):
    """كل الخطوات في عملية PowerShell واحدة. None لو الطريقة مااشتغلتش."""
    if os.name != "nt":
        return None
    lines = [PREAMBLE]
    for index, (step, body) in enumerate(steps, 1):
        if body is None:
            continue
        lines.append('Write-Output "%s"' % (BATCH_START % index))
        lines.append("try {")
        lines.append(body)
        lines.append('Write-Output "%s"' % (BATCH_END % (index, "ok")))
        lines.append("} catch {")
        lines.append('Write-Output ("[err] " + $_.Exception.Message)')
        lines.append('Write-Output "%s"' % (BATCH_END % (index, "fail")))
        lines.append("}")
    out_file = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8")
    out_file.close()
    os.unlink(out_file.name)
    body = "\n".join(lines[1:])
    script = PREAMBLE + "\n& {\n" + body + "\n} *> %s\n" % _ps_quote(out_file.name)
    code, out, err, took = _exec_ps(script, timeout)
    text = ""
    try:
        text = _decode(Path(out_file.name).read_bytes())
    except OSError:
        text = ""
    finally:
        try:
            os.unlink(out_file.name)
        except OSError:
            pass
    if not text:
        return None
    marks = list(BATCH_MARKS.finditer(text))
    if not marks:
        return None
    results = {}
    starts = {}
    for mark in marks:
        index = int(mark.group(1))
        if mark.group(2) == "START":
            starts[index] = mark.end()
        elif index in starts:
            body_text = text[starts.pop(index):mark.start()].strip()
            results[index] = ("ok" in mark.group(2), body_text)
    if len(results) != len([1 for _step, body in steps if body is not None]):
        return None
    out = []
    for index, (step, body) in enumerate(steps, 1):
        kind = str(step.get("type") or "note")
        if body is None:
            out.append({"type": kind, "ok": True, "out": _step_script(step)[1], "err": "",
                        "code": 0, "ms": 0})
            continue
        ok, text_out = results.get(index, (False, "الخطوة مارجعتش نتيجة"))
        err = ""
        if "[err]" in text_out:
            err = text_out[text_out.index("[err]"):]
            text_out = text_out[:text_out.index("[err]")].strip()
        out.append({"type": kind, "ok": ok, "out": text_out[:MAX_OUTPUT], "err": err[:MAX_OUTPUT],
                    "code": 0 if ok else 1, "ms": 0})
    return out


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
    try:
        _run_issue_inner(issue)
    except Exception as exc:                         # noqa: BLE001
        log("run crashed: %s\n%s" % (exc, traceback.format_exc()))
        with _lock:
            _state["status"] = "idle"
            _state["current"] = None
            _state["last_error"] = "الأمر فشل: %s" % exc
        try:
            _close_issue(issue, "❌ الأمر فشل جوه البرنامج: %s" % exc)
        except Exception:
            pass


def _run_issue_inner(issue: dict) -> None:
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
    planned = [(step,) + _step_script(step) for step in steps]
    position = 0
    while position < len(planned):
        if _cancel.is_set():
            ok = False
            results.append({"type": "stop", "ok": False, "out": "", "err": "اتوقف من البرنامج",
                            "ms": 0})
            break
        if position > 0 and _remote_stop():
            ok = False
            results.append({"type": "stop", "ok": False, "out": "", "err": "إيقاف من جيتهاب",
                            "ms": 0})
            break
        with _lock:
            if _state.get("current"):
                _state["current"]["step"] = position + 1
        step, body = planned[position][0], planned[position][1]
        if body is None:
            item = _run_step(step)
            results.append(item)
            position += 1
            if not item["ok"] and not step.get("continue"):
                ok = False
                break
            continue
        # بنلم اللي ورا بعضه في عملية PowerShell واحدة، وبنرجع لخطوة خطوة لو فشلت
        end = position
        while end < len(planned) and planned[end][1] is not None and end - position < 8:
            end += 1
        chunk = planned[position:end]
        batch = _run_batch([(item[0], item[1]) for item in chunk],
                           max([item[3] for item in chunk] + [60]))
        if batch is None:
            batch = []
            for item in chunk:
                if _cancel.is_set():
                    break
                batch.append(_run_step(item[0]))
                if not batch[-1]["ok"] and not item[0].get("continue"):
                    break
        results.extend(batch)
        failed = any((not res["ok"]) and (not item[0].get("continue"))
                     for res, item in zip(batch, chunk))
        position += len(batch) if batch else len(chunk)
        if failed or not batch:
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
