#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wine Protect 2.0 — графическая песочница для Windows-программ в Linux.

© 2026 Double Metal Inc. — Security & OS Division. Лицензия GPL-3.0.
"""
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

APP_VERSION = "2.0"
REPO_URL = "https://github.com/Bitegt/Wine-Protect"
AUTHOR_URL = "https://github.com/Bitegt"
BASE_PREFIX_DIR = os.path.expanduser("~/.local/share/wine-protect")
CONFIG_PATH = os.path.expanduser("~/.config/wine-protect/settings.json")
ICON_PATH = "/usr/share/pixmaps/wine-protect.png"
SHARED_SANDBOX_NAME = "shared"
META_DIRNAME = ".meta"

# ─────────────────────────── Настройки и паки ────────────────────────────

BASE_PROT = dict(
    firejail=True, prefix=True, nonet=False, nonewprivs=False, caps=False,
    noroot=False, seccomp=False, nogroups=False, private_tmp=False,
    disable_mnt=False, machine_id=False, ipc=False, no_devices=False,
    nosound=False, no3d=False, timeout=0,
)
BASE_OPT = dict(
    gamemode=False, quiet=False, sync=False, glthread=False, shadercache=False,
    novsync=False, audio_lat=False, lowprio=False, nomono=False,
    winver="default", desktop="off",
)
BASE_ALL = {**BASE_PROT, **BASE_OPT}


def _p(**kw):
    return {**BASE_PROT, **kw}


def _o(**kw):
    return {**BASE_OPT, **kw}


# имя: (описание, значения)
PROT_PACKS = {
    "Базовый": ("Лёгкая изоляция: домашняя папка скрыта, всё остальное как обычно.",
                _p(nonewprivs=True)),
    "Стандарт": ("Рекомендуется. Без интернета, без лишних прав и устройств.",
                 _p(nonet=True, nonewprivs=True, caps=True, nogroups=True,
                    private_tmp=True, disable_mnt=True, no_devices=True)),
    "Максимум": ("Для подозрительных файлов: всё из «Стандарта» + seccomp, "
                 "без звука и 3D, таймаут 30 минут.",
                 _p(nonet=True, nonewprivs=True, caps=True, nogroups=True,
                    private_tmp=True, disable_mnt=True, no_devices=True,
                    seccomp=True, noroot=True, machine_id=True, ipc=True,
                    nosound=True, no3d=True, timeout=30)),
    "Игровой": ("Интернет, звук и 3D работают; закрыты права и съёмные диски.",
                _p(nonewprivs=True, caps=True, nogroups=True, disable_mnt=True)),
    "Свой": ("Ваша собственная комбинация переключателей.", None),
}
OPT_PACKS = {
    "Выкл": ("Ничего не меняем, Wine работает как обычно.", _o()),
    "Игровой FPS": ("GameMode, esync/fsync, потоки GL, кэш шейдеров, без VSync.",
                    _o(gamemode=True, quiet=True, sync=True, glthread=True,
                       shadercache=True, novsync=True)),
    "Лёгкий установщик": ("Низкий приоритет и тихий Wine: не мешает работать.",
                          _o(lowprio=True, quiet=True)),
    "Старый софт": ("Windows XP, окно 1024×768 в виртуальном рабочем столе.",
                    _o(winver="winxp", desktop="1024x768", quiet=True)),
    "Звук без треска": ("Увеличенная задержка PulseAudio + тихий Wine.",
                        _o(audio_lat=True, quiet=True)),
    "Свой": ("Ваша собственная комбинация переключателей.", None),
}
DEFAULT_PROT_PACK = "Стандарт"
DEFAULT_OPT_PACK = "Выкл"
DEFAULT_OPTS = {**BASE_ALL, **PROT_PACKS[DEFAULT_PROT_PACK][1]}

# Флаги Firejail для простых переключателей (проверены вместе с Wine 9.0)
FJ_FLAGS = {
    "nonewprivs": ["--nonewprivs"],
    "caps": ["--caps.drop=all"],
    "noroot": ["--noroot"],
    "seccomp": ["--seccomp"],
    "nogroups": ["--nogroups"],
    "private_tmp": ["--private-tmp"],
    "disable_mnt": ["--disable-mnt"],
    "machine_id": ["--machine-id"],
    "ipc": ["--ipc-namespace"],
    "no_devices": ["--novideo", "--notv", "--nodvd", "--nou2f"],
    "nosound": ["--nosound"],
    "no3d": ["--no3d"],
}
# Переменные окружения для паков оптимизации
OPT_ENV = {
    "quiet": {"WINEDEBUG": "-all"},
    "sync": {"WINEESYNC": "1", "WINEFSYNC": "1"},
    "glthread": {"mesa_glthread": "true", "__GL_THREADED_OPTIMIZATIONS": "1"},
    "shadercache": {"__GL_SHADER_DISK_CACHE": "1",
                    "__GL_SHADER_DISK_CACHE_SKIP_CLEANUP": "1",
                    "MESA_SHADER_CACHE_MAX_SIZE": "2G"},
    "novsync": {"vblank_mode": "0", "__GL_SYNC_TO_VBLANK": "0"},
    "audio_lat": {"PULSE_LATENCY_MSEC": "60"},
}
WINVER_CHOICES = [("default", "Не менять"), ("winxp", "Windows XP"),
                  ("win7", "Windows 7"), ("win10", "Windows 10")]
DESKTOP_CHOICES = [("off", "Выкл (обычные окна)"), ("1024x768", "1024×768"),
                   ("1280x720", "1280×720"), ("1600x900", "1600×900"),
                   ("1920x1080", "1920×1080")]

PROT_GROUPS = [
    ("Изоляция", [
        ("firejail", "Песочница Firejail",
         "Прячет вашу домашнюю папку: программа видит только собственную."),
        ("prefix", "Отдельный префикс Wine на каждую программу",
         "Свой «диск C:» и реестр. Выключено — одна общая песочница."),
    ]),
    ("Сеть", [
        ("nonet", "Отключить интернет",
         "Программа ничего не отправит и не скачает (--net=none)."),
    ]),
    ("Права процесса", [
        ("nonewprivs", "Запретить повышение привилегий", "--nonewprivs"),
        ("caps", "Сбросить все capabilities", "--caps.drop=all"),
        ("noroot", "Без root-пространства имён", "--noroot"),
        ("seccomp", "Фильтр системных вызовов",
         "--seccomp: блокирует опасные вызовы ядра."),
        ("nogroups", "Скрыть дополнительные группы пользователя", "--nogroups"),
    ]),
    ("Окружение", [
        ("private_tmp", "Приватный /tmp", "--private-tmp"),
        ("disable_mnt", "Скрыть /mnt, /media и съёмные диски", "--disable-mnt"),
        ("machine_id", "Подменить machine-id",
         "Программа не узнает идентификатор вашей системы."),
        ("ipc", "Изолировать IPC", "--ipc-namespace"),
        ("no_devices", "Закрыть камеру, DVD, ТВ-тюнеры и U2F-ключи",
         "--novideo --notv --nodvd --nou2f"),
        ("nosound", "Отключить звук", "Может сломать программы, которым нужен звук."),
        ("no3d", "Отключить 3D-ускорение",
         "Графика станет заметно медленнее."),
    ]),
    ("Время жизни", [
        ("timeout", "Автозавершение через N минут",
         "0 — без ограничения. Удобно для проверки подозрительных файлов."),
    ]),
]
OPT_GROUPS = [
    ("Производительность", [
        ("gamemode", "GameMode", "Запуск через gamemoderun (приоритеты CPU/GPU)."),
        ("sync", "Esync / Fsync", "Быстрая синхронизация потоков в Wine."),
        ("glthread", "Потоки OpenGL", "mesa_glthread и __GL_THREADED_OPTIMIZATIONS."),
        ("shadercache", "Кэш шейдеров", "Меньше подлагов при повторных запусках."),
        ("novsync", "Отключить VSync", "Выше FPS, возможны разрывы кадра."),
        ("lowprio", "Низкий приоритет (nice 10)", "Не тормозит остальную систему."),
    ]),
    ("Wine", [
        ("quiet", "Тихий Wine", "WINEDEBUG=-all: меньше логов, чуть быстрее."),
        ("nomono", "Не предлагать Mono и Gecko",
         "Быстрее создаётся префикс, но ломает программы на .NET."),
        ("audio_lat", "Задержка звука 60 мс", "Лечит треск в PulseAudio."),
    ]),
    ("Совместимость", [
        ("winver", "Версия Windows", "Что Wine сообщает программе о системе."),
        ("desktop", "Виртуальный рабочий стол",
         "Программа живёт в одном окне заданного размера."),
    ]),
]

SIDEBAR = [
    ("run", "Запуск", "media-playback-start-symbolic"),
    ("prot", "Защита", "security-high-symbolic"),
    ("opt", "Оптимизация", "emblem-system-symbolic"),
    ("box", "Песочницы", "drive-harddisk-symbolic"),
    ("log", "Журнал", "utilities-terminal-symbolic"),
    ("about", "О разработчиках", "help-about-symbolic"),
]

BARRY_ART = r"""      .--.
     |o_o |
     |:_/ |
    //   \ \
   (|     | )
  /'\_   _/`\
  \___)=(___/
 [== XSHELF OS ==]"""


# ─────────────────────────── Логика (без GUI) ────────────────────────────

class LaunchError(Exception):
    pass


def normalize_opts(opts):
    o = dict(BASE_ALL)
    for key, value in (opts or {}).items():
        if key in BASE_ALL and type(value) is type(BASE_ALL[key]):
            o[key] = value
    return o


def human_size(n):
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


def have(binary):
    return shutil.which(binary) is not None


def plan_launch(path, opts, base_dir=BASE_PREFIX_DIR, home=None):
    """Строит команду запуска, ничего не трогая на диске."""
    o = normalize_opts(opts)
    home = home or os.path.expanduser("~")
    abs_file = os.path.abspath(path)
    name = os.path.basename(abs_file)

    extra = {}
    overrides = ["winemenubuilder.exe=d"]
    if o["nomono"]:
        overrides.append("mscoree,mshtml=d")
    extra["WINEDLLOVERRIDES"] = ";".join(overrides)
    for key, env in OPT_ENV.items():
        if o[key]:
            extra.update(env)

    fj = []
    for key, flags in FJ_FLAGS.items():
        if o[key]:
            fj.extend(flags)
    if o["nonet"]:
        fj.append("--net=none")
    if o["timeout"] > 0:
        fj.append("--timeout=%02d:%02d:00" % divmod(int(o["timeout"]), 60))

    use_private = bool(o["firejail"])
    sandbox_dir = None
    if use_private or o["prefix"]:
        if o["prefix"]:
            digest = hashlib.md5(abs_file.encode("utf-8"),
                                 usedforsecurity=False).hexdigest()[:8]
            sandbox_dir = os.path.join(base_dir, f"sandbox_{digest}")
        else:
            sandbox_dir = os.path.join(base_dir, SHARED_SANDBOX_NAME)

    cmd = []
    if use_private or fj:
        cmd = ["firejail", "--noprofile"]
        if use_private:
            cmd.append(f"--private={sandbox_dir}")
        cmd.extend(fj)

    if use_private:
        # Внутри Firejail домашней папкой становится каталог песочницы
        extra["WINEPREFIX"] = os.path.join(home, ".wine")
        run_file = os.path.join(home, name)
        cwd = home
    elif o["prefix"]:
        extra["WINEPREFIX"] = sandbox_dir
        run_file = os.path.join(sandbox_dir, name)
        cwd = sandbox_dir
    else:
        run_file = abs_file
        cwd = os.path.dirname(abs_file)

    if o["lowprio"] and have("nice"):
        cmd.extend(["nice", "-n", "10"])
    if o["gamemode"] and have("gamemoderun"):
        cmd.append("gamemoderun")

    wine_cmd = ["wine"]
    if o["desktop"] != "off":
        wine_cmd.extend(["explorer", f"/desktop=WineProtect,{o['desktop']}"])
    if run_file.lower().endswith(".msi"):
        wine_cmd.extend(["msiexec", "/i", run_file])
    else:
        wine_cmd.append(run_file)

    if o["winver"] != "default":
        # Версию Windows Wine берёт из реестра: ставим её перед запуском
        script = ('wine reg add "HKCU\\Software\\Wine" /v Version '
                  '/t REG_SZ /d "$0" /f >/dev/null 2>&1; exec "$@"')
        cmd.extend(["sh", "-c", script, o["winver"]] + wine_cmd)
    else:
        cmd.extend(wine_cmd)

    return {"cmd": cmd, "env": extra, "cwd": cwd, "sandbox_dir": sandbox_dir,
            "file_name": name, "abs_file": abs_file}


def meta_path(base_dir, sandbox_name):
    return os.path.join(base_dir, META_DIRNAME, sandbox_name + ".json")


def read_meta(base_dir, sandbox_name):
    try:
        with open(meta_path(base_dir, sandbox_name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record_meta(base_dir, sandbox_name, source, file_name):
    meta = read_meta(base_dir, sandbox_name)
    meta.update({"source": source, "file": file_name, "last_run": int(time.time()),
                 "runs": int(meta.get("runs", 0)) + 1})
    os.makedirs(os.path.dirname(meta_path(base_dir, sandbox_name)), exist_ok=True)
    with open(meta_path(base_dir, sandbox_name), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)


def build_launch(path, opts, base_dir=BASE_PREFIX_DIR, home=None, check_tools=True):
    """Готовит песочницу и возвращает (cmd, env, cwd)."""
    if not os.path.isfile(path):
        raise LaunchError("Файл не найден.")
    plan = plan_launch(path, opts, base_dir, home)
    cmd = plan["cmd"]
    if check_tools:
        if cmd[0] == "firejail" and not have("firejail"):
            raise LaunchError("Не найден Firejail, а защита включена.\n"
                              "Установите: sudo apt install firejail")
        if not have("wine"):
            raise LaunchError("Не найден Wine.\nУстановите: sudo apt install wine")
    if plan["sandbox_dir"]:
        try:
            os.makedirs(plan["sandbox_dir"], exist_ok=True)
            shutil.copy2(plan["abs_file"],
                         os.path.join(plan["sandbox_dir"], plan["file_name"]))
            record_meta(base_dir, os.path.basename(plan["sandbox_dir"]),
                        plan["abs_file"], plan["file_name"])
        except OSError as e:
            raise LaunchError(f"Не удалось подготовить песочницу:\n{e}")
    env = os.environ.copy()
    env.update(plan["env"])
    return cmd, env, plan["cwd"]


def dir_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                st = os.lstat(os.path.join(root, f))
                if not os.path.islink(os.path.join(root, f)):
                    total += st.st_size
            except OSError:
                pass
    return total


def list_sandboxes(base_dir=BASE_PREFIX_DIR):
    items = []
    if not os.path.isdir(base_dir):
        return items
    for name in sorted(os.listdir(base_dir)):
        path = os.path.join(base_dir, name)
        if name.startswith(".") or os.path.islink(path) or not os.path.isdir(path):
            continue
        if not (name.startswith("sandbox_") or name == SHARED_SANDBOX_NAME):
            continue
        items.append({"name": name, "path": path, "size": dir_size(path),
                      "meta": read_meta(base_dir, name)})
    return items


def delete_sandbox(name, base_dir=BASE_PREFIX_DIR):
    if os.sep in name or name.startswith(".") or not (
            name.startswith("sandbox_") or name == SHARED_SANDBOX_NAME):
        raise ValueError("Недопустимое имя песочницы")
    shutil.rmtree(os.path.join(base_dir, name), ignore_errors=False)
    try:
        os.remove(meta_path(base_dir, name))
    except OSError:
        pass


def file_signature(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "не удалось прочитать файл", False
    if head[:2] == b"MZ":
        return "Windows-программа (PE)", True
    if head == bytes.fromhex("D0CF11E0A1B11AE1"):
        return "установщик Windows (MSI)", True
    return "не похоже на .exe или .msi", False


def load_settings():
    opts = dict(DEFAULT_OPTS)
    packs = {"prot": DEFAULT_PROT_PACK, "opt": DEFAULT_OPT_PACK}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return opts, packs
    if not isinstance(data, dict):
        return opts, packs
    saved = data.get("opts", {})
    if isinstance(saved, dict):
        for key, value in saved.items():
            if key in BASE_ALL and type(value) is type(BASE_ALL[key]):
                opts[key] = value
    if data.get("prot_pack") in PROT_PACKS:
        packs["prot"] = data["prot_pack"]
    if data.get("opt_pack") in OPT_PACKS:
        packs["opt"] = data["opt_pack"]
    return opts, packs


def save_settings(opts, packs):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"opts": opts, "prot_pack": packs["prot"],
                       "opt_pack": packs["opt"]}, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def protection_score(opts):
    o = normalize_opts(opts)
    keys = [k for k in BASE_PROT if k != "timeout"]
    score = sum(1 for k in keys if o[k]) + (1 if o["timeout"] > 0 else 0)
    return score, len(keys) + 1


# ───────────────────────────────── Стиль ──────────────────────────────────

CSS = b"""
window, .wp-root { background-color: #0d0d10; color: #e8e8ec; }
headerbar { background-image: linear-gradient(#1c1c21, #131316); color: #f2f2f5;
            border-bottom: 2px solid #c1121f; box-shadow: none; }
headerbar button { background-image: none; background-color: #232329; color: #e8e8ec;
                   border: 1px solid #34343c; box-shadow: none; text-shadow: none; }
headerbar button:hover { background-color: #34343c; }
.wp-sidebar { background-color: #111114; border-right: 1px solid #26262c; }
.wp-brand { padding: 22px 18px 14px 10px; font-size: 15px; color: #ffffff; }
.wp-sidebar list, .wp-sidebar row { background-color: transparent; }
.wp-sidebar row { padding: 12px 16px; color: #a8a8b3; border-left: 3px solid transparent; }
.wp-sidebar row:hover { background-color: #17171b; }
.wp-sidebar row:selected { background-color: #1e1e24; color: #ffffff;
                           border-left: 3px solid #e5383b; }
.wp-ghost { background-image: none; background-color: #1a1a1f; color: #c9c9d2;
            border: 1px solid #2c2c33; border-radius: 8px; padding: 8px 12px;
            margin: 14px; box-shadow: none; text-shadow: none; }
.wp-ghost:hover { background-color: #25252c; }
.wp-h1 { font-size: 26px; font-weight: 800; color: #ffffff; }
.wp-h2 { font-size: 13px; font-weight: 700; color: #e5383b; }
.wp-dim { color: #8e8e9b; }
.wp-card { background-color: #16161a; border: 1px solid #26262c; border-radius: 14px;
           padding: 16px; }
.wp-card list, .wp-card row { background-color: transparent; color: #e8e8ec; }
.wp-card row:hover { background-color: transparent; }
.wp-file-name { font-size: 17px; font-weight: 700; color: #ffffff; }
.wp-mono { font-family: monospace; font-size: 11px; color: #b8b8c4; }
.wp-row-title { font-weight: 600; color: #f0f0f4; }
.wp-run { background-image: linear-gradient(#e5383b, #a4161a); color: #ffffff;
          font-weight: 800; font-size: 15px; border-radius: 12px; padding: 14px 34px;
          border: none; box-shadow: none; text-shadow: none; }
.wp-run:hover { background-image: linear-gradient(#ff4d50, #bd1b20); }
.wp-run:disabled { background-image: none; background-color: #3a2a2c; color: #7d6a6c; }
.wp-secondary { background-image: none; background-color: #212127; color: #e8e8ec;
                border: 1px solid #34343c; border-radius: 10px; padding: 10px 18px;
                box-shadow: none; text-shadow: none; }
.wp-secondary:hover { background-color: #2c2c34; }
.wp-danger { background-image: none; background-color: #2a1517; color: #ff6b6e;
             border: 1px solid #5a1d21; border-radius: 10px; padding: 8px 14px;
             box-shadow: none; text-shadow: none; }
.wp-danger:hover { background-color: #3d1a1d; }
.wp-pack { background-image: none; background-color: #16161a; color: #e8e8ec;
           border: 1px solid #2c2c33; border-radius: 12px; padding: 12px 14px;
           box-shadow: none; text-shadow: none; }
.wp-pack:hover { border-color: #5b5b66; }
.wp-pack:checked { background-color: #261316; border-color: #e5383b; }
flowboxchild { padding: 0; background-color: transparent; }
switch { background-color: #2c2c33; border: 1px solid #3a3a43; }
switch:checked { background-color: #e5383b; border-color: #e5383b; }
switch slider { background-color: #f0f0f4; }
levelbar trough { background-color: #25252b; border-radius: 6px; min-height: 12px; }
levelbar block.filled { background-color: #e5383b; border-radius: 6px; }
levelbar block.empty { background-color: transparent; }
combobox button, spinbutton, spinbutton button, entry { background-image: none;
    background-color: #212127; color: #e8e8ec; border: 1px solid #34343c;
    box-shadow: none; text-shadow: none; }
scrolledwindow, viewport { background-color: transparent; }
textview, textview text { background-color: #09090b; color: #cfd3d8;
                          font-family: monospace; font-size: 12px; }
.wp-log-frame { border: 1px solid #26262c; border-radius: 10px; }
button:link, button:visited, button:link label, button:visited label { color: #ff6b6e; }
separator { background-color: #26262c; }
.wp-ok { color: #4cc38a; }
.wp-bad { color: #ff6b6e; }
.wp-warn { color: #f5b942; }
.wp-badge { background-color: #261316; color: #ff8a8d; border-radius: 8px;
            padding: 3px 9px; font-size: 11px; font-weight: 700; }
.wp-hero { font-size: 30px; font-weight: 900; color: #ffffff; }
tooltip { background-color: #232329; color: #e8e8ec; }
"""


def logo_pixbuf(size):
    """Маленький логотип: из системной иконки или рядом со скриптом."""
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (ICON_PATH, os.path.join(here, "wine-protect-icon.png")):
        if os.path.exists(path):
            try:
                return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
            except GLib.Error:
                pass
    return None


def add_class(widget, *classes):
    ctx = widget.get_style_context()
    for c in classes:
        ctx.add_class(c)
    return widget


def label(text="", css=None, wrap=True, selectable=False, xalign=0.0):
    lb = Gtk.Label(label=text)
    lb.set_xalign(xalign)
    lb.set_line_wrap(wrap)
    lb.set_selectable(selectable)
    if css:
        add_class(lb, *css.split())
    return lb


# ───────────────────────────────── Окно ───────────────────────────────────

class WineProtectWindow(Gtk.Window):
    def __init__(self, initial_file=None):
        super().__init__(title="Wine Protect")
        self.set_default_size(1060, 720)
        self.set_position(Gtk.WindowPosition.CENTER)
        if os.path.exists(ICON_PATH):
            try:
                self.set_icon_from_file(ICON_PATH)
            except GLib.Error:
                pass

        self._apply_css()
        self.opts, self.packs = load_settings()
        self.proc = None
        self.selected_file = None
        self.sha256 = None
        self.is_fullscreen = False
        self._applying = False
        self.widgets = {}
        self.pack_buttons = {"prot": {}, "opt": {}}

        self._build_header()
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        add_class(root, "wp-root")
        self.add(root)

        root.pack_start(self._build_sidebar(), False, False, 0)
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(150)
        root.pack_start(self.stack, True, True, 0)

        self.stack.add_named(self._page_run(), "run")
        self.stack.add_named(self._page_prot(), "prot")
        self.stack.add_named(self._page_opt(), "opt")
        self.stack.add_named(self._page_box(), "box")
        self.stack.add_named(self._page_log(), "log")
        self.stack.add_named(self._page_about(), "about")

        self.drag_dest_set(Gtk.DestDefaults.ALL,
                           [Gtk.TargetEntry.new("text/uri-list", 0, 0)],
                           Gdk.DragAction.COPY)
        self.connect("drag-data-received", self.on_drop)
        self.connect("key-press-event", self.on_key)
        self.connect("window-state-event", self.on_window_state)
        self.connect("delete-event", self.on_delete)

        for group in ("prot", "opt"):
            name = self.packs[group]
            self.pack_buttons[group][name].set_active(True)
        if initial_file and os.path.isfile(initial_file):
            self.set_file(initial_file)
        else:
            self.update_summary()
        self.nav.select_row(self.nav.get_row_at_index(0))

    # ----- оформление -----
    def _apply_css(self):
        settings = Gtk.Settings.get_default()
        settings.set_property("gtk-application-prefer-dark-theme", True)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _build_header(self):
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title("Wine Protect")
        hb.set_subtitle(f"v{APP_VERSION} · Double Metal Inc.")
        self.btn_fs = Gtk.Button.new_from_icon_name("view-fullscreen-symbolic",
                                                    Gtk.IconSize.BUTTON)
        self.btn_fs.set_tooltip_text("Полный экран (F11)")
        self.btn_fs.connect("clicked", lambda _b: self.toggle_fullscreen())
        hb.pack_end(self.btn_fs)
        self.set_titlebar(hb)

    def _build_sidebar(self):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        add_class(side, "wp-sidebar")
        side.set_size_request(220, -1)
        brand = Gtk.Label()
        brand.set_xalign(0)
        brand.set_markup("<b>WINE PROTECT</b>\n<small>Double Metal Inc.</small>")
        add_class(brand, "wp-brand")
        brand_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        pb = logo_pixbuf(46)
        if pb is not None:
            logo = Gtk.Image.new_from_pixbuf(pb)
            logo.set_margin_start(16)
            logo.set_margin_top(14)
            logo.set_valign(Gtk.Align.CENTER)
            brand_row.pack_start(logo, False, False, 0)
        brand_row.pack_start(brand, True, True, 0)
        side.pack_start(brand_row, False, False, 0)

        self.nav = Gtk.ListBox()
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        for page, title, icon in SIDEBAR:
            row = Gtk.ListBoxRow()
            row.page = page
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            box.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU),
                           False, False, 0)
            box.pack_start(label(title, wrap=False), True, True, 0)
            row.add(box)
            self.nav.add(row)
        self.nav.connect("row-selected", self.on_nav)
        side.pack_start(self.nav, True, True, 0)

        btn = Gtk.Button(label="Полный экран   F11")
        add_class(btn, "wp-ghost")
        btn.connect("clicked", lambda _b: self.toggle_fullscreen())
        side.pack_end(btn, False, False, 0)
        self.btn_fs_side = btn
        return side

    # ----- каркас страниц -----
    def _make_page(self, title, subtitle):
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_border_width(30)
        box.pack_start(label(title, "wp-h1"), False, False, 0)
        if subtitle:
            box.pack_start(label(subtitle, "wp-dim"), False, False, 0)
        sw.add(box)
        return sw, box

    def _card(self, spacing=10):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
        add_class(card, "wp-card")
        return card

    # ----- страница «Запуск» -----
    def _page_run(self):
        sw, box = self._make_page(
            "Запуск",
            "Выберите .exe или .msi, или перетащите файл в окно. "
            "Программа запустится в песочнице с выбранными паками.")

        card = self._card()
        self.lbl_file = label("Файл не выбран", "wp-file-name", wrap=False)
        self.lbl_file.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.lbl_info = label("Перетащите файл в окно или нажмите «Обзор»", "wp-dim")
        self.lbl_hash = label("", "wp-mono", wrap=True, selectable=True)
        self.lbl_hash.set_line_wrap_mode(Pango.WrapMode.CHAR)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_browse = Gtk.Button(label="Обзор…")
        add_class(btn_browse, "wp-secondary")
        btn_browse.connect("clicked", self.on_browse)
        self.btn_copy_hash = Gtk.Button(label="Копировать SHA-256")
        add_class(self.btn_copy_hash, "wp-secondary")
        self.btn_copy_hash.set_sensitive(False)
        self.btn_copy_hash.connect("clicked", self.on_copy_hash)
        row.pack_start(btn_browse, False, False, 0)
        row.pack_start(self.btn_copy_hash, False, False, 0)
        for w in (self.lbl_file, self.lbl_info, self.lbl_hash, row):
            card.pack_start(w, False, False, 0)
        box.pack_start(card, False, False, 0)

        lvl = self._card()
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top.pack_start(label("Уровень защиты", "wp-h2"), False, False, 0)
        self.lbl_level = label("", "wp-badge", wrap=False)
        top.pack_end(self.lbl_level, False, False, 0)
        lvl.pack_start(top, False, False, 0)
        self.bar = Gtk.LevelBar.new_for_interval(0, protection_score({})[1])
        lvl.pack_start(self.bar, False, False, 0)
        self.lbl_summary = label("", "wp-dim")
        lvl.pack_start(self.lbl_summary, False, False, 0)
        self.lbl_tools = Gtk.Label()
        self.lbl_tools.set_xalign(0)
        self.lbl_tools.set_use_markup(True)
        lvl.pack_start(self.lbl_tools, False, False, 0)
        box.pack_start(lvl, False, False, 0)

        run_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.btn_run = Gtk.Button(label="Запустить безопасно")
        add_class(self.btn_run, "wp-run")
        self.btn_run.connect("clicked", self.on_run)
        self.btn_stop = Gtk.Button(label="Остановить")
        add_class(self.btn_stop, "wp-danger")
        self.btn_stop.set_sensitive(False)
        self.btn_stop.connect("clicked", self.on_stop)
        run_row.pack_start(self.btn_run, False, False, 0)
        run_row.pack_start(self.btn_stop, False, False, 0)
        self.lbl_status = label("", "wp-dim")
        run_row.pack_start(self.lbl_status, True, True, 0)
        box.pack_start(run_row, False, False, 0)

        exp = Gtk.Expander(label="Показать команду запуска")
        self.lbl_cmd = label("", "wp-mono", wrap=True, selectable=True)
        self.lbl_cmd.set_line_wrap_mode(Pango.WrapMode.CHAR)
        exp.add(self.lbl_cmd)
        box.pack_start(exp, False, False, 0)
        return sw

    # ----- паки и переключатели -----
    def _pack_bar(self, group, packs):
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(True)
        flow.set_column_spacing(10)
        flow.set_row_spacing(10)
        flow.set_min_children_per_line(2)
        flow.set_max_children_per_line(5)
        first = None
        for name, (desc, _vals) in packs.items():
            rb = Gtk.RadioButton() if first is None else Gtk.RadioButton.new_from_widget(first)
            if first is None:
                first = rb
            rb.set_mode(False)
            add_class(rb, "wp-pack")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            title = Gtk.Label()
            title.set_xalign(0)
            title.set_markup(f"<b>{GLib.markup_escape_text(name)}</b>")
            inner.pack_start(title, False, False, 0)
            inner.pack_start(label(desc, "wp-dim"), False, False, 0)
            rb.add(inner)
            rb.connect("toggled", self.on_pack_toggled, group, name)
            self.pack_buttons[group][name] = rb
            flow.add(rb)
        return flow

    def _build_rows(self, box, groups):
        for gname, rows in groups:
            box.pack_start(label(gname.upper(), "wp-h2"), False, False, 0)
            card = self._card(14)
            for i, (key, title, desc) in enumerate(rows):
                if i:
                    card.pack_start(Gtk.Separator(), False, False, 0)
                card.pack_start(self._make_row(key, title, desc), False, False, 0)
            box.pack_start(card, False, False, 0)

    def _make_row(self, key, title, desc):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.pack_start(label(title, "wp-row-title"), False, False, 0)
        text.pack_start(label(desc, "wp-dim"), False, False, 0)
        row.pack_start(text, True, True, 0)
        value = self.opts[key]
        if key == "timeout":
            w = Gtk.SpinButton.new_with_range(0, 720, 5)
            w.set_value(value)
            w.connect("value-changed", self.on_spin, key)
        elif key in ("winver", "desktop"):
            w = Gtk.ComboBoxText()
            for cid, text_ in (WINVER_CHOICES if key == "winver" else DESKTOP_CHOICES):
                w.append(cid, text_)
            w.set_active_id(value)
            w.connect("changed", self.on_combo, key)
        else:
            w = Gtk.Switch()
            w.set_active(bool(value))
            w.connect("notify::active", self.on_switch, key)
        w.set_valign(Gtk.Align.CENTER)
        if key == "gamemode" and not have("gamemoderun"):
            w.set_sensitive(False)
            w.set_tooltip_text("gamemoderun не найден. Установите: sudo apt install gamemode")
        row.pack_end(w, False, False, 0)
        self.widgets[key] = w
        return row

    def _page_prot(self):
        sw, box = self._make_page(
            "Защита",
            "Паки защиты включают нужные слои изоляции одним нажатием. "
            "Песочница снижает риск, но не даёт абсолютной гарантии: "
            "для особо опасных файлов используйте виртуальную машину.")
        box.pack_start(self._pack_bar("prot", PROT_PACKS), False, False, 0)
        self._build_rows(box, PROT_GROUPS)
        return sw

    def _page_opt(self):
        sw, box = self._make_page(
            "Оптимизация",
            "Паки оптимизации ускоряют Wine и улучшают совместимость. "
            "Они работают вместе с любым паком защиты.")
        box.pack_start(self._pack_bar("opt", OPT_PACKS), False, False, 0)
        self._build_rows(box, OPT_GROUPS)
        return sw

    # ----- страница «Песочницы» -----
    def _page_box(self):
        sw, box = self._make_page(
            "Песочницы",
            "Каждая программа получает свою изолированную папку. "
            "Здесь их можно посмотреть и удалить по отдельности.")
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.lbl_box_total = label("", "wp-dim")
        top.pack_start(self.lbl_box_total, True, True, 0)
        btn_refresh = Gtk.Button(label="Обновить")
        add_class(btn_refresh, "wp-secondary")
        btn_refresh.connect("clicked", lambda _b: self.refresh_sandboxes())
        btn_all = Gtk.Button(label="Очистить всё")
        add_class(btn_all, "wp-danger")
        btn_all.connect("clicked", self.on_clean_all)
        top.pack_end(btn_all, False, False, 0)
        top.pack_end(btn_refresh, False, False, 0)
        box.pack_start(top, False, False, 0)
        self.box_list = Gtk.ListBox()
        self.box_list.set_selection_mode(Gtk.SelectionMode.NONE)
        card = self._card(0)
        card.pack_start(self.box_list, False, False, 0)
        box.pack_start(card, False, False, 0)
        return sw

    def refresh_sandboxes(self):
        for child in self.box_list.get_children():
            self.box_list.remove(child)
        items = list_sandboxes()
        total = sum(i["size"] for i in items)
        self.lbl_box_total.set_text(f"Песочниц: {len(items)} · занято {human_size(total)}")
        if not items:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row.add(label("Пока пусто: песочница появится после первого запуска.",
                          "wp-dim"))
            self.box_list.add(row)
        for it in items:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            hb.set_border_width(8)
            meta = it["meta"]
            title = meta.get("file") or ("Общая песочница" if it["name"] == SHARED_SANDBOX_NAME
                                         else it["name"])
            sub = f"{human_size(it['size'])}"
            if meta.get("last_run"):
                sub += " · последний запуск " + time.strftime(
                    "%d.%m.%Y %H:%M", time.localtime(meta["last_run"]))
            if meta.get("runs"):
                sub += f" · запусков: {meta['runs']}"
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.pack_start(label(title, "wp-row-title", wrap=False), False, False, 0)
            text.pack_start(label(sub, "wp-dim"), False, False, 0)
            hb.pack_start(text, True, True, 0)
            btn_open = Gtk.Button(label="Открыть папку")
            add_class(btn_open, "wp-secondary")
            btn_open.connect("clicked", self.on_open_folder, it["path"])
            btn_del = Gtk.Button(label="Удалить")
            add_class(btn_del, "wp-danger")
            btn_del.connect("clicked", self.on_delete_one, it["name"], title)
            hb.pack_end(btn_del, False, False, 0)
            hb.pack_end(btn_open, False, False, 0)
            row.add(hb)
            self.box_list.add(row)
        self.box_list.show_all()

    # ----- страница «Журнал» -----
    def _page_log(self):
        sw, box = self._make_page(
            "Журнал", "Вывод Wine и Firejail запущенной программы.")
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        b1 = Gtk.Button(label="Очистить")
        add_class(b1, "wp-secondary")
        b1.connect("clicked", lambda _b: self.log_buf.set_text(""))
        b2 = Gtk.Button(label="Копировать")
        add_class(b2, "wp-secondary")
        b2.connect("clicked", self.on_copy_log)
        bar.pack_start(b1, False, False, 0)
        bar.pack_start(b2, False, False, 0)
        box.pack_start(bar, False, False, 0)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_monospace(True)
        self.log_view.set_wrap_mode(Gtk.WrapMode.CHAR)
        self.log_view.set_left_margin(10)
        self.log_view.set_right_margin(10)
        self.log_view.set_top_margin(8)
        self.log_view.set_bottom_margin(8)
        self.log_buf = self.log_view.get_buffer()
        self.log_buf.create_mark("end", self.log_buf.get_end_iter(), False)
        frame = Gtk.ScrolledWindow()
        add_class(frame, "wp-log-frame")
        frame.set_min_content_height(380)
        frame.add(self.log_view)
        box.pack_start(frame, True, True, 0)
        return sw

    # ----- страница «О разработчиках» -----
    def _page_about(self):
        sw, box = self._make_page("О разработчиках", None)
        hero = self._card(6)
        hero.pack_start(label("DOUBLE METAL INC.", "wp-hero", wrap=False),
                        False, False, 0)
        hero.pack_start(label(f"Wine Protect v{APP_VERSION} · Security & OS Division",
                              "wp-dim"), False, False, 0)
        hero.pack_start(label("«Зачем просить разрешения у корпораций, "
                              "если можно бросить вызов всем сразу?»", "wp-row-title"),
                        False, False, 6)
        box.pack_start(hero, False, False, 0)

        box.pack_start(label("КОМАНДА", "wp-h2"), False, False, 0)
        team = self._card(12)
        members = [
            ("Bitegt", "Автор и основатель студии. Ночные сборки в 03:00 "
                       "на голом энтузиазме."),
            ("Barry", "Маскот. Пингвин в картонной коробке: "
                      "«If it moves, compile it»."),
            ("Первый Архитектор", "Заложил фундамент вселенной Xshelf OS. "
                                  "Навсегда в Архиве Забытых Вкладок. Press F."),
        ]
        for i, (name, desc) in enumerate(members):
            if i:
                team.pack_start(Gtk.Separator(), False, False, 0)
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row.pack_start(label(name, "wp-row-title"), False, False, 0)
            row.pack_start(label(desc, "wp-dim"), False, False, 0)
            team.pack_start(row, False, False, 0)
        art = Gtk.Label()
        art.set_xalign(0)
        art.set_selectable(False)
        art.set_markup("<tt>" + GLib.markup_escape_text(BARRY_ART) + "</tt>")
        add_class(art, "wp-dim")
        team.pack_start(art, False, False, 6)
        box.pack_start(team, False, False, 0)

        box.pack_start(label("ССЫЛКИ", "wp-h2"), False, False, 0)
        links = self._card(4)
        for uri, text in ((REPO_URL, "Исходный код Wine Protect на GitHub"),
                          (AUTHOR_URL, "GitHub автора: Bitegt")):
            lb = Gtk.LinkButton.new_with_label(uri, text)
            lb.set_halign(Gtk.Align.START)
            links.pack_start(lb, False, False, 0)
        box.pack_start(links, False, False, 0)

        box.pack_start(label("НА ЧЬИХ ПЛЕЧАХ", "wp-h2"), False, False, 0)
        tech = self._card(4)
        for uri, text in (("https://www.winehq.org", "Wine: запуск Windows-программ"),
                          ("https://firejail.wordpress.com", "Firejail: песочница ядра Linux"),
                          ("https://github.com/FeralInteractive/gamemode",
                           "GameMode: игровой буст"),
                          ("https://www.gtk.org", "GTK 3: интерфейс")):
            lb = Gtk.LinkButton.new_with_label(uri, text)
            lb.set_halign(Gtk.Align.START)
            tech.pack_start(lb, False, False, 0)
        box.pack_start(tech, False, False, 0)

        box.pack_start(label("ЛИЦЕНЗИЯ", "wp-h2"), False, False, 0)
        lic = self._card(4)
        lic.pack_start(label("GPL-3.0. Свободная программа: можно использовать, "
                             "изучать, изменять и распространять. Программа "
                             "поставляется без каких-либо гарантий.", "wp-dim"),
                       False, False, 0)
        lb = Gtk.LinkButton.new_with_label("https://www.gnu.org/licenses/gpl-3.0.html",
                                           "Текст лицензии")
        lb.set_halign(Gtk.Align.START)
        lic.pack_start(lb, False, False, 0)
        box.pack_start(lic, False, False, 0)
        box.pack_start(label("© 2026 Double Metal Inc.", "wp-dim"), False, False, 0)
        return sw

    # ───────────────────────────── Обработчики ─────────────────────────────
    def on_nav(self, _lb, row):
        if row is None:
            return
        self.stack.set_visible_child_name(row.page)
        if row.page == "box":
            self.refresh_sandboxes()

    def _group_of(self, key):
        return "prot" if key in BASE_PROT else "opt"

    def _mark_custom(self, key):
        group = self._group_of(key)
        self.packs[group] = "Свой"
        self._applying = True
        try:
            self.pack_buttons[group]["Свой"].set_active(True)
        finally:
            self._applying = False

    def _changed(self, key):
        if not self._applying:
            self._mark_custom(key)
        self.update_summary()
        save_settings(self.opts, self.packs)

    def on_switch(self, sw, _pspec, key):
        self.opts[key] = sw.get_active()
        self._changed(key)

    def on_spin(self, spin, key):
        self.opts[key] = int(spin.get_value())
        self._changed(key)

    def on_combo(self, combo, key):
        cid = combo.get_active_id()
        if cid:
            self.opts[key] = cid
            self._changed(key)

    def set_opt(self, key, value):
        self.opts[key] = value
        w = self.widgets.get(key)
        if isinstance(w, Gtk.Switch):
            w.set_active(bool(value))
        elif isinstance(w, Gtk.SpinButton):
            w.set_value(value)
        elif isinstance(w, Gtk.ComboBoxText):
            w.set_active_id(value)

    def on_pack_toggled(self, rb, group, name):
        if self._applying or not rb.get_active():
            return
        packs = PROT_PACKS if group == "prot" else OPT_PACKS
        vals = packs[name][1]
        self.packs[group] = name
        if vals is not None:
            self._applying = True
            try:
                for key, value in vals.items():
                    if key in (BASE_PROT if group == "prot" else BASE_OPT):
                        self.set_opt(key, value)
            finally:
                self._applying = False
        self.update_summary()
        save_settings(self.opts, self.packs)

    def update_summary(self):
        score, total = protection_score(self.opts)
        self.bar.set_value(score)
        level = ("МАКСИМАЛЬНЫЙ" if score >= 13 else "ВЫСОКИЙ" if score >= 8
                 else "СРЕДНИЙ" if score >= 4 else "НИЗКИЙ")
        self.lbl_level.set_text(f"{level} · {score}/{total}")
        parts = [f"Пак защиты: {self.packs['prot']}", f"пак оптимизации: {self.packs['opt']}"]
        parts.append("интернет выключен" if self.opts["nonet"] else "интернет включён")
        if self.opts["timeout"] > 0:
            parts.append(f"автозавершение через {self.opts['timeout']} мин")
        self.lbl_summary.set_text(" · ".join(parts))

        def mark(ok, name, optional=False):
            color = "#4cc38a" if ok else ("#f5b942" if optional else "#ff6b6e")
            return (f'<span foreground="{color}">{"✓" if ok else "✗"}</span> '
                    f'{GLib.markup_escape_text(name)}')
        self.lbl_tools.set_markup("    ".join([
            mark(have("wine"), "Wine"), mark(have("firejail"), "Firejail"),
            mark(have("gamemoderun"), "GameMode", True)]))
        target = self.selected_file or "программа.exe"
        try:
            plan = plan_launch(target, self.opts)
            env = " ".join(f"{k}={shlex.quote(v)}" for k, v in sorted(plan["env"].items()))
            self.lbl_cmd.set_text(env + " " + shlex.join(plan["cmd"]))
        except Exception as e:  # noqa: BLE001
            self.lbl_cmd.set_text(f"(не удалось построить команду: {e})")

    # ----- файл -----
    def set_file(self, path):
        self.selected_file = os.path.abspath(path)
        self.sha256 = None
        self.lbl_file.set_text(os.path.basename(self.selected_file))
        try:
            size = human_size(os.path.getsize(self.selected_file))
        except OSError:
            size = "?"
        sig, ok = file_signature(self.selected_file)
        self.lbl_info.set_text(f"{size} · {sig}" + ("" if ok else "  ⚠ будьте осторожны"))
        self.lbl_hash.set_text("SHA-256: считаю…")
        self.btn_copy_hash.set_sensitive(False)
        threading.Thread(target=self._hash_worker, args=(self.selected_file,),
                         daemon=True).start()
        self.update_summary()

    def _hash_worker(self, path):
        digest = None
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            digest = h.hexdigest()
        except OSError:
            pass
        GLib.idle_add(self._hash_done, path, digest)

    def _hash_done(self, path, digest):
        if path == self.selected_file:
            self.sha256 = digest
            self.lbl_hash.set_text(f"SHA-256: {digest}" if digest else "SHA-256: не удалось")
            self.btn_copy_hash.set_sensitive(bool(digest))
        return False

    def on_copy_hash(self, _b):
        if self.sha256:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.sha256, -1)

    def on_browse(self, _b):
        dialog = Gtk.FileChooserDialog(title="Выберите программу Windows",
                                       parent=self, action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL,
                           "Открыть", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("Windows: .exe, .msi")
        for pat in ("*.exe", "*.EXE", "*.msi", "*.MSI"):
            flt.add_pattern(pat)
        dialog.add_filter(flt)
        anyf = Gtk.FileFilter()
        anyf.set_name("Все файлы")
        anyf.add_pattern("*")
        dialog.add_filter(anyf)
        if dialog.run() == Gtk.ResponseType.OK:
            self.set_file(dialog.get_filename())
        dialog.destroy()

    def on_drop(self, _w, _ctx, _x, _y, data, _info, _time):
        for uri in data.get_uris():
            path = Gio.File.new_for_uri(uri).get_path()
            if path and os.path.isfile(path):
                self.set_file(path)
                self.nav.select_row(self.nav.get_row_at_index(0))
                break

    # ----- запуск -----
    def on_run(self, _b):
        if self.proc is not None:
            return
        if not self.selected_file:
            self.show_error("Файл не выбран", "Выберите .exe или .msi файл.")
            return
        try:
            cmd, env, cwd = build_launch(self.selected_file, self.opts)
        except LaunchError as e:
            self.show_error("Не удалось запустить", str(e))
            return
        self.append_log(f"\n$ {shlex.join(cmd)}\n")
        try:
            self.proc = subprocess.Popen(
                cmd, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                start_new_session=True)
        except OSError as e:
            self.show_error("Ошибка запуска", str(e))
            return
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self._set_running(True)

    def _reader(self, proc):
        for raw in iter(proc.stdout.readline, b""):
            GLib.idle_add(self.append_log, raw.decode("utf-8", "replace"))
        GLib.idle_add(self._on_exit, proc.wait())

    def _on_exit(self, rc):
        self.proc = None
        self.append_log(f"[процесс завершён, код {rc}]\n")
        self._set_running(False, rc)
        if self.stack.get_visible_child_name() == "box":
            self.refresh_sandboxes()
        return False

    def _set_running(self, running, rc=None):
        self.btn_run.set_sensitive(not running)
        self.btn_stop.set_sensitive(running)
        if running:
            self.lbl_status.set_markup('<span foreground="#4cc38a">●</span> Работает в песочнице')
        elif rc is None:
            self.lbl_status.set_text("")
        else:
            self.lbl_status.set_text(f"Завершено (код {rc}). Подробности во вкладке «Журнал».")

    def on_stop(self, _b):
        proc = self.proc
        if proc is None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        GLib.timeout_add_seconds(4, self._force_kill, proc)

    def _force_kill(self, proc):
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        return False

    def append_log(self, text):
        buf = self.log_buf
        buf.insert(buf.get_end_iter(), text)
        n = buf.get_char_count()
        if n > 300000:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(n - 200000))
        self.log_view.scroll_mark_onscreen(buf.get_mark("end"))
        return False

    def on_copy_log(self, _b):
        buf = self.log_buf
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)

    # ----- песочницы -----
    def on_open_folder(self, _b, path):
        try:
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
        except GLib.Error as e:
            self.show_error("Не удалось открыть папку", e.message)

    def on_delete_one(self, _b, name, title):
        if self.proc is not None:
            self.show_error("Программа запущена", "Сначала остановите запущенную программу.")
            return
        if self.ask("Удалить песочницу?", f"Будут безвозвратно удалены все файлы «{title}»."):
            try:
                delete_sandbox(name)
            except (OSError, ValueError) as e:
                self.show_error("Ошибка удаления", str(e))
            self.refresh_sandboxes()

    def on_clean_all(self, _b):
        if self.proc is not None:
            self.show_error("Программа запущена", "Сначала остановите запущенную программу.")
            return
        if not os.path.isdir(BASE_PREFIX_DIR):
            self.show_info("Очистка", "Песочниц пока нет.")
            return
        if self.ask("Удалить все песочницы?",
                    f"Будут безвозвратно удалены все файлы и префиксы в:\n{BASE_PREFIX_DIR}"):
            try:
                shutil.rmtree(BASE_PREFIX_DIR)
            except OSError as e:
                self.show_error("Ошибка очистки", str(e))
            self.refresh_sandboxes()

    # ----- полный экран и окно -----
    def toggle_fullscreen(self):
        if self.is_fullscreen:
            self.unfullscreen()
        else:
            self.fullscreen()

    def on_window_state(self, _w, event):
        self.is_fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        icon = "view-restore-symbolic" if self.is_fullscreen else "view-fullscreen-symbolic"
        self.btn_fs.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self.btn_fs_side.set_label("Выйти из полного экрана   Esc" if self.is_fullscreen
                                   else "Полный экран   F11")
        return False

    def on_key(self, _w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        if ev.keyval == Gdk.KEY_F11:
            self.toggle_fullscreen()
            return True
        if ev.keyval == Gdk.KEY_Escape and self.is_fullscreen:
            self.unfullscreen()
            return True
        if ctrl and ev.keyval in (Gdk.KEY_o, Gdk.KEY_O):
            self.on_browse(None)
            return True
        if ctrl and ev.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.on_run(None)
            return True
        return False

    def on_delete(self, _w, _ev):
        if self.proc is not None:
            if not self.ask("Программа ещё работает", "Закрыть окно и остановить программу?"):
                return True
            self.on_stop(None)
        save_settings(self.opts, self.packs)
        return False

    # ----- диалоги -----
    def ask(self, title, text):
        d = Gtk.MessageDialog(transient_for=self, flags=0,
                              message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.YES_NO, text=title)
        d.format_secondary_text(text)
        res = d.run()
        d.destroy()
        return res == Gtk.ResponseType.YES

    def show_info(self, title, text):
        self._message(Gtk.MessageType.INFO, title, text)

    def show_error(self, title, text):
        self._message(Gtk.MessageType.ERROR, title, text)

    def _message(self, kind, title, text):
        d = Gtk.MessageDialog(transient_for=self, flags=0, message_type=kind,
                              buttons=Gtk.ButtonsType.OK, text=title)
        d.format_secondary_text(text)
        d.run()
        d.destroy()


def main(argv):
    if len(argv) > 1 and argv[1] in ("-v", "--version"):
        print(f"Wine Protect {APP_VERSION}")
        return 0
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print("Использование: wine-protect [файл.exe|файл.msi]")
        return 0
    if os.geteuid() == 0:
        d = Gtk.MessageDialog(flags=0, message_type=Gtk.MessageType.ERROR,
                              buttons=Gtk.ButtonsType.OK, text="Ошибка безопасности")
        d.format_secondary_text("Запуск Wine Protect от имени суперпользователя (root) запрещён!")
        d.run()
        d.destroy()
        return 1
    win = WineProtectWindow(initial_file=argv[1] if len(argv) > 1 else None)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
