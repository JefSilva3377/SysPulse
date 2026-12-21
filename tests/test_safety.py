# -*- coding: utf-8 -*-
"""Testes das proteções de segurança (processos, serviços, limpeza, boot, inicialização).
Nada aqui altera a máquina: só processos criados pelo próprio teste são finalizados, o SCM e
o bcdedit são substituídos por dublês e toda escrita vai para tmp_path."""
import json
import os
import subprocess
import sys
import time

import psutil
import pytest

import backend
import tweaks
from conftest import ORIGINAL_API, make_junction

CREATE_NO_WINDOW = 0x08000000
SLEEPER = "import time; time.sleep(60)"


def _spawn_child():
    return subprocess.Popen([sys.executable, "-c", SLEEPER], creationflags=CREATE_NO_WINDOW)


def _spawn_orphan(tmp_path):
    """Processo python que NÃO é descendente do pytest: um intermediário o cria e sai."""
    pidfile = tmp_path / "orphan.pid"
    code = ("import subprocess, sys; "
            f"p = subprocess.Popen([sys.executable, '-c', {SLEEPER!r}], creationflags=0x08000000 | 0x00000200); "
            f"open({str(pidfile)!r}, 'w').write(str(p.pid))")
    subprocess.run([sys.executable, "-c", code], creationflags=CREATE_NO_WINDOW, timeout=30, check=True)
    return int(pidfile.read_text())


def _kill_quiet(pid):
    try:
        os.kill(pid, 9)  # só pids criados pelo próprio teste
    except Exception:
        pass


# ============================================================================
# Proteção de processos
# ============================================================================
ALLOWED = set()  # pids que os testes podem realmente finalizar (só os criados aqui)


@pytest.fixture
def no_real_kill(monkeypatch):
    """Rede de segurança: mesmo que a proteção falhe, nenhum processo alheio é tocado."""
    for meth in ("kill", "terminate", "suspend", "resume", "nice"):
        orig = getattr(psutil.Process, meth)

        def wrapper(self, *a, _orig=orig, _m=meth, **k):
            if self.pid not in ALLOWED:
                pytest.fail(f"psutil.Process.{_m} chamado no pid {self.pid} (não autorizado)")
            return _orig(self, *a, **k)
        monkeypatch.setattr(psutil.Process, meth, wrapper)
    monkeypatch.setattr(backend, "_run", lambda *a, **k: pytest.fail(f"_run chamado: {a}"))
    yield
    ALLOWED.clear()


@pytest.mark.usefixtures("no_real_kill")
class TestProcessGuard:
    def test_own_pid_refused(self, api):
        for name in ("kill_process", "kill_tree", "suspend_process"):
            r = ORIGINAL_API[name](api, os.getpid())
            assert r["ok"] is False and "SysPulse" in r["msg"], (name, r)
        r = ORIGINAL_API["set_priority"](api, os.getpid(), "normal")
        assert r["ok"] is False and "SysPulse" in r["msg"]

    @pytest.mark.parametrize("pid", [0, 4])
    def test_system_pids_refused(self, api, pid):
        r = ORIGINAL_API["kill_process"](api, pid)
        assert r["ok"] is False and "essencial" in r["msg"]

    def test_critical_name_refused(self, api):
        csrss = [p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "csrss.exe"]
        if not csrss:
            pytest.skip("csrss.exe não visível")
        for name in ("kill_process", "kill_tree", "suspend_process"):
            r = ORIGINAL_API[name](api, csrss[0])
            assert r["ok"] is False and "csrss.exe" in r["msg"], r
        assert psutil.pid_exists(csrss[0])

    def test_critical_flag_refused(self, api, monkeypatch):
        child = _spawn_child()
        try:
            # o filho é descendente do pytest; desliga só essa regra para testar o sinalizador crítico
            monkeypatch.setattr(psutil.Process, "children", lambda self, recursive=False: [])
            monkeypatch.setattr(backend, "is_critical_process", lambda pid: pid == child.pid)
            r = ORIGINAL_API["kill_process"](api, child.pid)
            assert r["ok"] is False and "crítico" in r["msg"]
            assert child.poll() is None
        finally:
            child.kill()  # Popen.kill (não passa pelo psutil)
            child.wait(10)

    def test_is_critical_process_real_query(self):
        assert backend.is_critical_process(os.getpid()) is False
        assert backend.is_critical_process(999999999) is False  # inexistente: não bloqueia por isso

    def test_realtime_refused(self, api):
        r = ORIGINAL_API["set_priority"](api, os.getpid(), "realtime")
        assert r["ok"] is False and "Tempo real" in r["msg"] and "congelar" in r["msg"]

    def test_unknown_priority_refused(self, api):
        assert ORIGINAL_API["set_priority"](api, os.getpid(), "turbo")["ok"] is False

    def test_own_descendant_refused(self, api):
        child = _spawn_child()
        try:
            r = ORIGINAL_API["kill_process"](api, child.pid)
            assert r["ok"] is False and "SysPulse" in r["msg"]
            assert child.poll() is None
        finally:
            child.kill()  # Popen.kill (não passa pelo psutil)
            child.wait(10)

    def test_spawned_python_can_be_killed(self, api, tmp_path):
        pid = _spawn_orphan(tmp_path)
        ALLOWED.add(pid)
        try:
            proc = psutil.Process(pid)
            assert pid not in {c.pid for c in psutil.Process().children(recursive=True)}
            r = ORIGINAL_API["kill_process"](api, pid, True, proc.create_time())
            assert r["ok"] is True, r
            proc.wait(10)
            assert not psutil.pid_exists(pid) or psutil.Process(pid).create_time() != proc.create_time()
        finally:
            _kill_quiet(pid)

    def test_reused_pid_refused(self, api, tmp_path):
        pid = _spawn_orphan(tmp_path)
        try:
            ct = psutil.Process(pid).create_time()
            r = ORIGINAL_API["kill_process"](api, pid, True, ct - 100)
            assert r["ok"] is False and "reutilizado" in r["msg"]
            assert psutil.pid_exists(pid)
        finally:
            _kill_quiet(pid)

    def test_kill_tree_refuses_our_parent_chain(self, api):
        parents = psutil.Process().parents()
        if not parents:
            pytest.skip("sem processo pai")
        r = ORIGINAL_API["kill_tree"](api, parents[0].pid)
        assert r["ok"] is False


# ============================================================================
# Serviços
# ============================================================================
class TestServices:
    @pytest.fixture
    def scm(self, monkeypatch):
        calls = []
        monkeypatch.setattr(backend, "HAVE_WIN32", True)
        monkeypatch.setattr(backend.Api, "_svc_names",
                            staticmethod(lambda: ["RpcSs", "Spooler", "CDPUserSvc_1a2b3c", "OneSyncSvc_9f8e7d6c",
                                                  "Dnscache", "Audiosrv"]))
        monkeypatch.setattr(backend.Api, "_scm_set_start", staticmethod(lambda n, t: calls.append(("start", n, t))))
        monkeypatch.setattr(backend.Api, "_scm_action", staticmethod(lambda n, a: calls.append(("action", n, a))))
        return calls

    @pytest.mark.parametrize("name", ["RpcSs", "rpcss", "Dnscache", "Audiosrv"])
    def test_denylist_refuses_disable_and_stop(self, api, scm, name):
        r = ORIGINAL_API["service_set_start"](api, name, "disabled")
        assert r["ok"] is False and "essencial" in r["msg"]
        for action in ("stop", "restart"):
            r = ORIGINAL_API["service_action"](api, name, action)
            assert r["ok"] is False and "essencial" in r["msg"]
        assert scm == []

    def test_denylisted_can_still_be_started_or_set_auto(self, api, scm):
        assert ORIGINAL_API["service_action"](api, "Dnscache", "start")["ok"] is True
        assert ORIGINAL_API["service_set_start"](api, "Dnscache", "auto")["ok"] is True
        assert scm == [("action", "Dnscache", "start"), ("start", "Dnscache", 2)]

    def test_per_user_suffix_stripped(self, api, scm, monkeypatch):
        monkeypatch.setattr(backend.Api, "SERVICE_DENYLIST", backend.Api.SERVICE_DENYLIST | {"cdpusersvc"})
        r = ORIGINAL_API["service_set_start"](api, "CDPUserSvc_1a2b3c", "disabled")
        assert r["ok"] is False and scm == []
        assert backend.Api._svc_is_essential("RpcSs_abcd1234") is True
        assert backend.Api._svc_is_essential("Spooler") is False

    def test_allowed_service_uses_changeserviceconfig_layer(self, api, scm):
        r = ORIGINAL_API["service_set_start"](api, "spooler", "disabled")
        assert r["ok"] is True
        assert scm == [("start", "Spooler", 4)]  # nome canônico da enumeração
        assert ORIGINAL_API["service_set_start"](api, "Spooler", "manual")["ok"] is True
        assert scm[-1] == ("start", "Spooler", 3)

    def test_unknown_or_driver_name_refused(self, api, scm):
        for name in ("Tcpip", "nao_existe", "", None, "Spooler\" start= disabled"):
            assert ORIGINAL_API["service_set_start"](api, name, "disabled")["ok"] is False
            assert ORIGINAL_API["service_action"](api, name, "stop")["ok"] is False
        assert scm == []

    def test_error_messages(self, api, scm, monkeypatch):
        class Err(Exception):
            def __init__(self, code, text):
                super().__init__(code, "ChangeServiceConfig", text)
                self.winerror, self.strerror = code, text

        def denied(n, t):
            raise Err(5, "Acesso negado.")
        monkeypatch.setattr(backend.Api, "_scm_set_start", staticmethod(denied))
        r = ORIGINAL_API["service_set_start"](api, "Spooler", "manual")
        assert r == {"ok": False, "msg": "Acesso negado – execute como administrador."}

        def other(n, t):
            raise Err(1072, "O serviço especificado foi marcado para exclusão.")
        monkeypatch.setattr(backend.Api, "_scm_set_start", staticmethod(other))
        r = ORIGINAL_API["service_set_start"](api, "Spooler", "manual")
        assert r["ok"] is False
        assert r["msg"] == "Não foi possível alterar o tipo de inicialização: O serviço especificado foi marcado para exclusão."


# ============================================================================
# Limpeza
# ============================================================================
class TestSafeRoot:
    @pytest.mark.parametrize("p", [
        "", None, "%TEMP%", r"Temp", r"relativo\pasta\x", "C:\\", "C:", r"C:\Windows",
        os.environ.get("USERPROFILE", r"C:\Users\x"), os.environ.get("SystemRoot", r"C:\Windows"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "App", "Cache"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "App"),
    ])
    def test_rejected(self, p):
        assert backend._safe_root(p) is False

    def test_accepted(self, tmp_path):
        assert backend._safe_root(str(tmp_path)) is True
        assert backend._safe_root(os.path.join(os.environ["SystemRoot"], "Temp")) is True
        assert backend._safe_root(os.path.join(os.environ["LOCALAPPDATA"], "Temp")) is True

    def test_user_temp_requires_temp_basename(self, tmp_path):
        assert backend._safe_root(str(tmp_path), require_temp=True) is False
        t = tmp_path / "Temp"
        t.mkdir()
        assert backend._safe_root(str(t), require_temp=True) is True
        assert backend._safe_root(str(tmp_path / "tmp"), require_temp=True) is True

    def test_reparse_root_rejected(self, tmp_path):
        target = tmp_path / "real"
        target.mkdir()
        link = tmp_path / "link"
        if not make_junction(link, target):
            pytest.skip("não foi possível criar junção")
        assert backend._safe_root(str(link)) is False
        # e _delete_contents também não entra numa raiz que é junção
        (target / "keep.txt").write_text("x")
        backend._delete_contents(str(link))
        assert (target / "keep.txt").exists()

    def test_real_targets_pass(self, api):
        t = {x["id"]: x for x in api._cleanup_targets()}
        assert backend._safe_root(t["user_temp"]["paths"][0], require_temp=True)
        assert t["user_temp"].get("require_temp") is True

    def test_ese_logs_excluded(self, tmp_path):
        sd = tmp_path / "SoftwareDistribution" / "DataStore" / "Logs"
        sd.mkdir(parents=True)
        (sd / "edb.log").write_text("x")
        (sd / "tmp.edb").write_text("x")
        wc = tmp_path / "WebCache"
        wc.mkdir()
        (wc / "V01.log").write_text("x")
        (wc / "V0100023.log").write_text("x")
        (wc / "V01.chk").write_text("x")
        (wc / "other.txt").write_text("x")
        assert backend._glob_files([str(tmp_path / "**" / "*.log")]) == []
        backend._delete_contents(str(tmp_path))
        assert (sd / "edb.log").exists() and (sd / "tmp.edb").exists()
        assert (wc / "V01.log").exists() and (wc / "V01.chk").exists()
        assert not (wc / "other.txt").exists()
        assert backend._delete_file(str(sd / "edb.log"))[2] == 1 and (sd / "edb.log").exists()

    def test_real_targets_have_no_webcache_logs(self, api):
        for t in api._cleanup_targets():
            for pat in t.get("glob_files", []):
                assert "webcache" not in pat.lower()

    def test_texts(self, api):
        t = {x["id"]: x for x in api._cleanup_targets()}
        assert t["prefetch"]["desc"] == ("Cache de pré-carregamento de programas. O Windows o refaz sozinho, "
                                         "mas os programas podem abrir mais devagar até lá.")
        assert "(CBS, DISM etc.)" in t["logs"]["desc"]

    def test_browser_categories_skipped_while_browser_runs(self, api, tmp_path, monkeypatch):
        d = tmp_path / "Cache"
        d.mkdir()
        (d / "f.bin").write_bytes(b"x" * 10)
        ff = tmp_path / "startupCache"
        ff.mkdir()
        (ff / "s.bin").write_bytes(b"x")
        targets = [{"id": "browsers", "label": "Cache de navegadores", "desc": "", "paths": [str(d)],
                    "admin": False, "icon": "globe"},
                   {"id": "ff_startup", "label": "Firefox", "desc": "", "paths": [str(ff)],
                    "admin": False, "icon": "globe"}]
        monkeypatch.setattr(api, "_cleanup_targets", lambda: targets)
        monkeypatch.setattr(backend.Api, "_running_browsers", staticmethod(lambda: {"chrome.exe"}))
        r = api.cleanup_run(["browsers", "ff_startup"])
        b = r["results"][0]
        assert b["deleted"] == 0 and "feche o navegador" in b["note"] and (d / "f.bin").exists()
        # Firefox não está aberto: a categoria dele roda normalmente
        assert r["results"][1]["deleted"] == 1 and "note" not in r["results"][1]

    def test_unsafe_target_path_is_skipped(self, api, monkeypatch, tmp_path):
        targets = [{"id": "bad", "label": "x", "desc": "", "paths": [r"C:\Windows", "%TEMP%"],
                    "admin": False, "icon": "temp"}]
        monkeypatch.setattr(api, "_cleanup_targets", lambda: targets)
        monkeypatch.setattr(backend, "_delete_contents", lambda *a, **k: pytest.fail("não devia apagar"))
        r = api.cleanup_run(["bad"])
        assert r["results"][0]["deleted"] == 0


# ============================================================================
# Boot (bcdedit sempre falso)
# ============================================================================
BCD_CUR = "identificador {current}\nnx                      OptIn\nhypervisorlaunchtype    Auto\nuseplatformclock        Yes\n"
BCD_MGR = "identificador {bootmgr}\ntimeout                 30\n"
BCD_GLB = "identificador {globalsettings}\n"


class FakeBcd:
    def __init__(self, stores=None, fail=()):
        self.stores = stores or {"{current}": BCD_CUR, "{bootmgr}": BCD_MGR, "{globalsettings}": BCD_GLB}
        self.fail = set(fail)
        self.calls = []

    def __call__(self, cmd, timeout=15):
        self.calls.append(list(cmd))
        if cmd[0] in self.fail or (len(cmd) > 1 and cmd[1] in self.fail):
            return "Falha simulada.", 1
        if cmd[:2] == ["bcdedit", "/enum"]:
            return self.stores.get(cmd[2], ""), 0
        if cmd[0] == "manage-bde":
            return "Status da Proteção:    Proteção Desativada\r\n", 0
        return "", 0

    @property
    def changes(self):
        return [c for c in self.calls if c[0] == "bcdedit" and c[1] in ("/set", "/deletevalue", "/timeout")]


@pytest.fixture
def bcd(monkeypatch, tmp_path):
    monkeypatch.setattr(tweaks, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(tweaks, "_SESSION", {"exported": None})
    monkeypatch.setattr(tweaks, "_BITLOCKER", {"t": 0.0, "on": None})

    def install(**kw):
        fb = FakeBcd(**kw)
        monkeypatch.setattr(tweaks, "_run", fb)
        return fb
    return install


class TestBootSafety:
    def test_revert_restores_saved_original(self, bcd, tmp_path):
        fb = bcd()
        assert tweaks.boot_tweak_set("hpet", True)["ok"] is True
        assert fb.changes == [["bcdedit", "/deletevalue", "useplatformclock"]]
        saved = json.loads((tmp_path / "data" / "boot_backup.json").read_text(encoding="utf-8"))
        assert saved["{current}|useplatformclock"]["present"] is True
        assert saved["{current}|useplatformclock"]["value"] == "Yes"
        fb.calls.clear()
        assert tweaks.boot_tweak_set("hpet", False)["ok"] is True
        assert fb.changes == [["bcdedit", "/set", "useplatformclock", "yes"]]
        saved = json.loads((tmp_path / "data" / "boot_backup.json").read_text(encoding="utf-8"))
        assert "{current}|useplatformclock" not in saved

    def test_revert_of_absent_key_deletes_value(self, bcd):
        fb = bcd()
        assert tweaks.boot_tweak_set("dynamictick", True)["ok"] is True
        fb.calls.clear()
        assert tweaks.boot_tweak_set("dynamictick", False)["ok"] is True
        assert fb.changes == [["bcdedit", "/deletevalue", "disabledynamictick"]]

    @pytest.mark.parametrize("tid,expected", [
        ("nx", [["bcdedit", "/set", "nx", "OptIn"]]),
        ("hypervisor", [["bcdedit", "/set", "hypervisorlaunchtype", "Auto"]]),
        ("timeout", [["bcdedit", "/timeout", "30"]]),
        ("bootlogo", [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000067"]]),
    ])
    def test_revert_restores_each_store(self, bcd, tid, expected):
        fb = bcd()
        assert tweaks.boot_tweak_set(tid, True)["ok"] is True
        fb.calls.clear()
        assert tweaks.boot_tweak_set(tid, False)["ok"] is True
        assert fb.changes == expected

    def test_reapply_keeps_first_original(self, bcd):
        fb = bcd()
        tweaks.boot_tweak_set("nx", True)
        fb.stores["{current}"] = BCD_CUR.replace("OptIn", "OptOut")  # já aplicado
        tweaks.boot_tweak_set("nx", True)
        fb.calls.clear()
        tweaks.boot_tweak_set("nx", False)
        assert fb.changes == [["bcdedit", "/set", "nx", "OptIn"]]

    def test_export_once_per_session_before_first_change(self, bcd, tmp_path):
        fb = bcd()
        tweaks.boot_tweak_set("nx", True)
        tweaks.boot_tweak_set("dynamictick", True)
        exports = [c for c in fb.calls if c[:2] == ["bcdedit", "/export"]]
        assert len(exports) == 1
        assert os.path.dirname(exports[0][2]) == str(tmp_path / "data")
        assert os.path.basename(exports[0][2]).startswith("bcd-") and exports[0][2].endswith(".bak")
        first_change = next(i for i, c in enumerate(fb.calls) if c in fb.changes)
        assert fb.calls.index(exports[0]) < first_change

    def test_export_failure_aborts(self, bcd):
        fb = bcd(fail={"/export"})
        r = tweaks.boot_tweak_set("nx", True)
        assert r["ok"] is False and "exportar" in r["msg"]
        assert fb.changes == []

    def test_bitlocker_on_refuses(self, bcd, monkeypatch):
        fb = bcd()
        monkeypatch.setattr(tweaks, "_bitlocker_on", lambda: True)
        for enable in (True, False):
            r = tweaks.boot_tweak_set("nx", enable)
            assert r["ok"] is False and "BitLocker" in r["msg"] and "Suspenda" in r["msg"]
        assert fb.changes == [] and not any(c[1] == "/export" for c in fb.calls)

    @pytest.mark.parametrize("out,on", [
        ("Protection Status:    Protection On\r\n", True),
        ("Protection Status:    Protection Off\r\n", False),
        ("Status da Proteção:    Proteção Ativada\r\n", True),
        ("Status da Proteção:    Proteção Desativada\r\n", False),
    ])
    def test_bitlocker_parse(self, out, on):
        assert tweaks._protection_on(out) is on

    def test_unreadable_bcd_aborts_apply(self, bcd):
        fb = bcd(fail={"/enum"})
        r = tweaks.boot_tweak_set("nx", True)
        assert r["ok"] is False and fb.changes == []

    def test_texts(self):
        t = {x["id"]: x for x in tweaks.BOOT_TWEAKS}
        assert t["hpet"]["desc"] == "Remove o HPET forçado e deixa o Windows escolher o timer (restaura o padrão)."
        assert t["bootmenupolicy"]["desc"] == "Usa o menu de boot gráfico padrão do Windows 10/11."
        assert "Em alguns jogos pode render um pequeno ganho de desempenho." in t["hypervisor"]["desc"]
        assert "alguns %" not in t["hypervisor"]["desc"]


# ============================================================================
# Diversos
# ============================================================================
class TestMisc:
    def test_search_online_quotes_and_uses_explorer(self, api, monkeypatch):
        seen = []
        monkeypatch.setattr(backend.subprocess, "Popen", lambda args, **k: seen.append(args))
        monkeypatch.setattr("webbrowser.open", lambda *a, **k: pytest.fail("webbrowser usado"), raising=False)
        r = ORIGINAL_API["search_online"](api, "a&b c" + "x" * 300)
        assert r["ok"] is True
        args = seen[0]
        assert args[0] == "explorer.exe"
        assert "a%26b+c" in args[1] and " " not in args[1] and "&b" not in args[1]
        assert args[1].count("x") <= 120

    def test_run_tool_uses_absolute_system_paths(self, api, monkeypatch):
        opened = []
        monkeypatch.setattr(backend.os, "startfile", lambda p: opened.append(p))
        for tool in ("taskmgr", "services", "regedit", "ncpa"):
            assert ORIGINAL_API["run_tool"](api, tool)["ok"] is True, tool
        root = os.environ["SystemRoot"].lower()
        for p in opened:
            assert os.path.isabs(p) and p.lower().startswith(root) and os.path.isfile(p), p

    def test_trim_skips_own_family(self, monkeypatch):
        fam = backend._own_family()
        assert os.getpid() in fam
        assert {"dwm.exe", "audiodg.exe", "csrss.exe"} <= backend._TRIM_SKIP_NAMES

    def test_power_sleep_uses_setsuspendstate(self, api, monkeypatch):
        monkeypatch.setattr(backend.subprocess, "Popen", lambda *a, **k: pytest.fail("Popen usado para suspender"))
        started = []
        monkeypatch.setattr(backend.threading, "Thread",
                            lambda target=None, daemon=None: type("T", (), {"start": lambda s: started.append(target)})())
        assert ORIGINAL_API["power_action"](api, "sleep")["ok"] is True
        assert len(started) == 1  # não executamos a função (suspenderia o PC)

    def test_relaunch_text(self):
        src = open(backend.__file__, encoding="utf-8").read()
        assert "Reiniciando como administrador…" in src and "Reiniciando como administrador..." not in src

    def test_startup_remove_backs_up_before_delete(self, api, monkeypatch, tmp_path):
        monkeypatch.setenv("APPDATA", str(tmp_path))
        order = []

        class K:
            pass
        monkeypatch.setattr(backend.winreg, "OpenKey", lambda *a: K())
        monkeypatch.setattr(backend.winreg, "CloseKey", lambda k: None)
        monkeypatch.setattr(backend.winreg, "QueryValueEx", lambda k, n: (order.append("query") or (b"\x01\x02", 3)))
        monkeypatch.setattr(backend.winreg, "DeleteValue", lambda k, n: order.append("delete"))
        r = ORIGINAL_API["startup_remove"](api, "HKCU|MeuApp")
        assert r == {"ok": True, "msg": "MeuApp removido da inicialização."}
        assert order == ["query", "delete"]
        saved = json.loads((tmp_path / "SysPulse" / "startup_backup.json").read_text(encoding="utf-8"))
        assert saved[-1]["hive"] == "HKCU" and saved[-1]["name"] == "MeuApp"
        assert saved[-1]["data"] == "0102" and saved[-1]["type"] == 3
        assert saved[-1]["key"] == r"Software\Microsoft\Windows\CurrentVersion\Run"

    def test_startup_remove_aborts_without_backup(self, api, monkeypatch):
        monkeypatch.setattr(backend.winreg, "OpenKey", lambda *a: object())
        monkeypatch.setattr(backend.winreg, "CloseKey", lambda k: None)
        monkeypatch.setattr(backend.winreg, "QueryValueEx", lambda k, n: ("x", 1))
        monkeypatch.setattr(backend.winreg, "DeleteValue", lambda k, n: pytest.fail("apagou sem backup"))
        monkeypatch.setattr(backend, "_startup_backup_add", lambda e: False)
        r = ORIGINAL_API["startup_remove"](api, "HKCU|MeuApp")
        assert r["ok"] is False and "nada foi removido" in r["msg"]

    def test_tweaks_run_uses_devnull_stdin(self, monkeypatch):
        seen = {}

        def fake(cmd, **k):
            seen.update(k)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        monkeypatch.setattr(tweaks.subprocess, "run", fake)
        tweaks._run(["x"])
        assert seen["stdin"] is subprocess.DEVNULL and seen["creationflags"] & CREATE_NO_WINDOW
