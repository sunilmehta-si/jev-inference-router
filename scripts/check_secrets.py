"""Check Git's index and history without displaying secret bytes."""

import os
import re
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

CREDENTIAL = re.compile(rb"(?:sk-ollm-|ts_live_)[A-Za-z0-9_-]{24,}")
KEY_FILE = "typesafe.txt"
# A shorter key, such as `dev`, occurs in ordinary text, and would be found in every repository.
SHORTEST = 16


def git(*args, **options):
    return subprocess.run(["git", *args], check=True, capture_output=True, **options).stdout


def private_files():
    names = (Path(p).name for p in git("ls-files", "-z").decode().split("\0"))
    return [n for n in names if (n.startswith(".env") and n != ".env.example") or n == KEY_FILE]


def ignored(path):
    return subprocess.run(["git", "check-ignore", "-q", path], capture_output=True).returncode == 0


def configured_keys():
    """The keys in the local .env, by name; one that is blank is not configured."""
    env = Path(".env")
    if not env.exists():
        return {}
    # Read as the router reads it, so `export`, quotes, a comment after the value and the space
    # around it are no part of the key.
    values = {name: (value or "").strip() for name, value in dotenv_values(env).items()}
    return {name: value for name, value in values.items() if name.endswith("KEY") and value}


def contents():
    """Every file version in the history and the index, and every commit and tag with its message,
    from one Git process."""
    ids = {line.split()[0] for line in git("rev-list", "--objects", "--all").splitlines()}
    ids |= {line.split()[1] for line in git("ls-files", "--stage").splitlines()}
    out = git("cat-file", "--batch", input=b"\n".join(sorted(ids)) + b"\n")
    at = 0
    while at < len(out):
        end = out.index(b"\n", at)
        _, kind, size = out[at:end].split()
        at = end + 1 + int(size) + 1
        if kind != b"tree":
            yield out[end + 1 : at - 1]


def problem():
    if private_files():
        return "private configuration is tracked"
    if Path(".env").exists() and not ignored(".env"):
        return ".env is not ignored by Git, so it could be committed"
    try:
        keys = [key.encode() for key in configured_keys().values() if len(key) >= SHORTEST]
    except UnicodeDecodeError:
        return ".env is not UTF-8 text, so its keys cannot be looked for"
    for data in contents():
        # UTF-16, which PowerShell's > writes, has a zero byte beside each letter.
        data += data.replace(b"\0", b"") if b"\0" in data else b""
        if any(key in data for key in keys):
            return "a configured secret occurs in Git content"
        if CREDENTIAL.search(data):
            return "possible credential in Git content"
    return None


def main():
    # Git lists only the files below the directory it is run in, and .env is at the top.
    os.chdir(os.fsdecode(git("rev-parse", "--show-toplevel")).rstrip("\n"))
    if found := problem():
        sys.exit(f"FAIL: {found}")
    print("PASS: private files untracked; configured keys absent from index and history")
    if short := [name for name, key in configured_keys().items() if len(key) < SHORTEST]:
        print(f"Not checked: {', '.join(short)} (shorter than {SHORTEST} characters)")


if __name__ == "__main__":
    main()
