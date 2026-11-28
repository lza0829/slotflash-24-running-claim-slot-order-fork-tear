import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 保证 `import app...` 可用（从仓库任意目录执行 pytest）
BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app import config  # noqa: E402
from app.db import connect, init_schema  # noqa: E402
from app.main import app  # noqa: E402  导入即对默认库执行一次种子（生产行为不变）
from app.seed import seed_if_empty  # noqa: E402
from app.services.faults import ARM_A_FAULT  # noqa: E402


@pytest.fixture
def ctx():
    """每用例一个 tmpfs（/dev/shm）隔离库；只切 config.DB_PATH，不重导入模块。

    用 tmpfs 而非 pytest 的 tmp_path：本机 /tmp 是 overlay，SQLite 单次提交约
    110ms；tmpfs 上为微秒级。生产库路径与同步档均不受影响。
    """
    d = Path(tempfile.mkdtemp(prefix="arm_a_", dir="/dev/shm"))
    db_path = d / "arm_a_test.db"
    config.DB_PATH = db_path
    # 仅测试临时库降低 fsync 开销；生产默认 FULL 不变
    config.DB_SYNCHRONOUS = "NORMAL"
    conn = connect()
    init_schema(conn)
    conn.close()
    seed_if_empty()
    ARM_A_FAULT.before_close_commit = False
    ARM_A_FAULT.before_create_commit = False
    # lifespan 只起一次；非 HTTP 异常转 500，便于断言故障注入后的回滚
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, ARM_A_FAULT, db_path
    finally:
        config.DB_SYNCHRONOUS = "FULL"
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def client(ctx):
    return ctx[0]
