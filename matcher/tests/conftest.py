import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "llm: calls the local Ollama server (localhost:11434); deselect with -m 'not llm'"
    )


@pytest.fixture(autouse=True)
def isolated_globals(monkeypatch):
    """No real sleeping between retries, the shared verdict cache off, log level restored."""
    import util.log as log_module
    import util.match_markets as match_markets
    import util.verdict_cache as verdict_cache

    monkeypatch.setattr(match_markets, "_sleep", lambda seconds: None)
    monkeypatch.setattr(verdict_cache, "ACTIVE", None)
    level = log_module.LOG_LEVEL
    yield
    log_module.set_level(level)
