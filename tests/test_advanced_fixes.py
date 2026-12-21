# -*- coding: utf-8 -*-
"""Correções de robustez de advanced.py: backup durável/travado, padrões de energia reais,
MSI em controladores de boot, travas, cache com geração, tipos de registro e textos.
Tudo sobre o FakeSystem de test_advanced.py e arquivos em tmp_path."""
import json
import os
import threading
import time

import pytest

import advanced as adv
from advanced import (AdvancedTweaks, REG_BINARY, REG_DWORD, REG_SZ, REG_MULTI_SZ, REG_QWORD,
                      SUB_PROCESSOR, CPMINCORES, CPMINCORES1, PROCTHROTTLEMIN, SUB_PCIEXPRESS, ASPM,
                      TELEMETRY_TASKS, HKLM_MM)
from test_advanced import FakeSystem, HIGH, GPU_INST, backup, item

REG_NONE = 0
NVME_INST = r"PCI\VEN_144D&DEV_A808&SUBSYS_A801144D&REV_00\4&1f2c3d4e&0&0008"
AHCI_INST = r"PCI\VEN_8086&DEV_A282&SUBSYS_86941043&REV_00\3&11583659&0&B8"
DISKDIAG = r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector"


def mk(tmp_path, fs=None, name="adv_backup.json"):
    return AdvancedTweaks(system=fs or FakeSystem(), backup_path=str(tmp_path / name),
                          settings_path=str(tmp_path / "settings.json"))


@pytest.fixture
def fs():
    return FakeSystem()


@pytest.fixture
def eng(fs, tmp_path):
    return mk(tmp_path, fs)


# ---------------------------------------------------------------------------- 1. backup durável
def test_unreadable_backup_refuses_every_write(fs, eng):
    assert eng.apply("mmcss_profile", True)["ok"]          # 1ª gravação: ainda não há .bak
    assert not os.path.exists(eng.backup_path + ".bak")
    with open(eng.backup_path, "w", encoding="utf-8") as f:
        f.write('{"mmcss_profile": {"values": [')         # danificado
    fs.calls.clear()
    for r in (eng.apply("menu_delay", True), eng.apply("mmcss_profile", False), eng.revert("mmcss_profile"),
              eng.revert_all(), eng.msi_set(GPU_INST, True)):
        assert r["ok"] is False and r["msg"] == adv.BACKUP_DAMAGED_MSG, r
    assert not any(c in fs.calls for c in ("reg_set", "reg_delete"))
    with open(eng.backup_path, encoding="utf-8") as f:
        assert f.read() == '{"mmcss_profile": {"values": ['    # nunca sobrescrito
    assert os.path.exists(eng.backup_path + ".corrompido")
    cat = eng.catalog()
    assert "danificado" in cat["backup_error"] and cat["groups"]
    # timer_res não usa backup: continua funcionando
    assert eng.apply("timer_res", True)["ok"]
    eng.apply("timer_res", False)


def test_backup_with_unexpected_structure_is_damaged(eng):
    with open(eng.backup_path, "w", encoding="utf-8") as f:
        json.dump({"menu_delay": "texto"}, f)
    r = eng.apply("menu_delay", True)
    assert r["ok"] is False and r["msg"] == adv.BACKUP_DAMAGED_MSG


def test_corrupt_main_falls_back_to_bak(fs, eng):
    assert eng.apply("mmcss_profile", True)["ok"]
    assert eng.apply("menu_delay", True)["ok"]
    with open(eng.backup_path + ".bak", encoding="utf-8") as f:
        assert set(json.load(f)) == {"mmcss_profile"}       # cópia do arquivo bom anterior
    with open(eng.backup_path, "w", encoding="utf-8") as f:
        f.write("lixo")
    cat = eng.catalog()
    assert "backup_error" not in cat
    assert item(cat, "mmcss_profile")["backup"] is True
    assert eng.revert("mmcss_profile")["ok"]
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 20
    assert os.path.exists(eng.backup_path + ".corrompido")
    assert backup(eng) == {}                                # arquivo principal reescrito, legível


def test_missing_backup_is_empty_not_error(eng):
    assert eng._load_backup() == {} and eng._backup_error is None
    assert "backup_error" not in eng.catalog()


def test_atomic_write_leaves_no_temp_files(eng, tmp_path):
    for tid in ("mmcss_profile", "menu_delay", "game_dvr"):
        assert eng.apply(tid, True)["ok"]
    left = sorted(os.listdir(tmp_path))
    assert not [n for n in left if n.endswith(".tmp")], left


def test_two_engines_interleaved_do_not_lose_entries(tmp_path):
    e1, e2 = mk(tmp_path, FakeSystem()), mk(tmp_path, FakeSystem())
    orig = e1._snapshot
    state = {"done": False}

    def snap(t):
        if not state["done"]:
            state["done"] = True
            assert e2.apply("menu_delay", True)["ok"]   # a outra instância grava no meio
        return orig(t)
    e1._snapshot = snap
    assert e1.apply("mmcss_profile", True)["ok"]
    assert set(backup(e1)) == {"mmcss_profile", "menu_delay"}


def test_two_engines_in_parallel_threads(tmp_path):
    e1, e2 = mk(tmp_path, FakeSystem()), mk(tmp_path, FakeSystem())
    a = ["mmcss_profile", "mmcss_games", "game_dvr", "ad_id", "suggestions", "menu_delay"]
    b = ["startup_delay", "visual_fx", "bing_search", "win32prio", "sysmain", "telemetry"]
    res = []

    def run(e, ids):
        for i in ids:
            res.append((i, e.apply(i, True)))
    ts = [threading.Thread(target=run, args=(e1, a)), threading.Thread(target=run, args=(e2, b))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert all(r["ok"] for _, r in res), res
    assert set(backup(e1)) == set(a) | set(b)
    # e cada uma reverte só o que é dela, sem apagar as entradas da outra
    assert e2.revert("sysmain")["ok"]
    assert set(backup(e1)) == (set(a) | set(b)) - {"sysmain"}


def test_backup_lock_busy_changes_nothing(fs, eng, monkeypatch):
    monkeypatch.setattr(adv, "_BACKUP_LOCK_TIMEOUT", 0.2)
    os.makedirs(os.path.dirname(eng.backup_path), exist_ok=True)
    lk = adv._FileLock(eng.backup_path + ".lock", 1.0)
    assert lk.acquire()
    try:
        r = eng.apply("menu_delay", True)
        assert r["ok"] is False and r["msg"] == adv.BACKUP_BUSY_MSG
        assert "reg_set" not in fs.calls
    finally:
        lk.release()
    assert eng.apply("menu_delay", True)["ok"]


# ---------------------------------------------------------------------------- 2. padrões de energia
def test_power_off_uses_active_scheme_default(fs, eng):
    assert fs.active == HIGH
    fs.power[HIGH][(SUB_PROCESSOR, PROCTHROTTLEMIN)] = [100, 5]
    fs.power_defaults[HIGH] = {(SUB_PROCESSOR, PROCTHROTTLEMIN): (50, 5)}
    r = eng.apply("proc_min_100", False)
    assert r["ok"] and r["state"] == "off", r
    assert fs.power[HIGH][(SUB_PROCESSOR, PROCTHROTTLEMIN)] == [50, 5]     # não o 5 fixo do Equilibrado
    assert backup(eng)["proc_min_100"]["values"][0]["ac"] == 100


def test_power_off_refused_when_default_is_already_optimized(fs, eng):
    fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)] = [100, 100]
    fs.power_defaults[HIGH] = {(SUB_PROCESSOR, CPMINCORES): (100, 100)}   # Alto desempenho: sem estacionamento
    r = eng.apply("core_parking", False)
    assert r["ok"] is False and "padrão do Windows já é" in r["msg"] and r["state"] == "on"
    assert "power_set" not in fs.calls
    assert not os.path.exists(eng.backup_path)


def test_power_off_falls_back_when_default_unreadable(fs, eng):
    fs.power[HIGH][(SUB_PCIEXPRESS, ASPM)] = [0, 0]
    r = eng.apply("pcie_aspm", False)
    assert r["ok"] and fs.power[HIGH][(SUB_PCIEXPRESS, ASPM)] == [1, 0]


def test_core_parking_hybrid_e_cores(fs, eng):
    fs.hybrid = True
    for s in fs.power:
        fs.power[s][(SUB_PROCESSOR, CPMINCORES1)] = [0, 0]
    r = eng.apply("core_parking", True)
    assert r["ok"] and r["state"] == "on"
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)][0] == 100
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)][0] == 100
    assert {v["setting"] for v in backup(eng)["core_parking"]["values"]} == {CPMINCORES, CPMINCORES1}
    assert eng.revert("core_parking")["ok"]
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)] == [0, 0]
    # sem padrão legível para os E-cores: recusa sem mexer em nada
    fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES)] = [100, 100]
    fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)] = [100, 100]
    fs.calls.clear()
    r = eng.apply("core_parking", False)
    assert r["ok"] is False and "padrão do Windows" in r["msg"]
    assert "power_set" not in fs.calls
    # com os padrões do plano (P-cores 100%, E-cores 0%): volta ao padrão e informa
    fs.power_defaults[HIGH] = {(SUB_PROCESSOR, CPMINCORES): (100, 100), (SUB_PROCESSOR, CPMINCORES1): (0, 0)}
    r = eng.apply("core_parking", False)
    assert r["ok"] and "padrão do Windows restaurado" in r["msg"], r
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)][0] == 0


def test_core_parking_ignores_e_cores_on_non_hybrid(fs, eng):
    fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)] = [0, 0]
    assert eng.apply("core_parking", True)["ok"]
    assert len(backup(eng)["core_parking"]["values"]) == 1
    assert fs.power[HIGH][(SUB_PROCESSOR, CPMINCORES1)] == [0, 0]


# ---------------------------------------------------------------------------- 3. MSI
def _add_storage(fs):
    for inst, cls, name in ((NVME_INST, "{4d36e97b-e325-11ce-bfc1-08002be10318}", "Controladora NVMe"),
                            (AHCI_INST, "{4d36e96a-e325-11ce-bfc1-08002be10318}", "Controlador SATA AHCI")):
        p = r"SYSTEM\CurrentControlSet\Enum" + "\\" + inst
        fs.set_reg("HKLM", p, "ClassGUID", cls, REG_SZ)
        fs.set_reg("HKLM", p, "DeviceDesc", name, REG_SZ)
        fs.keys.add(("HKLM", (p + r"\Control").lower()))


def test_msi_set_refuses_boot_storage(fs, eng):
    _add_storage(fs)
    lst = {d["instance"]: d for d in eng.diagnostics()["msi"]}
    for inst in (NVME_INST, AHCI_INST):
        assert lst[inst]["read_only"] is True and "disco de boot" in lst[inst]["reason"]
        for on in (True, False):
            r = eng.msi_set(inst, on)
            assert r["ok"] is False and "impedir o Windows de iniciar" in r["msg"] and r["reboot"] is False
    assert lst[GPU_INST]["read_only"] is False and lst[GPU_INST]["reason"] is None
    assert "reg_set" not in fs.calls
    assert not os.path.exists(eng.backup_path)


def test_msi_enable_requires_interrupt_support(fs, eng):
    fs.irq[GPU_INST] = 0x1                       # só interrupção por linha
    r = eng.msi_set(GPU_INST, True)
    assert r["ok"] is False and "não informa suporte a MSI" in r["msg"]
    assert "reg_set" not in fs.calls
    assert eng.msi_set(GPU_INST, False)["ok"]   # desligar continua permitido
    fs.irq[GPU_INST] = 0x3
    r = eng.msi_set(GPU_INST, True)
    assert r["ok"] and "ponto de restauração" in r["msg"] and "Reinicie o PC para aplicar." in r["msg"]


# ---------------------------------------------------------------------------- 4/5. travas e cache
def test_concurrent_apply_and_catalog(fs, eng):
    stop = threading.Event()
    errors, cats = [], []

    def reader():
        while not stop.is_set():
            try:
                c = eng.catalog()
                assert c["groups"] and "error" not in c
                cats.append(c)
            except Exception as e:  # noqa: BLE001
                errors.append(e)
    th = threading.Thread(target=reader)
    th.start()
    try:
        for _ in range(3):
            for tid in ("core_parking", "pcie_aspm", "mmcss_profile", "menu_delay", "telemetry_tasks"):
                r = eng.apply(tid, True)
                assert r["ok"] and r["state"] == "on", (tid, r)
            for tid in ("core_parking", "pcie_aspm", "mmcss_profile", "menu_delay", "telemetry_tasks"):
                r = eng.apply(tid, False)
                assert r["ok"] and r["state"] == "off", (tid, r)
    finally:
        stop.set()
        th.join(30)
    assert not errors and cats
    assert backup(eng) == {}


def test_cache_discards_value_read_before_invalidate(fs, eng):
    orig = fs.power_get
    calls = {"n": 0}

    def racy(scheme, sub, setting):
        v = orig(scheme, sub, setting)                 # leitura antiga...
        calls["n"] += 1
        if calls["n"] == 1:
            fs.power[scheme][(sub, setting)][0] = 100  # ...e um apply termina no meio
            eng.invalidate()
        return v
    fs.power_get = racy
    assert eng.power_get(SUB_PROCESSOR, CPMINCORES) == (10, 10)
    assert eng.power_get(SUB_PROCESSOR, CPMINCORES) == (100, 10)   # sem valor velho no cache


def test_probe_discards_stale_result(fs, eng):
    gate, started = threading.Event(), threading.Event()
    orig = fs.probe

    def slow():
        d = orig()
        if not started.is_set():
            started.set()
            gate.wait(5)
        return d
    fs.probe = slow
    eng.probe_start()
    assert started.wait(5)
    fs.probe_data["autotuning"] = "Disabled"
    eng.invalidate(probe=True)          # alteração terminou enquanto o PowerShell lia
    gate.set()
    assert eng.probe(wait=10)["autotuning"] == "Disabled"


def test_create_restore_point_holds_lock(fs, eng):
    seen = {}

    def rp(desc):
        th = threading.Thread(target=lambda: seen.setdefault("free", eng._lock.acquire(blocking=False)))
        th.start()
        th.join()
        return {"ok": 1, "before": 5, "after": 6, "hr": None}
    fs.restore_point = rp
    assert eng.create_restore_point()["ok"]
    assert seen["free"] is False


def test_appx_remove_does_not_hold_main_lock(fs, eng):
    seen = {}

    def rm(full):
        def probe():
            ok = eng._lock.acquire(blocking=False)
            seen["free"] = ok
            if ok:
                eng._lock.release()
        th = threading.Thread(target=probe)
        th.start()
        th.join()
        fs.packages = [p for p in fs.packages if p["PackageFullName"] != full]
    fs.appx_remove = rm
    assert eng.appx_remove("bingnews")["ok"]
    assert seen["free"] is True


# ---------------------------------------------------------------------------- 6. padrões
def test_telemetry_tasks_off_keeps_diskdiag_disabled(fs, eng):
    for p in fs.tasks:
        fs.tasks[p] = False
    r = eng.apply("telemetry_tasks", False)
    assert r["ok"] and r["state"] == "off", r
    assert fs.tasks[DISKDIAG] is False
    assert all(v for p, v in fs.tasks.items() if p != DISKDIAG)
    assert r["current"] == "1 de 7 tarefas desativadas"


def test_game_mode_has_no_off(fs, eng):
    r = eng.apply("game_mode", False)
    assert r["ok"] is False and "padrão do Windows" in r["msg"]
    assert "reg_set" not in fs.calls and "reg_delete" not in fs.calls
    fs.set_reg("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 0, REG_DWORD)
    assert eng.apply("game_mode", True)["ok"]
    r = eng.apply("game_mode", False)            # com backup: volta exatamente ao original
    assert r["ok"] and fs.val("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled") == 0


# ---------------------------------------------------------------------------- 7. tipos de registro
@pytest.mark.parametrize("rtype,data", [
    (REG_NONE, b"\x01\x02\xff"),
    (REG_NONE, None),
    (REG_MULTI_SZ, ["C:\\a.sys 0 0", "D:\\b.sys 16 32"]),
    (REG_QWORD, 0x1_2345_6789_ABCD),
    (REG_BINARY, b"\x00\x10"),
    (5, b"\x00\x00\x00\x01"),          # REG_DWORD_BIG_ENDIAN vem como bytes
])
def test_registry_snapshot_roundtrip(fs, eng, rtype, data):
    t = {"kind": "reg", "hive": "HKCU", "path": r"Software\SysPulseTeste", "name": "V"}
    fs.set_reg("HKCU", t["path"], "V", data, rtype)
    snap = json.loads(json.dumps(eng._snapshot(t)))        # passa pelo arquivo JSON
    if isinstance(data, bytes):
        assert snap["enc"] == "hex"
    fs.set_reg("HKCU", t["path"], "V", "outro", REG_SZ)
    eng._restore(snap)
    assert fs.reg_get("HKCU", t["path"], "V") == (data, rtype)


def test_registry_restore_legacy_binary_without_marker(fs, eng):
    s = {"kind": "reg", "hive": "HKCU", "path": r"Software\SysPulseTeste", "name": "B", "absent": False,
         "type": REG_BINARY, "data": "0a0b"}
    eng._restore(s)
    assert fs.reg_get("HKCU", s["path"], "B") == (b"\x0a\x0b", REG_BINARY)


def test_service_delayed_autostart_restored(fs, eng):
    fs.services["DiagTrack"] = (2, 1)
    assert eng.apply("telemetry", True)["ok"]
    assert fs.services["DiagTrack"] == (4, 0)
    assert backup(eng)["telemetry"]["values"][1]["delayed"] == 1
    assert eng.revert("telemetry")["ok"]
    assert fs.services["DiagTrack"] == (2, 1)


# ---------------------------------------------------------------------------- 8/9. versões
def test_appx_gethelp_kept_on_windows_11(tmp_path):
    fs = FakeSystem(build=22631)
    fs.packages.append({"Name": "Microsoft.GetHelp", "PackageFullName": "Microsoft.GetHelp_10_x64__8wekyb3d8bbwe"})
    eng = mk(tmp_path, fs)
    assert "gethelp" not in {a["id"] for a in eng.appx_list()}
    assert eng.appx_remove("gethelp")["ok"] is False and fs.removed == []
    eng10 = mk(tmp_path, FakeSystem(build=19045), "b10.json")
    assert "gethelp" in {a["id"] for a in eng10.appx_list()}


def test_windowed_opt_requires_22h2(tmp_path):
    eng = mk(tmp_path, FakeSystem(build=22000))
    it = item(eng.catalog(), "windowed_opt")
    assert it["available"] is False and "22H2" in it["note"]
    assert eng.apply("windowed_opt", True)["ok"] is False
    eng2 = mk(tmp_path, FakeSystem(build=22621), "b2.json")
    assert item(eng2.catalog(), "windowed_opt")["available"] is True


# ---------------------------------------------------------------------------- 10. textos
def test_ptbr_texts(fs, eng, tmp_path):
    cat = eng.catalog()
    assert item(cat, "timer_res")["name"] == "Resolução do timer 0,5 ms (Timer Resolution)"
    assert "vale só para o próprio SysPulse" in item(cat, "timer_res")["why"]
    assert "autoajuste" in item(cat, "tcp_rss")["current"]
    blob = json.dumps(cat, ensure_ascii=False)
    for bad in ("stutter)", "categoria High", "boost", "autotuning", "2019+", "sérios", "WDDM 2.7+", " > "):
        if bad == "stutter)":
            assert "engasgos (stutter)" in blob
            continue
        assert bad not in blob, bad
    r = mk(tmp_path, FakeSystem(admin=False), "na.json").apply("mmcss_profile", True)
    assert "selo “Usuário padrão” no topo" in r["msg"]
    r = eng.apply("last_access", True)
    assert r["msg"].endswith("Reinicie o PC para aplicar.")


def test_partial_apply_message(fs, eng):
    orig = fs.reg_set

    def picky(hive, path, name, data, rtype):
        if name == "NetworkThrottlingIndex":
            return                                    # o Windows "ignora" esta escrita
        orig(hive, path, name, data, rtype)
    fs.reg_set = picky
    r = eng.apply("mmcss_profile", True)
    assert r["ok"] is False and r["msg"] == "O Windows aplicou a alteração só em parte." and r["state"] == "partial"


def test_catalog_error_text(fs, eng, monkeypatch):
    monkeypatch.setattr(eng.sys, "is_admin", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    cat = eng.catalog()
    assert cat["error"].startswith("Não foi possível carregar a lista de ajustes:")


def test_real_power_default_and_probes_readonly():
    """Leituras reais (sem escrita): padrão do plano Equilibrado, CPU híbrida e suporte de interrupção."""
    rs = adv.RealSystem()
    d = rs.power_default(adv.BALANCED, SUB_PROCESSOR, PROCTHROTTLEMIN)
    assert d is None or (0 <= d[0] <= 100)
    assert rs.cpu_hybrid() in (True, False)
    assert rs.pci_interrupt_support(r"PCI\VEN_FFFF&DEV_FFFF\nao-existe") is None
