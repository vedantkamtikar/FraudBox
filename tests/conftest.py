import sys
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


@pytest.fixture(autouse=True)
def isolated_sqlite_env(tmp_path, monkeypatch):
    """Isolate every pytest test case onto a temporary SQLite DB and artifact directory."""
    db_file = tmp_path / "test_fraudbox.db"
    artifacts_dir = tmp_path / "artifacts"
    monkeypatch.setenv("FRAUDBOX_SQLITE_PATH", str(db_file))
    monkeypatch.setenv("FRAUDBOX_ARTIFACTS_DIR", str(artifacts_dir))
    monkeypatch.setenv("MOCK_LLM", "true")

    from src.config import settings
    monkeypatch.setattr(settings, "mock_llm", True)
    yield db_file
