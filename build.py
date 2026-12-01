#!/usr/bin/env python3
"""Build the Applio Cover Studio Windows one-file executable."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Applio Cover Studio")
    parser.add_argument("--version", default="dev", help="Version label for logging")
    args = parser.parse_args()

    server = ROOT / "server.py"
    static = ROOT / "static"
    if not server.is_file() or not static.is_dir():
        raise SystemExit("server.py or static/ is missing; run this from the repo root.")

    separator = os.pathsep
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        "ApplioCoverStudio",
        "--add-data",
        f"{static}{separator}static",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
        str(server),
    ]
    print(f"Building Applio Cover Studio {args.version}...", flush=True)
    subprocess.run(command, check=True, cwd=ROOT)
    output = ROOT / "dist" / ("ApplioCoverStudio.exe" if os.name == "nt" else "ApplioCoverStudio")
    if not output.is_file():
        raise SystemExit(f"Build finished but {output} was not created.")
    print(f"Built: {output}", flush=True)


if __name__ == "__main__":
    main()
