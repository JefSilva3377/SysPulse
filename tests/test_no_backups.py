# -*- coding: utf-8 -*-
"""Modo padrão do app: backups automáticos DESLIGADOS (settings_store.backups_enabled() False).
O conftest liga SYSPULSE_FORCE_BACKUPS=1 para a suíte; aqui removemos a variável e apontamos
APPDATA para tmp_path. Nada toca a máquina: FakeSystem (advanced), _run falso (tweaks) e
winreg falso (backend)."""
import json
import os

import pytest

import advanced as adv
import backend
import settings_store
import tweaks
from advanced import (AdvancedTweaks, BALANCED, ULTIMATE, REG_DWORD, SUB_PROCESSOR, CPMINCORES, HKLM_MM,
                      NO_DEFAULT_MSG)
from conftest import ORIGINAL_API
from test_advanced import FakeSystem, HIGH, GPU_INST, item


@pytest.fixture
def noback(monkeypatch, tmp_path):
    monkeypatch.delenv("SYSPULSE_FORCE_BACKUPS", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    return tmp_path


@pytest.fixture
def fs():
    return FakeSystem()


@pytest.fixture
def eng(noback, fs):
    return AdvancedTweaks(system=fs, backup_path=str(noback / "adv" / "adv_backup.json"),
                          settings_path=str(noback / "adv" / "settings.json"))


def _files(d):
    out = []
    for root, _dirs, names in os.walk(str(d)):
        out.extend(os.path.join(root, n) for n in names)
    return sorted(out)


def _no_backup_files(eng):
    d = os.path.dirname(eng.backup_path)
    left = [f for f in _files(d) if os.path.basename(f).startswith("adv_backup")]
    assert left == [], left


# ---------------------------------------------------------------------------- settings_store
def test_backups_enabled_default_off(noback):
    p = str(noback / "s.json")
    assert settings_store.backups_enabled(p) is False
    settings_store.update("backups", "sim", p)
    assert settings_store.backups_enabled(p) is False          # só o booleano true religa
    settings_store.update("backups", True, p)
    assert settings_store.backups_enabled(p) is True
    settings_store.update("backups", False, p)
    assert settings_store.backups_enabled(p) is False


def test_backups_enabled_env_forces(noback, monkeypatch):
    p = str(noback / "s.json")
    monkeypatch.setenv("SYSPULSE_FORCE_BACKUPS", "1")
    assert settings_store.backups_enabled(p) is True
    monkeypatch.setenv("SYSPULSE_FORCE_BACKUPS", "0")
    assert settings_store.backups_enabled(p) is False


# ---------------------------------------------------------------------------- Avançado
def test_catalog_says_backups_off(eng):
    cat = eng.catalog()
    assert cat["backups"] is False
    assert set(cat["no_off"]) == {"game_mode", "tcp_rss", "trim"}
    assert "backup_error" not in cat
    assert not any(it["backup"] for g in cat["groups"] for it in g["items"])


def test_apply_writes_no_backup_file(eng, fs):
    for tid in ("mmcss_profile", "game_dvr", "plan_ultimate", "telemetry", "sysmain"):
        assert eng.apply(tid, True)["ok"], tid
    assert fs.active == ULTIMATE
    _no_backup_files(eng)
    assert not os.path.exists(eng.backup_path + ".lock")
    assert item(eng.catalog(), "mmcss_profile")["backup"] is False


def test_damaged_old_backup_is_ignored_and_untouched(eng, fs):
    os.makedirs(os.path.dirname(eng.backup_path), exist_ok=True)
    with open(eng.backup_path, "w", encoding="utf-8") as f:
        f.write("{corrompido")
    cat = eng.catalog()
    assert "backup_error" not in cat
    r = eng.apply("mmcss_profile", True)
    assert r["ok"], r
    with open(eng.backup_path, encoding="utf-8") as f:
        assert f.read() == "{corrompido"                         # nem lido, nem regravado
    assert sorted(os.listdir(os.path.dirname(eng.backup_path))) == ["adv_backup.json"]


def test_off_uses_windows_defaults(eng, fs):
    assert eng.apply("mmcss_profile", True)["ok"]
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 10
    r = eng.apply("mmcss_profile", False)
    assert r["ok"] and r["state"] == "off"
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 20
    assert fs.val("HKLM", HKLM_MM, "NetworkThrottlingIndex") == 10
    _no_backup_files(eng)


def test_revert_without_backup_goes_to_default(eng, fs):
    assert eng.apply("win32prio", True)["ok"]
    r = eng.revert("win32prio")
    assert r["ok"] and "padrão do Windows" in r["msg"] and r["state"] == "off"
    assert fs.val("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation") == 2
    _no_backup_files(eng)


def test_no_off_items_refuse_with_clear_message(eng, fs):
    r = eng.apply("trim", False)
    assert r["ok"] is False and "padrão" in r["msg"]
    eng._by_id["game_mode"].no_off_msg = None
    r = eng.revert("game_mode")
    assert r["ok"] is False and r["msg"] == NO_DEFAULT_MSG
    assert "reg_set" not in fs.calls and "reg_delete" not in fs.calls


def test_revert_all_resets_applied_items(eng, fs):
    fs.power_defaults[HIGH] = {(SUB_PROCESSOR, CPMINCORES): (10, 10)}
    for tid in ("mmcss_profile", "game_dvr", "core_parking", "sysmain", "plan_ultimate"):
        assert eng.apply(tid, True)["ok"], tid
    assert fs.active == ULTIMATE
    r = eng.revert_all()
    assert r["ok"] is True, r
    # o plano vai primeiro (→ Equilibrado); depois os de energia são lidos no Equilibrado, já no padrão
    assert r["count"] == 4 and r["errors"] == []
    assert "ao padrão do Windows" in r["msg"]
    assert fs.active == BALANCED                                  # plano criado pelo SysPulse → Equilibrado
    assert fs.val("HKLM", HKLM_MM, "SystemResponsiveness") == 20
    assert fs.val("HKCU", r"System\GameConfigStore", "GameDVR_Enabled") == 1
    assert fs.services["SysMain"][0] == 2
    assert ULTIMATE in fs.schemes                                 # nada é apagado
    _no_backup_files(eng)
    again = eng.revert_all()
    assert again["ok"] and again["count"] == 0 and "Nada a restaurar" in again["msg"]


def test_revert_all_resets_any_ultimate_plan(eng, fs):
    # o Windows dá um GUID novo a cada cópia do plano oculto: vale o nome
    other = "11111111-2222-3333-4444-555555555555"
    fs.schemes[other] = "Ultimate Performance"
    fs.power[other] = {k: list(v) for k, v in fs.power[HIGH].items()}
    fs.active = other
    r = eng.revert_all()
    assert r["ok"] is True and fs.active == BALANCED
    assert other in fs.schemes                                    # nada é apagado


def test_revert_all_keeps_custom_plan(eng, fs):
    other = "11111111-2222-3333-4444-555555555555"
    fs.schemes[other] = "Meu plano"
    fs.power[other] = {k: list(v) for k, v in fs.power[HIGH].items()}
    fs.active = other
    r = eng.revert_all()
    assert fs.active == other
    assert "power_set_active" not in fs.calls


def test_revert_all_reports_items_needing_admin(noback):
    fs = FakeSystem(admin=False)
    fs.set_reg("HKLM", HKLM_MM, "SystemResponsiveness", 10, REG_DWORD)   # aplicado antes, como admin
    e = AdvancedTweaks(system=fs, backup_path=str(noback / "b.json"), settings_path=str(noback / "s.json"))
    r = e.revert_all()
    assert r["ok"] is False and r["count"] == 0
    assert any("MMCSS" in x and "administrador" in x for x in r["errors"])
    assert "não puderam" in r["msg"] or "não pôde" in r["msg"]


def test_msi_off_deletes_value_without_backup(eng, fs):
    p = r"SYSTEM\CurrentControlSet\Enum" + "\\" + GPU_INST + "\\" + adv.MSI_SUBKEY
    assert eng.msi_set(GPU_INST, True)["ok"]
    assert fs.val("HKLM", p, "MSISupported") == 1
    r = eng.msi_set(GPU_INST, False)
    assert r["ok"] and r["reboot"] and "padrão do driver" in r["msg"]
    assert fs.reg_get("HKLM", p, "MSISupported") is None
    _no_backup_files(eng)


# ---------------------------------------------------------------------------- boot (bcdedit)
class BootRun:
    def __init__(self, ps_out=("0", 0)):
        self.calls = []
        self.ps_out = ps_out

    def __call__(self, cmd, timeout=15):
        self.calls.append(list(cmd))
        if cmd[0] == "powershell":
            return self.ps_out
        if cmd[0] == "manage-bde":
            return "Status da Proteção:    Proteção Desativada\r\n", 0
        return "", 0

    @property
    def changes(self):
        return [c for c in self.calls if c[0] == "bcdedit" and c[1] in ("/set", "/deletevalue", "/timeout", "/export")]


@pytest.fixture
def boot(noback, monkeypatch):
    data = noback / "programdata"
    monkeypatch.setattr(tweaks, "DATA_DIR", str(data))
    monkeypatch.setattr(tweaks, "_SESSION", {"exported": None})
    monkeypatch.setattr(tweaks, "_BITLOCKER", {"t": 0.0, "on": None})

    def install(**kw):
        fr = BootRun(**kw)
        monkeypatch.setattr(tweaks, "_run", fr)
        return fr
    install.data = data
    return install


def test_boot_apply_without_export_or_backup(boot):
    fr = boot()
    for t in tweaks.BOOT_TWEAKS:
        fr.calls.clear()
        assert tweaks.boot_tweak_set(t["id"], True)["ok"], t["id"]
        assert fr.changes == t["apply"], t["id"]
        assert not any(c[:2] == ["bcdedit", "/enum"] for c in fr.calls)
    assert _files(boot.data) == []                                 # sem bcd-*.bak e sem boot_backup.json


def test_boot_revert_uses_windows_defaults(boot):
    fr = boot()
    for tid, cmds in tweaks.BOOT_DEFAULTS.items():
        if cmds is None or cmds == "hyperv":
            continue
        fr.calls.clear()
        r = tweaks.boot_tweak_set(tid, False)
        assert r["ok"], (tid, r)
        assert fr.changes == cmds, tid
    assert _files(boot.data) == []


def test_boot_defaults_values():
    d = tweaks.BOOT_DEFAULTS
    assert set(d) == {t["id"] for t in tweaks.BOOT_TWEAKS}
    assert d["timeout"] == [["bcdedit", "/timeout", "30"]]
    assert d["nx"] == [["bcdedit", "/set", "nx", "OptIn"]]
    assert d["dynamictick"] == [["bcdedit", "/deletevalue", "disabledynamictick"]]
    assert d["hpet"] is None and d["bootmenupolicy"] is None


@pytest.mark.parametrize("tid", ["hpet", "bootmenupolicy"])
def test_boot_revert_refused_when_applied_is_the_default(boot, tid):
    fr = boot()
    r = tweaks.boot_tweak_set(tid, False)
    assert r["ok"] is False and r["msg"] == tweaks.BOOT_ALREADY_DEFAULT_MSG
    assert fr.changes == []


@pytest.mark.parametrize("ps_out,expected", [
    (("0\r\n", 0), [["bcdedit", "/deletevalue", "hypervisorlaunchtype"]]),
    (("2\r\n", 0), [["bcdedit", "/set", "hypervisorlaunchtype", "auto"]]),
])
def test_boot_hypervisor_revert_depends_on_features(boot, ps_out, expected):
    fr = boot(ps_out=ps_out)
    r = tweaks.boot_tweak_set("hypervisor", False)
    assert r["ok"], r
    assert fr.changes == expected


@pytest.mark.parametrize("ps_out", [("", 1), ("erro", 0)])
def test_boot_hypervisor_revert_refused_when_features_unknown(boot, ps_out):
    fr = boot(ps_out=ps_out)
    r = tweaks.boot_tweak_set("hypervisor", False)
    assert r["ok"] is False and "nada foi alterado" in r["msg"]
    assert fr.changes == []


def test_boot_bitlocker_check_still_runs(boot, monkeypatch):
    fr = boot()
    monkeypatch.setattr(tweaks, "_bitlocker_on", lambda: True)
    r = tweaks.boot_tweak_set("dynamictick", True)
    assert r["ok"] is False and r["msg"] == tweaks.BITLOCKER_MSG
    assert fr.changes == []


# ---------------------------------------------------------------------------- inicialização
def test_startup_remove_without_backup_file(api, noback, monkeypatch):
    order = []
    monkeypatch.setattr(backend.winreg, "OpenKey", lambda *a: object())
    monkeypatch.setattr(backend.winreg, "CloseKey", lambda k: None)
    monkeypatch.setattr(backend.winreg, "QueryValueEx", lambda k, n: (order.append("query") or ("x.exe", 1)))
    monkeypatch.setattr(backend.winreg, "DeleteValue", lambda k, n: order.append("delete"))
    monkeypatch.setattr(backend, "_startup_backup_add", lambda e: pytest.fail("gravou backup"))
    r = ORIGINAL_API["startup_remove"](api, "HKCU|MeuApp")
    assert r == {"ok": True, "msg": "MeuApp removido da inicialização."}
    assert order == ["query", "delete"]
    assert not os.path.exists(os.path.join(str(noback / "appdata"), "SysPulse", "startup_backup.json"))
