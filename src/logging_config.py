"""
WHIMSICAL FOREST - Logging Configuration

Central, idempotent logging setup shared by every subsystem. Rotating file
handler inside ``logs/`` plus a console stream handler, so that predictable
error handling described in the design document has somewhere to be recorded
without spamming the terminal with duplicate records.

Public helpers:
    - :func:`configure_logging` : install handlers exactly once.
    - :func:`get_logger`        : fetch a project-namespaced logger.
    - :func:`log_exception`     : log the active exception with context.
"""
import logging
import logging.handlers
import os
import sys

import config

#: Root name every project logger hangs off, keeping third party noise out.
LOGGER_ROOT = "whimsical"

#: Set when handlers were installed to keep :func:`configure_logging` cheap.
_configured = False


def _resolve_level(level) -> int:
    """
    Translate a level given as ``int`` or name into a logging level number.

    @param level: ``logging`` level int ("INFO", "DEBUG", ...) or None
    @returns Level number usable by the logging module
    """
    if isinstance(level, int):
        return level
    candidate = str(level or config.LOG_LEVEL).strip().upper()
    return getattr(logging, candidate, logging.INFO) if hasattr(
        logging, candidate) else logging.INFO


def configure_logging(level=None, log_file: str = None,
                      console: bool = True) -> logging.Logger:
    """
    Configure the project logging tree. Safe to call more than once.

    @param level: Desired level (name or number); defaults to ``config.LOG_LEVEL``
    @param log_file: Optional override of ``config.LOG_FILE`` (mostly for tests)
    @param console: When False, only the rotating file handler is attached
    @returns The configured project root logger
    """
    global _configured
    project_logger = logging.getLogger(LOGGER_ROOT)
    resolved_level = _resolve_level(level)
    project_logger.setLevel(resolved_level)

    if not _configured:
        formatter = logging.Formatter(config.LOG_FORMAT, datefmt=config.LOG_DATE_FORMAT)

        log_path = config.asset_path(log_file or config.LOG_FILE)
        config.ensure_directory(os.path.dirname(log_path))
        try:
            file_handler = logging.handlers.RotatingFileHandler(
                log_path,
                maxBytes=config.LOG_MAX_BYTES,
                backupCount=config.LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.setLevel(resolved_level)
            project_logger.addHandler(file_handler)
        except OSError as exc:  # pragma: no cover - depends on filesystem rights
            if console:
                sys.stderr.write("Logging to file unavailable (%s): %s\n"
                                 % (log_path, exc))

        if console:
            stream_handler = logging.StreamHandler(stream=sys.stderr)
            stream_handler.setFormatter(formatter)
            # Keep the terminal readable: warnings and above only.
            stream_handler.setLevel(max(resolved_level, logging.WARNING))
            project_logger.addHandler(stream_handler)

        # Never propagate into the pygame/stdlib root logger handlers.
        project_logger.propagate = False
        _configured = True
    else:
        for handler in project_logger.handlers:
            handler.setLevel(resolved_level)
            if isinstance(handler, logging.StreamHandler) and not isinstance(
                    handler, logging.handlers.RotatingFileHandler):
                handler.setLevel(max(resolved_level, logging.WARNING))

    return project_logger


def get_logger(name: str = None) -> logging.Logger:
    """
    Return a project-namespaced logger, configuring logging on first use.

    @param name: Subsystem name, e.g. ``"audio"`` -> logger ``whimsical.audio``
    @returns Configured :class:`logging.Logger`
    """
    if not _configured:
        configure_logging()
    if not name:
        return logging.getLogger(LOGGER_ROOT)
    return logging.getLogger("%s.%s" % (LOGGER_ROOT, name))


def log_exception(logger: logging.Logger, message: str, *args) -> None:
    """
    Log *message* plus traceback of the currently handled exception.

    @param logger: Target logger
    @param message: Human readable context, formatted with ``*args``
    @param args: Extra values interpolated into *message*
    """
    logger.exception(message, *args) if args else logger.exception(message)
