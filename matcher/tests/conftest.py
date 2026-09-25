def pytest_configure(config):
    config.addinivalue_line(
        "markers", "llm: calls the local Ollama server (localhost:11434); deselect with -m 'not llm'"
    )
