#!/usr/bin/env python3
"""Runs bin/modelwake through a table of states and events, against a stand-in for llama-server."""
import contextlib, json, os, shlex, shutil, signal, socket, subprocess, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent



def wait_for(check, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


class Box:
    """The script with its own settings, state and port."""

    def __init__(self, exit_seconds=600, **fake):
        self.root = Path(tempfile.mkdtemp(prefix="modelwake-"))
        self.config = self.root / "config/modelwake"
        self.state = self.root / "state/modelwake"
        self.config.mkdir(parents=True)
        # "stop" runs from another copy: the plugin and the command can be installed separately.
        self.script = {}
        for command in ("ensure", "stop"):
            (self.root / command).mkdir()
            self.script[command] = shutil.copy(REPO / "bin/modelwake", self.root / command)
        self.fake = {}
        self.set(**fake)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        (self.config / "models.ini").write_text("version = 1\n")
        self.settings = f"PORT={self.port}\nEXIT_SECONDS={exit_seconds}\nLLAMA_SERVER='{REPO}/test/llama-server'\n"
        (self.config / "settings").write_text(self.settings)
        self.env = {**os.environ, "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_STATE_HOME": str(self.root / "state")}

    def set(self, **fake):
        self.fake.update(fake)
        tmp = self.root / "fake.tmp"
        tmp.write_text(json.dumps(self.fake))
        tmp.rename(self.root / "fake.json")

    def start(self, command):
        return subprocess.Popen([self.script[command], command], env=self.env, stderr=subprocess.DEVNULL)

    def run(self, command):
        return self.start(command).wait(timeout=60)

    def events(self, name):
        path = self.root / "events"
        return [l for l in path.read_text().splitlines() if l.startswith(name)] if path.exists() else []

    def servers(self):
        alive = []
        for line in self.events("start"):
            pid = int(line.split()[1])
            if subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip(" \nZ"):
                alive.append(pid)
        return alive

    def helper(self, name):
        """The pid of the process next to the server: "lockf" holds the lock, "watcher" waits for idleness."""
        server = self.servers()[0]
        lookup = {"lockf": ["ps", "-o", "ppid=", "-p", str(server)], "watcher": ["pgrep", "-P", str(server), "-f", "modelwake serve"]}
        return int(subprocess.run(lookup[name], capture_output=True, text=True).stdout.split()[0])

    def cleanup(self):
        for pid in self.servers():
            with contextlib.suppress(ProcessLookupError):   # it may have just exited by itself
                os.kill(pid, signal.SIGKILL)
        shutil.rmtree(self.root, ignore_errors=True)


# --- States: each leaves a box in that state ---

def down(b): pass

def starting(b):
    b.set(start_delay=2)
    b.starter = b.start("ensure")
    assert wait_for(lambda: b.events("start"))

def empty(b): assert b.run("ensure") == 0

def loading(b): empty(b); b.set(status="loading")
def loaded(b): empty(b); b.set(status="loaded")
def sleeping(b): empty(b); b.set(status="sleeping")

def stopping(b):
    empty(b)
    b.set(stop_delay=2)
    b.start("stop")
    assert wait_for(lambda: b.events("term"))

def crashed(b):
    empty(b)
    os.kill(b.servers()[0], signal.SIGKILL)

def unwatched(b):
    empty(b)
    os.kill(b.helper("watcher"), signal.SIGKILL)

STATES = [down, starting, empty, loading, loaded, sleeping, stopping, crashed, unwatched]


# --- Events: each acts on the box and checks what must hold afterwards ---

def one_up(b, starts=None):
    assert len(b.servers()) == 1, f"servers: {b.servers()}"
    if starts:
        assert len(b.events("start")) == starts, "a server was started or restarted needlessly"

def all_gone(b):
    assert wait_for(lambda: not b.servers(), 10), "server still running"
    starts = len(b.events("start"))
    time.sleep(2)
    assert len(b.events("start")) == starts, "a server came back"

ALREADY_UP = (starting, empty, loading, loaded, sleeping, unwatched)

def ensure(b, state):
    assert b.run("ensure") == 0
    one_up(b, 1 if state in ALREADY_UP + (down,) else 2)

def three_ensures(b, state):
    assert [p.wait(60) for p in [b.start("ensure") for _ in range(3)]] == [0, 0, 0]
    one_up(b, 1 if state in ALREADY_UP + (down,) else 2)

def stop(b, state):
    assert b.run("stop") == 0
    assert not b.servers(), "stop returned with a server running"
    all_gone(b)

def ensures_then_stop(b, state):
    for p in [b.start("ensure") for _ in range(3)]:
        p.wait(60)
    stop(b, state)

def two_stops(b, state):
    assert [p.wait(60) for p in [b.start("stop") for _ in range(2)]] == [0, 0]
    all_gone(b)

def interrupted(b, state):
    """Ctrl-C reaches the whole process group of whatever ran "ensure"."""
    caller = subprocess.Popen(["/bin/zsh", "-c", f"{shlex.quote(str(b.script['ensure']))} ensure; sleep 60"], env=b.env, stderr=subprocess.DEVNULL, start_new_session=True)
    port_up = lambda: subprocess.run(["curl", "-qsf", "--noproxy", "*", f"http://127.0.0.1:{b.port}/health"], capture_output=True).returncode == 0
    assert wait_for(port_up)
    time.sleep(1)
    os.killpg(caller.pid, signal.SIGINT)
    time.sleep(1)
    one_up(b)

def killed(b, state):
    for pid in b.servers():
        os.kill(pid, signal.SIGKILL)
    if state is starting:   # the waiting "ensure" sees its server die and says so
        assert b.starter.wait(5) == 1
    else:
        all_gone(b)
        assert b.run("ensure") == 0
        one_up(b)

EVENTS = [ensure, three_ensures, stop, ensures_then_stop, two_stops, interrupted, killed]


# --- Idle exit: which states count as unused ---

def idle_exit(state, fake, exits):
    b = Box(exit_seconds=2)
    try:
        assert b.run("ensure") == 0
        b.set(**fake)
        gone = wait_for(lambda: not b.servers(), 15 if exits else 6)
        assert gone == exits, f"exited: {gone}, expected: {exits}"
        assert not b.events("forced"), "server was signalled twice"
        if exits:
            assert b.run("ensure") == 0
            one_up(b, 2)
    finally:
        b.cleanup()

IDLE = [
    ("unloaded", dict(status="unloaded"), True),
    ("sleeping", dict(status="sleeping"), True),
    ("incomplete", dict(status="incomplete"), True),
    ("loading", dict(status="loading"), False),
    ("loaded", dict(status="loaded"), False),
    ("downloading", dict(status="downloading"), False),
    ("unknown status", dict(status="something new"), False),
    ("failed check", dict(status="unloaded", failing=True), False),
    ("slow exit", dict(status="unloaded", stop_delay=3), True),
]


def cell(state, event):
    b = Box()
    try:
        state(b)
        event(b, state)
        if event is not two_stops and (state, event) != (stopping, stop):   # each "stop" signals once
            assert not b.events("forced"), "server was signalled twice"
    finally:
        b.cleanup()

def broken_start():
    b = Box(broken=True)
    try:
        began = time.time()
        assert b.run("ensure") == 1
        assert time.time() - began < 5, "took too long to report a server that cannot start"
    finally:
        b.cleanup()

def log_kept():
    b = Box()
    try:
        assert b.run("ensure") == 0
        log = b.state / "server.log"
        log.write_text("earlier lines\n")
        b.set(failing=True)
        p = b.start("ensure")
        time.sleep(2)
        b.set(failing=False)
        assert p.wait(60) == 0
        assert "earlier lines" in log.read_text(), "a second ensure wiped the running server's log"
    finally:
        b.cleanup()

def stranger_survives():
    """stop must not touch a server that modelwake did not start."""
    b = Box()
    b.state.mkdir(parents=True)
    other = subprocess.Popen([REPO / "test/llama-server", "--models-preset", str(b.config / "models.ini"), "--models-max", "1", "--port", str(b.port)], env=b.env)
    try:
        assert wait_for(lambda: b.events("start"))
        time.sleep(1)
        assert b.run("stop") == 1, "stop did not say that the server is not its own"
        assert other.poll() is None, "stop killed a server it does not own"
    finally:
        other.kill()
        b.cleanup()

def message(b):
    began = time.time()
    done = subprocess.run([b.script["ensure"], "ensure"], env=b.env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and time.time() - began < 5
    return done.stderr

def no_models():
    b = Box()
    try:
        (b.config / "models.ini").unlink()
        assert "models.ini does not exist" in message(b)
    finally:
        b.cleanup()

def no_engine():
    b = Box()
    try:
        (b.config / "settings").write_text(b.settings + "LLAMA_SERVER=no-such-server\n")
        assert "no-such-server was not found" in message(b)
    finally:
        b.cleanup()

def unlocked():
    """The lock's holder is killed: the server is on its own, but still exits when idle."""
    b = Box(exit_seconds=3)
    try:
        assert b.run("ensure") == 0
        os.kill(b.helper("lockf"), signal.SIGKILL)
        assert b.run("ensure") == 0
        one_up(b, 1)
        assert b.run("stop") == 1, "stop did not say that it cannot reach the server"
        assert wait_for(lambda: not b.servers())
    finally:
        b.cleanup()

def through_a_proxy():
    b = Box(exit_seconds=2)
    b.env |= {"http_proxy": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9"}
    try:
        assert b.run("ensure") == 0
        assert wait_for(lambda: not b.servers())
    finally:
        b.cleanup()

def users_shell_setup():
    b = Box()
    b.env |= {"LLAMA_ARG_MODEL": "other.gguf", "LLAMA_API_KEY": "key", "HOME": str(b.root)}
    (b.root / ".zshenv").write_text("export LLAMA_ARG_CTX_SIZE=1\nsetopt noclobber ksh_arrays\nalias up=false get=false\n")
    b.env.pop("ZDOTDIR", None)
    try:
        assert b.run("ensure") == 0 and b.run("stop") == 0
        log = b.state / "server.log"
        log.write_text("first run\n")
        assert b.run("ensure") == 0
        assert b.events("option") == [], "an option from the environment reached the server"
        nice = subprocess.run(["ps", "-o", "nice=", "-p", str(b.servers()[0])], capture_output=True, text=True).stdout
        assert int(nice) == os.nice(0), "the server runs at a lower priority"
        assert "first run" not in log.read_text(), "the log was not started again"
        assert b.run("stop") == 0
        assert not b.servers()
    finally:
        b.cleanup()

def hanging():
    b = Box()
    try:
        assert b.run("ensure") == 0
        os.kill(b.servers()[0], signal.SIGSTOP)   # still accepts connections, never answers
        began = time.time()
        assert b.start("ensure").wait(timeout=100) == 1
        assert time.time() - began < 75, "waited too long for a server that does not answer"
    finally:
        b.cleanup()

def no_state():
    b = Box()
    b.state.mkdir(parents=True)
    b.state.chmod(0o500)
    try:
        assert f"cannot write to {b.state}" in message(b)
    finally:
        b.state.chmod(0o700)
        b.cleanup()

def not_executable():
    b = Box()
    try:
        os.chmod(b.script["ensure"], 0o644)
        assert subprocess.run(["/bin/zsh", "-f", b.script["ensure"], "ensure"], env=b.env, timeout=60).returncode == 0
    finally:
        b.cleanup()

def never_started():
    b = Box()
    try:
        assert b.run("stop") == 0
        assert not b.state.exists()
    finally:
        b.cleanup()


if __name__ == "__main__":
    cases = [(f"{s.__name__} / {e.__name__}", cell, (s, e)) for s in STATES for e in EVENTS]
    cases += [(f"idle: {name}", idle_exit, (name, fake, exits)) for name, fake, exits in IDLE]
    cases += [("broken start", broken_start, ()), ("log kept", log_kept, ()), ("stranger survives", stranger_survives, ()),
              ("no models.ini", no_models, ()), ("no llama-server", no_engine, ()), ("stop before any start", never_started, ()),
              ("lock holder killed", unlocked, ()), ("proxy set", through_a_proxy, ()), ("not executable", not_executable, ()),
              ("user's shell setup", users_shell_setup, ()),
              ("server hangs", hanging, ()), ("state folder not writable", no_state, ())]
    failed = 0
    with ThreadPoolExecutor(8) as pool:
        for (name, _, _), f in [(c, pool.submit(c[1], *c[2])) for c in cases]:
            error = f.exception()
            if error:
                failed += 1
                print(f"FAIL  {name}: {error!r}")
    print(f"{len(cases) - failed} of {len(cases)} passed")
    raise SystemExit(bool(failed))
