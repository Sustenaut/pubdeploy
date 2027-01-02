"""Steps for `pubdeploy patch deploy`: a GitHub that holds deploy records and runs deploy.yml."""

from __future__ import annotations

import datetime as dt
import json
import re

import pytest
from integrations.calls import Refused
from pytest_bdd import given, parsers, scenarios, then, when

from pubdeploy import github as calls
from pubdeploy import patch, patched

scenarios("patched.feature")

NOW = dt.datetime(2027, 1, 10, 2, 0, tzinfo=dt.timezone.utc)
VERSION = {"a": "a" * 40, "b": "b" * 40, "later": "c" * 40}
IMAGE = {"old": "sha256:" + "1" * 64, "new": "sha256:" + "2" * 64}


class GitHub:
    """What a run of deploy.yml leaves behind is `ends`, in the scenario's words."""

    def __init__(self):
        self.records, self.started, self.ends, self.runs_in, self.looks = {}, [], "goes well", {}, 0
        self.apart, self.kept = set(), []

    def deploy(self, unit, commit, digest, day, state="success", **more):
        n = 1 + sum(map(len, self.records.values()))
        self.records.setdefault(unit, []).append(({"id": n, "created_at": f"{day}T02:00:00Z", "payload": {
            "unit": unit, "commit": VERSION[commit], "digest": IMAGE.get(digest, ""), **more}}, state))
        return n

    def __call__(self, method, path, body):
        if method == "POST":
            assert path == "repos/o/r/actions/workflows/deploy.yml/dispatches"
            return self.start(body)
        if m := re.fullmatch(r"repos/o/r/deployments\?environment=main&task=deploy:(\w+)&per_page=100", path):
            return [record for record, _ in self.records.get(m[1], [])]
        if m := re.fullmatch(r"repos/o/r/deployments/(\d+)/statuses\?per_page=100", path):
            [state] = [state for some in self.records.values() for record, state in some if record["id"] == int(m[1])]
            return [{"id": 1, "state": "in_progress"}, {"id": 2, "state": state}]
        if m := re.fullmatch(r"repos/o/r/compare/(\w+)\.\.\.(\w+)\?per_page=1", path):
            return {"status": "diverged" if m.groups() in self.apart else "ahead"}
        assert path == "repos/o/r/actions/runs/7"
        self.looks += 1
        if self.ends == "can't be read at first" and self.looks == 1:
            raise Refused("github.repo-ops", "x", "HTTP 502")
        if self.ends == "never ends":
            return {"status": "in_progress", "conclusion": None}
        return {"status": "completed", "conclusion": "failure" if self.ends.startswith("fails") else "success"}

    def start(self, body):
        given_ = body["inputs"]
        assert body["ref"] == "main" and body["return_run_details"] is True and given_["patch"] == "true"
        self.started.append((given_["commit"], given_["digest"]))
        if self.ends == "can't be started":
            raise Refused("github.repo-ops", "x", "HTTP 403")
        for unit in [u for u, v in self.runs_in.items() if VERSION[v] == given_["commit"]]:
            if self.ends == "comes after a merge's":
                self.deploy(unit, "later", "new", "2027-01-10")
            elif self.ends.startswith("fails"):
                n = self.deploy(unit, "a", "new", "2027-01-10", "failure")
                if self.ends.endswith("put back") and "nothing" not in self.ends:
                    self.deploy(unit, "a", "old", "2027-01-10", undoes=n)
            elif self.ends in ("goes well", "can't be read at first"):
                self.deploy(unit, "a", "new", "2027-01-10")
        return {"workflow_run_id": 7, "html_url": "https://github.com/o/r/actions/runs/7"}


@pytest.fixture
def github():
    return GitHub()


@pytest.fixture
def found():
    return {}


@given(parsers.parse('"{unit}" runs version "{commit}" by its image "{digest}", deployed on "{day}"'))
def runs(github, unit, commit, digest, day):
    github.runs_in[unit] = commit
    github.deploy(unit, commit, digest, day)


@given(parsers.re(r'the image "(?P<digest>\w+)" is what the night has for version "(?P<commit>\w+)"'
                  r'(?:, with a fix for "(?P<name>\w+)" left since "(?P<day>[^"]+)")?$'))
def has(found, digest, commit, name, day):
    found[VERSION[commit]] = {"commit": VERSION[commit], "digest": IMAGE[digest], "left": {name: day} if name else {}}


@given(parsers.re(r"the deploy (?P<what>fails.+|changes nothing|never ends|can't be started|can't be read at first|comes after a merge's)$"))
def ends(github, what):
    github.ends = what


@given(parsers.parse('a patched image of it failed on "{day}", and the earlier one was put back'))
def failed_before(github, day):
    github.deploy("app", "a", "old", day, undoes=github.deploy("app", "a", "new", day, "failure"))


@given(parsers.parse('"{unit}" is held at version "{commit}" by its image "{digest}", which a person chose'))
def held(github, unit, commit, digest):
    github.deploy(unit, commit, digest, "2027-01-06", hold=True, chosen=True)


@given(parsers.re(r'the last deploy of "(?P<unit>\w+)" (?P<what>.+)$'))
def odd(github, unit, what):
    state = {"failed": "failure", "goes on": "in_progress", "never reached the server": "inactive"}.get(what, "success")
    github.deploy(unit, "b", "" if what == "has no image on record" else "old", "2027-01-05", state)
    github.apart |= {"is of another branch's commit": {(VERSION["b"], "main")},
                     "is from before go_back": {(VERSION["a"], VERSION["b"])}}.get(what, set())


def versions(github):
    by = {}
    for unit, commit in github.runs_in.items():
        by.setdefault(VERSION[commit], []).append(unit)
    return [{"commit": commit, "units": " ".join(some), "running": True} for commit, some in by.items()]


@when(parsers.parse('the night deploys for "{units}"'), target_fixture="lines")
def deploys(github, found, units):
    waited = []
    night = patched.Night(github, "o/r", "main", "main", "deploy.yml", VERSION["a"], NOW, waited.append, print)
    lines = patched.units(night, units.split(", "), versions(github), found, lambda lines: github.kept.append(len(lines)))
    assert sum(waited) <= 90 * 60
    return lines


@then("the report was kept with 0, 1 and 2 lines")
def kept_each(github):
    assert github.kept == [0, 1, 2]


@then(parsers.parse('deploy.yml was started once, for version "{commit}" and its image "{digest}"'))
def started(github, commit, digest):
    assert github.started == [(VERSION[commit], IMAGE[digest])]


@then("deploy.yml was not started")
def not_started(github):
    assert github.started == []


@then("nothing is reported")
def nothing(lines):
    assert lines == []


@then(parsers.re(r'it is reported as "(?P<state>\w+)": "(?P<text>.+)"$'))
def reported(lines, state, text):
    [line] = lines
    assert line["state"] == state and line["text"].startswith(text)


@when(parsers.parse('I ask which units of "{lines}" are on, with "{name}" on'), target_fixture="units_on")
def which_on(lines, name):
    return patched.on(lines.replace("; ", "\n"), {name: "on"})


@then(parsers.parse('the units are "{units}"'))
def units_are(units_on, units):
    assert units_on == units.split(", ")


@when(parsers.re(r'I run the command for "(?P<unit>\w+)", with (?P<what>what the night found|nothing found)$'), target_fixture="ran")
def command(monkeypatch, tmp_path, capsys, github, found, unit, what):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(calls, "github_caller", lambda: None)
    monkeypatch.setattr(calls, "api", lambda caller: github)
    monkeypatch.setattr(patch.time, "sleep", lambda seconds: None)
    (tmp_path / "pubrules.json").write_text("{}")
    monkeypatch.delenv("VARS", raising=False)
    looked = tmp_path / what.split()[0]
    looked.mkdir()
    if what != "nothing found":
        (looked / "one.json").write_text(json.dumps(found[VERSION["a"]]))
    code = patch.main(["deploy", "--repo", "o/r", "--deploys", f"k8s {unit}", "--workflow", "deploy.yml",
                       "--versions", json.dumps(versions(github)), "--looked", looked.name, "--report", "report.json"])
    return code, json.loads((tmp_path / "report.json").read_text()), capsys.readouterr().out


@then(parsers.parse("the exit code is {code:d}"))
def exit_code(ran, code):
    assert ran[0] == code


@then("the report says nothing")
def says_nothing(ran):
    assert ran[1] == {"format": "patch-report/1", "lines": []}


@then(parsers.parse('the report says "{state}" of "{unit}", and so does the log'))
def says_of(ran, state, unit):
    [line] = ran[1]["lines"]
    assert (line["state"], line["unit"]) == (state, unit)
    assert f"::error::{unit}: {line['text']}" in ran[2]


@given(parsers.parse('a scan where openssl has a fix since "{day}"'), target_fixture="scan")
def scan(tmp_path, day):
    hole = {"id": "CVE-1", "published": f"{day}T00:00:00Z", "affected": [
        {"package": {"name": "openssl", "ecosystem": "Debian:13"}, "ranges": [{"events": [{"fixed": "9"}]}]}]}
    package = {"package": {"name": "openssl", "version": "3.5", "ecosystem": "Debian:13"}, "vulnerabilities": [hole]}
    (tmp_path / "scan.json").write_text(json.dumps({"results": [{"source": {"path": "/status", "type": "os"}, "packages": [package]}]}))
    return tmp_path / "scan.json"


@when("I ask what is left", target_fixture="left")
def left(monkeypatch, capsys, scan):
    monkeypatch.chdir(scan.parent)
    assert patch.main(["left", scan.name]) == 0
    return json.loads(capsys.readouterr().out)


@then(parsers.parse('it is "{name}" since "{day}"'))
def is_since(left, name, day):
    assert left == {name: day}
