from __future__ import annotations
import os
from pathlib import Path

PROJECT_NAME = "槽闪"
DB_PATH = Path(os.environ.get("SLOTFLASH_DB", str(Path(__file__).resolve().parents[2] / "data" / "slotflash.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
# 提交耐久性：默认 FULL（每次提交 fsync，生产语义不变）。
# 测试用临时库可经环境变量降到 NORMAL，规避 WSL2/9p 上 fsync 的高延迟。
DB_SYNCHRONOUS = os.environ.get("SLOTFLASH_SYNCHRONOUS", "FULL")
if DB_SYNCHRONOUS not in {"FULL", "NORMAL", "OFF"}:
    DB_SYNCHRONOUS = "FULL"
