from enum import IntEnum


class LogLevel(IntEnum):
    OFF = 0
    LOW = 1
    HIGH = 2


# Single global switch. LOW prints milestones, summaries and warnings;
# HIGH adds per-pair / per-market detail; OFF is silent.
LOG_LEVEL = LogLevel.LOW


def set_level(level: LogLevel) -> None:
    global LOG_LEVEL
    LOG_LEVEL = level


def log(level: LogLevel, message: str = "") -> None:
    """Print `message` if the global level is at least `level`."""
    if level is LogLevel.OFF:
        return
    if LOG_LEVEL >= level:
        print(message)
