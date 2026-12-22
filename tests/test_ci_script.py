"""Tests for ci/mergeguard_ci.py, the step users copy into their workflow (6d, D-019). Standard library only."""

import json

import pytest

import mergeguard_ci as ci

SHA = "c" * 40
APP = 4242


def block(**over):
    data = {"version": 1, "head_sha": SHA, "mode": "select", "files": ["tests/test_a.py"], "reason": "selected",
            "risk": None} | over
    return f"Selected:\n\n```mergeguard-json\n{json.dumps(data)}\n```\n"


def run(text=None, app_id=APP, status="completed", name="MergeGuard", rid=1):
    return {"id": rid, "name": name, "status": status, "app": {"id": app_id},
            "output": {"text": text if text is not None else block()}}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("")
    (tmp_path / "tests" / "test_b.py").write_text("")
    (tmp_path / "notes.txt").write_text("")
    return tmp_path


# --- choosing the check run -------------------------------------------------------------------------------


def test_only_a_completed_run_from_the_configured_app_counts():
    runs = [run(app_id=1, rid=9), run(status="in_progress", rid=8), run(name="Other", rid=7), run(rid=3)]
    assert ci.find_run(runs, APP)["id"] == 3
    assert ci.find_run([run(app_id=1)], APP) is None


def test_the_latest_of_several_runs_wins():
    assert ci.find_run([run(rid=3), run(rid=11), run(rid=5)], APP)["id"] == 11


# --- validating the selection ----------------------------------------------------------------------------


def test_a_valid_selection_is_used(root):
    assert ci.decide(run(), SHA, root) == (["tests/test_a.py"], "selected")


@pytest.mark.parametrize("text, reason", [
    (block(mode="full", files=[], reason="hub module changed"), "hub module changed (MergeGuard's choice)"),
    (block(head_sha="d" * 40), "the result is for another commit"),
    (block(version=2), "unknown MergeGuard result version"),
    (block(files=[]), "the selection is empty"),
    (block(files=["tests/test_zz.py"]), "a selected file is not in the checkout: tests/test_zz.py"),
    (block(files=["notes.txt"]), "a selected file is not a .py file: notes.txt"),
    (block(files=["-p evil.py"]), "a selected file looks like an option: -p evil.py"),
    (block(files=["../outside.py"]), "a selected file is outside the checkout: ../outside.py"),
    (block(files=["/etc/x.py"]), "a selected file is outside the checkout: /etc/x.py"),
    (block(files=[3]), "the selection is not a list of paths"),
    (block(files="tests/test_a.py"), "the selection is not a list of paths"),
    ("no block here", "no MergeGuard result in the check run"),
    ("```mergeguard-json\n{nope\n```", "no MergeGuard result in the check run"),
    (block(mode="maybe"), "unknown mode"),
])
def test_anything_doubtful_runs_the_full_suite(root, text, reason):
    assert ci.decide(run(text=text), SHA, root) == (None, reason)


def test_a_symlink_pointing_outside_is_refused(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "x.py"
    outside.write_text("")
    (root / "tests" / "test_link.py").symlink_to(outside)
    assert ci.decide(run(text=block(files=["tests/test_link.py"])), SHA, root)[0] is None


def test_no_run_means_full(root):
    assert ci.decide(None, SHA, root) == (None, "no MergeGuard result in time")


# --- waiting -----------------------------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_waits_for_a_completed_run_then_returns_it():
    clock = Clock()
    answers = [{"check_runs": []}, {"check_runs": [run(status="in_progress")]}, {"check_runs": [run(rid=4)]}]
    urls = []

    def fetch(url):
        urls.append(url)
        return answers.pop(0)

    got = ci.wait_for_run(fetch, "octo/demo", SHA, APP, 180, clock.sleep, clock)
    assert got["id"] == 4 and clock.t == 2 * ci.POLL
    assert urls[0] == (f"https://api.github.com/repos/octo/demo/commits/{SHA}/check-runs"
                       f"?check_name=MergeGuard&app_id={APP}&per_page=100")


def test_gives_up_after_the_wait():
    clock = Clock()
    assert ci.wait_for_run(lambda u: {"check_runs": []}, "octo/demo", SHA, APP, 30, clock.sleep, clock) is None
    assert clock.t == 30  # stops as soon as the wait is used up


# --- main ----------------------------------------------------------------------------------------------------


ENV = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "octo/demo", "MERGEGUARD_APP_ID": str(APP), "HEAD_SHA": SHA,
       "MERGEGUARD_WAIT": "30"}


def main(root, env=ENV, runs=None, argv=(), fetch=None, capsys=None):
    commands = []
    clock = Clock()
    fetch = fetch or (lambda url: {"check_runs": runs if runs is not None else [run()]})
    code = ci.main(list(argv), dict(env), fetch=fetch, run_cmd=lambda cmd: commands.append(cmd) or 0,
                   sleep=clock.sleep, clock=clock, root=root)
    return code, commands


def test_main_runs_pytest_on_the_selected_files(root, capsys):
    code, cmds = main(root, argv=["-q", "-x"])
    assert code == 0 and cmds == [[ci.sys.executable, "-m", "pytest", "-q", "-x", "tests/test_a.py"]]
    assert "running 1 selected test file" in capsys.readouterr().out


def test_main_runs_the_full_suite_and_says_why(root, capsys):
    code, cmds = main(root, runs=[run(text=block(mode="full", files=[], reason="hub module changed"))], argv=["-q"])
    assert cmds == [[ci.sys.executable, "-m", "pytest", "-q"]]
    out = capsys.readouterr().out
    assert "MergeGuard: running the full suite: hub module changed (MergeGuard's choice)\n" in out
    assert out.count("full suite") == 1


@pytest.mark.parametrize("missing", ["GITHUB_TOKEN", "GITHUB_REPOSITORY", "MERGEGUARD_APP_ID", "HEAD_SHA"])
def test_missing_settings_run_the_full_suite(root, missing, capsys):
    env = {k: v for k, v in ENV.items() if k != missing}
    _, cmds = main(root, env=env)
    assert cmds == [[ci.sys.executable, "-m", "pytest"]]
    assert missing in capsys.readouterr().out


@pytest.mark.parametrize("key, value, said", [
    ("HEAD_SHA", "nothex", "HEAD_SHA is not a commit sha"),
    ("GITHUB_REPOSITORY", "a/b/c", "GITHUB_REPOSITORY is not owner/name"),
    ("MERGEGUARD_APP_ID", "x1", "MERGEGUARD_APP_ID is not a number"),
    ("MERGEGUARD_WAIT", "-5", "MERGEGUARD_WAIT is not a number"),
    ("MERGEGUARD_WAIT", "3601", "MERGEGUARD_WAIT is not a number"),
    ("GITHUB_TOKEN", "   ", "GITHUB_TOKEN is not set"),
])
def test_bad_settings_run_the_full_suite_and_say_why(root, key, value, said, capsys):
    _, cmds = main(root, env=ENV | {key: value})
    assert cmds == [[ci.sys.executable, "-m", "pytest"]]
    assert said in capsys.readouterr().out


def test_a_network_error_runs_the_full_suite(root, capsys):
    def fetch(url):
        raise OSError("down")

    _, cmds = main(root, fetch=fetch)
    assert cmds == [[ci.sys.executable, "-m", "pytest"]]
    assert "could not read MergeGuard's result" in capsys.readouterr().out


def test_main_returns_pytests_exit_code(root):
    code = ci.main([], dict(ENV), fetch=lambda u: {"check_runs": [run()]}, run_cmd=lambda cmd: 1,
                   sleep=lambda s: None, clock=lambda: 0.0, root=root)
    assert code == 1


def test_the_token_is_sent_only_to_api_github_com():
    with pytest.raises(ValueError):
        ci.github_fetch("https://evil.example/x", "tok")
