# -*- coding: utf-8 -*-
"""Testes do backend.py (SysPulse).

Regra de ouro: NADA aqui altera a máquina. As chamadas reais são apenas de leitura
(system_info, overview, processes, ...). Tudo que apaga/mata/configura roda só
contra tmp_path ou contra dublês instalados com monkeypatch (ver conftest.py).
"""
import json
import os
import stat
import subprocess

import pytest

import backend
import tweaks
from conftest import ORIGINAL_API, make_junction

PROTECTED_ROOTS = [
    r"C:\\",
    r"C:\Windows",
    r"C:\Users",
    os.environ.get("USERPROFILE", r"C:\Users\x"),
    os.environ.get("LOCALAPPDATA", r"C:\Users\x\AppData\Local"),
    os.environ.get("APPDATA", r"C:\Users\x\AppData\Roaming"),
    os.environ.get("SystemRoot", r"C:\Windows"),
    os.environ.get("ProgramData", r"C:\ProgramData"),
    os.environ.get("ProgramFiles", r"C:\Program Files"),
]

CONTRACT_API_METHODS = [
    "overview", "system_info", "processes", "process_details", "kill_process", "kill_tree",
    "suspend_process", "resume_process", "set_priority", "open_location", "search_online",
    "restart_explorer", "connections", "net_interfaces", "flush_dns", "services", "service_action",
    "service_set_start", "startup_items", "startup_toggle", "startup_remove", "cleanup_scan",
    "cleanup_run", "free_memory", "clear_clipboard", "run_tool", "relaunch_as_admin", "power_action",
    "win_minimize", "win_toggle_max", "win_close", "boot_tweaks", "boot_tweak_set",
    "boot_tweaks_apply_safe", "close_browsers", "clear_print_queue",
]

CLEANUP_ICONS = {"temp", "bolt", "clock", "image", "update", "bug", "doc", "globe", "gpu", "trash"}
SERVICE_STATUSES = {"running", "stopped", "paused", "start_pending", "stop_pending",
                    "continue_pending", "pause_pending"}
SERVICE_STARTS = {"automatic", "manual", "disabled", "boot", "system"}


def _norm(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def _json_ok(obj):
    json.dumps(obj)  # levanta TypeError se não for serializável
    return True


def _assert_keys(d, keys, where=""):
    missing = set(keys) - set(d)
    assert not missing, f"{where}: chaves ausentes {sorted(missing)}"


# ============================================================================
# Forma da API (contrato)
# ============================================================================
class TestApiShape:
    def test_all_contract_methods_exist(self):
        for name in CONTRACT_API_METHODS:
            assert callable(ORIGINAL_API.get(name) or getattr(backend.Api, name, None)), name

    def test_memory_helpers_exist_but_are_not_called(self):
        # Apenas existência; executar trim_working_sets/purge_standby_list mexeria no sistema.
        from conftest import ORIGINAL_MODULE
        assert callable(ORIGINAL_MODULE["trim_working_sets"])
        assert callable(ORIGINAL_MODULE["purge_standby_list"])
        assert callable(backend.is_admin)
        assert isinstance(backend.is_admin(), bool)


class TestSystemInfo:
    def test_shape(self, api):
        info = api.system_info()
        _assert_keys(info, ["hostname", "user", "os", "arch", "cpu", "cores_physical", "cores_logical",
                            "cpu_freq_max", "ram_total", "gpus", "disks", "nics", "boot_time", "uptime",
                            "python", "is_admin"], "system_info")
        assert _json_ok(info)
        assert isinstance(info["hostname"], str) and info["hostname"]
        assert isinstance(info["cores_logical"], int) and info["cores_logical"] >= 1
        assert info["ram_total"] > 0
        assert isinstance(info["uptime"], int) and info["uptime"] >= 0
        assert isinstance(info["is_admin"], bool)
        assert isinstance(info["gpus"], list)
        for d in info["disks"]:
            _assert_keys(d, ["device", "mount", "fs", "total", "used", "free", "percent"], "disk")
            assert d["total"] >= 0 and d["used"] >= 0 and d["free"] >= 0
            assert 0 <= d["percent"] <= 100
        for n in info["nics"]:
            _assert_keys(n, ["name", "ipv4", "mac", "up", "speed"], "nic")
            assert isinstance(n["ipv4"], list)
            assert isinstance(n["up"], bool)


class TestOverview:
    def test_two_calls_shape_and_ranges(self, api):
        first = api.overview()
        second = api.overview()
        for ov in (first, second):
            _assert_keys(ov, ["t", "cpu", "mem", "disk_io", "net_io", "gpu", "disks", "counts", "battery",
                              "uptime", "is_admin"], "overview")
            _assert_keys(ov["cpu"], ["total", "per_core", "freq", "ctx", "intr"], "overview.cpu")
            _assert_keys(ov["mem"], ["total", "used", "available", "percent", "swap_total", "swap_used",
                                     "swap_percent"], "overview.mem")
            _assert_keys(ov["disk_io"], ["read", "write", "read_total", "write_total"], "overview.disk_io")
            _assert_keys(ov["net_io"], ["rx", "tx", "rx_total", "tx_total"], "overview.net_io")
            _assert_keys(ov["counts"], ["procs", "threads", "handles"], "overview.counts")
            assert _json_ok(ov)
            assert 0 <= ov["cpu"]["total"] <= 100
            assert isinstance(ov["cpu"]["per_core"], list) and len(ov["cpu"]["per_core"]) >= 1
            for c in ov["cpu"]["per_core"]:
                assert 0 <= c <= 100
            assert 0 <= ov["mem"]["percent"] <= 100
            assert ov["mem"]["total"] >= ov["mem"]["used"] >= 0
            assert ov["mem"]["available"] >= 0
            for k in ("read", "write", "read_total", "write_total"):
                assert ov["disk_io"][k] >= 0
            for k in ("rx", "tx", "rx_total", "tx_total"):
                assert ov["net_io"][k] >= 0
            assert ov["counts"]["procs"] > 0 and ov["counts"]["threads"] > 0
            assert ov["uptime"] >= 0
            assert isinstance(ov["is_admin"], bool)
            assert ov["gpu"] is None or isinstance(ov["gpu"], list)
            if ov["gpu"]:
                for g in ov["gpu"]:
                    _assert_keys(g, ["name", "util", "mem_used", "mem_total", "temp", "power", "power_limit",
                                     "fan", "clock_sm", "clock_mem"], "gpu")
            assert ov["battery"] is None or set(ov["battery"]) >= {"percent", "plugged", "secsleft"}
            for d in ov["disks"]:
                _assert_keys(d, ["mount", "total", "used", "free", "percent"], "overview.disk")
                assert 0 <= d["percent"] <= 100
        assert second["t"] >= first["t"]


class TestProcesses:
    def test_shape_and_ranges(self, api):
        procs = api.processes()
        assert isinstance(procs, list) and len(procs) > 5
        assert _json_ok(procs)
        pids = set()
        for p in procs:
            _assert_keys(p, ["pid", "ppid", "name", "cpu", "mem", "priv", "status", "user", "threads",
                             "io_r", "io_w", "started", "nice"], "process")
            assert isinstance(p["pid"], int) and p["pid"] >= 0
            assert isinstance(p["name"], str) and p["name"]
            assert 0 <= p["cpu"] <= 100, f"cpu fora de 0-100: {p}"
            assert p["mem"] >= 0 and p["priv"] >= 0
            assert p["threads"] >= 0 and p["io_r"] >= 0 and p["io_w"] >= 0 and p["started"] >= 0
            assert "\\" not in p["user"], "user deve vir sem domínio"
            pids.add(p["pid"])
        assert os.getpid() in pids

    def test_process_details_self(self, api):
        d = api.process_details(os.getpid())
        assert "error" not in d, d
        _assert_keys(d, ["pid", "name", "status", "exe", "cmdline", "cwd", "username", "created", "parent",
                         "threads", "handles", "mem", "io", "nice", "affinity", "cpu_times", "connections",
                         "open_files", "children"], "process_details")
        assert _json_ok(d)
        assert d["pid"] == os.getpid()
        assert "python" in d["name"].lower()
        _assert_keys(d["mem"], ["rss", "vms", "private", "pagefile"], "details.mem")
        _assert_keys(d["io"], ["read_bytes", "write_bytes", "read_count", "write_count"], "details.io")
        _assert_keys(d["cpu_times"], ["user", "system"], "details.cpu_times")
        assert d["mem"]["rss"] > 0
        assert isinstance(d["affinity"], list) and len(d["affinity"]) >= 1
        assert d["threads"] >= 1
        for c in d["connections"]:
            _assert_keys(c, ["type", "laddr", "raddr", "status"], "details.conn")
            assert c["type"] in ("TCP", "UDP")
        for ch in d["children"]:
            _assert_keys(ch, ["pid", "name"], "details.child")

    def test_process_details_bad_pid_returns_error(self, api):
        d = api.process_details(2 ** 22 + 1)  # PID inexistente
        assert set(d) == {"error"}
        assert isinstance(d["error"], str)


class TestNetwork:
    def test_connections(self, api):
        conns = api.connections()
        assert isinstance(conns, list)
        assert _json_ok(conns)
        for c in conns:
            _assert_keys(c, ["pid", "proc", "type", "laddr", "raddr", "status"], "connection")
            assert isinstance(c["pid"], int) and c["pid"] >= 0
            assert c["type"] in ("TCP", "UDP")
            assert c["status"] != "NONE"
            assert isinstance(c["proc"], str)

    def test_net_interfaces(self, api):
        ifs = api.net_interfaces()
        assert isinstance(ifs, list) and len(ifs) >= 1
        assert _json_ok(ifs)
        for i in ifs:
            _assert_keys(i, ["name", "rx", "tx", "up", "speed", "ip"], "iface")
            assert i["rx"] >= 0 and i["tx"] >= 0
            assert isinstance(i["up"], bool)
            assert isinstance(i["ip"], str)


class TestServices:
    def test_shape(self, api):
        svcs = api.services()
        assert isinstance(svcs, list) and len(svcs) > 10
        assert _json_ok(svcs)
        names = set()
        for s in svcs:
            _assert_keys(s, ["name", "display", "status", "start", "pid", "desc"], "service")
            assert s["status"] in SERVICE_STATUSES, s
            assert s["start"] in SERVICE_STARTS, s
            assert isinstance(s["pid"], int) and s["pid"] >= 0
            assert len(s["desc"]) <= 200
            names.add(s["name"])
        assert len(names) == len(svcs), "nomes de serviço devem ser únicos"


class TestStartup:
    def test_shape(self, api):
        items = api.startup_items()
        assert isinstance(items, list)
        assert _json_ok(items)
        ids = [i["id"] for i in items]
        assert len(ids) == len(set(ids)), "ids de inicialização devem ser únicos"
        for it in items:
            _assert_keys(it, ["id", "name", "cmd", "source", "kind", "enabled"], "startup")
            assert it["kind"] in ("registry", "folder")
            assert isinstance(it["enabled"], bool)
            tag, _, name = it["id"].partition("|")
            assert tag in ("HKCU", "HKLM", "HKLM32", "HKCUF", "HKLMF")
            assert name == it["name"]
            assert it["name"].lower() != "desktop.ini"


class TestBootTweaksReadOnly:
    def test_shape(self, api):
        bt = api.boot_tweaks()  # só lê (bcdedit /enum) e apenas quando admin
        _assert_keys(bt, ["readable", "is_admin", "items"], "boot_tweaks")
        assert _json_ok(bt)
        assert isinstance(bt["readable"], bool) and isinstance(bt["is_admin"], bool)
        assert len(bt["items"]) == len(tweaks.BOOT_TWEAKS)
        for it in bt["items"]:
            _assert_keys(it, ["id", "label", "desc", "risk", "applied", "current"], "tweak")
            assert it["risk"] in ("low", "medium", "high")
            assert it["applied"] in (True, False, None)
            if not bt["readable"]:
                assert it["applied"] is None and it["current"] == ""


# ============================================================================
# Helpers de arquivos (tudo em tmp_path)
# ============================================================================
def _mk(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class TestDirSize:
    def test_counts_nested_files(self, tmp_path):
        _mk(tmp_path / "a.bin", 10)
        _mk(tmp_path / "sub" / "b.bin", 20)
        _mk(tmp_path / "sub" / "deep" / "c.bin", 30)
        (tmp_path / "empty").mkdir()
        assert backend._dir_size(str(tmp_path)) == (60, 3)

    def test_missing_dir(self, tmp_path):
        assert backend._dir_size(str(tmp_path / "nope")) == (0, 0)

    def test_does_not_follow_junction(self, tmp_path):
        src = tmp_path / "src"
        tgt = tmp_path / "target"
        _mk(src / "a.bin", 5)
        _mk(tgt / "big.bin", 1000)
        if not make_junction(src / "jx", tgt):
            pytest.skip("mklink /J indisponível")
        assert backend._dir_size(str(src)) == (5, 1)


class TestDeleteContents:
    def test_deletes_everything_keeps_root(self, tmp_path):
        root = tmp_path / "root"
        _mk(root / "a.bin", 10)
        _mk(root / "sub" / "b.bin", 20)
        _mk(root / "sub" / "deep" / "c.bin", 30)
        (root / "emptydir").mkdir()
        ro = _mk(root / "ro.bin", 7)
        os.chmod(ro, stat.S_IREAD)  # somente leitura: deve ser removido mesmo assim
        freed, deleted, errors = backend._delete_contents(str(root), keep_root=True)
        assert (freed, deleted, errors) == (67, 4, 0)
        assert root.is_dir()
        assert list(root.iterdir()) == []

    def test_keep_root_false_removes_root(self, tmp_path):
        root = tmp_path / "root"
        _mk(root / "x.bin", 1)
        backend._delete_contents(str(root), keep_root=False)
        assert not root.exists()

    def test_missing_dir_is_noop(self, tmp_path):
        assert backend._delete_contents(str(tmp_path / "nope")) == (0, 0, 0)

    def test_file_path_is_noop(self, tmp_path):
        f = _mk(tmp_path / "f.bin", 3)
        assert backend._delete_contents(str(f)) == (0, 0, 0)
        assert f.exists()

    def test_junction_not_followed(self, tmp_path):
        root = tmp_path / "root"
        tgt = tmp_path / "target"
        _mk(root / "a.bin", 10)
        _mk(root / "sub" / "b.bin", 20)
        _mk(tgt / "victim1.bin", 100)
        _mk(tgt / "nested" / "victim2.bin", 200)
        link = root / "jx"
        if not make_junction(link, tgt):
            pytest.skip("mklink /J indisponível")
        assert (link / "victim1.bin").exists()  # junção funcional
        freed, deleted, errors = backend._delete_contents(str(root), keep_root=True)
        assert (freed, deleted, errors) == (30, 2, 0)
        assert (tgt / "victim1.bin").exists() and (tgt / "victim1.bin").stat().st_size == 100
        assert (tgt / "nested" / "victim2.bin").exists()
        assert not (root / "a.bin").exists() and not (root / "sub").exists()
        assert os.path.lexists(str(link)), "a própria junção deve ser mantida (não é conteúdo nosso)"

    def test_symlink_dir_not_followed(self, tmp_path):
        root = tmp_path / "root"
        tgt = tmp_path / "target"
        _mk(root / "a.bin", 1)
        _mk(tgt / "victim.bin", 50)
        try:
            os.symlink(str(tgt), str(root / "sl"), target_is_directory=True)
        except OSError:
            pytest.skip("symlink exige privilégio/modo desenvolvedor")
        backend._delete_contents(str(root))
        assert (tgt / "victim.bin").exists()


class TestGlobFiles:
    def test_recursive_and_ignores_dirs(self, tmp_path):
        _mk(tmp_path / "a.log", 1)
        _mk(tmp_path / "x" / "b.log", 1)
        _mk(tmp_path / "x" / "y" / "c.log", 1)
        _mk(tmp_path / "x" / "y" / "d.txt", 1)
        (tmp_path / "dir.log").mkdir()  # diretório com nome .log: deve ser ignorado
        res = backend._glob_files([str(tmp_path / "**" / "*.log")])
        names = sorted(os.path.relpath(p, tmp_path) for p in res)
        assert names == ["a.log", os.path.join("x", "b.log"), os.path.join("x", "y", "c.log")]

    def test_multiple_patterns_and_missing(self, tmp_path):
        _mk(tmp_path / "a.bin", 1)
        _mk(tmp_path / "b.tmp", 1)
        res = backend._glob_files([str(tmp_path / "*.bin"), str(tmp_path / "*.tmp"),
                                   str(tmp_path / "nope" / "*.zzz")])
        assert sorted(os.path.basename(p) for p in res) == ["a.bin", "b.tmp"]
        assert backend._glob_files([]) == []

    def test_symlinked_file_excluded(self, tmp_path):
        real = _mk(tmp_path / "real.log", 4)
        try:
            os.symlink(str(real), str(tmp_path / "link.log"))
        except OSError:
            pytest.skip("symlink exige privilégio/modo desenvolvedor")
        res = backend._glob_files([str(tmp_path / "*.log")])
        assert [os.path.basename(p) for p in res] == ["real.log"]

    def test_recursive_glob_does_not_descend_into_junction(self, tmp_path):
        src = tmp_path / "src"
        tgt = tmp_path / "target"
        _mk(src / "a.log", 1)
        _mk(tgt / "victim.log", 1)
        if not make_junction(src / "jx", tgt):
            pytest.skip("mklink /J indisponível")
        res = backend._glob_files([str(src / "**" / "*.log")])
        assert [os.path.basename(p) for p in res] == ["a.log"]


class TestDeleteFile:
    def test_deletes_and_reports_size(self, tmp_path):
        f = _mk(tmp_path / "f.bin", 123)
        assert backend._delete_file(str(f)) == (123, 1, 0)
        assert not f.exists()

    def test_missing_file(self, tmp_path):
        assert backend._delete_file(str(tmp_path / "nope.bin")) == (0, 0, 1)

    def test_directory_is_error_not_deleted(self, tmp_path):
        d = tmp_path / "d"
        d.mkdir()
        assert backend._delete_file(str(d)) == (0, 0, 1)
        assert d.exists()


# ============================================================================
# _cleanup_targets: alvos seguros
# ============================================================================
@pytest.fixture(scope="module")
def targets(api):
    return api._cleanup_targets()


class TestCleanupTargets:
    def test_items_have_required_fields_and_unique_ids(self, targets):
        assert len(targets) >= 10
        ids = [t["id"] for t in targets]
        assert len(ids) == len(set(ids))
        for t in targets:
            _assert_keys(t, ["id", "label", "desc", "paths", "admin", "icon"], t.get("id"))
            assert isinstance(t["paths"], list)
            assert isinstance(t["admin"], bool)
            assert t["icon"] in CLEANUP_ICONS
            assert t["label"] and t["desc"]

    def test_contract_ids_present(self, targets):
        ids = {t["id"] for t in targets}
        for required in ("user_temp", "win_temp", "prefetch", "recent", "recycle",
                         "inetcache", "sys_logs", "user_logs", "sw_cache", "ff_startup", "spool"):
            assert required in ids

    def test_all_paths_absolute_and_expanded(self, targets):
        for t in targets:
            for p in t["paths"] + t.get("extra_files", []) + t.get("glob_files", []):
                assert os.path.isabs(p), f"{t['id']}: caminho não absoluto {p!r}"
                assert "%" not in p, f"{t['id']}: variável não expandida em {p!r}"
                assert "~" not in p.split(os.sep)[0]

    def test_no_path_is_or_contains_a_protected_root(self, targets):
        roots = [_norm(r) for r in PROTECTED_ROOTS]
        for t in targets:
            for p in t["paths"] + t.get("extra_files", []):
                # glob_files são padrões; valida o prefixo fixo antes do primeiro curinga
                np_ = _norm(p)
                for r in roots:
                    assert np_ != r, f"{t['id']}: alvo é raiz protegida {p}"
                    assert not r.startswith(np_.rstrip("\\") + "\\"), \
                        f"{t['id']}: alvo {p} é pai da raiz protegida {r}"
            for pat in t.get("glob_files", []):
                fixed = pat.split("*")[0]
                fixed = os.path.dirname(fixed) if not fixed.endswith(("\\", "/")) else fixed
                nf = _norm(fixed)
                for r in roots:
                    assert nf != r and not r.startswith(nf.rstrip("\\") + "\\"), \
                        f"{t['id']}: glob {pat} ancorado em/acima de raiz protegida {r}"

    def test_specials_have_no_paths(self, targets):
        for t in targets:
            if t.get("special"):
                assert t["special"] in ("recycle", "spool")
                assert t["paths"] == []

    def test_file_targets_point_to_files_not_dirs(self, targets):
        for t in targets:
            if t.get("files"):
                for p in t["paths"]:
                    assert not os.path.isdir(p), f"{t['id']}: 'files' aponta para diretório {p}"


class TestCleanupScan:
    def test_shape(self, api):
        res = api.cleanup_scan()
        _assert_keys(res, ["items", "is_admin"], "cleanup_scan")
        assert _json_ok(res)
        assert isinstance(res["is_admin"], bool)
        ids = [i["id"] for i in res["items"]]
        assert len(ids) == len(set(ids))
        for it in res["items"]:
            _assert_keys(it, ["id", "label", "desc", "admin", "icon", "size", "files", "paths"], it.get("id"))
            assert it["icon"] in CLEANUP_ICONS
            assert isinstance(it["size"], int) and it["size"] >= 0
            assert isinstance(it["files"], int) and it["files"] >= 0
            assert isinstance(it["paths"], list) and len(it["paths"]) <= 6
            if it["size"] > 0:
                assert it["files"] > 0


# ============================================================================
# cleanup_run com alvos falsos (nunca toca nos alvos reais)
# ============================================================================
class TestCleanupRun:
    @pytest.fixture
    def fake(self, api, tmp_path, monkeypatch):
        d = tmp_path / "fakedir"
        _mk(d / "a.bin", 100)
        _mk(d / "sub" / "b.bin", 50)
        f1 = _mk(tmp_path / "thumb1.db", 10)
        f2 = _mk(tmp_path / "thumb2.db", 20)
        _mk(tmp_path / "logs" / "x.log", 7)
        _mk(tmp_path / "logs" / "deep" / "y.log", 8)
        extra = _mk(tmp_path / "MEMORY.DMP", 1000)
        spool = tmp_path / "spool"
        _mk(spool / "job.SPL", 33)
        targets = [
            {"id": "fake_dir", "label": "Pasta", "desc": "", "paths": [str(d)], "admin": False, "icon": "temp"},
            {"id": "fake_files", "label": "Arquivos", "desc": "", "paths": [str(f1), str(f2)], "admin": False,
             "icon": "image", "files": True},
            {"id": "fake_glob", "label": "Glob", "desc": "", "paths": [], "admin": False, "icon": "doc",
             "glob_files": [str(tmp_path / "logs" / "**" / "*.log")],
             "extra_files": [str(extra), str(tmp_path / "missing.dmp")]},
            {"id": "fake_recycle", "label": "Lixeira", "desc": "", "paths": [], "admin": False, "icon": "trash",
             "special": "recycle"},
            {"id": "fake_spool", "label": "Spool", "desc": "", "paths": [], "admin": True, "icon": "doc",
             "special": "spool"},
        ]
        monkeypatch.setattr(api, "_cleanup_targets", lambda: targets)
        monkeypatch.setattr(backend.tweaks, "SPOOL_DIR", str(spool))
        return {"dir": d, "f1": f1, "f2": f2, "extra": extra, "spool": spool, "tmp": tmp_path}

    def test_directory_target(self, api, fake):
        r = api.cleanup_run(["fake_dir"])
        assert r["total"] == 150
        assert r["results"] == [{"id": "fake_dir", "label": "Pasta", "freed": 150, "deleted": 2, "errors": 0}]
        assert fake["dir"].is_dir() and list(fake["dir"].iterdir()) == []

    def test_files_target(self, api, fake):
        r = api.cleanup_run(["fake_files"])
        assert r["results"][0]["freed"] == 30 and r["results"][0]["deleted"] == 2 and r["results"][0]["errors"] == 0
        assert not fake["f1"].exists() and not fake["f2"].exists()

    def test_glob_and_extra_files(self, api, fake):
        r = api.cleanup_run(["fake_glob"])
        res = r["results"][0]
        assert res["freed"] == 7 + 8 + 1000
        assert res["deleted"] == 3
        assert res["errors"] == 0  # extra inexistente é ignorado silenciosamente
        assert not fake["extra"].exists()
        assert not (fake["tmp"] / "logs" / "x.log").exists()

    def test_unknown_ids_ignored_and_total_sums(self, api, fake):
        r = api.cleanup_run(["nao_existe", "fake_files", "fake_dir", "user_temp"])
        # 'user_temp' NÃO está nos alvos falsos → ignorado (e o %TEMP% real fica intacto)
        assert [x["id"] for x in r["results"]] == ["fake_files", "fake_dir"]
        assert r["total"] == 30 + 150 == sum(x["freed"] for x in r["results"])

    def test_empty_ids(self, api, fake):
        assert api.cleanup_run([]) == {"results": [], "total": 0}

    def test_recycle_dispatch_ok(self, api, fake, monkeypatch):
        calls = []
        monkeypatch.setattr(backend, "recycle_bin_info", lambda: (4096, 3))
        monkeypatch.setattr(backend, "empty_recycle_bin", lambda: calls.append("empty") or True)
        r = api.cleanup_run(["fake_recycle"])
        assert calls == ["empty"]
        assert r["results"][0] == {"id": "fake_recycle", "label": "Lixeira", "freed": 4096, "deleted": 3, "errors": 0}
        assert r["total"] == 4096

    def test_recycle_dispatch_failure(self, api, fake, monkeypatch):
        monkeypatch.setattr(backend, "recycle_bin_info", lambda: (4096, 3))
        monkeypatch.setattr(backend, "empty_recycle_bin", lambda: False)
        r = api.cleanup_run(["fake_recycle"])
        assert r["results"][0]["freed"] == 0 and r["results"][0]["deleted"] == 0 and r["results"][0]["errors"] == 1
        assert r["total"] == 0

    def test_spool_dispatch_ok(self, api, fake, monkeypatch):
        calls = []
        monkeypatch.setattr(backend.tweaks, "clear_print_queue",
                            lambda: calls.append("clear") or {"ok": True, "msg": "x", "deleted": 1})
        r = api.cleanup_run(["fake_spool"])
        assert calls == ["clear"]
        assert r["results"][0] == {"id": "fake_spool", "label": "Spool", "freed": 33, "deleted": 1, "errors": 0}
        assert (fake["spool"] / "job.SPL").exists()  # o dublê não apagou; só o tamanho foi medido

    def test_spool_dispatch_failure(self, api, fake, monkeypatch):
        monkeypatch.setattr(backend.tweaks, "clear_print_queue", lambda: {"ok": False, "msg": "sem admin"})
        r = api.cleanup_run(["fake_spool"])
        assert r["results"][0]["errors"] == 1 and r["results"][0]["freed"] == 0


# ============================================================================
# Wrappers da Api para tweaks (dispatch, sem tocar no sistema)
# ============================================================================
class TestApiTweakWrappers:
    def test_boot_tweak_set_requires_admin(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: False)
        called = []
        monkeypatch.setattr(backend.tweaks, "boot_tweak_set", lambda *a: called.append(a))
        r = ORIGINAL_API["boot_tweak_set"](api, "nx", True)
        assert r["ok"] is False and "administrador" in r["msg"].lower()
        assert called == []

    def test_boot_tweak_set_dispatches_with_bool(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: True)
        called = []
        monkeypatch.setattr(backend.tweaks, "boot_tweak_set",
                            lambda tid, en: called.append((tid, en)) or {"ok": True, "msg": "ok"})
        r = ORIGINAL_API["boot_tweak_set"](api, "dynamictick", 1)
        assert r == {"ok": True, "msg": "ok"}
        assert called == [("dynamictick", True)]
        assert isinstance(called[0][1], bool)

    def test_apply_safe_only_low_risk(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: True)
        called = []
        monkeypatch.setattr(backend.tweaks, "boot_tweak_set",
                            lambda tid, en: called.append((tid, en)) or {"ok": True, "msg": "ok"})
        r = ORIGINAL_API["boot_tweaks_apply_safe"](api)
        low = [t["id"] for t in tweaks.BOOT_TWEAKS if t["risk"] == "low"]
        assert called == [(i, True) for i in low]
        assert r["ok"] is True and str(len(low)) in r["msg"]
        for t in tweaks.BOOT_TWEAKS:
            if t["risk"] != "low":
                assert (t["id"], True) not in called

    def test_apply_safe_reports_failures(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: True)
        monkeypatch.setattr(backend.tweaks, "boot_tweak_set",
                            lambda tid, en: {"ok": tid != "hpet", "msg": "x"})
        r = ORIGINAL_API["boot_tweaks_apply_safe"](api)
        assert r["ok"] is False
        hpet_label = next(t["label"] for t in tweaks.BOOT_TWEAKS if t["id"] == "hpet")
        assert hpet_label in r["msg"]

    def test_apply_safe_requires_admin(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: False)
        monkeypatch.setattr(backend.tweaks, "boot_tweak_set", lambda *a: pytest.fail("não devia chamar"))
        assert ORIGINAL_API["boot_tweaks_apply_safe"](api)["ok"] is False

    def test_clear_print_queue_requires_admin(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: False)
        monkeypatch.setattr(backend.tweaks, "clear_print_queue", lambda: pytest.fail("não devia chamar"))
        r = ORIGINAL_API["clear_print_queue"](api)
        assert r["ok"] is False

    def test_clear_print_queue_dispatch(self, api, monkeypatch):
        monkeypatch.setattr(backend, "is_admin", lambda: True)
        monkeypatch.setattr(backend.tweaks, "clear_print_queue", lambda: {"ok": True, "msg": "m", "deleted": 2})
        assert ORIGINAL_API["clear_print_queue"](api) == {"ok": True, "msg": "m", "deleted": 2}

    def test_close_browsers_dispatch(self, api, monkeypatch):
        monkeypatch.setattr(backend.tweaks, "close_browsers", lambda: {"ok": True, "msg": "m", "closed": 0})
        assert ORIGINAL_API["close_browsers"](api) == {"ok": True, "msg": "m", "closed": 0}

    def test_run_tool_and_power_reject_unknown_without_side_effects(self, api, monkeypatch):
        monkeypatch.setattr(backend.os, "startfile", lambda *a, **k: pytest.fail("startfile chamado"))
        monkeypatch.setattr(backend.subprocess, "Popen", lambda *a, **k: pytest.fail("Popen chamado"))
        assert ORIGINAL_API["run_tool"](api, "format_c")["ok"] is False
        assert ORIGINAL_API["power_action"](api, "explode")["ok"] is False
        assert ORIGINAL_API["service_set_start"](api, "Spooler", "turbo")["ok"] is False


# ============================================================================
# Limpeza: espaço real ocupado, Otimização de Entrega e itens pulados
# ============================================================================
def _mk_sparse(path, logical):
    """Arquivo esparso: tamanho lógico grande, quase nada ocupado (como os downloads do DoSvc)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    r = subprocess.run(["fsutil", "sparse", "setflag", str(path)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("arquivo esparso indisponível")
    with open(path, "r+b") as f:
        f.write(b"x" * 4096)
        f.truncate(logical)
    return path


class TestRealDiskUsage:
    def test_sparse_file_counts_only_used_space(self, tmp_path):
        _mk_sparse(tmp_path / "d" / "big.bin", 300 * 1024 * 1024)
        size, files = backend._dir_size(str(tmp_path / "d"))
        assert files == 1 and 0 < size < 10 * 1024 * 1024

    def test_freed_uses_real_space(self, tmp_path):
        _mk_sparse(tmp_path / "d" / "big.bin", 300 * 1024 * 1024)
        freed, deleted, errors = backend._delete_contents(str(tmp_path / "d"))
        assert (deleted, errors) == (1, 0) and 0 < freed < 10 * 1024 * 1024


class TestDeliveryOptimization:
    @pytest.fixture
    def cache(self, api, tmp_path, monkeypatch):
        d = tmp_path / "Cache"
        _mk(d / "a.bin", 100)
        _mk(d / "b.bin", 50)
        monkeypatch.setattr(api, "_cleanup_targets", lambda: [
            {"id": "do_cache", "label": "DO", "desc": "", "paths": [str(d)], "admin": True, "icon": "update",
             "delivery": True}])
        return d

    def test_real_target_uses_windows_command(self, api):
        t = {x["id"]: x for x in api._cleanup_targets()}["do_cache"]
        assert t["delivery"] is True

    def test_measures_what_windows_freed(self, api, cache, monkeypatch):
        monkeypatch.setattr(backend, "clear_delivery_optimization", lambda: (cache / "a.bin").unlink() or True)
        res = api.cleanup_run(["do_cache"])["results"][0]
        assert (res["freed"], res["deleted"], res["errors"]) == (100, 1, 1)
        assert (cache / "b.bin").exists(), "o que o Windows manteve não é apagado por fora"

    def test_falls_back_to_direct_delete(self, api, cache, monkeypatch):
        monkeypatch.setattr(backend, "clear_delivery_optimization", lambda: False)
        res = api.cleanup_run(["do_cache"])["results"][0]
        assert (res["freed"], res["deleted"], res["errors"]) == (150, 2, 0)


def test_scan_marks_categories_blocked_by_open_browser(api, tmp_path, monkeypatch):
    mk = lambda i: {"id": i, "label": i, "desc": "", "paths": [str(tmp_path)], "admin": False, "icon": "globe"}
    monkeypatch.setattr(api, "_cleanup_targets", lambda: [mk("browsers"), mk("ff_startup"), mk("user_temp")])
    monkeypatch.setattr(backend.Api, "_running_browsers", staticmethod(lambda: {"chrome.exe"}))
    got = {i["id"]: i["blocked"] for i in api.cleanup_scan()["items"]}
    assert "feche o navegador" in got["browsers"] and got["ff_startup"] is None and got["user_temp"] is None
    monkeypatch.setattr(backend.Api, "_running_browsers", staticmethod(lambda: set()))
    assert all(i["blocked"] is None for i in api.cleanup_scan()["items"])
