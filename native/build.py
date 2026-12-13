#!/usr/bin/env python3
"""编译原生标量后端共享库到 ``native/build/``。

用法::

    python native/build.py                # 全部
    python native/build.py --only c       # 只编译 C
    python native/build.py --only rust    # 只编译 Rust
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"


def library_filename(stem: str) -> str:
    if sys.platform == "darwin":
        return f"lib{stem}.dylib"
    if sys.platform.startswith("win"):
        return f"{stem}.dll"
    return f"lib{stem}.so"


def shared_flags() -> list[str]:
    return ["-dynamiclib"] if sys.platform == "darwin" else ["-shared"]


def run(command: list) -> None:
    print("+ " + " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True)


def require(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        raise RuntimeError(f"找不到 {tool}")
    return path


def build_c() -> Path:
    out = BUILD / library_filename("md5fp_c")
    run([require("cc"), "-O3", "-fPIC", *shared_flags(), ROOT / "c" / "md5.c", "-o", out])
    return out


def build_cpp() -> Path:
    """用 C++ 编译器编译同一份 C 核心（C ABI 已用 extern "C" 固定）。"""
    out = BUILD / library_filename("md5fp_cpp")
    run(
        [
            require("c++"),
            "-O3",
            "-fPIC",
            *shared_flags(),
            "-x",
            "c++",
            ROOT / "c" / "md5.c",
            "-o",
            out,
        ]
    )
    return out


def build_rust() -> Path:
    out = BUILD / library_filename("md5fp_rust")
    run(
        [
            require("rustc"),
            "-O",
            "--edition",
            "2021",
            "--crate-type",
            "cdylib",
            ROOT / "rust" / "src" / "lib.rs",
            "-o",
            out,
        ]
    )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only",
        choices=["c", "cpp", "rust"],
        action="append",
        default=[],
        help="只编译指定目标（可重复）",
    )
    args = parser.parse_args(argv)

    BUILD.mkdir(parents=True, exist_ok=True)
    targets = args.only or ["c", "cpp", "rust"]
    built = []
    for target in targets:
        try:
            if target == "c":
                built.append(build_c())
            elif target == "cpp":
                built.append(build_cpp())
            elif target == "rust":
                built.append(build_rust())
        except Exception as exc:  # noqa: BLE001 - 编译失败时继续尝试其他目标
            print(f"[skip] {target}: {exc}", file=sys.stderr)

    for path in built:
        print(f"built {path} ({path.stat().st_size} bytes)")
    return 0 if built else 1


if __name__ == "__main__":
    raise SystemExit(main())
