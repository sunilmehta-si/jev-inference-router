"""The browser code that reads the stream, run by node."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[1] / "jev_router/static/app.js").read_text()
NODE = shutil.which("node")


def test_node_is_there_in_ci():
    assert NODE or not os.getenv("CI"), "the tests below would be skipped without a word"


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_stream_is_read_whole_wherever_the_network_cuts_it():
    reader = re.search(r"async function\* jsonLines.*?\n}\n", SCRIPT, re.S)[0]
    events = [{"type": "text", "text": "naïve\n→ 日本"}, {"type": "done"}]
    program = (
        reader
        + """
const bytes = new TextEncoder().encode(process.argv[1]);
(async () => {
  for (let size = 1; size <= bytes.length; size++) {
    const body = new ReadableStream({start(c) {
      for (let i = 0; i < bytes.length; i += size) c.enqueue(bytes.slice(i, i + size));
      c.close();
    }});
    const got = [];
    for await (const event of jsonLines(body)) got.push(event);
    if (JSON.stringify(got) !== process.argv[2]) throw Error(`cut every ${size} bytes`);
  }
})();"""
    )
    lines = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
    expected = json.dumps(events, ensure_ascii=False, separators=(",", ":"))
    done = subprocess.run([NODE, "-e", program, lines, expected], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_enter_that_ends_a_composed_word_does_not_send_the_question():
    """An input method (Hindi, Japanese, Chinese) takes Enter to accept the word it offers: the
    question was sent half written."""
    handler = re.search(r'^\$\("question"\)\.addEventListener\("keydown".*$', SCRIPT, re.M)[0]
    program = (
        """
let press, sent = 0;
const element = {addEventListener: (name, run) => { press = run; }, requestSubmit: () => sent++};
const $ = () => element;
"""
        + handler
        + """
const enter = (more) => { press({key: "Enter", preventDefault() {}, ...more}); return sent; };
console.log(enter({isComposing: true}), enter({shiftKey: true}), enter({}));"""
    )
    done = subprocess.run([NODE, "-e", program], capture_output=True, text=True)
    assert done.stdout.split() == ["0", "0", "1"], done.stderr
