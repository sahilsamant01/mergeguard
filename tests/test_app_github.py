"""Tests for GitHub App login and check runs (build step 6b, decision D-019). No network."""

import json
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from mergeguard.app import github_app as ga

SHA = "a" * 40
NOW = 1_800_000_000


@pytest.fixture(scope="module")
def key():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return pem, k.public_key()


class FakeHTTP:
    """Records requests; answers from a queue of (status, body) or a default per URL suffix."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = list(answers or [])

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers),
                           "body": None if body is None else json.loads(body)})
        if self.answers:
            status, payload = self.answers.pop(0)
        elif url.endswith("/access_tokens"):
            status, payload = 201, {"token": f"ghs_tok{len(self.calls)}", "expires_at": "2027-01-15T09:00:00Z"}
        else:
            status, payload = 201, {"id": 555}
        return status, {}, json.dumps(payload).encode()


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def auth(key, http, clock=None, repo="octo/demo"):
    return ga.InstallationAuth("12345", key[0], 99, repo=repo, http=http, clock=clock or Clock())


# --- the App JWT ---------------------------------------------------------------------------------------


def test_app_jwt_is_rs256_signed_by_the_app_key_with_short_life(key):
    token = ga.app_jwt("12345", key[0], NOW)
    claims = jwt.decode(token, key[1], algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims == {"iss": "12345", "iat": NOW - 60, "exp": NOW + 540}
    assert jwt.get_unverified_header(token)["alg"] == "RS256"


@pytest.mark.parametrize("app_id", ["", "12a", "-1", " 1"])
def test_app_jwt_refuses_a_bad_app_id(key, app_id):
    with pytest.raises(ValueError, match="app id"):
        ga.app_jwt(app_id, key[0], NOW)


# --- the private key file ----------------------------------------------------------------------------


def test_a_key_file_inside_the_project_is_refused(key, tmp_path):
    project = tmp_path / "proj"
    (project / "keys").mkdir(parents=True)
    inside = project / "keys" / "app.pem"
    inside.write_bytes(key[0])
    with pytest.raises(ga.KeyRefused, match="inside the project"):
        ga.load_private_key(inside, project_root=project)


def test_a_key_file_outside_the_project_is_read(key, tmp_path):
    outside = tmp_path / "secrets" / "app.pem"
    outside.parent.mkdir()
    outside.write_bytes(key[0])
    assert ga.load_private_key(outside, project_root=tmp_path / "proj") == key[0]


def test_a_symlink_into_the_project_is_refused(key, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    real = project / "app.pem"
    real.write_bytes(key[0])
    link = tmp_path / "link.pem"
    link.symlink_to(real)
    with pytest.raises(ga.KeyRefused):
        ga.load_private_key(link, project_root=project)


def test_a_file_that_is_not_a_private_key_is_refused(tmp_path):
    f = tmp_path / "not-a-key.pem"
    f.write_text("hello")
    with pytest.raises(ga.KeyRefused, match="not a PEM private key"):
        ga.load_private_key(f, project_root=tmp_path / "proj")


# --- the installation token ----------------------------------------------------------------------------


def test_installation_token_is_requested_with_the_jwt_and_narrowed_to_one_repo(key):
    http = FakeHTTP()
    a = auth(key, http)
    assert a.token() == "ghs_tok1"
    (call,) = http.calls
    assert call["method"] == "POST"
    assert call["url"] == "https://api.github.com/app/installations/99/access_tokens"
    bearer = call["headers"]["Authorization"].removeprefix("Bearer ")
    assert jwt.decode(bearer, key[1], algorithms=["RS256"],
                      options={"verify_exp": False, "verify_iat": False})["iss"] == "12345"
    assert call["body"] == {"repositories": ["demo"],
                            "permissions": {"checks": "write", "contents": "read", "pull_requests": "read"}}


def test_the_token_is_reused_until_five_minutes_before_it_expires(key):
    http = FakeHTTP()
    clock = Clock(ga.parse_time("2027-01-15T08:00:00Z"))
    a = auth(key, http, clock)
    assert a.token() == a.token() == "ghs_tok1"
    clock.t = ga.parse_time("2027-01-15T08:54:59Z")
    assert a.token() == "ghs_tok1"
    clock.t = ga.parse_time("2027-01-15T08:55:00Z")
    assert a.token() == "ghs_tok2"
    assert len(http.calls) == 2


def test_invalidate_forces_a_new_token(key):
    http = FakeHTTP()
    a = auth(key, http, Clock(ga.parse_time("2027-01-15T08:00:00Z")))
    a.token()
    a.invalidate()
    assert a.token() == "ghs_tok2"


def test_a_refused_token_request_raises_without_leaking_secrets(key):
    http = FakeHTTP([(401, {"message": "A JSON web token could not be decoded"})])
    with pytest.raises(ga.AppAPIError) as e:
        auth(key, http).token()
    assert e.value.status == 401
    assert "Bearer" not in str(e.value) and "BEGIN" not in str(e.value)


def test_auth_repr_hides_the_key_and_token(key):
    a = auth(key, FakeHTTP())
    a.token()
    assert "ghs_" not in repr(a) and "BEGIN" not in repr(a)


# --- check runs ------------------------------------------------------------------------------------------


def client(key, http):
    return ga.AppClient(auth(key, http), http=http, sleep=lambda s: None)


def test_create_check_run_posts_to_the_repo_with_the_installation_token(key):
    http = FakeHTTP()
    c = client(key, http)
    assert c.create_check_run("octo/demo", SHA, status="in_progress") == 555
    call = http.calls[-1]
    assert call["method"] == "POST"
    assert call["url"] == "https://api.github.com/repos/octo/demo/check-runs"
    assert call["headers"]["Authorization"] == "Bearer ghs_tok1"
    assert call["headers"]["Accept"] == "application/vnd.github+json"
    assert call["body"] == {"name": "MergeGuard", "head_sha": SHA, "status": "in_progress"}


def test_update_check_run_patches_with_a_conclusion_and_output(key):
    http = FakeHTTP()
    c = client(key, http)
    out = {"title": "Run 3 of 40 test files", "summary": "s", "text": "t"}
    c.update_check_run("octo/demo", 555, status="completed", conclusion="neutral", output=out)
    call = http.calls[-1]
    assert (call["method"], call["url"]) == ("PATCH", "https://api.github.com/repos/octo/demo/check-runs/555")
    assert call["body"] == {"status": "completed", "conclusion": "neutral", "output": out}


@pytest.mark.parametrize("kwargs, match", [
    (dict(repo="octo/demo/x"), "repo"),
    (dict(repo="../demo"), "repo"),
    (dict(head_sha="A" * 40), "sha"),
    (dict(status="done"), "status"),
    (dict(status="completed"), "conclusion"),
    (dict(status="completed", conclusion="failure"), "conclusion"),
    (dict(status="in_progress", conclusion="neutral"), "conclusion"),
])
def test_bad_check_run_arguments_are_refused_before_any_request(key, kwargs, match):
    http = FakeHTTP()
    args = dict(repo="octo/demo", head_sha=SHA, status="in_progress") | kwargs
    with pytest.raises(ValueError, match=match):
        client(key, http).create_check_run(args.pop("repo"), args.pop("head_sha"), **args)
    assert http.calls == []


def test_output_longer_than_github_allows_is_refused(key):
    out = {"title": "t", "summary": "x" * (ga.MAX_OUTPUT + 1)}
    with pytest.raises(ValueError, match="65535"):
        client(key, FakeHTTP()).update_check_run("octo/demo", 1, status="completed", conclusion="neutral", output=out)


def test_a_401_refreshes_the_token_once_then_succeeds(key):
    http = FakeHTTP()
    c = client(key, http)
    c.auth.token()
    http.answers = [(401, {"message": "Bad credentials"})]  # the check-run call fails once
    assert c.create_check_run("octo/demo", SHA, status="queued") == 555
    assert [x["url"].rsplit("/", 1)[-1] for x in http.calls] == ["access_tokens", "check-runs", "access_tokens",
                                                                   "check-runs"]


def test_server_errors_are_retried_twice_then_raised(key):
    http = FakeHTTP()
    c = client(key, http)
    c.auth.token()
    http.answers = [(502, {}), (503, {}), (500, {"message": "boom"})]
    with pytest.raises(ga.AppAPIError) as e:
        c.create_check_run("octo/demo", SHA, status="queued")
    assert e.value.status == 500
    assert sum(x["url"].endswith("/check-runs") for x in http.calls) == 3


def test_a_client_error_is_not_retried(key):
    http = FakeHTTP()
    c = client(key, http)
    c.auth.token()
    http.answers = [(422, {"message": "Validation Failed"})]
    with pytest.raises(ga.AppAPIError, match="422"):
        c.create_check_run("octo/demo", SHA, status="queued")
    assert sum(x["url"].endswith("/check-runs") for x in http.calls) == 1


def test_a_check_run_for_another_repo_than_the_token_is_refused(key):
    http = FakeHTTP()
    with pytest.raises(ValueError, match="token is for octo/demo"):
        client(key, http).create_check_run("octo/other", SHA, status="queued")
    assert http.calls == []


# --- the real transport ----------------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://api.github.com/x", "https://evil.example/x", "https://api.github.com.evil/x",
                                 "https://user@api.github.com/x"])
def test_the_transport_only_talks_to_api_github_com_over_https(url):
    with pytest.raises(ValueError, match="api.github.com"):
        ga.urllib_request("GET", url, {}, None, 5)


def test_from_env_reads_ids_and_the_key_path(monkeypatch, key, tmp_path):
    keyfile = tmp_path / "outside" / "app.pem"
    keyfile.parent.mkdir()
    keyfile.write_bytes(key[0])
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", str(keyfile))
    app_id, pem = ga.credentials_from_env(project_root=tmp_path / "proj")
    assert (app_id, pem) == ("12345", key[0])


@pytest.mark.parametrize("missing", ["GITHUB_APP_ID", "GITHUB_APP_PRIVATE_KEY_PATH"])
def test_from_env_names_what_is_missing(monkeypatch, missing):
    monkeypatch.setenv("GITHUB_APP_ID", "1")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", "/nowhere.pem")
    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        ga.credentials_from_env(project_root=Path("/tmp/proj"))


def test_a_401_that_persists_raises_after_one_refresh(key):
    http = FakeHTTP()
    c = client(key, http)
    c.auth.token()
    http.answers = [(401, {}), (201, {"token": "ghs_new", "expires_at": "2099-01-01T00:00:00Z"}), (401, {})]
    with pytest.raises(ga.AppAPIError) as e:
        c.create_check_run("octo/demo", SHA, status="queued")
    assert e.value.status == 401 and len(http.calls) == 4


@pytest.mark.parametrize("bad", [0, -3, "5", True])
def test_update_refuses_a_bad_check_run_id(key, bad):
    with pytest.raises(ValueError, match="check run id"):
        client(key, FakeHTTP()).update_check_run("octo/demo", bad, status="in_progress")


def test_output_of_exactly_65535_characters_is_accepted(key):
    http = FakeHTTP()
    out = {"title": "t", "summary": "x" * ga.MAX_OUTPUT}
    client(key, http).update_check_run("octo/demo", 1, status="completed", conclusion="neutral", output=out)
    assert ga.MAX_OUTPUT == 65535 and http.calls[-1]["body"]["output"] == out


def test_get_reads_repo_paths_as_the_installation(key):
    http = FakeHTTP()
    c = client(key, http)
    http.answers = [(201, {"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z"}), (200, {"ok": 1})]
    assert c.get("/repos/octo/demo/pulls/7") == {"ok": 1}
    assert (http.calls[-1]["method"], http.calls[-1]["url"]) == ("GET", "https://api.github.com/repos/octo/demo/pulls/7")


@pytest.mark.parametrize("path", ["/app/installations", "/repos/octo/demo/../../user", "https://evil/x"])
def test_get_refuses_paths_outside_repos(key, path):
    http = FakeHTTP()
    with pytest.raises(ValueError, match="bad API path"):
        client(key, http).get(path)
    assert http.calls == []
