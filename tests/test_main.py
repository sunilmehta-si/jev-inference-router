import os
import subprocess
import sys


def run(*args, **env):
    """The command as a user runs it. What a test sets wins over a .env file in the checkout."""
    keep = {k: os.environ[k] for k in ("PATH", "PYTHONPATH") if k in os.environ}
    return subprocess.run(
        [sys.executable, "-m", "jev_router", *args],
        env=keep | env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_check_says_whether_the_configuration_is_valid():
    good = run("check", ROUTER_MODE="demo")
    assert (good.returncode, good.stdout) == (0, "Configuration is valid, demo mode\n")


def test_a_bad_configuration_is_one_line_and_not_a_traceback():
    bad = run(ROUTER_MODE="live", ROUTER_MAX_ACTIVE="many")
    assert bad.returncode == 1 and "Traceback" not in bad.stderr
    assert bad.stderr.count("\n") == 1
    assert "ROUTER_MAX_ACTIVE must be a whole number" in bad.stderr


def test_an_unknown_command_shows_the_usage():
    assert run("chekc").returncode == 2
