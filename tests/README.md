# Activity Hub tests

Install the package and test dependencies, then run the local suite.

```bash
python -m pip install -e '.[testing]'
pytest
```

Use `@bw2test` for isolated Brightway fixtures. The tests in `test_web_preview.py` start the regular service against disposable Projects and restrict requests to loopback. Run those tests alone with `pytest tests/test_web_preview.py`.

Set `AB_TEST_TRAILS_PACKAGE` and `AB_TEST_PATHWAYS_PACKAGE` to local scenario ZIP fixtures for the real assessment and Premise handoff tests. Set `AB_TEST_REAL_SHRECC=1` in an environment with SHRECC and its native solver for the historical and prospective electricity tests.

Set `AB_TEST_PATHWAYS_BROWSER` to `chromium`, `firefox`, or `webkit` and run `pytest tests/test_web_preview.py -k pathways_browser` to exercise the Pathways comparison. The check generates a small scenario package, runs the Pathways engine, and reopens saved charts after restarting the test service.

Use [Chromium smoke](../packaging/smoke-web.py) against an installed launcher to verify browser navigation, keyboard editing, clipboard and file exports, and service shutdown. See the [packaging notes](../packaging/README.md#smoke-launch-ci) for the standalone workflow.

To run the CLIC catalogue browser fixture, install Playwright and the browser engine, then run `AB_TEST_CLIC_BROWSER=chromium pytest tests/test_web_preview.py -k clic_catalogue_browser`. The test uses two disposable Projects, simulated CLIC metadata and export responses, and a local service restart. The same check accepts `firefox` or `webkit`.
