#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# windows-use-gui-marker v1
"""واجهة عربية محلية لأوامر الجهاز.

بتفتح صفحة في المتصفح، وانت بتكتب المهمة أو بتتكلم، والبرنامج بينفذها على الجهاز.
مفيش أي حزمة تتنزّل: الأوامر مكتوبة جوه البرنامج نفسه، والتحكم في البرامج
المفتوحة (تدوس على زرار، تكتب في خانة، تجيب برنامج قدامك) بيتم بـUI Automation
اللي موجود في ويندوز نفسه.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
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
PROVIDER = "google"
MAX_TASK_CHARS = 3000
MAX_BATCH = 50
MODEL = "gemini-3.5-flash-lite"      # الموديل المضمون على مفتاحه
STRONG_MODEL = "gemini-3.5-flash"    # أقوى، وممكن مايكونش متاح على مفتاحه

# إعداد واحد ثابت لكل مهمة، مفيش اختيار للمستخدم:
#   مود الوكيل العادي، الموديل الأخف، وتفكير ديناميكي.
# إعداد التفكير (thinking_level, thinking_budget): budget = -1 يعني ديناميكي،
# يعني الموديل بيقرر لوحده قد إيه يفكر حسب صعوبة الطلب، فالطلب السهل بيخلص
# بسرعة والصعب بياخد وقته. ولو الموديل على مفتاحه مش بيعرف الإعداد ده، الشغل
# بيرجع لطريقة create_llm العادية زي الأول (شوف _attempt).
RUN_MODE = "normal"
RUN_MODEL = MODEL

# تعليمات بتتحط في سيستم برومبت الوكيل: يفضّل الأوامر على الدوس على الشاشة.
# الأوامر أسرع وأدق، خصوصًا في تثبيت البرامج، والدوس بيفضل لما مفيش أمر.
CLI_FIRST_INSTRUCTIONS = [
    "Prefer a command over clicking: if a command can do the step, run it instead of using the GUI.",
    "Use winget for installing, updating and uninstalling software; if you do not know the package id, run `winget search <name>` first and use the exact id.",
    "Use PowerShell for file, process and system steps that a command handles faster than the GUI.",
    "Click through the interface only when no command does the job, or when the command fails.",
    "Opening a website means actually opening it in the default browser: run "
    "`Start-Process '<url>'` (PowerShell) or `start '' <url>`. Never type a URL into whatever "
    "window happens to be focused, and never report a site as opened because the link was typed.",
    "After opening a site, check that a browser window really appeared. If none did, say plainly "
    "that it did not open instead of reporting success.",
]
NO_THINKING = (None, None)
THINKING = (None, -1)

BASE_DIR = Path(__file__).resolve().parent
INDEX_FILE = BASE_DIR / "index.html"
KEY_FILE = BASE_DIR / ".gemini_key"          # النسخة القديمة، مفتاح واحد
KEYS_FILE = BASE_DIR / ".gemini_keys"        # الجديدة، مفتاح في كل سطر
NOTICE_FILE = BASE_DIR / ".gemini_keys_notice"  # بصمة آخر مجموعة مفاتيح اتقالها التنبيه
MAX_KEYS = 10
LOG_FILE = BASE_DIR / "wug.log"
APP_FILE = BASE_DIR / "app.py"

# التحديث من جيتهاب: الملفين دول بس هما اللي بيتنزّلوا.
# البصمة اللي تحت موجودة جوه كل ملف، وبنستخدمها عشان نتأكد إن اللي نزل
# هو ملفات البرنامج فعلًا، مش صفحة خطأ ولا تحميل ناقص.
APP_MARKER = "# windows-use-gui-marker v1"
INDEX_MARKER = "<!-- windows-use-gui-marker v1 -->"
RAW_BASE = "https://raw.githubusercontent.com/Abdullah-xK9mz/windows-use-gui/main/"

# الاستماع بالصوت: بيشتغل في عملية لوحده، وملفاته بتتنزّل جنب البرنامج.
WAKE_DIR = BASE_DIR / "windows-use-wake"
WAKE_LOG = BASE_DIR / "wake.log"
WAKE_SCRIPT = "wake_listener.py"
# البايثون اللي اشتغل عليه الفحص بنجاح بيتحفظ في الملف ده جنب app.py، وبعدها
# بنستخدمه هو دايمًا عشان أي نسخة جديدة من البرنامج ما تنقّلش المكتبات على
# بايثون تاني. الملف مش بيتنزّل من جيتهاب ومش بيتكتب من التحديث.
WAKE_PY_FILE = "wake_python.txt"
# نداء الاسم: موديل جاهز مجاني من openwakeword، شغال من غير إنترنت.
WAKE_MODEL = "hey_jarvis"             # الإنجليزي: بيشتغل على طول، ملفاته صغيرة
WAKE_PHRASE_EN = "Hey Jarvis"
WAKE_PHRASE = "يا اينو"                 # العربي: بيشتغل أول ما موديله يخلص
# الاستنى بين محاولات التثبيت (ثواني)، وبعد آخر واحدة كل نص ساعة، من غير حد أقصى.
WAKE_WAITS = (60, 120, 300, 600, 1200)
WAKE_WAIT_MAX = 1800
WAKE_FATAL = ("no matching distribution", "could not find a version",
              "not supported on this platform", "is not a supported wheel")
# كل ملفات الاستماع، واحد واحد: (الاسم، اسم الملف، الرابط، الحجم، البصمة).
# كل ملف بيتنزّل لوحده بالاسم والحجم والبصمة، وبيتعرض رقمه وحجمه في الكارت،
# ومفيش حاجة بيتحمّلها pip بنفسه: بننزّلها كلها وبعدين نثبّتها من القرص.
# بايثون 3.12 على ويندوز 64 بت. متغيّرش الملفات دي في تحديث عادي.
WAKE_WHEELS = (
    ("sounddevice", "sounddevice-0.5.6-py3-none-win_amd64.whl",
     "https://files.pythonhosted.org/packages/8d/3e/cbc593c31a5f0d817b3fe97e64aa8461bd0f55cb07b67ce1b776296ae336/sounddevice-0.5.6-py3-none-win_amd64.whl",
     1009630,
     "7f4162f514f007b0bf25a3ccfed3f1705bc2ec311888a90232729eec4f57a4f4", "0.5.6-win64"),
    ("cffi", "cffi-2.1.1-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/d9/79/615cc094e2fb508cade7de88d3b4f6c4ec2bab695c97bce9153dc65aadf5/cffi-2.1.1-cp312-cp312-win_amd64.whl",
     185919,
     "f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a", "2.1.1"),
    ("pycparser", "pycparser-3.12-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/b6/ae/315bbeee126a769cbde43cf4908acb4b40408d8bf8bbf334dd7368d8dadf/pycparser-3.12-py3-none-any.whl",
     62600,
     "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e", "3.12"),
    ("openwakeword", "openwakeword-0.6.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/8a/33/dafd6822bebe463a9098951d06a0d88fb4f8c946ce087025bc4fa132e533/openwakeword-0.6.0-py3-none-any.whl",
     60690,
     "6f423a4e3ae9dd0e3cd12b50ff8abf69679f687b4ab349d7c82c021c0e2abc9d", "0.6.0"),
    ("onnxruntime", "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/a9/3e/27039badc39a1b01628b6b40b1ff1bf4a886e6dfb2f311c483606b7c86f7/onnxruntime-1.32.0-cp312-cp312-win_amd64.whl",
     16698767,
     "efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40", "1.32.0"),
    ("flatbuffers", "flatbuffers-26.12.11-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/e6/7f/bcc7654037a71c703a330be75a85a76b0b548c8d0edbfe092a662d268724/flatbuffers-26.12.11-py3-none-any.whl",
     30962,
     "d66fbef33012bcb895eed8254f91ced8c3d5ef4ed6019ae3fe96195edd53e6b3", "26.12.11"),
    ("protobuf", "protobuf-7.37.1-cp310-abi3-win_amd64.whl",
     "https://files.pythonhosted.org/packages/42/58/ad17a11e101083565f338e9d21aa31bff4a10a81cbfec25f3dc6153bee11/protobuf-7.37.1-cp310-abi3-win_amd64.whl",
     473735,
     "95e9203bdda228df098d4edee78602d00d31939189cddebd488e2c3990834cc8", "7.37.1"),
    ("numpy", "numpy-2.5.5-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/d1/71/b1ce51834c21020d189332979d38ba7350eb6cd7ca8c8ec424a663b0ca6f/numpy-2.5.5-cp312-cp312-win_amd64.whl",
     12580189,
     "919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30", "2.5.5"),
    ("vosk", "vosk-0.3.45-py3-none-win_amd64.whl",
     "https://files.pythonhosted.org/packages/c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/vosk-0.3.45-py3-none-win_amd64.whl",
     13997596,
     "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac", "0.3.45"),
    ("packaging", "packaging-26.4-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/ba/7b/5504f91c9c2733f693d7759e50ede5d27119d4da7e5836c46d3b5ff81d56/packaging-26.4-py3-none-any.whl",
     140049,
     "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2", "26.4"),
    ("tqdm", "tqdm-4.70.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/62/3b/1be88874b4a3ba59026e1eb28bf3a1e9b56641162e86cbfd38baeb3282d9/tqdm-4.70.2-py3-none-any.whl",
     80326,
     "5420da0446299e28e4ffacbf567e78f76c304202c830ce2d8333284137ec592e", "4.70.2"),
    ("colorama", "colorama-0.4.6-py2.py3-none-any.whl",
     "https://files.pythonhosted.org/packages/d1/d6/3965ed04c63042e047cb6a3e6ed1a63a35087b6a609aa3a15ed8ac56c221/colorama-0.4.6-py2.py3-none-any.whl",
     25335,
     "4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6", "0.4.6"),
    ("requests", "requests-2.34.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/a0/f4/c67b0b3f1b9245e8d266f0f112c500d50e5b4e83cb6f3b71b6528104182a/requests-2.34.2-py3-none-any.whl",
     73075,
     "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0", "2.34.2"),
    ("charset_normalizer", "charset_normalizer-3.5.3-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/82/78/7913aa5816c1606298274f47caf208efdd4245a0da1e309a13e518cc007b/charset_normalizer-3.5.3-cp312-cp312-win_amd64.whl",
     214472,
     "40b2ba91f0851aa864994b3c7022e4d96d09026717e6a72e44410d6fb3a74a13", "3.5.3"),
    ("idna", "idna-3.22-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/30/a7/caf58945e4b58d65a2e1600a58874c054186ed409c4ea39de423a0862dcb/idna-3.22-py3-none-any.whl",
     70668,
     "31a31af1332d71003834bba75d6ace36b5c68932a27e803d745d3fb0e78988e4", "3.22"),
    ("urllib3", "urllib3-2.8.1-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/2a/6c/4df62db7d535c9b55abf7dfc92f86f15234eb82f7f45ce9ffc2be9f70743/urllib3-2.8.1-py3-none-any.whl",
     137362,
     "12e17a1ecf5a4b92c85b50e43c624b039033bf0ffadb98f77cd8e53fa57b0435", "2.8.1"),
    ("certifi", "certifi-2026.11.20-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/6d/39/5eec3296860b94ac20bb8ed807725b88f6adfab3f343df592afd975f5f86/certifi-2026.11.20-py3-none-any.whl",
     127913,
     "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f", "2026.11.20"),
    ("google-genai", "google_genai-3.12.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/02/3a/48e21f0b28e4d7d6583bb2a8ce11a0d140a76f65defd0ddaf5c0cca2c66e/google_genai-3.12.0-py3-none-any.whl",
     1581887,
     "5e4568139b26829212b5925462a3d3d17d76f68958289b44575a9c80fb01103c", "3.12.0"),
    ("anyio", "anyio-4.16.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/a9/16/7757fb84c819accc7d7e9af5291b261e4abb8627ee040f99e7d35ef2457a/anyio-4.16.0-py3-none-any.whl",
     134521,
     "c66ae634e0b8228396b801741beb3294326d4b6102f7bba4041c0dfb58c29026", "4.16.0"),
    ("typing_extensions", "typing_extensions-4.16.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl",
     45571,
     "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8", "4.16.0"),
    ("google-auth", "google_auth-2.63.7-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/7a/f0/f735cbd6be62225e1ad0672eb96840dee2513dbe3ade2b69d69050abf0de/google_auth-2.63.7-py3-none-any.whl",
     283441,
     "f16b9bebc3ce358cbc1196d2ce052c8aad0742a0ab869ec07f85de586abb6058", "2.63.7"),
    ("pyasn1-modules", "pyasn1_modules-0.4.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/47/8d/d529b5d697919ba8c11ad626e835d4039be708a35b0d22de83a269a6682c/pyasn1_modules-0.4.2-py3-none-any.whl",
     181259,
     "29253a9207ce32b64c3ac6600edc75368f98473906e8fd1043bd6b5b1de2c14a", "0.4.2"),
    ("pyasn1", "pyasn1-0.6.5-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/19/1f/3eefd5c84c35cae44549ce1c7f7e58f7945b34f5a6bce07a135438522073/pyasn1-0.6.5-py3-none-any.whl",
     84807,
     "4017b0fce125096b8573b39c989fdb1a4b19cf761e683398184550fea0e66587", "0.6.5"),
    ("cryptography", "cryptography-51.0.1-cp311-abi3-win_amd64.whl",
     "https://files.pythonhosted.org/packages/18/83/bf4889a36372945397435ab22b9129de03c8c3c6ae5f511fdb160e97797f/cryptography-51.0.1-cp311-abi3-win_amd64.whl",
     3968981,
     "4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854", "51.0.1"),
    ("httpx2", "httpx2-2.18.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/89/cf/47238c5b6763fb4467dd13e2b5a2c17b95bf96838280421a8f9818655c9b/httpx2-2.18.2-py3-none-any.whl",
     100319,
     "fd5a5442460e9ee9ca8c20cb8a804353a6405b53ede0deb63eecc530e357acc9", "2.18.2"),
    ("httpcore2", "httpcore2-2.18.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/83/18/be7c49a7aa79290e42d8458b6d011d6f10f08f5d2f610fe9a35ed973cf60/httpcore2-2.18.2-py3-none-any.whl",
     87423,
     "cd1679a427a9ae15145b8c5489d38f1a2e3eaf800c6172ad5047c4eb0fececf9", "2.18.2"),
    ("h11", "h11-0.16.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/04/4b/29cac41a4d98d144bf5f6d33995617b185d14b22401f75ca86f384e87ff1/h11-0.16.0-py3-none-any.whl",
     37515,
     "63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86", "0.16.0"),
    ("truststore", "truststore-0.10.5-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/51/e9/3a7820be2bb0fe53b6bc9c3be26d3d1158004e4c3ab953aa6840b955b1e9/truststore-0.10.5-py3-none-any.whl",
     19017,
     "9aaaedaefaf06d8b206278cf8b5012bc897f485a874503501e12d776df78951c", "0.10.5"),
    ("pydantic", "pydantic-2.14.4-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/8a/8c/824a686c4ba815ddb0722f9e66272088bccd4e1ae1d2f7015375e4a4fc7f/pydantic-2.14.4-py3-none-any.whl",
     494865,
     "653a2ad9f6d8858529c77c72717d0ea991d6c6837fe683246b2f4b2bbfc3fadc", "2.14.4"),
    ("annotated-types", "annotated_types-0.8.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/99/91/8acff4f5e50511b911bbccb72b8628a49c68ce14148cd9f6431094859a90/annotated_types-0.8.0-py3-none-any.whl",
     13427,
     "f072f4d804ea359e4eaf198b1af7a8b0943881a87f31bb764f8bf219bb9419e0", "0.8.0"),
    ("pydantic-core", "pydantic_core-2.50.5-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/65/9d/666343e8bf3c1540f82e3a7bd1d3a844746e6827889c9b0a68561795e933/pydantic_core-2.50.5-cp312-cp312-win_amd64.whl",
     2269672,
     "baa107902f8e38011a5f79836d905eb6bfaac1d4b0bd09fc86509b711d0b09c8", "2.50.5"),
    ("typing-inspection", "typing_inspection-0.4.5-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/de/0c/ea2544850a7c135e15033a5c7a8e7211136184b7ae63e2239d557c2b3019/typing_inspection-0.4.5-py3-none-any.whl",
     14874,
     "bc210535442b39e1bf2805e0c7a17dfd6a4ace760c84c7f7d16245d23a6b1c39", "0.4.5"),
    ("tenacity", "tenacity-9.2.1-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/d6/26/1ff2b0721ac66a3ec5b1402b333110b352ab0a8724052ac279a7b82d40c4/tenacity-9.2.1-py3-none-any.whl",
     32310,
     "9e56f17539296baab7beabb08b92f6ee3d7be92d8be72d763360677c2ad6580e", "9.2.1"),
    ("websockets", "websockets-17.4-cp312-cp312-win_amd64.whl",
     "https://files.pythonhosted.org/packages/59/31/d1636ba67ee9232a60033d90483e48686aa3856014e59110f29015f97bd2/websockets-17.4-cp312-cp312-win_amd64.whl",
     219561,
     "dde9cd67f18803949ebf96de8aba12b8ec5ee3115e34c75a2db85a3b0a6c20d5", "17.4"),
    ("distro", "distro-1.9.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/12/b3/231ffd4ab1fc9d679809f356cebee130ac7daa00d6d6f3206dd4fd137e9e/distro-1.9.0-py3-none-any.whl",
     20277,
     "7bffd925d65168f85027d8da9af6bddab658135b840670a223589bc0c8ef02b2", "1.9.0"),
    ("sniffio", "sniffio-1.3.1-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/e9/44/75a9c9421471a6c4805dbf2356f7c181a29c1879239abab1ea2cc8f38b40/sniffio-1.3.1-py3-none-any.whl",
     10235,
     "2f6da418d1f1e0fddd844478f41680e794e6051915791a034ff65e5f100525a2", "1.3.1"),
    )
# الموديل الإنجليزي: 3 ملفات صغيرة، وده اللي بيشتغل من أول لحظة.
WAKE_MODELS = (
    ("melspectrogram", "melspectrogram.onnx",
     "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/melspectrogram.onnx",
     1087958,
     "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f", "v0.5.1"),
    ("embedding", "embedding_model.onnx",
     "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/embedding_model.onnx",
     1326578,
     "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f", "v0.5.1"),
    ("hey_jarvis", "hey_jarvis_v0.1.onnx",
     "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/hey_jarvis_v0.1.onnx",
     1271370,
     "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb", "v0.5.1"),
)
WAKE_MODEL_FILES = ("melspectrogram.onnx", "embedding_model.onnx", "hey_jarvis_v0.1.onnx")
WAKE_TOTAL_BYTES = (sum(item[3] for item in WAKE_WHEELS)
                    + sum(item[3] for item in WAKE_MODELS))

# العربي بينزل في الخلفية، على مهله، من غير ما يعطّل الإنجليزي.
ARABIC_WHEEL = ("vosk", "vosk-0.3.45-py3-none-win_amd64.whl",
                "https://files.pythonhosted.org/packages/c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/vosk-0.3.45-py3-none-win_amd64.whl",
                13997596,
                "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac", "0.3.45")
ARABIC_MODEL = ("موديل العربي", "vosk-model-small-ar-tn-0.1-linto.zip",
                "https://alphacephei.com/vosk/models/vosk-model-small-ar-tn-0.1-linto.zip",
                165703754,
                "dec314da301a22ceee91a9c7121f469e17f6be9dbb6fce8c3d37739a20d16b38", "0.1")
ARABIC_DIRS = ("vosk-model-small-ar-tn-0.1-linto",)
WAKE_MODELS_DIR = WAKE_DIR / "models"
WAKE_CHUNK = 262144
UPDATE_FILES = ("app.py", "index.html")
UPDATE_TIMEOUT = 20
# بصمة index.html اللي في النسخة دي: التحديث بيتأكد بيها إن الملفين اللي
# نزّلوا من نفس الإصدار بالظبط (شوف _verify_pair). بتتحدّث مع كل إصدار.
PIN_INDEX_SHA256 = "1d1dee2757ee83b6fbd3b8dd6afbbf0206fe69f71cdd57dbaf4d76b4aed1948e"

# مفيش أي حزمة تتنزّل: كل الأوامر مكتوبة جوه البرنامج، والتحكم في البرامج
# المفتوحة بيتم بـUI Automation اللي في ويندوز نفسه.

MISSING_KEY_MSG = (
    "مفتاح Gemini مش متسجل.\n"
    "الصق المفتاح في خانة المفاتيح فوق ودوس حفظ، وهتشتغل على طول.\n"
    "لو عندك أكتر من مفتاح، كل مفتاح في سطر، والبرنامج هيبدّل لوحده لما واحد يخلص."
)

CREATE_NO_WINDOW = 0x08000000

# --------------------------------------------------------------- الكتابة
# الكتابة جوه أي برنامج بتتم بالكليبورد: النص بيتحط في كليبورد ويندوز كـ
# CF_UNICODETEXT وبعدين Ctrl+V. SendKeys لوحده بيبعت النص حرف حرف على إنه
# ضغطات كيبورد، ومع العربي (وأي لغة مش إنجليزي) الحرف بيضيع أو النص بيطلع
# ناقص. الكليبورد بينقل أي لغة زي ما هي وبسرعة، وبعد الكتابة بنرجّع اللي كان
# فيه، فمش بيخسر حاجة كان ناسخها.
CLIPBOARD_TEXT = 13          # CF_UNICODETEXT
CLIPBOARD_OPEN_TRIES = 8
CLIPBOARD_OPEN_SLEEP = 0.05
CLIPBOARD_RESTORE_DELAY = 0.35   # نستنى البرنامج ياخد النص قبل ما نرجّع القديم


def _open_clipboard() -> bool:
    """بنفتح الكليبورد، وبنستنى شوية لو برنامج تاني ماسكه."""
    import ctypes

    user32 = ctypes.windll.user32
    for _ in range(CLIPBOARD_OPEN_TRIES):
        try:
            if user32.OpenClipboard(None):
                return True
        except Exception:
            return False
        time.sleep(CLIPBOARD_OPEN_SLEEP)
    return False


def _clipboard_get_text():
    """اللي في الكليبورد لو نص، وإلا None (صورة أو ملف مثلًا)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE

    if not _open_clipboard():
        return None
    try:
        if not user32.IsClipboardFormatAvailable(CLIPBOARD_TEXT):
            return None
        handle = user32.GetClipboardData(CLIPBOARD_TEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _clipboard_set_text(text: str) -> bool:
    """بتحط نص في الكليبورد كـ CF_UNICODETEXT. بترجع True لو نجحت."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE

    buffer = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(buffer)
    handle = kernel32.GlobalAlloc(0x0002, size)   # GMEM_MOVEABLE
    if not handle:
        return False
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        return False
    ctypes.memmove(pointer, buffer, size)
    kernel32.GlobalUnlock(handle)

    if not _open_clipboard():
        kernel32.GlobalFree(handle)
        return False
    try:
        if not user32.EmptyClipboard():
            return False
        if not user32.SetClipboardData(CLIPBOARD_TEXT, handle):
            return False
        handle = None   # بقى ملك الكليبورد، مش بنحرره
        return True
    finally:
        user32.CloseClipboard()
        if handle:
            kernel32.GlobalFree(handle)



_lock = threading.Lock()

_run_seq = 0          # رقم متزايد لكل مهمة تخلص، عشان الصفحة تعرف الجديد
MAX_RUNS = 50         # بنحتفظ بآخر 50 مهمة في الذاكرة وبس

# موديلات رفضت إعداد التفكير من الـ API: بنفتكرها عشان ما نبعتهوش تاني
# في كل مهمة، بدل ما كل مهمة تدفع محاولة فاشلة الأول.
_thinking_rejected = set()
_state = {
    "status": "idle",          # idle | running | done | error
    "task": "",
    "started_at": None,
    "finished_at": None,
    "answer": "",
    "error": "",
    "detail": "",
    "setup_error": "",
    "needs_key": False,
    "key_count": 0,
    "key_hints": [],
    "key_notice": "",
    "mode": RUN_MODE,
    "model": RUN_MODEL,
    "wake": {"status": "none", "message": "", "lines": [], "progress": None,
             "phrase": WAKE_PHRASE, "follow": False, "timing": None, "python": ""},
    "approval": {"pending": None, "mode": "ask"},
    "session": {"open": False, "at": 0},
    "listen": {"seq": 0, "at": 0, "source": ""},
    "hotkey_error": "",
    "startup": False,
    "update": {"message": "", "pending": None},
    "wake_python": "",
    "runs": [],               # آخر المهام اللي خلصت، عشان الصفحة ترسم كل واحدة بكارت
    "run_id": 0,
    "batch_active": False,
    "batch_total": 0,
    "batch_index": 0,
    "batch_stopped": False,
}


# كل قطعة من ويندوز بتتظبط في البرنامج بتسجل نتيجتها هنا، والتقرير بيقراها.
# وكل سطر فيه فشل بيتخزن بآخر ٢٠ خطأ عشان التقرير يبعته بالتفاصيل.
_diag = {}
_diag_errors = []


def _diag_set(name: str, ok: bool, why: str = "") -> None:
    _diag[name] = {"ok": bool(ok), "why": (why or "")[:300],
                   "at": time.strftime("%H:%M:%S")}
    log("diag: %s %s%s" % (name, "ok" if ok else "failed",
                           (" - " + why) if why else ""))


def log(message: str) -> None:
    """سطر في wug.log، لأن البرنامج بيشتغل من غير نافذة أوامر."""
    line = "%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass
    low = message.lower()
    if not message.startswith("diag: ") and any(
            word in low for word in ("failed", "error", "exception", "traceback")):
        trace = ""
        try:
            if sys.exc_info()[0] is not None:
                trace = traceback.format_exc()
        except Exception:
            trace = ""
        _diag_errors.append({"at": time.strftime("%H:%M:%S"),
                             "message": message[:500], "trace": trace[-3000:]})
        del _diag_errors[:-20]


def _read_key_file() -> str:
    try:
        return KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _keys_signature(keys) -> str:
    joined = "\n".join(keys or [])
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


def _maybe_same_project_notice() -> None:
    """المفاتيح من نفس مشروع Google مش بتزود الحصة، وده مش مقروء من شكل المفتاح
    فبنستنتجه من إن مفتاحين فشلوا على نفس الموديل بنفس خطأ الحصة."""
    keys = _read_keys()
    if len(keys) < 2:
        return
    signature = _keys_signature(keys)
    try:
        shown = NOTICE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        shown = ""
    if shown == signature:
        return   # اتقالت خلاص للمجموعة دي
    text = ("المفاتيح اللي عندك باين إنها من نفس مشروع Google، "
            "فزيادة المفاتيح مش هتزود الحصة اليومية. الحصة بترجع بكره، "
            "أو بتتشال لما تفعّل الدفع على المشروع.")
    with _lock:
        _state["key_notice"] = text
        _state["key_notice_sig"] = signature
    try:
        NOTICE_FILE.write_text(signature + "\n", encoding="utf-8")
    except OSError:
        pass


def _key_hint(key: str) -> str:
    """بصمة قصيرة للمفتاح تظهر في الصفحة، من غير ما نعرض المفتاح نفسه."""
    if len(key) <= 8:
        return "•" * len(key)
    return "•" * 8 + key[-4:]


def _refresh_key_state() -> None:
    keys = _read_keys()
    setup_error, needs_key, tool_error = check_setup()
    signature = _keys_signature(keys)
    with _lock:
        _state["setup_error"] = setup_error
        _state["tool_error"] = tool_error
        _state["needs_key"] = needs_key
        _state["key_count"] = len(keys)
        _state["key_hints"] = [_key_hint(key) for key in keys]
        if _state.get("key_notice_sig") and _state["key_notice_sig"] != signature:
            _state["key_notice"] = ""
            _state["key_notice_sig"] = ""


def _key_error(keys) -> str:
    if not keys:
        return "الصق المفتاح الأول."
    if len(keys) > MAX_KEYS:
        return "الحد الأقصى %d مفتاح." % MAX_KEYS
    for one in keys:
        if len(one) > 200:
            return "فيه مفتاح طويل أوي. اتأكد إنك لصقت المفتاح صح."
    return ""


def _read_keys_file() -> str:
    try:
        return KEYS_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""


def _parse_keys(raw: str):
    """مفتاح في كل سطر، وبنقبل كمان الفواصل والمسافات بينهم."""
    keys = []
    for piece in re.split(r"[\s,;]+", raw or ""):
        key = piece.strip()
        if key and key not in keys:
            keys.append(key)
    return keys


def _read_keys():
    keys = _parse_keys(_read_keys_file())
    if not keys:
        legacy = _read_key_file()
        if legacy:
            keys = _parse_keys(legacy)
    return keys


def _save_keys(keys) -> None:
    KEYS_FILE.write_text("\n".join(keys) + "\n", encoding="utf-8")
    try:
        os.chmod(KEYS_FILE, 0o600)
    except OSError:
        pass
    try:
        if KEY_FILE.exists():
            KEY_FILE.unlink()   # الملف القديم بقى مش محتاجينه
    except OSError:
        pass


def _save_key_file(key: str) -> None:
    _save_keys([key])


_env_from_keys = False


def _set_env_key(key: str) -> None:
    """بنحط المفتاح في متغير البيئة، وفاكرين إننا اللي حطيناه
    عشان نعرف نشيله لو المفاتيح اتشالت من الصفحة."""
    global _env_from_keys
    if key:
        os.environ["GEMINI_API_KEY"] = key
        _env_from_keys = True
    elif _env_from_keys:
        os.environ.pop("GEMINI_API_KEY", None)
        _env_from_keys = False


def _apply_key() -> None:
    """المفتاح اللي اتحفظ من الصفحة هو الأولوية،
    ومفتاح فاضي في start.bat مايمنعش المفتاح المحفوظ جوه الأداة."""
    keys = _read_keys()
    if keys:
        _set_env_key(keys[0])
        return
    if _env_from_keys:
        _set_env_key("")
        return
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        os.environ.pop("GEMINI_API_KEY", None)


# ------------------------------------------ التحكم في البرامج المفتوحة
# الأداة الزيادة اتشالت خالص. اللي كانت بتعمله موجود جوه ويندوز نفسه:
#   - UI Automation (UIAutomationClient) بيوصل لأي عنصر جوه أي برنامج شغال:
#     زرار، بند في قائمة، خانة كتابة، تاب، لينك، أي حاجة ليها اسم.
#   - SendKeys بيدوس المفاتيح، والكتابة نفسها بتتم بالكليبورد (عشان العربي).
# مفيش حزمة تتنزّل ومفيش مكتبة بايثون زيادة: سكربت PowerShell صغير بيتكتب في
# ملف مؤقت، بيتنفذ مخفي، وبيرجّع نتيجته في ملف JSON (عشان العربي مايبوظش في
# مخرجات الكونسول)، والملف المؤقت بيتشال بعد كل مرة.
UIA_TIMEOUT = 60
UIA_PREAMBLE = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WugWin {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, int flags, IntPtr extra);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(int flags, int dx, int dy, int data, IntPtr extra);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
'@
[WugWin]::SetProcessDPIAware() | Out-Null

function Get-WugWindows {
    $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    $found = [System.Windows.Automation.AutomationElement]::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
    return @($found)
}

function Get-WugTitle($el) {
    try { return [string]$el.Current.Name } catch { return '' }
}

function Get-WugProcessName($el) {
    try {
        $p = Get-Process -Id $el.Current.ProcessId -ErrorAction SilentlyContinue
        if ($p -ne $null) { return [string]$p.ProcessName }
    } catch { }
    return ''
}

function Select-WugWindow($name) {
    $wins = @(Get-WugWindows)
    if ($wins.Count -eq 0) { return $null }
    $needles = @()
    foreach ($one in @($name)) {
        if ($one) { $needles += ([string]$one).ToLower() }
    }
    if ($needles.Count -eq 0) {
        $fg = [WugWin]::GetForegroundWindow()
        foreach ($w in $wins) {
            if ([IntPtr]$w.Current.NativeWindowHandle -eq $fg) { return $w }
        }
        return $wins[0]
    }
    $best = $null
    $bestScore = 0
    foreach ($w in $wins) {
        $title = (Get-WugTitle $w).ToLower()
        $proc = (Get-WugProcessName $w).ToLower()
        $score = 0
        foreach ($needle in $needles) {
            $s = 0
            if ($title -eq $needle -or $proc -eq $needle) { $s = 6 }
            elseif ($title.StartsWith($needle)) { $s = 5 }
            elseif ($title.Contains($needle)) { $s = 4 }
            elseif ($proc.Contains($needle)) { $s = 3 }
            elseif ($title.Length -ge 3 -and $needle.Contains($title)) { $s = 2 }
            if ($s -gt $score) { $score = $s }
        }
        if ($score -gt $bestScore) { $best = $w; $bestScore = $score }
    }
    return $best
}

function Show-WugWindow($w) {
    $h = [IntPtr]$w.Current.NativeWindowHandle
    if ($h -eq [IntPtr]::Zero) { return $false }
    if ([WugWin]::IsIconic($h)) { [WugWin]::ShowWindow($h, 9) | Out-Null }
    [WugWin]::keybd_event(0x12, 0, 0, [IntPtr]::Zero)
    [WugWin]::keybd_event(0x12, 0, 2, [IntPtr]::Zero)
    [WugWin]::SetForegroundWindow($h) | Out-Null
    [WugWin]::BringWindowToTop($h) | Out-Null
    try { $w.SetFocus() } catch { }
    Start-Sleep -Milliseconds 300
    return ([WugWin]::GetForegroundWindow() -eq $h)
}

function Find-WugControl($w, $target) {
    if (-not $target) { return $null }
    $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $target)
    $exact = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    if ($exact -ne $null) { return $exact }
    $needle = ([string]$target).ToLower()
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $best = $null
    $bestScore = 0
    $seen = 0
    foreach ($e in $all) {
        $seen++
        if ($seen -gt 8000) { break }
        $n = Get-WugTitle $e
        if (-not $n) { continue }
        $low = $n.Trim().ToLower()
        if (-not $low) { continue }
        $score = 0
        if ($low -eq $needle) { $score = 6 }
        elseif ($low.Contains($needle)) { $score = 5 }
        elseif ($low.Length -ge 3 -and $needle.Contains($low)) { $score = 2 }
        else { continue }
        try {
            if ($e.Current.IsOffscreen) { $score = $score - 3 }
            if (-not $e.Current.IsEnabled) { $score = $score - 4 }
        } catch { }
        if ($score -gt $bestScore) { $best = $e; $bestScore = $score }
    }
    return $best
}

function Invoke-WugElement($e) {
    $done = $false
    foreach ($p in @([System.Windows.Automation.InvokePattern]::Pattern, [System.Windows.Automation.TogglePattern]::Pattern, [System.Windows.Automation.SelectionItemPattern]::Pattern, [System.Windows.Automation.ExpandCollapsePattern]::Pattern)) {
        $obj = $null
        try { $obj = $e.GetCurrentPattern($p) } catch { continue }
        try {
            if ($p.ProgrammaticName -eq 'InvokePatternIdentifiers.Pattern') { $obj.Invoke(); $done = $true }
            elseif ($p.ProgrammaticName -eq 'TogglePatternIdentifiers.Pattern') { $obj.Toggle(); $done = $true }
            elseif ($p.ProgrammaticName -eq 'SelectionItemPatternIdentifiers.Pattern') { $obj.Select(); $done = $true }
            else { $obj.Expand(); $done = $true }
        } catch { $done = $false }
        if ($done) { break }
    }
    if (-not $done) {
        $r = $null
        try { $r = $e.Current.BoundingRectangle } catch { return $false }
        if ($r.Width -le 1 -or $r.Height -le 1) { return $false }
        $x = [int]($r.X + ($r.Width / 2))
        $y = [int]($r.Y + ($r.Height / 2))
        [WugWin]::SetCursorPos($x, $y) | Out-Null
        Start-Sleep -Milliseconds 100
        [WugWin]::mouse_event(0x02, 0, 0, 0, [IntPtr]::Zero)
        [WugWin]::mouse_event(0x04, 0, 0, 0, [IntPtr]::Zero)
        $done = $true
    }
    Start-Sleep -Milliseconds 250
    return $done
}

function Find-WugField($w, $target) {
    if (-not $target) {
        try { return [System.Windows.Automation.AutomationElement]::FocusedElement } catch { return $null }
    }
    $needle = ([string]$target).ToLower()
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $best = $null
    $bestScore = 0
    $seen = 0
    foreach ($e in $all) {
        $seen++
        if ($seen -gt 8000) { break }
        $ct = $null
        try { $ct = $e.Current.ControlType } catch { continue }
        $isField = ($ct -eq [System.Windows.Automation.ControlType]::Edit) -or ($ct -eq [System.Windows.Automation.ControlType]::Document) -or ($ct -eq [System.Windows.Automation.ControlType]::ComboBox)
        if (-not $isField) { continue }
        $n = (Get-WugTitle $e).Trim().ToLower()
        $score = 0
        if ($n -eq $needle) { $score = 6 }
        elseif ($n.Contains($needle)) { $score = 5 }
        elseif ($n.Length -ge 3 -and $needle.Contains($n)) { $score = 2 }
        else { continue }
        try { if ($e.Current.IsOffscreen) { $score = $score - 3 } } catch { }
        if ($score -gt $bestScore) { $best = $e; $bestScore = $score }
    }
    if ($best -eq $null) {
        try { return [System.Windows.Automation.AutomationElement]::FocusedElement } catch { return $null }
    }
    return $best
}
'''

UIA_TAIL = r'''
try {
    $json = $result | ConvertTo-Json -Compress -Depth 4
} catch {
    $json = '{"ok":false,"error":"json"}'
}
[IO.File]::WriteAllText($OutFile, $json, [Text.Encoding]::UTF8)
'''

UIA_ACTIVATE = r'''
$target = __TARGETS__
$w = Select-WugWindow $target
if ($w -eq $null) {
    $result = @{ ok = $false; error = 'no_window' }
} else {
    $title = Get-WugTitle $w
    $front = Show-WugWindow $w
    $result = @{ ok = $true; title = $title; front = [bool]$front }
}
'''

UIA_CLICK = r'''
$windowName = __WINDOWS__
$control = __CONTROL__
$w = Select-WugWindow $windowName
if ($w -eq $null) {
    $result = @{ ok = $false; error = 'no_window' }
} else {
    $title = Get-WugTitle $w
    if ($windowName) { Show-WugWindow $w | Out-Null }
    $e = Find-WugControl $w $control
    if ($e -eq $null) {
        $result = @{ ok = $false; error = 'no_control'; title = $title }
    } else {
        $name = Get-WugTitle $e
        $clicked = Invoke-WugElement $e
        if ($clicked) {
            $result = @{ ok = $true; name = $name; title = $title }
        } else {
            $result = @{ ok = $false; error = 'not_clickable'; name = $name; title = $title }
        }
    }
}
'''

UIA_FOCUS = r'''
$windowName = __WINDOWS__
$fieldName = __FIELD__
$w = Select-WugWindow $windowName
if ($w -eq $null) {
    $result = @{ ok = $false; error = 'no_window' }
} else {
    $title = Get-WugTitle $w
    if ($windowName) { Show-WugWindow $w | Out-Null }
    $e = Find-WugField $w $fieldName
    if ($e -eq $null) {
        $result = @{ ok = $false; error = 'no_field'; title = $title }
    } else {
        $name = Get-WugTitle $e
        try { $e.SetFocus() } catch { }
        Start-Sleep -Milliseconds 150
        $result = @{ ok = $true; name = $name; title = $title }
    }
}
'''

UIA_TYPE = r'''
$windowName = __WINDOWS__
$fieldName = __FIELD__
$w = Select-WugWindow $windowName
if ($w -eq $null) {
    $result = @{ ok = $false; error = 'no_window' }
} else {
    $title = Get-WugTitle $w
    if ($windowName) { Show-WugWindow $w | Out-Null }
    $e = Find-WugField $w $fieldName
    if ($e -eq $null) {
        $result = @{ ok = $false; error = 'no_field'; title = $title }
    } else {
        $name = Get-WugTitle $e
        try { $e.SetFocus() } catch { }
        Start-Sleep -Milliseconds 180
        try {
            [System.Windows.Forms.SendKeys]::SendWait('^v')
            Start-Sleep -Milliseconds 220
            $result = @{ ok = $true; name = $name; title = $title }
        } catch {
            $result = @{ ok = $false; error = 'sendkeys'; name = $name; title = $title }
        }
    }
}
'''


def _ps_literal(text: str) -> str:
    """نص PowerShell آمن: بينحط بين علامتين اقتباس واحدة، والاقتباسة بتتضاعف."""
    return "'" + (text or "").replace("'", "''") + "'"


def _ps_array(terms) -> str:
    """مصفوفة نصوص PowerShell."""
    return "@(" + ",".join(_ps_literal(term) for term in terms) + ")"


# أسماء برامج بالعربي -> الاسم اللي بيظهر في عنوان النافذة أو اسم العملية.
# (المفاتيح بعد _fast_norm: ة -> ه، أ/إ/آ -> ا)
UIA_WINDOW_ALIASES = {
    "نوت باد": ("notepad",), "المفكره": ("notepad",),
    "كروم": ("chrome",), "جوجل كروم": ("chrome",), "فايرفوكس": ("firefox",),
    "ادج": ("edge", "msedge"), "ايدج": ("edge", "msedge"),
    "الاله الحاسبه": ("calculator", "calc"), "الحاسبه": ("calculator",),
    "الرسام": ("mspaint", "paint"),
    "مستكشف الملفات": ("explorer", "file explorer"),
    "الملفات": ("explorer", "file explorer"),
    "التاسك مانجر": ("taskmgr", "task manager"),
    "الطرفيه": ("cmd", "terminal", "powershell"),
    "موجه الاوامر": ("cmd", "terminal"),
    "الاعدادات": ("settings",),
    "وورد": ("word",), "اكسل": ("excel",), "باوربوينت": ("powerpoint",),
}


def _uia_targets(name: str):
    """الاسم زي ما اتقال، وبعده الأسماء اللاتينية المعروفة لنفس البرنامج."""
    terms = []
    raw = (name or "").strip()
    if raw:
        terms.append(raw)
    key = _fast_norm(raw)
    for source in (APP_ALIASES, UIA_WINDOW_ALIASES):
        for alias in source.get(key, ()):
            if alias.lower() not in [term.lower() for term in terms]:
                terms.append(alias)
    return terms


def _uia_run(body: str, timeout: int = UIA_TIMEOUT) -> dict:
    """بتنفّذ سكربت UI Automation وترجع نتيجته كـdict.

    السكربت بيتكتب في ملف مؤقت (UTF-8 بعلامة BOM عشان العربي يتحل صح)،
    وبيتنفذ بـpowershell مخفي، والنتيجة بترجع في ملف JSON جنبه، لأن مخرجات
    الكونسول بتبوّظ العربي. أي فشل بيرجع dict فيه ok=False وسبب قصير.
    """
    if os.name != "nt":
        return {"ok": False, "error": "nowin"}
    folder = ""
    try:
        folder = tempfile.mkdtemp(prefix="wug-uia-")
        out_file = Path(folder) / "result.json"
        script_file = Path(folder) / "uia.ps1"
        script = (UIA_PREAMBLE
                  + "\n$OutFile = " + _ps_literal(str(out_file)) + "\n"
                  + "try {\n" + body + "\n} catch {\n"
                  + "  $result = @{ ok = $false; error = 'ps'; message = [string]$_.Exception.Message }\n"
                  + "}\n" + UIA_TAIL)
        script_file.write_text(script, encoding="utf-8-sig")
        process = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-STA",
             "-ExecutionPolicy", "Bypass", "-File", str(script_file)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=CREATE_NO_WINDOW)
        data = {}
        try:
            data = json.loads(out_file.read_text(encoding="utf-8-sig") or "{}")
        except Exception:
            data = {}
        if not isinstance(data, dict) or not data:
            detail = ((process.stderr or "") + (process.stdout or "")).strip()
            log("uia: no result (code %s) %s" % (process.returncode, detail[-600:]))
            data = {"ok": False, "error": "ps", "message": detail[-300:]}
        return data
    except subprocess.TimeoutExpired:
        log("uia: timed out after %ss" % timeout)
        return {"ok": False, "error": "timeout"}
    except Exception as exc:                       # noqa: BLE001
        log("uia: %s: %s" % (type(exc).__name__, exc))
        return {"ok": False, "error": "ps",
                "message": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        if folder:
            try:
                shutil.rmtree(folder, ignore_errors=True)
            except Exception:
                pass


def _uia_fail(data: dict, message: str) -> str:
    """رسالة عربي قصيرة لفشل التحكم، والتفاصيل في wug.log بس."""
    error = str((data or {}).get("error") or "")
    if error == "nowin":
        return "التحكم في البرامج بيشتغل على ويندوز بس."
    if error == "timeout":
        return "البرنامج اللي بتحاول تتحكم فيه ماردّش. جرّب تاني."
    log("uia: failed (%s) %s" % (error, str((data or {}).get("message") or "")[:300]))
    return message


def _uia_activate(name: str) -> str:
    """بتجيب نافذة برنامج شغال وتخليها قدام. بترجع الرد العربي."""
    if not name:
        return "أقدّم إيه؟ قول اسم البرنامج."
    data = _uia_run(UIA_ACTIVATE.replace("__TARGETS__", _ps_array(_uia_targets(name))))
    if data.get("ok"):
        title = str(data.get("title") or name).strip()
        log("uia: front -> %s" % title[:120])
        return "قدّمت «%s»." % title[:70]
    return _uia_fail(data, "مفيش نافذة مفتوحة اسمها «%s». اتأكد إن البرنامج فاتحه."
                     % name[:70])


def _uia_click(control: str, window: str = "") -> dict:
    """بتدوس على عنصر باسمه جوه نافذة (أو النافذة اللي قدام). بترجع النتيجة."""
    if not control:
        return {"ok": False, "error": "no_control"}
    body = (UIA_CLICK.replace("__WINDOWS__", _ps_array(_uia_targets(window)))
            .replace("__CONTROL__", _ps_literal(control)))
    return _uia_run(body)


def _uia_click_text(data: dict, control: str) -> str:
    """الرد العربي على نتيجة الدوس."""
    if data.get("ok"):
        name = str(data.get("name") or control).strip()
        title = str(data.get("title") or "").strip()
        log("uia: click %r in %r" % (name[:80], title[:80]))
        if title:
            return "دوست على «%s» في «%s»." % (name[:50], title[:50])
        return "دوست على «%s»." % name[:50]
    if str(data.get("error") or "") == "no_control":
        title = str(data.get("title") or "").strip()
        where = (" في «%s»" % title[:50]) if title else " في النافذة اللي قدام"
        return ("مفيش حاجة اسمها «%s»%s. اتأكد إن البرنامج مفتوح والاسم زي ما هو "
                "مكتوب على الزرار." % (control[:60], where))
    if str(data.get("error") or "") == "not_clickable":
        return "لقيت «%s» بس مقدرتش أدوس عليه. جرّب تقول اسمه زي ما هو مكتوب." % control[:60]
    return _uia_fail(data, "مقدرتش أدوس على «%s». جرّب تاني." % control[:60])


def _uia_focus(field: str, window: str = "") -> str:
    """بتحط الفوكس على خانة كتابة بالاسم، من غير ما تكتب حاجة."""
    data = _uia_run(UIA_FOCUS.replace("__WINDOWS__", _ps_array(_uia_targets(window)))
                    .replace("__FIELD__", _ps_literal(field)))
    if data.get("ok"):
        name = str(data.get("name") or field).strip()
        log("uia: focus %r" % name[:80])
        return "المؤشر بقى في «%s»." % (name[:60] or "خانة الكتابة")
    return _uia_fail(data, "مفيش خانة كتابة اسمها «%s» في النافذة اللي قدام."
                     % field[:60])


def _uia_type(text: str, field: str = "", window: str = "") -> str:
    """بتكتب نص في خانة (أو في الخانة اللي المؤشر واقف عليها) بالكليبورد."""
    if os.name != "nt":
        return "التحكم في البرامج بيشتغل على ويندوز بس."
    if not text:
        return "أكتب إيه؟"
    saved = _clipboard_get_text()
    if not _clipboard_set_text(text):
        return "مش قادر أستخدم الكليبورد عشان أكتب."
    try:
        data = _uia_run(UIA_TYPE.replace("__WINDOWS__", _ps_array(_uia_targets(window)))
                        .replace("__FIELD__", _ps_literal(field)))
    finally:
        if saved is not None:
            time.sleep(CLIPBOARD_RESTORE_DELAY)
            _clipboard_set_text(saved)
    if data.get("ok"):
        name = str(data.get("name") or "").strip()
        log("uia: typed %d chars into %r" % (len(text), name[:60]))
        if name:
            return "كتبت في «%s»." % name[:50]
        return "كتبت النص."
    if str(data.get("error") or "") == "no_field":
        return "مفيش خانة كتابة في النافذة اللي قدام. دوس على الخانة الأول وبعدين قول «اكتب …»."
    return _uia_fail(data, "مقدرتش أكتب في البرنامج ده. جرّب تاني.")


# أوامر التحكم في البرامج بالعربي: «قدّم واتساب»، «دوس على زرار إرسال»،
# «اكتب في خانة البحث: القاهرة». كل الكلام بعد الفعل بيتاخد زي ما هو.
UIA_TYPE_VERBS = ("اكتب", "كتب", "اكتبلي", "كتبلي", "اكتبلنا")
UIA_CLICK_VERBS = ("دوس", "اضغط", "كليك", "كلك", "دوسلي")
UIA_FRONT_VERBS = ("قدم", "فعل")
UIA_FRONT_HOLD = ("خلي", "خلى", "رجع", "جيب", "جيبلي")
UIA_WINDOW_WORDS = ("برنامج", "تطبيق", "نافذه", "البرنامج", "التطبيق", "النافذه",
                    "ابليكيشن", "ابلكيشن", "الابليكيشن")
UIA_CLICK_KINDS = ("زرار", "زر", "قايمه", "منيو", "لينك", "تاب", "خيار", "ايقونه",
                   "بند", "الزرار", "القايمه", "المنيو", "اللينك")
UIA_FIELD_WORDS = ("البحث", "بحث", "الاسم", "اسم", "الايميل", "ايميل", "الرساله",
                   "رساله", "الوصف", "وصف", "الرقم", "رقم", "الكلمه", "كلمه",
                   "الرابط", "رابط", "التعليق", "تعليق", "المحادثه", "محادثه",
                   "الخانه", "خانه", "المربع", "مربع", "الباسورد", "باسورد")
UIA_TAIL_NOISE = ("لو", "سمحت", "من", "فضلك", "بليز", "ممكن", "بسرعه", "دلوقتي",
                  "حالا", "كده", "شويه", "بس", "بقى", "يا", "اسطي", "عم", "باشا")
UIA_FIELD_PREFIX = ("في", "فى", "جوه", "داخل", "على", "علي", "لي", "ليا",
                    "خانه", "الخانه")


def _uia_pairs(text: str):
    """كل كلمة زي ما اتقالت، وجنبها نفس الكلمة بعد التوحيد."""
    pairs = []
    for word in (text or "").split():
        pairs.append((word, _fast_norm(word).strip("،,.؟?!:؛")))
    while len(pairs) > 1 and pairs[-1][1] in UIA_TAIL_NOISE:
        pairs = pairs[:-1]
    return pairs


def _uia_field_name(text: str) -> str:
    """اسم الخانة من غير «في/خانة/لي» اللي قبله."""
    keep = []
    for word in (text or "").split():
        norm = _fast_norm(word).strip("،,.؟?!:؛")
        if not keep and norm in UIA_FIELD_PREFIX:
            continue
        keep.append(word)
    return " ".join(keep).strip()


def _uia_command(text: str):
    """أوامر التحكم في البرامج. بترجع الرد، أو None لو الجملة مش من النوع ده."""
    pairs = _uia_pairs(text)
    if not pairs:
        return None
    head = pairs[0][1]
    rest = pairs[1:]

    # --- اكتب نص (في خانة)
    if head in UIA_TYPE_VERBS:
        if rest and rest[0][1] in ("لي", "ليا", "لنا"):
            rest = rest[1:]
        if not rest:
            return "أكتب إيه؟"
        joined = " ".join(word for word, _ in rest)
        field = ""
        body = joined
        if ":" in joined or "：" in joined:
            sep = ":" if ":" in joined else "："
            left, right = joined.split(sep, 1)
            field = _uia_field_name(left)
            body = right.strip()
        elif rest[0][1] in ("في", "فى", "جوه", "داخل", "على", "علي"):
            after = rest[1:]
            if after and after[0][1] in ("خانه", "الخانه"):
                after = after[1:]
            if after and after[0][1] in UIA_FIELD_WORDS:
                field = after[0][0]
                body = " ".join(word for word, _ in after[1:])
            else:
                body = " ".join(word for word, _ in after)
        if not body:
            if field:
                return _uia_focus(field)
            return "أكتب إيه؟"
        return _uia_type(body, field)

    # --- دوس على زرار/بند/قائمة
    if head in UIA_CLICK_VERBS:
        after = rest
        if after and after[0][1] in ("لي", "ليا"):
            after = after[1:]
        while after and after[0][1] in ("على", "علي", "في", "فى", "جوه", "داخل"):
            after = after[1:]
        if after and after[0][1] in UIA_CLICK_KINDS:
            after = after[1:]
        control = " ".join(word for word, _ in after).strip()
        if not control:
            return "أدوس على إيه؟ قول اسم الزرار أو البند."
        data = _uia_click(control)
        # «دوس على زرار إرسال في واتساب»: لو ملقاش الاسم كله، بنقسمه
        if (not data.get("ok") and str(data.get("error") or "") == "no_control"):
            for sep in (" في ", " فى ", " جوه "):
                if sep in control:
                    part, window = control.rsplit(sep, 1)
                    retry = _uia_click(part.strip(), window.strip())
                    if retry.get("ok"):
                        data = retry
                    break
        return _uia_click_text(data, control)

    # --- قدّم برنامج (خليه قدام)
    if head in UIA_FRONT_VERBS:
        after = rest
        if after and after[0][1] in ("لي", "ليا"):
            after = after[1:]
        while after and after[0][1] in UIA_WINDOW_WORDS:
            after = after[1:]
        return _uia_activate(" ".join(word for word, _ in after).strip())

    # --- خلي/جيب/رجّع … قدام
    if (head in UIA_FRONT_HOLD and len(pairs) >= 3
            and pairs[-1][1] in ("قدام", "قبل", "القدام")):
        after = rest
        if after and after[0][1] in ("لي", "ليا"):
            after = after[1:]
        while after and after[0][1] in UIA_WINDOW_WORDS:
            after = after[1:]
        after = after[:-1]                     # نشيل «قدام»
        return _uia_activate(" ".join(word for word, _ in after).strip())

    return None


# ------------------------------------------------ تعطيل مايكروسوفت إيدج
# إيدج جزء من ويندوز ومش بيتشال، فبنمنع إنه يفتح خالص:
#   1) مدخل في Image File Execution Options بيحوّل أي محاولة لتشغيل msedge.exe
#      لسكربت صغير بيقول جملة عربي ويفتح المتصفح التاني.
#   2) بنشيل اختصاراته من سطح المكتب وقائمة ابدأ وشريط المهام (مع نسخة احتياطية).
#   3) بنوقف خدمات تحديث إيدج عشان مايصلّحش نفسه.
# مفيش أي ملف من ملفات إيدج بيتلمس، وWebView2 مابيتأثرش (المنع على msedge.exe بس).
EDGE_DIRNAME = "windows-use-edge-block"
EDGE_IFEO = (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
             r"\msedge.exe")
EDGE_SERVICES = ("edgeupdate", "edgeupdatem", "MicrosoftEdgeElevationService")
_edge_lock = threading.Lock()
_edge_cache = {"at": 0.0, "data": {}}

# السكربت اللي بيتنفذ بدل إيدج. WSH بيقرا UTF-16، فبينكتب بيه عشان العربي يبان.
_EDGE_VBS = r'''Option Explicit
' windows-use: بيتنفذ بدل إيدج لما حد يحاول يفتحه
Dim shell, fso, paths, i, chrome, prog, url, msg
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
On Error Resume Next
msg = "مايكروسوفت إيدج متوقف على الجهاز ده." & vbCrLf & _
      "هفتحلك المتصفح التاني."
shell.Popup msg, 4, "windows-use", 64
url = "https://www.google.com/"
chrome = ""
paths = Array( _
  shell.ExpandEnvironmentStrings("%ProgramFiles%") & "\Google\Chrome\Application\chrome.exe", _
  shell.ExpandEnvironmentStrings("%ProgramFiles(x86)%") & "\Google\Chrome\Application\chrome.exe", _
  shell.ExpandEnvironmentStrings("%LocalAppData%") & "\Google\Chrome\Application\chrome.exe")
For i = 0 To UBound(paths)
  If fso.FileExists(paths(i)) Then
    chrome = paths(i)
  End If
Next
prog = ""
prog = shell.RegRead("HKCU\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice\ProgId")
If InStr(LCase(prog), "edge") > 0 Then
  If chrome <> "" Then
    shell.Run """" & chrome & """ """ & url & """", 1, False
  Else
    shell.Popup "مفيش متصفح تاني متثبت. نزّل كروم أو فايرفوكس الأول.", 8, "windows-use", 48
  End If
Else
  shell.Run url, 1, False
End If
'''

# الشغل اللي محتاج أدمِن: بيتنفذ في نافذة موافقة واحدة، وبيكتب نتيجته في ملف.
_EDGE_PS1 = r'''param([string]$Action = "block")
$ErrorActionPreference = "Continue"
$root = Join-Path $env:LOCALAPPDATA "windows-use-edge-block"
$result = Join-Path $root "result.json"
$logPath = Join-Path $root "edge.log"
$manifestPath = Join-Path $root "manifest.json"
$backupDir = Join-Path $root "backup"
$ifeo = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\msedge.exe"
$vbs = Join-Path $root "edge_block.vbs"
$services = @("edgeupdate", "edgeupdatem", "MicrosoftEdgeElevationService")

New-Item -ItemType Directory -Force -Path $root | Out-Null

function Say([string]$text) {
  try { Add-Content -Path $logPath -Value ((Get-Date -Format "HH:mm:ss") + "  " + $text) -Encoding UTF8 } catch {}
}

function Finish([bool]$ok, [string]$message) {
  $payload = @{ ok = $ok; message = $message } | ConvertTo-Json -Compress
  try { Set-Content -Path $result -Value $payload -Encoding UTF8 } catch {}
  Say ("done: " + $message)
  exit 0
}

function Get-EdgeShortcuts {
  $found = @()
  $folders = @(
    (Join-Path $env:USERPROFILE "Desktop"),
    (Join-Path $env:PUBLIC "Desktop"),
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"),
    (Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs"),
    (Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar")
  )
  $wsh = New-Object -ComObject WScript.Shell
  foreach ($folder in $folders) {
    if (-not (Test-Path -LiteralPath $folder)) { continue }
    $files = @()
    try { $files = Get-ChildItem -LiteralPath $folder -Filter *.lnk -Recurse -ErrorAction SilentlyContinue } catch { $files = @() }
    foreach ($file in $files) {
      $target = ""
      try { $target = $wsh.CreateShortcut($file.FullName).TargetPath } catch { $target = "" }
      if ($target) {
        if ($target.ToLower().EndsWith("msedge.exe")) {
          if ($found -notcontains $file.FullName) { $found += $file.FullName }
          continue
        }
      }
      if ($file.Name -like "*Edge*") {
        if ($found -notcontains $file.FullName) { $found += $file.FullName }
      }
    }
  }
  return $found
}

function Restart-Taskbar {
  $auto = 1
  try {
    $value = (Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" -Name AutoRestartShell -ErrorAction SilentlyContinue).AutoRestartShell
    if ($value -ne $null) { $auto = [int]$value }
  } catch { $auto = 1 }
  if ($auto -eq 1) {
    try { Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue; Say "اتعمل ترتيب لشريط المهام" } catch {}
  }
}

trap { Finish $false ("حصل خطأ: " + $_.Exception.Message) }

if ($Action -eq "block") {
  Say "بدء تعطيل إيدج"
  $manifest = @{ ifeo_existed = $false; ifeo_debugger = ""; services = @{}; shortcuts = @() }

  if (Test-Path $ifeo) {
    $manifest.ifeo_existed = $true
    try { $manifest.ifeo_debugger = [string](Get-ItemProperty -Path $ifeo -Name Debugger -ErrorAction SilentlyContinue).Debugger } catch {}
  } else {
    New-Item -Path $ifeo -Force | Out-Null
  }
  $wscript = Join-Path $env:SystemRoot "System32\wscript.exe"
  Set-ItemProperty -Path $ifeo -Name Debugger -Value ('"' + $wscript + '" "' + $vbs + '"') -Type String
  Say "اتقفل تشغيل msedge.exe"

  foreach ($name in $services) {
    $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
    if (-not (Test-Path $key)) { continue }
    try {
      $start = (Get-ItemProperty -Path $key -Name Start -ErrorAction SilentlyContinue).Start
      if ($start -ne $null) { $manifest.services[$name] = [int]$start }
    } catch {}
    try { Stop-Service -Name $name -Force -ErrorAction SilentlyContinue } catch {}
    try { Set-ItemProperty -Path $key -Name Start -Value 4 -Type DWord } catch {}
    Say ("اتوقف خدمة " + $name)
  }

  New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
  $index = 0
  $pins = $false
  foreach ($path in (Get-EdgeShortcuts)) {
    $index = $index + 1
    $target = Join-Path $backupDir ("" + $index + "-" + (Split-Path -Leaf $path))
    try {
      Move-Item -LiteralPath $path -Destination $target -Force
      $manifest.shortcuts += @{ from = $path; to = $target }
      if ($path -like "*User Pinned*") { $pins = $true }
      Say ("اتشال اختصار: " + $path)
    } catch { Say ("مقدرتش أشيل: " + $path) }
  }
  $manifest | ConvertTo-Json -Depth 6 | Set-Content -Path $manifestPath -Encoding UTF8
  if ($pins) { Restart-Taskbar }
  Finish $true "إيدج اتوقف. أي لينك هيفتح في المتصفح التاني، والرجوع بكلمة واحدة."
}
else {
  Say "بدء رجوع إيدج"
  $manifest = $null
  if (Test-Path $manifestPath) {
    try { $manifest = Get-Content -Path $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $manifest = $null }
  }

  if (Test-Path $ifeo) {
    $previous = ""
    if ($manifest -and $manifest.ifeo_existed) { $previous = [string]$manifest.ifeo_debugger }
    if ($previous) {
      Set-ItemProperty -Path $ifeo -Name Debugger -Value $previous -Type String
    } else {
      Remove-ItemProperty -Path $ifeo -Name Debugger -ErrorAction SilentlyContinue
      if (-not ($manifest -and $manifest.ifeo_existed)) {
        Remove-Item -Path $ifeo -Recurse -Force -ErrorAction SilentlyContinue
      }
    }
  }
  Say "اتفك منع تشغيل msedge.exe"

  foreach ($name in $services) {
    $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
    if (-not (Test-Path $key)) { continue }
    $start = 3
    if ($name -eq "edgeupdate") { $start = 2 }
    try {
      if ($manifest -and $manifest.services) {
        $names = @($manifest.services.PSObject.Properties.Name)
        if ($names -contains $name) { $start = [int]$manifest.services.$name }
      }
    } catch {}
    try { Set-ItemProperty -Path $key -Name Start -Value $start -Type DWord } catch {}
    try { Start-Service -Name $name -ErrorAction SilentlyContinue } catch {}
    Say ("رجع خدمة " + $name)
  }

  $pins = $false
  if ($manifest -and $manifest.shortcuts) {
    foreach ($row in $manifest.shortcuts) {
      try {
        if (Test-Path -LiteralPath $row.to) {
          $parent = Split-Path -Parent $row.from
          if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
          Move-Item -LiteralPath $row.to -Destination $row.from -Force
          if ($row.from -like "*User Pinned*") { $pins = $true }
          Say ("رجع اختصار: " + $row.from)
        }
      } catch { Say ("مقدرتش أرجّع: " + $row.from) }
    }
  }
  try { Remove-Item -LiteralPath $manifestPath -Force -ErrorAction SilentlyContinue } catch {}
  if ($pins) { Restart-Taskbar }
  Finish $true "إيدج رجع زي ما كان."
}
'''


def _edge_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / EDGE_DIRNAME
    return BASE_DIR / EDGE_DIRNAME


def _edge_write_scripts():
    """بيكتب سكربت المنع والسكربت اللي محتاج أدمِن، ويرجع مساراتهم."""
    folder = _edge_dir()
    folder.mkdir(parents=True, exist_ok=True)
    vbs = folder / "edge_block.vbs"
    ps1 = folder / "edge.ps1"
    vbs.write_bytes(_EDGE_VBS.encode("utf-16"))     # WSH بيقرا UTF-16 بالـBOM
    ps1.write_bytes(_EDGE_PS1.encode("utf-8-sig"))  # PowerShell محتاج BOM للعربي
    return ps1, vbs


def _edge_registry_status(force: bool = False) -> dict:
    """حالة إيدج على الجهاز، من غير ما نطلب أدمِن (قراءة بس)."""
    now = time.time()
    if not force and _edge_cache["at"] and now - _edge_cache["at"] < 5:
        return dict(_edge_cache["data"])
    data = {"known": False, "blocked": False, "debugger": "", "disabled": 0}
    if os.name == "nt":
        try:
            import winreg

            data["known"] = True
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, EDGE_IFEO) as key:
                    value, _kind = winreg.QueryValueEx(key, "Debugger")
                    data["debugger"] = str(value or "")
            except Exception:                      # noqa: BLE001
                data["debugger"] = ""
            data["blocked"] = "edge_block.vbs" in data["debugger"].lower()
            disabled = 0
            for name in EDGE_SERVICES:
                try:
                    with winreg.OpenKey(
                            winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\%s" % name) as key:
                        start, _kind = winreg.QueryValueEx(key, "Start")
                        if int(start) == 4:
                            disabled += 1
                except Exception:                  # noqa: BLE001
                    continue
            data["disabled"] = disabled
        except Exception as exc:                   # noqa: BLE001
            log("edge: status check failed (%s)" % type(exc).__name__)
    _edge_cache["at"] = now
    _edge_cache["data"] = dict(data)
    return data


def _edge_say(line: str) -> None:
    line = (line or "").strip()
    if not line:
        return
    with _lock:
        edge = _state.setdefault("edge", {})
        lines = edge.setdefault("lines", [])
        lines.append(line)
        del lines[:-8]
    log("edge: " + line)


def _edge_finish(ok: bool, message: str) -> None:
    status = _edge_registry_status(force=True)
    with _lock:
        edge = _state.setdefault("edge", {})
        edge.update(running=False, ok=bool(ok), message=(message or ""),
                    blocked=bool(status.get("blocked")),
                    disabled=int(status.get("disabled") or 0), action="")
    log("edge: finished ok=%s %s" % (ok, (message or "")[:200]))


def _edge_log_tail(path: Path, seen: int) -> int:
    """بينقل سطور سكربت الأدمِن للصفحة أول بأول."""
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return seen
    for line in lines[seen:]:
        line = line.strip()
        if line:
            _edge_say(line)
    return len(lines)


def _edge_run(action: str) -> None:
    """بيشغّل سكربت الأدمِن وينتظر نتيجته."""
    folder = _edge_dir()
    result_file = folder / "result.json"
    log_file = folder / "edge.log"
    try:
        if os.name != "nt":
            _edge_finish(False, "ده بيشتغل على ويندوز بس.")
            return
        try:
            _edge_write_scripts()
        except Exception as exc:                   # noqa: BLE001
            _edge_finish(False, "مقدرتش أجهّز ملفات الشغل (%s)." % type(exc).__name__)
            return
        for stale in (result_file, log_file):
            try:
                stale.unlink()
            except OSError:
                pass
        _edge_say("هتطلعلك نافذة موافقة (أدمِن). دوس «نعم».")
        command = (
            "Start-Process -FilePath 'powershell' -Verb RunAs -ArgumentList "
            "'-NoProfile','-ExecutionPolicy','Bypass','-File','%s','-Action','%s'"
            % (str(folder / "edge.ps1"), action))
        try:
            started = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-Command", command],
                capture_output=True, text=True, timeout=120, encoding="utf-8",
                errors="replace", creationflags=CREATE_NO_WINDOW)
        except Exception as exc:                   # noqa: BLE001
            _edge_finish(False, "مقدرتش أفتح نافذة الأدمِن (%s)." % type(exc).__name__)
            return
        output = ((started.stdout or "") + (started.stderr or "")).strip()
        if output:
            log("edge: launcher said %s" % output[:300])
        if "cancel" in output.lower() or "1223" in output:
            _edge_finish(False, "اتلغت العملية: لازم توافق على نافذة الأدمِن عشان الحاجة دي تتغير.")
            return
        seen = 0
        deadline = time.time() + 180
        while time.time() < deadline:
            seen = _edge_log_tail(log_file, seen)
            if result_file.exists():
                try:
                    payload = json.loads(result_file.read_text(encoding="utf-8-sig") or "{}")
                except Exception:                  # noqa: BLE001
                    payload = {}
                _edge_finish(bool(payload.get("ok")), str(payload.get("message") or ""))
                return
            time.sleep(0.4)
        _edge_finish(False, "العملية خدت وقت أطول من المتوقع. جرّب تاني.")
    except Exception as exc:                       # noqa: BLE001
        log("edge: run failed - %s: %s" % (type(exc).__name__, exc))
        _edge_finish(False, "حصلت مشكلة ومقدرتش أكمّل (%s)." % type(exc).__name__)


def _edge_start(action: str) -> bool:
    """بيبدأ التعطيل أو الرجوع في الخلفية. False لو فيه عملية شغالة."""
    action = "unblock" if action == "unblock" else "block"
    with _edge_lock:
        if (_state.get("edge") or {}).get("running"):
            return False
        _state["edge"] = {"running": True, "action": action, "message": "",
                          "lines": [], "ok": None, "started_at": time.time()}
    threading.Thread(target=_edge_run, args=(action,), daemon=True).start()
    return True


def check_setup():
    """بترجع (خطأ يمنع الشغل، محتاج مفتاح؟، تحذير مش بيمنع).

    مفيش أي حزمة تتثبت ومفيش أي أداة زيادة، فمفيش حاجة تمنع الشغل هنا.
    الأوامر بتشتغل من غير مفتاح ومن غير نت؛ المفتاح للصوت بس (ومقفول دلوقتي).
    """
    with _lock:
        _state["tool_missing"] = False
    try:
        _apply_key()
    except Exception as exc:                       # noqa: BLE001
        log("key setup failed: %s: %s" % (type(exc).__name__, exc))
    return "", False, ""


def snapshot() -> dict:
    with _lock:
        data = dict(_state)
        wake = dict(data.get("wake") or {})
        wake["lines"] = list(wake.get("lines") or [])
        data["wake"] = wake
        data["runs"] = list(data.get("runs") or [])
    started = data.get("started_at")
    finished = data.get("finished_at")
    if data["status"] == "running" and started:
        elapsed = time.time() - started
    elif started and finished:
        elapsed = finished - started
    else:
        elapsed = 0
    data["elapsed"] = int(elapsed)
    data["fatal"] = str(_state.get("fatal") or "")
    check = _voice_check_cache.get("data")
    if check:
        data["voice_check"] = check
    data["tool_missing"] = bool(_state.get("tool_missing"))
    data["listen"] = dict(_state.get("listen") or {})
    data["hotkey_error"] = str(_state.get("hotkey_error") or "")
    data["voice"] = bool(VOICE)
    edge = dict(_state.get("edge") or {})
    status = _edge_registry_status()
    edge.update(blocked=bool(status.get("blocked")),
                disabled=int(status.get("disabled") or 0),
                known=bool(status.get("known")))
    edge.setdefault("running", False)
    edge.setdefault("message", "")
    edge.setdefault("lines", [])
    data["edge"] = edge
    data["windows"] = os.name == "nt"
    return data


_batch_stop = threading.Event()
# فحص المكتبات والمفتاح بيشتغل في الخلفية بعد ما الصفحة تفتح، والعلامة دي
# بتخلّي الصفحة تعرف إنه لسه شغال (بتظهر "بجهّز…").
_setup_done = threading.Event()


def _prepare_setup() -> None:
    """فحص المكتبات والمفتاح، في الخلفية، من غير ما يعطّل فتح الصفحة."""
    try:
        _refresh_key_state()
    except Exception as exc:                       # noqa: BLE001
        log("setup check failed: %s: %s" % (type(exc).__name__, exc))
    finally:
        with _lock:
            _state["preparing"] = False
        _setup_done.set()


def _parse_batch(text: str):
    """بترجع (قائمة المهام، رسالة خطأ). السطور الفاضية بتتخطى."""
    tasks = [line.strip() for line in (text or "").splitlines()]
    tasks = [line for line in tasks if line]
    if not tasks:
        return [], "اكتب مهمة واحدة على الأقل، كل مهمة في سطر."
    if len(tasks) > MAX_BATCH:
        return [], "الحد الأقصى %d مهمة في المرة. قسّمها على أكتر من قائمة." % MAX_BATCH
    for number, task in enumerate(tasks, start=1):
        if len(task) > MAX_TASK_CHARS:
            return [], "السطر رقم %d طويل أوي، قسّمه على أكتر من سطر." % number
    return tasks, ""


def start_batch(tasks) -> bool:
    """بتبدأ قائمة مهام بالترتيب. بترجع False لو فيه حاجة شغالة بالفعل."""
    with _lock:
        if _state["status"] == "running" or _state["batch_active"]:
            return False
        _state.update(batch_active=True, batch_total=len(tasks), batch_index=0,
                      batch_stopped=False)
    _batch_stop.clear()
    threading.Thread(target=_run_batch, args=(list(tasks),), daemon=True).start()
    return True


def _run_batch(tasks) -> None:
    """بتنفذ المهام واحدة ورا التانية، بنفس مسار المهمة العادية.

    كل مهمة بتسيب نتيجتها في الحالة زي أي مهمة، فالصفحة بتحط لها كارت لوحده.
    مهمة تفشل مش بتوقف القائمة: بتتسجل في wug.log ونكمل اللي بعدها.
    """
    total = len(tasks)
    log("batch started: %d tasks" % total)
    for index, task in enumerate(tasks, start=1):
        if _batch_stop.is_set():
            break
        with _lock:
            _cancel["event"].clear()
            gen = _cancel["gen"]
            _state.update(status="running", task=task, started_at=time.time(),
                          finished_at=None, answer="", error="", detail="",
                          batch_index=index)
        log("batch task %d/%d: %s" % (index, total, task[:120].replace("\n", " ")))
        _run_task(task, RUN_MODE, RUN_MODEL, THINKING, gen)
        with _lock:
            failed = _state["status"] == "error"
            error = _state.get("error") or ""
        if failed:
            log("batch task %d/%d failed: %s | %s" % (index, total, task[:300], error[:300]))
    stopped = _batch_stop.is_set()
    with _lock:
        _state["batch_active"] = False
        _state["batch_stopped"] = stopped
        done = _state.get("batch_index") or 0
    log("batch finished after %d/%d tasks%s" % (done, total, " (stopped)" if stopped else ""))


VOICE_PROMPT = (
    "التسجيل ده من مايك، وبيبدأ بكلمة التنبيه «{phrase}». "
    "اكتب اللي بعدها بس: طلب المستخدم زي ما قاله بالحرف، بالمصري، "
    "في سطر واحد، من غير شرح ومن غير علامات ترقيم زايدة. "
    "لو اللي بعد كلمة التنبيه مش كلام مفهوم اكتب كلمة واحدة: فاضي"
)


def _audio_parts(audio: bytes):
    """أشكال الجزء اللي بنبعت بيه الصوت، من الأحدث للأقدم.

    إصدارات google-genai بتختلف في توقيع Part.from_bytes، فبنجرب الأول، ولو
    رفض نجرب الشكل القديم (dict) بدل ما التحويل يفشل من غير سبب واضح.
    """
    parts = []
    try:
        from google.genai import types

        parts.append(types.Part.from_bytes(data=audio, mime_type="audio/wav"))
    except Exception as exc:                       # noqa: BLE001
        log("voice: Part.from_bytes unavailable (%s)" % type(exc).__name__)
    parts.append({"inline_data": {"mime_type": "audio/wav", "data": audio}})
    return parts


def _transcribe(audio: bytes) -> str:
    """بيحوّل التسجيل لنص بالمصري بموديل Gemini. بيرجع '' لو مفهمش."""
    keys = _read_keys()
    if not keys:
        return ""
    for key in keys:
        for model in _model_chain(RUN_MODEL):
            response = None
            last_error = ""
            for part in _audio_parts(audio):
                try:
                    from google import genai

                    client = genai.Client(api_key=key)
                    response = client.models.generate_content(
                        model=model,
                        contents=[part,
                                  VOICE_PROMPT.replace("{phrase}", WAKE_PHRASE)])
                    break
                except Exception as exc:
                    last_error = "%s: %s" % (type(exc).__name__, exc)
                    log("voice transcription failed on %s (%s)" % (model, last_error[:200]))
                    continue
            if response is None:
                if _is_quota_error(last_error) or _is_model_error(last_error):
                    continue
                return ""
            text = (getattr(response, "text", "") or "").strip()
            text = " ".join(text.split())
            if text.strip(" .،") in ("فاضي", "فاضيه", ""):
                return ""
            return text
    return ""


def _run_voice(audio: bytes, vosk_text: str, gen=None) -> None:
    """التسجيل: تجربة سريعة على نص الموديل الصغير، وبعدها موديل أكبر."""
    if gen is None:
        gen = _cancel["gen"]
    heard = (vosk_text or "").strip()
    if heard:
        fast_answer = _fast_command(heard)
        if fast_answer is not None:
            log("voice fast path: %r -> %s" % (heard[:80], fast_answer[:120]))
            _finish_run(fast_answer, "", "", gen, heard)
            return
    with _lock:
        _state["slow"] = "بحوّل اللي قلته لنص…"
    text = _transcribe(audio)
    with _lock:
        _state["slow"] = ""
    if not text:
        # نص الموديل الصغير مابيتنفذش أبدًا: كان بيطلع كلام ملهوش معنى
        # (زي «آش طاح بيرواتها») والمهمة كانت بتتنفذ عليه.
        log("voice: transcription failed, nothing will run")
        _finish_run("مسمعتش كلام واضح، جرّب تاني.", "", "", gen, "")
        return
    log("voice: audio %.1fs, %d bytes -> heard: %s"
        % (max(0.0, (len(audio) - 44) / 32000.0), len(audio), text[:160]))
    _run_task(text, RUN_MODE, RUN_MODEL, THINKING, gen, heard=text)


def start_voice(audio: bytes, vosk_text: str = "") -> bool:
    """بتستقبل تسجيل من المستمع وتبدأ مهمة منه. False لو فيه حاجة شغالة."""
    with _lock:
        if _state["status"] == "running" or _state["batch_active"]:
            return False
        _cancel["event"].clear()
        gen = _cancel["gen"]
        _state.update(
            status="running",
            task=(vosk_text or "🎤").strip() or "🎤",
            mode=RUN_MODE,
            model=RUN_MODEL,
            started_at=time.time(),
            finished_at=None,
            answer="",
            error="",
            detail="",
            heard="",
        )
    log("voice task started: %s" % (vosk_text or "")[:120])
    threading.Thread(target=_run_voice, args=(audio, vosk_text, gen), daemon=True).start()
    return True


def start_task(task: str, level: str = "") -> bool:
    """بتبدأ مهمة واحدة. البارامتر level متساب بس عشان الصفحات القديمة اللي
    لسه بتبعته، ومش بيغيّر حاجة: الإعداد ثابت لكل المهام."""
    mode, model, thinking = RUN_MODE, RUN_MODEL, THINKING
    with _lock:
        if _state["status"] == "running" or _state["batch_active"]:
            return False
        _cancel["event"].clear()
        gen = _cancel["gen"]
        _state.update(
            status="running",
            task=task,
            mode=mode,
            model=model,
            started_at=time.time(),
            finished_at=None,
            answer="",
            error="",
            detail="",
        )
    log("task started (%s/%s): %s" % (mode, model, task[:120].replace("\n", " ")))
    threading.Thread(target=_run_task, args=(task, mode, model, thinking, gen),
                     daemon=True).start()
    return True


def _is_model_error(message: str) -> bool:
    """أخطاء من نوع الموديل مش موجود على المفتاح، مش أخطاء مهام."""
    text = (message or "").lower()
    if "model" not in text:
        return False
    hints = ("404", "not_found", "not found", "no longer available",
             "does not exist", "unknown", "invalid", "not supported", "not available")
    return any(hint in text for hint in hints)


QUOTA_RAW = (
    "خلصت حصة النهارده على الموديلات المتاحة، وبترجع %s.\n"
    "لو مستعجل: فعّل الدفع على مفتاحك من Google AI Studio، أو حط مفتاح تاني."
)


def _is_quota_error(message: str) -> bool:
    """أخطاء الحصة والحد اليومي، مش أخطاء مهام."""
    text = (message or "").lower()
    if not text:
        return False
    hints = ("429", "resource_exhausted", "quota", "rate limit", "rate-limit",
             "ratelimit", "too many requests", "exceeded your current quota")
    return any(hint in text for hint in hints)


def _quota_wait_text(message: str) -> str:
    """بنحاول نطلع وقت رجوع الحصة من نص الخطأ، ولو مش واضح بنقول كلام عام."""
    text = message or ""
    match = re.search(r'retrydelay"?\s*:\s*"?(\d+(?:\.\d+)?)s', text, re.IGNORECASE)
    seconds = None
    if match:
        seconds = float(match.group(1))
    else:
        match = re.search(r'retry in\s+(\d+(?:\.\d+)?)\s*(h|m|s)', text, re.IGNORECASE)
        if match:
            value = float(match.group(1))
            unit = match.group(2).lower()
            seconds = value * 3600 if unit == "h" else (value * 60 if unit == "m" else value)
    if seconds is None:
        return "بعد شوية ساعات"
    hours = max(1, int(round(seconds / 3600.0)))
    if hours == 1:
        return "بعد حوالي ساعة"
    if hours <= 10:
        return "بعد حوالي %d ساعات" % hours
    return "بعد حوالي %d ساعة" % hours


def _quota_message(message: str) -> str:
    return QUOTA_RAW % _quota_wait_text(message)


def _model_chain(model: str):
    """موديل المستوى الأول، وبعده موديلات المستويات التانية."""
    chain = [model]
    for candidate in (MODEL, STRONG_MODEL):
        if candidate not in chain:
            chain.append(candidate)
    return chain


def _is_thinking_error(message: str) -> bool:
    """لو الموديل رفض إعداد التفكير (موديل أقدم مش بيعرفه مثلًا)."""
    text = (message or "").lower()
    if "thinking" not in text:
        return False
    hints = ("400", "invalid", "unsupported", "not supported", "unknown",
             "failed_precondition", "cannot")
    return any(hint in text for hint in hints)


# ------------------------------------------------ أوامر سريعة (من غير موديل خالص)
# الأوامر اللي تحت بتتنفذ في البرنامج نفسه في أقل من ثانية: مفيش نداء للموديل،
# ومفيش لوب، ومفيش سكرين شوت. أي كلام مش موجود هنا بيكمل للموديل زي الأول.
#
# عايز تضيف موقع أو برنامج؟ زوّد سطر في FAST_SITES أو FAST_APPS بنفس الشكل:
#   ("الاسم اللي بتقوله", "الاسم اللي هيظهر في الرد", "الموقع أو أمر التشغيل")
# والاسم بيتطابق حتى لو فيه "ال" أو اختلاف في الهمزة والتاء المربوطة.
FAST_SITES = (
    ("تيك توك", "تيك توك", "https://www.tiktok.com/"),
    ("تيكتوك", "تيك توك", "https://www.tiktok.com/"),
    ("يوتيوب", "يوتيوب", "https://www.youtube.com/"),
    ("يوتيوب", "يوتيوب", "https://www.youtube.com/"),
    ("جوجل", "جوجل", "https://www.google.com/"),
    ("فيسبوك", "فيسبوك", "https://www.facebook.com/"),
    ("انستجرام", "إنستجرام", "https://www.instagram.com/"),
    ("انستقرام", "إنستجرام", "https://www.instagram.com/"),
    ("واتساب", "واتساب ويب", "https://web.whatsapp.com/"),
    ("تويتر", "تويتر", "https://x.com/"),
    ("جيميل", "جيميل", "https://mail.google.com/"),
    ("جوجل ماب", "جوجل ماب", "https://maps.google.com/"),
    ("جوجل مابس", "جوجل ماب", "https://maps.google.com/"),
    ("خرايط", "جوجل ماب", "https://maps.google.com/"),
    ("ماب", "جوجل ماب", "https://maps.google.com/"),
    ("جيت هاب", "جيت هاب", "https://github.com/"),
    ("جيمناي", "جيمناي", "https://gemini.google.com/"),
    ("شات جي بي تي", "شات جي بي تي", "https://chat.openai.com/"),
    ("كلود", "كلود", "https://claude.ai/"),
    ("ايميل", "الجيميل", "https://mail.google.com/"),
    ("درايف", "جوجل درايف", "https://drive.google.com/"),
    ("نيتفليكس", "نتفليكس", "https://www.netflix.com/"),
    ("لينكدان", "لينكدان", "https://www.linkedin.com/"),
    ("امازون", "أمازون", "https://www.amazon.com/"),
)
FAST_APPS = (
    ("نوت باد", "المفكرة", "notepad", "notepad.exe"),
    ("المفكره", "المفكرة", "notepad", "notepad.exe"),
    ("الاله الحاسبه", "الآلة الحاسبة", "calc", "CalculatorApp.exe"),
    ("الحاسبه", "الآلة الحاسبة", "calc", "CalculatorApp.exe"),
    ("الرسام", "الرسام", "mspaint", "mspaint.exe"),
    ("مستكشف الملفات", "مستكشف الملفات", "explorer", "explorer.exe"),
    ("الملفات", "مستكشف الملفات", "explorer", "explorer.exe"),
    ("الاعدادات", "الإعدادات", "ms-settings:", ""),
    ("تاسك مانجر", "التاسك مانجر", "taskmgr", "Taskmgr.exe"),
    ("الطرفيه", "الطرفية", "cmd", "cmd.exe"),
    ("موجه الاوامر", "الطرفية", "cmd", "cmd.exe"),
    ("المتصفح", "المتصفح", "https://www.google.com/",
     "chrome.exe|msedge.exe|firefox.exe"),
    ("كروم", "المتصفح", "https://www.google.com/",
     "chrome.exe|msedge.exe|firefox.exe"),
    ("فايرفوكس", "المتصفح", "https://www.google.com/",
     "chrome.exe|msedge.exe|firefox.exe"),
    ("ادج", "المتصفح", "https://www.google.com/",
     "chrome.exe|msedge.exe|firefox.exe"),
    ("الكاميرا", "الكاميرا", "microsoft.windows.camera:", "WindowsCamera.exe"),
    ("التنزيلات", "مجلد التنزيلات", "shell:Downloads", ""),
    ("التنزلات", "مجلد التنزيلات", "shell:Downloads", ""),
    ("تنزيلات", "مجلد التنزيلات", "shell:Downloads", ""),
    ("الداونلود", "مجلد التنزيلات", "shell:Downloads", ""),
    ("داونلود", "مجلد التنزيلات", "shell:Downloads", ""),
    ("داونلودز", "مجلد التنزيلات", "shell:Downloads", ""),
    ("المستندات", "مجلد المستندات", "shell:Personal", ""),
    ("الصور", "مجلد الصور", "shell:My Pictures", ""),
    ("الواي فاي", "إعدادات الواي فاي", "ms-settings:network-wifi", ""),
    ("البلوتوث", "إعدادات البلوتوث", "ms-settings:bluetooth", ""),
)
# أسماء النوافذ اللي المتصفحات بتستخدمها، عشان نتأكد إن المتصفح فتح فعلًا.
FAST_BROWSER_CLASSES = ("Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow")


def _fast_norm(text: str) -> str:
    """توحيد بسيط للعربي: همزات وتاء مربوطة وياء، وشيل التشكيل."""
    text = (text or "").strip().lower()
    for old, new in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي"),
                     ("ـ", ""), ("\u064b", ""), ("\u064c", ""), ("\u064d", ""),
                     ("\u064e", ""), ("\u064f", ""), ("\u0650", ""), ("\u0651", ""),
                     ("\u0652", "")):
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()


def _fast_browser_windows() -> int:
    """عدد نوافذ المتصفح المفتوحة دلوقتي (صفر لو مش عارفين أو مش ويندوز)."""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = [0]
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            if user32.IsWindowVisible(hwnd):
                buffer = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, buffer, 256)
                if buffer.value in FAST_BROWSER_CLASSES:
                    found[0] += 1
            return True

        user32.EnumWindows(WNDENUMPROC(visit), 0)
        return found[0]
    except Exception:
        return 0


def _fast_open_site(url: str, name: str) -> str:
    """بتفتح الموقع في المتصفح الافتراضي، وبتتأكد إن نافذة متصفح ظهرت فعلًا."""
    before = _fast_browser_windows()
    try:
        if os.name == "nt":
            os.startfile(url)                       # بيفتح المتصفح الافتراضي
        else:
            return "فتح المواقع بيشتغل على ويندوز بس."
    except Exception as exc:
        return "مقدرتش أفتح المتصفح (%s)." % type(exc).__name__
    deadline = time.time() + 4.0
    while time.time() < deadline:
        if _fast_browser_windows() > before:
            return "فتحت %s في المتصفح." % name
        time.sleep(0.2)
    if _fast_browser_windows() > 0:
        return "فتحت %s في المتصفح اللي مفتوح." % name
    return "طلبت فتح %s، بس مفيش نافذة متصفح ظهرت. جرّب تفتح المتصفح بنفسك مرة." % name


def _fast_open_app(target: str, name: str) -> str:
    """بتشغّل برنامج."""
    try:
        if os.name == "nt":
            os.startfile(target)
        else:
            return "تشغيل البرامج بيشتغل على ويندوز بس."
        return "فتحت %s." % name
    except Exception as exc:
        return "مقدرتش أفتح %s (%s)." % (name, type(exc).__name__)


# ------------------------------------------ فتح أي برنامج مثبت على الجهاز
# «افتح تطبيق واتساب» مش محتاج أي أداة زيادة ولا موديل: بندوّر على الاسم في
# اختصارات قائمة ابدأ، وفي بروتوكولات ويندوز المسجّلة (whatsapp: وأمثالها)، وفي
# تطبيقات المتجر، وبعدين بنشغّله. مفيش قائمة ثابتة: أي برنامج متثبت بيتعرف.
APP_WORDS = ("تطبيق", "تطبيقات", "برنامج", "برامج", "ابليكيشن", "ابلكيشن",
             "app", "apps", "الجهاز", "جهاز", "الكمبيوتر", "كمبيوتر",
             "بتاع الجهاز", "المثبت", "المتثبت", "عندي",
             "من غير المتصفح", "مش من المتصفح")
APP_SKIP = ("لي", "ليا", "ل", "من", "على", "علي", "في", "عن", "لو", "سمحت",
            "فضلك", "بسرعة", "دلوقتي", "حالا", "بقى", "كده", "يا", "عم",
            "اسطي", "باشا", "هو", "اللي", "بس")
APP_VERBS = ("افتح", "فتح", "شغل", "وريني", "روح", "ادخل", "هات", "خود")
# أسماء عربي -> الاسم اللي بيتكتب بيه في الويندوز
APP_ALIASES = {
    "واتساب": ("whatsapp",), "وتساب": ("whatsapp",), "واتس اب": ("whatsapp",),
    "تليجرام": ("telegram",), "تلجرام": ("telegram",), "تيليجرام": ("telegram",),
    "تليجرام ديسكتوب": ("telegram",),
    "سبوتيفاي": ("spotify",), "سبوتيفي": ("spotify",),
    "ديسكورد": ("discord",), "دسكورد": ("discord",),
    "سلاك": ("slack",), "زوم": ("zoom",), "تيمز": ("teams", "msteams"),
    "سكايب": ("skype",), "ستيم": ("steam",), "في ال سي": ("vlc",),
    "نوشن": ("notion",), "اوبس": ("obs",), "فيجما": ("figma",),
    "في اس كود": ("code", "visual studio code"), "كود": ("visual studio code",),
    "انكي": ("anki",), "جيم بار": ("game bar",), "اكس بوكس": ("xbox",),
}
_app_index = {"at": 0.0, "links": [], "protocols": [], "start": []}
_app_lock = threading.Lock()
_APP_INDEX_TTL = 900


def _start_menu_dirs():
    roots = []
    for env in ("ProgramData", "APPDATA"):
        base = os.environ.get(env)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [root for root in roots if root.exists()]


def _scan_shortcuts():
    """اختصارات قائمة ابدأ: (اسم موحّد، الاسم الظاهر، المسار)."""
    rows = []
    for root in _start_menu_dirs():
        try:
            for path in root.rglob("*.lnk"):
                rows.append((_fast_norm(path.stem), path.stem, str(path)))
        except Exception as exc:                   # noqa: BLE001
            log("app index: shortcut scan failed (%s)" % type(exc).__name__)
    return rows


def _scan_protocols():
    """بروتوكولات ويندوز المسجّلة (whatsapp:, telegram:, spotify: ...)."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:                              # noqa: BLE001
        return []
    found = []
    for hive in (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_CURRENT_USER):
        base = "" if hive == winreg.HKEY_CLASSES_ROOT else "Software\\Classes"
        try:
            with winreg.OpenKey(hive, base) as root:
                count = winreg.QueryInfoKey(root)[0]
        except Exception:                          # noqa: BLE001
            continue
        for index in range(min(count, 4000)):
            try:
                name = winreg.EnumKey(root, index)
            except OSError:
                break
            if not name or name.startswith((".", "{")) or ":" in name:
                continue
            try:
                with winreg.OpenKey(root, name) as key:
                    winreg.QueryValueEx(key, "URL Protocol")
            except Exception:                      # noqa: BLE001
                continue
            found.append(_fast_norm(name))
    return found


def _scan_start_apps():
    """قائمة ابدأ الكاملة (بتشمل تطبيقات المتجر) بـPowerShell."""
    ok, out = _fast_ps("Get-StartApps | ConvertTo-Json -Compress", timeout=40)
    out = (out or "").strip()
    if not ok or not out:
        return []
    positions = [pos for pos in (out.find("["), out.find("{")) if pos >= 0]
    if not positions:
        return []
    try:
        data = json.loads(out[min(positions):])
    except Exception:                              # noqa: BLE001
        return []
    if isinstance(data, dict):
        data = [data]
    rows = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        appid = str(row.get("AppID") or "").strip()
        if name and appid:
            rows.append((_fast_norm(name), name, appid))
    return rows


def _app_index_get(refresh: bool = False) -> dict:
    """فهرس البرامج المثبتة، بيتقرا مرة وبيتخزن (كل ربع ساعة بيتجدد)."""
    now = time.time()
    with _app_lock:
        cached = dict(_app_index)
    if not refresh and cached["at"] and now - cached["at"] < _APP_INDEX_TTL:
        return cached
    links = _scan_shortcuts()
    protocols = _scan_protocols()
    start = cached.get("start") or []
    if refresh or not start:
        start = _scan_start_apps()
    fresh = {"at": now, "links": links, "protocols": protocols, "start": start}
    with _app_lock:
        _app_index.update(fresh)
    log("app index: %d shortcuts, %d protocols, %d start apps"
        % (len(links), len(protocols), len(start)))
    return fresh


def _app_index_warm() -> None:
    """بنبني الفهرس في الخلفية أول ما البرنامج يقوم، عشان أول طلب يبقى فوري."""
    if os.name != "nt":
        return
    try:
        _app_index_get()
    except Exception as exc:                       # noqa: BLE001
        log("app index warm failed: %s" % type(exc).__name__)


def _app_query(text: str) -> str:
    """اسم البرنامج اللي في الجملة، بعد شيل الفعل وكلام الحشو."""
    words = []
    for word in (text or "").split():
        if word in APP_VERBS or word in APP_SKIP:
            continue
        if word in APP_WORDS:
            continue
        if word.startswith("ال") and word[2:] in APP_WORDS:
            continue
        words.append(word)
    return " ".join(words).strip()


def _app_terms(name: str):
    """كل الصيغ اللي ندوّر بيها: الاسم زي ما هو، ومن غير «ال»، والأسماء اللاتينية."""
    name = _fast_norm(name)
    terms = []
    for variant in (name, name[2:] if name.startswith("ال") else "",
                    ("ال" + name) if name and not name.startswith("ال") else ""):
        variant = variant.strip()
        if not variant:
            continue
        if variant not in terms:
            terms.append(variant)
        for alias in APP_ALIASES.get(variant, ()):
            if alias not in terms:
                terms.append(alias)
    return terms


def _match_app(rows, term: str):
    """أقرب سطر في الفهرس للاسم: مطابق، وبعده بيبدأ بالاسم، وبعده فيه الاسم."""
    if not term or len(term) < 3:
        return None
    best = None
    best_score = 0
    for row in rows:
        name = row[0]
        if name == term:
            return row
        if name.startswith(term) or term.startswith(name):
            score = 3
        elif term in name:
            score = 2
        elif len(name) >= 4 and name in term:
            score = 1
        else:
            continue
        if score > best_score:
            best, best_score = row, score
    return best


def _match_protocol(protocols, term: str):
    """بروتوكول مسجّل يطابق الاسم (zoom -> zoommtg، teams -> msteams)."""
    if not term or len(term) < 3:
        return ""
    for proto in protocols:
        if proto == term:
            return proto
    best = ""
    for proto in protocols:
        if proto.startswith(term) or (len(proto) >= 4 and term.startswith(proto)):
            return proto
        if len(term) >= 4 and term in proto and (not best or len(proto) < len(best)):
            best = proto          # teams -> msteams، code -> vscode
    return best


def _launch_app(kind: str, value: str, name: str) -> str:
    """بيشغّل برنامج ويرجع رسالة جاهزة، أو نص فاضي لو فشل."""
    try:
        if kind == "aumid":
            # تطبيقات المتجر: explorer بيفتحها من الـAppID بتاعها
            subprocess.run(["explorer.exe", "shell:AppsFolder\\" + value],
                           capture_output=True, timeout=25,
                           creationflags=CREATE_NO_WINDOW)
            return "بفتح %s." % name
        os.startfile(value)                        # اختصار أو بروتوكول
        return "فتحت %s." % name
    except Exception as exc:                       # noqa: BLE001
        log("open app: %s (%s) failed - %s: %s"
            % (value, kind, type(exc).__name__, exc))
        return ""


def _open_installed(name: str):
    """بيدوّر على برنامج مثبت بالاسم ويفتحه. بيرجع الرد أو None لو ملقاش."""
    if os.name != "nt" or not name:
        return None
    index = _app_index_get()
    for term in _app_terms(name):
        hit = _match_app(index["links"], term)
        if hit:
            message = _launch_app("path", hit[2], hit[1])
            if message:
                log("open app: %r -> shortcut %s" % (name, hit[1]))
                return message
        hit = _match_app(index["start"], term)
        if hit:
            message = _launch_app("aumid", hit[2], hit[1])
            if message:
                log("open app: %r -> start app %s" % (name, hit[1]))
                return message
        proto = _match_protocol(index["protocols"], term)
        if proto:
            message = _launch_app("uri", proto + ":", term)
            if message:
                log("open app: %r -> protocol %s:" % (name, proto))
                return message
    return None


def _fast_close_app(process: str, name: str) -> str:
    """بتقفل برنامج مفتوح (أو أي متصفح من المتصفحات المعروفة)."""
    if os.name != "nt":
        return "قفل البرامج بيشتغل على ويندوز بس."
    targets = [piece for piece in (process or "").split("|") if piece]
    if not targets:
        return "%s مش برنامج أقدر أقفله من هنا." % name
    for target in targets:
        try:
            result = subprocess.run(["taskkill", "/IM", target, "/F"],
                                    capture_output=True, timeout=15,
                                    creationflags=CREATE_NO_WINDOW)
        except Exception as exc:
            return "مقدرتش أقفل %s (%s)." % (name, type(exc).__name__)
        if result.returncode == 0:
            return "قفلت %s." % name
    return "%s مش شغال أصلاً." % name


FAST_VOLUME_KEYS = {"up": 0xAF, "down": 0xAE, "mute": 0xAD}


DESKTOP_WORDS = ("سطح المكتب", "سطح مكتب", "الديسكتوب", "ديسكتوب", "دسكتوب",
                 "الويندوز", "win+d", "desktop", "الشاشة الرئيسية", "الشاشه الرئيسيه")


def _fast_desktop() -> str:
    """بيقلّل كل النوافذ ويوريه سطح المكتب (زي Win+D)، وبيرجّعهم تاني."""
    if os.name != "nt":
        return "سطح المكتب بيشتغل على ويندوز بس."
    try:
        import ctypes

        user32 = ctypes.windll.user32
        for code in (0x5B, 0x44):          # Win + D
            user32.keybd_event(code, 0, 0, 0)
        for code in (0x5B, 0x44):
            user32.keybd_event(code, 0, 2, 0)
    except Exception as exc:               # noqa: BLE001
        return "مقدرتش أوريك سطح المكتب (%s)." % type(exc).__name__
    return "دي سطح المكتب."


def _fast_volume(which: str, steps: int = 1) -> str:
    """بتظبط الصوت بمفاتيح الصوت بتاعت ويندوز نفسها."""
    if os.name != "nt":
        return "الصوت بيشتغل على ويندوز بس."
    try:
        import ctypes

        code = FAST_VOLUME_KEYS[which]
        for _ in range(max(1, steps)):
            ctypes.windll.user32.keybd_event(code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(code, 0, 2, 0)
    except Exception as exc:
        return "مقدرتش أظبط الصوت (%s)." % type(exc).__name__
    return {"up": "عليت الصوت.", "down": "وطيت الصوت.",
            "mute": "كتمت الصوت."}.get(which, "ظبطت الصوت.")


SEARCH_WORDS = ("ابحث لي عن", "ابحث عن", "بحث لي عن", "بحث عن", "دور لي على",
                "دور على", "دوّر على", "سيرش", "بحث")
SEARCH_FILLERS = ("في جوجل", "على جوجل", "في يوتيوب", "على يوتيوب",
                  "في جوجل عن", "على جوجل عن", "في يوتيوب عن", "على يوتيوب عن",
                  "لي", "ليا", "من فضلك", "لو سمحت", "بسرعة", "دلوقتي", "حالا",
                  "الان", "بقى", "يا", "كده")
FAST_TRIGGERS = ("افتح", "فتح", "شغل", "وريني", "روح", "ادخل", "اقفل", "قفل", "سكر")
# الكلمات اللي مسموح تبقى مع الأمر من غير ما نعتبره جملة أكبر
COMMAND_FILLERS = ("لي", "ليا", "من", "فضلك", "لو", "سمحت", "بسرعة", "دلوقتي",
                   "حالا", "الان", "بقى", "يا", "كده", "شوية", "بس",
                   "علي", "علي الموقع", "في", "جوه", "علي طول",
                   "ال", "و", "ب", "ل", "ف")


# الأفعال اللي ليها نفس المعنى: بنحوّل أول كلمة في الجملة لصيغة واحدة
FAST_VERBS = {
    "افتح": "افتح", "فتح": "افتح", "شغل": "افتح", "روح": "افتح", "ادخل": "افتح",
    "خش": "افتح", "خود": "افتح", "هات": "افتح",
    "اقفل": "اقفل", "قفل": "اقفل", "سكر": "اقفل", "اطفي": "اقفل", "وقف": "اقفل",
    "اعرض": "اعرض", "وريني": "اعرض", "ايه": "اعرض", "قولي": "اعرض", "شوف": "اعرض",
    "اعمل": "اعمل", "انشئ": "اعمل", "نشئ": "اعمل", "سوي": "اعمل", "عمل": "اعمل",
    "زود": "زود", "علي": "زود", "ارفع": "زود", "كبر": "زود",
    "قلل": "قلل", "وطي": "قلل", "نزل": "قلل", "صغر": "قلل",
    "ابحث": "ابحث", "بحث": "ابحث", "دور": "ابحث", "سيرش": "ابحث",
}
# كلام زيادة بيتشال قبل المطابقة
FAST_NOISE = ("لو سمحت", "من فضلك", "بليز", "ممكن", "يا اسطي", "يا عم", "يا باشا",
              "بقى", "دلوقتي", "حالا", "كده", "شوية", "بسرعة")


def _fast_loosen(text: str) -> str:
    """بتوسّع المطابقة: بتشيل الحشو وبتوحّد الفعل الأول.

    «خش على يوتيوب» بتبقى «افتح علي يوتيوب»، و«ممكن تفتح لي التنزيلات لو سمحت»
    بتبقى «تفتح لي التنزيلات». كده القريب بيتنفذ بدل ما يقع.
    """
    out = text or ""
    for noise in FAST_NOISE:
        out = out.replace(_fast_norm(noise), " ")
    words = [word for word in out.split() if word]
    if words:
        first = words[0]
        if first.startswith("ت") and first[1:] in FAST_VERBS:
            words[0] = FAST_VERBS[first[1:]]
        elif first in FAST_VERBS:
            words[0] = FAST_VERBS[first]
    return " ".join(words)


def _fast_pure(text: str, name: str) -> bool:
    """هل الكلام كله هو الأمر وبس؟

    «افتح المتصفح» أمر، لكن «افتح المتصفح على تيك توك» جملة أكبر: لو نفّذنا
    النص الأول نبقى ضيّعنا نص الطلب. بنقارن كلمة كلمة، مش نص بنص، عشان «لي»
    جوه «علي» ماتلخبطش الحساب.
    """
    def bare(word: str) -> str:
        return word[2:] if word.startswith("ال") and len(word) > 3 else word

    skip = {bare(word) for word in
            set(COMMAND_FILLERS) | set(FAST_TRIGGERS) | set(name.split())}
    left = [bare(word) for word in text.split() if bare(word) not in skip]
    return not left


def _fast_search(norm: str):
    """بحث فوري من غير موديل: جوجل أو يوتيوب."""
    text = norm
    engine = "google"
    for word in ("يوتيوب",):
        if word in text:
            engine = "youtube"
            break
    hit = ""
    for word in SEARCH_WORDS:
        word = _fast_norm(word)
        if word and word in text:
            hit = word
            break
    if not hit:
        return None
    query = text.split(hit, 1)[1]
    for filler in SEARCH_FILLERS:
        filler = _fast_norm(filler)
        if filler:
            query = query.replace(filler, " ")
    query = " ".join(query.split()).strip(" ؟?!.")
    if not query:
        return "ببحث عن إيه؟ اكتب اللي عايز تدور عليه."
    from urllib.parse import quote_plus

    if engine == "youtube":
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        return _fast_open_site(url, "يوتيوب") + " ببحث عن «%s»." % query
    url = "https://www.google.com/search?q=" + quote_plus(query)
    return _fast_open_site(url, "جوجل") + " ببحث عن «%s»." % query


def _fast_find(table, text: str):
    """بترجع السطر اللي اسمه موجود في الكلام، والأطول هو اللي بيكسب.

    كده "افتح جوجل ماب" بتفتح الخرايط مش جوجل، و"جوجل درايف" بتفتح الدرايف.
    """
    best = None
    best_len = 0
    for row in table:
        name = _fast_norm(row[0])
        if name and name in text and len(name) > best_len:
            best, best_len = row, len(name)
    return best


# ============================================================================
# جدول الأوامر الفورية (من غير موديل خالص)
# كل سطر: (اسم، نمط، دالة). النمط بيتطابق مع الكلام بعد توحيد الحروف، وأول
# سطر بيطابق هو اللي بيتنفذ. عايز تزوّد أمر؟ زوّد سطر هنا وخلاص.
# ============================================================================
FOLDERS = {
    "سطح المكتب": "Desktop", "الديسكتوب": "Desktop", "ديسكتوب": "Desktop",
    "التنزيلات": "Downloads", "التنزلات": "Downloads", "الداونلود": "Downloads",
    "المستندات": "Documents", "الصور": "Pictures", "الموسيقي": "Music",
    "الفيديوهات": "Videos", "الفيديو": "Videos",
}
SETTINGS_PAGES = {
    "الصوت": "ms-settings:sound", "الشاشة": "ms-settings:display",
    "الواي فاي": "ms-settings:network-wifi", "البلوتوث": "ms-settings:bluetooth",
    "الطابعات": "ms-settings:printers", "الوقت": "ms-settings:dateandtime",
    "التحديثات": "ms-settings:windowsupdate", "الاعدادات": "ms-settings:",
}
CLOSEABLE = ("notepad.exe", "mspaint.exe", "calc.exe", "CalculatorApp.exe",
             "Taskmgr.exe", "cmd.exe", "chrome.exe", "msedge.exe", "firefox.exe")


def _fast_run(args, timeout: int = 40):
    """بتنفّذ أمر ويندوز وترجع (نجح؟، الناتج)."""
    if os.name != "nt":
        return False, "ده بيشتغل على ويندوز بس."
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                                encoding="utf-8", errors="replace",
                                creationflags=CREATE_NO_WINDOW)
    except Exception as exc:                       # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, exc)
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    return result.returncode == 0, output


def _fast_ps(script: str, timeout: int = 40):
    """بتنفّذ سطر PowerShell مخفي."""
    return _fast_run(["powershell", "-NoProfile", "-NonInteractive",
                      "-ExecutionPolicy", "Bypass", "-Command", script], timeout)


def _fast_folder(name: str):
    """بترجع مسار فولدر معروف من اسمه، أو None."""
    key = _fast_norm(name or "").strip()
    for spoken, real in FOLDERS.items():
        if _fast_norm(spoken) == key:
            return Path.home() / real
    return None


def _fast_path(text: str):
    """مسار من الكلام: فولدر معروف، أو مسار مكتوب، أو ملف في البيت."""
    text = (text or "").strip().strip('"').strip("'")
    folder = _fast_folder(text)
    if folder is not None:
        return folder
    if not text:
        return None
    guess = Path(os.path.expandvars(os.path.expanduser(text)))
    return guess


def _fast_open_path(path) -> str:
    try:
        if os.name != "nt":
            return "ده بيشتغل على ويندوز بس."
        os.startfile(str(path))
        return "فتحت %s." % path
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أفتح %s (%s)." % (path, type(exc).__name__)


def _fast_mkdir(name: str, where: str = "") -> str:
    base = _fast_path(where) if where else (Path.home() / "Desktop")
    if base is None or not str(base):
        base = Path.home() / "Desktop"
    target = Path(base) / name.strip()
    try:
        target.mkdir(parents=True, exist_ok=True)
        log("fast mkdir: %s" % target)
        return "عملت مجلد %s في %s." % (name.strip(), base)
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أعمل المجلد (%s)." % type(exc).__name__


def _fast_copy(src: str, dst: str, move: bool = False) -> str:
    import shutil

    source = _fast_path(src)
    target = _fast_path(dst)
    if source is None or target is None:
        return "محتاج اسم المكانين."
    try:
        if not source.exists():
            return "مفيش حاجة اسمها %s." % src.strip()
        if target.is_dir():
            target = target / source.name
        if move:
            shutil.move(str(source), str(target))
            return "نقلت %s إلى %s." % (source.name, target.parent)
        if source.is_dir():
            shutil.copytree(str(source), str(target), dirs_exist_ok=True)
        else:
            shutil.copy2(str(source), str(target))
        return "نسخت %s إلى %s." % (source.name, target.parent)
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أنفّذ (%s)." % type(exc).__name__


def _fast_rename(src: str, dst: str) -> str:
    source = _fast_path(src)
    if source is None or not source.exists():
        return "مفيش حاجة اسمها %s." % src.strip()
    target = source.parent / dst.strip()
    try:
        source.rename(target)
        return "غيّرت الاسم لـ%s." % dst.strip()
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أغيّر الاسم (%s)." % type(exc).__name__


def _fast_list(path_text: str) -> str:
    folder = _fast_path(path_text) if path_text.strip() else Path.home()
    if folder is None or not folder.is_dir():
        return "مفيش فولدر بالاسم ده."
    try:
        items = sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أقرا الفولدر (%s)." % type(exc).__name__
    if not items:
        return "الفولدر %s فاضي." % folder.name
    names = ["%s%s" % (item.name, "/" if item.is_dir() else "") for item in items[:25]]
    more = "" if len(items) <= 25 else " (وفي %d غيرهم)" % (len(items) - 25)
    return "في %s: %s%s" % (folder.name, "، ".join(names), more)


def _fast_delete(path_text: str) -> str:
    import shutil

    target = _fast_path(path_text)
    if target is None or not target.exists():
        return "مفيش حاجة بالاسم ده."
    try:
        if target.is_dir():
            shutil.rmtree(str(target))
        else:
            target.unlink()
        return "مسحت %s." % target.name
    except Exception as exc:                       # noqa: BLE001
        return "مقدرتش أمسح (%s)." % type(exc).__name__


def _fast_brightness(up: bool) -> str:
    step = "+10" if up else "-10"
    script = ("$b=(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness"
              ").CurrentBrightness;"
              "$n=[Math]::Max(0,[Math]::Min(100,$b%s));"
              "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods"
              ").WmiSetBrightness(1,$n);$n") % step
    ok, out = _fast_ps(script)
    if ok and out.strip().isdigit():
        return "السطوع بقى %s%%." % out.strip()
    return "الشاشة دي مش بتقبل تغيير السطوع من هنا."


def _fast_radio(which: str, on: bool) -> str:
    """الواي فاي والبلوتوث: بنحاول نطفي/نشغّل، ولو محتاج صلاحية بنفتح الإعدادات."""
    if which == "wifi":
        state = "enabled" if on else "disabled"
        ok, out = _fast_run(["netsh", "interface", "set", "interface",
                             "name=Wi-Fi", "admin=" + state])
        page = "ms-settings:network-wifi"
        name = "الواي فاي"
    else:
        script = ("$r=Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue;"
                  "if($r){$r | %{if('%s' -eq 'on'){Enable-PnpDevice -InstanceId $_.InstanceId"
                  " -Confirm:$false}else{Disable-PnpDevice -InstanceId $_.InstanceId"
                  " -Confirm:$false}};'ok'}else{'none'}") % ("on" if on else "off")
        ok, out = _fast_ps(script)
        page = "ms-settings:bluetooth"
        name = "البلوتوث"
    if ok and "ok" in (out or ""):
        return ("شغّلت %s." if on else "قفلت %s.") % name
    try:
        os.startfile(page)
    except Exception:
        pass
    return ("محتاج صلاحية أدمن عشان أشغّل %s، ففتحتلك الإعدادات." % name) if on else (
        "محتاج صلاحية أدمن عشان أقفل %s، ففتحتلك الإعدادات." % name)


def _fast_screenshot() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = Path.home() / "Pictures" / ("shot-%s.png" % stamp)
    script = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
              "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
              "$g=[System.Drawing.Graphics]::FromImage($bmp);"
              "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
              "$bmp.Save('%s');'done'") % str(target).replace("'", "''")
    ok, out = _fast_ps(script)
    if ok and "done" in (out or ""):
        return "خدت سكرين شوت وحفظته في %s." % target
    return "مقدرتش آخد سكرين شوت."


def _fast_close_all() -> str:
    closed = 0
    for process in CLOSEABLE:
        ok, _out = _fast_run(["taskkill", "/IM", process, "/F"], timeout=15)
        if ok:
            closed += 1
    if closed:
        return "قفلت %d برنامج." % closed
    return "مفيش برامج من اللي أعرفها مفتوحة."


def _fast_info(what: str) -> str:
    now = time.localtime()
    if what == "time":
        return "الساعة %s." % time.strftime("%I:%M %p", now).replace("AM", "ص").replace("PM", "م")
    if what == "date":
        days = ("الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد")
        return "النهارده %s %s." % (days[now.tm_wday], time.strftime("%d/%m/%Y", now))
    if what == "battery":
        ok, out = _fast_ps("(Get-CimInstance Win32_Battery).EstimatedChargeRemaining")
        if ok and out.strip().isdigit():
            return "البطارية %s%%." % out.strip()
        return "مفيش بطارية في الجهاز ده."
    try:
        usage = shutil.disk_usage(str(Path.home().anchor or "C:\\"))
        return "المساحة الفاضية %.1f جيجا من %.1f جيجا." % (
            usage.free / 1e9, usage.total / 1e9)
    except Exception:
        return "مقدرتش أقرا المساحة."


def _fast_rule_command(norm: str, text: str = ""):
    """الأوامر اللي في الجدول. بترجع رد أو None.

    norm = الجملة بعد التوحيد (للمطابقة)، text = الجملة زي ما اتقالت (لأن
    أسماء الأزرار والنص اللي بيتكتب لازم يفضلوا زي ما هو).
    """
    import re as _re

    def grab(pattern, text):
        return _re.match(pattern, text)

    # --- التحكم في البرامج المفتوحة: قدّم برنامج، دوس على زرار، اكتب نص
    #     (UI Automation من ويندوز نفسه، من غير أي أداة زيادة)
    control = _uia_command(text or norm)
    if control is not None:
        return control

    # --- بحث: «ابحث عن» ممكن تيجي في نص الجملة («افتح المتصفح وابحث عن…»)
    found = _fast_search(norm)
    if found is not None:
        return found

    # --- إنشاء مجلد
    m = grab(r"^(?:انشئ|اعمل|نشئ|عمل)\s+(?:مجلد|فولدر)\s+(?P<name>.+?)"
             r"(?:\s+(?:علي|في|جوه)\s+(?P<where>سطح المكتب|الديسكتوب|ديسكتوب|"
             r"التنزيلات|التنزلات|الداونلود|المستندات|الصور|الموسيقي|الفيديوهات))?$", norm)
    if m:
        return _fast_mkdir(m.group("name"), m.group("where") or "")

    # --- نسخ ونقل وإعادة تسمية
    m = grab(r"^(?:انسخ|انقل)\s+(?P<src>.+?)\s+(?:الي|في|علي|جوه)\s+(?P<dst>.+)$", norm)
    if m:
        return _fast_copy(m.group("src"), m.group("dst"),
                          move=norm.startswith("انقل"))
    m = grab(r"^(?:غير اسم|غيري اسم|غيّر اسم|سمي)\s+(?P<src>.+?)\s+"
             r"(?:الي|ل|ب)\s*(?P<dst>.+)$", norm)
    if m:
        return _fast_rename(m.group("src"), m.group("dst"))

    # --- ملفات فولدر
    m = grab(r"^(?:اعرض|وريني|ايه|قولي)\s+(?:لي\s+)?(?:ملفات|محتويات)\s+"
             r"(?:فولدر|مجلد)?\s*(?P<path>.*)$", norm)
    if m:
        return _fast_list(m.group("path"))
    m = grab(r"^افتح\s+(?:لي\s+|ليا\s+)?(?:فولدر|مجلد)\s+(?P<path>.+)$", norm)
    if m:
        return _fast_open_path(_fast_path(m.group("path")))

    # --- مسح (بموافقة)
    m = grab(r"^(?:امسح|احذف|شيل)\s+(?P<path>.+)$", norm)
    if m:
        target = _fast_path(m.group("path"))
        if target is None:
            return "محتاج اسم الحاجة اللي أمسحها."
        command = "del \"%s\"" % target
        needs, line = _needs_approval("rmdir \"%s\"" % target)
        if needs and not _approval_allowed():
            if not _ask_approval("حذف %s" % target, line or "ده بيمسح حاجة من الجهاز."):
                return _REJECTED
        return _fast_delete(m.group("path"))
    if "سله المحذوفات" in norm or "سلة المحذوفات" in norm:
        needs, line = _needs_approval("clear recycle bin")
        if needs and not _approval_allowed():
            if not _ask_approval("تفريغ سلة المحذوفات", line or "ده بيمسح كل اللي في السلة."):
                return _REJECTED
        ok, _out = _fast_ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue;'ok'")
        return "فضّيت سلة المحذوفات." if ok else "مقدرتش أفضّي السلة."

    # --- السطوع
    m = grab(r"^(?P<dir>زود|علي|ارفع|كبر|قلل|وطي|نزل|صغر)\s+(?:ال)?سطوع$", norm)
    if m:
        return _fast_brightness(m.group("dir") in ("زود", "علي", "ارفع", "كبر"))

    # --- الواي فاي والبلوتوث
    m = grab(r"^(?P<dir>شغل|افتح|اقفل|اطفي|قفل)\s+(?:ال)?(?P<what>واي فاي|wifi|بلوتوث)$", norm)
    if m:
        on = m.group("dir") in ("شغل", "افتح")
        which = "wifi" if "واي" in m.group("what") or "wifi" in m.group("what") else "bt"
        return _fast_radio(which, on)

    # --- الشاشة والسكرين شوت
    if grab(r"^(?:اقفل|قفل)\s+(?:ال)?شاشه$", norm):
        ok, _out = _fast_run(["rundll32.exe", "user32.dll,LockWorkStation"])
        return "قفلت الشاشة." if ok else "مقدرتش أقفل الشاشة."
    if grab(r"^(?:سكرين شوت|صور الشاشه|خد لقطه|لقطه شاشه)", norm):
        return _fast_screenshot()

    # --- قفل الجهاز وإعادة التشغيل والنوم (بموافقة)
    m = grab(r"^(?:اقفل|اطفي|سكر)\s+(?:ال)?(?:جهاز|كمبيوتر)$", norm)
    if m:
        needs, line = _needs_approval("shutdown /s")
        if needs and not _approval_allowed():
            if not _ask_approval("قفل الجهاز", line or "ده هيقفل الجهاز."):
                return _REJECTED
        ok, _out = _fast_run(["shutdown", "/s", "/t", "0"])
        return "بقفل الجهاز." if ok else "مقدرتش أقفل الجهاز."
    if grab(r"^(?:اعيد|عيد)\s+تشغيل(?:\s+(?:ال)?جهاز)?$", norm):
        needs, line = _needs_approval("shutdown /r")
        if needs and not _approval_allowed():
            if not _ask_approval("إعادة تشغيل الجهاز", line or "ده هيعيد تشغيل الجهاز."):
                return _REJECTED
        ok, _out = _fast_run(["shutdown", "/r", "/t", "0"])
        return "بعيد تشغيل الجهاز." if ok else "مقدرتش أعيد التشغيل."
    if grab(r"^(?:نام|نوم|سبات)$", norm):
        ok, _out = _fast_run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return "بنوّم الجهاز." if ok else "مقدرتش أنيم الجهاز."

    # --- اقفل كل البرامج
    if grab(r"^(?:اقفل|قفل)\s+كل\s+(?:ال)?برامج$", norm):
        return _fast_close_all()

    # --- إعدادات
    m = grab(r"^افتح\s+(?:اعدادات|إعدادات)\s+(?P<what>.+)$", norm)
    if m:
        what = m.group("what").strip()
        page = None
        for name, uri in SETTINGS_PAGES.items():
            if _fast_norm(name) in what:
                page = uri
                break
        if page:
            return _fast_open_app(page, "إعدادات " + what)

    # --- معلومات
    if (grab(r"^(?:ال)?ساعه\s+كام", norm) or grab(r"^كام\s+(?:ال)?ساعه", norm)
            or norm in ("الوقت", "الوقت كام", "الساعه")):
        return _fast_info("time")
    if grab(r"^(?:ال)?تاريخ\s+كام", norm) or norm == "التاريخ":
        return _fast_info("date")
    if grab(r"^(?:ال)?بطاريه\s+كام", norm) or "البطاريه" in norm:
        return _fast_info("battery")
    if grab(r"^(?:ال)?مساحه\s+(?:الفاضيه|الفضاء)?\s*كام", norm) or "مساحه فاضيه" in norm:
        return _fast_info("space")
    return None


def _fast_command(text: str):
    """بترجع رد جاهز لو الأمر من الأوامر المعروفة، أو None لو لازم الموديل.

    أي خطأ غير متوقع بيرجع سطر عربي قصير بدل ما المهمة تفضل معلقة في "بتشتغل".
    """
    try:
        return _fast_command_inner(text)
    except Exception as exc:                       # noqa: BLE001
        log("fast command crashed: %s: %s" % (type(exc).__name__, exc))
        return "حصلت مشكلة وأنا بنفذ الأمر ده. جرّب تاني."


def _fast_command_inner(text: str):
    norm = _fast_norm(text)
    if not norm:
        return None
    norm = _fast_loosen(norm)

    # 0) جدول الأوامر الفورية: بحث، مجلدات، ملفات، نظام، إعدادات، معلومات
    answer = _fast_rule_command(norm, text)
    if answer is not None:
        return answer

    # 1) قفل برنامج
    if any(word in norm for word in ("اقفل", "قفل", "سكر")):
        row = _fast_find(FAST_APPS, norm)
        if row and _fast_pure(norm, _fast_norm(row[0])):
            return _fast_close_app(row[3], row[1])

    # 2) فتح موقع أو برنامج (قبل الصوت، عشان "افتح يوتيوب وشغل حاجة صوت"
    #    تفتح يوتيوب مش تعلّي الصوت). لو الكلام كله اسم الموقع بس، بيتفتح كمان.
    #    البرامج المثبتة بتتقدّم على المواقع: «افتح واتساب» بيفتح البرنامج لو
    #    متثبت، ولو مش متثبت بيفتح الويب زي الأول.
    opening = any(word in norm for word in ("افتح", "فتح", "شغل", "وريني", "روح", "ادخل"))
    wanted = _app_query(norm) if opening else ""
    if wanted:
        answer = _open_installed(wanted)
        if answer:
            return answer
    for row in FAST_SITES:
        if _fast_norm(row[0]) == norm:
            return _fast_open_site(row[2], row[1])
    for row in FAST_APPS:
        if _fast_norm(row[0]) == norm:
            return _fast_open_app(row[2], row[1])
    # «افتح المتصفح على تيك توك» مش أمر بسيط، بس اسم الموقع فيه: بنكمّل للموديل
    if opening:
        row = _fast_find(FAST_SITES, norm)
        if row and _fast_pure(norm, _fast_norm(row[0])):
            return _fast_open_site(row[2], row[1])
        row = _fast_find(FAST_APPS, norm)
        if row and _fast_pure(norm, _fast_norm(row[0])):
            return _fast_open_app(row[2], row[1])
        link = re.search(r"((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?)", norm)
        if link and "." in link.group(1):
            url = link.group(1)
            if not url.startswith("http"):
                url = "https://" + url
            return _fast_open_site(url, link.group(1))
    # طلب فتح برنامج بالاسم ومالقيناه متثبت: بنقولها صريحة بدل ما نروح للموديل
    if wanted and any(word in norm for word in APP_WORDS):
        return ("مش لاقي برنامج مثبت اسمه «%s» على الجهاز. جرّب تقول اسمه زي ما هو "
                "مكتوب في قائمة ابدأ." % wanted)

    # 3) سطح المكتب (قبل أي حاجة تانية، عشان "خرج لسطح المكتب" مش تتحسب فتح)
    if any(word in norm for word in DESKTOP_WORDS):
        if any(word in norm for word in ("سطح", "ديسكتوب", "دسكتوب", "desktop", "الشاش")):
            return _fast_desktop()

    # 4) الصوت: ارفع/وطّي/اكتم
    if "صوت" in norm or any(word in norm for word in ("اكتم", "mute")):
        if any(word in norm for word in ("اكتم", "كتم", "mute", "اقفل الصوت",
                                         "سكر الصوت", "وقف الصوت")):
            return _fast_volume("mute")
        if any(word in norm for word in ("ارفع", "علي", "زود", "كبر")):
            return _fast_volume("up", 10)
        if any(word in norm for word in ("وطي", "قلل", "نزل", "صغر")):
            return _fast_volume("down", 10)
        if norm in ("الصوت", "صوت", "رجع الصوت"):
            return _fast_volume("up", 2)

    return None


ARABIC = re.compile(r"[\u0600-\u06ff]")


# كل حاجة ممكن توصل للصفحة تحت «تفاصيل تقنية» بتعدي من هنا الأول: مفيش أي
# أثر بايثون خام (traceback أو ModuleNotFoundError) بيتعرض للمستخدم.
PY_ERROR_NAMES = ("modulenotfounderror", "importerror", "attributeerror", "typeerror",
                  "keyerror", "valueerror", "runtimeerror", "oserror",
                  "filenotfounderror", "permissionerror", "timeouterror",
                  "connectionerror", "jsondecodeerror", "unicodedataerror",
                  "subprocesserror", "calledprocesserror")
# كل اسم خطأ بايثون -> جملة عربي قصيرة، من غير أي مصطلح تقني
PY_ERROR_MEANINGS = (
    ("connectionerror", "الاتصال بالنت قطع في النص"),
    ("timeouterror", "الطلب خد وقت أطول من المسموح"),
    ("permissionerror", "مفيش صلاحية للوصول للحاجة دي"),
    ("filenotfounderror", "الملف أو المجلد مش موجود"),
    ("jsondecodeerror", "الرد اللي رجع مش مفهوم"),
    ("importerror", "مكتبة ناقصة على الجهاز"),
    ("attributeerror", "حصل خطأ برمجي في التنفيذ"),
    ("typeerror", "حصل خطأ برمجي في التنفيذ"),
    ("keyerror", "حصل خطأ برمجي في التنفيذ"),
    ("valueerror", "حصل خطأ برمجي في التنفيذ"),
    ("runtimeerror", "حصل خطأ برمجي في التنفيذ"),
    ("oserror", "حصل خطأ في النظام"),
)


def _safe_detail(text: str) -> str:
    """تفاصيل قصيرة ومقروءة، من غير كود بايثون خام."""
    raw = (text or "").strip()
    if not raw:
        return ""
    module = re.search(r"no module named ['\"]?([\w.]+)", raw, re.I)
    if module:
        return "مكتبة ناقصة على الجهاز: %s" % module.group(1)
    low = raw.lower()
    if "traceback (most recent call last)" in low:
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        raw = lines[-1] if lines else ""
        low = raw.lower()
    lines = [line for line in raw.splitlines()
             if not line.strip().startswith(("File \"", "File '", "at ", "0x"))]
    raw = " ".join(" ".join(lines).split())
    if not raw:
        return ""
    for name, meaning in PY_ERROR_MEANINGS:
        if name in low:
            return meaning
    return _shorten(raw, 300)


def _looks_python(text: str) -> bool:
    low = (text or "").lower()
    return ("traceback (most recent call last)" in low or "no module named" in low
            or any(name in low for name in PY_ERROR_NAMES))


def _plain_error(message: str, detail: str = ""):
    """(رسالة عربي قصيرة للمستخدم، تفاصيل آمنة للعرض).

    أي خطأ جاي من المكتبات أو من الشبكة بيتحوّل لجملة واحدة مفيدة، والتفاصيل
    بتتختصر وبتتشال منها أي أثر بايثون خام قبل ما توصل للصفحة.
    """
    text, raw = _plain_error_text(message, detail)
    return text, _safe_detail(raw)


def _plain_error_text(message: str, detail: str = ""):
    """النسخة اللي بتختار الجملة العربية بس (من غير أي تختيير للتفاصيل)."""
    text = (message or "").strip()
    if not text:
        return "", detail
    low = text.lower()
    ours = any(text.startswith(known) for known in (MISSING_KEY_MSG,))
    if ours or (ARABIC.search(text) and len(text) <= 600
                and not text.lower().startswith(("modulenotfound", "importerror"))):
        # رسالة من عندنا أصلاً: بنسيبها زي ما هي
        return text, detail
    if _is_quota_error(text):
        return _quota_message(text), detail or text
    if any(hint in low for hint in ("api key", "api_key", "unauthenticated", "permission_denied",
                                    "invalid argument", "401", "403")):
        return "المفتاح مش مقبول. اتأكد إنه صح من الصفحة وجرب تاني.", detail or text
    if any(hint in low for hint in ("getaddrinfo", "name resolution", "connection", "network",
                                    "timed out", "timeout", "ssl", "proxy", "unreachable")):
        return "مفيش نت أو الاتصال قطع. اتأكد من الإنترنت وجرب تاني.", detail or text
    if any(hint in low for hint in ("windows_use", "windows-use", "no module named")):
        return ("الطلب ده محتاج أداة زيادة تتنزّل مرة واحدة (المهام اللي بتدوس جوه "
                "البرامج). دوس «نزّل الأداة» تحت كارت الاستماع."), ""
    if any(hint in low for hint in ("404", "not found", "model")):
        return "الموديل مش متاح على مفتاحك دلوقتي. جرب تاني بعد شوية.", detail or text
    return ("حصلت مشكلة ومقدرتش أنفّذ الطلب. جرّب تاني، ولو اتكررت ابعتلي "
            "«تفاصيل تقنية» اللي تحت."), detail or text


def _record_run(status: str, answer: str, error: str, detail: str, heard: str = "") -> None:
    """بتكتب نتيجة مهمة في الحالة وتضيف كارت في الصفحة."""
    finished_at = time.time()
    log("task finished: status=%s error=%s in %d ms"
        % ("error" if error else "done", (error or "")[:200],
           max(0.0, finished_at - (_state.get("started_at") or finished_at)) * 1000.0))
    with _lock:
        global _run_seq
        _run_seq += 1
        started_at = _state.get("started_at") or finished_at
        _state["status"] = status
        _state["answer"] = answer
        _state["error"] = error
        _state["detail"] = detail
        _state["finished_at"] = finished_at
        _state["heard"] = heard or ""
        _state["run_id"] = _run_seq
        _state["task_ms"] = int(max(0.0, finished_at - started_at) * 1000.0)
        runs = _state.setdefault("runs", [])
        runs.append({
            "id": _run_seq,
            "task": _state.get("task") or "",
            "answer": answer,
            "error": error,
            "detail": detail,
            "heard": heard or "",
            "elapsed": int(finished_at - started_at),
        })
        del runs[:-MAX_RUNS]


def _finish_run(answer: str, error: str, detail: str, gen=None, heard: str = "") -> None:
    """بتقفل المهمة: بتسجّل النتيجة والوقت وتحدّث الصفحة.

    gen رقم الإلغاء اللي كان وقت بداية الشغل: لو المستخدم لغى في النص، الرقم
    بيتغير والنتيجة دي بتترمي، عشان مهمة ملغية ماتكتبش "تم" بعدين.
    """
    if gen is not None and gen != _cancel["gen"]:
        log("dropped the result of a cancelled run")
        return
    if error:
        error, detail = _plain_error(error, detail)
    else:
        detail = _safe_detail(detail)
    if error and _looks_python(error):
        # أي خطأ بايثون خام مايوصلش للصفحة زي ما هو
        error, detail = _plain_error(error, detail)
    with _lock:
        _state["slow"] = ""       # علامة "هتاخد وقت" بتتشال مع نهاية المهمة
    finished_at = time.time()
    log("task finished: status=%s error=%s in %d ms"
        % ("error" if error else "done", (error or "")[:200],
           max(0.0, finished_at - (_state.get("started_at") or finished_at)) * 1000.0))
    _record_run("error" if error else "done", answer, error, detail, heard)


def cancel_task() -> bool:
    """زرار "إلغاء المهمة": بتوقف الشغل الحقيقي وترجّع الصفحة جاهزة.

    بترجع False لو مفيش حاجة شغالة أصلًا.
    """
    with _lock:
        busy = _state["status"] == "running" or _state.get("batch_active")
    if not busy:
        return False
    _cancel["gen"] += 1
    _cancel["event"].set()      # الأمر الشغال بيتقتل هو وكل اللي طالع منه
    _batch_stop.set()           # والباقي من القائمة مايتنفذش
    log("cancel requested (gen=%d)" % _cancel["gen"])
    with _lock:
        _state["slow"] = ""
    _record_run("done", "اتلغت المهمة", "", "")
    return True


def _no_match_message(task: str) -> str:
    """مفيش أمر مطابق: بنقولها بالمصري ونوري الكلام اللي وصل فعلًا."""
    said = (task or "").strip()
    return ("مفهمتش الجملة: «%s»\n"
            "لو ده مش اللي قلته، المشكلة في السماع. ولو هو نفسه، يبقى الأمر ده "
            "لسه مش في الجدول — قوله بصيغة تانية." % said[:200])


def _run_task(task: str, mode: str, model: str, thinking=NO_THINKING, gen=None,
              heard: str = "") -> None:
    """بتنفّذ المهمة: الأوامر المعروفة بتتنفذ على طول، والباقي بيروح للموديل."""
    if gen is None:
        gen = _cancel["gen"]
    fast_answer = _fast_command(task)
    if fast_answer is not None:
        log("fast path: %r -> %s" % (task[:80], fast_answer[:120]))
        _finish_run(fast_answer, "", "", gen, heard)
        return
    if not MODEL_FALLBACK:
        # مفيش موديل في الطريق: بنقول إننا مفهمناش ونوري اللي وصلنا
        log("fast path: no match for %r" % task[:80])
        _finish_run(_no_match_message(task), "", "", gen, heard)
        return
    planned, needs_loop, plan_error = _run_planned(task)
    if planned is _CANCELLED:
        log("planned command cancelled before it finished")
        return
    if planned is _REJECTED:
        log("the user said no at the approval step")
        _finish_run("اتلغت المهمة", "", "", gen, heard)
        return
    if planned is not None:
        _finish_run(planned, "", "", gen, heard)
        return
    if plan_error and ARABIC.search(plan_error):
        # رسالة من عندنا (مفيش مفتاح مثلًا): نقولها زي ما هي بدل ما نجرب لوب
        _finish_run("", plan_error, "", gen, heard)
        return
    if needs_loop:
        # مفيش أداة بتلف لوحدها: بنقولها صريحة بدل ما نستنى حاجة مش موجودة
        _finish_run("", "الطلب ده محتاج خطوات كتير مش في الجدول. قسّمه على "
                    "أوامر صغيرة، كل واحد في سطر، وهتنفذها ورا بعض.", "", gen, heard)
        return
    log("planner could not build a command: %s" % (plan_error or "")[:200])
    _finish_run("", plan_error or "مش قادر أحدد الأمر.", "", gen, heard)


# --------------------------------------- الموديل مرة واحدة: بيطلع الأمر وننفذه
# الموديل مش بيدير الجهاز هنا: بنسأله سؤال واحد، بيرجّع سطر أمر واحد في cmd،
# وإحنا بننفذه على طول ونعرض النتيجة. لو الطلب محتاج خطوات كتير أو يشوف الشاشة
# بيرجّع MULTI، وساعتها بس بنروح للأداة القديمة (لوب)، وبنقول في الكارت إن
# المهمة دي هتاخد وقت.
PLAN_PROMPT = (
    "بتخوّل طلب المستخدم لأمر واحد على ويندوز 11. الطلب: {task}\n\n"
    "قواعد:\n"
    "- الأمر بيتنفذ في cmd بحساب المستخدم العادي، مش أدمن.\n"
    "- سطر واحد بس فيه الأمر نفسه، من غير شرح ومن غير ``` ومن غير كلمة (الأمر).\n"
    "- ماتخترعش مسارات: استخدم %USERPROFILE% أو المسار اللي في الطلب.\n"
    "- لفتح موقع: start \"\" \"https://example.com\"\n"
    "- لو محتاج أكتر من خطوة، أو محتاج حد يشوف الشاشة أو يكتب في برنامج، "
    "أو الطلب مش واضح، اكتب كلمة واحدة: MULTI\n"
    "متكتبش أي حاجة تانية."
)

# بادئات بيلفّها الموديل حوالين الأمر أحيانًا، وبنشيلها قبل التنفيذ.
PLAN_PREFIXES = ("الأمر:", "الامر:", "الأمر هو:", "cmd:", "command:", "shell:",
                 "powershell:", ">")


def _plan_clean(line: str) -> str:
    """بتشيل الزيادة اللي حوالين الأمر: بادئة، علامات اقتباس، أو ``` ."""
    text = (line or "").strip()
    text = text.strip("`").strip()
    for prefix in PLAN_PREFIXES:
        if text.lower().startswith(prefix.lower()):
            text = text[len(prefix):].strip()
    if text.startswith('"') and text.endswith('"') and len(text) > 2:
        text = text[1:-1].strip()
    return text


# أوامر PowerShell مش هتشتغل في cmd، فبنعرفها ونشغّلها في PowerShell.
POWERSHELL_HINTS = ("start-process", "get-", "set-", "new-", "remove-", "stop-process",
                    "invoke-", "select-", "where-object", "$env:", "powershell")


def _command_shell(command: str):
    low = (command or "").lower()
    if any(hint in low for hint in POWERSHELL_HINTS):
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    return ["cmd", "/c", command]

# أوامر بتضيّع الجهاز: مش بننفذها حتى لو الموديل طلبها.
PLAN_BLOCKED = ("format ", "format.com", "diskpart", "bcdedit", "vssadmin",
                "del /s /q c:", "del /s /q %systemroot%", "rd /s /q c:",
                "rmdir /s /q c:", "cipher /w", "reg delete hklm\\sam")


PLAN_BUSY_RETRIES = 2
PLAN_BUSY_WAIT = (1.5, 3.0)


def _is_busy_error(text: str) -> bool:
    """الموديل مشغول (503/overloaded)، مش مفتاح غلط ولا حصة خلصت."""
    low = (text or "").lower()
    return any(hint in low for hint in ("503", "unavailable", "overloaded",
                                        "try again", "service busy", "deadline"))


def _plan_command(task: str):
    """نداء موديل واحد. بترجع (الأمر، احتاج خطوات كتير، رسالة الخطأ)."""
    keys = _read_keys()
    if not keys:
        return "", False, MISSING_KEY_MSG
    last_error = ""
    for key in keys:
        for model in _model_chain(RUN_MODEL):
            try:
                from google import genai

                client = genai.Client(api_key=key)
                response = client.models.generate_content(
                    model=model, contents=PLAN_PROMPT.replace("{task}", task))
                text = (getattr(response, "text", "") or "").strip()
            except Exception as exc:
                last_error = "%s: %s" % (type(exc).__name__, exc)
                log("planner failed on %s (%s)" % (model, last_error[:160]))
                if _is_busy_error(last_error):
                    # الموديل مشغول: بنستنى ثانية ونص ونجرب تاني قبل ما
                    # ننزل للوب البطيء (اللي بياخد 40 ثانية).
                    for wait in PLAN_BUSY_WAIT[:PLAN_BUSY_RETRIES]:
                        log("planner busy, retrying in %.1fs" % wait)
                        time.sleep(wait)
                        try:
                            client = genai.Client(api_key=key)
                            response = client.models.generate_content(
                                model=model, contents=PLAN_PROMPT.replace("{task}", task))
                            text = (getattr(response, "text", "") or "").strip()
                            break
                        except Exception as again:      # noqa: BLE001
                            last_error = "%s: %s" % (type(again).__name__, again)
                            log("planner retry failed (%s)" % last_error[:160])
                            text = ""
                    else:
                        continue
                elif _is_quota_error(last_error) or _is_model_error(last_error):
                    continue
                else:
                    return "", False, last_error
            line = ""
            for candidate in text.splitlines():
                candidate = _plan_clean(candidate)
                if candidate:
                    line = candidate
                    break
            if not line:
                return "", False, "الموديل رجع رد فاضي."
            if "multi" in line.lower()[:40]:
                return "", True, ""
            return line, False, ""
    return "", False, last_error or "مفيش موديل رد."


BROKEN_COMMAND_MSG = ("الأمر اللي طلع مش مفهوم، فمش هنفذه. جرّب تقول الطلب "
                      "بجملة تانية.")


def _plan_is_broken(command: str) -> bool:
    """أمر شكله مسار ناقص أو فيه // من غير لينك: مش بيتنفذ."""
    text = (command or "").strip()
    if not text:
        return True
    low = text.lower()
    if "//" in low and "http://" not in low and "https://" not in low:
        return True
    # مسار لوحده من غير أمر
    if text.startswith(("\\", "/", "..")):
        return True
    words = text.split()
    if len(words) == 1 and ("\\" in text or "/" in text):
        return True
    return False


def _plan_is_blocked(command: str) -> bool:
    lowered = " " + (command or "").lower().replace("  ", " ") + " "
    return any(piece in lowered for piece in PLAN_BLOCKED)


# زرار "إلغاء المهمة": علامة بتتفتح لما المستخدم يلغي، ورقم بيزيد مع كل إلغاء
# عشان أي نتيجة تيجي بعد كده من شغل قديم تترمي بدل ما تكتب "تم".
_cancel = {"gen": 0, "event": threading.Event()}


def _kill_tree(process) -> None:
    """بنقتل العملية وكل اللي طالع منها."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           capture_output=True, timeout=20,
                           creationflags=CREATE_NO_WINDOW)
        else:
            # على لينكس/ماك بنقتل المجموعة كلها، عشان اللي طالع من الأمر يموت كمان
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except Exception:
                process.terminate()
    except Exception:
        pass
    try:
        process.wait(timeout=5)
    except Exception:
        pass


def _run_command(command: str, timeout: float = 90.0):
    """بينفذ أمر واحد في cmd ويرجّع (نجح، الخرج).

    بيتنفذ في عملية لوحدها عشان زرار الإلغاء يقدر يقتلها هي وكل اللي طالع منها.
    """
    try:
        process = subprocess.Popen(_command_shell(command), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE,
                                   creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
                                   start_new_session=os.name != "nt")
    except Exception as exc:
        return False, "مقدرتش أنفذ الأمر (%s)." % type(exc).__name__
    deadline = time.time() + timeout
    while True:
        if _cancel["event"].is_set():
            _kill_tree(process)
            return None, "اتلغت"
        try:
            out, err = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if time.time() > deadline:
                _kill_tree(process)
                return False, "الأمر خد وقت أطول من المسموح، وقفته."
    text = ((out or b"").decode("utf-8", "replace").strip()
            + ("\n" + (err or b"").decode("utf-8", "replace").strip() if err else "")).strip()
    return process.returncode == 0, text.strip()


def _shorten(text: str, limit: int = 700) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


# قبل ما ننفذ أمر من الموديل، بنعرضه في الصفحة كام ثانية: «هيعمل: …».
# ده بيوري المستخدم اللي هيحصل قبل ما يحصل، ويقدر يوقفه بـEsc أو بزر الإلغاء.
PREVIEW_SECONDS = 2.0

# الموافقة: أي أمر من دول بيوقف ويستنى «نعم» قبل ما يتنفذ.
APPROVAL_RULES = (
    (("del ", "del/", "rmdir", "rd /", "remove-item", "erase "),
     "هيمسح ملفات أو فولدر على الجهاز"),
    (("pip install", "pip uninstall", "winget", "choco ", "msiexec", "uninstall"),
     "هيثبّت برنامج أو يشيله"),
    (("shutdown", "restart-computer", "logoff", "stop-computer"),
     "هيقفل الجهاز أو يعيد تشغيله"),
    (("reg add", "reg delete", "netsh ", "bcdedit", "diskpart", "format ", "vssadmin",
      "cipher /w", "sc delete", "schtasks"),
     "هيعدّل إعدادات مهمة في النظام"),
    (("mailto:", "send-mailmessage", "start mailto"),
     "هيبعت رسالة"),
)
APPROVAL_WAIT = 120.0

# ------------------------------------------------- الشريط العايم (الحالة)
# شريط صغير فوق كل حاجة، مابياخدش فوكس ومابيقطعش الكتابة، بيتسحب بالماوس،
# وفيه زرار وقف بنفس مسار الإلغاء. سطر واحد يفتح ويقفل.
PILL = False          # الشريط العايم اتقفل دلوقتي (شكله مش عاجبه). True يرجّعه.

# الصوت كله (الاستماع، المايك، موديل العربي، فحص الصوت) بيتفتح من السطر ده.
# مقفول دلوقتي: البرنامج بيشتغل بالكتابة والهوت كي. True يرجّعه زي ما كان.
VOICE = False

# الموديل في آخر الطريق لما الأمر مش في الجدول؟ False = مفيش موديل خالص،
# والبرنامج بيقول «مفهمتش الجملة» ويعرض اللي سمعه. True يرجّع الموديل.
MODEL_FALLBACK = False
PILL_POS_FILE = "pill_pos.txt"
_pill = {"root": None, "ready": False, "closed": False}


def _pill_label(state: dict) -> str:
    """الكلام اللي بيظهر على الشريط، من حالة البرنامج."""
    state = state or {}
    wake = state.get("wake") or {}
    approval = state.get("approval") or {}
    if approval.get("pending"):
        return "مستني موافقة"
    if state.get("preview"):
        return "هيبدأ"
    if state.get("status") == "running":
        return "بشتغل"
    if wake.get("follow"):
        return "بسمعك"
    if state.get("batch_active"):
        return "بيشتغل على قائمة"
    if wake.get("status") in ("installing", "preparing"):
        return "بيجهّز"
    return "جاهز"


def _pill_read_pos():
    try:
        raw = (BASE_DIR / PILL_POS_FILE).read_text(encoding="utf-8").strip()
        x, y = raw.split(",")
        return int(x), int(y)
    except Exception:
        return None


def _pill_save_pos(x: int, y: int) -> None:
    try:
        (BASE_DIR / PILL_POS_FILE).write_text("%d,%d" % (x, y), encoding="utf-8")
    except Exception:
        pass


def _pill_mode(state: dict) -> str:
    """نمط الحركة: ساكن / بيتنفس (بيسمع) / بيلف (بيشتغل)."""
    label = _pill_label(state)
    if label == "بسمعك":
        return "breathe"
    if label in ("بشتغل", "بيجهّز", "بيشتغل على قائمة", "مستني موافقة", "هيبدأ"):
        return "spin"
    return "idle"


def _pill_frame(mode: str, tick: int):
    """(حجم الشعار، مكان النقطة اللي بتلف أو None) لكل لقطة حركة.

    أرقام صغيرة عشان الشريط يفضل رخيص: 8 لقطات للتنفس و12 للفة، بمعدل
    8 لقطات في الثانية.
    """
    if mode == "breathe":
        phase = tick % 16
        grow = min(phase, 16 - phase)
        return 1.0 + grow * 0.025, None
    if mode == "spin":
        return 1.0, (tick % 12)
    return 1.0, None


def _pill_logo(canvas, cx: int, cy: int, scale: float) -> None:
    """شعار الشريط: دايرة متدرجة وفيها مايك، كله مرسوم بالكود.

    مايك أوضح من أي حرف، ومابيعتمدش على فونت الجهاز، فشكله ثابت.
    """
    for step, radius in enumerate((30, 26, 21)):
        shade = ("#dbeafe", "#93c5fd", "#1a73e8")[step]
        r = int(radius * scale)
        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=shade, outline="")
    white = "#ffffff"
    # جسم المايك
    canvas.create_oval(cx - 5, cy - 13, cx + 5, cy - 3, fill=white, outline="")
    canvas.create_rectangle(cx - 5, cy - 8, cx + 5, cy + 2, fill=white, outline="")
    canvas.create_oval(cx - 5, cy - 2, cx + 5, cy + 8, fill=white, outline="")
    # الحاضنة والساق والقاعدة
    canvas.create_arc(cx - 10, cy - 9, cx + 10, cy + 9, start=200, extent=140,
                      style="arc", outline=white, width=3)
    canvas.create_line(cx, cy + 9, cx, cy + 13, fill=white, width=3)
    canvas.create_line(cx - 6, cy + 14, cx + 6, cy + 14, fill=white, width=3)


def _pill_run() -> None:
    """شريط عايم: شعار دايرة فوق، وتحته الحالة وزرار وقف.

    كل الرسم بالكود (مفيش صور)، والحركة بلقطات قليلة عشان ماياكلش معالج.
    أي فشل هنا بيتسجل ومابيأثرش على البرنامج.
    """
    if not PILL or os.name != "nt":
        return
    try:
        import math
        import tkinter as tk
        import tkinter.font as tkfont
    except Exception as exc:                       # noqa: BLE001
        log("pill: tkinter missing (%s)" % exc)
        _diag_set("pill", False, "tkinter ناقص (%s)" % exc)
        return
    try:
        width, height = 236, 144
        accent, ink, paper = "#1a73e8", "#0b2b4a", "#ffffff"

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", "magenta")
        root.configure(bg="magenta")

        pos = _pill_read_pos()
        if pos:
            root.geometry("+%d+%d" % pos)
        else:
            screen_w = root.winfo_screenwidth()
            root.geometry("+%d+%d" % (max(0, (screen_w - width) // 2), 24))

        canvas = tk.Canvas(root, width=width, height=height, bg="magenta",
                           highlightthickness=0)
        canvas.pack()
        label_font = tkfont.Font(family="Segoe UI", size=10, weight="bold")

        state = {"mode": "idle", "tick": 0, "label": "جاهز"}

        def draw():
            # لو الحالة مابتتغيرش (ساكن) مابنرسمش تاني: الشريط ماياكلش معالج
            key = (state["mode"], state["label"],
                   state["tick"] if state["mode"] != "idle" else 0)
            if key == state.get("drawn"):
                return
            state["drawn"] = key
            canvas.delete("all")
            scale, orbit = _pill_frame(state["mode"], state["tick"])
            cx, cy = width // 2, 48
            _pill_logo(canvas, cx, cy, scale)
            # نقطة بتلف حوالين الشعار وقت الشغل
            if orbit is not None:
                angle = orbit * (2 * math.pi / 12)
                ox = cx + int(38 * math.cos(angle))
                oy = cy + int(38 * math.sin(angle))
                canvas.create_oval(ox - 4, oy - 4, ox + 4, oy + 4,
                                   fill=accent, outline="")
            # كبسولة واحدة: زرار وقف صغير جواها على الشمال + الحالة
            pill_h, pill_y = 36, 94
            pill_w = max(168, min(210, label_font.measure(state["label"]) + 76))
            x0, x1 = (width - pill_w) // 2, (width + pill_w) // 2
            canvas.create_oval(x0, pill_y, x0 + pill_h, pill_y + pill_h,
                               fill=paper, outline="#d7e3ea")
            canvas.create_oval(x1 - pill_h, pill_y, x1, pill_y + pill_h,
                               fill=paper, outline="#d7e3ea")
            canvas.create_rectangle(x0 + pill_h // 2, pill_y, x1 - pill_h // 2,
                                    pill_y + pill_h, fill=paper, outline="")
            canvas.create_oval(x0 + 8, pill_y + 7, x0 + 30, pill_y + 29,
                               fill="#fdecea", outline="#f0c9c4")
            canvas.create_rectangle(x0 + 15, pill_y + 15, x0 + 23, pill_y + 21,
                                    fill="#b3261e", outline="")
            canvas.create_text((x0 + x1) // 2 + 12, pill_y + pill_h // 2,
                               text=state["label"], fill=ink, font=label_font)

        def tick():
            if _pill["closed"]:
                try:
                    root.destroy()
                except Exception:
                    pass
                return
            try:
                snap = snapshot()
                state["mode"] = _pill_mode(snap)
                state["label"] = _pill_label(snap)
                state["tick"] += 1
                draw()
            except Exception as exc:               # noqa: BLE001
                log("pill: tick failed (%s)" % exc)
            root.after(125, tick)

        def on_stop(event):
            if snapshot().get("status") == "running":
                cancel_task()

        drag = {"x": 0, "y": 0}
        def start_drag(event):
            drag["x"], drag["y"] = event.x, event.y
        def do_drag(event):
            x = root.winfo_x() + event.x - drag["x"]
            y = root.winfo_y() + event.y - drag["y"]
            root.geometry("+%d+%d" % (x, y))
            _pill_save_pos(x, y)

        # السحب على النافذة نفسها، عشان يشتغل فوق الرسم كله
        root.bind("<Button-1>", start_drag)
        root.bind("<B1-Motion>", do_drag)
        root.bind("<Double-Button-1>", on_stop)

        try:
            import ctypes

            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception as exc:                   # noqa: BLE001
            log("pill: noactivate failed (%s)" % exc)

        _pill["root"] = root
        _pill["ready"] = True
        log("pill: shown")
        _diag_set("pill", True)
        root.after(125, tick)
        root.mainloop()
    except Exception as exc:                       # noqa: BLE001
        log("pill: failed (%s)" % exc)
        _diag_set("pill", False, str(exc))
    finally:
        _pill["ready"] = False
        _pill["root"] = None


def _pill_start() -> None:
    if not PILL or os.name != "nt" or _pill["ready"]:
        return
    threading.Thread(target=_pill_run, daemon=True).start()


def _pill_stop() -> None:
    _pill["closed"] = True


# ------------------------------------------------ أيقونة جنب الساعة
# أيقونة صغيرة جنب ساعة ويندوز: افتح الصفحة / اقفل البرنامج. كلها win32 من
# غير أي مكتبة زيادة، ولو أي خطوة فشلت بنسجل السبب في wug.log ونكمل عادي.
TRAY = True
TRAY_MENU = (("افتح الصفحة", "open"), ("اقفل البرنامج", "quit"))
_tray = {"ready": False, "hwnd": None}
_server_ref = {"server": None}


def _focus_browser_window() -> bool:
    """بترفع نافذة المتصفح اللي مفتوحة قدام بدل ما تفتح تاب جديد."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            if user32.IsWindowVisible(hwnd):
                buffer = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, buffer, 256)
                if buffer.value in FAST_BROWSER_CLASSES:
                    found.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(visit), 0)
        for hwnd in found:
            user32.ShowWindow(hwnd, 9)            # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        return bool(found)
    except Exception as exc:                       # noqa: BLE001
        log("tray: focus browser failed (%s)" % type(exc).__name__)
        return False


def _tray_open_page() -> None:
    """بتجيب الصفحة قدام: لو مفتوحة بترفع المتصفح، ولو مقفولة بتفتحها."""
    url = "http://%s:%d/" % (HOST, _server_port["port"])
    if time.time() - _page_seen["at"] <= 15 and _focus_browser_window():
        log("tray: browser brought to front")
        return
    log("tray: opening the page (%s)" % url)
    _open_browser(url)


def _tray_quit() -> None:
    """قفل البرنامج من الأيقونة: بتشيل الأيقونة وتقفل السيرفر."""
    log("tray: quit")
    _tray_remove()
    try:
        _wake_stop()
    except Exception:                              # noqa: BLE001
        pass
    server = _server_ref.get("server")
    if server is not None:
        threading.Thread(target=server.shutdown, daemon=True).start()


def _tray_action(which: str) -> None:
    """بتنفذ اختيار من قايمة الأيقونة."""
    if which == "open":
        _tray_open_page()
    elif which == "quit":
        _tray_quit()


def _tray_run() -> None:
    """بتعمل الأيقونة وتقعد تسمع كليكاتها (ويندوز بس)."""
    if not TRAY or os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                        ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
                        ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                        ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                        ("dwInfoFlags", wintypes.DWORD),
                        ("guidItem", ctypes.c_byte * 16),
                        ("hBalloonIcon", wintypes.HICON)]

        WM_DESTROY = 0x0002
        WM_COMMAND = 0x0111
        WM_APP = 0x8000
        CALLBACK = WM_APP + 20
        WM_LBUTTONUP = 0x0202
        WM_RBUTTONUP = 0x0205
        NIM_ADD, NIM_DELETE = 0, 2
        NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4

        hinst = kernel32.GetModuleHandleW(None)
        user32.LoadIconW.restype = wintypes.HICON
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        icon = user32.LoadIconW(None, ctypes.c_void_p(32512))   # IDI_APPLICATION

        def on_menu(hwnd, x, y):
            menu = user32.CreatePopupMenu()
            for index, (label, _which) in enumerate(TRAY_MENU, start=1):
                user32.AppendMenuW(menu, 0x0000, index, label)
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(menu, 0x0002, x, y, 0, hwnd, None)
            user32.PostMessageW(hwnd, 0, 0, 0)
            user32.DestroyMenu(menu)

        def wndproc(hwnd, message, wparam, lparam):
            try:
                if message == CALLBACK:
                    event = lparam & 0xFFFF
                    if event in (WM_RBUTTONUP, WM_LBUTTONUP):
                        point = wintypes.POINT()
                        user32.GetCursorPos(ctypes.byref(point))
                        on_menu(hwnd, point.x, point.y)
                elif message == WM_COMMAND:
                    index = wparam & 0xFFFF
                    if 1 <= index <= len(TRAY_MENU):
                        log("tray: menu %s" % TRAY_MENU[index - 1][1])
                        _tray_action(TRAY_MENU[index - 1][1])
                elif message == WM_DESTROY:
                    user32.PostQuitMessage(0)
            except Exception as exc:               # noqa: BLE001
                log("tray: wndproc failed (%s)" % exc)
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        procedure = WNDPROC(wndproc)               # لازم يفضل محتفظ بيه
        klass = WNDCLASSW()
        klass.lpfnWndProc = procedure
        klass.hInstance = hinst
        klass.lpszClassName = "WindowsUseTray"
        if not user32.RegisterClassW(ctypes.byref(klass)):
            log("tray: RegisterClass failed (%s)" % ctypes.get_last_error())
            _diag_set("tray", False, "RegisterClass فشل")
            return
        HWND_MESSAGE = wintypes.HWND(-3)
        hwnd = user32.CreateWindowExW(0, "WindowsUseTray", "windows-use", 0, 0, 0, 0, 0,
                                      HWND_MESSAGE, None, hinst, None)
        if not hwnd:
            log("tray: CreateWindowEx failed (%s)" % ctypes.get_last_error())
            _diag_set("tray", False, "CreateWindowEx فشل")
            return
        _tray["hwnd"] = hwnd

        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = CALLBACK
        data.hIcon = icon
        data.szTip = "windows-use - افتح أو اقفل"
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)):
            log("tray: Shell_NotifyIcon failed")
            _diag_set("tray", False, "Shell_NotifyIcon فشل")
            return
        _tray["ready"] = True
        log("tray: icon shown")
        _diag_set("tray", True)

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        _tray["ready"] = False
    except Exception as exc:                       # noqa: BLE001
        log("tray: failed (%s)" % exc)
        _diag_set("tray", False, str(exc))


def _tray_start() -> None:
    if not TRAY or os.name != "nt" or _tray["ready"]:
        return
    threading.Thread(target=_tray_run, daemon=True).start()


def _tray_remove() -> None:
    """بتشيل الأيقونة من جنب الساعة."""
    hwnd = _tray.get("hwnd")
    _tray["ready"] = False
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                        ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
                        ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                        ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                        ("dwInfoFlags", wintypes.DWORD),
                        ("guidItem", ctypes.c_byte * 16),
                        ("hBalloonIcon", wintypes.HICON)]

        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        ctypes.windll.shell32.Shell_NotifyIconW(2, ctypes.byref(data))   # NIM_DELETE
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)            # WM_CLOSE
    except Exception as exc:                       # noqa: BLE001
        log("tray: remove failed (%s)" % exc)


# ---------------------------------------------------------------- المؤشر
# المؤشر الأزرق اللي بيقف على مكان الحركة قبلها. سطر واحد يفتح ويقفل:
# لو عمل أي مشكلة على جهازه، خليها False وخلص. مش بيتشغّل غير على ويندوز.
POINTER = True
POINTER_SECONDS = 0.6
POINTER_SOURCE = r'''
import sys
import tkinter as tk

x, y, seconds = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
label = sys.argv[4] if len(sys.argv) > 4 else ""
dot = 22          # نص قطر النقطة
pad = 10
box_w, box_h = 190, 34
width, height = box_w + pad * 2, dot + box_h + pad * 2

root = tk.Tk()
root.overrideredirect(True)
root.attributes("-topmost", True)
root.attributes("-transparentcolor", "magenta")
root.attributes("-alpha", 0.96)
# النافذة بتتحط بحيث النقطة تبقى على (x, y) بالظبط
root.geometry("%dx%d+%d+%d" % (width, height, x - dot // 2 - pad, y - dot // 2 - pad))
canvas = tk.Canvas(root, width=width, height=height, bg="magenta", highlightthickness=0)
canvas.pack()

cx, cy = pad + dot // 2, pad + dot // 2
canvas.create_oval(cx - dot // 2, cy - dot // 2, cx + dot // 2, cy + dot // 2,
                   outline="#1a73e8", width=2)
canvas.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill="#1a73e8", outline="")
if label:
    box_x, box_y = pad, cy + dot // 2 + 6
    canvas.create_line(cx, cy + dot // 2, cx, box_y, fill="#1a73e8", width=1)
    canvas.create_rectangle(box_x, box_y, box_x + box_w, box_y + box_h,
                            outline="#1a73e8", width=1, fill="white")
    canvas.create_text(box_x + box_w // 2, box_y + box_h // 2, text=label,
                       fill="#0b3d91", font=("Segoe UI", 9, "bold"),
                       width=box_w - 12)
root.after(int(seconds * 1000), root.destroy)
root.mainloop()
'''


def _pointer_show(x: int, y: int, label: str = "") -> bool:
    """بيرسم دايرة زرقا على (x, y) لمدة قصيرة، في عملية لوحدها.

    أي مشكلة هنا مابتوقفش المهمة: بنسجّل ونكمل.
    """
    if not POINTER or os.name != "nt":
        return False
    try:
        subprocess.Popen([sys.executable, "-c", POINTER_SOURCE,
                          str(int(x)), str(int(y)), str(POINTER_SECONDS),
                          (label or "")[:40]],
                         creationflags=CREATE_NO_WINDOW, close_fds=True)
        log("pointer: shown at %d,%d (%s)" % (int(x), int(y), (label or "")[:40]))
        _diag_set("pointer", True)
        return True
    except Exception as exc:                       # noqa: BLE001
        log("pointer: failed (%s)" % exc)
        _diag_set("pointer", False, str(exc))
        return False


def _pointer_label(command: str) -> str:
    """لافتة قصيرة جنب النقطة تقول هيعمل إيه."""
    needs, line = _needs_approval(command)
    if needs:
        return line
    low = (command or "").lower()
    if low.startswith(("start ", "start\"", "explorer", "start """)):
        return "هيفتح البرنامج ده"
    if any(word in low for word in ("type", "sendkeys", "echo")):
        return "هيكتب هنا"
    if any(word in low for word in ("click", "press", "tap")):
        return "هيدوس هنا"
    return "هيشتغل هنا"


def _pointer_at_focus(label: str = "") -> bool:
    """لما مفيش إحداثيات من الأداة: نقطة في نص النافذة اللي في المقدمة."""
    if not POINTER or os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        window = user32.GetForegroundWindow()
        rect = wintypes.RECT()
        if not user32.GetWindowRect(window, ctypes.byref(rect)):
            return False
        return _pointer_show((rect.left + rect.right) // 2,
                             (rect.top + rect.bottom) // 2, label)
    except Exception as exc:                       # noqa: BLE001
        log("pointer: focus failed (%s)" % exc)
        return False
_approval = {"mode": "ask", "granted": False, "pending": None, "answer": None,
             "event": threading.Event()}


def _needs_approval(command: str):
    """(محتاج موافقة، سطر واحد بالمصري بيقول هيعمل إيه)."""
    low = " " + (command or "").lower() + " "
    for hints, line in APPROVAL_RULES:
        if any(hint in low for hint in hints):
            return True, line
    return False, ""


def _approval_allowed() -> bool:
    with _lock:
        return _approval["mode"] == "session" and _approval["granted"]


def _ask_approval(command: str, line: str) -> bool:
    """بيوقف لحد ما المستخدم يقول نعم أو لأ. بيرجع True لو وافق."""
    _approval["event"].clear()
    _approval["answer"] = None
    with _lock:
        _approval["pending"] = {"command": command, "line": line}
        _state["approval"] = {"pending": dict(_approval["pending"]),
                              "mode": _approval["mode"]}
    try:
        deadline = time.time() + APPROVAL_WAIT
        while time.time() < deadline:
            if _approval["event"].wait(0.1):
                break
            if _cancel["event"].is_set():
                return False
        return _approval["answer"] == "yes"
    finally:
        with _lock:
            _approval["pending"] = None
            _state["approval"] = {"pending": None, "mode": _approval["mode"]}


def answer_approval(answer: str, mode: str = "") -> bool:
    """زرار نعم/لأ في الصفحة (وكمان Esc = لأ)."""
    with _lock:
        if mode in ("ask", "smart", "session"):
            _approval["mode"] = mode
            if mode == "session":
                _approval["granted"] = True
        if not _approval["pending"]:
            return False
        _approval["answer"] = "yes" if answer == "yes" else "no"
    _approval["event"].set()
    log("approval: %s" % answer)
    return True


def _preview(command: str) -> bool:
    """بترجع True لو المستخدم لغى وهو شايف الأمر."""
    until = time.time() + PREVIEW_SECONDS
    with _lock:
        _state["preview"] = {"command": command, "until": until}
    try:
        while time.time() < until:
            if _cancel["event"].is_set():
                return True
            time.sleep(0.05)
        return False
    finally:
        with _lock:
            _state["preview"] = None


# علامة إن الأمر اتلغى في النص، عشان _run_task تعرف تسيب الحالة زي ما زرار
# الإلغاء كتبها بدل ما تكتب نتيجة.
_CANCELLED = object()
# المستخدم قال «لأ» في الموافقة: المهمة بتخلص بكارت «اتلغت المهمة».
_REJECTED = object()


def _run_planned(task: str):
    """(الرد، محتاج لوب، الخطأ): بنحاول أمر واحد قبل أي حاجة تانية."""
    command, needs_loop, error = _plan_command(task)
    if needs_loop:
        return None, True, ""
    if error or not command:
        return None, False, error or "مش قادر أحدد الأمر."
    if _plan_is_broken(command):
        return BROKEN_COMMAND_MSG, False, ""
    if _plan_is_blocked(command):
        return "الأمر اللي طلع خطر على الجهاز، فمش هنفذه: %s" % _shorten(command, 160), False, ""
    _pointer_at_focus(_pointer_label(command))
    needs, line = _needs_approval(command)
    if needs and not _approval_allowed():
        if not _ask_approval(command, line):
            if _cancel["event"].is_set():
                return _CANCELLED, False, ""
            return _REJECTED, False, ""
    if _preview(command):
        return _CANCELLED, False, ""
    started = time.time()
    ok, output = _run_command(command)
    if ok is None:                     # المستخدم لغى وهو شغال
        return _CANCELLED, False, ""
    took = max(0.0, time.time() - started)
    log("planned command (%s, %.1fs): %s" % ("ok" if ok else "failed", took, command[:160]))
    head = "نفّذت: %s" % _shorten(command, 200)
    if output:
        head += "\n\n" + _shorten(output)
    if not ok:
        head = "الأمر ما نجحش: %s\n\n%s" % (_shorten(command, 200), _shorten(output, 500))
    return head, False, ""


# --------------------------------------------------------------- الاستماع
_wake_cancel = threading.Event()
_wake_process = {}
# كل تشغيل للاستماع بياخد رقم جديد. المشرف القديم بيموت لما الرقم يتغير،
# عشان إيقاف ثم تشغيل مايسيبش اتنين مشرفين شغالين في نفس الوقت.
_wake_gen = {"value": 0, "paused": False}


def _wake_alive(gen: int) -> bool:
    """المشرف ده لسه هو المسؤول؟ (ولا اتوقف أو اتبدل بتشغيل جديد)"""
    return not _wake_cancel.is_set() and _wake_gen["value"] == gen
_wake_ready = {"ok": False}
_server_port = {"port": PORT}


# --------------------------------------------------------- منع النوم
# طول ما البرنامج بيسمع، الجهاز مش بينام: من غير إعدادات ولا حاجة تتظبط
# بإيدك. أول ما تقف الاستماع أو تقفل البرنامج، بنسيب الجهاز يرجع لطبيعته.
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

_awake_flag = threading.Event()
_awake_thread = {}


def _awake_call(flags: int) -> None:
    """SetThreadExecutionState على ويندوز. لو فشلت أو إحنا مش على ويندوز،
    بنكمل عادي من غير أي كلام: ده مش حاجة توقف الاستماع."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def _awake_worker() -> None:
    """خيط بيعيش طول ما إحنا عايزين الجهاز صاحي. الطلب في ويندوز مربوط
    بالخيط اللي طلبه، فبنطلبه من خيط عايش ومش بينام، وبنكرره كل شوية."""
    while _awake_flag.is_set():
        _awake_call(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        if _awake_flag.wait(30):
            break
    _awake_call(ES_CONTINUOUS)


def _awake_on() -> None:
    if os.name != "nt" or _awake_flag.is_set():
        return
    _awake_flag.set()
    _diag_set("awake", True)
    thread = _awake_thread.get("t")
    if thread is None or not thread.is_alive():
        thread = threading.Thread(target=_awake_worker, daemon=True, name="keep-awake")
        _awake_thread["t"] = thread
        thread.start()


def _awake_off() -> None:
    _awake_flag.clear()


def _wake_say(line: str) -> None:
    """سطر قصير: بيتعرض في الصفحة، وبيتكتب في wake.log."""
    line = (line or "").strip()
    if not line:
        return
    with _lock:
        wake = _state.setdefault("wake", {})
        lines = wake.setdefault("lines", [])
        lines.append(line)
        del lines[:-8]
    log("wake: " + line)


def _wake_set(status: str, message: str = "") -> None:
    with _lock:
        wake = _state.setdefault("wake", {})
        if status != wake.get("status") or status in ("installing", "listening"):
            wake["started_at"] = time.time()
        wake["status"] = status
        wake["message"] = message


WAKE_LISTENER_SOURCE = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# windows-use-wake-marker v1
"""مستمع نداء الاسم: بيسمع كلمة التنبيه (Hey Jarvis)، بيسجل اللي بعدها، بيحوّله نص،
وبيبعت النص للمهمة في البرنامج.

بيشتغل في عملية لوحده، والصفحة هي اللي بتشغّله وتوقفه. مخرجاته كلها سطور
عربي قصيرة، والبرنامج بيحطها في wake.log ويعرضها في الصفحة.

محتاج بايثون 3.12 (عشان onnxruntime).
"""

import argparse
import collections
import io
import json
import os
import sys
import time
import types
import urllib.error
import urllib.request
import wave


def _fix_stdio() -> None:
    """ويندوز بيفتح المخرجات على cp1252، فأي عربي بيوقّع العملية. بنحوّلها
    لـUTF-8 قبل أي طباعة، وبنستبدل أي حرف مش مفهوم بدل ما نقع."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_fix_stdio()

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.08
FOLLOWUP_SECONDS = 6.0       # نافذة المتابعة: تقدر تكمل كلامك من غير الاسم
FOLLOW_MIN_SPEECH = 1.5      # أقل كلام حقيقي في المتابعة («اه» مش طلب)
FOLLOW_MIN_WORDS = 2         # وأقل عدد كلمات في اللي الموديل الصغير سمعه
BUSY_WAIT_SECONDS = 40.0     # لو البرنامج لسه بينفّذ، نستنى الطلب يخلص
FRAME = int(SAMPLE_RATE * FRAME_SECONDS)
WAKE_THRESHOLD = 0.5
SILENCE_SECONDS = 1.5
MAX_SECONDS = 12.0
MIN_SECONDS = 0.6
MIN_COMMAND_SECONDS = 0.5   # أقل من كده معناها إنه قال الاسم وبس

# مدة الصوت اللي بنحتفظ بيه قبل ما نلقط كلمة التنبيه، عشان التسجيل
# يبقى فيه الاسم والطلب كاملين من غير ما نستنى الموديل يخلص الجملة.
PREROLL_SECONDS = 0.3


def say(text: str) -> None:
    """طباعة سطر للبرنامج. مينفعش تفشل أبدًا: لو حتى الطباعة نفسها وقعت،
    بنكتب نسخة ASCII وبنسكت."""
    try:
        print(text, flush=True)
        return
    except Exception:
        pass
    try:
        safe = str(text).encode("ascii", "replace").decode("ascii")
        sys.stdout.write(safe + "\n")
        sys.stdout.flush()
    except Exception:
        pass


# الكلمات اللي الموديل مسموح يسمعها: كلمة التنبيه واختلافاتها. الحصر ده هو
# اللي بيخلّي استهلاك المعالج قليل والباقي كله بيتجاهل.
# الصيغ اللي بنقبلها كلمة تنبيه: الصيغ الرسمية الأول (بمسافات للقراية)،
# وبعدها الهجاءات القريبة اللي موديل العربي بيرجّعها فعلاً في التسجيلات
# (اتقاست على صوت حقيقي: «يا اينو» بترجع «يعينو» أو «يعينه» أو «عيني»
# أو «هيا انو»). مفيش أي مطابقة تقريبية غير دول.
WAKE_GRAMMAR = ("يا اينو", "ياينو")
WAKE_FORMS = tuple("".join(form.split()) for form in WAKE_GRAMMAR) + (
    "يعينو", "يعينه", "اينو", "اينه")
# «عيني» كلمة عادية في المصري، فبنقبلها لوحدها بثقة أعلى ومعاها كلام.
# «عيني» و«عينه» كلام مصري عادي جدًا («يا عيني»)، فمابقوش يقبلوا لوحدهم
# خالص: بقوا بس جزء من «يا اينو» لو الموديل سمعها كلمة تانية بعد «يا».
WAKE_SOFT_FORMS = ()
# أول كلمة في الجملة المسموح بعدها بالاسم
WAKE_HEADS = ("يا", "ياه", "هيا", "هي")
# تاني كلمة لو الاسم اتقسم على كلمتين
WAKE_SECONDS = ("اينو", "اينه", "انو", "انه", "ينو", "ينه")
WAKE_CONF = 0.35              # أقل ثقة لكلمة من كلمات الاسم (اتقاست: 0.39-1.0)
WAKE_CONF_SOFT = 0.45         # «عيني» وحدها محتاجة ثقة أعلى


def wake_norm(text: str) -> str:
    """توحيد بسيط للعربي قبل المقارنة: همزات وياء وتاء مربوطة وتشكيل."""
    text = (text or "").strip().lower()
    for old, new in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي"),
                     ("ـ", "")):
        text = text.replace(old, new)
    text = "".join(ch for ch in text if not ("\u064b" <= ch <= "\u0652"))
    return " ".join(text.split())


def wake_gate(info: dict) -> bool:
    """القرار النهائي: هل النسخة اللي الموديل طلعها بتبدأ بكلمة التنبيه؟

    بشروط صارمة: الاسم لازم يبقى في أول الكلام (أول كلمة أو أول كلمتين)،
    والصيغة لازم تبقى واحدة من الصيغ المسجلة، وثقة الكلمات لازم تعدّي الحد
    اللي اتقاس على تسجيلات حقيقية. أي كلام تاني بيترمي في صمت.
    """
    words = [(w.get("word", ""), float(w.get("conf", 0.0)))
             for w in (info.get("result") or [])]
    if not words:
        # بعض النسخ بترجّع نص من غير ثقة: بنقبل المطابقة الصارمة بس
        text = wake_norm(info.get("text", ""))
        return bool(text) and text.split()[0] in WAKE_FORMS
    first, conf_first = wake_norm(words[0][0]), words[0][1]
    if not first:
        return False
    if first in WAKE_FORMS and conf_first >= WAKE_CONF:
        return True
    if first in WAKE_HEADS and len(words) >= 2:
        second, conf_second = wake_norm(words[1][0]), words[1][1]
        if conf_first < WAKE_CONF or conf_second < WAKE_CONF_SOFT:
            return False
        if second in WAKE_SECONDS:
            return True
        return second.startswith(("اين", "ينو", "انو"))
    return False


def wake_quick(text: str) -> bool:
    """فحص سريع على الكلام اللي لسه بيتقال، عشان نبدأ نسجل على طول.

    ده مش القرار: بيبدأ التسجيل بس، والقرار النهائي من wake_gate على
    النسخة النهائية. لو النسخة النهائية مش مطابقة، التسجيل بيترمي في صمت.
    """
    words = wake_norm(text).split()
    if not words:
        return False
    first = words[0]
    # «يا» لوحدها بداية أي جملة، فمش بنستخدمها للمطابقة الجزئية
    if first not in WAKE_HEADS and len(first) >= 2:
        for form in WAKE_FORMS + WAKE_SOFT_FORMS:
            if form.startswith(first) or first.startswith(form):
                return True
    if first in WAKE_HEADS and len(words) >= 2:
        second = words[1]
        for form in WAKE_SECONDS:
            if form.startswith(second) or second.startswith(form):
                return True
    return False


def listen_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--wake-model", default="hey_jarvis")
    parser.add_argument("--phrase", default="Hey Jarvis")
    parser.add_argument("--model-dir", default="")
    parser.add_argument("--vosk-dir", default="")
    return parser.parse_args()


def post_voice(port: int, data: bytes, text: str) -> bool:
    """بيبعت التسجيل نفسه للبرنامج، ومعاه اللي الموديل الصغير سمعه.

    بترجّع True بس لو البرنامج قبل الطلب فعلًا وبدأ ينفذه. نافذة المتابعة
    بتتفتح على النتيجة دي، مش على أي صوت اتسجل.
    """
    import base64

    payload = json.dumps({"audio": base64.b64encode(data).decode("ascii"),
                          "text": text}).encode("utf-8")
    request = urllib.request.Request(
        "http://127.0.0.1:%d/api/voice" % port,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    # لو لسه بينفّذ الطلب اللي قبله، بنستنى لحد ما يخلص ونبعت بدل ما نضيّع كلامه.
    deadline = time.time() + BUSY_WAIT_SECONDS
    told_busy = False
    while True:
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                body = response.read()
            say("بعتت التسجيل للبرنامج.")
            try:
                answer = json.loads(body.decode("utf-8") or "{}")
            except Exception:
                answer = {}
            if not isinstance(answer, dict) or answer.get("error"):
                return False
            return str(answer.get("status") or "") in ("running", "preview", "waiting")

        except urllib.error.HTTPError as exc:
            if exc.code == 409 and time.time() < deadline:
                if not told_busy:
                    say("لسه بينفّذ اللي قبله، هستنى يخلص وأبعت.")
                    told_busy = True
                time.sleep(0.5)
                continue
            if exc.code == 409:
                say("فيه مهمة شغالة، فسبت دي.")
            else:
                say("البرنامج رفض المهمة (%s)." % exc.code)
            return False
        except Exception:
            say("مش قادر أوصل للبرنامج.")
            return False


def _command_text(final: dict) -> str:
    """نص الطلب من غير كلمة التنبيه، من آخر نسخة نهائية للموديل.

    ده للتجربة السريعة بس (الأوامر المعروفة)، والباقي بيروح لموديل أكبر.
    """
    words = [w.get("word", "") for w in (final.get("result") or [])]
    if not words:
        return ""
    norm = wake_norm(" ".join(words)).split()
    if not norm:
        return ""
    if norm[0] in WAKE_HEADS and len(norm) >= 2:
        return " ".join(words[2:]).strip()
    return " ".join(words[1:]).strip()


def wav_bytes(frames) -> bytes:
    import numpy as np

    audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(audio.astype("<i2").tobytes())
    return buffer.getvalue()


def main() -> int:
    args = listen_args()
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        say("مفيش مفتاح Gemini، فمش هقدر أسمع.")
        return 2

    folder = args.model_dir or os.path.dirname(os.path.abspath(__file__))
    if not os.path.isdir(folder):
        say("ملف موديل العربي ناقص (%s)." % os.path.basename(folder.rstrip("\\/")))
        return 4

    try:
        import numpy as np
        import sounddevice as sd
    except Exception as exc:
        detail = str(exc).strip().replace("\n", " ")[:120] or type(exc).__name__
        say("المكتبات مش متثبتة (%s)." % detail)
        return 3

    # العربي لو موديله جاهز، وإلا الإنجليزي. الاتنين مش بيشتغلوا مع بعض.
    mode, detector = "english", None
    if args.vosk_dir and os.path.isdir(args.vosk_dir):
        try:
            # vosk بيستورد srt في أول الملف وهو لأدوات الترجمة بس، إحنا مش
            # بنستخدمها، فبنحط مكانها وحدة فاضية بدل ما ننزّل مكتبة زيادة.
            sys.modules.setdefault("srt", types.ModuleType("srt"))
            import vosk
            vosk.SetLogLevel(-1)
            # من غير حصر صيغ: الحصر كان بيخلّي أي كلام يتحوّل لأقرب صيغة من
            # صيغ الاسم، فكان بيشتغل على أي كلام. دلوقتي الموديل بيسمع عادي،
            # وإحنا اللي بنرفض أي كلام مش بادئ بالاسم.
            detector = vosk.KaldiRecognizer(vosk.Model(args.vosk_dir), SAMPLE_RATE)
            detector.SetWords(True)
            mode = "arabic"
        except Exception as exc:
            say("موديل العربي مش راضي يتحمل (%s)، هسمع بالإنجليزي."
                % type(exc).__name__)
            detector = None

    if detector is None:
        folder = args.model_dir or os.path.dirname(os.path.abspath(__file__))
        jarvis = os.path.join(folder, "hey_jarvis_v0.1.onnx")
        melspec = os.path.join(folder, "melspectrogram.onnx")
        embedding = os.path.join(folder, "embedding_model.onnx")
        for path in (jarvis, melspec, embedding):
            if not os.path.isfile(path):
                say("ملف الموديل ناقص (%s)." % os.path.basename(path))
                return 4
        try:
            stub = types.ModuleType("openwakeword.custom_verifier_model")
            stub.train_custom_verifier = lambda *a, **k: None
            sys.modules["openwakeword.custom_verifier_model"] = stub
            from openwakeword.model import Model
            detector = Model(wakeword_models=[jarvis], inference_framework="onnx",
                             melspec_model_path=melspec,
                             embedding_model_path=embedding)
            mode = "english"
        except Exception as exc:
            detail = str(exc).strip().replace("\n", " ")[:120] or type(exc).__name__
            say("موديل نداء الاسم مش راضي يتحمل (%s)." % detail)
            return 4

    try:
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=FRAME)
        stream.start()
    except Exception as exc:
        say("المايك مش راضي يشتغل (%s)." % type(exc).__name__)
        return 5

    say("بسمع… قول «%s» وبعدها طلبك." % args.phrase)

    frames = []
    speaking = False
    silent_for = 0.0
    recorded_for = 0.0
    detect_total = 0.0
    detect_count = 0
    follow_until = 0.0
    follow_on = False
    follow_capture = False       # التسجيل الحالي جاي من نافذة المتابعة؟
    loud_run = 0
    started_at = 0.0
    gate_ok = False          # الاسم اتأكد في النسخة النهائية؟
    preroll_len = 0          # كام ثانية محفوظة قبل الاسم (مش من كلام الطلب)
    speech_frames = 0        # كام إطار فيه صوت حقيقي بعد الاسم
    last_final = {}          # آخر نسخة نهائية من الموديل
    # بنحتفظ بآخر ثانيتين صوت، عشان لما نلقط الاسم نبدأ التسجيل من قبلها
    # شوية بدل ما نستنى الموديل يخلص الجملة كلها.
    preroll = collections.deque(maxlen=max(1, int(PREROLL_SECONDS / FRAME_SECONDS)))
    try:
        while True:
            block, overflowed = stream.read(FRAME)
            block = np.asarray(block, dtype=np.int16).reshape(-1)
            loudness = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
            now = time.time()

            if not speaking:
                if follow_until and now < follow_until:
                    # نافذة المتابعة: أي كلام دلوقتي يعتبر طلب جديد من غير الاسم
                    if loudness >= 350:
                        loud_run += 1
                    else:
                        loud_run = 0
                    if loud_run >= 3:
                        speaking = True
                        frames = list(preroll) or [block]
                        preroll_len = len(frames)
                        silent_for = 0.0
                        recorded_for = len(frames) * FRAME_SECONDS
                        loud_run = 0
                        speech_frames = 0
                        gate_ok = True       # نافذة المتابعة مش محتاجة الاسم
                        follow_capture = True
                        preroll.clear()
                        started_at = now - recorded_for
                    continue
                if follow_until:
                    follow_until = 0.0
                    if follow_on:
                        follow_on = False
                        say("@@follow@@ off")
                    say("خلص وقت المتابعة. قول «%s» لو عايز حاجة تانية." % args.phrase)
                preroll.append(block)
                predict_started = time.time()
                final_hit = False
                try:
                    if mode == "arabic":
                        if detector.AcceptWaveform(block.tobytes()):
                            last_final = json.loads(detector.Result())
                            final_hit = wake_gate(last_final)
                            hit = final_hit
                        else:
                            heard = json.loads(detector.PartialResult()).get("partial", "")
                            hit = wake_quick(heard)
                    else:
                        scores = detector.predict(block)
                        final_hit = bool(scores) and max(float(v) for v in scores.values()) >= WAKE_THRESHOLD
                        hit = final_hit
                except Exception:
                    hit = False
                detect_total += time.time() - predict_started
                detect_count += 1
                if hit:
                    speaking = True
                    follow_capture = False
                    frames = list(preroll) or [block]
                    preroll_len = len(frames)
                    speech_frames = 0
                    preroll.clear()
                    silent_for = 0.0
                    recorded_for = len(frames) * FRAME_SECONDS
                    gate_ok = final_hit
                    started_at = now - recorded_for
                continue

            frames.append(block)
            recorded_for += FRAME_SECONDS
            if loudness < 350:
                silent_for += FRAME_SECONDS
            else:
                silent_for = 0.0
                speech_frames += 1
            # الموديل ممكن يخلّص جملة وهو لسه بيتكلم: بنشوف الاسم اتأكد ولا لأ
            if mode == "arabic":
                try:
                    if detector.AcceptWaveform(block.tobytes()):
                        last_final = json.loads(detector.Result())
                        if wake_gate(last_final):
                            gate_ok = True
                except Exception:
                    pass
            done = (silent_for >= SILENCE_SECONDS and recorded_for >= MIN_SECONDS)
            if not (done or recorded_for >= MAX_SECONDS):
                continue

            speaking = False
            record_done = time.time()
            was_followup = follow_capture
            if recorded_for < MIN_SECONDS:
                say("مفيش كلام، بسمع تاني.")
                frames = []
                gate_ok = False
                continue
            speech_for = speech_frames * FRAME_SECONDS
            if speech_for < MIN_COMMAND_SECONDS:
                # قال الاسم وبس (أو التسجيل قطع): بنسأله تاني بدل ما نخمّن
                say("مسمعتش الطلب. قول «%s» وبعدها طلبك في نفس النفس." % args.phrase)
                frames = []
                gate_ok = False
                continue
            if follow_capture:
                heard_words = len(_command_text(last_final).split())
                if speech_for < FOLLOW_MIN_SPEECH or heard_words < FOLLOW_MIN_WORDS:
                    # «اه» و«اضي» و«البرنامج» مش طلبات: بنسيبها في صمت
                    frames = []
                    gate_ok = False
                    follow_capture = False
                    follow_until = 0.0
                    if follow_on:
                        follow_on = False
                        say("@@follow@@ off")
                    continue
                follow_capture = False
            if mode == "arabic" and not gate_ok:
                # الكلام مش بادئ بكلمة التنبيه: بيترمي في صمت، مفيش كارت
                # ومفيش نافذة متابعة.
                frames = []
                continue
            data = wav_bytes(frames)
            frames = []
            gate_ok = False
            vosk_text = _command_text(last_final)
            say("بعتت التسجيل للبرنامج.")
            accepted = post_voice(args.port, data, vosk_text)
            posted = time.time()
            # الأرقام بالملي ثانية: تسجيل، إرسال، ومتوسط كلفة فحص الاسم لكل
            # إطار (عشان نعرف لو الفحص نفسه هو البطء).
            wake_ms = (detect_total / detect_count * 1000.0) if detect_count else 0.0
            detect_total = 0.0
            detect_count = 0
            say("@@timing@@ rec=%d stt=%d post=%d wake=%d audio=%d"
                % (max(0.0, record_done - started_at) * 1000.0,
                   0,
                   (posted - record_done) * 1000.0,
                   wake_ms, len(data)))
            # نافذة المتابعة: بس لو البرنامج قبل الطلب فعلًا، وبس لو الطلب
            # نفسه جاي بعد الاسم (مفيش سلسلة: متابعة ورا متابعة).
            if accepted and not was_followup:
                follow_until = time.time() + FOLLOWUP_SECONDS
            else:
                follow_until = 0.0
            if follow_until and not follow_on:
                follow_on = True
                say("@@follow@@ on")
                say("بسمعك… قول طلبك على طول من غير الاسم (%d ثانية)." % int(FOLLOWUP_SECONDS))
            elif follow_until:
                say("بسمعك… (%d ثانية)." % int(FOLLOWUP_SECONDS))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _wake_python_has_pip(exe: str) -> bool:
    try:
        result = subprocess.run(
            [exe, "-m", "pip", "--version"], capture_output=True, text=True,
            timeout=40, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        return False
    return result.returncode == 0


def _wake_has_packages(exe: str) -> bool:
    """هل المكتبات الكبيرة متثبتة على البايثون ده خلاص؟

    بنشوف الفولدر بس، من غير ما نشغّل بايثون: لو المكتبات هناك يبقى ده
    البايثون اللي بنكمل عليه، وماينفعش ننقلها لنسخة تانية.
    """
    try:
        folder = os.path.join(os.path.dirname(exe), "Lib", "site-packages")
        return (os.path.isdir(os.path.join(folder, "_sounddevice_data"))
                and os.path.isdir(os.path.join(folder, "onnxruntime")))
    except Exception:
        return False


def _wake_python_version(exe: str) -> str:
    try:
        result = subprocess.run(
            [exe, "-c", "import sys; print(sys.version.split()[0])"],
            capture_output=True, text=True, timeout=25, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        return ""
    return (result.stdout or "").strip()


def _wake_py_path():
    """مكان ملف البايثون المحفوظ: جنب app.py نفسه."""
    return BASE_DIR / WAKE_PY_FILE


def _wake_python_saved():
    """البايثون اللي اتسجل قبل كده، لو لسه موجود و3.12."""
    try:
        path = _wake_py_path().read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    if not path:
        return None
    if not os.path.isfile(path):
        log("wake: saved interpreter %s is gone, choosing again" % path)
        return None
    version = _wake_python_version(path)
    if not version.startswith("3.12"):
        log("wake: saved interpreter %s reports %s, choosing again" % (path, version or "nothing"))
        return None
    log("wake: using the saved interpreter %s (%s)" % (path, version))
    return [path]


def _wake_save_python(exe: str) -> None:
    """بنسجّل البايثون اللي اشتغل، عشان مايتغيرش في تحديث جاي."""
    if not exe or os.name != "nt":
        return
    try:
        target = _wake_py_path()
        saved = ""
        if target.is_file():
            saved = target.read_text(encoding="utf-8").strip()
        if saved == exe:
            return
        target.write_text(exe + "\n", encoding="utf-8")
        log("wake: saved interpreter %s" % exe)
    except OSError as exc:
        log("wake: could not save the interpreter (%s)" % exc)


def _wake_python():
    """مسار بايثون 3.12 الكامل، أو None لو مش موجود.

    بنرجّع المسار الكامل مش اسم على PATH، عشان الفحص وpip والمستمع
    يشتغلوا على نفس البايثون بالظبط. على جهاز فيه نسختين من 3.12 (نسخة
    المتجر ونسخة python.org) الاسم على PATH ممكن يودّي لواحدة والتثبيت
    يروح للتانية، وساعتها كل تثبيت "بينجح" والمستمع بيفضل يقول إن المكتبة
    ناقصة.
    """
    if os.name != "nt":
        return [sys.executable]
    saved = _wake_python_saved()
    if saved:
        return saved
    candidates = []
    for command in (["py", "-3.12"], ["python3.12"], ["python"]):
        try:
            result = subprocess.run(
                command + ["-c", "import sys; print(sys.version_info[0], sys.version_info[1], sys.executable, sep='|')"],
                capture_output=True, text=True, timeout=25, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            continue
        line = (result.stdout or "").strip()
        if result.returncode != 0 or line.count("|") != 2:
            continue
        major, minor, exe = [part.strip() for part in line.split("|")]
        if (major, minor) != ("3", "12") or not exe or not os.path.exists(exe):
            continue
        candidates.append(exe)
    if not candidates:
        return None

    def score(path):
        low = path.lower()
        store = "windowsapps" in low        # نسخة المتجر: بنفضّلها آخر حاجة
        # الأهم: البايثون اللي المكتبات متثبتة عنده خلاص مايتغيّرش، عشان
        # تحديث جاي ما ينقّلش المكتبات على نسخة تانية.
        has_packages = _wake_has_packages(path)
        # وبعده اللي عنده pip (من غيره مفيش تثبيت أصلاً)، وبعدين نسخة
        # python.org قبل نسخة المتجر
        return (0 if has_packages else 1,
                0 if _wake_python_has_pip(path) else 1, 1 if store else 0, len(low))

    return [sorted(dict.fromkeys(candidates), key=score)[0]]


def _wake_note_python(exe: str) -> None:
    """بنكتب مسار البايثون في السجل وفي الكارت، عشان يبقى واضح دايمًا."""
    version = ""
    try:
        result = subprocess.run(
            [exe, "-c", "import sys; print(sys.version.split()[0])"],
            capture_output=True, text=True, timeout=25, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        version = (result.stdout or "").strip()
    except Exception:
        pass
    log("wake: interpreter %s (%s)" % (exe, version or "?"))
    with _lock:
        _state.setdefault("wake", {})["python"] = exe


def _wake_write_listener() -> str:
    """بتكتب كود المستمع جنب البرنامج من النسخة اللي جوه app.py نفسها.

    بنكتبه كل مرة من الأول، عشان الملف اللي بيشتغل يبقى دايمًا نفس نسخة
    البرنامج اللي زرار تحديث جابها، ومفيش ملف بيقدم لوحده.
    """
    try:
        WAKE_DIR.mkdir(parents=True, exist_ok=True)
        _write_atomic(WAKE_DIR / WAKE_SCRIPT, WAKE_LISTENER_SOURCE.encode("utf-8"))
    except OSError:
        return "مش قادر أكتب ملف الاستماع جنب البرنامج."
    return ""


def _wake_mb(value: int) -> str:
    if not value:
        return "؟"
    return "%.1f ميجا" % (value / (1024.0 * 1024.0))


def _wake_progress(label: str, done: int, total: int) -> None:
    with _lock:
        _state.setdefault("wake", {})["progress"] = {
            "label": label, "done": int(done), "total": int(total),
        }


def _wake_clear_progress() -> None:
    with _lock:
        _state.setdefault("wake", {})["progress"] = None


def _wake_meta_path(target):
    return target.with_name(target.name + ".json")


def _wake_read_meta(target) -> dict:
    """بنتفكر هوية الملف اللي بننزّله (ETag/آخر تعديل) عشان نكمل بأمان بعد أي قفل."""
    try:
        with open(_wake_meta_path(target), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _wake_write_meta(target, meta: dict) -> None:
    try:
        _write_atomic(_wake_meta_path(target), json.dumps(meta).encode("utf-8"))
    except Exception:
        pass


def _wake_truncate(target, size: int) -> int:
    """بتقصّر الملف من الآخر (مش بتمسحه) وبترجع الحجم اللي بقى."""
    try:
        with open(target, "r+b") as handle:
            handle.truncate(size)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        try:
            target.unlink()
        except OSError:
            pass
    return target.stat().st_size if target.exists() else 0


def _wake_lock_acquire(name: str):
    """قفل على ملف جنب البرنامج، بيتفكّ لوحده لو العملية اتقفلت أو اتقتلت."""
    path = WAKE_DIR / (name + ".lock")
    waited = False
    while True:
        if _wake_cancel.is_set():
            return None
        try:
            WAKE_DIR.mkdir(parents=True, exist_ok=True)
            handle = open(str(path), "a+b")
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except Exception:
                handle.close()
                raise
            if waited:
                _wake_say("النسخة التانية خلصت، بكمل أنا.")
            return handle
        except Exception:
            if not waited:
                waited = True
                _wake_say("فيه نسخة تانية من البرنامج شغالة، هستنى تخلص عشان ما ننزّلش مرتين…")
            if _wake_cancel.wait(2):
                return None


def _wake_lock_release(handle) -> None:
    if handle is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        handle.close()
    except Exception:
        pass


def _wake_download(url: str, target, size: int, label: str) -> str:
    """بينزّل ملف كبير بالمقاطع. اللي نزل على القرص مبيتضيّعش أبدًا.

    لو النت قطع بنكمل من حجم الملف اللي على القرص (الحجم هو اللي بنحفظ فيه
    مكاننا، فهو بيعيش بعد قفل البرنامج). ولو السيرفر بعت الملف من أوله بدل
    الجزء اللي طلبناه، بنعدّي الجزء اللي عندنا ونكمّل الباقي بدل ما نمسح كل
    حاجة ونبدأ من الصفر.
    """
    attempt = 0
    while True:
        attempt += 1
        if _wake_cancel.is_set():
            return "اتلغى"
        have = target.stat().st_size if target.exists() else 0
        if size and have > size:
            have = _wake_truncate(target, size)
        if size and have >= size:
            return ""
        meta = _wake_read_meta(target)
        log("wake: %s partial %s bytes=%d size=%d" % (label, target, have, size))
        if have:
            _wake_say("بكمل تنزيل %s من %s من %s…" % (label, _wake_mb(have), _wake_mb(size)))
        else:
            _wake_say("بنزّل %s (%s)…" % (label, _wake_mb(size)))
        _wake_progress(label, have, size)
        appended = 0
        left_to_skip = 0
        try:
            headers = {"User-Agent": "windows-use-gui"}
            if have:
                headers["Range"] = "bytes=%d-" % have
                validator = meta.get("etag") or meta.get("last_modified")
                if validator:
                    headers["If-Range"] = validator
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=60) as response:
                status = getattr(response, "status", None) or response.getcode()
                etag = response.headers.get("ETag") or ""
                last_modified = response.headers.get("Last-Modified") or ""
                if have and status != 206:
                    left_to_skip = have
                    _wake_say("السيرفر بعت الملف من أوله، هعدّي اللي عندي وأكمّل من غير ما أبدأ من الأول.")
                if etag or last_modified:
                    _wake_write_meta(target, {"etag": etag, "last_modified": last_modified,
                                              "url": url, "size": size})
                with open(target, "ab" if have else "wb") as handle:
                    done = have
                    next_log = done + 5 * 1024 * 1024
                    while True:
                        chunk = response.read(WAKE_CHUNK)
                        if not chunk:
                            break
                        if left_to_skip:
                            drop = min(len(chunk), left_to_skip)
                            left_to_skip -= drop
                            chunk = chunk[drop:]
                            if not chunk:
                                continue
                        handle.write(chunk)
                        appended += len(chunk)
                        done += len(chunk)
                        _wake_progress(label, done, size)
                        if done >= next_log:
                            next_log = done + 5 * 1024 * 1024
                            log("wake: %s %s من %s" % (label, _wake_mb(done), _wake_mb(size)))
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                _wake_say("ملف onnxruntime المثبّت مش موجود على السيرفر دلوقتي (%d). "
                          "هفضل أحاول، ومش هغيّر الملف ولا همسح اللي نزّلته." % exc.code)
            else:
                _wake_say("التنزيل وقف (%s)." % exc.code)
        except Exception as exc:
            _wake_say("التنزيل وقف (%s)." % type(exc).__name__)
        have = target.stat().st_size if target.exists() else 0
        if size and have >= size:
            return ""
        if left_to_skip:
            # السيرفر بعت ملف أقصر من اللي عندنا: يعني الملف نفسه اتغيّر،
            # فده الحالة الوحيدة اللي بنبدأ فيها من الأول.
            _wake_say("ملف onnxruntime اتغيّر على السيرفر، هنزّله من الأول.")
            have = _wake_truncate(target, 0)
            _wake_write_meta(target, {})
        wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
        _wake_say("هستنى %d دقيقة وأكمل من نفس المكان." % max(1, wait // 60))
        if _wake_cancel.wait(wait):
            return "اتلغى"


WAKE_VERSION_PROBE = (
    "import json\n"
    "out = {}\n"
    "try:\n"
    "    from importlib.metadata import distributions\n"
    "    for dist in distributions():\n"
    "        try:\n"
    "            name = (dist.metadata['Name'] or '').lower().replace('_', '-')\n"
    "            if name:\n"
    "                out[name] = dist.version\n"
    "        except Exception:\n"
    "            pass\n"
    "except Exception:\n"
    "    pass\n"
    "print(json.dumps(out))\n"
)


def _wake_versions(python) -> dict:
    """إيه المكتبات المتثبتة بالفعل وإصداراتها؟ عشان ما ننزّلش حاجة موجودة."""
    try:
        result = subprocess.run(
            python + ["-c", WAKE_VERSION_PROBE], capture_output=True, text=True,
            timeout=120, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        return {}
    if result.returncode != 0:
        return {}
    try:
        data = json.loads((result.stdout or "").strip().splitlines()[-1])
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _wake_missing(python) -> list:
    """الملفات اللي لسه محتاجينها: اللي مش متثبت بالإصدار المثبّت."""
    have = _wake_versions(python)
    missing = []
    for item in WAKE_WHEELS:
        name = item[0].lower().replace("_", "-")
        if have.get(name) == item[5]:
            continue
        missing.append(item)
    return missing


def _wake_file_ok(path, size: int, sha: str) -> bool:
    """هل الملف موجود وكامل وبصمته صح؟"""
    try:
        if not path.exists() or (size and path.stat().st_size != size):
            return False
        if not sha:
            return True
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest().lower() == sha.lower()
    except OSError:
        return False


def _wake_fetch_all(python, items=None) -> str:
    """بينزّل الملفات الناقصة، ملف ورا ملف، وكل واحد بحجمه ورقمه في الكارت.

    اللي متثبت خلاص على الجهاز بنفس الإصدار مش بيتنزّل تاني.
    """
    if items is None:
        items = _wake_missing(python)
    entries = [("wheel", item) for item in items]
    entries += [("model", item) for item in WAKE_MODELS]
    total = len(entries)
    skipped = len(WAKE_WHEELS) - len(entries) + len(WAKE_MODELS)
    log("wake: %d files to fetch (%d already installed), %d bytes total"
        % (total, max(0, skipped), WAKE_TOTAL_BYTES))
    if not total:
        _wake_clear_progress()
        return ""
    for index, (kind, item) in enumerate(entries, 1):
        label, filename, url, size, sha = item[0], item[1], item[2], item[3], item[4]
        if _wake_cancel.is_set():
            return "اتلغى"
        path = WAKE_DIR / filename
        if _wake_file_ok(path, size, sha):
            continue
        shown = "%s (%d من %d)" % (label, index, total)
        problem = _wake_download(url, path, size, shown)
        if problem:
            return problem
        for attempt in range(2):
            if _wake_file_ok(path, size, sha):
                break
            if attempt == 0:
                _wake_say("ملف %s فيه بايتات غلط، هنزّله من الأول مرة واحدة." % label)
                _wake_truncate(path, 0)
                _wake_write_meta(path, {})
                problem = _wake_download(url, path, size, shown)
                if problem:
                    return problem
        else:
            return "مش قادر أنزّل %s كامل. جرب تاني لما النت يبقى أحسن." % label
    _wake_clear_progress()
    log("wake: all %d files ready" % total)
    return ""


def _wake_extract_models() -> str:
    """بتفك موديل العربي، بس بعد ما تتأكد إن الملف سليم بالحجم والبصمة.

    ملف ناقص أو بايظ مايتفكش أبدًا: الناقص بيكمّل تحميله، والبايظ بيتشال
    وينزل من الأول. ولو الفك فشل لأي سبب، الفولدر الناقص بيتشال كله.
    """
    import shutil
    import zipfile

    if all((WAKE_MODELS_DIR / folder).is_dir() for folder in ARABIC_DIRS):
        return ""
    label, filename, url, size, sha = ARABIC_MODEL[:5]
    path = WAKE_DIR / filename
    if not path.is_file():
        return ""                     # لسه مااتنزّلش خالص
    try:
        have = path.stat().st_size
    except OSError:
        return ""
    if not _wake_file_ok(path, size, sha):
        if have >= size:
            # الحجم كامل والبصمة غلط: الملف بايظ، بنمسحه وينزل من الأول
            try:
                path.unlink()
            except OSError:
                pass
            log("wake: arabic model hash mismatch at full size, deleted")
            _wake_say("ملف موديل العربي نازل بايظ، هنزّله تاني من الأول.")
        else:
            log("wake: arabic model incomplete %d/%d, not unpacking" % (have, size))
        return ""                     # مش بنفك حاجة ناقصة
    _wake_say("بفك موديل العربي…")
    try:
        WAKE_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path) as archive:
            archive.extractall(WAKE_MODELS_DIR)
    except Exception as exc:                        # noqa: BLE001
        log("wake: extract failed %s: %s" % (filename, exc))
        shutil.rmtree(WAKE_MODELS_DIR, ignore_errors=True)
        return "مش قادر أفك موديل العربي. هجرب تاني لوحده."
    if not all((WAKE_MODELS_DIR / folder).is_dir() for folder in ARABIC_DIRS):
        shutil.rmtree(WAKE_MODELS_DIR, ignore_errors=True)
        log("wake: extract left no model folder, cleaned up")
        return "مش قادر أفك موديل العربي. هجرب تاني لوحده."
    log("wake: extracted %s into %s" % (filename, WAKE_MODELS_DIR))
    _wake_say("موديل العربي جاهز.")
    return ""


_arabic = {"ready": False, "started": False}


def _wake_arabic_ready(python=None) -> bool:
    """موديل العربي جاهز فعلًا؟ الفولدر اتفك، وvosk بيتحمّل مع البايثون ده."""
    for folder in ARABIC_DIRS:
        if not (WAKE_MODELS_DIR / folder).is_dir():
            return False
    python = python or _wake_python()
    if not python:
        return False
    try:
        result = subprocess.run(
            python + ["-c", "import vosk"], capture_output=True, timeout=90,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except Exception:
        return False
    return result.returncode == 0


def _wake_arabic_percent() -> int:
    """قد إيه من موديل العربي نزل، عشان يبان في الكارت."""
    try:
        done = (WAKE_DIR / ARABIC_MODEL[1]).stat().st_size
    except OSError:
        done = 0
    return max(0, min(100, int(done * 100 / float(ARABIC_MODEL[3]))))


# المستمع بيقول كلمة التنبيه اللي بيسمعها فعلًا؛ دي الحقيقة اللي الكارت
# بيعرضها، مش نسبة التحميل.
_wake_seen = {"phrase": ""}


def _wake_note_phrase(line: str) -> None:
    """لو السطر فيه كلمة التنبيه اللي المستمع بيسمعها، بناخدها زي ما هي."""
    marker = "قول «"
    if marker not in line:
        return
    phrase = line.split(marker, 1)[1].split("»", 1)[0].strip()
    if not phrase:
        return
    _wake_seen["phrase"] = phrase
    with _lock:
        _state.setdefault("wake", {})["phrase"] = phrase


def _wake_set_phrase() -> None:
    """الكارت بيقول كلمة التنبيه الشغالة دلوقتي، ونسبة العربي لو لسه بينزل."""
    ready = _arabic["ready"]
    percent = _wake_arabic_percent()
    seen = _wake_seen["phrase"]
    with _lock:
        wake = _state.setdefault("wake", {})
        wake["arabic"] = ready
        if seen:
            # المستمع شغال بكلمة معينة: الكارت بيقولها هي، مهما كانت نسبة التحميل
            wake["phrase"] = seen
        elif ready:
            wake["phrase"] = WAKE_PHRASE
        elif percent > 0:
            # النسبة بتتعرض في شريط التحميل، مش جوه كلمة التنبيه: خلط العربي
            # باللاتيني في سطر واحد كان بيبوّظ الشكل.
            wake["phrase"] = WAKE_PHRASE_EN
        else:
            wake["phrase"] = WAKE_PHRASE_EN


def _wake_pip_install(python, path) -> bool:
    """تثبيت ملف واحد من على القرص، بالإجبار، من غير نت."""
    try:
        result = subprocess.run(
            python + ["-m", "pip", "install", "--no-index", "--no-deps",
                      "--force-reinstall", "--upgrade", str(path)],
            capture_output=True, text=True, timeout=900, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except Exception as exc:
        log("wake: vosk install failed %s" % exc)
        return False
    log("wake: vosk install -> %s" % result.returncode)
    return result.returncode == 0


def _wake_switch_detector() -> None:
    """بنعيد تشغيل المستمع عشان يقرا موديل العربي اللي خلص."""
    with _lock:
        _wake_gen["value"] += 1
        _wake_gen["paused"] = False
        _state.setdefault("wake", {})["follow"] = False
    _wake_cancel.set()
    with _lock:
        process = _wake_process.pop("proc", None)
    if process is not None:
        try:
            process.terminate()
        except Exception:
            pass
        try:
            process.wait(timeout=5)
        except Exception:
            pass
    _wake_cancel.clear()
    with _lock:
        _wake_gen["value"] += 1
        gen = _wake_gen["value"]
        _state.setdefault("wake", {})["status"] = "preparing"
    threading.Thread(target=_wake_supervisor_safe, args=(gen,), daemon=True).start()


def _wake_arabic_worker() -> None:
    """بينزّل العربي في الخلفية، والإنجليزي شغال. أول ما يخلص بيحوّل عليه."""
    while not _wake_cancel.is_set():
        if _arabic["ready"]:
            return
        python = _wake_python()
        if not python:
            return
        if _wake_arabic_ready(python):
            _arabic["ready"] = True
            _wake_set_phrase()
            _wake_say("الموديل العربي جاهز، بقيت بسمع «%s»." % WAKE_PHRASE)
            _wake_switch_detector()
            return
        wheel = WAKE_DIR / ARABIC_WHEEL[1]
        if not _wake_file_ok(wheel, ARABIC_WHEEL[3], ARABIC_WHEEL[4]):
            problem = _wake_download(ARABIC_WHEEL[2], wheel, ARABIC_WHEEL[3], "vosk")
            if problem:
                log("wake: arabic wheel download failed: %s" % problem)
                if _wake_cancel.wait(120):
                    return
                continue
        if not _wake_pip_install(python, wheel):
            if _wake_cancel.wait(300):
                return
            continue
        model = WAKE_DIR / ARABIC_MODEL[1]
        if not _wake_file_ok(model, ARABIC_MODEL[3], ARABIC_MODEL[4]):
            problem = _wake_download(ARABIC_MODEL[2], model, ARABIC_MODEL[3], ARABIC_MODEL[0])
            if problem:
                log("wake: arabic model download failed: %s" % problem)
                if _wake_cancel.wait(120):
                    return
                continue
            if not _wake_file_ok(model, ARABIC_MODEL[3], ARABIC_MODEL[4]):
                try:
                    model.unlink()
                except OSError:
                    pass
                log("wake: arabic model failed its hash after download, deleted")
                _wake_say("ملف موديل العربي نازل بايظ، هنزّله تاني من الأول.")
                if _wake_cancel.wait(10):
                    return
                continue
        problem = _wake_extract_models()
        if problem:
            log("wake: arabic extract failed: %s" % problem)
            if _wake_cancel.wait(120):
                return
            continue
        if _wake_arabic_ready(python):
            _arabic["ready"] = True
            _wake_set_phrase()
            _wake_say("الموديل العربي جاهز، بقيت بسمع «%s»." % WAKE_PHRASE)
            _wake_switch_detector()
            return
        if _wake_cancel.wait(120):
            return


def _wake_phrase_loop() -> None:
    """بيحدّث كلمة التنبيه ونسبة التحميل في الكارت كل شوية."""
    while not _wake_cancel.is_set():
        _wake_set_phrase()
        if _arabic["ready"]:
            return
        if _wake_cancel.wait(3):
            return


def _wake_package_name(line: str) -> str:
    """بنطلع اسم الباكدج من سطر pip، سواء كان لينك تحميل أو اسم مطلوب."""
    tokens = [t for t in line.replace("(", " ").replace(")", " ").split() if t]
    filename = ""
    for token in tokens:
        if token.lower().endswith((".whl", ".tar.gz", ".zip")):
            filename = token
    if filename:
        base = filename.rsplit("/", 1)[-1]      # نشيل اللينك ونسيب اسم الملف
        for suffix in (".whl", ".tar.gz", ".zip"):
            if base.lower().endswith(suffix):
                base = base[: -len(suffix)]
                break
        return base.split("-")[0][:40]
    if not tokens:
        return ""
    name = tokens[-1]
    for separator in ("==", ">=", "<=", "~=", "!=", ">", "<", "["):
        name = name.split(separator)[0]
    return name.strip()[:40]


def _wake_pip_line(line: str, downloading: str) -> str:
    """بتحوّل سطر pip لسطر عربي قصير، وبترجع اسم الباكدج اللي بيتنزّل دلوقتي."""
    lowered = line.lower()

    if lowered.startswith(("downloading", "using cached", "obtaining")):
        name = _wake_package_name(line)
        if downloading and name and name != downloading:
            _wake_say("خلص تحميل %s." % downloading)
        if name:
            _wake_say(("بنزّل %s…" if lowered.startswith("downloading") else "موجود في الكاش: %s…") % name)
        return name or downloading

    if lowered.startswith("collecting"):
        name = _wake_package_name(line)
        if downloading:
            _wake_say("خلص تحميل %s." % downloading)
            downloading = ""
        if name and name.lower() != "collected":
            _wake_say("بجيب %s…" % name)
        return downloading

    if lowered.startswith("installing collected packages"):
        if downloading:
            _wake_say("خلص تحميل %s." % downloading)
            downloading = ""
        _wake_say("بثبّت اللي نزل…")
        return ""

    if lowered.startswith("successfully installed"):
        if downloading:
            _wake_say("خلص تحميل %s." % downloading)
            downloading = ""
        _wake_say("خلص تثبيت: %s" % line[len("Successfully installed"):].strip()[:120])
        return ""

    if lowered.startswith("requirement already satisfied"):
        return downloading

    if lowered.startswith(("error", "exception", "warning")):
        _wake_say("سطر من pip: %s" % line[:150])
        return downloading

    return downloading


def _wake_pip_stream(python, pip_args):
    """بيشغّل pip وينقل سطوره للكارت. بترجع (الكود، آخر الكلام)."""
    command = python + ["-u", "-m", "pip", "install",
                        "--progress-bar", "off",
                        "--timeout", "120", "--retries", "10"] + list(pip_args)
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception as exc:
        return 1, "%s: %s" % (type(exc).__name__, exc)

    tail = []
    downloading = ""
    try:
        for raw in process.stdout:
            line = (raw or "").strip()
            if not line:
                continue
            tail.append(line)
            del tail[:-40]
            downloading = _wake_pip_line(line, downloading)
    except Exception:
        pass
    if downloading:
        _wake_say("خلص تحميل %s." % downloading)
    try:
        code = process.wait(timeout=7200)
    except Exception:
        code = 1
    return code, "\n".join(tail[-20:])


# لو الفحص قال إن موديول معيّن ناقص، بنفكّ الحزمة اللي المفروض تجيبه الأول،
# عشان ملفاته ما تفضلش مخلوطة مع نسخة قديمة.
WAKE_MODULE_PACKAGES = {
    "sounddevice": "sounddevice",
    "_sounddevice_data": "sounddevice",
}


def _wake_pip_once(python, items=None, missing_module: str = ""):
    """بيثبت الملفات اللي نزّلناها من القرص بالقوة، من غير أي إنترنت خالص.

    --force-reinstall مقصود: نفس رقم النسخة مش سبب كافي إن pip يقول
    "متثبتة خلاص" ويسيب ملف ناقص زي حزمة الصوت.
    """
    if items is None:
        items = _wake_missing(python)
    paths = [str(WAKE_DIR / item[1]) for item in items]
    if not paths:
        return 0, ""
    drop = WAKE_MODULE_PACKAGES.get((missing_module or "").strip(), "")
    if drop:
        code, blob = _wake_pip_stream(python, ["uninstall", "-y", drop])
        log("wake: uninstall %s -> %s" % (drop, code))
        if code != 0:
            _wake_say("مش قادر أشيل النسخة القديمة من %s، هجرب أثبّت فوقها." % drop)
    log("wake: installing %d files from %s (force)" % (len(paths), WAKE_DIR))
    return _wake_pip_stream(
        python, ["--no-index", "--no-deps", "--force-reinstall", "--upgrade"] + paths)


def _wake_install(python) -> str:
    """بتنزّل onnxruntime بمقاطع، وبعدين تثبت كل المكتبات. من غير حد أقصى.

    القفل بيمنع نسختين من البرنامج (زي وقت "تحديث") إنهم ينزّلوا نفس الملف
    في نفس الوقت، وده اللي كان بيخرّب الملف ويرجّع التنزيل من الأول.
    """
    lock = _wake_lock_acquire("wake-install")
    if lock is None:
        return ""
    try:
        return _wake_install_locked(python)
    finally:
        _wake_lock_release(lock)


def _wake_install_locked(python) -> str:
    answer = _wake_probe.get("answer") or {}
    missing_module = str(answer.get("missing") or "")
    if missing_module:
        # الفحص قال إن موديول ناقص: بنعيد تثبيت كل الملفات بالقوة، مش
        # بنسيب أرقام النسخ تقرر.
        items = list(WAKE_WHEELS)
        _wake_say("ناقص %s، فهعيد تثبيت ملفات الاستماع كلها بالقوة." % missing_module)
    else:
        items = _wake_missing(python)
    problem = _wake_fetch_all(python, items)
    if problem:
        return "" if problem == "اتلغى" else problem
    attempt = 0
    while True:
        attempt += 1
        if _wake_cancel.is_set():
            return ""
        if attempt == 1:
            _wake_say("بثبّت المكتبات… أول مرة ممكن تاخد وقت.")
        else:
            _wake_say("بحاول التثبيت تاني (محاولة %d)…" % attempt)
        code, blob = _wake_pip_once(python, items, missing_module)
        if code == 0:
            names = ", ".join(item[1] for item in items[:3])
            total = sum(item[3] for item in items)
            log("wake: installed %d files (%d bytes) from %s; first: %s"
                % (len(items), total, WAKE_DIR, names))
            _wake_say("اتثبتت %d ملف (%s) من %s."
                      % (len(items), _wake_mb(total), WAKE_DIR.name))
            _wake_ready["ok"] = False
            if _wake_installed(python):
                _wake_say("كل المكتبات شغالة.")
            else:
                _wake_say("لسه فيه حاجة ناقصة بعد التثبيت، هستنى وأجرب تاني.")
            return ""
        lowered = blob.lower()
        if any(hint in lowered for hint in WAKE_FATAL):
            return ("مكتبة onnxruntime مش ليها نسخة تنفع على البايثون اللي عندك. "
                    "اتأكد إن Python 3.12 هو المتثبت وجرب تاني.")
        last = ""
        for line in reversed(blob.splitlines()):
            if line.strip():
                last = line.strip()[:150]
                break
        wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
        _wake_say("لسه بحاول تثبيت المكتبات (محاولة %d). هستنى %d دقيقة وأجرب تاني. آخر خطأ: %s"
                  % (attempt, max(1, wait // 60), last))
        _wake_cancel.wait(wait)


def _wake_timing(payload: str) -> None:
    """أرقام آخر طلب: التسجيل، تحويل الصوت لنص، والإرسال. بالثواني."""
    values = {}
    for part in (payload or "").split():
        if "=" not in part:
            continue
        key, _, value = part.partition("=")
        try:
            values[key.strip()] = float(value)
        except ValueError:
            continue
    if not values:
        return
    total = sum(values.get(key, 0.0) for key in ("rec", "stt", "post"))
    values["total"] = total
    values["at"] = time.time()
    with _lock:
        _state.setdefault("wake", {})["timing"] = values
    log("wake: request rec=%d ms, stt=%d ms, post=%d ms, wake-frame=%d ms, "
        "audio=%d bytes, listener total=%d ms"
        % (values.get("rec", 0.0), values.get("stt", 0.0), values.get("post", 0.0),
           values.get("wake", 0.0), int(values.get("audio", 0)), total))


def _wake_pump(process) -> None:
    """بتقرا مخرجات المستمع سطر سطر لحد ما العملية تقف.

    سطور "@@follow@@" و"@@timing@@" مش بتتعرض للمستخدم: دول بينقلوا حالة
    نافذة المتابعة وأرقام آخر طلب.
    """
    try:
        for line in process.stdout:
            line = (line or "").strip()
            if not line:
                continue
            if line.startswith("@@follow@@"):
                with _lock:
                    _state.setdefault("wake", {})["follow"] = line.endswith("on")
                continue
            if line.startswith("@@timing@@"):
                _wake_timing(line[len("@@timing@@"):])
                continue
            _wake_note_phrase(line)
            _wake_say(line)
    except Exception:
        pass
    try:
        process.wait(timeout=5)
    except Exception:
        pass
    with _lock:
        _wake_process.pop("proc", None)
        listening = (_state.get("wake") or {}).get("status") == "listening"
        _state.setdefault("wake", {})["follow"] = False
    if listening:
        _wake_set("stopped", "الاستماع وقف.")
        _wake_say("الاستماع وقف.")


WAKE_PROBE = (
    "import json, sys, types\n"
    "result = {'ok': True}\n"
    "try:\n"
    "    stub = types.ModuleType('openwakeword.custom_verifier_model')\n"
    "    stub.train_custom_verifier = lambda *a, **k: None\n"
    "    sys.modules['openwakeword.custom_verifier_model'] = stub\n"
    "    import sounddevice\n"
    "    if sys.platform.startswith('win'):\n"
    "        import _sounddevice_data\n"
    "    sounddevice.query_devices()\n"
    "    import numpy, google.genai\n"
    "    from openwakeword.model import Model\n"
    "except ModuleNotFoundError as exc:\n"
    "    result = {'missing': str(getattr(exc, 'name', '') or exc)}\n"
    "except Exception as exc:\n"
    "    result = {'broken': ('%s: %s' % (type(exc).__name__, exc))[:150]}\n"
    "print(json.dumps(result))\n"
)


_wake_probe = {"answer": {}}


def _wake_installed(python) -> bool:
    """هل المكتبات وملفات الموديل موجودة؟ بنسأل بايثون 3.12 نفسه."""
    if _wake_ready.get("ok"):
        return True
    for filename in WAKE_MODEL_FILES:
        if not (WAKE_DIR / filename).exists():
            _wake_probe["answer"] = {"missing": filename}
            return False
    try:
        result = subprocess.run(
            python + ["-c", WAKE_PROBE],
            capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        return False
    if result.returncode == 0:
        answer = {}
        try:
            answer = json.loads((result.stdout or "").strip().splitlines()[-1])
        except Exception:
            answer = {}
        if not isinstance(answer, dict) or not answer:
            # المخرجات مش JSON واضح: بنمشي على كود الخروج وبس
            _wake_probe["answer"] = {}
            _wake_ready["ok"] = True
            return True
        _wake_probe["answer"] = answer
        if answer.get("missing"):
            return False
        if answer.get("broken"):
            # متثبتة بس مش راضية تتحمل: مفيش فايدة نعيد التثبيت، بنشغّل
            # المستمع وهو بيقول السبب في سطر واضح.
            _wake_say("المكتبات متثبتة بس مش راضية تتحمل: %s" % answer["broken"])
            _wake_ready["ok"] = True
            return True
        _wake_ready["ok"] = True
        return True
    return False


def _wake_launch(python):
    """بتشغّل المستمع كعملية مخفية. بترجع العملية، أو None لو مش قادرة."""
    env = dict(os.environ)
    keys = _read_keys()
    if keys:
        env["GEMINI_API_KEY"] = keys[0]
    # ويندوز بيفتح مخرجات العملية على cp1252؛ بنجبر UTF-8 من البيئة ومن
    # فك الترميز هنا، عشان العربي يطلع سليم مهما كان إعداد الجهاز.
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    command = python + [str(WAKE_DIR / WAKE_SCRIPT), "--port", str(_server_port["port"]),
                        "--model", MODEL, "--phrase", WAKE_PHRASE,
                        "--model-dir", str(WAKE_DIR),
                        "--vosk-dir", str(WAKE_MODELS_DIR / ARABIC_DIRS[0])]
    try:
        process = subprocess.Popen(
            command, cwd=str(WAKE_DIR), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception as exc:
        _wake_say("مش قادر أشغّل الاستماع (%s)." % type(exc).__name__)
        return None
    with _lock:
        _wake_process["proc"] = process
    return process


def _wake_wait(gen: int, seconds: float) -> bool:
    """بتستنى، وبترجع True لو الاستماع اتوقف أو اتشغّل من جديد."""
    waited = 0.0
    step = 0.5
    while waited < seconds:
        if not _wake_alive(gen):
            return True
        _wake_cancel.wait(step)
        waited += step
    return not _wake_alive(gen)


def _wake_supervisor(gen: int = 0) -> None:
    """بتشغّل الاستماع لوحدها من غير أي زرار.

    لو المكتبات ناقصة بتنزّلها وتثبتها، وبعدها تشغّل المستمع. ولو المستمع وقف
    (مايك مشغول مثلًا) أو النت قطع، بتستنى وتعيد من غير ما تطلب من حد يدوس.
    الحاجات اللي مش هتتحل بإعادة المحاولة بس هي اللي بتوقفها: مفيش بايثون
    3.12، أو مفيش نسخة onnxruntime تنفع على الجهاز.
    """
    attempt = 0
    while _wake_alive(gen):
        attempt += 1
        _wake_set("preparing")
        problem = _wake_write_listener()
        if problem:
            _wake_set("error", problem)
            _wake_say(problem)
            return
        python = _wake_python()
        if python:
            _wake_note_python(python[0])
        if not python:
            message = ("محتاج Python 3.12 على الجهاز عشان الاستماع يشتغل. "
                       "ثبّته من python.org، والبرنامج هيشغّل الاستماع لوحده بعدها.")
            _wake_set("error", message)
            _wake_say(message)
            return
        problem = _wake_extract_models()
        if problem:
            _wake_set("error", problem)
            _wake_say(problem)
            return
        if not _wake_installed(python):
            _wake_set("installing")
            _wake_say("ناقص ملفات الاستماع، بنزّلها لوحدنا…")
            problem = _wake_install(python)
            if problem:
                _wake_set("error", problem)
                _wake_say(problem)
                return
            if not _wake_alive(gen):
                break
            problem = _wake_extract_models()
            if problem:
                _wake_set("error", problem)
                _wake_say(problem)
                return
            if not _wake_installed(python):
                wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
                _wake_say("لسه ناقص حاجة في المكتبات. هستنى %d دقيقة وأجرب تاني."
                          % max(1, wait // 60))
                if _wake_wait(gen, wait):
                    break
                continue
            _wake_ready["ok"] = True
        if not _wake_alive(gen):
            break
        # فحص أخير بنفس البايثون اللي هنشغّل بيه، قبل ما نقول إننا جاهزين
        _wake_ready["ok"] = False
        if not _wake_installed(python):
            wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
            _wake_say("المكتبات مش مظبوطة على البايثون اللي هنشغّل بيه (%s). هستنى وأجرب تاني."
                      % python[0])
            if _wake_wait(gen, wait):
                break
            continue
        _wake_ready["ok"] = True
        _wake_save_python(python[0])
        _wake_set("preparing")
        process = _wake_launch(python)
        if process is None:
            wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
            _wake_say("هستنى %d دقيقة وأجرب أشغّله تاني." % max(1, wait // 60))
            if _wake_wait(gen, wait):
                break
            continue
        _wake_set("listening")
        _wake_say("الاستماع شغال.")
        # العربي بينزل في الخلفية من غير ما يعطّل الإنجليزي
        if not _arabic["ready"] and not _arabic["started"]:
            _arabic["started"] = True
            threading.Thread(target=_wake_arabic_worker, daemon=True).start()
            threading.Thread(target=_wake_phrase_loop, daemon=True).start()
        _wake_pump(process)
        if not _wake_alive(gen):
            break
        wait = WAKE_WAITS[attempt - 1] if attempt <= len(WAKE_WAITS) else WAKE_WAIT_MAX
        _wake_set("preparing")
        _wake_say("الاستماع وقف. هستنى %d دقيقة وأشغّله تاني لوحده." % max(1, wait // 60))
        if _wake_wait(gen, wait):
            break
    _wake_clear_progress()
    if not _wake_alive(gen) and not _wake_gen["paused"]:
        _wake_set("stopped", "")


def _wake_supervisor_safe(gen: int = 0) -> None:
    """غلاف حوالين المشرف: لو حصل أي خطأ مش متوقع جواه، بنسجله ونستنى
    ونرجّع نشغّله تاني، بدل ما الاستماع يموت للسنة كلها."""
    while _wake_alive(gen):
        try:
            _wake_supervisor(gen)
            return
        except Exception as exc:                    # noqa: BLE001
            log("wake: supervisor crashed %s: %s" % (type(exc).__name__, exc))
            _wake_say("حصلت مشكلة في الاستماع (%s). هستنى دقيقة وأجرب تاني."
                      % type(exc).__name__)
            if _wake_wait(gen, 60):
                return


# ------------------------------------------------ ليه الصوت مش شغال؟
# المستخدم مابيشوفش اللوج، فالبرنامج لازم يشرح نفسه. الفحص ده بيمشي على
# أول حاجة غلط وبيطلعها في جملة واحدة بالمصري، وبيتكرر كل ٣٠ ثانية طول ما
# الاستماع مش شغال.
VOICE_CHECK_SECONDS = 30.0
_voice_check_cache = {"at": 0.0, "data": None}


def _voice_probe_mic(python):
    """بتسأل بايثون المستمع نفسه عن المايك الافتراضي (اسمه ومعدل التسجيل)."""
    exe = (python or [sys.executable])[-1]
    if os.name != "nt" or not exe:
        return None, ""
    code = ("import json, sounddevice as sd;"
            "d = sd.query_devices(kind='input');"
            "print(json.dumps({'name': str(d['name']),"
            " 'rate': float(d['default_samplerate'])}))")
    try:
        result = subprocess.run([exe, "-c", code], capture_output=True, text=True,
                                timeout=25, encoding="utf-8", errors="replace",
                                creationflags=CREATE_NO_WINDOW)
    except Exception as exc:                       # noqa: BLE001
        return None, "مقدرتش أسأل عن المايك (%s)" % type(exc).__name__
    if result.returncode != 0:
        text = (result.stderr or "").strip().splitlines()
        return None, (text[-1][:200] if text else "المايك مش راضي يفتح")
    try:
        return json.loads((result.stdout or "").strip().splitlines()[-1]), ""
    except Exception:
        return None, "رد غير مفهوم من فحص المايك"


def _voice_check(force: bool = False) -> dict:
    """بترجع {ok, line, listening, details} — سطر واحد يقول أول حاجة غلط."""
    now = time.time()
    cached = _voice_check_cache.get("data")
    if cached and not force and now - _voice_check_cache["at"] < VOICE_CHECK_SECONDS:
        return cached
    with _lock:
        wake = dict(_state.get("wake") or {})
    status = str(wake.get("status") or "")
    listening = status == "listening"
    details = []
    line = ""

    python = _wake_python() or [sys.executable]
    exe = python[-1] if python else sys.executable
    details.append("بايثون المستمع: %s" % exe)

    if not listening:
        if not exe or not os.path.isfile(exe):
            line = ("البايثون اللي بيشغل الاستماع مش موجود (%s). "
                    "ثبّت 3.12 أو شيل الملف windows-use-wake\wake_python.txt." % exe)
        else:
            version = _wake_python_version(exe) or ""
            details.append("نسخته: %s" % (version or "مش معروفة"))
            if not version.startswith("3.12"):
                line = ("البايثون اللي بيشغل الاستماع نسخته %s ولازم 3.12. "
                        "شيل windows-use-wake\wake_python.txt وجرّب تاني."
                        % (version or "مش معروفة"))
        if not line:
            missing = []
            try:
                missing = _wake_missing(python)
            except Exception:
                missing = []
            if missing:
                line = ("لسه محتاج ينزّل %d ملف للاستماع. سيبه شغال وهو بينزّلهم لوحده."
                        % len(missing))
        if not line:
            absent = [name for name in WAKE_MODEL_FILES
                      if not (WAKE_MODELS_DIR / name).exists()]
            if absent:
                line = "ملفات نداء الاسم ناقصة (%s)." % ", ".join(absent[:2])
        if not line:
            arabic = WAKE_MODELS_DIR / ARABIC_DIRS[0]
            details.append("موديل العربي: %s (%s)" % (
                arabic, "موجود" if arabic.is_dir() else "ناقص"))
            if not arabic.is_dir():
                line = ("موديل العربي مش موجود في %s. سيبه ينزّله لوحده أو "
                        "جرّب تاني بعد شوية." % WAKE_MODELS_DIR)
        if not line:
            device, why = _voice_probe_mic(python)
            if device:
                details.append("المايك: %s" % device.get("name"))
            else:
                details.append("المايك: مش متاح (%s)" % why)
                low = (why or "").lower()
                if any(word in low for word in ("no default", "no input", "not found",
                                                "invalid device", "no device")):
                    line = ("مفيش مايك متاح: %s. وصّل مايك أو علّم عليه كجهاز "
                            "إدخال افتراضي من إعدادات الصوت." % (why or "الجهاز مش لاقي مايك"))
                elif any(word in low for word in ("busy", "in use", "unavailable",
                                                  "-9996", "unanticipated")):
                    line = ("المايك مش راضي يفتح، غالبًا مستخدم من برنامج تاني. "
                            "اقفل البرامج اللي بتسجل صوت وجرّب تاني.")
                else:
                    line = "مفيش مايك متاح: %s" % (why or "الجهاز مش لاقي مايك")
        if not line and status == "error" and wake.get("message"):
            line = str(wake["message"])[:300]
        if not line and status not in ("stopped", "paused"):
            line = "الاستماع واقف. دوس «جرّب تاني» فوق."

    data = {"ok": not line, "line": line, "listening": listening,
            "status": status, "details": details, "at": now}
    _voice_check_cache["data"] = data
    _voice_check_cache["at"] = now
    if line:
        log("voice check: " + line)
    return data


def _voice_check_loop() -> None:
    """كل ٣٠ ثانية طول ما الاستماع مش شغال، بنعيد الفحص ونحدّث الصفحة."""
    while True:
        try:
            with _lock:
                status = str((_state.get("wake") or {}).get("status") or "")
            if status != "listening":
                _voice_check(force=True)
        except Exception as exc:                   # noqa: BLE001
            log("voice check failed (%s)" % exc)
        time.sleep(VOICE_CHECK_SECONDS)


def _wake_start() -> bool:
    """بتشغّل الاستماع (عند فتح البرنامج، أو لما تدوس شغّل بعد قف)."""
    if not VOICE:
        return False
    with _lock:
        wake = _state.setdefault("wake", {})
        if wake.get("status") in ("installing", "listening", "preparing"):
            return False
        _wake_gen["value"] += 1
        gen = _wake_gen["value"]
        _wake_gen["paused"] = False
        wake["status"] = "preparing"
        wake["message"] = ""
        wake["lines"] = []
        wake["progress"] = None
        wake["phrase"] = WAKE_PHRASE
        wake["follow"] = False
        wake["started_at"] = time.time()
        wake["paused"] = False
    _wake_cancel.clear()
    _awake_on()          # الجهاز مش بينام طول ما إحنا بنسمع
    threading.Thread(target=_wake_supervisor_safe, args=(gen,), daemon=True).start()
    return True


def _wake_autostart() -> None:
    """الاستماع بيشتغل لوحده أول ما البرنامج يفتح، مفيش زرار بيشغّله."""
    if not VOICE:
        log("wake: off (VOICE = False)")
        return
    # بنستنى فحص التحديث يخلص، عشان ما نبقاش بننزّل وقت إعادة التشغيل
    if not _update_check_done.wait(25):
        log("wake: update check took too long, starting anyway")
    if os.environ.get("WINDOWS_USE_GUI_NO_WAKE") == "1":
        log("wake: autostart off (WINDOWS_USE_GUI_NO_WAKE=1)")
        return
    if os.name != "nt":
        return
    if _wake_start():
        log("wake: autostart")


def _wake_stop() -> None:
    """بتوقف الاستماع مؤقتاً. زرار "شغّل" بيرجّعه على طول من غير ما تقفل البرنامج."""
    with _lock:
        _wake_gen["paused"] = True
        _wake_gen["value"] += 1        # المشرف القديم بيموت
        wake = _state.setdefault("wake", {})
        wake["follow"] = False
        wake["paused"] = True
    _wake_cancel.set()
    _awake_off()         # نسيب الجهاز يرجع لطبيعته وقت الإيقاف
    with _lock:
        process = _wake_process.pop("proc", None)
    _wake_clear_progress()
    _wake_set("paused", "متوقف مؤقتاً. دوس شغّل يرجع يسمع.")
    if process is not None:
        try:
            process.terminate()
        except Exception:
            pass
        try:
            process.wait(timeout=5)
        except Exception:
            pass
    _wake_say("الاستماع وقف مؤقتاً. دوس شغّل يرجع.")


def _fetch_remote(name: str) -> bytes:
    """بينزّل ملف من آخر نسخة على جيتهاب."""
    url = RAW_BASE + name
    request = urllib.request.Request(url, headers={"User-Agent": "windows-use-gui"})
    with urllib.request.urlopen(request, timeout=UPDATE_TIMEOUT) as response:
        return response.read()


def _check_download(name: str, data: bytes) -> str:
    """بنتأكد إن الملف اللي نزل سليم قبل ما نلمس الملفات اللي على الجهاز."""
    if not data or len(data) < 500:
        return "الملف اللي نزل ناقص، فمفيش حاجة اتغيرت."
    try:
        # utf-8-sig لأن ملفاتنا بتبدأ بعلامة BOM، وPython مابيشيلهاش لوحده
        # لما بنحوّل النص بنفسنا.
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "الملف اللي نزل مش سليم، فمفيش حاجة اتغيرت."
    if name == "app.py":
        if APP_MARKER not in text:
            return "الملف اللي نزل مش ملف البرنامج بتاعنا، فمفيش حاجة اتغيرت."
        if "def main(" not in text or "__main__" not in text:
            return "الملف اللي نزل ناقص، فمفيش حاجة اتغيرت."
    else:
        if INDEX_MARKER not in text:
            return "ملف الصفحة اللي نزل مش ملفنا، فمفيش حاجة اتغيرت."
        if "</html>" not in text or len(text) < 3000:
            return "ملف الصفحة اللي نزل ناقص، فمفيش حاجة اتغيرت."
    return ""


def _write_atomic(target: Path, data: bytes) -> None:
    """بيكتب الملف الجديد جنبه الأول، وبعدين بيستبدله في خطوة واحدة."""
    temp = target.with_name(target.name + ".new")
    temp.write_bytes(data)
    os.replace(str(temp), str(target))


TRUST_FILE = BASE_DIR / ".update_trust"
PIN_PATTERN = re.compile(r"^PIN_INDEX_SHA256\s*=\s*\"([0-9a-f]{64})\"", re.M)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data or b"").hexdigest()


def _is_elevated() -> bool:
    """البرنامج شغال بصلاحية أدمن؟ التحديث مابيشتغلش خالص في الحالة دي.

    البرنامج بيطلب أدمن في حاجة واحدة بس (زرار إيدج)، ولو التحديث اشتغل في
    السياق المرتفع ده كان أي ملف نزل هيشتغل بصلاحيات أعلى من اللازم.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _trust_read() -> dict:
    try:
        data = json.loads(TRUST_FILE.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(name): str(value) for name, value in data.items()}


def _trust_write(pairs: dict) -> None:
    try:
        TRUST_FILE.write_text(json.dumps(pairs, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    except OSError as exc:
        log("update: could not write the trust file (%s)" % exc)


def _trust_seed() -> dict:
    """البصمة اللي بتحكم: بصمة الملفات اللي على الجهاز (النسخة اللي هو مسطّبها).

    أول مرة بتتسجل لوحدها، وبعد كده أي نسخة جديدة لازم تتوافق عليها الأول،
    وأي تغيير في أي ملف بعد كده بيتحسب نسخة جديدة مش بتتكتب لوحدها.
    """
    trust = _trust_read()
    if trust:
        return trust
    for name in UPDATE_FILES:
        try:
            trust[name] = _sha256((BASE_DIR / name).read_bytes())
        except OSError:
            pass
    if trust:
        _trust_write(trust)
        log("update: trusted the files on this machine")
    return trust


def _verify_pair(remote: dict) -> str:
    """بتتأكد إن الملفين اللي نزلوا سليمين ومتوافقين مع بعض. '' يعني تمام.

    1) كل ملف لازم يكون ملف البرنامج فعلًا (العلامة جواه) وطوله معقول.
    2) app.py لازم يتصرّف كـPython سليم قبل ما يتكتب على الجهاز.
    3) البصمة المثبّتة جوه app.py اللي نزل لازم تطابق index.html اللي نزل
       معاه بالظبط، فالملفين مايتنزّلوش من نسختين مختلفتين ولا واحد ناقص.
    """
    for name, data in remote.items():
        problem = _check_download(name, data)
        if problem:
            return problem
    try:
        source = (remote.get("app.py") or b"").decode("utf-8-sig")
        compile(source, "app.py", "exec")
    except Exception:
        return "الملف اللي نزل مش سليم، فمفيش حاجة اتغيرت."
    pin = PIN_PATTERN.search(source)
    if not pin:
        return "النسخة اللي نزلت مش متحققة (مفيش بصمة جواها)، فمفيش حاجة اتغيرت."
    if pin.group(1) != _sha256(remote.get("index.html") or b""):
        return "الملفين اللي نزلوا مش من نفس النسخة، فمفيش حاجة اتغيرت."
    return ""


def _local_pair_ok() -> bool:
    """الملفين اللي على الجهاز من نفس النسخة؟

    لو لأ (تحديث نزل نصه، أو ملف اتغيّر لوحده)، يبقى الجهاز في حالة نص-نص،
    وبنصلّحها لوحدنا بدل ما نستنى دوسة على زرار ممكن مايكونش موجود أصلًا
    في الصفحة القديمة.
    """
    try:
        source = (BASE_DIR / "app.py").read_bytes().decode("utf-8-sig")
        pin = PIN_PATTERN.search(source)
        if not pin:
            return False
        return pin.group(1) == _sha256((BASE_DIR / "index.html").read_bytes())
    except Exception:
        return False


def _update_now(approve: bool = False):
    """بينزّل ملفات البرنامج من الريبو ويتحقق منها قبل أي استبدال.

    بترجع (الحالة، الرسالة): same / pending / updated / error.
    - نفس البصمة اللي متسجلة: same.
    - نسخة جديدة سليمة ومتحققة: pending، وبتستنى المستخدم يدوس «ثبّت».
    - أي مشكلة في التحقق: error، والملفات اللي على الجهاز مابتتلمسش.

    الحدود مقصودة وثابتة: الملفين اللي في UPDATE_FILES بس (app.py و
    index.html)، بأسمائهم بالظبط، من نفس الريبو. البرنامج مش بيقرا ولا
    بينفّذ أي ملف تاني من الريبو، ومش بياخد أوامر ولا تعليمات من هناك.
    """
    if _is_elevated():
        return "error", ("البرنامج شغال بصلاحية أدمن، ومش بحدّث نفسه في الحالة دي. "
                         "اقفله وافتحه عادي.")
    remote = {}
    try:
        for name in UPDATE_FILES:
            remote[name] = _fetch_remote(name)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "error", "النسخة الجديدة مش موجودة على السيرفر. جرب تاني بعد شوية."
        return "error", "السيرفر رد بخطأ (%s). جرب تاني بعد شوية." % exc.code
    except Exception:
        return "error", "مفيش اتصال بالإنترنت. اتأكد من الشبكة وجرب تاني."

    problem = _verify_pair(remote)
    if problem:
        log("update: refused (%s)" % problem)
        return "error", problem

    hashes = {name: _sha256(data) for name, data in remote.items()}
    trust = _trust_seed()
    if trust and all(trust.get(name) == hashes.get(name) for name in UPDATE_FILES):
        return "same", ""

    short = hashes.get("app.py", "")[:8]
    repair = not _local_pair_ok()
    if repair:
        log("update: the files on this machine are not a matched pair, repairing")
    if not approve and not repair:
        with _lock:
            _state["update"] = {
                "message": "",
                "pending": {"hashes": hashes, "short": short, "at": time.time()},
            }
        log("update: version %s is waiting for approval" % short)
        return "pending", short

    with _lock:
        pending = (_state.get("update") or {}).get("pending") or {}
    shown = (pending.get("hashes") or {}).get("app.py") or ""
    if shown and shown != hashes.get("app.py"):
        with _lock:
            _state["update"] = {
                "message": "النسخة اللي على السيرفر اتغيّرت. دوس «تحديث» تاني عشان تشوف الجديدة.",
                "pending": None,
            }
        log("update: the file changed between showing and applying it")
        return "error", "النسخة اللي على السيرفر اتغيّرت. دوس «تحديث» تاني عشان تشوف الجديدة."

    changed = []
    for name, data in remote.items():
        target = BASE_DIR / name
        try:
            current = target.read_bytes()
        except OSError:
            current = b""
        if current != data:
            changed.append((target, data))
    if not changed:
        _trust_write(hashes)
        with _lock:
            _state["update"] = {"message": "", "pending": None}
        return "same", ""

    try:
        for target, data in changed:
            if target.exists():
                backup = target.with_name(target.name + ".bak")
                backup.write_bytes(target.read_bytes())
            _write_atomic(target, data)
    except OSError as exc:
        log("update failed: %s" % exc)
        return "error", "مش قادر أكتب الملفات الجديدة على الجهاز. جرب تاني."

    _trust_write(hashes)
    with _lock:
        _state["update"] = {"message": "فيه نسخة جديدة، بحدّث…", "pending": None}
    names = ",".join(target.name for target, _ in changed)
    log("updated from GitHub (version %s, approved): %s" % (short, names))
    return "updated", names


_started_at = time.time()
_update_check_done = threading.Event()
AUTO_UPDATE_INTERVAL = 900      # فحص تاني كل ربع ساعة، بس لو الجهاز فاضي خالص


def _update_busy() -> str:
    """سبب إن التحديث مش مناسب دلوقتي، أو '' لو ينفع نحدّث."""
    with _lock:
        if _state.get("status") == "running":
            return "فيه مهمة شغالة"
        if _state.get("batch_active"):
            return "فيه قائمة شغالة"
        wake = _state.get("wake") or {}
        if wake.get("progress"):
            return "فيه تحميل شغال"
        if wake.get("status") in ("installing", "preparing"):
            return "بثبّت ملفات الاستماع"
        if wake.get("status") == "listening":
            return "الاستماع شغال"
    return ""


def _auto_update(server) -> None:
    """بيسأل لو فيه نسخة جديدة ويعرضها في الصفحة. مابيثبتش لوحده.

    التثبيت بقى بموافقة: الصفحة بتقول «فيه نسخة جديدة جاهزة» وبتبين بصمتها،
    وهو بيدوس «ثبّت النسخة الجديدة». كده مفيش أي كود جديد بيتنفذ على جهازه
    من غير ما هو يعرف.
    """
    status, message = _update_now()
    if status == "pending":
        log("auto-update: version %s is waiting for approval" % message)
    elif status == "error":
        log("auto-update: %s" % message)


def _auto_update_boot(server) -> None:
    """أول ما البرنامج يفتح: بنشوف النسخة الجديدة قبل ما أي حاجة تبدأ."""
    try:
        if os.environ.get("WINDOWS_USE_GUI_NO_AUTO_UPDATE") == "1":
            log("auto-update: off")
            return
        _auto_update(server)
    except Exception as exc:                     # noqa: BLE001
        log("auto-update failed: %s" % exc)
    finally:
        _update_check_done.set()


def _auto_update_loop(server) -> None:
    """فحص كل ربع ساعة، وبيتخطى لو فيه أي شغل شغال."""
    while not _restart_requested.is_set():
        time.sleep(AUTO_UPDATE_INTERVAL)
        if _restart_requested.is_set():
            return
        reason = _update_busy()
        if reason:
            log("auto-update: skipped (%s)" % reason)
            continue
        try:
            _auto_update(server)
        except Exception as exc:                 # noqa: BLE001
            log("auto-update failed: %s" % exc)


_restart_requested = threading.Event()


def _request_restart(server) -> None:
    """بنسيب رد التحديث يوصل للمتصفح الأول، وبعدين نقفل السيرفر.

    الافتتاح نفسه بيحصل في main() بعد ما السيرفر يقفل، عشان مفيش نسختين
    يتخانقوا على نفس البورت.
    """
    time.sleep(0.5)
    _restart_requested.set()
    try:
        server.shutdown()
    except Exception:
        pass


def _instance_lock():
    """قفل واحد للبرنامج: نسختين مش بيشتغلوا في نفس الوقت، فالتحديث
    وإعادة التشغيل مش بينتج عنهم نسختين."""
    path = BASE_DIR / "windows-use-gui.lock"
    for _ in range(60):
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


# الجلسة: بتتفتح من أي مكان بـCtrl+Shift+Space، وبتتقفل بنفس المفتاح.
# الصفحة بتقرا الحالة دي وبتفوّس على خانة الطلب لوحدها.
_session = {"open": False}
_double_esc = {"last": 0.0}
_hotkey_last = {"at": 0.0, "listen": 0.0}
HOTKEY_GAP = 0.5             # أقل مدة بين ضغطتين للهوت كي
# F9 وCtrl+Shift+L بيتسجلوا على ويندوز كله، مش على الصفحة بس. كل ضغطة
# بتزوّد الرقم ده، والصفحة بتشوفه في /api/state وتبدّل السمع (تشغّل/توقف).
_listen_seq = {"value": 0}


def _listen_hotkey(which: int) -> None:
    """F9 (أو Ctrl+Shift+L) من أي مكان في ويندوز: نجيب الصفحة قدامنا ونسمّع.

    لو المتصفح مش شغال خالص بنفتح الصفحة، ولو الصفحة مفتوحة ورا برنامج تاني
    بنجيبها قدام، وبعد كده بنقولها تبدأ تسمع. الضغطة التانية بتوقف.
    """
    name = "F9" if which == 3 else "Ctrl+Shift+L"
    try:
        log("listen hotkey pressed (%s)" % name)
        _session_set(True)               # بيفتح الصفحة لو مش مفتوحة
        _focus_browser_window()          # ويجيبها قدام لو مفتوحة ورا حاجة
        with _lock:
            _listen_seq["value"] += 1
            _state["listen"] = {"seq": _listen_seq["value"], "at": time.time(),
                                "source": name}
    except Exception as exc:                       # noqa: BLE001
        log("listen hotkey failed (%s)" % exc)
DOUBLE_ESC_SECONDS = 1.2


# ------------------------------------------------ التشغيل مع الويندوز
# مفتاح واحد في Run بتاع المستخدم، بيتشال بنفس السهولة. مابنلمسش أي حاجة
# تانية في الستارتب بتاعته.
STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_NAME = "WindowsUseGUI"
_page_seen = {"at": 0.0}


def _pythonw() -> str:
    """بايثون من غير نافذة أوامر، لو موجود — وبنفضّل المحفوظ (3.12)."""
    exe = sys.executable or "python"
    saved = _wake_python_saved() if os.name == "nt" else None
    if saved:
        exe = saved[-1]
    if os.name == "nt":
        candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(candidate):
            return candidate
    return exe


def _startup_command() -> str:
    return '"%s" "%s" --background' % (_pythonw(), APP_FILE)


def _startup_get() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY) as key:
            value, _ = winreg.QueryValueEx(key, STARTUP_NAME)
        return bool(value)
    except Exception:
        return False


def _startup_command_ok() -> str:
    """أمر التشغيل مع الويندوز، أو نص فاضي لو البايثون أو app.py مش موجودين.

    مستحيل نكتب في الريجستري أمر بيشاور على ملف مش موجود: ده بيخلي الويندوز
    يحاول يشغّل حاجة وهمية كل مرة، والبرنامج مايقومش خالص.
    """
    exe = _pythonw()
    if not exe or not os.path.isfile(exe):
        return ""
    if not APP_FILE.exists():
        return ""
    return _startup_command()


def _startup_set(open_it: bool) -> bool:
    """بتضيف أو بتشيل تشغيل البرنامج مع الويندوز. بترجع الحالة اللي اتطبقت."""
    if os.name != "nt":
        return False
    command = ""
    if open_it:
        command = _startup_command_ok()
        if not command:
            log("startup: not written, interpreter missing (%s)" % _pythonw())
            _diag_set("startup", False,
                      "البايثون مش موجود: %s" % _pythonw())
            with _lock:
                _state["startup"] = _startup_get()
            return _startup_get()
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if open_it:
                winreg.SetValueEx(key, STARTUP_NAME, 0, winreg.REG_SZ, command)
                log("startup: on (%s)" % command)
            else:
                try:
                    winreg.DeleteValue(key, STARTUP_NAME)
                    log("startup: off")
                except FileNotFoundError:
                    pass
    except Exception as exc:                       # noqa: BLE001
        log("startup: failed (%s)" % exc)
        return _startup_get()
    with _lock:
        _state["startup"] = _startup_get()
    return _startup_get()


def _startup_refresh() -> None:
    """لو المستخدم نقل مجلد البرنامج، القيمة القديمة في الريجستري بتبقى بتشاور
    على ملف مش موجود. بنكتب المسار الصح كل مرة البرنامج يقوم."""
    if os.name != "nt" or not _startup_get():
        _diag_set("startup", False, "مش متسجل" if os.name == "nt" else "ويندوز بس")
        return
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0,
                            winreg.KEY_READ) as key:
            old, _ = winreg.QueryValueEx(key, STARTUP_NAME)
    except Exception as exc:                       # noqa: BLE001
        _diag_set("startup", False, "قراءة الريجستري فشلت (%s)" % type(exc).__name__)
        return
    wanted = _startup_command_ok()
    if not wanted:
        # البايثون اللي في القيمة القديمة اتشال من الجهاز: بنشيل القيمة الميتة
        # بدل ما نسيب ويندوز يحاول يشغّل حاجة مش موجودة.
        log("startup: stored value points at a missing interpreter, removing it (%s)"
            % (old or ""))
        _startup_set(False)
        _diag_set("startup", False,
                  "اتشالت قيمة قديمة بتشاور على بايثون مش موجود؛ مش لاقي 3.12")
        return
    if (old or "").strip() != wanted:
        log("startup: path changed, rewriting (%s -> %s)" % (old, wanted))
        _startup_set(True)
    ok = _startup_get() and APP_FILE.exists()
    _diag_set("startup", bool(ok), "" if ok else "المسار أو الملف مش موجود: %s" % wanted)


def _startup_first_run() -> None:
    """أول مرة: بنشغّله مع الويندوز لوحده، من غير ما نسأل."""
    with _lock:
        _state["startup"] = _startup_get()
    marker = BASE_DIR / "startup_asked.txt"
    if marker.exists():
        return
    try:
        marker.write_text("1", encoding="utf-8")
    except Exception:
        pass
    if not _startup_get():
        _startup_set(True)


def _session_set(open_it: bool) -> None:
    _session["open"] = bool(open_it)
    with _lock:
        _state["session"] = {"open": bool(open_it), "at": time.time()}
    log("session: %s" % ("open" if open_it else "closed"))
    if open_it and time.time() - _page_seen["at"] > 15:
        # مفيش صفحة مفتوحة: بنفتحها في المتصفح الافتراضي
        url = "http://%s:%d/" % (HOST, _server_port["port"])
        log("session: opening the page (%s)" % url)
        _open_browser(url)


def toggle_session() -> bool:
    """بتفتح وتقفل الجلسة. بترجع الحالة الجديدة."""
    _session_set(not _session["open"])
    return _session["open"]


def panic() -> None:
    """Esc مرتين: بتوقف أي شغل وتقفل الجلسة على طول."""
    log("panic: stop everything")
    cancel_task()
    _session_set(False)


def _esc_hotkey() -> None:
    """Esc بيوقف المهمة حتى لو الصفحة مش في المقدمة (ويندوز بس).

    RegisterHotKey من غير أي مكتبة زيادة؛ لو فشل (مفتاح محجوز مثلًا) بنكمل
    عادي، والصفحة نفسها فيها Esc كمان لما تكون في المقدمة.
    """
    if os.name != "nt":
        return
    user32 = None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        # MOD_NOREPEAT: الضغطة الواحدة ما تتكررش لو إيده فضلت على المفتاح.
        MOD_NOREPEAT = 0x4000
        session_ok = bool(user32.RegisterHotKey(
            None, 2, 0x0002 | 0x0004 | MOD_NOREPEAT, 0x20))
        # 0x0002 = Ctrl، 0x0004 = Shift، 0x20 = Space
        if session_ok:
            log("session hotkey: Ctrl+Shift+Space registered")
        else:
            log("session hotkey: already taken (Ctrl+Shift+Space)")
            _diag_set("hotkey", False, "Ctrl+Shift+Space محجوز لبرنامج تاني")
        # F9 وCtrl+Shift+L: على ويندوز كله، عشان يشتغلوا وانت في أي برنامج،
        # حتى لو المتصفح مقفول. لو واحد منهم محجوز بنقولها في الصفحة بسطر واحد
        # بدل ما يفشل من غير ما حد يعرف.
        f9_ok = bool(user32.RegisterHotKey(None, 3, MOD_NOREPEAT, 0x78))   # VK_F9
        ctrl_l_ok = bool(user32.RegisterHotKey(
            None, 4, 0x0002 | 0x0004 | MOD_NOREPEAT, 0x4C))                # VK_L
        log("listen hotkeys: F9 %s, Ctrl+Shift+L %s"
            % ("ok" if f9_ok else "taken", "ok" if ctrl_l_ok else "taken"))
        _diag_set("hotkey_f9", f9_ok, "" if f9_ok else "F9 محجوز لبرنامج تاني")
        _diag_set("hotkey_ctrl_l", ctrl_l_ok,
                  "" if ctrl_l_ok else "Ctrl+Shift+L محجوز لبرنامج تاني")
        if not f9_ok:
            line = ("زرار F9 مش متسجل على ويندوز (برنامج تاني واخده). "
                    "السمع شغال من الصفحة نفسها لما تكون في المقدمة.")
            if not ctrl_l_ok:
                line = ("F9 وCtrl+Shift+L مش متسجلين على ويندوز (برامج تانية "
                        "واخداهم). السمع شغال من الصفحة نفسها.")
            with _lock:
                _state["hotkey_error"] = line
        # Esc: بنسمعه من هوك على الكيبورد، مش RegisterHotKey. الـRegisterHotKey
        # بياكل المفتاح من كل البرامج التانية (Esc كان بيقف في كل حاجة).
        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                                      wintypes.WPARAM, wintypes.LPARAM)

        def on_key(code, wparam, lparam):
            try:
                if code >= 0 and wparam in (0x0100, 0x0104):     # key down
                    info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if info.vkCode == 0x1B:                       # Esc
                        now = time.time()
                        twice = (now - _double_esc["last"]) <= DOUBLE_ESC_SECONDS
                        _double_esc["last"] = now
                        target = panic if twice else cancel_task
                        threading.Thread(target=target, daemon=True).start()
            except Exception as exc:                              # noqa: BLE001
                log("esc hook failed: %s" % exc)
            return user32.CallNextHookEx(None, code, wparam, lparam)

        hook_proc = HOOKPROC(on_key)          # لازم يفضل محتفظ بيه
        hook = user32.SetWindowsHookExW(13, hook_proc, kernel32.GetModuleHandleW(None), 0)
        if hook:
            log("esc hook: watching Esc without blocking it")
            _diag_set("hotkey", session_ok, "" if session_ok else "Esc شغال بس الهوت كي محجوز")
        else:
            log("esc hook failed (%s)" % ctypes.get_last_error())
            _diag_set("hotkey", False, "Esc مش متسجل (فشل الهوك)")
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) != 0:
            if message.message != 0x0312:                 # WM_HOTKEY
                continue
            if message.wParam in (3, 4):
                now = time.time()
                if now - _hotkey_last["listen"] < HOTKEY_GAP:
                    continue
                _hotkey_last["listen"] = now
                # في ثريد لوحده: فتح المتصفح ممكن ياخد ثانية، واللوب لازم يفضل
                # سامع باقي الضغطات.
                threading.Thread(target=_listen_hotkey,
                                 args=(int(message.wParam),), daemon=True).start()
                continue
            if message.wParam == 2:
                # حزام تاني مع MOD_NOREPEAT: ضغطة واحدة في نص ثانية = مرة
                now = time.time()
                if now - _hotkey_last["at"] < HOTKEY_GAP:
                    continue
                _hotkey_last["at"] = now
                log("session hotkey pressed")
                toggle_session()
    except Exception as exc:                              # noqa: BLE001
        log("esc hotkey failed: %s" % exc)
    finally:
        # تحرير المفاتيح قبل ما البرنامج يقفل، عشان مايفضلش ماسك F9 على
        # ويندوز لو النسخة الجديدة فتحت في نفس اللحظة.
        for hotkey_id in (2, 3, 4):
            try:
                if user32 is not None:
                    user32.UnregisterHotKey(None, hotkey_id)
            except Exception:
                pass
        log("hotkeys released")


def _launch_new_instance() -> None:
    """بيفتح نسخة جديدة من البرنامج بنفس البايثون اللي شغال بيه دلوقتي."""
    env = dict(os.environ)
    env["WINDOWS_USE_GUI_NO_BROWSER"] = "1"  # الصفحة المفتوحة هي اللي هتعيد تحميل نفسها
    # نفس البورت اللي الصفحة فاتحة عليه، وعلامة إن ده إعادة تشغيل بعد تحديث:
    # النسخة الجديدة لازم تستنى القديمة تقفل بدل ما تفتكر إن فيه نسخة شغالة وتخرج.
    env["WINDOWS_USE_GUI_PORT"] = str(_server_port["port"])
    env["WINDOWS_USE_GUI_RESTART"] = "1"
    if _is_background():
        env["WINDOWS_USE_GUI_BACKGROUND"] = "1"
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            [sys.executable, str(APP_FILE)],
            cwd=str(BASE_DIR),
            env=env,
            creationflags=flags,
            close_fds=True,
        )
    except Exception as exc:
        log("restart failed: %s" % exc)
        return
    log("restarted with the new version")


# ------------------------------------------------ تقرير للجهاز
# زرار "تقرير" بيكتب ملف واحد جنب app.py فيه كل اللي محتاجينه عشان نعرف
# ليه حاجة مش شغالة على جهازه: البايثون، المكتبات، كل قطعة ويندوز اشتغلت
# ولا لأ وليه، مسارات الصوت، آخر ٢٠٠ سطر من اللوج، وآخر ٢٠ خطأ بتفاصيلهم.
# مفيش أي مفتاح ولا اسم مستخدم كامل جوه الملف.
REPORT_FILE = BASE_DIR / "تقرير.txt"
DIAG_NAMES = (
    ("lock", "نسخة واحدة"),
    ("startup", "التشغيل مع الويندوز"),
    ("hotkey", "الهوت كي وEsc"),
    ("hotkey_f9", "F9 من أي برنامج"),
    ("hotkey_ctrl_l", "Ctrl+Shift+L من أي برنامج"),
    ("pill", "الشريط العائم"),
    ("tray", "أيقونة جنب الساعة"),
    ("pointer", "المؤشر الأزرق"),
    ("awake", "منع النوم"),
)
DIAG_PACKAGES = ("google-genai", "vosk", "sounddevice", "comtypes")


def _diag_clean(text: str) -> str:
    """بتشيل أي مفتاح واسم المستخدم الكامل من نص التقرير."""
    out = text or ""
    try:
        for key in _read_keys():
            key = (key or "").strip()
            if len(key) >= 12:
                out = out.replace(key, "[مفتاح]")
    except Exception:
        pass
    out = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "[مفتاح]", out)
    for name, value in (("USERPROFILE", os.environ.get("USERPROFILE")),
                        ("HOMEPATH", os.environ.get("HOMEPATH")),
                        ("APPDATA", os.environ.get("APPDATA"))):
        if value and len(value) > 6:
            out = out.replace(value, "%%%s%%" % name)
    try:
        import getpass

        user = getpass.getuser()
        if user and len(user) > 2:
            out = out.replace(user, "المستخدم")
    except Exception:
        pass
    return out


def _diag_packages() -> str:
    lines = []
    try:
        from importlib import metadata
    except Exception:
        return "مش قادر أقرا نسخ المكتبات."
    for name in DIAG_PACKAGES:
        try:
            lines.append("- %s %s" % (name, metadata.version(name)))
        except Exception:
            lines.append("- %s (مش متثبت)" % name)
    return "\n".join(lines)


def _diag_models() -> str:
    lines = []
    for label, folder in (("موديل التنبيه (إنجليزي)", None),
                          ("موديل العربي", ARABIC_DIRS[0] if ARABIC_DIRS else None)):
        if folder is None:
            missing = [f for f in WAKE_MODEL_FILES
                       if not (WAKE_MODELS_DIR / f).exists()]
            lines.append("- %s: %s" % (label, "ناقص: " + ", ".join(missing)
                                       if missing else "موجود"))
            continue
        path = WAKE_MODELS_DIR / folder
        lines.append("- %s: %s (%s)" % (label, path,
                                        "موجود" if path.is_dir() else "ناقص"))
    lines.append("- مجلد الموديلات: %s (%s)" % (
        WAKE_MODELS_DIR, "موجود" if WAKE_MODELS_DIR.exists() else "مش موجود"))
    lines.append("- ملف اختيار البايثون: %s" % (WAKE_DIR / "wake_python.txt"))
    return "\n".join(lines)


def _diag_text() -> str:
    """نص التقرير كامل."""
    good, bad = [], []
    for key, label in DIAG_NAMES:
        info = _diag.get(key)
        if info is None:
            bad.append("%s (لسه ماجربش)" % label)
        elif info["ok"]:
            good.append(label)
        else:
            bad.append("%s (%s)" % (label, info["why"] or "فشل"))
    lines = []
    lines.append("تقرير windows-use")
    lines.append("=" * 40)
    lines.append("الوقت: %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("")
    lines.append("اللي شغال: %s" % ("، ".join(good) if good else "مفيش"))
    lines.append("اللي مش شغال: %s" % ("، ".join(bad) if bad else "مفيش، كله شغال"))
    lines.append("")
    lines.append("الجهاز والبايثون")
    lines.append("- ويندوز: %s" % platform_label())
    lines.append("- البايثون الشغال: %s" % sys.version.replace("\n", " "))
    lines.append("- مساره: %s" % sys.executable)
    lines.append("- بايثون الصوت: %s" % _pythonw())
    lines.append("- مجلد البرنامج: %s" % BASE_DIR)
    lines.append("- التقرير بيتكتب في أول مكان ينفع من: %s"
                 % "، ".join(str(t) for t in _diag_targets()))
    lines.append("- البورت: %s" % _server_port["port"])
    lines.append("- المتصفح: %s" % (_browser_exe() or "الافتراضي"))
    lines.append("- الصفحة مفتوحة: %s" % ("أيوه" if time.time() - _page_seen["at"] <= 15
                                          else "لأ (آخر مرة من %d ثانية)"
                                          % (time.time() - _page_seen["at"])))
    lines.append("- ملف المفتاح: %s" % ("موجود" if _read_keys() else "مش موجود"))
    lines.append("")
    lines.append("المكتبات")
    lines.append(_diag_packages())
    lines.append("")
    lines.append("قطع ويندوز")
    for key, label in DIAG_NAMES:
        info = _diag.get(key)
        if info is None:
            lines.append("- %s: لسه ماجربش" % label)
        else:
            lines.append("- %s: %s%s (آخر محاولة %s)" % (
                label, "شغال" if info["ok"] else "مش شغال",
                "" if info["ok"] else " - " + (info["why"] or "من غير سبب"),
                info["at"]))
    lines.append("- التشغيل مع الويندوز: %s" % (
        "مسجل: " + _startup_command() if _startup_get() else "مش مسجل"))
    lines.append("")
    lines.append("الصوت والتنبيه")
    lines.append(_diag_models())
    lines.append("")
    lines.append("آخر ٢٠ خطأ")
    if not _diag_errors:
        lines.append("مفيش أخطاء متسجلة.")
    for item in _diag_errors:
        lines.append("[%s] %s" % (item["at"], item["message"]))
        if item["trace"]:
            lines.append(item["trace"].rstrip())
    lines.append("")
    lines.append("آخر ٢٠٠ سطر من wug.log")
    lines.append(_log_tail(200))
    return _diag_clean("\n".join(lines)) + "\n"


def platform_label() -> str:
    try:
        import platform

        return "%s %s" % (platform.system(), platform.release())
    except Exception:
        return "؟"


def _log_tail(count: int = 200) -> str:
    """آخر عدد أسطر من wug.log من غير ما نقرا الملف كله."""
    try:
        with open(LOG_FILE, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 200000))
            blob = fh.read().decode("utf-8", "replace")
    except OSError as exc:
        return "مش قادر أقرا wug.log (%s)" % type(exc).__name__
    return "\n".join(blob.splitlines()[-count:])


def _diag_targets():
    """أماكن نجرب نكتب فيها التقرير، الأولوية للأقرب للبرنامج.

    فولدر البرنامج مش مضمون: لو البرنامج على الديسكتوب أو في Program Files
    ممكن الكتابة تترفض. عشان كده بعدها LocalAppData وبعدها TEMP.
    """
    targets = [REPORT_FILE]
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if local:
        targets.append(Path(local) / "windows-use-gui" / REPORT_FILE.name)
    temp = os.environ.get("TEMP") or os.environ.get("TMP")
    if temp:
        targets.append(Path(temp) / "windows-use-gui" / REPORT_FILE.name)
    else:
        import tempfile

        targets.append(Path(tempfile.gettempdir()) / "windows-use-gui" / REPORT_FILE.name)
    return targets


def _diag_write():
    """بتكتب التقرير وترجع (المسار، رسالة الخطأ لو فشل كله).

    مابنكتبش في مكان واحد ونسيب المستخدم برسالة "مقدرتش": بنجرب أماكن
    مضمونة، ولو كلها فشلت بنرجّع سبب كل محاولة بالمصري.
    """
    text = _diag_text()
    problems = []
    for target in _diag_targets():
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        except Exception as exc:                   # noqa: BLE001
            reason = "%s (%s)" % (type(exc).__name__, target)
            problems.append(reason)
            log("report: could not write %s (%s)" % (target, exc))
            continue
        log("report: written to %s (%d bytes)" % (target, len(text.encode("utf-8"))))
        return target, ""
    return None, "؛ ".join(problems)


class Handler(BaseHTTPRequestHandler):
    server_version = "WindowsUseGUI/1.0"

    def log_message(self, fmt, *args):  # نخلّي نافذة الأوامر هادية
        return

    def _send(self, code, body, content_type):
        if self.path.split("?", 1)[0] == "/api/state":
            _page_seen["at"] = time.time()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                body = INDEX_FILE.read_bytes()
            except OSError:
                self._send(500, "index.html مش موجود جنب app.py".encode("utf-8"),
                           "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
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

        if path == "/api/run":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._json(400, {"error": "الطلب مش مفهوم."})
                return
            task = str(payload.get("task") or "").strip()
            if not task:
                self._json(400, {"error": "اكتب المهمة الأول."})
                return
            if len(task) > MAX_TASK_CHARS:
                self._json(400, {"error": "المهمة طويلة أوي، قسّمها على أكتر من مرة."})
                return
            if not start_task(task):
                self._json(409, {"error": "فيه مهمة شغالة بالفعل. استنى تخلص الأول."})
                return
            self._json(200, snapshot())
        elif path == "/api/batch":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._json(400, {"error": "الطلب مش مفهوم."})
                return
            tasks, problem = _parse_batch(str(payload.get("text") or ""))
            if problem:
                self._json(400, {"error": problem})
                return
            if not start_batch(tasks):
                self._json(409, {"error": "فيه مهمة أو قائمة شغالة بالفعل. استنى تخلص الأول."})
                return
            self._json(200, snapshot())
        elif path == "/api/startup":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            if "on" in payload:
                _startup_set(bool(payload.get("on")))
            self._json(200, snapshot())
        elif path == "/api/session":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            wanted = payload.get("open")
            if wanted is None:
                self._json(200, snapshot())
                return
            _session_set(bool(wanted))
            self._json(200, snapshot())
        elif path == "/api/approve":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._json(400, {"error": "الطلب مش مفهوم."})
                return
            answer = "yes" if str(payload.get("answer")) == "yes" else "no"
            mode = str(payload.get("mode") or "").strip().lower()
            if not answer_approval(answer, mode):
                self._json(409, {"error": "مفيش حاجة مستنية موافقة."})
                return
            self._json(200, snapshot())
        elif path == "/api/voice":
            import base64

            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._json(400, {"error": "الطلب مش مفهوم."})
                return
            try:
                audio = base64.b64decode(payload.get("audio") or "")
            except Exception:
                audio = b""
            if not audio:
                self._json(400, {"error": "التسجيل مش واضح."})
                return
            text = str(payload.get("text") or "").strip()[:MAX_TASK_CHARS]
            if not start_voice(audio, text):
                self._json(409, {"error": "فيه مهمة شغالة بالفعل. استنى تخلص الأول."})
                return
            self._json(200, snapshot())
        elif path == "/api/edge":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            action = str((payload or {}).get("action") or "").strip()
            if action not in ("block", "unblock"):
                self._json(400, {"error": "الطلب مش مفهوم."})
                return
            if not _edge_start(action):
                self._json(409, {"error": "فيه عملية شغالة بالفعل. استنى تخلص."})
                return
            self._json(200, snapshot())
            return
        elif path == "/api/why" and not VOICE:
            self._json(200, {"ok": True, "line": "", "listening": False,
                             "details": [], "status": "off"})
            return
        elif path == "/api/why":
            self._json(200, _voice_check(force=True))
        elif path == "/api/wake/start" and not VOICE:
            self._json(409, {"error": "الاستماع مقفول دلوقتي."})
            return
        elif path == "/api/wake/start":
            if not _wake_start():
                self._json(409, {"error": "الاستماع شغال بالفعل."})
                return
            self._json(200, snapshot())
        elif path == "/api/wake/stop":
            _wake_stop()
            self._json(200, snapshot())
        elif path == "/api/cancel":
            stopped = cancel_task()
            if not stopped:
                self._json(409, {"error": "مفيش حاجة شغالة دلوقتي."})
                return
            self._json(200, snapshot())
        elif path == "/api/batch/stop":
            _batch_stop.set()
            log("batch stop requested from the page")
            self._json(200, snapshot())
        elif path == "/api/key":
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                self._json(400, {"error": "الطلب مش مفهوم."})
                return

            action = str(payload.get("action") or "set").strip().lower()
            raw_key = str(payload.get("key") or "")
            keys = _read_keys()

            if action == "delete":
                try:
                    index = int(payload.get("index"))
                except (TypeError, ValueError):
                    self._json(400, {"error": "مفتاح غلط."})
                    return
                if index < 0 or index >= len(keys):
                    self._json(400, {"error": "المفتاح مش موجود."})
                    return
                keys.pop(index)
                try:
                    if keys:
                        _save_keys(keys)
                    else:
                        if KEYS_FILE.exists():
                            KEYS_FILE.unlink()
                        if KEY_FILE.exists():
                            KEY_FILE.unlink()
                except OSError as exc:
                    self._json(500, {"error": "مش قادر أحفظ الملف: %s" % exc})
                    return
            elif action == "update":
                try:
                    index = int(payload.get("index"))
                except (TypeError, ValueError):
                    self._json(400, {"error": "مفتاح غلط."})
                    return
                if index < 0 or index >= len(keys):
                    self._json(400, {"error": "المفتاح مش موجود."})
                    return
                new_keys = _parse_keys(raw_key)
                problem = _key_error(new_keys)
                if problem:
                    self._json(400, {"error": problem})
                    return
                keys[index] = new_keys[0]
                try:
                    _save_keys(keys)
                except OSError as exc:
                    self._json(500, {"error": "مش قادر أحفظ الملف: %s" % exc})
                    return
            elif action == "add":
                new_keys = _parse_keys(raw_key)
                problem = _key_error(new_keys)
                if problem:
                    self._json(400, {"error": problem})
                    return
                for one in new_keys:
                    if one not in keys:
                        keys.append(one)
                problem = _key_error(keys)
                if problem:
                    self._json(400, {"error": problem})
                    return
                try:
                    _save_keys(keys)
                except OSError as exc:
                    self._json(500, {"error": "مش قادر أحفظ الملف: %s" % exc})
                    return
            else:  # set: القايمة كلها مرة واحدة
                new_keys = _parse_keys(raw_key)
                problem = _key_error(new_keys)
                if problem:
                    self._json(400, {"error": problem})
                    return
                keys = new_keys
                try:
                    _save_keys(keys)
                except OSError as exc:
                    self._json(500, {"error": "مش قادر أحفظ الملف: %s" % exc})
                    return

            _refresh_key_state()
            self._json(200, snapshot())
        elif path == "/api/update":
            with _lock:
                busy = _state["status"] == "running" or _state["batch_active"]
            if busy:
                self._json(200, {
                    "status": "busy",
                    "message": "فيه مهمة شغالة دلوقتي. استنى تخلص وبعدين دوس تحديث.",
                })
                return

            status, message = _update_now()
            if status == "error":
                self._json(200, {"status": "error", "message": message})
                return
            if status == "same":
                self._json(200, {"status": "same"})
                return
            if status == "pending":
                self._json(200, {"status": "pending", "version": message})
                return
            self._json(200, {"status": "updated", "files": message.split(",")})
            threading.Thread(target=_request_restart, args=(self.server,), daemon=True).start()
            return
        elif path == "/api/update/apply":
            with _lock:
                busy = _state["status"] == "running" or _state["batch_active"]
            if busy:
                self._json(200, {
                    "status": "busy",
                    "message": "فيه مهمة شغالة دلوقتي. استنى تخلص وبعدين دوس تحديث.",
                })
                return

            status, message = _update_now(approve=True)
            if status == "error":
                self._json(200, {"status": "error", "message": message})
                return
            if status == "same":
                self._json(200, {"status": "same"})
                return
            self._json(200, {"status": "updated", "files": message.split(",")})
            threading.Thread(target=_request_restart, args=(self.server,), daemon=True).start()
            return
        elif path == "/api/report":
            try:
                target, problem = _diag_write()
            except Exception as exc:               # noqa: BLE001
                log("report: failed (%s)" % exc)
                target, problem = None, "%s: %s" % (type(exc).__name__, exc)
            if target is None:
                self._json(200, {
                    "ok": False,
                    "error": "مقدرتش أكتب التقرير في أي مكان. السبب: " + (problem or "مش معروف"),
                })
                return
            self._json(200, {"ok": True, "path": str(target)})
            return
        elif path == "/api/openfolder":
            # بنفتح فولدر التقرير نفسه لو اتبعت مساره، وإلا فولدر البرنامج
            wanted = BASE_DIR
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            guess = str((payload or {}).get("path") or "").strip()
            if guess and Path(guess).name == REPORT_FILE.name:
                wanted = Path(guess).parent
            try:
                if os.name == "nt":
                    wanted.mkdir(parents=True, exist_ok=True)
                    os.startfile(str(wanted))
                self._json(200, {"ok": True, "folder": str(wanted)})
            except Exception as exc:               # noqa: BLE001
                log("openfolder failed (%s)" % exc)
                self._json(200, {"ok": False})
            return
        elif path == "/api/uninstall":
            _startup_set(False)
            self._json(200, {"ok": True})
            log("uninstall: startup removed, quitting")
            try:
                _pill_stop()
            except Exception:
                pass
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        elif path == "/api/quit":
            self._json(200, {"ok": True})
            log("quit requested from the page")
            try:
                _wake_stop()
            except Exception:
                pass
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path == "/api/recheck":
            _refresh_key_state()
            self._json(200, snapshot())
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")


def _already_running(port: int) -> bool:
    """لو البرنامج شغال بالفعل، منفتحش نسخة تانية."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://%s:%d/api/state" % (HOST, port), timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return isinstance(data, dict) and "status" in data
    except Exception:
        return False


def _python_problem() -> str:
    """جملة واحدة لو البرنامج شغال على بايثون مش صالح، وإلا نص فاضي."""
    if os.name != "nt":
        return ""
    if sys.version_info[:2] == (3, 12):
        return ""            # إحنا على 3.12 خلاص، مفيش مشكلة
    saved = _wake_python_saved()
    if not saved:
        return ""
    exe = saved[-1]
    current = sys.executable or ""
    return ("البرنامج شغال على بايثون غلط (%s). لازم يشتغل على %s اللي فيه المكتبات. "
            "اقفل البرنامج وافتحه تاني من «تشغيل.vbs»." % (current, exe))


def _rehome_to_saved_python() -> bool:
    """لو البرنامج شغال على بايثون غير اللي المكتبات متثبتة عليه، بنعيد تشغيله
    بالبايثون المحفوظ (3.12) ونقفل النسخة دي.

    من غير كده الصفحة بتشتغل على 3.15 والصوت على 3.12، والاتنين مش شايفين
    نفس المكتبات. بنشغّل النسخة الجديدة الأول ونتأكد إنها بتشتغل، وبعدها
    بنخرج. أي فشل بيتسجل في التقرير والبرنامج بيكمل زي ما هو.
    """
    if os.name != "nt" or os.environ.get("WINDOWS_USE_GUI_REHOME") == "1":
        return False
    if sys.version_info[:2] == (3, 12):
        _diag_set("python", True, "")
        return False
    saved = _wake_python_saved()
    if not saved:
        _diag_set("python", False, "مفيش بايثون 3.12 محفوظ، شغال على %s" % sys.executable)
        return False
    exe = saved[-1]
    if os.path.normcase(os.path.abspath(exe)) == os.path.normcase(
            os.path.abspath(sys.executable or "")):
        _diag_set("python", True, "")
        return False
    try:
        check = subprocess.run([exe, "-c", "import sys; print(sys.version_info[1])"],
                               capture_output=True, text=True, timeout=20,
                               creationflags=CREATE_NO_WINDOW)
        if check.returncode != 0 or "12" not in (check.stdout or ""):
            _diag_set("python", False, "البايثون المحفوظ مش راضي يشتغل: %s" % exe)
            log("rehome: saved interpreter did not answer, staying on %s" % sys.executable)
            return False
    except Exception as exc:                       # noqa: BLE001
        _diag_set("python", False, "فحص البايثون المحفوظ فشل (%s)" % type(exc).__name__)
        return False
    env = dict(os.environ)
    env["WINDOWS_USE_GUI_REHOME"] = "1"
    env["WINDOWS_USE_GUI_NO_BROWSER"] = "1"
    env["WINDOWS_USE_GUI_PORT"] = str(_server_port["port"])
    if _is_background():
        env["WINDOWS_USE_GUI_BACKGROUND"] = "1"
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0   # DETACHED | NEW_GROUP
    try:
        subprocess.Popen([exe, str(APP_FILE)], cwd=str(BASE_DIR), env=env,
                         creationflags=flags, close_fds=True)
    except Exception as exc:                       # noqa: BLE001
        _diag_set("python", False, "مقدرتش أعيد التشغيل بالبايثون المحفوظ (%s)"
                  % type(exc).__name__)
        return False
    _diag_set("python", True, "اتنقل على %s" % exe)
    log("rehome: %s -> %s" % (sys.executable, exe))
    return True


def _is_background() -> bool:
    """اتفتح من تشغيل الويندوز؟ يعني من غير صفحة ومن غير نافذة أوامر."""
    if "--background" in sys.argv:
        return True
    return os.environ.get("WINDOWS_USE_GUI_BACKGROUND") == "1"


# المتصفح اللي بيفتح البرنامج: كروم الأول (أدق في العربي، وده اللي جرّبه
# وطلع أحسن)، وبعده إيدج، وبعدهم المتصفح الافتراضي. بريف مابيدعمش الكلام.
BROWSER_PATHS = (
    ("chrome.exe", (("Google", "Chrome", "Application", "chrome.exe"),)),
    ("msedge.exe", (("Microsoft", "Edge", "Application", "msedge.exe"),)),
)
BROWSER_ROOTS = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")


def _browser_exe() -> str:
    """مسار إيدج لو موجود، وبعده كروم، وإلا نص فاضي."""
    if os.name != "nt":
        return ""
    roots = []
    for name in BROWSER_ROOTS:
        value = os.environ.get(name) or os.environ.get(name.lower())
        if value:
            roots.append(value)
    for exe, relatives in BROWSER_PATHS:
        for parts in relatives:
            for root in roots:
                candidate = os.path.join(root, *parts)
                if os.path.isfile(candidate):
                    return candidate
    return ""


def _open_browser(url: str) -> None:
    exe = _browser_exe()
    if exe:
        try:
            subprocess.Popen([exe, url], creationflags=CREATE_NO_WINDOW, close_fds=True)
            log("opened in %s" % os.path.basename(exe))
            return
        except Exception as exc:                   # noqa: BLE001
            log("could not start %s (%s), using the default browser"
                % (os.path.basename(exe), type(exc).__name__))
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> int:
    log("app: main() starting on %s (%s)" % (sys.executable, sys.version.split()[0]))
    # الأول: نتأكد إننا شغالين على البايثون اللي فيه المكتبات (3.12)
    if _rehome_to_saved_python():
        return 0
    problem = _python_problem()
    if problem:
        # مش بنشتغل نص شغل: بنقول الجملة في اللوج وفي الصفحة، ومابنشغّلش
        # الموديل ولا المستمع على بايثون مفيهوش المكتبات.
        log("python: refusing to run - %s" % problem)
        print(problem)
        _diag_set("python", False, problem)
        with _lock:
            _state["fatal"] = problem
    if not INDEX_FILE.exists():
        print("index.html is missing next to app.py")
        log("startup failed: index.html missing")
        return 1

    restarting = os.environ.get("WINDOWS_USE_GUI_RESTART") == "1"
    try:
        wanted_port = int(os.environ.get("WINDOWS_USE_GUI_PORT") or PORT)
    except ValueError:
        wanted_port = PORT
    # في إعادة التشغيل مبنفتكرش أبدًا إن فيه نسخة شغالة: النسخة القديمة هي
    # اللي طلبت مننا نفتح، ولو سألناها ممكن نلاقيها لسه بترد ونقفل ونفضل
    # من غير برنامج (ده اللي كان بيخلّي الصفحة تقول "البرنامج مش شغال").
    if not restarting and _already_running(PORT):
        url = "http://%s:%d/" % (HOST, PORT)
        log("already running, opening the page only")
        if os.environ.get("WINDOWS_USE_GUI_NO_BROWSER") != "1" and not _is_background():
            _open_browser(url)
        return 0

    # قفل واحد: نسختين من البرنامج مش بيشتغلوا في نفس الوقت
    instance_lock = _instance_lock()
    if instance_lock is None:
        _diag_set("lock", False, "نسخة تانية شغالة")
        log("another copy is already running")
        print("windows-use GUI is already running.")
        return 0

    _diag_set("lock", True)
    _startup_refresh()
    server = None
    port = wanted_port
    # البورت المطلوب الأول، وبعد ما القديمة تقفل بنعيد المحاولة شوية قبل ما
    # ننط لبورت تاني (الصفحة المفتوحة بتفضل على نفس البورت).
    candidates = [wanted_port] * 25 + [8766, 8767, 8768, 0]
    for candidate in candidates:
        try:
            server = ThreadingHTTPServer((HOST, candidate), Handler)
            port = server.server_address[1]
            break
        except OSError:
            if candidate == wanted_port:
                time.sleep(0.2)
            continue
    if server is None:
        print("Could not start the local server on 127.0.0.1")
        log("startup failed: could not bind a local port")
        return 1

    _server_port["port"] = port
    _server_ref["server"] = server
    with _lock:
        _state["preparing"] = True       # الصفحة بتقراها وتكتب "بجهّز…"
    url = "http://%s:%d/" % (HOST, port)
    print("windows-use GUI is running at: %s" % url)
    print("Leave this window open. Close it to stop the app.")
    log("started on %s (key file: %s)" % (url, "found" if _read_key_file() else "none"))

    # التحديث التلقائي بيبدأ الأول، والاستماع بيستنى يخلص عشان ما يبقاش فيه
    # تحميل شغال وقت إعادة التشغيل.
    threading.Thread(target=_auto_update_boot, args=(server,), daemon=True).start()
    threading.Thread(target=_auto_update_loop, args=(server,), daemon=True).start()

    # كل حاجة تقيلة بتشتغل في الخلفية بعد ما السيرفر بقى شغال، والصفحة
    # بتفتح على طول وبتحدّث نفسها لوحدها وهي بتجهّز.
    threading.Thread(target=_prepare_setup, daemon=True).start()
    threading.Thread(target=_app_index_warm, daemon=True).start()
    if not _state.get("fatal"):
        threading.Thread(target=_wake_autostart, daemon=True).start()
        if VOICE:
            threading.Thread(target=_voice_check_loop, daemon=True).start()
    threading.Thread(target=_esc_hotkey, daemon=True).start()
    _pill_start()
    _tray_start()
    if not _is_background():
        _startup_first_run()

    if os.environ.get("WINDOWS_USE_GUI_NO_BROWSER") != "1" and not _is_background():
        threading.Timer(0.3, lambda: _open_browser(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _pill_stop()
        _awake_off()
        server.server_close()

    if _restart_requested.is_set():
        _launch_new_instance()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
