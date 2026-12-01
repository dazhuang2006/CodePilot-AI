"""日志配置"""


import logging
import logging.config
from pathlib import Path

from backend.app.core.settings import get_settings

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

def configure_logging()->None:
    """配置全局日志"""
    settings = get_settings()

    config: dict = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {"format": _FORMAT, "datefmt": _DATE_FORMAT},
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "standard",
                "stream": "ext://sys.stderr",
            },
        },
        "root": {"level": "WARNING", "handlers": ["console"]},
        "loggers": {
            "backend": {
                "level": settings.log_level.upper(),
                "handlers": ["console"],
                "propagate": False,
            },
        },
    }

    if settings.log_to_file:
        log_dir = Path(settings.log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        config["handlers"]["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "formatter": "standard",
            "filename": str(log_dir / "app.log"),
            "maxBytes": 5_000_000,
            "backupCount": 3,
            "encoding": "utf-8",
        }
        config["loggers"]["backend"]["handlers"].append("file")
        config["root"]["handlers"].append("file")

    logging.config.dictConfig(config)
