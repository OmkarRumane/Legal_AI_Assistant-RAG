import logging
import sys

from loguru import logger


def setup_logging(log_level: str):
    logging.basicConfig(level=log_level)

    logger.remove()
    logger.add(
        sys.stdout,
        level=log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan> - "
        "<level>{message}</level>",
        diagnose=False,
        backtrace=False,
    )

    return logger
