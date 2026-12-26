import logging

logger = logging.getLogger("saaram")


def configure() -> None:
    for name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


def failure(*, timed_out: bool) -> None:
    # Never interpolate exceptions or request data.
    logger.warning("Deadline exceeded" if timed_out else "Engine failure")
