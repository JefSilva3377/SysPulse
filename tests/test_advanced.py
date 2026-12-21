# -*- coding: utf-8 -*-
"""Testes de advanced.py. Tudo roda sobre um sistema FALSO em memória (FakeSystem);
nada é escrito no registro, powercfg, serviços, tarefas ou timer reais.
As únicas chamadas reais são leituras (teste marcado no fim) e a checagem do bloqueio."""
import json
import os
import time

import pytest

import advanced as adv
from advanced import (AdvancedTweaks, DEL, REG_BINARY, REG_DWORD, REG_SZ, ULTIMATE, BALANCED,
                      SUB_PROCESSOR, CPMINCORES, PROCTHROTTLEMIN, SUB_PCIEXPRESS, ASPM, SUB_USB, USBSELSUSPEND,
                      TELEMETRY_TASKS, HKLM_MM)

HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
VALID_STATES = {"on", "off", "partial", "unknown"}
GPU_INST = r"PCI\VEN_10DE&DEV_2487&SUBSYS_397D1462&REV_A1\4&2a43d483&0&0010"
AUDIO_INST = r"PCI\VEN_10DE&DEV_228B&SUBSYS_397D1462&REV_A1\4&2a43d483&0&0110"


class FakeSystem:
    WRITE_METHODS = adv.RealSystem.WRITE_METHODS

    def __init__(self, admin=True, build=19045):
        self.admin = admin
        self._build = build
        self.reg = {}            # (hive, path_lower) -> {name_lower: (name, data, type)}
        self.keys = set()
        self.case = {}           # (hive, path_lower) -> nome original do último componente
        self.schemes = {BALANCED: "Equilibrado", HIGH: "Alto desempenho"}
        self.power = {s: {} for s in self.schemes}
        for s in self.schemes:
            self.power[s][(SUB_PROCESSOR, CPMINCORES)] = [10, 10]
            self.power[s][(SUB_PROCESSOR, PROCTHROTTLEMIN)] = [5, 5]
            self.power[s][(SUB_PCIEXPRESS, ASPM)] = [1, 2]
            self.power[s][(SUB_USB, USBSELSUSPEND)] = [1, 1]
        self.active = HIGH
        self.power_defaults = {}     # scheme -> {(sub, setting): (ac, dc)}; vazio = padrão ilegível
        self.hybrid = False
        self.irq = {}                # instance -> bits de DEVPKEY_PciDevice_InterruptSupport
        self.services = {"DiagTrack": (2, 0), "SysMain": (2, 0)}
        self.tasks = {p: True for p in TELEMETRY_TASKS[:-1]}   # a última não existe
        self.probe_data = {"rss": "Enabled", "autotuning": "Normal", "mc": True, "rp_last": "2026-12-20T10:00:00"}
        self.packages = [{"Name": "Microsoft.BingNews", "PackageFullName": "Microsoft.BingNews_4.1.0_x64__8wekyb3d8bbwe"},
                         {"Name": "Microsoft.WindowsStore", "PackageFullName": "Microsoft.WindowsStore_22_x64__8wekyb3d8bbwe"},
                         {"Name": "king.com.CandyCrushSaga", "PackageFullName": "king.com.CandyCrushSaga_1.0_x86__kgqvnymyfvs32"}]
        self.removed = []
        self.urls = []
        self.rp = {"ok": 1, "before": 5, "after": 6, "hr": None}
        self.rp_calls = 0
        self.timer = [10000, 5000, 156250]
        self.timer_requests = []
        self.calls = []
        self.fail = {}           # nome do método -> exceção a levantar
        self.fail_after = {}     # nome -> nº de chamadas permitidas antes de falhar
        self._count = {}
        # registro inicial
        self.set_reg("HKLM", HKLM_MM, "SystemResponsiveness", 20, REG_DWORD)
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "DisableDeleteNotification", 0, REG_DWORD)
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate", 0x80000002, REG_DWORD)
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisable8dot3NameCreation", 2, REG_DWORD)
        self.set_reg("HKCU", r"Control Panel\Desktop", "UserPreferencesMask", bytes.fromhex("9E1E078012000000"), REG_BINARY)
        self.set_reg("HKCU", r"Control Panel\Desktop", "MenuShowDelay", "400", REG_SZ)
        self.set_reg("HKCU", r"Control Panel\Desktop", "FontSmoothing", "2", REG_SZ)
        self.set_reg("HKCU", r"Control Panel\Desktop", "DragFullWindows", "1", REG_SZ)
        self.set_reg("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 1, REG_DWORD)
        self.set_reg("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore", "RPSessionInterval", 1, REG_DWORD)
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management", "PagingFiles",
                     [r"?:\pagefile.sys"], 7)
        dk = adv.DISPLAY_CLASS_KEY + r"\0000"
        self.set_reg("HKLM", dk, "DriverVersion", "32.0.16.2147", REG_SZ)
        ifs = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
        self.set_reg("HKLM", ifs + r"\{AAA}", "EnableDHCP", 1, REG_DWORD)
        self.set_reg("HKLM", ifs + r"\{AAA}", "DhcpIPAddress", "192.168.0.10", REG_SZ)
        self.set_reg("HKLM", ifs + r"\{BBB}", "EnableDHCP", 1, REG_DWORD)       # sem IP
        self.set_reg("HKLM", ifs + r"\{CCC}", "EnableDHCP", 0, REG_DWORD)
        self.set_reg("HKLM", ifs + r"\{CCC}", "IPAddress", ["10.0.0.2"], 7)
        for inst, cls, name in ((GPU_INST, "{4d36e968-e325-11ce-bfc1-08002be10318}", "@oem.inf,%x%;NVIDIA GeForce RTX 3060"),
                                (AUDIO_INST, "{4d36e96c-e325-11ce-bfc1-08002be10318}", "@hda.inf,%x%;HD Audio")):
            p = r"SYSTEM\CurrentControlSet\Enum" + "\\" + inst
            self.set_reg("HKLM", p, "ClassGUID", cls, REG_SZ)
            self.set_reg("HKLM", p, "DeviceDesc", name, REG_SZ)
            self.keys.add(("HKLM", (p + r"\Control").lower()))
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Enum" + "\\" + GPU_INST + "\\" + adv.MSI_SUBKEY,
                     "MessageNumberLimit", 1, REG_DWORD)
        self.calls.clear()

    # ---- helpers
    def _hit(self, name):
        self.calls.append(name)
        self._count[name] = self._count.get(name, 0) + 1
        if name in self.fail:
            raise self.fail[name]
        if name in self.fail_after and self._count[name] > self.fail_after[name]:
            raise RuntimeError("falha simulada")

    def set_reg(self, hive, path, name, data, rtype):
        parts = path.split("\\")
        for i in range(1, len(parts) + 1):
            k = "\\".join(parts[:i]).lower()
            self.keys.add((hive, k))
            self.case.setdefault((hive, k), parts[i - 1])
        self.reg.setdefault((hive, path.lower()), {})[name.lower()] = (name, data, rtype)

    def val(self, hive, path, name):
        v = self.reg.get((hive, path.lower()), {}).get(name.lower())
        return None if v is None else v[1]

    # ---- interface
    def is_admin(self):
        return self.admin

    def build(self):
        return self._build

    def reg_get(self, hive, path, name):
        v = self.reg.get((hive, path.lower()), {}).get(name.lower())
        return None if v is None else (v[1], v[2])

    def reg_key_exists(self, hive, path):
        return (hive, path.lower()) in self.keys

    def reg_subkeys(self, hive, path):
        pre = path.lower() + "\\"
        out = set()
        for h, k in self.keys:
            if h == hive and k.startswith(pre):
                rest = k[len(pre):]
                if rest and "\\" not in rest:
                    out.add(self.case.get((h, k), rest))
        return sorted(out)

    def reg_set(self, hive, path, name, data, rtype):
        self._hit("reg_set")
        self.set_reg(hive, path, name, data, rtype)

    def reg_delete(self, hive, path, name):
        self._hit("reg_delete")
        self.reg.get((hive, path.lower()), {}).pop(name.lower(), None)

    def power_active(self):
        return self.active

    def power_schemes(self):
        return list(self.schemes.items())

    def power_get(self, scheme, sub, setting):
        v = self.power.get(scheme, {}).get((sub, setting))
        return None if v is None else tuple(v)

    def power_default(self, scheme, sub, setting):
        v = self.power_defaults.get(scheme, {}).get((sub, setting))
        return None if v is None else tuple(v)

    def cpu_hybrid(self):
        return self.hybrid

    def pci_interrupt_support(self, instance):
        return self.irq.get(instance)

    def power_set(self, scheme, sub, setting, ac=None, dc=None):
        self._hit("power_set")
        v = self.power[scheme][(sub, setting)]
        if ac is not None:
            v[0] = int(ac)
        if dc is not None:
            v[1] = int(dc)

    def power_set_active(self, guid):
        self._hit("power_set_active")
        assert guid in self.schemes
        self.active = guid

    def power_duplicate(self, src, dst=None):
        self._hit("power_duplicate")
        dst = dst or src  # o fake reaproveita o GUID do modelo para simplificar os testes
        self.schemes[dst] = "Desempenho Máximo"
        self.power[dst] = {k: [100, 100] if k[1] in (CPMINCORES, PROCTHROTTLEMIN) else [0, 0]
                           for k in self.power[HIGH]}
        return dst

    def power_delete(self, guid):
        self._hit("power_delete")
        self.schemes.pop(guid, None)
        self.power.pop(guid, None)

    def service_get(self, name):
        return self.services.get(name)

    def service_set_start(self, name, start, delayed=0):
        self._hit("service_set_start")
        self.services[name] = (int(start), int(delayed))

    def service_control(self, name, action):
        self._hit("service_control")

    def tasks_get(self, paths):
        return {p: self.tasks.get(p) for p in paths}

    def task_set_enabled(self, path, enabled):
        self._hit("task_set_enabled")
        assert path in self.tasks
        self.tasks[path] = bool(enabled)

    def probe(self):
        self.calls.append("probe")
        return dict(self.probe_data)

    def mem_compression_process(self):
        return self.probe_data.get("mc")

    def tcp_set(self, rss, autotuning):
        self._hit("tcp_set")
        self.probe_data["rss"] = "Enabled" if rss else "Disabled"
        self.probe_data["autotuning"] = autotuning.capitalize()

    def mmagent_set(self, on):
        self._hit("mmagent_set")
        self.probe_data["mc"] = bool(on)

    def fsutil_set(self, name, value):
        self._hit("fsutil_set")
        reg = {"disabledeletenotify": "DisableDeleteNotification", "disablelastaccess": "NtfsDisableLastAccessUpdate",
               "disable8dot3": "NtfsDisable8dot3NameCreation"}[name]
        self.set_reg("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", reg, int(value), REG_DWORD)

    def appx_installed(self):
        self.calls.append("appx_installed")
        return [dict(p) for p in self.packages]

    def appx_remove(self, full):
        self._hit("appx_remove")
        self.removed.append(full)
        self.packages = [p for p in self.packages if p["PackageFullName"] != full]

    def restore_point(self, desc):
        self._hit("restore_point")
        self.rp_calls += 1
        self.rp_desc = desc
        return dict(self.rp)

    def open_url(self, url):
        self._hit("open_url")
        self.urls.append(url)

    def pdh_sample(self):
        return {"dpc_pct": 0.5, "isr_pct": 0.1, "dpc_rate": 1000.0, "isr_rate": 5000.0, "hard_faults_s": 0.0,
                "ctx_switch_s": 20000.0}

    def timer_query(self):
        return tuple(self.timer)

    def timer_set(self, res, on):
        self._hit("timer_set")
        self.timer_requests.append((res, bool(on)))
        self.timer[0] = 5000 if on else 10000
        return self.timer[0]

    def sleep_measure(self, n=200, budget_s=0.8):
        return [1.0 + (i % 10) * 0.05 for i in range(n)]

    def swap_total(self):
        return 2 * 1024 ** 3


@pytest.fixture
def fs():
    return FakeSystem()


@pytest.fixture
def eng(fs, tmp_path):
    return AdvancedTweaks(system=fs, backup_path=str(tmp_path / "adv_backup.json"),
                          settings_path=str(tmp_path / "settings.json"))


def backup(eng):
    with open(eng.backup_path, encoding="utf-8") as f:
        return json.load(f)


def item(cat, tid):
    for g in cat["groups"]:
        for it in g["items"]:
            if it["id"] == tid:
                return it
    raise KeyError(tid)


# ---------------------------------------------------------------------------- catálogo
def test_catalog_structure(eng):
    cat = eng.catalog()
    assert cat["admin"] is True
    assert cat["restore"] == {"enabled": True, "last": "20/12/2026 10:00"}
    assert [g["id"] for g in cat["groups"]] == ["energia", "gpu", "latencia", "rede", "privacidade", "apps",
                                                "armazenamento", "memoria", "visual"]
    keys = {"id", "name", "desc", "why", "risk", "reboot", "admin", "available", "state", "current",
            "recommended", "backup", "note"}
    ids = set()
    for g in cat["groups"]:
        assert g["name"] and g["icon"] and g["desc"]
        for it in g["items"]:
            assert set(it) == (keys | {"autostart"} if it["id"] == "timer_res" else keys), it["id"]
            assert it["risk"] in {"low", "medium", "high"}
            assert it["state"] in VALID_STATES
            assert it["why"] and it["desc"]
            ids.add(it["id"])
    assert {"plan_ultimate", "core_parking", "timer_res", "timer_global", "nagle", "trim", "sysmain"} <= ids
    # ordem por grupo preservada mesmo com itens lidos em segundo plano
    rede = [i["id"] for i in cat["groups"][3]["items"]]
    assert rede == ["nagle", "tcp_rss"]


def test_catalog_states(eng):
    cat = eng.catalog()
    assert item(cat, "plan_ultimate")["state"] == "off"
    assert "Alto desempenho" in item(cat, "plan_ultimate")["current"]
    assert item(cat, "core_parking")["state"] == "off"
    assert item(cat, "trim")["state"] == "on"
    assert item(cat, "tcp_rss")["state"] == "on"
    assert item(cat, "game_mode")["state"] == "on"           # ausente = padrão ligado
    assert item(cat, "mem_compression")["state"] == "off"    # compressão ativa
    t = item(cat, "telemetry_tasks")
    assert t["state"] == "off" and t["current"] == "0 de 7 tarefas desativadas"
    assert item(cat, "windowed_opt")["available"] is False   # build 19045
    assert item(cat, "windowed_opt")["recommended"] is False
    assert item(cat, "timer_global")["available"] is False
    assert item(cat, "hags")["available"] is True             # driver 32.x = WDDM 3.2
    assert item(cat, "nagle")["current"] == "0 de 2 interface(s) com IP ajustada(s)"


def test_catalog_fast_with_fake(eng):
    t = time.monotonic()
    eng.catalog()
    assert time.monotonic() - t < 1.5


def test_catalog_never_raises(fs, eng):
    fs.reg_get = lambda *a: (_ for _ in ()).throw(RuntimeError("quebrado"))
    cat = eng.catalog()
    assert isinstance(cat, dict) and cat["groups"]
    for g in cat["groups"]:
        for it in g["items"]:
            assert it["state"] in VALID_STATES


# ---------------------------------------------------------------------------- registro
def test_apply_registry_backup_and_revert_restores_absent(fs, eng):
    r = eng.apply("mmcss_profile", True)
    assert r["ok"] and r["state"] == "on", r
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 10
    assert fs.val("HKLM", HKLM_MM, "NetworkThrottlingIndex") == 0xFFFFFFFF
    b = backup(eng)["mmcss_profile"]
    assert b["saved"]
    vals = {v["name"]: v for v in b["values"]}
    assert vals["SystemResponsiveness"]["absent"] is False and vals["SystemResponsiveness"]["data"] == 20
    assert vals["SystemResponsiveness"]["type"] == REG_DWORD
    assert vals["NetworkThrottlingIndex"]["absent"] is True
    assert item(eng.catalog(), "mmcss_profile")["backup"] is True

    r = eng.revert("mmcss_profile")
    assert r["ok"] and r["state"] == "off", r
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 20
    assert fs.reg_get("HKLM", HKLM_MM, "NetworkThrottlingIndex") is None   # voltou a ausente
    assert "mmcss_profile" not in backup(eng)


def test_backup_not_overwritten_on_second_apply(fs, eng):
    eng.apply("mmcss_profile", True)
    first = backup(eng)["mmcss_profile"]
    eng.apply("mmcss_profile", True)
    assert backup(eng)["mmcss_profile"] == first


def test_backup_written_before_change_and_partial_failure(fs, eng):
    fs.fail_after["reg_set"] = 1   # 1ª escrita ok, 2ª falha
    r = eng.apply("mmcss_profile", True)
    assert r["ok"] is False and "Falha" in r["msg"]
    assert "mmcss_profile" in backup(eng)      # backup já estava gravado
    fs.fail_after.clear()
    assert eng.revert("mmcss_profile")["ok"]
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 20
    assert fs.reg_get("HKLM", HKLM_MM, "NetworkThrottlingIndex") is None


def test_binary_and_string_values_restored(fs, eng):
    assert eng.apply("visual_fx", True)["ok"]
    assert fs.val("HKCU", r"Control Panel\Desktop", "UserPreferencesMask") == bytes.fromhex("9012038010000000")
    assert fs.val("HKCU", r"Control Panel\Desktop", "DragFullWindows") == "0"
    json.dumps(backup(eng))   # serializável
    assert eng.revert("visual_fx")["ok"]
    assert fs.val("HKCU", r"Control Panel\Desktop", "UserPreferencesMask") == bytes.fromhex("9E1E078012000000")
    assert fs.reg_get("HKCU", r"Control Panel\Desktop", "UserPreferencesMask")[1] == REG_BINARY
    assert fs.val("HKCU", r"Control Panel\Desktop", "DragFullWindows") == "1"
    assert fs.reg_get("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting") is None


def test_off_with_backup_restores_original(fs, eng):
    eng.apply("menu_delay", True)
    assert fs.val("HKCU", r"Control Panel\Desktop", "MenuShowDelay") == "100"
    r = eng.apply("menu_delay", False)
    assert r["ok"] and r["state"] == "off"
    assert fs.val("HKCU", r"Control Panel\Desktop", "MenuShowDelay") == "400"
    assert "menu_delay" not in backup(eng)


def test_off_without_backup_writes_windows_default(fs, eng):
    fs.set_reg("HKCU", r"Control Panel\Desktop", "MenuShowDelay", "0", REG_SZ)
    r = eng.apply("menu_delay", False)
    assert r["ok"] and fs.val("HKCU", r"Control Panel\Desktop", "MenuShowDelay") == "400"
    assert backup(eng)["menu_delay"]["values"][0]["data"] == "0"


def test_trim_off_refused(fs, eng):
    r = eng.apply("trim", False)
    assert r["ok"] is False and "padrão" in r["msg"]
    assert r["state"] == "on"
    assert "fsutil_set" not in fs.calls and "reg_set" not in fs.calls


def test_fsutil_items(fs, eng):
    r = eng.apply("last_access", True)
    assert r["ok"] and r["reboot"] is True
    assert fs.val("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate") == 1
    assert eng.revert("last_access")["ok"]
    assert fs.val("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate") == 0x80000002


def test_windowed_opt_preserves_other_keys_win11(tmp_path):
    fs = FakeSystem(build=22631)
    path = r"Software\Microsoft\DirectX\UserGpuPreferences"
    fs.set_reg("HKCU", path, "DirectXUserGlobalSettings", "VRROptimizeEnable=0;", REG_SZ)
    eng = AdvancedTweaks(system=fs, backup_path=str(tmp_path / "b.json"), settings_path=str(tmp_path / "s.json"))
    assert item(eng.catalog(), "windowed_opt")["available"] is True
    r = eng.apply("windowed_opt", True)
    assert r["ok"] and r["state"] == "on"
    assert fs.val("HKCU", path, "DirectXUserGlobalSettings") == "VRROptimizeEnable=0;SwapEffectUpgradeEnable=1;"
    assert eng.revert("windowed_opt")["ok"]
    assert fs.val("HKCU", path, "DirectXUserGlobalSettings") == "VRROptimizeEnable=0;"


def test_timer_global_win11(tmp_path):
    fs = FakeSystem(build=22631)
    eng = AdvancedTweaks(system=fs, backup_path=str(tmp_path / "b.json"), settings_path=str(tmp_path / "s.json"))
    r = eng.apply("timer_global", True)
    assert r["ok"] and r["reboot"] is True
    kp = r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel"
    assert fs.val("HKLM", kp, "GlobalTimerResolutionRequests") == 1
    assert eng.revert("timer_global")["ok"]
    assert fs.reg_get("HKLM", kp, "GlobalTimerResolutionRequests") is None


def test_unavailable_item_refused(fs, eng):
    r = eng.apply("timer_global", True)
    assert r["ok"] is False and "Windows 11" in r["msg"]


# ---------------------------------------------------------------------------- energia
def test_power_setting_backup_and_restore(fs, eng):
    r = eng.apply("core_parking", True)
    assert r["ok"] and r["state"] == "on"
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)] == [100, 10]
    assert "power_set_active" in fs.calls           # reaplica o plano ativo
    v = backup(eng)["core_parking"]["values"][0]
    assert v == {"kind": "power", "scheme": HIGH, "sub": SUB_PROCESSOR, "setting": CPMINCORES, "ac": 10, "dc": 10}
    assert eng.revert("core_parking")["ok"]
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)] == [10, 10]


def test_power_restores_ac_and_dc(fs, eng):
    fs.power[HIGH][(SUB_PCIEXPRESS, ASPM)] = [2, 2]
    eng.apply("pcie_aspm", True)
    assert fs.power[HIGH][(SUB_PCIEXPRESS, ASPM)] == [0, 2]
    eng.revert("pcie_aspm")
    assert fs.power[HIGH][(SUB_PCIEXPRESS, ASPM)] == [2, 2]


def test_plan_switch_and_restore_previous(fs, eng):
    r = eng.apply("plan_ultimate", True)
    assert r["ok"] and r["state"] == "on", r
    assert fs.active == ULTIMATE and ULTIMATE in fs.schemes
    b = backup(eng)["plan_ultimate"]["values"][0]
    assert b["kind"] == "scheme" and b["active"] == HIGH and b["created"] == ULTIMATE
    r = eng.revert("plan_ultimate")
    assert r["ok"] and r["state"] == "off"
    assert fs.active == HIGH
    assert ULTIMATE not in fs.schemes     # o plano criado pelo SysPulse é removido


def test_plan_reuses_existing_ultimate(fs, eng):
    fs.schemes["11111111-2222-3333-4444-555555555555"] = "Desempenho Máximo"
    fs.power["11111111-2222-3333-4444-555555555555"] = {k: list(v) for k, v in fs.power[HIGH].items()}
    assert eng.apply("plan_ultimate", True)["ok"]
    assert fs.active == "11111111-2222-3333-4444-555555555555"
    assert "power_duplicate" not in fs.calls
    assert eng.revert("plan_ultimate")["ok"]
    assert "11111111-2222-3333-4444-555555555555" in fs.schemes   # não foi criado por nós: fica


def test_plan_off_without_backup_goes_balanced(fs, eng):
    fs.schemes[ULTIMATE] = "Desempenho Máximo"
    fs.power[ULTIMATE] = {k: list(v) for k, v in fs.power[HIGH].items()}
    fs.active = ULTIMATE
    assert eng.apply("plan_ultimate", False)["ok"]
    assert fs.active == BALANCED


# ---------------------------------------------------------------------------- serviços/tarefas
def test_telemetry_service_and_policy(fs, eng):
    r = eng.apply("telemetry", True)
    assert r["ok"] and r["state"] == "on"
    assert fs.services["DiagTrack"] == (4, 0)
    assert "service_control" in fs.calls
    assert eng.revert("telemetry")["ok"]
    assert fs.services["DiagTrack"] == (2, 0)
    assert fs.reg_get("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry") is None


def test_tasks_only_existing_and_partial(fs, eng):
    fs.tasks[TELEMETRY_TASKS[0]] = False
    assert item(eng.catalog(), "telemetry_tasks")["state"] == "partial"
    r = eng.apply("telemetry_tasks", True)
    assert r["ok"] and r["state"] == "on"
    assert all(v is False for v in fs.tasks.values())
    assert len(backup(eng)["telemetry_tasks"]["values"]) == 7   # a inexistente não entra
    assert eng.revert("telemetry_tasks")["ok"]
    assert fs.tasks[TELEMETRY_TASKS[0]] is False and fs.tasks[TELEMETRY_TASKS[1]] is True


def test_nagle_dynamic_interfaces(fs, eng):
    r = eng.apply("nagle", True)
    assert r["ok"] and r["state"] == "on"
    ifs = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
    assert fs.val("HKLM", ifs + r"\{aaa}", "TCPNoDelay") == 1
    assert fs.val("HKLM", ifs + r"\{ccc}", "TcpAckFrequency") == 1
    assert fs.reg_get("HKLM", ifs + r"\{bbb}", "TCPNoDelay") is None
    assert eng.revert("nagle")["ok"]
    assert fs.reg_get("HKLM", ifs + r"\{aaa}", "TCPNoDelay") is None


def test_mem_compression_and_tcp(fs, eng):
    r = eng.apply("mem_compression", True)
    assert r["ok"] and fs.probe_data["mc"] is False and r["reboot"] is True
    assert eng.revert("mem_compression")["ok"]
    assert fs.probe_data["mc"] is True
    fs.probe_data["autotuning"] = "Disabled"
    eng.invalidate(probe=True)
    r = eng.apply("tcp_rss", True)
    assert r["ok"] and r["state"] == "on"
    assert eng.revert("tcp_rss")["ok"]
    assert fs.probe_data["autotuning"] == "Disabled"


def test_revert_all(fs, eng):
    for tid in ("mmcss_profile", "core_parking", "plan_ultimate", "game_dvr", "sysmain", "telemetry_tasks"):
        assert eng.apply(tid, True)["ok"], tid
    assert fs.active == ULTIMATE
    r = eng.revert_all()
    assert r["ok"] and r["count"] == 6 and r["errors"] == []
    assert backup(eng) == {}
    assert fs.active == HIGH
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)] == [10, 10]
    assert fs.val("HKCU", r"System\GameConfigStore", "GameDVR_Enabled") == 1
    assert fs.reg_get("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled") is None
    assert fs.services["SysMain"] == (2, 0)
    assert all(fs.tasks.values())
    assert eng.revert_all() == {"ok": True, "msg": "Nada a restaurar.", "count": 0, "errors": []}


def test_revert_all_reports_errors(fs, eng):
    eng.apply("mmcss_profile", True)
    eng.apply("menu_delay", True)
    fs.fail["reg_delete"] = PermissionError("negado")
    r = eng.revert_all()
    assert r["ok"] is False and r["count"] == 1 and len(r["errors"]) == 1
    assert "MMCSS" in r["errors"][0]
    assert "mmcss_profile" in backup(eng)       # backup mantido para nova tentativa


def test_revert_without_backup(eng):
    r = eng.revert("menu_delay")
    assert r["ok"] is False and "backup" in r["msg"]


# ---------------------------------------------------------------------------- permissões e erros
def test_non_admin(tmp_path):
    fs = FakeSystem(admin=False)
    eng = AdvancedTweaks(system=fs, backup_path=str(tmp_path / "b.json"), settings_path=str(tmp_path / "s.json"))
    r = eng.apply("mmcss_profile", True)
    assert r["ok"] is False and "administrador" in r["msg"]
    assert "reg_set" not in fs.calls
    assert eng.apply("menu_delay", True)["ok"]           # HKCU não exige admin
    assert eng.create_restore_point()["ok"] is False
    assert eng.msi_set(GPU_INST, True)["ok"] is False


def test_errors_are_ptbr_and_never_raise(fs, eng):
    fs.fail["reg_set"] = RuntimeError("boom")
    r = eng.apply("menu_delay", True)
    assert r["ok"] is False and r["msg"].startswith("Falha ao aplicar")
    fs.fail["reg_set"] = PermissionError()
    r = eng.apply("menu_delay", True)
    assert r["ok"] is False and "Acesso negado" in r["msg"]
    assert eng.apply("nao_existe", True)["ok"] is False
    fs.fail["power_set"] = adv.AdvError("powercfg recusou a alteração (código 1).")
    r = eng.apply("core_parking", True)
    assert r == {"ok": False, "msg": "powercfg recusou a alteração (código 1).", "reboot": False,
                 "state": "unknown", "current": ""}


def test_snapshot_failure_changes_nothing(fs, eng):
    orig = fs.reg_get

    def deny(hive, path, name):
        if name == "NetworkThrottlingIndex":
            raise PermissionError()
        return orig(hive, path, name)
    fs.reg_get = deny
    r = eng.apply("mmcss_profile", True)
    assert r["ok"] is False and "nada foi alterado" in r["msg"]
    assert "reg_set" not in fs.calls


def test_corrupted_backup_file(fs, eng):
    """Arquivo ilegível e sem .bak: nada é alterado nem sobrescrito; o catálogo avisa."""
    with open(eng.backup_path, "w", encoding="utf-8") as f:
        f.write("{corrompido")
    r = eng.apply("menu_delay", True)
    assert r["ok"] is False and r["msg"] == adv.BACKUP_DAMAGED_MSG
    assert "reg_set" not in fs.calls
    assert os.path.exists(eng.backup_path + ".corrompido")
    with open(eng.backup_path, encoding="utf-8") as f:
        assert f.read() == "{corrompido"          # o original danificado continua lá
    assert "backup_error" in eng.catalog()


# ---------------------------------------------------------------------------- restauração
def test_restore_point_ok(fs, eng):
    r = eng.create_restore_point()
    assert r["ok"] and fs.rp_desc == "SysPulse - antes dos ajustes"


def test_restore_point_24h_limit(fs, eng):
    fs.rp = {"ok": 1, "before": 6, "after": 6, "hr": None}
    r = eng.create_restore_point()
    assert r["ok"] is False and "24 horas" in r["msg"]


def test_restore_point_disabled(fs, eng):
    fs.set_reg("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore", "RPSessionInterval", 0, REG_DWORD)
    r = eng.create_restore_point()
    assert r["ok"] is False and "desativada" in r["msg"]
    assert fs.rp_calls == 0
    assert eng.catalog()["restore"]["enabled"] is False


def test_restore_point_error_code(fs, eng):
    fs.rp = {"ok": 0, "before": 5, "after": 5, "hr": -2147467259}
    r = eng.create_restore_point()
    assert r["ok"] is False and "0x80004005" in r["msg"]


# ---------------------------------------------------------------------------- diagnóstico / MSI
def test_diagnostics(fs, eng):
    d = eng.diagnostics()
    for k in ("dpc_pct", "isr_pct", "dpc_rate", "isr_rate", "hard_faults_s", "ctx_switch_s", "timer", "power_plan",
              "hags", "game_mode", "mem_compression", "trim", "pagefile", "msi"):
        assert k in d
    assert d["timer"] == {"current_ms": 1.0, "min_ms": 0.5, "max_ms": 15.625, "held": False, "autostart": False}
    assert d["power_plan"] == {"name": "Alto desempenho", "guid": HIGH}
    assert d["trim"] is True and d["game_mode"] is True and d["hags"] is False
    assert "Automático" in d["pagefile"]
    assert d["msi"] == [{"name": "NVIDIA GeForce RTX 3060", "cls": "Vídeo", "instance": GPU_INST, "msi": False,
                         "limit": 1, "read_only": False, "reason": None}]          # áudio fica de fora
    assert eng.diagnostics() is d               # cache de 2 s


def test_msi_set_and_revert(fs, eng):
    r = eng.msi_set(GPU_INST, True)
    assert r["ok"] and r["reboot"] is True
    p = r"SYSTEM\CurrentControlSet\Enum" + "\\" + GPU_INST + "\\" + adv.MSI_SUBKEY
    assert fs.val("HKLM", p, "MSISupported") == 1
    assert eng.diagnostics()["msi"][0]["msi"] is True
    bid = "msi:" + GPU_INST
    assert backup(eng)[bid]["values"][0]["absent"] is True
    assert eng.revert(bid)["ok"]
    assert fs.reg_get("HKLM", p, "MSISupported") is None


def test_msi_set_refuses_other_devices(fs, eng):
    for inst in (AUDIO_INST, r"PCI\VEN_FAKE\1", "", None):
        r = eng.msi_set(inst, True)
        assert r["ok"] is False and "não permitido" in r["msg"]
    assert "reg_set" not in fs.calls


def test_clean_desc():
    assert adv._clean_desc("@usbxhci.inf,%x%;Controlador %1 USB %2 - %3 (Microsoft);(Intel(R),3.0,1.0)") == \
        "Controlador Intel(R) USB 3.0 - 1.0 (Microsoft)"
    assert adv._clean_desc("Realtek PCIe FE") == "Realtek PCIe FE"


# ---------------------------------------------------------------------------- Appx / ferramentas
def test_appx_list_curated(fs, eng):
    lst = eng.appx_list()
    ids = {a["id"] for a in lst}
    assert "bingnews" in ids and "candycrush" in ids
    pkgs = " ".join(p for _, p, _, _ in adv.APPX).lower()
    for never in ("windowsstore", "storepurchaseapp", "desktopappinstaller", "windowscalculator", "photos",
                  "windowsterminal", "xbox", "vclibs", "net.native"):
        assert never not in pkgs
    news = next(a for a in lst if a["id"] == "bingnews")
    assert news["installed"] and news["package"].startswith("Microsoft.BingNews_")
    assert next(a for a in lst if a["id"] == "candycrush")["installed"]
    assert not next(a for a in lst if a["id"] == "maps")["installed"]


def test_appx_remove(fs, eng):
    r = eng.appx_remove("bingnews")
    assert r["ok"] and fs.removed == ["Microsoft.BingNews_4.1.0_x64__8wekyb3d8bbwe"]
    assert not next(a for a in eng.appx_list() if a["id"] == "bingnews")["installed"]
    assert eng.appx_remove("bingnews")["ok"] is False      # já removido
    assert eng.appx_remove("windowsstore")["ok"] is False  # fora da lista
    assert len(fs.removed) == 1


def test_open_tool(fs, eng):
    assert eng.open_tool("latencymon")["ok"]
    assert fs.urls == ["https://www.resplendence.com/latencymon"]
    r = eng.open_tool("https://malicioso.example")
    assert r["ok"] is False and fs.urls == ["https://www.resplendence.com/latencymon"]
    assert set(adv.TOOLS) == {"latencymon", "procexp", "autoruns", "rammap", "wpt", "capframex", "nvpi", "msiutil"}


# ---------------------------------------------------------------------------- timer 0,5 ms
def test_timer_res_hold_and_release(fs, eng):
    assert item(eng.catalog(), "timer_res")["state"] == "off"
    r = eng.apply("timer_res", True)
    assert r["ok"] and r["state"] == "on" and r["reboot"] is False
    assert fs.timer_requests == [(5000, True)]
    assert "atual 0,5 ms (mín 0,5 / máx 15,625)" == r["current"]
    assert eng.diagnostics()["timer"]["held"] is True
    assert not os.path.exists(eng.backup_path)            # nada persiste: sem backup
    r = eng.apply("timer_res", False)
    assert r["ok"] and r["state"] == "off"
    assert fs.timer_requests == [(5000, True), (5000, False)]


def test_timer_res_respects_device_minimum(fs, eng):
    fs.timer = [156250, 10000, 156250]      # aparelho só chega a 1 ms
    eng.apply("timer_res", True)
    assert fs.timer_requests[0] == (10000, True)
    eng.apply("timer_res", False)
    assert fs.timer_requests[-1] == (10000, False)


def test_timer_autostart_and_startup(fs, eng, monkeypatch):
    with open(eng.settings_path, "w", encoding="utf-8") as f:
        json.dump({"thresholds": {"gpu0.temp": [80, 90]}}, f)
    assert eng.timer_autostart(True)["ok"]
    with open(eng.settings_path, encoding="utf-8") as f:
        d = json.load(f)
    assert d == {"thresholds": {"gpu0.temp": [80, 90]}, "timer_res_on_start": True}
    assert eng.diagnostics()["timer"]["autostart"] is True
    assert item(eng.catalog(), "timer_res")["autostart"] is True
    # conftest define SYSPULSE_NO_ADV_STARTUP: nada é reaplicado
    assert eng.startup()["msg"] == "desativado" and fs.timer_requests == []
    monkeypatch.delenv("SYSPULSE_NO_ADV_STARTUP")
    eng2 = AdvancedTweaks(system=fs, backup_path=eng.backup_path, settings_path=eng.settings_path)
    assert eng2.startup()["ok"] and eng2.timer_held and fs.timer_requests == [(5000, True)]
    eng2.timer_hold(False)
    assert eng.timer_autostart(False)["ok"]
    eng3 = AdvancedTweaks(system=fs, backup_path=eng.backup_path, settings_path=eng.settings_path)
    eng3.startup()
    assert not eng3.timer_held


def test_timer_startup_never_raises(fs, eng, monkeypatch):
    monkeypatch.delenv("SYSPULSE_NO_ADV_STARTUP")
    eng.timer_autostart(True)
    fs.fail["timer_set"] = RuntimeError("x")
    r = eng.startup()
    assert r["ok"] is False and not eng.timer_held


def test_timer_measure(fs, eng):
    t = time.monotonic()
    r = eng.timer_measure()
    assert time.monotonic() - t < 1.0
    for k in ("avg_ms", "p99_ms", "min_ms", "max_ms", "resolution_ms"):
        assert k in r
    assert r["min_ms"] == 1.0 and r["max_ms"] == 1.45 and r["resolution_ms"] == 1.0


# ---------------------------------------------------------------------------- máquina real (só leitura)
def test_real_writes_are_blocked():
    rs = adv.RealSystem()
    for name in adv.RealSystem.WRITE_METHODS:
        with pytest.raises(AssertionError):
            getattr(rs, name)("x", "y", "z", 1, 4)


def test_real_timer_measure_short():
    """Só mede Sleep(1) (não pede resolução nenhuma)."""
    rs = adv.RealSystem()
    t = time.monotonic()
    vals = rs.sleep_measure(200, 0.8)
    assert vals and time.monotonic() - t < 1.0


def test_real_catalog_readonly(tmp_path):
    eng = AdvancedTweaks(backup_path=str(tmp_path / "b.json"), settings_path=str(tmp_path / "s.json"))
    cat = eng.catalog()
    assert len(cat["groups"]) == 9
    for g in cat["groups"]:
        for it in g["items"]:
            assert it["state"] in VALID_STATES
    d = eng.diagnostics()
    assert d["timer"]["max_ms"] and d["timer"]["held"] is False
    assert not os.path.exists(str(tmp_path / "b.json"))
