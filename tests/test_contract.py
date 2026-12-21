# -*- coding: utf-8 -*-
"""Testes de contrato entre a UI (ui/*.js, index.html) e o backend (backend.Api).

1. Todo método chamado pela UI existe na Api e é exposto ao pywebview; a varredura
   recursiva do pywebview (webview.util.inject_pywebview/get_functions) termina rápido
   e só encontra métodos da Api (regressão do travamento "Não respondendo" ao abrir).
2. Métodos só-leitura devolvem o formato do CONTRACT.md (chaves e tipos), serializável em JSON.
3. Toda ação do advisor {page, call} aponta para uma página de navegação e um método existentes.

Nada aqui altera a máquina: só métodos de leitura são chamados e a fixture autouse do
conftest continua bloqueando os destrutivos.
"""
import ast
import inspect
import json
import os
import re
import time

import psutil
import pytest

import backend

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")


def _register_slow_marker():
    """Registra o marcador `slow` (não há pytest.ini; não mexemos no conftest)."""
    cfg = getattr(pytest.mark, "_config", None)
    if cfg is None:
        return
    try:
        if not any(str(m).startswith("slow") for m in cfg.getini("markers")):
            cfg.addinivalue_line("markers", "slow: testes de contrato que chamam PowerShell/WMI (~0,5-1,5 s)")
    except Exception:
        pass


_register_slow_marker()
slow = pytest.mark.slow


def _read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


APP_JS = _read(UI, "app.js")
EXTRAS_JS = _read(UI, "extras.js")
ADVISOR_JS = _read(UI, "advisor.js")
ADVANCED_JS = _read(UI, "advanced.js")
INDEX_HTML = _read(UI, "index.html")
CONTRACT_MD = _read(ROOT, "CONTRACT.md")
ADVISOR_PY = _read(ROOT, "advisor.py")

# Assinaturas originais, capturadas na importação (antes da fixture autouse do conftest
# trocar os métodos perigosos por stubs `fn(*a, **k)`).
PUBLIC_METHODS = sorted(n for n in dir(backend.Api)
                        if not n.startswith("_") and callable(getattr(backend.Api, n)))
SIGS = {n: inspect.signature(getattr(backend.Api, n)) for n in PUBLIC_METHODS}

NUM = (int, float)


# ----------------------------------------------------------------------------
# utilidades de parsing do JS
# ----------------------------------------------------------------------------
def _js_call_args(src, start):
    """A partir do índice logo após '(' devolve a lista de argumentos de nível superior
    (texto bruto). Entende strings '', "", `` e aninhamento ()[]{}; suficiente para o nosso JS."""
    depth, i, cur, args = 0, start, [], []
    closers = {"(": ")", "[": "]", "{": "}"}
    while i < len(src):
        c = src[i]
        if c in "'\"`":
            j = i + 1
            while j < len(src) and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            cur.append(src[i:j + 1])
            i = j + 1
            continue
        if c in closers:
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        args.append(tail)
    return args


def _calls(src, pattern):
    """[(método, [args])] para cada ocorrência de `pattern` (grupo 1 = método; o match termina
    logo após o primeiro argumento/parêntese de abertura conforme o padrão)."""
    out = []
    for m in re.finditer(pattern, src):
        out.append((m.group(1), _js_call_args(src, m.end())))
    return out


def app_js_methods():
    m = re.search(r"const METHODS\s*=\s*\[(.*?)\];", APP_JS, re.S)
    assert m, "lista METHODS não encontrada em ui/app.js"
    return re.findall(r"'([a-z_][a-z0-9_]*)'", m.group(1))


def app_js_api_calls():
    # api.nome(  — o match termina depois do '('
    return _calls(APP_JS, r"\bapi\.([a-z_][a-z0-9_]*)\(")


def module_js_calls():
    """call('nome', ...) em extras.js / advisor.js / advanced.js → [(arquivo, nome, n_args_extra)]."""
    out = []
    for fname, src in (("extras.js", EXTRAS_JS), ("advisor.js", ADVISOR_JS), ("advanced.js", ADVANCED_JS)):
        for name, args in _calls(src, r"\bcall\(\s*'([a-z_][a-z0-9_]*)'"):
            # args[0] é o que sobra depois do nome (vazio); os demais são os argumentos reais
            rest = args[1:] if args and args[0] == "" else args
            out.append((fname, name, rest))
    return out


def ui_called_methods():
    names = set(app_js_methods()) | {n for n, _ in app_js_api_calls()}
    names |= {n for _, n, _ in module_js_calls()}
    return names


def nav_pages():
    """(ids de botões de navegação, ids de seções .page) do index.html + abas injetadas."""
    nav = set(re.findall(r'<button\s+class="nav-item[^"]*"\s+data-page="([a-z]+)"', INDEX_HTML))
    sec = set(re.findall(r'<section\s+class="page[^"]*"\s+data-page="([a-z]+)"', INDEX_HTML))
    # extras.js: mk('temps', ...) cria o botão; sN.dataset.page = 'temps' cria a seção
    nav |= set(re.findall(r"\bmk\(\s*'([a-z]+)'", EXTRAS_JS))
    sec |= set(re.findall(r"\.dataset\.page\s*=\s*'([a-z]+)'", EXTRAS_JS))
    # advisor.js / advanced.js: const PAGE = '...' usado para botão e seção
    for src in (ADVISOR_JS, ADVANCED_JS):
        m = re.search(r"const PAGE\s*=\s*'([a-z]+)'", src)
        assert m, "const PAGE não encontrado"
        nav.add(m.group(1))
        sec.add(m.group(1))
    return nav, sec


def pywebview_walk(obj):
    """Réplica fiel de webview.util.inject_pywebview.get_functions (pywebview 5/6):
    dir(obj), pula '_', expõe métodos/funções e entra recursivamente em classes e
    objetos não chamáveis que tenham __module__."""
    exposed = []
    visited = []

    def get_args(func):
        return list(inspect.getfullargspec(func).args)

    def get_functions(o, base_name="", functions=None):
        if id(o) in exposed:
            return functions
        exposed.append(id(o))
        visited.append(base_name)
        if functions is None:
            functions = {}
        for name in dir(o):
            try:
                full_name = f"{base_name}.{name}" if base_name else name
                if name.startswith("_"):
                    continue
                attr = getattr(o, name)
                if not getattr(attr, "_serializable", True):
                    continue
                if inspect.ismethod(attr) or inspect.isfunction(attr):
                    functions[full_name] = get_args(attr)[1:]
                elif inspect.isclass(attr) or (isinstance(attr, object) and not callable(attr)
                                               and hasattr(attr, "__module__")):
                    get_functions(attr, full_name, functions)
            except Exception:
                continue
        return functions

    return get_functions(obj), visited


def _assert_json(v):
    """O pywebview faz json.dumps(resultado) sem `default`: tem que serializar."""
    json.dumps(v)


def _keys(d, keys, where):
    assert isinstance(d, dict), f"{where}: esperado dict, veio {type(d).__name__}"
    missing = set(keys) - set(d)
    assert not missing, f"{where}: faltam chaves {sorted(missing)}"


def _num(v, where, nullable=False):
    if nullable and v is None:
        return
    assert isinstance(v, NUM) and not isinstance(v, bool), f"{where}: esperado número, veio {v!r}"


# ============================================================================
# 1. Métodos chamados pela UI × backend.Api
# ============================================================================
class TestUiMethodsExist:
    def test_parsers_found_calls(self):
        """Sanidade: os parsers acharam as chamadas (se o JS mudar de formato, falha aqui)."""
        assert len(app_js_methods()) >= 30
        assert len(app_js_api_calls()) >= 30
        files = {f for f, _, _ in module_js_calls()}
        assert files == {"extras.js", "advisor.js", "advanced.js"}

    def test_every_ui_method_exists_on_api(self, api):
        exposed = set(dir(api))
        missing = sorted(ui_called_methods() - exposed)
        assert not missing, f"UI chama métodos que não existem/não são expostos na Api: {missing}"

    def test_app_js_api_calls_are_declared_in_methods(self):
        """Em app.js `api` só tem as chaves de METHODS; api.x( fora da lista seria undefined no JS."""
        declared = set(app_js_methods())
        undeclared = sorted({n for n, _ in app_js_api_calls()} - declared)
        assert not undeclared, f"app.js chama api.x() sem declarar em METHODS: {undeclared}"

    def test_contract_methods_exist(self, api):
        names = set(re.findall(r"`([a-z][a-z0-9_]*)\(", CONTRACT_MD))
        assert len(names) > 50
        missing = sorted(names - set(dir(api)))
        assert not missing, f"métodos do CONTRACT.md ausentes na Api: {missing}"

    def test_ui_call_arity_matches_signature(self):
        """Nº de argumentos passados pela UI é aceito pela assinatura Python
        (o pywebview chama func(*args); sobra/falta vira TypeError e a UI fica sem resposta)."""
        problems = []
        calls = [("app.js", n, a) for n, a in app_js_api_calls()] + module_js_calls()
        for fname, name, args in calls:
            if name not in SIGS or any(a.startswith("...") for a in args):
                continue
            try:
                SIGS[name].bind(None, *([None] * len(args)))
            except TypeError as e:
                problems.append(f"{fname}: {name}({', '.join(args)}) → {e}")
        assert not problems, "\n".join(problems)

    def test_dir_has_only_callable_public_methods(self, api):
        names = dir(api)
        assert names == sorted(names)
        assert set(names) == set(PUBLIC_METHODS)
        for n in names:
            assert not n.startswith("_"), n
            attr = getattr(api, n)
            assert callable(attr), f"dir(api) expõe atributo não chamável: {n}"
            assert inspect.ismethod(attr), f"dir(api) expõe algo que não é método: {n} ({type(attr).__name__})"
        # atributos de instância públicos que o pywebview NÃO pode percorrer
        for hidden in ("window", "gpu", "sensor_hub", "bench", "advisor"):
            assert hidden not in names, hidden

    def test_pywebview_walk_is_fast_and_flat(self, api):
        t = time.perf_counter()
        functions, visited = pywebview_walk(api)
        dt = time.perf_counter() - t
        assert dt < 0.5, f"varredura do pywebview levou {dt:.2f} s (regressão do travamento ao abrir)"
        assert visited == [""], f"a varredura entrou em sub-objetos: {visited[1:][:10]}"
        assert all("." not in n for n in functions), sorted(n for n in functions if "." in n)[:10]
        assert set(functions) == set(PUBLIC_METHODS)
        assert ui_called_methods() <= set(functions)
        # parâmetros que o pywebview anuncia para o JS batem com a assinatura (sem self)
        assert functions["process_details"] == ["pid"]
        assert functions["overview"] == []


# ============================================================================
# 2. Formatos de retorno dos métodos só-leitura (máquina real, sem elevar)
# ============================================================================
class TestReadOnlyShapes:
    def test_overview(self, api):
        r = api.overview()
        _assert_json(r)
        _keys(r, ["t", "cpu", "mem", "disk_io", "net_io", "gpu", "disks", "counts", "battery", "uptime",
                  "is_admin"], "overview")
        _keys(r["cpu"], ["total", "per_core", "freq", "ctx", "intr"], "overview.cpu")
        assert isinstance(r["cpu"]["per_core"], list) and len(r["cpu"]["per_core"]) == psutil.cpu_count()
        _num(r["cpu"]["total"], "cpu.total")
        assert 0 <= r["cpu"]["total"] <= 100
        _keys(r["mem"], ["total", "used", "available", "percent", "swap_total", "swap_used", "swap_percent"],
              "overview.mem")
        _keys(r["disk_io"], ["read", "write", "read_total", "write_total"], "overview.disk_io")
        _keys(r["net_io"], ["rx", "tx", "rx_total", "tx_total"], "overview.net_io")
        assert r["gpu"] is None or isinstance(r["gpu"], list)
        for g in r["gpu"] or []:
            _keys(g, ["name", "util", "mem_used", "mem_total", "temp", "power", "power_limit", "fan", "clock_sm",
                      "clock_mem"], "overview.gpu[]")
        assert r["disks"], "nenhum disco"
        for d in r["disks"]:
            _keys(d, ["mount", "total", "used", "free", "percent"], "overview.disks[]")
        _keys(r["counts"], ["procs", "threads", "handles"], "overview.counts")
        assert r["battery"] is None or set(r["battery"]) >= {"percent", "plugged", "secsleft"}
        _num(r["uptime"], "uptime")
        assert isinstance(r["is_admin"], bool)

    def test_system_info(self, api):
        r = api.system_info()
        _assert_json(r)
        _keys(r, ["hostname", "user", "os", "arch", "cpu", "cores_physical", "cores_logical", "cpu_freq_max",
                  "ram_total", "gpus", "disks", "nics", "boot_time", "uptime", "python", "is_admin"], "system_info")
        assert isinstance(r["gpus"], list)
        for d in r["disks"]:
            _keys(d, ["device", "mount", "fs", "total", "used", "free", "percent"], "system_info.disks[]")
        for n in r["nics"]:
            _keys(n, ["name", "ipv4", "mac", "up", "speed"], "system_info.nics[]")
            assert isinstance(n["ipv4"], list)
        assert isinstance(r["is_admin"], bool)

    def test_processes(self, api):
        rows = api.processes()
        _assert_json(rows)
        assert isinstance(rows, list) and len(rows) > 10
        base = ["pid", "ppid", "name", "cpu", "mem", "priv", "status", "user", "threads", "io_r", "io_w",
                "started", "nice"]
        meta = ["path", "dir", "desc", "company", "icon", "origin", "publisher"]
        origins = {"kernel", "windows", "microsoft", "signed", "unsigned", "invalid", "unknown", "pending"}
        for p in rows:
            _keys(p, base + meta, f"processes[pid={p.get('pid')}]")
            assert isinstance(p["pid"], int)
            _num(p["cpu"], "cpu")
            assert 0 <= p["cpu"] <= 100.0001, p
            for k in meta:
                assert isinstance(p[k], str), (k, p[k])
            assert p["origin"] in origins, p["origin"]
        assert os.getpid() in {p["pid"] for p in rows}

    def test_process_details_own_pid(self, api):
        r = api.process_details(os.getpid())
        _assert_json(r)
        assert "error" not in r, r.get("error")
        _keys(r, ["pid", "name", "status", "exe", "cmdline", "cwd", "username", "created", "parent", "threads",
                  "handles", "mem", "io", "nice", "affinity", "cpu_times", "connections", "open_files", "children",
                  # ADENDO 3
                  "desc", "company", "product", "version", "publisher", "origin", "sig_status"], "process_details")
        assert r["pid"] == os.getpid()
        _keys(r["mem"], ["rss", "vms", "private", "pagefile"], "process_details.mem")
        _keys(r["io"], ["read_bytes", "write_bytes", "read_count", "write_count"], "process_details.io")
        _keys(r["cpu_times"], ["user", "system"], "process_details.cpu_times")
        for k in ("affinity", "connections", "open_files", "children"):
            assert isinstance(r[k], list), k
        for c in r["connections"]:
            _keys(c, ["type", "laddr", "raddr", "status"], "process_details.connections[]")
        for c in r["children"]:
            _keys(c, ["pid", "name"], "process_details.children[]")

    def test_process_details_bad_pid(self, api):
        r = api.process_details(2 ** 31 - 2)
        _assert_json(r)
        assert isinstance(r, dict) and isinstance(r.get("error"), str)

    def test_sensors_and_history(self, api):
        deadline = time.time() + 3.0
        r = api.sensors()
        while not r.get("sensors") and time.time() < deadline:  # o hub amostra em segundo plano
            time.sleep(0.25)
            r = api.sensors()
        _assert_json(r)
        _keys(r, ["interval", "cpu_temp_available", "sources", "sensors", "alerts"], "sensors")
        _num(r["interval"], "interval")
        assert isinstance(r["cpu_temp_available"], bool)
        src_ids = {"nvidia-smi", "storage", "lhm", "lhm-wmi", "acpi", "pdh"}
        for s in r["sources"]:
            _keys(s, ["id", "ok", "msg"], "sensors.sources[]")
            assert s["id"] in src_ids, s["id"]
            assert isinstance(s["ok"], bool)
        hws = {"cpu", "gpu", "disk", "board", "memory"}
        kinds = {"temp", "fan", "power", "load", "clock", "voltage", "data"}
        units = {"°C", "RPM", "W", "%", "MHz", "V", "MB"}
        for s in r["sensors"]:
            _keys(s, ["id", "hw", "hw_name", "kind", "name", "value", "unit", "min", "max", "avg", "warn", "crit",
                      "level"], f"sensors.sensors[{s.get('id')}]")
            assert s["hw"] in hws, s
            assert s["kind"] in kinds, s
            assert s["unit"] in units, s
            assert s["level"] in {"ok", "warn", "crit"}, s
            _num(s["value"], s["id"], nullable=True)
        for a in r["alerts"]:
            _keys(a, ["id", "name", "value", "level", "since"], "sensors.alerts[]")

        ids = [s["id"] for s in r["sensors"][:3]]
        h = api.sensor_history(ids, 60)
        _assert_json(h)
        _keys(h, ["t", "series"], "sensor_history")
        assert isinstance(h["t"], list) and isinstance(h["series"], dict)
        for sid, vals in h["series"].items():
            assert len(vals) == len(h["t"]), sid

    def test_lhm_status(self, api):
        r = api.lhm_status()
        _assert_json(r)
        _keys(r, ["available", "dll", "msg"], "lhm_status")
        assert isinstance(r["available"], bool)
        assert r["dll"] is None or isinstance(r["dll"], str)
        assert isinstance(r["msg"], str)

    def test_bench_list(self, api):
        r = api.bench_list()
        _assert_json(r)
        assert {b["id"] for b in r} == {"cpu_single", "cpu_multi", "ram_bw", "disk_seq", "disk_rand", "gpu_webgl",
                                        "suite"}
        for b in r:
            _keys(b, ["id", "name", "desc", "kind", "est_s", "needs"], f"bench_list[{b.get('id')}]")
            assert b["kind"] in {"cpu", "ram", "disk", "gpu", "suite"}
            assert isinstance(b["needs"], list)

    def test_bench_status(self, api):
        r = api.bench_status()
        _assert_json(r)
        _keys(r, ["running", "id", "step", "phase", "progress", "eta_s", "live", "result", "error"], "bench_status")
        assert isinstance(r["running"], bool)
        assert isinstance(r["live"], dict)
        _num(r["progress"], "progress")
        assert 0 <= r["progress"] <= 1

    def test_stress_status(self, api):
        r = api.stress_status()
        _assert_json(r)
        _keys(r, ["running", "elapsed_s", "remaining_s", "threads", "targets", "stopped_reason"], "stress_status")
        assert isinstance(r["running"], bool)
        assert isinstance(r["targets"], list)

    def test_disk_drives(self, api):
        r = api.disk_drives()
        _assert_json(r)
        assert r, "nenhuma unidade"
        for d in r:
            _keys(d, ["mount", "label", "fs", "free", "total", "media"], "disk_drives[]")
            assert d["media"] in {"SSD", "HDD", "?"}

    def test_advisor_status(self, api):
        import advisor
        r = api.advisor_status()
        _assert_json(r)
        _keys(r, ["running", "progress", "phase", "started", "finished", "score", "grade", "summary", "categories",
                  "items", "counts", "error"], "advisor_status")
        _keys(r["counts"], ["critical", "warning", "info", "ok"], "advisor_status.counts")
        # o formato de reserva (sem Advisor) não pode ter chaves que o Advisor real não tem
        real = advisor.Advisor(api, delay=0).status()  # não inicia a thread
        assert set(r) <= set(real), sorted(set(r) - set(real))
        assert set(r["counts"]) == set(real["counts"])

    @slow
    def test_adv_catalog(self, api):
        r = api.adv_catalog()
        _assert_json(r)
        _keys(r, ["admin", "restore", "groups"], "adv_catalog")
        _keys(r["restore"], ["enabled", "last"], "adv_catalog.restore")
        assert [g["id"] for g in r["groups"]] == ["energia", "gpu", "latencia", "rede", "privacidade", "apps",
                                                  "armazenamento", "memoria", "visual"]
        item_keys = ["id", "name", "desc", "why", "risk", "reboot", "admin", "available", "state", "current",
                     "recommended", "backup", "note"]
        ids = []
        for g in r["groups"]:
            _keys(g, ["id", "name", "icon", "desc", "items"], f"adv_catalog.groups[{g.get('id')}]")
            for it in g["items"]:
                where = f"adv_catalog.{g['id']}.{it.get('id')}"
                _keys(it, item_keys, where)
                ids.append(it["id"])
                assert it["risk"] in {"low", "medium", "high"}, where
                assert it["state"] in {"on", "off", "partial", "unknown"}, where
                for k in ("reboot", "admin", "available", "recommended", "backup"):
                    assert isinstance(it[k], bool), (where, k)
                assert isinstance(it["current"], str), where
                assert it["note"] is None or isinstance(it["note"], str), where
        assert len(ids) == len(set(ids)), "ids de ajuste duplicados"
        assert {"timer_res", "timer_global"} <= set(ids)

    @slow
    def test_adv_diagnostics(self, api):
        r = api.adv_diagnostics()
        _assert_json(r)
        _keys(r, ["dpc_pct", "isr_pct", "dpc_rate", "isr_rate", "hard_faults_s", "ctx_switch_s", "timer",
                  "power_plan", "hags", "game_mode", "mem_compression", "trim", "pagefile", "msi"], "adv_diagnostics")
        _keys(r["timer"], ["current_ms", "min_ms", "max_ms", "held"], "adv_diagnostics.timer")
        assert isinstance(r["timer"]["held"], bool)
        _keys(r["power_plan"], ["name", "guid"], "adv_diagnostics.power_plan")
        for k in ("hags", "game_mode", "mem_compression", "trim"):
            assert r[k] is None or isinstance(r[k], bool), k
        assert isinstance(r["pagefile"], str)
        for m in r["msi"]:
            _keys(m, ["name", "cls", "instance", "msi", "limit"], "adv_diagnostics.msi[]")
            assert m["msi"] is None or isinstance(m["msi"], bool)

    @slow
    def test_adv_appx_list(self, api):
        r = api.adv_appx_list()
        _assert_json(r)
        assert isinstance(r, list) and r
        for a in r:
            _keys(a, ["id", "name", "package", "installed", "desc"], f"adv_appx_list[{a.get('id')}]")
            assert isinstance(a["installed"], bool)
        forbidden = ("WindowsStore", "WindowsCalculator", "Windows.Photos", "WindowsTerminal")
        assert not [a["package"] for a in r if any(f in a["package"] for f in forbidden)]

    def test_boot_tweaks(self, api):
        r = api.boot_tweaks()
        _assert_json(r)
        _keys(r, ["readable", "is_admin", "items"], "boot_tweaks")
        assert isinstance(r["readable"], bool) and isinstance(r["is_admin"], bool)
        assert r["items"]
        for t in r["items"]:
            _keys(t, ["id", "label", "desc", "risk", "applied", "current"], f"boot_tweaks[{t.get('id')}]")
            assert t["risk"] in {"low", "medium", "high"}
            assert t["applied"] in (True, False, None)
        if not r["is_admin"]:
            assert r["readable"] is False
            assert all(t["applied"] is None for t in r["items"])

    def test_startup_items(self, api):
        r = api.startup_items()
        _assert_json(r)
        assert isinstance(r, list)
        for s in r:
            _keys(s, ["id", "name", "cmd", "source", "kind", "enabled"], f"startup_items[{s.get('id')}]")
            assert isinstance(s["enabled"], bool)
        assert len({s["id"] for s in r}) == len(r), "ids de inicialização duplicados"

    @slow
    def test_services(self, api):
        r = api.services()
        _assert_json(r)
        assert isinstance(r, list) and len(r) > 20
        status = {"running", "stopped", "paused", "start_pending", "stop_pending", "continue_pending",
                  "pause_pending"}
        start = {"automatic", "manual", "disabled", "boot", "system"}
        for s in r[:40]:
            _keys(s, ["name", "display", "status", "start", "pid", "desc"], f"services[{s.get('name')}]")
            assert s["status"] in status, s
            assert s["start"] in start, s
            assert isinstance(s["pid"], int)

    def test_connections(self, api):
        r = api.connections()
        _assert_json(r)
        assert isinstance(r, list)
        for c in r[:200]:
            _keys(c, ["pid", "proc", "type", "laddr", "raddr", "status"], "connections[]")

    def test_net_interfaces(self, api):
        r = api.net_interfaces()
        _assert_json(r)
        assert isinstance(r, list) and r
        for n in r:
            _keys(n, ["name", "rx", "tx", "up", "speed", "ip"], f"net_interfaces[{n.get('name')}]")
            _num(n["rx"], "rx")
            _num(n["tx"], "tx")
            assert isinstance(n["up"], bool)

    def test_process_origin_summary(self, api):
        r = api.process_origin_summary()
        _assert_json(r)
        assert set(r) == {"kernel", "windows", "microsoft", "signed", "unsigned", "invalid", "unknown", "pending"}
        assert all(isinstance(v, int) and v >= 0 for v in r.values())


# ============================================================================
# 3. Ações do advisor → páginas e métodos existentes
# ============================================================================
def advisor_py_actions():
    """[(linha, page, call)] de cada _act(...) em advisor.py (via AST, pega chamadas multi-linha)."""
    out = []
    for node in ast.walk(ast.parse(ADVISOR_PY)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_act"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        page = node.args[1] if len(node.args) > 1 else kw.get("page")
        call = node.args[2] if len(node.args) > 2 else kw.get("call")
        page_v = page.value if isinstance(page, ast.Constant) else page
        call_v = call.value if isinstance(call, ast.Constant) else call
        out.append((node.lineno, page_v, call_v))
    return out


def advisor_js_mock_actions():
    out = []
    for m in re.finditer(r"action:\s*\{([^{}]*)", ADVISOR_JS):
        body = m.group(1)
        page = re.search(r"\bpage:\s*'([a-z]+)'", body)
        call = re.search(r"\bcall:\s*'([a-z_]+)'", body)
        out.append((page.group(1) if page else None, call.group(1) if call else None))
    return out


class TestAdvisorActions:
    def test_nav_buttons_and_sections_match(self):
        nav, sec = nav_pages()
        assert {"dashboard", "processes", "performance", "network", "services", "startup", "cleanup", "optimize",
                "system", "temps", "bench", "analysis", "advanced"} <= nav
        assert nav == sec, f"botão sem seção ou seção sem botão: {sorted(nav ^ sec)}"

    def test_advisor_py_actions(self):
        nav, _ = nav_pages()
        acts = advisor_py_actions()
        assert len(acts) >= 15, "parser do advisor.py não achou as ações"
        bad = []
        for line, page, call in acts:
            if not (isinstance(page, str) and page in nav):
                bad.append(f"advisor.py:{line} page={page!r} não é uma página de navegação")
            if call is not None and not (isinstance(call, str) and call in PUBLIC_METHODS):
                bad.append(f"advisor.py:{line} call={call!r} não existe na Api")
        assert not bad, "\n".join(bad)

    def test_advisor_py_action_args_fit_signature(self):
        """args literais de _act(..., call=..., args=[...]) cabem na assinatura do método."""
        bad = []
        for node in ast.walk(ast.parse(ADVISOR_PY)):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_act"):
                continue
            kw = {k.arg: k.value for k in node.keywords}
            call, args = kw.get("call"), kw.get("args")
            if not isinstance(call, ast.Constant) or not isinstance(args, (ast.List, ast.Tuple)):
                continue
            try:
                SIGS[call.value].bind(None, *([None] * len(args.elts)))
            except TypeError as e:
                bad.append(f"advisor.py:{node.lineno} {call.value}{len(args.elts)} args → {e}")
        assert not bad, "\n".join(bad)

    def test_advisor_js_mock_actions(self):
        nav, _ = nav_pages()
        acts = advisor_js_mock_actions()
        assert acts, "nenhuma ação no mock do advisor.js"
        for page, call in acts:
            assert page in nav, page
            assert call is None or call in PUBLIC_METHODS, call

    def test_js_page_links(self):
        """setPage('x') / openPage('x') literais no JS apontam para páginas existentes."""
        nav, _ = nav_pages()
        refs = set()
        for src in (APP_JS, EXTRAS_JS, ADVISOR_JS, ADVANCED_JS):
            refs |= set(re.findall(r"\b(?:setPage|openPage|activate)\(\s*'([a-z]+)'", src))
        assert refs
        assert refs <= nav, sorted(refs - nav)

    @slow
    def test_advisor_runtime_actions(self, api):
        """Itens gerados pela análise real (sem sondas que abrem processos) só usam páginas e
        métodos existentes."""
        import advisor
        nav, _ = nav_pages()
        probes = {k: (lambda: None) for k in getattr(advisor, "DEFAULT_PROBES", {})}
        adv = advisor.Advisor(api, delay=0, probes=probes, sig_wait=0.5, sensor_wait=0.3)
        rep = adv.analyze()
        acts = [it["action"] for it in rep["items"] if it.get("action")]
        for a in acts:
            assert a["page"] in nav, a
            if a.get("call"):
                assert a["call"] in PUBLIC_METHODS, a
                assert isinstance(a.get("args"), list), a
                SIGS[a["call"]].bind(None, *a["args"])
