"""Entry point for the standalone Activity Hub executable."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    from activity_browser import run_activity_browser

    raise SystemExit(run_activity_browser())
