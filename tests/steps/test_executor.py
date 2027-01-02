"""Steps for pubdeploy's executor: a live run walked against a stand-in engine, which keeps
each event as the convergence engine does (its seq the need's next, its from the need's
state), with stand-in walks, whose journals the scenario gives. The HTTP scenarios give
HttpEngine a stand-in opener; the CLI's is pubtest's."""

from __future__ import annotations

import io
import json
import threading
import time
import urllib.error

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from pubdeploy import executor

scenarios("executor.feature")

SCHEMA = "deploy-journal/2"


def journal(name: str, state: str, summary: str = "") -> str:
    return json.dumps({"schema": SCHEMA, "needs": [{"id": name, "state": state, "summary": summary or state}]})


class Engine:
    """A run, and the events it keeps: the convergence engine's rules for an executor's event."""

    def __init__(self, world):
        self.world, self.lock = world, threading.Lock()
        self.events: list[dict] = []
        self.exits: list[int] = []
        self.refuse: tuple[str, str] | None = None

    def run(self) -> dict:
        w = self.world
        with self.lock:
            needs = {n: {**spec, "state": w.states[n]} for n, spec in w.needs.items()}
            return {"id": "r1", "unit": "app", "state": w.state, "parallel": w.parallel, "needs": needs,
                    "machine": {"states": {"running": {"states": {
                        n.replace(":", "_"): {"meta": {"need": n, "seconds": w.seconds.get(n, 60)}}
                        for n in w.needs}}}},
                    "journal": [], "stopping": w.stopping, "cancelled": sorted(w.cancelled),
                    **({"operation": w.operation} if w.operation else {})}

    def post(self, event: dict) -> dict:
        w = self.world
        with self.lock:
            if "executor_exit" in event:
                self.exits.append(event["executor_exit"])
                w.said_exit.append(event.get("result", ""))
                return {}
            name = event["need"]
            if self.refuse == (name, event["to"]):
                raise executor.Refused(f"409 {name} does not move to {event['to']}")
            assert event["seq"] == w.seqs[name] + 1, event
            assert event["from"] == w.states[name], event
            w.seqs[name], w.states[name] = event["seq"], event["to"]
            self.events.append({**event, "at": time.monotonic()})
            return event


class Proc:
    """A stand-in walk: what it prints, when it ends."""

    def __init__(self, world, name: str, fulfil: bool, argv, env):
        self.world, self.name, self.fulfil = world, name, fulfil
        self.record = {"name": name, "fulfil": fulfil, "argv": argv, "env": env, "start": time.monotonic(),
                       "end": None, "budget": False}
        self.outcome = world.outcome(name, fulfil)
        self.ended: tuple[int, str, str] | None = None
        self.cleaned_at: float | None = None
        world.walks.append(self.record)

    def poll(self, timeout: float):
        time.sleep(min(timeout, 0.01))
        if self.cleaned_at is not None and time.monotonic() >= self.cleaned_at:
            self.record["cleaned"] = True
            self.ended = (-15, "", "")
        if self.ended is None:
            if self.outcome in ("ready", "missing", "unknown"):
                if time.monotonic() - self.record["start"] >= 0.05:
                    self.ended = (0, journal(self.name, self.outcome), "")
            elif self.outcome == "nojournal":
                self.ended = (1, "", "Traceback\nboom")
            elif self.outcome == "wait" and self.world.release.is_set():
                self.ended = (0, journal(self.name, "ready"), "")
            elif self.outcome == "missing-as-stopped":  # the Stop lands between the check and its fulfil
                self.world.ex.stopping = True
                self.ended = (0, journal(self.name, "missing"), "")
            elif self.outcome == "missing-after-stop" and self.world.ex.stopping:
                self.ended = (0, journal(self.name, "missing"), "")
        if self.ended is not None and self.record["end"] is None:
            self.record["end"] = time.monotonic()
        return self.ended

    def terminate(self):
        takes = self.world.cleaning.get(self.name)
        if takes is None:
            self.ended = self.ended or (-15, "", "")
        else:
            self.cleaned_at = time.monotonic() + takes

    def kill(self):
        self.record["killed"] = True

    def budget(self):
        self.record["budget"] = True
        self.ended = self.ended or (0, journal(self.name, "unknown", "its budget ended"), "")


class Operated(Proc):
    """A stand-in operation's command: it ends at once with what the world says."""

    def __init__(self, world, name, argv, env):
        super().__init__(world, name, False, argv, env)
        self.record["operation"] = True
        self.ended = world.operated
        self.takes = world.operation_takes

    def poll(self, timeout: float):
        if self.takes and time.monotonic() - self.record["start"] < self.takes:
            time.sleep(min(timeout, 0.01))
            return None if self.ended[0] != -15 else self.ended
        self.record["end"] = self.record["end"] or time.monotonic()
        return self.ended

    def terminate(self):
        self.ended = (-15, "", "")
        self.takes = 0


class World:
    def __init__(self):
        self.needs: dict[str, dict] = {}
        self.states: dict[str, str] = {}
        self.seqs: dict[str, int] = {}
        self.seconds: dict[str, float] = {}
        self.cleaning: dict[str, float] = {}  # how long a need's walk takes to end when told to
        self.state, self.parallel, self.stopping = "running", 4, False
        self.cancelled: set[str] = set()
        self.outcomes: dict[tuple[str, bool | None], str] = {}
        self.default = "ready"
        self.walks: list[dict] = []
        self.release = threading.Event()
        self.engine = Engine(self)
        self.code: int | None = None
        self.said: list[str] = []
        self.env: dict[str, str] = {}
        self.operation: dict = {}
        self.said_exit: list[str] = []
        self.operated: tuple[int, str, str] = (0, "", "")
        self.operation_takes = 0.0

    def add(self, name: str, after=(), mode="fulfil", stop="signal"):
        self.needs[name] = {"mode": mode, "grade": "auto", "stop": stop, "after": list(after)}
        self.states[name], self.seqs[name] = "waiting", 0

    def outcome(self, name: str, fulfil: bool) -> str:
        return self.outcomes.get((name, fulfil), self.outcomes.get((name, None), self.default))

    def walking(self) -> int:
        return sum(1 for w in self.walks if w["end"] is None)

    def spawn(self, argv, cwd, env):
        name = argv[argv.index("--need") + 1]
        if any(a.startswith("access-") or a == "operate" for a in argv):
            return Operated(self, name, argv, env)
        return Proc(self, name, "--fulfil" in argv, argv, env)

    def moves(self, name: str) -> list[str]:
        return ["waiting", *[e["to"] for e in self.engine.events if e["need"] == name]]

    def last(self, name: str) -> dict:
        return [e for e in self.engine.events if e["need"] == name][-1]


@pytest.fixture
def world():
    return World()


# --- Given


@given(parsers.parse('a running run with the needs "{a}", "{b}" and "{c}" after "{d}"'))
def three_after(world, a, b, c, d):
    world.add(a), world.add(b), world.add(c, after=[d])


@given(parsers.parse('a running run with the needs "{a}", "{b}" and "{c}", {n:d} at a time'))
def three_capped(world, a, b, c, n):
    world.add(a), world.add(b), world.add(c)
    world.parallel = n


@given(parsers.parse('a running run with the need "{a}" in mode check'))
def one_check(world, a):
    world.add(a, mode="check")


@given(parsers.parse('a running run with the need "{a}" of a {s:g} s budget'))
def one_budget(world, a, s):
    world.add(a)
    world.seconds[a] = s


@given(parsers.parse('a running run with the need "{a}"'))
def one(world, a):
    world.add(a)


@given(parsers.parse('an awaiting run with the need "{a}"'))
def awaiting(world, a):
    world.add(a)
    world.state = "awaiting"


@given(parsers.parse('a running run with the needs "{s}" stopping by signal, "{h}" that shortens, '
                     '"{c}" that continues, and "{later}" after "{d}"'))
def stop_classes(world, s, h, c, later, d):
    world.add(s, stop="signal"), world.add(h, stop="shorten"), world.add(c, stop="continue")
    world.add(later, after=[d])


@given(parsers.parse('a running run with the needs "{c}" that continues, and "{o}"'))
def continue_and_other(world, c, o):
    world.add(c, stop="continue"), world.add(o)


@given(parsers.parse('a running run that removes {address} by {by} through the need "{a}"'))
def removes(world, address, by, a):
    world.add(a)
    world.operation = {"kind": "access-remove", "need": a, "address": address, "by": by}


@given(parsers.parse('a running run that {does} {address} by {by} through the need "{a}", as "{kind}"'))
def person_operation(world, does, address, by, a, kind):
    world.add(a)
    world.operation = {"kind": kind, "need": a, "address": address, "by": by}


@given(parsers.parse('a running run that checks {address} on a restored copy through the need "{a}"'))
def upgrade_check(world, address, a):
    world.add(a)
    world.operation = {"kind": "upgrade-check", "need": a, "address": address}


@given(parsers.parse('a running run that restores the backup to {address} through the need "{a}"'))
def drill(world, address, a):
    world.add(a)
    world.operation = {"kind": "drill", "need": a, "address": address}


@given("a person started it")
def by_a_person(world):
    world.operation["by"] = "owner@example.eu"


@given(parsers.parse('a running run with the need "{a}" and the operation "{kind}"'))
def unknown_operation(world, a, kind):
    world.add(a)
    world.operation = {"kind": kind, "need": a}


@given("no person approved it: the engine started it by itself")
def automatic(world):
    world.operation["automatic"] = True


@given(parsers.parse('the operation names the need "{a}"'))
def operation_names(world, a):
    world.operation["need"] = a


@then(parsers.parse('its last event says "{said}"'))
def last_event_says(world, said):
    assert said in world.said_exit[-1], world.said_exit


@then(parsers.parse('"{a}" never moved'))
def never_moved(world, a):
    assert world.moves(a) == ["waiting"]


@given(parsers.parse('"{a}" has a {s:g} s budget'))
def has_budget(world, a, s):
    world.seconds[a] = s


@given(parsers.parse("the run's deadline is {s:g} s"))
def run_deadline(world, s):
    world.operation["deadline_seconds"] = s


@given(parsers.re(r'its command takes (?P<s>[\d.]+) s, then exits (?P<code>\d+), printing "(?P<out>[^"]*)" and "(?P<err>[^"]*)"'))
def command_takes(world, s, code, out, err):
    world.operation_takes = float(s)
    world.operated = (int(code), out, err)


@given(parsers.re(r'its command exits (?P<code>\d+), printing "(?P<out>[^"]*)" and "(?P<err>[^"]*)"'))
def command_exits(world, code, out, err):
    world.operated = (int(code), out, err)


@given(parsers.parse('its command exits {code:d}, printing the verdict "{verdict}", {n:d} facts of {size:d} characters '
                     'and {more:d} characters more'))
def command_exits_long(world, code, verdict, n, size, more):
    world.facts = [f"fact: f{i} " + "x" * (size - len(f"fact: f{i} ")) for i in range(n)]
    world.operated = (code, "\n".join([verdict, *world.facts, "diff: " + "d" * more]), "fix: look at the diff")


@then(parsers.parse('the command run was "{argv}"'))
def command_run(world, argv):
    (record,) = [w for w in world.walks if w.get("operation")]
    assert record["argv"][3:] == argv.split(), record["argv"]


@given("every walk finds its need ready")
def all_ready(world):
    world.default = "ready"


@given(parsers.parse('the check of "{a}" finds it missing, and its fulfil leaves it ready'))
def fulfils(world, a):
    world.outcomes[(a, False)], world.outcomes[(a, True)] = "missing", "ready"


@given(parsers.parse('every walk of "{a}" finds it missing'))
def always_missing(world, a):
    world.outcomes[(a, None)] = "missing"


@given(parsers.parse('every walk of "{a}" cannot judge it'))
def cannot_judge(world, a):
    world.outcomes[(a, None)] = "unknown"


@given(parsers.parse('the walk of "{a}" prints no journal'))
def no_journal(world, a):
    world.outcomes[(a, None)] = "nojournal"


@given(parsers.parse('the walk of "{a}" never ends'))
def never(world, a):
    world.outcomes[(a, None)] = "never"


@given(parsers.parse('the walk of "{a}" needs {seconds:g} s to clean up when it is ended'))
def cleans_up(world, a, seconds):
    world.outcomes[(a, None)] = "never"
    world.cleaning[a] = seconds


@then(parsers.parse('the walk of "{a}" had cleaned up, and was not killed'))
def cleaned_up(world, a):
    walk, = [w for w in world.walks if w["name"] == a]
    assert walk.get("cleaned") and "killed" not in walk, walk


@then(parsers.parse('the walk of "{a}" was killed'))
def was_killed(world, a):
    walk, = [w for w in world.walks if w["name"] == a]
    assert walk.get("killed") and "cleaned" not in walk, walk


@given("every walk waits until it is told to end")
def waits(world):
    world.default = "wait"


@given(parsers.parse('the engine refuses the event that moves "{a}" to "{to}"'))
def refuses(world, a, to):
    world.engine.refuse = (a, to)


@given("PUBDEPLOY_RUN_TOKEN is set")
def token_set(world):
    world.env = {"PUBDEPLOY_RUN_TOKEN": "secret-run-token", "PATH": "/usr/bin"}


# --- When


def walk(world, during=None):
    ex = world.ex = executor.Executor(world.engine, world_root(), spawn=world.spawn,
                                      env=world.env or {"PATH": "/usr/bin"}, poll=0.03, grace=0.0, ending=0.5, slice_=0.01,
                                      log=world.said.append)
    if during is not None:
        threading.Thread(target=during, daemon=True).start()
    world.code = ex.run()


def world_root():
    from pathlib import Path  # noqa: PLC0415
    return Path.cwd()


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


@when("the executor walks the run")
def walks(world):
    walk(world)


@when("the executor walks the run, and a person presses Stop while all three walk")
def walks_and_stop(world):
    def stop():
        until(lambda: world.walking() == 3)
        world.stopping = True
        time.sleep(0.3)
        world.release.set()
    walk(world, stop)


@when(parsers.parse('the executor walks the run, and a person presses Stop and cancels "{c}"'))
def walks_stop_cancel(world, c):
    def stop():
        until(lambda: world.walking() == 2)
        world.stopping = True
        world.cancelled.add(c)
    walk(world, stop)


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code: int, body: dict | None = None):
    return urllib.error.HTTPError("http://engine/runs/r1", code, "x", {}, io.BytesIO(json.dumps(body or {}).encode()))


@pytest.fixture
def http():
    return {"calls": [], "sleeps": [], "answer": None}


@given("the engine answers the first POST of an event with 502")
def first_502(http):
    def opener(request, timeout):
        http["calls"].append(request)
        if len(http["calls"]) == 1:
            raise http_error(502)
        return Answer(request.data)
    http["answer"] = opener


@given("the engine never answers")
def never_answers(http):
    def opener(request, timeout):
        http["calls"].append(request)
        raise urllib.error.URLError("refused")
    http["answer"] = opener


@given(parsers.parse('the engine answers every call with {code:d} "{why}"'))
def always_refused(http, code, why):
    def opener(request, timeout):
        http["calls"].append(request)
        raise http_error(code, {"refused": why})
    http["answer"] = opener


def http_engine(http):
    return executor.HttpEngine("http://engine/", "r1", "run-token", opener=http["answer"], sleep=http["sleeps"].append)


@when("an event is posted to the engine over HTTP")
def posts(http):
    http_engine(http).post({"need": "a", "seq": 1, "from": "waiting", "to": "checking", "result": ""})


@when("the executor walks the run over HTTP")
def walks_http(world, http):
    world.code = executor.Executor(http_engine(http), world_root(), spawn=world.spawn, env={},
                                   log=world.said.append).run()


# --- Then


@then(parsers.parse("it exits {code:d}"))
def exits(world, code):
    assert world.code == code, (world.code, world.said)


@then(parsers.parse("its last event reports exit {code:d}"))
def reported(world, code):
    assert world.engine.exits == [code]


@then(parsers.parse('"{a}" and "{b}" were walked at the same time'))
def together(world, a, b):
    wa, wb = (next(w for w in world.walks if w["name"] == n) for n in (a, b))
    assert wa["start"] < wb["end"] and wb["start"] < wa["end"]


@then(parsers.parse('"{c}" was walked only after "{a}" was ready'))
def after_ready(world, c, a):
    ready = next(e["at"] for e in world.engine.events if e["need"] == a and e["to"] == "ready")
    assert next(w for w in world.walks if w["name"] == c)["start"] >= ready


@then(parsers.parse('every need ended "{state}"'))
def all_ended(world, state):
    assert set(world.states.values()) == {state}, world.states


@then("no two walks ran at the same time")
def one_at_a_time(world):
    spans = sorted((w["start"], w["end"]) for w in world.walks)
    assert all(b[0] >= a[1] for a, b in zip(spans, spans[1:])), spans


@then(parsers.parse('"{a}" moved {moves}'))
def moved(world, a, moves):
    assert world.moves(a) == [m.strip() for m in moves.split(",")]


@then("its fulfil was walked with --fulfil --yes and its budget")
def fulfil_argv(world):
    argv = next(w for w in world.walks if w["fulfil"])["argv"]
    assert argv[argv.index("walk"):] == ["walk", "--unit", "app", "--need", "a", "--budget-seconds", "60",
                                         "--fulfil", "--yes", "--json"]


@then("no walk was given --fulfil")
def no_fulfil(world):
    assert world.walks and not any(w["fulfil"] for w in world.walks)


@then(parsers.parse('"{a}" ended "{state}", saying "{said}"'))
def ended_saying(world, a, state, said):
    last = world.last(a)
    assert last["to"] == state and said in last["result"], last


@then(parsers.parse('"{a}" ended "{state}"'))
def ended(world, a, state):
    assert world.states[a] == state, world.states


@then("the event that failed it is not ok")
def not_ok(world):
    assert world.last(next(iter(world.needs)))["ok"] is False


@then(parsers.parse('"{c}" was never walked'))
def never_walked(world, c):
    assert not any(w["name"] == c for w in world.walks)


@then(parsers.parse('"{h}" was told its budget had ended, and ended "{state}"'))
def shortened(world, h, state):
    assert next(w for w in world.walks if w["name"] == h)["budget"]
    assert world.states[h] == state


@then("no walk ran")
def none_ran(world):
    assert world.walks == []


@then("it was posted twice, the same event both times, with the run's token as the bearer")
def posted_twice(http):
    assert len(http["calls"]) == 2
    a, b = http["calls"]
    assert a.data == b.data and a.full_url == "http://engine/runs/r1/events" and a.get_method() == "POST"
    assert a.get_header("Authorization") == "Bearer run-token"


@then("the executor waited before it posted again")
def waited(http):
    assert http["sleeps"] and http["sleeps"][0] > 0


@then(parsers.parse('it said "{text}"'))
def said(world, text):
    assert any(text in line for line in world.said), world.said


@then("no walk's environment holds PUBDEPLOY_RUN_TOKEN")
def no_token(world):
    assert world.walks and all("PUBDEPLOY_RUN_TOKEN" not in w["env"] for w in world.walks)


@given(parsers.parse('the run\'s journal already moved "{a}" to "{to}" by its events 1 and 2'))
def journal_moved(world, a, to):
    world.states[a], world.seqs[a] = to, 2
    original = world.engine.run

    def run():
        view = original()
        view["journal"] = [{"seq": 2, "need": a, "need_seq": 1, "from": "waiting", "to": "checking"},
                           {"seq": 3, "need": a, "need_seq": 2, "from": "checking", "to": to}]
        return view
    world.engine.run = run
    world.engine.events.append({"need": a, "to": to, "at": 0.0})


@given(parsers.parse('the walk of "{a}" cannot start'))
def cannot_start(world, a):
    spawn = world.spawn

    def failing(argv, cwd, env):
        if argv[argv.index("--need") + 1] == a:
            raise OSError("no such file")
        return spawn(argv, cwd, env)
    world.spawn = failing


@when(parsers.parse('the walk of "{a}" prints {stdout}'), target_fixture="judged")
def judge(a, stdout):
    return executor.judged(a, 1, stdout, "")


@then(parsers.parse('the need is judged "{state}", saying "{said}"'))
def judged_as(judged, state, said):
    assert judged == (state, said)


@then(parsers.parse('it read the run at "{url}" with the run\'s token'))
def read_at(http, url):
    first = http["calls"][0]
    assert first.full_url == url and first.get_method() == "GET"
    assert first.get_header("Authorization") == "Bearer run-token"


@given(parsers.parse('a running run with the need "{a}" that continues'))
def one_continues(world, a):
    world.add(a, stop="continue")


@given(parsers.parse('the check of "{a}" finds it missing just as a person presses Stop'))
def missing_as_stopped(world, a):
    world.outcomes[(a, False)] = "missing-as-stopped"


@given(parsers.parse('the check of "{a}" finds it missing only once a person has pressed Stop, '
                     'and its fulfil leaves it ready'))
def missing_after_stop(world, a):
    world.outcomes[(a, False)], world.outcomes[(a, True)] = "missing-after-stop", "ready"


@when(parsers.parse('the executor walks the run, and a person presses Stop while "{a}" is checked'))
def walks_stop_during_check(world, a):
    def stop():
        until(lambda: world.walking() == 1)
        world.stopping = True
    walk(world, stop)


@then(parsers.parse('what it said starts with "{verdict}"'))
def said_starts(world, verdict):
    world.said = world.last("pg.database:postgres")["result"]
    assert world.said.startswith(verdict), world.said[:200]


@then(parsers.parse("what it said holds all {n:d} facts whole"))
def said_facts(world, n):
    assert len(world.facts) == n and all(fact in world.said for fact in world.facts)


@then(parsers.parse("what it said keeps at most {n:d} characters of the rest"))
def said_rest(world, n):
    head = "; ".join([world.said.split("; ")[0], *world.facts])
    assert world.said.startswith(head) and len(world.said) - len(head) - 2 <= n, len(world.said)
