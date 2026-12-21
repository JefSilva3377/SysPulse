# -*- coding: utf-8 -*-
"""Testes do advisor (aba Análise). Usam uma Api falsa: nada é alterado na máquina
e nenhuma sonda externa (PowerShell/powercfg) é executada, exceto no teste de integração
leve com a Api real, que desliga as sondas que abrem processos."""
import json
import threading
import time

import pytest

import advisor
import backend
from advisor import Advisor, GB, MB, SAFE_CLEAN_IDS

PAGES = {"dashboard", "processes", "performance", "network", "services", "startup", "cleanup", "optimize",
         "system", "temps", "bench", "advanced"}
DANGEROUS = ["kill_process", "kill_tree", "suspend_process", "resume_process", "set_priority", "open_location",
             "search_online", "restart_explorer", "flush_dns", "service_action", "service_set_start",
             "startup_toggle", "startup_remove", "free_memory", "clear_clipboard", "run_tool", "relaunch_as_admin",
             "power_action", "boot_tweaks_apply_safe", "close_browsers", "clear_print_queue", "boot_tweak_set",
             "cleanup_run", "adv_apply", "adv_revert", "adv_revert_all", "adv_create_restore_point",
             "adv_msi_set", "adv_appx_remove", "adv_open_tool"]

NO_PROBES = {"power": lambda: None, "defender": lambda: None, "reboot": lambda: None, "commit": lambda: None,
             "windows": lambda: None}


def healthy_probes(**over):
    p = {
        "power": lambda: {"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "name": "Alto desempenho", "kind": "high"},
        "defender": lambda: {"mp": {"rt": True, "av": True, "svc": True, "age": 0}, "av": []},
        "reboot": lambda: [],
        "commit": lambda: {"commit": 10 * GB, "limit": 40 * GB, "peak": 12 * GB},
        "windows": lambda: {"product": "Windows 11 Pro", "display": "25H2", "build": 26200, "ubr": 7000,
                            "edition": "Professional"},
    }
    p.update(over)
    return p


class FakeApi:
    """Imita backend.Api com dados configuráveis. Métodos perigosos explodem se chamados."""

    def __init__(self, **kw):
        self.cpu = kw.get("cpu", 12.0)
        self.mem_pct = kw.get("mem_pct", 40.0)
        self.mem_total = kw.get("mem_total", 32 * GB)
        self.swap_total = kw.get("swap_total", 4 * GB)
        self.uptime = kw.get("uptime", 3600 * 5)
        self.is_admin = kw.get("is_admin", True)
        self.battery = kw.get("battery", None)
        self.drives = kw.get("drives", [
            {"mount": "C:\\", "label": "Sistema", "fs": "NTFS", "free": 300 * GB, "total": 500 * GB, "media": "SSD"},
        ])
        self.clean = kw.get("clean", [("user_temp", 50 * MB, False), ("dx_cache", 100 * MB, False)])
        self.startup = kw.get("startup", [
            {"id": "HKCU|SecurityHealth", "name": "SecurityHealth", "cmd": r"C:\Windows\system32\SecurityHealthSystray.exe",
             "source": "HKLM", "kind": "registry", "enabled": True},
        ])
        self.boot = kw.get("boot", None)
        self.sensor_list = kw.get("sensors", [
            {"id": "gpu0.temp", "hw": "gpu", "hw_name": "NVIDIA GeForce", "kind": "temp", "name": "Temperatura",
             "value": 55.0, "unit": "°C", "min": 40, "max": 60, "avg": 50, "warn": 80, "crit": 90, "level": "ok"},
        ])
        self.cpu_temp = kw.get("cpu_temp", True)
        self.procs = kw.get("procs", [
            {"pid": 100, "name": "chrome.exe", "cpu": 3.0, "mem": 900 * MB, "origin": "signed", "path": r"C:\x\chrome.exe", "dir": r"C:\x"},
            {"pid": 101, "name": "chrome.exe", "cpu": 1.0, "mem": 400 * MB, "origin": "signed", "path": r"C:\x\chrome.exe", "dir": r"C:\x"},
            {"pid": 200, "name": "explorer.exe", "cpu": 0.5, "mem": 150 * MB, "origin": "windows", "path": r"C:\Windows\explorer.exe", "dir": r"C:\Windows"},
        ])
        self.summary = kw.get("summary", {"kernel": 3, "windows": 40, "microsoft": 2, "signed": 30, "unsigned": 0,
                                          "invalid": 0, "unknown": 10, "pending": 0})
        self.services_list = kw.get("services", [{"name": "WinDefend", "display": "Microsoft Defender",
                                                  "status": "running", "start": "automatic", "pid": 1, "desc": ""}])
        self.calls = {}
        self.overview_delay = kw.get("overview_delay", 0)
        for name in DANGEROUS:
            setattr(self, name, self._boom(name))

    @staticmethod
    def _boom(name):
        def fn(*a, **k):
            raise AssertionError(f"advisor chamou {name} (proibido: a análise só lê)")
        return fn

    def _count(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1

    def overview(self):
        self._count("overview")
        if self.overview_delay:
            time.sleep(self.overview_delay)
        used = self.mem_total * self.mem_pct / 100
        return {"t": time.time(), "cpu": {"total": self.cpu, "per_core": [], "freq": 3000, "ctx": 0, "intr": 0},
                "mem": {"total": self.mem_total, "used": used, "available": self.mem_total - used,
                        "percent": self.mem_pct, "swap_total": self.swap_total, "swap_used": 0,
                        "swap_percent": 0},
                "disk_io": {}, "net_io": {}, "gpu": None,
                "disks": [{"mount": d["mount"], "total": d["total"], "used": d["total"] - d["free"],
                           "free": d["free"], "percent": 0} for d in self.drives],
                "counts": {"procs": 100, "threads": 1000, "handles": 10000}, "battery": self.battery,
                "uptime": self.uptime, "is_admin": self.is_admin}

    def system_info(self):
        self._count("system_info")
        return {"os": "Windows 11 Pro 25H2 (build 26200)"}

    def disk_drives(self):
        self._count("disk_drives")
        return list(self.drives)

    def cleanup_scan(self):
        self._count("cleanup_scan")
        return {"is_admin": self.is_admin,
                "items": [{"id": i, "label": f"Rótulo {i}", "desc": "", "admin": adm, "icon": "temp", "size": s,
                           "files": 10, "paths": []} for i, s, adm in self.clean]}

    def startup_items(self):
        self._count("startup_items")
        return list(self.startup)

    def boot_tweaks(self):
        self._count("boot_tweaks")
        if self.boot is not None:
            return self.boot
        return {"readable": self.is_admin, "is_admin": self.is_admin,
                "items": [{"id": "hpet", "label": "HPET", "desc": "", "risk": "low", "applied": True, "current": ""},
                          {"id": "nx", "label": "DEP OptOut", "desc": "", "risk": "high", "applied": False, "current": ""}]}

    def sensors(self):
        self._count("sensors")
        return {"interval": 2, "cpu_temp_available": self.cpu_temp, "sources": [], "sensors": list(self.sensor_list),
                "alerts": []}

    def processes(self):
        self._count("processes")
        return [dict(p) for p in self.procs]

    def process_origin_summary(self):
        self._count("process_origin_summary")
        return dict(self.summary)

    def services(self):
        self._count("services")
        return list(self.services_list)


def run(api, **kw):
    kw.setdefault("probes", healthy_probes())
    kw.setdefault("sig_wait", 0.5)
    kw.setdefault("sensor_wait", 0.2)
    return Advisor(api, delay=0, **kw).analyze()


def by_id(rep):
    return {it["id"]: it for it in rep["items"]}


def check_schema(rep):
    json.dumps(rep)  # serializável para o pywebview
    assert 0 <= rep["score"] <= 100
    assert rep["grade"] in ("Ótimo", "Bom", "Atenção", "Crítico")
    assert isinstance(rep["summary"], str) and rep["summary"]
    assert [c["id"] for c in rep["categories"]] == advisor.CAT_IDS
    ids = [it["id"] for it in rep["items"]]
    assert len(ids) == len(set(ids))
    sev_rank = [advisor.SEV_ORDER[it["severity"]] for it in rep["items"]]
    assert sev_rank == sorted(sev_rank), "itens devem vir ordenados por severidade"
    for it in rep["items"]:
        assert set(it) == {"id", "category", "severity", "title", "detail", "action"}
        assert it["category"] in advisor.CAT_IDS
        assert it["severity"] in advisor.SEVERITIES
        assert it["title"] and it["detail"]
        a = it["action"]
        if a is not None:
            assert a["label"] and a["page"] in PAGES
            if "call" in a:
                assert hasattr(backend.Api, a["call"]), a["call"]
                assert isinstance(a["args"], list)
                assert a.get("confirm"), "ações com chamada precisam de texto de confirmação"


# ---------------------------------------------------------------------------
def test_healthy_pc_scores_high():
    api = FakeApi()
    rep = run(api)
    check_schema(rep)
    assert rep["counts"]["critical"] == 0 and rep["counts"]["warning"] == 0
    assert rep["score"] >= 85 and rep["grade"] == "Ótimo"
    items = by_id(rep)
    for k in ("cpu-load", "ram", "commit", "disk-ok", "cleanup", "startup", "boot", "temps-ok", "sig-ok", "power",
              "av", "uptime", "reboot-pending", "winver"):
        assert items[k]["severity"] == "ok", k
    assert api.calls.get("processes") == 1, "processes() deve ser chamado no máximo uma vez"
    assert api.calls.get("cleanup_scan") == 1


def test_problems_detected_with_real_numbers():
    api = FakeApi(
        cpu=96.0, mem_pct=95.0, uptime=20 * 86400, is_admin=False,
        drives=[{"mount": "C:\\", "label": "", "fs": "NTFS", "free": 4 * GB, "total": 250 * GB, "media": "SSD"},
                {"mount": "D:\\", "label": "Dados", "fs": "NTFS", "free": 150 * GB, "total": 1000 * GB, "media": "HDD"}],
        clean=[("dx_cache", 25 * GB, False), ("browsers", 3 * GB, False), ("win_temp", 2 * GB, True),
               ("recent", 1 * MB, False), ("recycle", 5 * GB, False)],
        startup=[{"id": f"HKCU|{n}", "name": n, "cmd": rf"C:\Program Files\{n}\{n}.exe", "source": "HKCU",
                  "kind": "registry", "enabled": True} for n in ("Steam", "Discord", "Spotify", "Dropbox", "Foo")],
        sensors=[{"id": "gpu0.temp", "hw": "gpu", "hw_name": "RTX", "kind": "temp", "name": "Temperatura",
                  "value": 93.0, "unit": "°C", "min": 50, "max": 94, "avg": 80, "warn": 80, "crit": 90, "level": "crit"},
                 {"id": "disk.x.temp", "hw": "disk", "hw_name": "Samsung 980", "kind": "temp", "name": "Temperatura",
                  "value": 63.0, "unit": "°C", "min": 40, "max": 64, "avg": 55, "warn": 60, "crit": 70, "level": "warn",
                  "info": {"serial": "S1", "media": "SSD", "wear": 92, "power_on_hours": 21000}}],
        cpu_temp=False,
        procs=[{"pid": 10, "name": "miner.exe", "cpu": 80.0, "mem": 3 * GB, "origin": "invalid",
                "path": r"C:\Temp\miner.exe", "dir": r"C:\Temp"},
               {"pid": 11, "name": "tool.exe", "cpu": 1.0, "mem": 10 * MB, "origin": "unsigned",
                "path": r"C:\t\tool.exe", "dir": r"C:\t"}],
        summary={"invalid": 1, "unsigned": 1, "pending": 0},
        services=[{"name": "WinDefend", "status": "stopped", "start": "disabled"}],
    )
    rep = run(api, probes=healthy_probes(
        defender=lambda: {"mperr": "x", "av": [{"name": "Windows Defender", "state": 397568}]},
        power=lambda: {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado", "kind": "balanced"},
        reboot=lambda: ["Windows Update"],
        commit=lambda: {"commit": 39 * GB, "limit": 40 * GB, "peak": 39 * GB},
        windows=lambda: {"product": "Windows 10 Pro", "display": "22H2", "build": 19045, "ubr": 6466,
                         "edition": "Professional"}))
    check_schema(rep)
    it = by_id(rep)
    assert it["disk-C"]["severity"] == "critical" and "4,0 GB livres" in it["disk-C"]["detail"]
    assert it["disk-C"]["action"]["page"] == "cleanup"
    assert it["disk-D"]["severity"] == "warning" and "(Dados)" in it["disk-D"]["detail"]  # 15% livre
    assert "disk-ok" not in it
    assert it["ram"]["severity"] == "critical" and it["ram"]["action"]["call"] == "free_memory"
    assert "miner.exe" in it["ram"]["detail"]
    assert it["cpu-load"]["severity"] == "warning" and "miner.exe" in it["cpu-load"]["detail"]
    assert it["commit"]["severity"] == "critical"
    cl = it["cleanup"]
    assert cl["severity"] == "warning" and "recriado" in cl["detail"]
    ids = cl["action"]["args"][0]
    assert set(ids) <= set(SAFE_CLEAN_IDS) and "dx_cache" in ids and "browsers" in ids
    assert "win_temp" not in ids, "itens de admin não entram sem administrador"
    assert "recycle" not in ids and "recent" not in ids
    assert it["startup"]["severity"] == "warning" and "Steam" in it["startup"]["detail"]
    assert it["temp-gpu0.temp"]["severity"] == "critical" and "93 °C" in it["temp-gpu0.temp"]["title"]
    assert it["temp-disk.x.temp"]["severity"] == "warning"
    assert it["cpu-temp"]["severity"] == "info" and it["cpu-temp"]["action"]["page"] == "temps"
    assert it["ssd-S1"]["severity"] == "critical" and "92%" in it["ssd-S1"]["detail"]
    assert it["sig-invalid"]["severity"] == "warning" and "miner.exe" in it["sig-invalid"]["detail"]
    assert it["sig-unsigned"]["severity"] == "info" and "tool.exe" in it["sig-unsigned"]["detail"]
    assert it["power"]["severity"] == "info"
    assert it["av"]["severity"] == "warning" and "WinDefend" in it["av"]["detail"]
    assert it["uptime"]["severity"] == "warning"
    assert it["reboot-pending"]["severity"] == "warning"
    assert it["winver"]["severity"] == "warning"
    assert it["admin"]["action"]["call"] == "relaunch_as_admin"
    assert "boot" not in it  # boot ilegível sem admin
    assert rep["score"] <= 64 and rep["grade"] in ("Atenção", "Crítico")
    assert rep["summary"].startswith("Encontramos")
    cats = {c["id"]: c for c in rep["categories"]}
    assert cats["temperatura"]["score"] <= 40 and cats["temperatura"]["worst"] == "critical"


def test_disk_warning_and_cleanup_hint():
    api = FakeApi(drives=[{"mount": "C:\\", "label": "", "fs": "NTFS", "free": 40 * GB, "total": 250 * GB,
                           "media": "SSD"}], clean=[("user_temp", 3 * GB, False)])
    it = by_id(run(api))
    assert it["disk-C"]["severity"] == "warning"
    assert "A Limpeza pode liberar cerca de 3,0 GB" in it["disk-C"]["detail"]


def test_boot_suggests_only_low_risk():
    boot = {"readable": True, "is_admin": True, "items": [
        {"id": "hpet", "label": "Não forçar HPET", "risk": "low", "applied": False, "current": ""},
        {"id": "bootux", "label": "Sem animação", "risk": "low", "applied": True, "current": ""},
        {"id": "tpmentropy", "label": "TPM", "risk": "medium", "applied": False, "current": ""},
        {"id": "nx", "label": "DEP em modo OptOut", "risk": "high", "applied": False, "current": ""},
        {"id": "hypervisor", "label": "Desligar hypervisor", "risk": "high", "applied": False, "current": ""}]}
    it = by_id(run(FakeApi(boot=boot)))["boot"]
    assert it["severity"] == "info"
    assert "HPET" in it["detail"]
    assert "DEP" not in it["detail"] and "hypervisor" not in it["detail"].lower() and "TPM" not in it["detail"]
    assert it["action"]["call"] == "boot_tweaks_apply_safe" and it["action"]["page"] == "optimize"


def test_failing_checks_do_not_break_report():
    api = FakeApi()

    def broken(*a, **k):
        raise RuntimeError("falhou")
    api.cleanup_scan = broken
    api.sensors = broken
    api.startup_items = lambda: [{"enabled": True, "name": None, "cmd": None}, "lixo"]  # dado malformado
    rep = run(api, probes=healthy_probes(power=broken, windows=broken))
    check_schema(rep)
    it = by_id(rep)
    assert "ram" in it and "cpu-load" in it and "disk-ok" in it
    assert "cleanup" not in it and "temps-ok" not in it and "power" not in it
    assert rep["errors"]  # falhas registradas, não propagadas


def test_empty_api_still_reports():
    rep = Advisor(object(), delay=0, probes=NO_PROBES).analyze()
    json.dumps(rep)
    assert rep["items"] == [] and rep["score"] == 100
    assert "Não foi possível" in rep["summary"]


def test_pending_signatures_are_awaited():
    api = FakeApi()
    seq = iter([{"windows": 5, "signed": 7, "pending": 1}, {"windows": 5, "signed": 8, "pending": 0}])
    first = {"done": False}

    def summary():
        if not first["done"]:
            first["done"] = True
            return {"windows": 5, "signed": 5, "pending": 3}
        return next(seq, {"windows": 5, "signed": 8, "pending": 0})
    api.process_origin_summary = summary
    annotated = []
    api._annotate = lambda rows: annotated.append(len(rows))
    t = time.time()
    it = by_id(run(api, sig_wait=3.0))
    assert time.time() - t < 3.0
    assert annotated, "origens devem ser relidas depois da espera"
    assert it["sig-ok"]["severity"] == "ok" and "ainda em verificação" not in it["sig-ok"]["detail"]


def test_windows_versions():
    def winver(**w):
        base = {"product": "Windows 11 Pro", "display": "", "build": 26200, "ubr": 1, "edition": "Professional"}
        base.update(w)
        return by_id(run(FakeApi(), probes=healthy_probes(windows=lambda: base)))["winver"]
    assert winver(build=26200)["severity"] == "ok"
    old = winver(build=22631, display="23H2")
    assert old["severity"] == "warning" and "23H2" in old["title"]
    assert winver(product="Windows 10 Enterprise LTSC 2021", build=19044, edition="EnterpriseS")["severity"] == "ok"
    w10 = winver(product="Windows 10 Pro", build=19045, display="22H2")
    assert w10["severity"] == "warning" and w10["category"] == "seguranca"


def test_defender_variants():
    def av(d, services=None):
        api = FakeApi(services=services or [{"name": "WinDefend", "status": "running", "start": "automatic"}])
        return by_id(run(api, probes=healthy_probes(defender=lambda: d))).get("av")
    assert av({"mp": {"rt": True, "av": True, "age": 1}})["severity"] == "ok"
    assert av({"mp": {"rt": True, "av": True, "age": 12}})["severity"] == "warning"
    assert av({"mp": {"rt": False, "av": True, "age": 0}})["severity"] == "warning"
    assert av({"mperr": "x", "av": [{"name": "Kaspersky", "state": 266240}]})["severity"] == "ok"
    assert av(None) is None  # sem dados do PowerShell e serviço rodando: não opina
    assert av(None, [{"name": "WinDefend", "status": "stopped", "start": "disabled"}])["severity"] == "warning"


def test_cpu_temperature_used_when_available():
    cpu = {"id": "cpu.package.temp", "hw": "cpu", "hw_name": "Intel Xeon", "kind": "temp", "name": "Package",
           "value": 61.0, "unit": "°C", "min": 40, "max": 70, "avg": 55, "warn": 80, "crit": 95, "level": "ok"}
    it = by_id(run(FakeApi(cpu_temp=True, sensors=[cpu])))
    assert "cpu-temp" not in it
    assert "CPU 61 °C" in it["temps-ok"]["detail"]
    hot = dict(cpu, value=97.0, level="crit")
    it = by_id(run(FakeApi(cpu_temp=True, sensors=[hot])))
    assert it["temp-cpu.package.temp"]["severity"] == "critical"
    assert "CPU muito quente: 97 °C" == it["temp-cpu.package.temp"]["title"]


def adv_catalog(groups, admin=True):
    """Catálogo no formato de adv_catalog(); groups = {gid: [(nome, state, recommended, extra), ...]}."""
    names = {"energia": "Energia", "gpu": "GPU", "latencia": "Latência", "rede": "Rede",
             "privacidade": "Privacidade", "visual": "Visual"}
    out = []
    for gid, items in groups.items():
        its = []
        for k, row in enumerate(items):
            name, state, rec = row[:3]
            extra = row[3] if len(row) > 3 else {}
            it = {"id": f"{gid}{k}", "name": name, "desc": "", "why": "", "risk": "low", "reboot": False,
                  "admin": False, "available": True, "state": state, "current": "", "recommended": rec,
                  "backup": False, "note": None}
            it.update(extra)
            its.append(it)
        out.append({"id": gid, "name": names.get(gid, gid), "icon": "x", "desc": "", "items": its})
    return {"admin": admin, "restore": {"enabled": True, "last": None}, "groups": out}


def with_catalog(api, cat):
    def fn():
        api._count("adv_catalog")
        if isinstance(cat, Exception):
            raise cat
        return cat
    api.adv_catalog = fn
    return api


def test_advanced_tweaks_off_are_listed():
    cat = adv_catalog({
        "energia": [("Plano Alto desempenho", "off", True), ("Sem suspensão USB", "partial", True)],
        "gpu": [("HAGS", "on", True), ("Modo de jogo", "off", True, {"admin": True, "reboot": True})],
        "latencia": [("Algo não recomendado", "off", False), ("Estado desconhecido", "unknown", True),
                     ("Indisponível", "off", True, {"available": False})],
        "privacidade": [("Telemetria mínima", "off", True), ("ID de anúncios", "on", True)],
    }, admin=False)
    api = with_catalog(FakeApi(), cat)
    rep = run(api, probes=healthy_probes(
        power=lambda: {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado", "kind": "balanced"}))
    check_schema(rep)
    it = by_id(rep)
    assert api.calls.get("adv_catalog") == 1, "adv_catalog() deve ser lido uma vez por análise"
    t = it["adv-tweaks"]
    assert t["severity"] == "info" and t["category"] == "desempenho"
    assert t["title"] == "3 ajustes avançados recomendados desligados"
    assert "3 de 4" in t["detail"]
    assert "Energia: Plano Alto desempenho e Sem suspensão USB (parcial); GPU: Modo de jogo" in t["detail"]
    assert "HAGS" not in t["detail"] and "não recomendado" not in t["detail"]
    assert "desconhecido" not in t["detail"] and "Indisponível" not in t["detail"]
    assert "administrador" in t["detail"] and "reiniciar" in t["detail"]
    assert t["action"] == {"label": "Ver ajustes avançados", "page": "advanced"}
    p = it["adv-privacy"]
    assert p["severity"] == "info" and p["category"] == "sistema"
    assert p["title"] == "1 ajuste de privacidade recomendado desligado"
    assert "Telemetria mínima" in p["detail"] and "ID de anúncios" not in p["detail"]
    # plano de energia aponta para a aba Avançado quando ela existe
    assert it["power"]["severity"] == "info"
    assert it["power"]["action"]["page"] == "advanced" and "call" not in it["power"]["action"]


def test_advanced_tweaks_limit_six_names():
    cat = adv_catalog({"energia": [(f"E{i}", "off", True) for i in range(4)],
                       "rede": [(f"R{i}", "off", True) for i in range(5)]})
    t = by_id(run(with_catalog(FakeApi(), cat)))["adv-tweaks"]
    assert "Energia: E0, E1, E2 e E3; Rede: R0 e R1; e mais 3." in t["detail"]
    assert "R2" not in t["detail"]
    assert "administrador" not in t["detail"]


def test_advanced_tweaks_all_applied_is_ok():
    cat = adv_catalog({"energia": [("A", "on", True), ("B", "off", False)],
                       "privacidade": [("P", "on", True)]})
    it = by_id(run(with_catalog(FakeApi(), cat)))
    assert it["adv-tweaks"]["severity"] == "ok" and it["adv-tweaks"]["action"] is None
    assert it["adv-privacy"]["severity"] == "ok" and it["adv-privacy"]["category"] == "sistema"
    # sem recomendados no catálogo: não opina
    it = by_id(run(with_catalog(FakeApi(), adv_catalog({"visual": [("V", "off", False)]}))))
    assert "adv-tweaks" not in it and "adv-privacy" not in it


def test_advanced_catalog_missing_or_failing_is_skipped():
    it = by_id(run(FakeApi()))
    assert "adv-tweaks" not in it and "adv-privacy" not in it
    assert it["power"]["severity"] == "ok"
    rep = run(with_catalog(FakeApi(), RuntimeError("falhou")), probes=healthy_probes(
        power=lambda: {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado", "kind": "balanced"}))
    check_schema(rep)
    it = by_id(rep)
    assert "adv-tweaks" not in it and "adv-privacy" not in it
    assert "ram" in it and "power" in it
    rep = run(with_catalog(FakeApi(), {"groups": "lixo"}))  # dado malformado
    check_schema(rep)
    assert "adv-tweaks" not in by_id(rep)


def test_power_plan_without_advanced_tab_uses_power_options():
    p = by_id(run(FakeApi(), probes=healthy_probes(
        power=lambda: {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado", "kind": "balanced"})))
    assert p["power"]["action"]["call"] == "run_tool" and p["power"]["action"]["page"] == "optimize"


def test_power_plan_on_laptop_is_ok():
    api = FakeApi(battery={"percent": 80, "plugged": True, "secsleft": -2})
    p = by_id(run(api, probes=healthy_probes(
        power=lambda: {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado", "kind": "balanced"})))
    assert p["power"]["severity"] == "ok"


def test_start_status_rerun_threading():
    api = FakeApi(overview_delay=0.3)
    adv = Advisor(api, delay=0.1, probes=healthy_probes(), sig_wait=0.2, sensor_wait=0.1)
    st = adv.status()
    assert st["running"] is False and st["score"] is None and st["items"] == []
    t = time.perf_counter()
    assert adv.start() is True
    assert time.perf_counter() - t < 0.1, "start() não pode bloquear"
    assert adv.status()["running"] is True
    assert adv.start() is False
    assert adv.rerun()["ok"] is False
    adv.join(10)
    st = adv.status()
    assert st["running"] is False and st["progress"] == 100 and st["runs"] == 1
    assert st["finished"] >= st["started"] and st["duration_s"] is not None
    assert st["score"] is not None and st["items"]
    json.dumps(st)
    # status() devolve cópia: mexer nela não afeta o estado interno
    st["items"].clear()
    assert adv.status()["items"]
    r = adv.rerun()
    assert r["ok"] is True
    adv.join(10)
    assert adv.status()["runs"] == 2
    assert not [th for th in threading.enumerate() if th.name.startswith("SysPulseAdvisor") and th.is_alive()]


def test_formatters():
    assert advisor.fmt_bytes(1.5 * GB) == "1,5 GB"
    assert advisor.fmt_bytes(64.4 * GB) == "64,4 GB"
    assert advisor.fmt_bytes(2048 * GB) == "2,00 TB"
    assert advisor.fmt_bytes(300 * MB) == "300 MB"
    assert advisor.fmt_num(1234567, 0) == "1.234.567"
    assert advisor.fmt_dur(9 * 86400 + 4 * 3600) == "9 dias e 4 h"
    assert advisor.fmt_dur(86400) == "1 dia"
    assert advisor.fmt_dur(3 * 3600 + 12 * 60) == "3 h e 12 min"
    assert advisor.join_names(["a", "b", "c"]) == "a, b e c"
    assert advisor.join_names(["a", "b", "c", "d", "e"], 3) == "a, b, c e mais 2"
    assert advisor.av_state_on(397568) is True    # 0x061100: ligado
    assert advisor.av_state_on(393472) is False   # 0x060100: desligado


def test_real_api_quick_integration(api):
    """Api real (sem admin nos testes), sem sondas que abrem processos: só leitura e rápido."""
    adv = Advisor(api, delay=0, probes={"power": lambda: None, "defender": lambda: None}, sig_wait=1.0,
                  sensor_wait=0.5)
    t = time.perf_counter()
    rep = adv.analyze()
    assert time.perf_counter() - t < 15
    check_schema(rep)
    assert rep["items"], "a análise real deve produzir itens"
    assert {"ram", "cpu-load", "uptime"} <= set(by_id(rep))
