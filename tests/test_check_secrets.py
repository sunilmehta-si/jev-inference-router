import subprocess
import sys

import pytest

from scripts.evaluate import ROOT

KEY = "a-private-key-of-this-test-only"


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@localhost"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)

    def commit(**files):
        for name, text in files.items():
            (tmp_path / name.replace("_", ".")).write_text(text)
        git("add", "--all")
        git("commit", "--message", "change")

    git("init")
    commit(_gitignore=".env\n", app_py="print('hello')\n")
    (tmp_path / ".env").write_text(f'ROUTER_API_KEY="{KEY}"\nLLM_API_KEY=short\n')
    return tmp_path, git, commit


def check(repo):
    command = [sys.executable, ROOT / "scripts/check_secrets.py"]
    done = subprocess.run(command, cwd=repo, capture_output=True, text=True)
    assert KEY not in done.stdout + done.stderr
    return done.returncode, done.stdout + done.stderr


def test_a_clean_repository_passes(repo):
    assert check(repo[0])[0] == 0


def test_a_key_that_was_committed_and_removed_again_is_found(repo):
    path, _, commit = repo
    commit(app_py=f"key = '{KEY}'\n")
    commit(app_py="key = None\n")
    assert check(path) == (1, "FAIL: a configured secret occurs in Git content\n")


def test_a_key_that_is_only_staged_is_found(repo):
    path, git, _ = repo
    (path / "app.py").write_text(KEY)
    git("add", "app.py")
    assert check(path)[0] == 1


def test_a_credential_by_its_prefix_and_a_tracked_private_file_are_found(repo):
    path, git, commit = repo
    commit(app_py="ts_live_" + "x" * 24)
    assert "possible credential" in check(path)[1]
    git("add", "--force", ".env")
    assert "private configuration is tracked" in check(path)[1]


@pytest.mark.parametrize(
    "line",
    [
        f"ROUTER_API_KEY={KEY} # the router's own",
        f"export ROUTER_API_KEY={KEY}",
        f"ROUTER_API_KEY = '{KEY}'",
    ],
)
def test_a_key_is_read_from_env_as_the_router_reads_it(repo, line):
    """With the comment or the `export` taken for part of the key, a committed key was missed."""
    path, _, commit = repo
    (path / ".env").write_text(line + "\n")
    commit(app_py=f"key = '{KEY}'\n")
    assert check(path) == (1, "FAIL: a configured secret occurs in Git content\n")


def test_an_env_file_that_git_does_not_ignore_is_a_finding_not_a_crash(repo):
    path = repo[0]
    (path / ".gitignore").write_text("")
    assert check(path) == (1, "FAIL: .env is not ignored by Git, so it could be committed\n")


def test_the_whole_repository_is_checked_wherever_the_check_is_run(repo):
    """Run in a subdirectory it found no .env there and listed only that directory's files, so it
    passed a repository with a committed key, and one with a tracked .env."""
    path, git, commit = repo
    (path / "docs").mkdir()
    commit(app_py=f"key = '{KEY}'\n")
    assert check(path / "docs") == (1, "FAIL: a configured secret occurs in Git content\n")
    git("add", "--force", ".env")
    assert check(path / "docs") == (1, "FAIL: private configuration is tracked\n")


@pytest.mark.parametrize("where", ["commit", "tag"])
def test_a_key_in_a_commit_message_or_a_tag_is_in_the_history(repo, where):
    """Only file contents were read, so a key pasted into a message passed as absent."""
    path, git, _ = repo
    if where == "commit":
        git("commit", "--allow-empty", "--message", f"use {KEY}")
    else:
        git("tag", "--annotate", "--message", f"use {KEY}", "v1")
    assert check(path) == (1, "FAIL: a configured secret occurs in Git content\n")


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
@pytest.mark.parametrize("text", [KEY, "ts_live_" + "x" * 24])
def test_a_key_in_a_utf_16_file_is_found(repo, encoding, text):
    """PowerShell's > writes UTF-16: a zero byte beside each letter, so no key matched."""
    path, git, _ = repo
    (path / "notes.txt").write_bytes(f"key = {text}\n".encode(encoding))
    git("add", "notes.txt")
    assert check(path)[0] == 1


@pytest.mark.parametrize("line", [f'ROUTER_API_KEY=" {KEY} "', f'ROUTER_API_KEY="{KEY}\\n"'])
def test_the_space_that_the_router_drops_from_a_key_is_not_part_of_it_here(repo, line):
    path, _, commit = repo
    (path / ".env").write_text(line + "\n")
    commit(app_py=f"key = '{KEY}'\n")
    assert check(path) == (1, "FAIL: a configured secret occurs in Git content\n")


def test_a_key_too_short_to_look_for_is_named_and_not_called_absent(repo):
    """The fixture's LLM_API_KEY is in the history here, and the check said that the configured keys
    are absent from it."""
    path, _, commit = repo
    commit(app_py="key = 'short'\n")
    status, said = check(path)
    assert status == 0 and "Not checked: LLM_API_KEY (shorter than 16 characters" in said
    assert "short'" not in said and "ROUTER_API_KEY" not in said
    (path / ".env").write_text(f"ROUTER_API_KEY={KEY}\nLLM_API_KEY=\n")
    assert "Not checked" not in check(path)[1], "a key that is not set is not missed"


def test_an_env_file_whose_keys_cannot_be_read_is_a_finding_not_a_crash(repo):
    path = repo[0]
    (path / ".env").write_bytes(f"ROUTER_API_KEY={KEY}\n".encode("utf-16"))
    assert check(path) == (1, "FAIL: .env is not UTF-8 text, so its keys cannot be looked for\n")
