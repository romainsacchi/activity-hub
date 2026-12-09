"""Activity Hub local web launcher."""

import os
import sys


def setup_logging():
    """Configure loguru sinks for console and file logging."""
    from loguru import logger
    import platformdirs

    for name, no, color in (
        ("SYNC", 9, "<cyan>"),
        ("SIGNAL", 19, "<yellow>"),
        ("TEST", 19, "<cyan>"),
    ):
        try:
            logger.level(name, no=no, color=color)
        except ValueError:
            # Already registered (e.g. setup_logging called more than once).
            pass

    logger.remove()
    # Windowed PyInstaller builds (console=False) set sys.stderr to None on Windows.
    if sys.stderr is not None:
        logger.add(
            sys.stderr,
            level=6,
            colorize=True,
            format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <level>{message}</level>",
        )

    log_dir = platformdirs.user_log_dir(appname="ActivityBrowser", appauthor="pylca")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "activity_browser.log")
    logger.add(log_file, level="DEBUG", rotation="5 MB", retention=5)


def run_activity_browser():
    """Start Activity Hub or dispatch a frozen background worker."""
    import multiprocessing

    multiprocessing.freeze_support()
    args = sys.argv[1:]
    if args[:1] == ["--web-worker"]:
        from .web.worker import main

        return main(*args[1:])
    if args[:1] == ["--workspace-worker"]:
        from .bwutils.workspace_engine import main

        return main(*args[1:])
    if args[:1] == ["--web"]:
        args = args[1:]

    from .web.launch import main

    return main(args)
