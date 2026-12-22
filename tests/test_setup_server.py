"""The install script, run for real with pretend docker, curl and unzip commands."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/setup_server.sh"
# Writes down its own name and arguments. unzip also leaves a claims pack behind.
PRETEND = """#!/bin/bash
echo "$(basename "$0") $*" >> "$CALLS"
case "$(basename "$0") $*" in
  unzip*) mkdir -p private/unpacked/data && touch private/unpacked/data/claims_index.json ;;
  *check_reader*) exit "$MODEL_FAILS" ;;
  *LOGIN-CHECK*) exit "$LOGIN_FAILS" ;;
esac
"""
START = ["https://example.org/pack.zip", "soap", "pa$$word", "officer"]
HOSTED = ["https://model.example", "vision-model", "arn:aws:iam::1:role/reader", "55 277"]


def install(folder, answers, model_fails=0, login_fails=0):
    (folder / "scripts").mkdir(exist_ok=True)
    text = SCRIPT.read_text(encoding="utf8")
    (folder / "scripts/setup_server.sh").write_text(text, encoding="utf8", newline="\n")
    commands = folder / "commands"
    commands.mkdir(exist_ok=True)
    for name in ("docker", "curl", "unzip", "sha256sum"):
        (commands / name).write_text(PRETEND, encoding="utf8", newline="\n")
        (commands / name).chmod(0o755)
    calls = folder / "calls"
    calls.write_text("")
    path = str(commands) + os.pathsep + os.environ["PATH"]
    fails = dict(MODEL_FAILS=str(model_fails), LOGIN_FAILS=str(login_fails))
    done = subprocess.run(
        [shutil.which("bash"), "scripts/setup_server.sh", "desk.example.in"],
        input="".join(line + "\n" for line in answers).encode(),
        env=os.environ | dict(PATH=path, CALLS="calls") | fails,
        cwd=folder,
        capture_output=True,
    )
    return done, calls.read_text()


@pytest.mark.skipif(os.name == "nt", reason="The server runs Linux")
def test_a_hosted_model_needs_nothing_local(tmp_path):
    done, calls = install(tmp_path, START + HOSTED)
    assert done.returncode == 0, done.stderr
    assert "huggingface" not in calls and "--profile reader" not in calls
    settings = (tmp_path / ".env").read_text()
    assert "READER_ROLE='arn:aws:iam::1:role/reader'" in settings
    assert "READER_INPUT_INR='55'\nREADER_OUTPUT_INR='277'" in settings
    assert "SOAP_PASSWORD='pa$$word'" in settings and "VISION_ENABLED=true" in settings
    # An update asks nothing, loads no history twice and still needs nothing local. A model
    # that does not answer is reported only after the desk is up.
    done, calls = install(tmp_path, [], model_fails=1)
    assert done.returncode == 1 and b"The desk is live" in done.stdout
    assert "huggingface" not in calls and "--profile reader" not in calls
    assert "history" not in calls and "up --build" in calls


@pytest.mark.skipif(os.name == "nt", reason="The server runs Linux")
def test_the_local_model_is_still_an_option(tmp_path):
    done, calls = install(tmp_path, START + [""])
    assert done.returncode == 0, done.stderr
    assert "huggingface" in calls and "--profile reader up" in calls
    assert "VISION_ENABLED=false" in (tmp_path / ".env").read_text()


@pytest.mark.skipif(os.name == "nt", reason="The server runs Linux")
def test_a_refused_sandbox_login_stops_before_any_claim_runs(tmp_path):
    done, calls = install(tmp_path, START + HOSTED, login_fails=1)
    assert done.returncode == 1 and b"sandbox login failed" in done.stdout
    assert "history" not in calls
