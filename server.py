#!/usr/bin/env python3
"""Applio Cover Studio — a tiny local UI for one-click voice covers.

It wraps the Applio engine that is already installed next to this folder:
  1. upload / record voice material,
  2. upload a song,
  3. train a voice model (or reuse one) and produce the cover.

Run it with run.bat (or the Applio virtualenv's python) and open the printed
http://127.0.0.1:... address. Everything runs locally.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

FROZEN = bool(getattr(sys, "frozen", False))
LAUNCH_DIR = (
    Path(sys.executable).resolve().parent
    if FROZEN
    else Path(__file__).resolve().parent
)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", LAUNCH_DIR))

PARSER = argparse.ArgumentParser(description="Applio Cover Studio")
PARSER.add_argument("--applio-root", default=None, help="Applio install folder")
PARSER.add_argument("--data-dir", default=None, help="Folder for uploads and work")
PARSER.add_argument("--port", type=int, default=None, help="Preferred local port")
PARSER.add_argument(
    "--no-browser", action="store_true", help="Do not open the browser"
)
ARGS, _UNKNOWN_ARGS = PARSER.parse_known_args()

LOCAL_APP_DIR = Path(
    os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
) / "ApplioCoverStudio"
LOCAL_CONFIG = LOCAL_APP_DIR / "config.ini"


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _read_ini(path: Path) -> dict:
    values = {}
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith(("#", ";", "[")):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip().lower()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _config_paths() -> list[Path]:
    return [LAUNCH_DIR / "cover_studio.ini", LOCAL_CONFIG]


def _applio_user_config_paths() -> list[Path]:
    paths = []
    if os.environ.get("APPLIO_CONFIG_FILE"):
        paths.append(Path(os.environ["APPLIO_CONFIG_FILE"]))
    if os.environ.get("APPLIO_CONFIG_DIR"):
        paths.append(Path(os.environ["APPLIO_CONFIG_DIR"]) / "config.json")
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    paths.append(Path(appdata) / "Applio" / "config.json")
    return paths


def _valid_applio_root(root: Path) -> bool:
    venv = root / "data" / "runtime" / ".venv"
    return (
        (
            (venv / "Scripts" / "python.exe").is_file()
            or (venv / "bin" / "python").is_file()
        )
        and (root / "app" / "backend" / "applio" / "rvc").is_dir()
    )


def _registry_applio_roots() -> list[Path]:
    try:
        import winreg
    except ImportError:
        return []
    roots = []
    keys = [
        (
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    ]
    for hive, key_path in keys:
        try:
            key = winreg.OpenKey(hive, key_path)
        except OSError:
            continue
        with key:
            try:
                count = winreg.QueryInfoKey(key)[0]
            except OSError:
                continue
            for index in range(count):
                try:
                    name = winreg.EnumKey(key, index)
                    subkey = winreg.OpenKey(key, name)
                except OSError:
                    continue
                with subkey:
                    try:
                        display = str(winreg.QueryValueEx(subkey, "DisplayName")[0])
                    except OSError:
                        continue
                    if "applio" not in display.lower():
                        continue
                    for value_name in ("InstallLocation", "DisplayIcon"):
                        try:
                            value = (
                                str(winreg.QueryValueEx(subkey, value_name)[0])
                                .strip()
                                .strip('"')
                            )
                        except OSError:
                            continue
                        if not value:
                            continue
                        candidate = Path(value.split(",")[0].strip().strip('"'))
                        if candidate.suffix.lower() in (".exe", ".ico"):
                            candidate = candidate.parent
                        roots.append(candidate)
    return roots


def _candidate_applio_roots() -> list[Path]:
    candidates: list[Path] = []

    def add(value):
        if not value:
            return
        try:
            path = Path(value).expanduser().resolve()
        except (OSError, ValueError):
            return
        if path not in candidates:
            candidates.append(path)

    for value in (
        ARGS.applio_root,
        os.environ.get("APPLIO_HOME"),
        os.environ.get("APPLIO_ROOT"),
    ):
        add(value)
    for config_path in _config_paths():
        add(_read_ini(config_path).get("applio_root"))

    add(LAUNCH_DIR)
    add(LAUNCH_DIR.parent)
    add(LAUNCH_DIR.parent.parent)
    add(Path.cwd())
    for base in (
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("PROGRAMFILES"),
        os.environ.get("PROGRAMFILES(X86)"),
    ):
        if base:
            add(Path(base) / "Programs" / "Applio")
            add(Path(base) / "Applio")
    add(Path.home() / "Applio")
    for letter in "CDEFGH":
        add(Path(f"{letter}:/Applio"))
    for root in _registry_applio_roots():
        add(root)
    return candidates


def _remember_applio_root(root: Path) -> None:
    try:
        LOCAL_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        values = _read_ini(LOCAL_CONFIG)
        current = values.get("applio_root")
        if current:
            try:
                if Path(current).expanduser().resolve() == root.resolve():
                    return
            except (OSError, ValueError):
                pass
        values["applio_root"] = str(root)
        content = "".join(f"{key}={value}\n" for key, value in values.items())
        LOCAL_CONFIG.write_text(content, encoding="utf-8")
    except OSError:
        pass


def _resolve_applio_root() -> Path | None:
    for candidate in _candidate_applio_roots():
        if _valid_applio_root(candidate):
            _remember_applio_root(candidate)
            return candidate
    return None


def _resolve_data_dir() -> Path:
    if ARGS.data_dir:
        return Path(ARGS.data_dir).expanduser().resolve()
    env = os.environ.get("COVER_STUDIO_DATA")
    if env:
        return Path(env).expanduser().resolve()
    for config_path in _config_paths():
        value = _read_ini(config_path).get("data_dir")
        if value:
            path = Path(value).expanduser()
            if not path.is_absolute():
                path = config_path.parent / path
            return path.resolve()
    for candidate in (LAUNCH_DIR / "data", LAUNCH_DIR / "cover_studio" / "data"):
        if candidate.is_dir() and not (candidate / "runtime").is_dir():
            return candidate.resolve()
    return (LOCAL_APP_DIR / "data").resolve()


def _resolve_logs_dir() -> Path:
    env = os.environ.get("APPLIO_LOGS_DIR")
    if env:
        return Path(env).expanduser().resolve()
    for config_path in _applio_user_config_paths():
        config = _load_json(config_path, {})
        if not isinstance(config, dict):
            continue
        value = config.get("logs_move_from") or config.get("logs_dir")
        if value and str(value).strip():
            path = Path(str(value)).expanduser()
            if not path.is_absolute():
                base = RUNTIME if APPLIO_ROOT is not None else LOCAL_APP_DIR
                path = base / path
            return path.resolve()
    if APPLIO_ROOT is None:
        return (LOCAL_APP_DIR / "logs").resolve()
    return (APPLIO_ROOT / "data" / "runtime" / "logs").resolve()


APPLIO_ROOT = _resolve_applio_root()
if APPLIO_ROOT is not None:
    APP_DIR = APPLIO_ROOT / "app"
    RUNTIME = APPLIO_ROOT / "data" / "runtime"
    BACKEND = APP_DIR / "backend" / "applio"
else:
    APP_DIR = RUNTIME = BACKEND = Path()

STATIC_DIR = RESOURCE_DIR / "static"
DATA_DIR = _resolve_data_dir()
TAKES_DIR = DATA_DIR / "takes"
SONGS_DIR = DATA_DIR / "songs"
WORK_DIR = DATA_DIR / "work"
LOGS = _resolve_logs_dir()


def _find_python() -> Path:
    if APPLIO_ROOT is None:
        return Path(sys.executable)
    candidates = [
        RUNTIME / ".venv" / "Scripts" / "python.exe",
        RUNTIME / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def _find_tool(name: str) -> Path | None:
    if APPLIO_ROOT is not None:
        for candidate in (RUNTIME / f"{name}.exe", RUNTIME / name):
            if candidate.is_file():
                return candidate
    found = shutil.which(name)
    return Path(found) if found else None


PYTHON = _find_python()
FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")

TAKES_FILE = DATA_DIR / "takes.json"
SONG_FILE = DATA_DIR / "song.json"
LAST_RUN_FILE = DATA_DIR / "last-run.json"
JOB_LOG_FILE = DATA_DIR / "job.log"
SETTINGS_FILE = DATA_DIR / "settings.json"
INSTANCE_FILE = DATA_DIR / "instance.json"

UVR_MODEL = "mdxc-instvoc-hq"
MAX_UPLOAD = 1024 * 1024 * 1024
ENCRYPTED_AUDIO_EXT = {
    ".ncm",
    ".kgm",
    ".qmc",
    ".qmc0",
    ".qmc3",
    ".mflac",
    ".mgg",
    ".tm0",
    ".tm2",
    ".tm3",
    ".xm",
}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TQDM_RE = re.compile(r"(\d{1,3})%\|")
EPOCH_RE = re.compile(r"\bepoch=(\d+)\b")
CREATE_FLAGS = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0

for directory in (TAKES_DIR, SONGS_DIR, WORK_DIR):
    directory.mkdir(parents=True, exist_ok=True)

LOCK = threading.RLock()
CANCEL_EVENT = threading.Event()
CURRENT = {"proc": None, "pid": None, "stage": None}
RUN_THREAD = None

STATE = {
    "status": "idle",
    "stage": None,
    "stages": [],
    "progress": 0.0,
    "message": "",
    "error": None,
    "outputs": {},
    "started": None,
    "finished": None,
    "voice": None,
    "log": deque(maxlen=500),
}

STAGE_LABELS = {
    "preprocess": "预处理素材",
    "extract": "提取特征",
    "train": "训练音色",
    "index": "生成索引",
    "separate": "分离人声/伴奏",
    "convert": "转换人声",
    "mix": "混音导出",
}
TRAIN_WEIGHTS = {
    "preprocess": 4,
    "extract": 6,
    "train": 80,
    "index": 2,
    "separate": 4,
    "convert": 3,
    "mix": 1,
}
REUSE_WEIGHTS = {"separate": 50, "convert": 40, "mix": 10}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Cancelled(Exception):
    pass


class JobError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Small storage / formatting helpers
# --------------------------------------------------------------------------- #


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def load_takes() -> list[dict]:
    takes = read_json(TAKES_FILE, [])
    if not isinstance(takes, list):
        return []
    return [take for take in takes if take.get("file") and Path(take["file"]).is_file()]


def save_takes(takes: list[dict]) -> None:
    write_json(TAKES_FILE, takes)


def load_song() -> dict | None:
    song = read_json(SONG_FILE, None)
    if isinstance(song, dict) and song.get("file") and Path(song["file"]).is_file():
        return song
    return None


def safe_name(filename: str, fallback: str = "audio") -> str:
    name = Path(filename or fallback).name
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" .")
    return (name or fallback)[:80]


def clean_voice_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (name or "").strip())
    return name[:40].strip(" .")


def child_env() -> dict:
    env = os.environ.copy()
    paths = [str(APP_DIR), str(BACKEND), str(RUNTIME)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["APPLIO_LOGS_DIR"] = str(LOGS)
    env["APPLIO_ROOT"] = str(RUNTIME)
    env["APPLIO_BACKEND_ROOT"] = str(BACKEND)
    return env


def run_ffmpeg(src: Path, dst: Path, channels: int, sample_rate: int = 44100) -> None:
    if FFMPEG is None:
        raise ApiError(500, "找不到 ffmpeg.exe，请确认 Applio 安装完整。")
    command = [
        str(FFMPEG),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    result = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        reason = detail[-1] if detail else "未知错误"
        raise ApiError(400, f"音频转换失败：{reason}")


def probe_duration(path: Path) -> float:
    if FFPROBE is not None:
        result = subprocess.run(
            [
                str(FFPROBE),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            return round(float(result.stdout.strip()), 2)
        except ValueError:
            pass
    return 0.0


# --------------------------------------------------------------------------- #
# State / logging
# --------------------------------------------------------------------------- #


def emit(text: str) -> None:
    line = ANSI_RE.sub("", text).rstrip()
    if not line:
        return
    with LOCK:
        STATE["log"].append(line)
    try:
        with JOB_LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def update_state(**kwargs) -> None:
    with LOCK:
        STATE.update(kwargs)


def set_progress(value: float) -> None:
    value = max(0.0, min(100.0, value))
    with LOCK:
        STATE["progress"] = round(value, 1)


def set_stage_status(stage_id: str, status: str) -> None:
    with LOCK:
        for stage in STATE["stages"]:
            if stage["id"] == stage_id:
                stage["status"] = status
                if status == "running":
                    STATE["stage"] = stage_id
                break


def plan_stages(reuse: bool) -> list[dict]:
    ids = list(REUSE_WEIGHTS) if reuse else list(TRAIN_WEIGHTS)
    weights = REUSE_WEIGHTS if reuse else TRAIN_WEIGHTS
    total = sum(weights.values())
    plan = []
    cursor = 0.0
    for stage_id in ids:
        width = weights[stage_id] / total * 100.0
        plan.append(
            {
                "id": stage_id,
                "label": STAGE_LABELS[stage_id],
                "status": "pending",
                "lo": cursor,
                "hi": cursor + width,
            }
        )
        cursor += width
    return plan


def last_log_lines(count: int = 12) -> str:
    with LOCK:
        return "\n".join(list(STATE["log"])[-count:])


def applio_realtime_running() -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            return sock.connect_ex(("127.0.0.1", 8001)) == 0
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Process runner with streaming progress
# --------------------------------------------------------------------------- #


def run_command(
    command: list[str],
    stage_id: str,
    *,
    total_epoch: int | None = None,
    capture_json: bool = False,
    allow_oom_retry: bool = False,
) -> dict:
    if CANCEL_EVENT.is_set():
        raise Cancelled()

    plan = {stage["id"]: stage for stage in STATE["stages"]}
    stage = plan.get(stage_id)
    lo = stage["lo"] if stage else 0.0
    hi = stage["hi"] if stage else 100.0
    label = STAGE_LABELS.get(stage_id, stage_id)

    set_stage_status(stage_id, "running")
    update_state(stage=stage_id, message=f"{label}…")
    set_progress(lo)
    emit(f"\n=== {label} ===")
    emit("$ " + " ".join(str(part) for part in command))

    proc = subprocess.Popen(
        command,
        cwd=str(RUNTIME),
        env=child_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        creationflags=CREATE_FLAGS,
    )
    CURRENT["proc"] = proc
    CURRENT["pid"] = proc.pid
    CURRENT["stage"] = stage_id
    payload: dict = {}
    oom = False

    def handle(text: str) -> None:
        nonlocal payload, oom
        text = ANSI_RE.sub("", text).strip()
        if not text:
            return
        if "out of memory" in text.lower():
            oom = True
        if text.startswith("APPLIO_JSON:"):
            try:
                payload = json.loads(text[len("APPLIO_JSON:") :])
            except ValueError:
                pass
            return
        if text.startswith("APPLIO_STAGE:"):
            update_state(message=text[len("APPLIO_STAGE:") :].strip() or label)
            emit(text)
            return
        if total_epoch:
            match = EPOCH_RE.search(text)
            if match:
                epoch = int(match.group(1))
                set_progress(lo + (hi - lo) * min(1.0, epoch / total_epoch))
                update_state(message=f"训练中：第 {epoch}/{total_epoch} 轮")
                emit(text)
                return
        match = TQDM_RE.search(text)
        if match:
            set_progress(lo + (hi - lo) * min(1.0, int(match.group(1)) / 100.0))
            return
        emit(text)

    try:
        fd = proc.stdout.fileno()
        buffer = b""
        while True:
            try:
                chunk = os.read(fd, 8192)
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk
            while True:
                match = re.search(rb"[\r\n]", buffer)
                if not match:
                    break
                line = buffer[: match.start()]
                buffer = buffer[match.end() :]
                handle(line.decode("utf-8", "replace"))
        if buffer:
            handle(buffer.decode("utf-8", "replace"))
        proc.wait()
    finally:
        CURRENT["proc"] = None
        CURRENT["pid"] = None
        CURRENT["stage"] = None
        try:
            proc.stdout.close()  # type: ignore[union-attr]
        except OSError:
            pass

    if CANCEL_EVENT.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        set_stage_status(stage_id, "error")
        if allow_oom_retry and oom:
            raise JobError("__OOM__")
        raise JobError(f"{label}失败（退出码 {proc.returncode}）。{last_log_lines(6)}")

    set_progress(hi)
    set_stage_status(stage_id, "done")
    return payload


# --------------------------------------------------------------------------- #
# Models / training / conversion
# --------------------------------------------------------------------------- #


def list_models() -> list[dict]:
    models = []
    if not LOGS.is_dir():
        return models
    for folder in sorted(LOGS.iterdir()):
        if not folder.is_dir():
            continue
        candidates = [
            p
            for p in folder.glob("*.pth")
            if not p.name.startswith(("G_", "D_")) and p.stat().st_size > 0
        ]
        if not candidates:
            continue
        pth = max(candidates, key=lambda p: p.stat().st_mtime)
        indexes = sorted(folder.glob("*.index"))
        index = indexes[0] if indexes else None
        models.append(
            {
                "id": folder.name,
                "name": folder.name,
                "pth": str(pth),
                "index": str(index) if index else "",
                "mtime": pth.stat().st_mtime,
            }
        )
    models.sort(key=lambda item: item["mtime"], reverse=True)
    return models


def pretrained_paths(sample_rate: int) -> tuple[Path, Path]:
    folder = RUNTIME / "rvc" / "models" / "pretraineds" / "hifi-gan"
    rate = sample_rate // 1000
    generator = folder / f"f0G{rate}k.pth"
    discriminator = folder / f"f0D{rate}k.pth"
    if generator.is_file() and discriminator.is_file():
        return generator, discriminator

    update_state(message="下载预训练权重…")
    snippet = (
        "import sys;"
        f"sys.path.insert(0, r'{BACKEND}');"
        "from rvc.lib.tools.prerequisites_download import ensure_pretrained;"
        f"ensure_pretrained('HiFi-GAN', {sample_rate})"
    )
    subprocess.run(
        [str(PYTHON), "-u", "-c", snippet],
        cwd=str(RUNTIME),
        env=child_env(),
        check=True,
    )
    if not (generator.is_file() and discriminator.is_file()):
        raise JobError(f"缺少 {sample_rate} Hz 预训练权重，下载未完成。")
    return generator, discriminator


def newest_trained_model(exp_dir: Path, voice: str) -> tuple[Path, Path]:
    candidates = [p for p in exp_dir.glob(f"{voice}_*e_*s.pth") if p.stat().st_size > 0]
    if not candidates:
        candidates = [
            p
            for p in exp_dir.glob("*.pth")
            if not p.name.startswith(("G_", "D_")) and p.stat().st_size > 0
        ]
    if not candidates:
        raise JobError("训练结束但没有找到模型文件（.pth）。")
    pth = max(candidates, key=lambda p: p.stat().st_mtime)
    index = exp_dir / f"{voice}.index"
    if not index.is_file():
        indexes = sorted(exp_dir.glob("*.index"))
        index = indexes[0] if indexes else None
    return pth, index  # type: ignore[return-value]


def ensure_uvr_dependencies() -> None:
    """Install the optional separation stack on first use (fast when present)."""
    snippet = (
        "import sys;"
        f"sys.path.insert(0, r'{RUNTIME}');"
        "from uvr.install import ensure_dependencies;"
        "ensure_dependencies()"
    )
    result = subprocess.run(
        [str(PYTHON), "-u", "-c", snippet],
        cwd=str(RUNTIME),
        env=child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-8:])
        raise JobError(f"音频分离组件准备失败：\n{tail}")
    if "Installing optional" in output:
        for line in output.strip().splitlines():
            emit(line)
    emit("音频分离组件已就绪。")


def find_stem(stems: dict, keywords: tuple[str, ...]) -> Path | None:
    for name, path in stems.items():
        lowered = str(name).lower()
        if any(keyword in lowered for keyword in keywords):
            candidate = Path(path)
            if not candidate.is_absolute():
                candidate = RUNTIME / candidate
            if candidate.is_file():
                return candidate
    return None


def _job_worker(config: dict) -> None:
    try:
        CANCEL_EVENT.clear()
        if applio_realtime_running():
            emit(
                "提示：检测到 Applio 主程序/实时服务正在运行。"
                "训练会和其他任务抢显存，建议先关闭 Applio 主程序。"
            )
        voice = config["voice"]
        sample_rate = int(config["sample_rate"])
        epochs = int(config["epochs"])
        batch_size = int(config["batch_size"])
        reuse_id = config.get("reuse") or ""
        reuse = bool(reuse_id)

        song = load_song()
        takes = load_takes()
        if not song:
            raise JobError("请先上传要翻唱的歌曲。")
        if not reuse and not takes:
            raise JobError("请先上传或录制音色素材。")

        WORK_DIR.mkdir(parents=True, exist_ok=True)
        for old in WORK_DIR.glob("*"):
            if old.is_file():
                old.unlink(missing_ok=True)
        uvr_tmp_root = RUNTIME / "assets" / "audios" / "uvr"
        if uvr_tmp_root.is_dir():
            for old in uvr_tmp_root.glob("cover-studio-*"):
                shutil.rmtree(old, ignore_errors=True)

        if reuse:
            model_entry = next((m for m in list_models() if m["id"] == reuse_id), None)
            if not model_entry:
                raise JobError(f"找不到已有模型：{reuse_id}")
            voice = reuse_id
            pth = Path(model_entry["pth"])
            index = Path(model_entry["index"]) if model_entry["index"] else None
            update_state(message=f"使用已有音色：{reuse_id}")
            emit(f"复用模型：{pth}")
            if index:
                emit(f"索引文件：{index}")
        else:
            exp_dir = LOGS / voice
            if exp_dir.exists():
                stamp = datetime.now().strftime("%m%d-%H%M")
                voice = f"{voice}-{stamp}"
                exp_dir = LOGS / voice
                emit(f"同名模型已存在，本次使用新名称：{voice}")
            exp_dir.mkdir(parents=True, exist_ok=True)
            update_state(voice=voice)

            cores = max(1, min(8, (os.cpu_count() or 4) // 2))
            save_every = max(1, min(50, epochs // 10 if epochs >= 20 else 1))
            pretrain_g, pretrain_d = pretrained_paths(sample_rate)

            preprocess_cmd = [
                str(PYTHON),
                str(BACKEND / "rvc" / "train" / "preprocess" / "preprocess.py"),
                str(exp_dir),
                str(TAKES_DIR),
                str(sample_rate),
                str(cores),
                "Automatic",
                "False",
                "3.0",
                "0.3",
                "none",
            ]
            extract_cmd = [
                str(PYTHON),
                str(BACKEND / "rvc" / "train" / "extract" / "extract.py"),
                str(exp_dir),
                "rmvpe",
                str(cores),
                "0",
                str(sample_rate),
                "contentvec",
                "None",
                "2",
            ]
            train_cmd = [
                str(PYTHON),
                str(BACKEND / "rvc" / "train" / "train.py"),
                voice,
                str(save_every),
                str(epochs),
                str(pretrain_g),
                str(pretrain_d),
                "0",
                str(batch_size),
                str(sample_rate),
                "False",
                "True",
                "False",
                "False",
                "HiFi-GAN",
                str(bool(config.get("checkpointing"))),
            ]
            index_cmd = [
                str(PYTHON),
                str(BACKEND / "rvc" / "train" / "process" / "extract_index.py"),
                str(exp_dir),
                "Auto",
            ]

            run_command(preprocess_cmd, "preprocess")
            run_command(extract_cmd, "extract")
            try:
                run_command(
                    train_cmd, "train", total_epoch=epochs, allow_oom_retry=True
                )
            except JobError as error:
                if str(error) != "__OOM__":
                    raise
                if batch_size <= 1 and config.get("checkpointing"):
                    raise JobError("显存不足，训练失败。请降低采样率或换用更小的数据集。")
                batch_size = max(1, batch_size // 2)
                update_state(
                    message=f"显存不足，降低批处理到 {batch_size} 并开启梯度检查点重试…"
                )
                emit("检测到 CUDA 显存不足，自动降批重试。")
                train_cmd[8] = str(batch_size)
                train_cmd[15] = "True"
                run_command(
                    train_cmd,
                    "train",
                    total_epoch=epochs,
                    allow_oom_retry=True,
                )
            run_command(index_cmd, "index")
            pth, index = newest_trained_model(exp_dir, voice)
            update_state(voice=voice)

        # ---- separate ------------------------------------------------------ #
        ensure_uvr_dependencies()
        update_state(message="准备音频分离…")
        # UVR computes relative paths from the Applio root, so its output must
        # stay on the same drive. Work data can live elsewhere (e.g. %LOCALAPPDATA%).
        uvr_tmp_root = RUNTIME / "assets" / "audios" / "uvr"
        stems_dir = uvr_tmp_root / f"cover-studio-{uuid.uuid4().hex}"
        stems_dir.mkdir(parents=True, exist_ok=True)
        separation_cmd = [
            str(PYTHON),
            "-m",
            "uvr.separate",
            "--input-path",
            str(song["file"]),
            "--model",
            UVR_MODEL,
            "--output-dir",
            str(stems_dir),
            "--output-format",
            "wav",
            "--device",
            "auto",
            "--mdxc-overlap",
            "8",
        ]
        payload = run_command(separation_cmd, "separate", capture_json=True)
        stems = payload.get("stems") or {}
        vocals = find_stem(stems, ("vocal", "vox", "voice", "acapella", "dry"))
        instrumental = find_stem(
            stems, ("instrument", "inst", "karaoke", "other", "accomp")
        )
        if vocals is None or instrumental is None:
            found = list(stems_dir.glob("*.wav"))
            if vocals is None:
                vocals = next(
                    (p for p in found if "vocal" in p.name.lower()), None
                )
            if instrumental is None:
                instrumental = next(
                    (
                        p
                        for p in found
                        if "instrument" in p.name.lower()
                        or "inst" in p.name.lower()
                    ),
                    None,
                )
        if vocals is None or instrumental is None:
            raise JobError("人声分离没有输出完整的人声和伴奏，请重试。")
        vocals_out = WORK_DIR / "vocals.wav"
        instrumental_out = WORK_DIR / "instrumental.wav"
        shutil.copyfile(vocals, vocals_out)
        shutil.copyfile(instrumental, instrumental_out)
        shutil.rmtree(stems_dir, ignore_errors=True)
        emit(f"人声：{vocals_out}")
        emit(f"伴奏：{instrumental_out}")

        # ---- convert ------------------------------------------------------- #
        converted = WORK_DIR / "vocals_converted.wav"
        infer_cmd = [
            str(PYTHON),
            str(APP_DIR / "backend" / "python" / "inference" / "runtime.py"),
            "infer",
            "--input-path",
            str(vocals_out),
            "--output-path",
            str(converted),
            "--pth-path",
            str(pth),
            "--index-path",
            str(index or ""),
            "--pitch",
            str(int(config.get("pitch", 0))),
            "--f0-method",
            "rmvpe",
            "--index-rate",
            str(float(config.get("index_rate", 0.75))),
            "--volume-envelope",
            "1.0",
            "--protect",
            "0.5",
            "--export-format",
            "WAV",
            "--embedder-model",
            "contentvec",
        ]
        run_command(infer_cmd, "convert")
        if not converted.is_file():
            raise JobError("人声转换没有生成输出文件。")

        # ---- mix ----------------------------------------------------------- #
        cover_wav = WORK_DIR / "cover.wav"
        cover_mp3 = WORK_DIR / "cover.mp3"
        vocal_db = float(config.get("vocal_db", 0))
        inst_db = float(config.get("inst_db", 0))
        mix_filter = (
            f"[0:a]volume={vocal_db}dB[v];"
            f"[1:a]volume={inst_db}dB[i];"
            "[v][i]amix=inputs=2:duration=longest:dropout_transition=0,"
            "volume=2,alimiter=limit=0.95[out]"
        )
        mix_cmd = [
            str(FFMPEG),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(converted),
            "-i",
            str(instrumental_out),
            "-filter_complex",
            mix_filter,
            "-map",
            "[out]",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(cover_wav),
        ]
        run_command(mix_cmd, "mix")
        if FFMPEG is not None:
            subprocess.run(
                [
                    str(FFMPEG),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(cover_wav),
                    "-codec:a",
                    "libmp3lame",
                    "-b:a",
                    "192k",
                    str(cover_mp3),
                ],
                capture_output=True,
            )

        outputs = {
            "cover_wav": "cover.wav",
            "cover_mp3": "cover.mp3" if cover_mp3.is_file() else "",
            "converted": "vocals_converted.wav",
            "vocals": "vocals.wav",
            "instrumental": "instrumental.wav",
        }
        finished = now_iso()
        update_state(
            status="done",
            progress=100.0,
            message="翻唱已生成，可以试听或下载。",
            outputs=outputs,
            finished=finished,
        )
        write_json(
            LAST_RUN_FILE,
            {
                "status": "done",
                "outputs": outputs,
                "message": "翻唱已生成，可以试听或下载。",
                "voice": voice,
                "finished": finished,
            },
        )
        emit("完成。")
    except Cancelled:
        update_state(status="cancelled", message="任务已取消。", finished=now_iso())
        emit("任务已取消。")
    except JobError as error:
        message = str(error)
        if message == "__OOM__":
            message = "显存不足，训练失败。请降低采样率或批处理大小。"
        update_state(
            status="error",
            error=message,
            message=message,
            finished=now_iso(),
        )
        emit(f"错误：{message}")
    except Exception as error:  # noqa: BLE001 - surfaced in the UI
        message = f"{type(error).__name__}: {error}"
        update_state(
            status="error",
            error=message,
            message="生成失败，请查看日志。",
            finished=now_iso(),
        )
        emit(f"错误：{message}")
    finally:
        CURRENT["proc"] = None
        CURRENT["pid"] = None
        CANCEL_EVENT.clear()


def start_job(config: dict) -> None:
    global RUN_THREAD
    with LOCK:
        if STATE["status"] == "running":
            raise ApiError(409, "已有任务正在运行，请等待完成或先取消。")
        voice = clean_voice_name(config.get("voice", ""))
        reuse = config.get("reuse") or ""
        if not reuse and not voice:
            raise ApiError(400, "请填写音色名称。")
        takes = load_takes()
        if not reuse and not takes:
            raise ApiError(400, "请先上传或录制音色素材。")
        if not load_song():
            raise ApiError(400, "请先上传要翻唱的歌曲。")
        if not reuse:
            total_duration = sum(float(take.get("duration") or 0) for take in takes)
            if total_duration < 10:
                raise ApiError(400, "音色素材太短（少于 10 秒），请多录一些。")
            if total_duration < 180:
                emit(
                    f"提示：当前素材约 {total_duration / 60:.1f} 分钟，"
                    "建议 5 分钟以上效果更稳定。"
                )

        config = {
            "voice": voice,
            "reuse": reuse,
            "sample_rate": int(config.get("sample_rate", 40000)),
            "epochs": max(1, min(2000, int(config.get("epochs", 200)))),
            "batch_size": max(1, min(32, int(config.get("batch_size", 4)))),
            "pitch": max(-24, min(24, int(config.get("pitch", 0)))),
            "index_rate": max(0.0, min(1.0, float(config.get("index_rate", 0.75)))),
            "vocal_db": max(-24.0, min(24.0, float(config.get("vocal_db", 0)))),
            "inst_db": max(-24.0, min(24.0, float(config.get("inst_db", 0)))),
            "checkpointing": bool(config.get("checkpointing", False)),
        }
        if config["sample_rate"] not in (32000, 40000, 48000):
            raise ApiError(400, "不支持的采样率。")

        save_settings(config)
        JOB_LOG_FILE.write_text("", encoding="utf-8")
        STATE.update(
            status="running",
            stage=None,
            stages=plan_stages(bool(reuse)),
            progress=0.0,
            message="准备中…",
            error=None,
            outputs={},
            started=now_iso(),
            finished=None,
            voice=voice or reuse,
        )
        STATE["log"].clear()
        write_json(LAST_RUN_FILE, {"status": "running", "started": now_iso()})
        RUN_THREAD = threading.Thread(
            target=_job_worker, args=(config,), daemon=True, name="cover-job"
        )
        RUN_THREAD.start()


def cancel_job() -> None:
    CANCEL_EVENT.set()
    with LOCK:
        pid = CURRENT.get("pid")
    if pid and os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
        )
    elif pid:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    update_state(message="正在取消…")


# --------------------------------------------------------------------------- #
# Settings / uploads
# --------------------------------------------------------------------------- #


def save_settings(config: dict) -> None:
    keep = {
        key: config.get(key)
        for key in (
            "sample_rate",
            "epochs",
            "batch_size",
            "pitch",
            "index_rate",
            "vocal_db",
            "inst_db",
        )
    }
    write_json(SETTINGS_FILE, keep)


def log_upload(filename: str, size: int, route: str, result: str) -> None:
    line = (
        f"{now_iso()} | {route} | {Path(filename or 'audio').name} | "
        f"{size} bytes | {result}"
    )
    try:
        with (DATA_DIR / "upload.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    print(f"[upload] {line}", flush=True)


def log_upload_error(filename: str, message: str) -> None:
    log_upload(filename, -1, "upload", f"error: {message}")


def validate_upload_name(filename: str) -> None:
    ext = Path(filename or "").suffix.lower()
    if ext in ENCRYPTED_AUDIO_EXT:
        raise ApiError(
            400,
            "这是加密音乐格式，请先在音乐软件里导出为 MP3/WAV/FLAC 再上传。",
        )


def add_take(filename: str, payload: bytes) -> dict:
    validate_upload_name(filename)
    if not payload:
        raise ApiError(400, "上传内容为空。")
    take_id = uuid.uuid4().hex
    source = TAKES_DIR / f"{take_id}-{safe_name(filename)}"
    source.write_bytes(payload)
    target = TAKES_DIR / f"{take_id}.wav"
    try:
        run_ffmpeg(source, target, channels=1)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        source.unlink(missing_ok=True)
    duration = probe_duration(target)
    display_name = Path(filename or "").name.strip()[:80] or "recording"
    take = {
        "id": take_id,
        "name": display_name,
        "file": str(target),
        "duration": duration,
        "created": now_iso(),
    }
    takes = load_takes()
    takes.append(take)
    save_takes(takes)
    return take


def set_song(filename: str, payload: bytes) -> dict:
    validate_upload_name(filename)
    if not payload:
        raise ApiError(400, "上传内容为空。")
    song_id = uuid.uuid4().hex
    source = SONGS_DIR / f"{song_id}-{safe_name(filename)}"
    source.write_bytes(payload)
    target = SONGS_DIR / f"{song_id}.wav"
    try:
        run_ffmpeg(source, target, channels=2)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        source.unlink(missing_ok=True)
    old = load_song()
    if old:
        Path(old["file"]).unlink(missing_ok=True)
    song = {
        "id": song_id,
        "name": Path(filename or "").name.strip()[:80] or "song",
        "file": str(target),
        "duration": probe_duration(target),
        "created": now_iso(),
    }
    write_json(SONG_FILE, song)
    return song


def parse_multipart(body: bytes, content_type: str) -> list[tuple[str, str, bytes]]:
    match = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not match:
        raise ApiError(400, "无效的上传格式。")
    boundary = b"--" + match.group(1).encode("latin-1")
    parts = []
    for chunk in body.split(boundary)[1:]:
        if chunk.startswith(b"--"):
            break
        chunk = chunk.lstrip(b"\r\n")
        if b"\r\n\r\n" not in chunk:
            continue
        header_blob, data = chunk.split(b"\r\n\r\n", 1)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        headers = header_blob.decode("utf-8", "replace")
        filename = re.search(r'filename="([^"]*)"', headers)
        field = re.search(r'name="([^"]*)"', headers)
        if filename is not None:
            parts.append(
                (
                    field.group(1) if field else "file",
                    filename.group(1),
                    data,
                )
            )
    return parts


def public_state() -> dict:
    with LOCK:
        snapshot = {
            "status": STATE["status"],
            "stage": STATE["stage"],
            "stages": [dict(stage) for stage in STATE["stages"]],
            "progress": STATE["progress"],
            "message": STATE["message"],
            "error": STATE["error"],
            "outputs": dict(STATE["outputs"]),
            "started": STATE["started"],
            "finished": STATE["finished"],
            "voice": STATE["voice"],
            "log": list(STATE["log"]),
        }
    takes = load_takes()
    snapshot["takes"] = takes
    snapshot["song"] = load_song()
    snapshot["models"] = list_models()
    snapshot["total_take_seconds"] = round(
        sum(float(take.get("duration") or 0) for take in takes), 1
    )
    snapshot["settings"] = read_json(SETTINGS_FILE, {})
    snapshot["server"] = {
        "python": str(PYTHON),
        "runtime": str(RUNTIME),
        "ffmpeg": str(FFMPEG) if FFMPEG else None,
        "uvr_model": UVR_MODEL,
        "data_dir": str(DATA_DIR),
        "logs": str(LOGS),
        "applio_root": str(APPLIO_ROOT) if APPLIO_ROOT else None,
    }
    return snapshot


def load_last_run() -> None:
    last = read_json(LAST_RUN_FILE, None)
    if not isinstance(last, dict) or last.get("status") != "done":
        return
    outputs = last.get("outputs") or {}
    if outputs and not all(
        (WORK_DIR / name).is_file() for name in outputs.values() if name
    ):
        return
    update_state(
        status="done",
        outputs=outputs,
        message=last.get("message") or "上次生成完成。",
        voice=last.get("voice"),
        finished=last.get("finished"),
        progress=100.0,
    )


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #


class Handler(BaseHTTPRequestHandler):
    server_version = "CoverStudio/1.0"

    def log_message(self, fmt, *args):  # keep the console readable
        if args and str(args[0]).startswith(("4", "5")):
            sys.stderr.write("[http] " + fmt % args + "\n")

    # -- responses ---------------------------------------------------------- #
    def send_json(self, status: int, value) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json(status, {"error": message})

    def serve_path(self, path: Path, download_name: str | None = None) -> None:
        try:
            self._serve_path(path, download_name)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _serve_path(self, path: Path, download_name: str | None = None) -> None:
        if not path.is_file():
            self.send_error_json(404, "文件不存在。")
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        status = 200
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                if match.group(1):
                    start = int(match.group(1))
                if match.group(2):
                    end = min(int(match.group(2)), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download_name:
            self.send_header(
                "Content-Disposition",
                f"attachment; filename*=UTF-8''{quote(download_name)}",
            )
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                block = handle.read(min(1024 * 256, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > MAX_UPLOAD:
            log_upload("(request body)", length, self.path, "too large")
            raise ApiError(413, "文件太大（上限 1 GB）。")
        return self.rfile.read(length)

    # -- routes ------------------------------------------------------------- #
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        try:
            if route in ("/", "/index.html"):
                self.serve_path(STATIC_DIR / "index.html")
                return
            if route == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if route == "/api/state":
                self.send_json(200, public_state())
                return
            if route == "/api/models":
                self.send_json(200, {"models": list_models()})
                return
            if route.startswith("/api/output/"):
                name = unquote(route[len("/api/output/") :])
                candidate = (WORK_DIR / name).resolve()
                if not candidate.is_relative_to(WORK_DIR.resolve()) or not candidate.is_file():
                    self.send_error_json(404, "输出文件不存在。")
                    return
                download = None
                if "download=1" in (parsed.query or ""):
                    download = (
                        f"cover{Path(name).suffix}"
                        if name.startswith("cover")
                        else Path(name).name
                    )
                self.serve_path(candidate, download_name=download)
                return
            if route.startswith("/api/take/"):
                take_id = route[len("/api/take/") :].split("/")[0]
                take = next((t for t in load_takes() if t["id"] == take_id), None)
                if not take:
                    self.send_error_json(404, "录音不存在。")
                    return
                self.serve_path(Path(take["file"]))
                return
            if route == "/api/song/audio":
                song = load_song()
                if not song:
                    self.send_error_json(404, "还没有上传歌曲。")
                    return
                self.serve_path(Path(song["file"]))
                return
            self.send_error_json(404, "未知地址。")
        except ApiError as error:
            self.send_error_json(error.status, str(error))
        except Exception as error:  # noqa: BLE001
            self.send_error_json(500, f"{type(error).__name__}: {error}")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        try:
            if STATE["status"] == "running" and route.startswith("/api/upload"):
                raise ApiError(409, "任务运行中，暂时不能修改素材。")

            if route.startswith("/api/upload/"):
                body = self.read_body()
                parts = parse_multipart(body, self.headers.get("Content-Type", ""))
                if not parts:
                    log_upload("(no file)", len(body), route, "no file parts")
                    raise ApiError(400, "没有收到文件。")
                if route == "/api/upload/training":
                    created = []
                    for _, name, data in parts:
                        log_upload(name, len(data), route, "received")
                        try:
                            created.append(add_take(name, data))
                            log_upload(name, len(data), route, "ok")
                        except ApiError as error:
                            log_upload_error(name, str(error))
                            raise ApiError(
                                error.status, f"{Path(name).name}：{error}"
                            )
                        except Exception as error:  # noqa: BLE001
                            log_upload_error(
                                name, f"{type(error).__name__}: {error}"
                            )
                            raise
                    self.send_json(200, {"takes": created})
                    return
                if route == "/api/upload/recording":
                    _, name, data = parts[0]
                    log_upload(name, len(data), route, "received")
                    try:
                        take = add_take(name or "recording.webm", data)
                        log_upload(name, len(data), route, "ok")
                    except ApiError as error:
                        log_upload_error(name, str(error))
                        raise ApiError(error.status, f"{Path(name).name}：{error}")
                    except Exception as error:  # noqa: BLE001
                        log_upload_error(name, f"{type(error).__name__}: {error}")
                        raise
                    self.send_json(200, {"take": take})
                    return
                if route == "/api/upload/song":
                    _, name, data = parts[0]
                    log_upload(name, len(data), route, "received")
                    try:
                        song = set_song(name, data)
                        log_upload(name, len(data), route, "ok")
                    except ApiError as error:
                        log_upload_error(name, str(error))
                        raise ApiError(error.status, f"{Path(name).name}：{error}")
                    except Exception as error:  # noqa: BLE001
                        log_upload_error(name, f"{type(error).__name__}: {error}")
                        raise
                    self.send_json(200, {"song": song})
                    return
                raise ApiError(404, "未知上传地址。")

            if route == "/api/start":
                body = json.loads(self.read_body() or b"{}")
                if not isinstance(body, dict):
                    raise ApiError(400, "无效的请求内容。")
                start_job(body)
                self.send_json(200, {"ok": True})
                return
            if route == "/api/cancel":
                cancel_job()
                self.send_json(200, {"ok": True})
                return
            if route == "/api/clear/takes":
                for take in load_takes():
                    Path(take["file"]).unlink(missing_ok=True)
                save_takes([])
                self.send_json(200, {"ok": True})
                return
            if route == "/api/clear/song":
                song = load_song()
                if song:
                    Path(song["file"]).unlink(missing_ok=True)
                SONG_FILE.unlink(missing_ok=True)
                self.send_json(200, {"ok": True})
                return
            self.send_error_json(404, "未知地址。")
        except ApiError as error:
            self.send_error_json(error.status, str(error))
        except json.JSONDecodeError:
            self.send_error_json(400, "无效的 JSON 请求。")
        except Exception as error:  # noqa: BLE001
            self.send_error_json(500, f"{type(error).__name__}: {error}")

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        try:
            if STATE["status"] == "running":
                raise ApiError(409, "任务运行中，暂时不能修改素材。")
            if route.startswith("/api/take/"):
                take_id = route[len("/api/take/") :].split("/")[0]
                takes = load_takes()
                keep = []
                for take in takes:
                    if take["id"] == take_id:
                        Path(take["file"]).unlink(missing_ok=True)
                    else:
                        keep.append(take)
                save_takes(keep)
                self.send_json(200, {"ok": True})
                return
            if route == "/api/song":
                song = load_song()
                if song:
                    Path(song["file"]).unlink(missing_ok=True)
                SONG_FILE.unlink(missing_ok=True)
                self.send_json(200, {"ok": True})
                return
            self.send_error_json(404, "未知地址。")
        except ApiError as error:
            self.send_error_json(error.status, str(error))
        except Exception as error:  # noqa: BLE001
            self.send_error_json(500, f"{type(error).__name__}: {error}")


def fatal(message: str) -> None:
    print("\n" + message + "\n", flush=True)
    try:
        if sys.stdin and sys.stdin.isatty():
            input("按回车退出…")
    except (EOFError, OSError):
        pass
    raise SystemExit(1)


def _root_guidance() -> str:
    tried = "\n".join(f"  - {path}" for path in _candidate_applio_roots()[:10])
    return (
        "没有找到 Applio 安装目录。\n"
        "请把 ApplioCoverStudio.exe 放到 Applio 安装目录下"
        "（和 applio-desktop.exe 同级），\n"
        "或在 exe 旁边新建 cover_studio.ini，写入：\n"
        "  applio_root=D:\\Applio\n"
        "也可以用命令行：ApplioCoverStudio.exe --applio-root \"D:\\Applio\"\n"
        "需要先完成 Applio 安装/初始化，确保 data\\runtime\\.venv 存在。\n"
        f"\n已尝试：\n{tried}"
    )


def check_runtime() -> None:
    if APPLIO_ROOT is None:
        fatal(_root_guidance())
    problems = []
    if not (BACKEND / "rvc").is_dir():
        problems.append(f"找不到 Applio 后端：{BACKEND}")
    if not PYTHON.is_file():
        problems.append(f"找不到 Python 虚拟环境：{PYTHON}")
    if FFMPEG is None:
        problems.append("找不到 ffmpeg.exe")
    if not (STATIC_DIR / "index.html").is_file():
        problems.append(f"找不到界面文件：{STATIC_DIR / 'index.html'}")
    if problems:
        fatal("Cover Studio 无法启动：\n  - " + "\n  - ".join(problems))
    try:
        for directory in (TAKES_DIR, SONGS_DIR, WORK_DIR, LOGS):
            directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        fatal(f"无法创建数据目录：{error}")


def _instance_port() -> int | None:
    info = _load_json(INSTANCE_FILE, None)
    if not isinstance(info, dict):
        return None
    port = info.get("port")
    if not isinstance(port, int) or port <= 0:
        return None
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/state", timeout=0.7
        ) as response:
            return port if response.status == 200 else None
    except Exception:  # noqa: BLE001 - stale or unreachable instance
        return None


def main() -> None:
    check_runtime()
    no_browser = ARGS.no_browser or bool(os.environ.get("COVER_STUDIO_NO_BROWSER"))

    existing = _instance_port()
    if existing:
        url = f"http://127.0.0.1:{existing}/"
        print(f"Applio Cover Studio 已经在运行：{url}")
        if not no_browser:
            webbrowser.open(url)
        return

    load_last_run()
    start_port = max(1, ARGS.port or 8765)
    server = None
    for port in range(start_port, start_port + 30):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            server.daemon_threads = True
            break
        except OSError:
            continue
    if server is None:
        fatal(f"找不到可用端口（{start_port}-{start_port + 29}）。")

    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    try:
        INSTANCE_FILE.write_text(
            json.dumps({"pid": os.getpid(), "port": port}),
            encoding="utf-8",
        )
    except OSError:
        pass
    print("=" * 60)
    print("  Applio Cover Studio")
    print(f"  打开：{url}")
    print(f"  Applio：{APPLIO_ROOT}")
    print(f"  模型目录：{LOGS}")
    print(f"  工作数据：{DATA_DIR}")
    print("  训练任务在后台运行；不要关闭这个窗口。")
    print("=" * 60)
    if not no_browser:
        threading.Thread(
            target=lambda: (time.sleep(0.8), webbrowser.open(url)), daemon=True
        ).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        server.server_close()
        try:
            info = _load_json(INSTANCE_FILE, {})
            if str(info.get("pid")) == str(os.getpid()):
                INSTANCE_FILE.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    main()
