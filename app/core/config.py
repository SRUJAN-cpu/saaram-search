import os

HOST = "127.0.0.1"
LIMITS = {"/find": 65536, "/inspect": 65536, "/open": 262144}
STANDARD_SECONDS = 20
LARGE_SECONDS = 60


def port(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 65535:
        raise ValueError("Invalid port")
    return number


def configured_port() -> str:
    return os.getenv("PORT", "8787")
