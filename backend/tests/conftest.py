import os
import tempfile
from pathlib import Path

TEST_DB = Path(tempfile.gettempdir()) / "kaogong_pytest.db"
for _suffix in ("", "-wal", "-shm"):
    Path(f"{TEST_DB}{_suffix}").unlink(missing_ok=True)
os.environ["MOCK_LLM"] = "1"
os.environ["ENABLE_SCHEDULER"] = "0"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB}"
