# -*- coding: utf-8 -*-
"""Testes de tweaks.py. `tweaks._run` é SEMPRE substituído por um dublê nestes testes;
nenhum bcdedit/net real é executado."""
import pytest

import tweaks

RISKS = {"low", "medium", "high"}

# Saída realista de `bcdedit /enum {current}` em Windows 10 pt-BR
BCD_CURRENT = """
Carregador de Inicialização do Windows
-------------------
identificador           {current}
device                  partition=C:
path                    \\WINDOWS\\system32\\winload.efi
description             Windows 10
locale                  pt-BR
inherit                 {bootloadersettings}
recoverysequence        {5a1d2b1c-1234-4a5b-9c8d-0123456789ab}
displaymessageoverride  Recovery
recoveryenabled         Yes
isolatedcontext         Yes
allowedinmemorysettings 0x15000075
osdevice                partition=C:
systemroot              \\WINDOWS
resumeobject            {7c6e4d2a-4321-4b5a-8c9d-0123456789ab}
nx                      OptOut
bootmenupolicy          Standard
hypervisorlaunchtype    Off
disabledynamictick      Yes
useplatformtick         Yes
bootux                  Disabled
quietboot               Yes
tpmbootentropy          ForceDisable
"""

BCD_CURRENT_DEFAULTS = """
Carregador de Inicialização do Windows
-------------------
identificador           {current}
device                  partition=C:
path                    \\WINDOWS\\system32\\winload.efi
description             Windows 10
locale                  pt-BR
inherit                 {bootloadersettings}
displayorder            {current}
                        {9f25ee7c-e7a7-11e9-b9a0-aabbccddeeff}
nx                      OptIn
bootmenupolicy          Legacy
hypervisorlaunchtype    Auto
useplatformclock        Yes
"""

BCD_BOOTMGR = """
Gerenciador de Inicialização do Windows
--------------------
identificador           {bootmgr}
device                  partition=\\Device\\HarddiskVolume1
path                    \\EFI\\MICROSOFT\\BOOT\\BOOTMGFW.EFI
description             Windows Boot Manager
locale                  pt-BR
inherit                 {globalsettings}
default                 {current}
resumeobject            {7c6e4d2a-4321-4b5a-8c9d-0123456789ab}
displayorder            {current}
toolsdisplayorder       {memdiag}
timeout                 0
"""

BCD_BOOTMGR_30 = BCD_BOOTMGR.replace("timeout                 0", "timeout                 30")

BCD_GLOBAL = """
Configurações Globais
--------------------
identificador           {globalsettings}
inherit                 {dbgsettings}
                        {emssettings}
                        {badmemory}
custom:16000067         Yes
custom:16000069         Yes
"""

ACCESS_DENIED = "O armazenamento de dados de configuração da inicialização não pôde ser aberto.\r\nAcesso negado.\r\n"


class FakeRun:
    """Dublê de tweaks._run: devolve saídas por store para /enum e grava tudo que é chamado."""

    def __init__(self, stores=None, responses=None):
        self.stores = stores or {}
        self.responses = responses or {}  # tuple(cmd) -> (out, rc)
        self.calls = []

    def __call__(self, cmd, timeout=15):
        self.calls.append(list(cmd) if not isinstance(cmd, str) else cmd)
        key = tuple(cmd) if not isinstance(cmd, str) else cmd
        if key in self.responses:
            return self.responses[key]
        if isinstance(cmd, list) and len(cmd) == 3 and cmd[:2] == ["bcdedit", "/enum"]:
            if cmd[2] in self.stores:
                return self.stores[cmd[2]], 0
            return ACCESS_DENIED, 1
        return "", 0


    @property
    def changes(self):
        """Só os comandos que alteram o BCD (sem as leituras /enum)."""
        return [c for c in self.calls if not (isinstance(c, list) and c[:2] == ["bcdedit", "/enum"])]


@pytest.fixture
def fake_run(monkeypatch, tmp_path):
    # backup de valores originais numa pasta temporária; BitLocker/exportação (pré-checagem)
    # são testados em test_safety.py
    monkeypatch.setattr(tweaks, "DATA_DIR", str(tmp_path / "syspulse_data"))
    monkeypatch.setattr(tweaks, "_preflight", lambda: None)

    def install(stores=None, responses=None):
        if stores is None:
            stores = {"{current}": BCD_CURRENT_DEFAULTS, "{bootmgr}": BCD_BOOTMGR_30, "{globalsettings}": BCD_GLOBAL}
        fr = FakeRun(stores, responses)
        monkeypatch.setattr(tweaks, "_run", fr)
        return fr
    return install


def _tweak(tid):
    return next(t for t in tweaks.BOOT_TWEAKS if t["id"] == tid)


def _status_map(res):
    return {i["id"]: i for i in res["items"]}


# ============================================================================
# BOOT_TWEAKS: definição
# ============================================================================
class TestBootTweaksDefinition:
    def test_ids_unique(self):
        ids = [t["id"] for t in tweaks.BOOT_TWEAKS]
        assert len(ids) == len(set(ids))
        assert len(ids) >= 10

    def test_each_has_required_fields(self):
        for t in tweaks.BOOT_TWEAKS:
            for k in ("id", "label", "desc", "risk", "apply", "revert", "check"):
                assert k in t, f"{t.get('id')}: falta {k}"
            assert t["risk"] in RISKS
            assert t["label"] and t["desc"]
            assert isinstance(t["apply"], list) and t["apply"]
            assert isinstance(t["revert"], list) and t["revert"]
            for cmd in t["apply"] + t["revert"]:
                assert isinstance(cmd, list) and cmd[0] == "bcdedit", cmd
                assert cmd[1] in ("/set", "/deletevalue", "/timeout"), cmd
            store, key, expected = t["check"]
            assert store in ("{current}", "{bootmgr}", "{globalsettings}")
            assert isinstance(key, str) and key
            assert expected is None or (isinstance(expected, str) and expected == expected.lower())

    def test_apply_and_revert_differ(self):
        for t in tweaks.BOOT_TWEAKS:
            assert t["apply"] != t["revert"], t["id"]

    def test_contract_ids(self):
        ids = {t["id"] for t in tweaks.BOOT_TWEAKS}
        assert {"hpet", "dynamictick", "timeout", "nx", "hypervisor"} <= ids
        assert _tweak("nx")["risk"] == "high"
        assert _tweak("hypervisor")["risk"] == "high"

    def test_spool_dir_is_under_system32(self):
        assert tweaks.SPOOL_DIR.lower().endswith(r"system32\spool\printers")

    def test_dangerous_functions_exist_but_are_not_called(self):
        from conftest import ORIGINAL_TWEAKS
        assert callable(ORIGINAL_TWEAKS["clear_print_queue"])
        assert callable(ORIGINAL_TWEAKS["close_browsers"])
        assert isinstance(tweaks.BROWSER_EXES, list) and "chrome.exe" in tweaks.BROWSER_EXES


# ============================================================================
# _parse_bcd
# ============================================================================
class TestParseBcd:
    def test_parses_portuguese_output(self, fake_run):
        fr = fake_run({"{current}": BCD_CURRENT})
        d = tweaks._parse_bcd("{current}")
        assert fr.calls == [["bcdedit", "/enum", "{current}"]]
        assert d["identificador"] == "{current}"
        assert d["nx"] == "optout"
        assert d["hypervisorlaunchtype"] == "off"
        assert d["disabledynamictick"] == "yes"
        assert d["bootmenupolicy"] == "standard"
        assert d["tpmbootentropy"] == "forcedisable"
        assert d["path"] == "\\windows\\system32\\winload.efi"
        assert d["description"] == "windows 10"
        assert "useplatformclock" not in d
        # linha de traços e cabeçalho não viram chaves quebradas
        assert not any(k.startswith("---") for k in d)

    def test_continuation_lines_and_custom_keys(self, fake_run):
        fake_run({"{globalsettings}": BCD_GLOBAL, "{current}": BCD_CURRENT_DEFAULTS})
        g = tweaks._parse_bcd("{globalsettings}")
        assert g["custom:16000067"] == "yes"
        assert g["custom:16000069"] == "yes"
        assert "custom:16000068" not in g
        c = tweaks._parse_bcd("{current}")
        assert c["displayorder"] == "{current}"  # linha de continuação (só GUID) não vira chave
        assert "{9f25ee7c-e7a7-11e9-b9a0-aabbccddeeff}" not in c

    def test_returns_none_on_failure(self, fake_run):
        fake_run({})  # nenhum store conhecido → rc 1
        assert tweaks._parse_bcd("{current}") is None

    def test_empty_output_ok(self, fake_run):
        fake_run(responses={("bcdedit", "/enum", "{current}"): ("", 0)})
        assert tweaks._parse_bcd("{current}") == {}


# ============================================================================
# boot_tweaks_status
# ============================================================================
class TestBootTweaksStatus:
    def test_not_admin_is_unreadable_and_calls_nothing(self, fake_run):
        fr = fake_run({"{current}": BCD_CURRENT})
        res = tweaks.boot_tweaks_status(False)
        assert fr.calls == []
        assert res["readable"] is False and res["is_admin"] is False
        assert len(res["items"]) == len(tweaks.BOOT_TWEAKS)
        for it in res["items"]:
            assert it["applied"] is None
            assert it["current"] == ""
            assert it["risk"] in RISKS
            assert set(it) == {"id", "label", "desc", "risk", "applied", "current"}

    def test_admin_all_applied(self, fake_run):
        fr = fake_run({"{current}": BCD_CURRENT, "{bootmgr}": BCD_BOOTMGR, "{globalsettings}": BCD_GLOBAL})
        res = tweaks.boot_tweaks_status(True)
        assert res["readable"] is True and res["is_admin"] is True
        assert sorted(c[2] for c in fr.calls) == sorted(["{current}", "{bootmgr}", "{globalsettings}"])
        m = _status_map(res)
        # yes
        assert m["dynamictick"]["applied"] is True and m["dynamictick"]["current"] == "yes"
        assert m["platformtick"]["applied"] is True
        assert m["quietboot"]["applied"] is True
        assert m["bootlogo"]["applied"] is True and m["bootspinner"]["applied"] is True
        # valores específicos (optout / off / disabled / standard / forcedisable / 0)
        assert m["nx"]["applied"] is True and m["nx"]["current"] == "optout"
        assert m["hypervisor"]["applied"] is True and m["hypervisor"]["current"] == "off"
        assert m["bootux"]["applied"] is True
        assert m["bootmenupolicy"]["applied"] is True
        assert m["tpmentropy"]["applied"] is True
        assert m["timeout"]["applied"] is True and m["timeout"]["current"] == "0"
        # expected=None: aplicado quando a chave NÃO existe
        assert m["hpet"]["applied"] is True and m["hpet"]["current"] == "(não definido)"
        # chave ausente com expected definido → não aplicado
        assert m["bootmsgs"]["applied"] is False and m["bootmsgs"]["current"] == "(não definido)"

    def test_admin_defaults_not_applied(self, fake_run):
        fake_run({"{current}": BCD_CURRENT_DEFAULTS, "{bootmgr}": BCD_BOOTMGR_30, "{globalsettings}": BCD_GLOBAL})
        m = _status_map(tweaks.boot_tweaks_status(True))
        assert m["nx"]["applied"] is False and m["nx"]["current"] == "optin"
        assert m["hypervisor"]["applied"] is False and m["hypervisor"]["current"] == "auto"
        assert m["bootmenupolicy"]["applied"] is False and m["bootmenupolicy"]["current"] == "legacy"
        assert m["hpet"]["applied"] is False and m["hpet"]["current"] == "yes"  # chave presente → não aplicado
        assert m["timeout"]["applied"] is False and m["timeout"]["current"] == "30"
        for tid in ("dynamictick", "platformtick", "bootux", "quietboot", "tpmentropy", "bootmsgs"):
            assert m[tid]["applied"] is False, tid
            assert m[tid]["current"] == "(não definido)", tid
        assert m["bootlogo"]["applied"] is True  # globalsettings ainda tem custom:16000067

    def test_admin_but_bcd_unreadable(self, fake_run):
        # bcdedit falha (ex.: UAC/filtro) mesmo com is_admin=True → readable False, tudo None
        fr = fake_run({})
        res = tweaks.boot_tweaks_status(True)
        assert res["readable"] is False and res["is_admin"] is True
        assert len(fr.calls) == 1  # para no primeiro store que falha
        assert all(i["applied"] is None and i["current"] == "" for i in res["items"])

    def test_partial_store_failure(self, fake_run):
        fake_run({"{current}": BCD_CURRENT})  # {bootmgr} falha
        res = tweaks.boot_tweaks_status(True)
        assert res["readable"] is False
        assert all(i["applied"] is None for i in res["items"])

    def test_yes_synonyms_and_spaces(self, fake_run):
        cur = "identificador {current}\ndisabledynamictick      Sim\nuseplatformtick   true\nquietboot  On\nbootux  dis abled\n"
        fake_run({"{current}": cur, "{bootmgr}": BCD_BOOTMGR, "{globalsettings}": BCD_GLOBAL})
        m = _status_map(tweaks.boot_tweaks_status(True))
        assert m["dynamictick"]["applied"] is True
        assert m["platformtick"]["applied"] is True
        assert m["quietboot"]["applied"] is True
        assert m["bootux"]["applied"] is True  # espaços removidos antes da comparação


# ============================================================================
# boot_tweak_set
# ============================================================================
class TestBootTweakSet:
    def test_unknown_id(self, fake_run):
        fr = fake_run()
        r = tweaks.boot_tweak_set("nao_existe", True)
        assert r["ok"] is False and "desconhecido" in r["msg"].lower()
        assert fr.calls == []

    @pytest.mark.parametrize("tid,enable,argv", [
        ("dynamictick", True, ["bcdedit", "/set", "disabledynamictick", "yes"]),
        ("dynamictick", False, ["bcdedit", "/deletevalue", "disabledynamictick"]),
        ("nx", True, ["bcdedit", "/set", "nx", "OptOut"]),
        ("nx", False, ["bcdedit", "/set", "nx", "OptIn"]),
        ("hypervisor", True, ["bcdedit", "/set", "hypervisorlaunchtype", "off"]),
        ("hypervisor", False, ["bcdedit", "/set", "hypervisorlaunchtype", "auto"]),
        ("hpet", True, ["bcdedit", "/deletevalue", "useplatformclock"]),
        ("hpet", False, ["bcdedit", "/set", "useplatformclock", "true"]),
        ("timeout", True, ["bcdedit", "/timeout", "0"]),
        ("timeout", False, ["bcdedit", "/timeout", "30"]),
        ("bootlogo", True, ["bcdedit", "/set", "{globalsettings}", "custom:16000067", "true"]),
        ("bootlogo", False, ["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000067"]),
    ])
    def test_argv_and_ok(self, fake_run, tid, enable, argv):
        fr = fake_run()
        r = tweaks.boot_tweak_set(tid, enable)
        assert fr.changes == [argv]
        assert r["ok"] is True
        assert ("aplicado" if enable else "revertido") in r["msg"]
        assert "Reinicie" in r["msg"]
        assert _tweak(tid)["label"] in r["msg"]

    def test_all_tweaks_apply_and_revert_run_exactly_their_commands(self, fake_run):
        # sem valor original salvo a reversão usa a lista "revert"; depois de aplicar, usa o original
        for t in tweaks.BOOT_TWEAKS:
            fr = fake_run()
            assert tweaks.boot_tweak_set(t["id"], False)["ok"] is True
            assert fr.changes == t["revert"]
            fr = fake_run()
            assert tweaks.boot_tweak_set(t["id"], True)["ok"] is True
            assert fr.changes == t["apply"]

    @pytest.mark.parametrize("out", [
        "O elemento de dados não foi localizado.\r\nNão foi possível localizar o elemento.\r\n",
        "The specified element data type could not be found.\r\n",
        "Element not found.\r\n",
    ])
    def test_deletevalue_on_missing_key_is_tolerated(self, fake_run, out):
        cmd = ("bcdedit", "/deletevalue", "disabledynamictick")
        fr = fake_run(responses={cmd: (out, 1)})
        r = tweaks.boot_tweak_set("dynamictick", False)
        assert fr.calls == [list(cmd)]
        assert r["ok"] is True, r

    def test_deletevalue_real_error_is_reported(self, fake_run):
        cmd = ("bcdedit", "/deletevalue", "disabledynamictick")
        fake_run(responses={cmd: ("Linha 1\r\nFalha genérica do bcdedit.\r\n", 1)})
        r = tweaks.boot_tweak_set("dynamictick", False)
        assert r["ok"] is False
        assert r["msg"] == "Falha genérica do bcdedit."

    def test_set_missing_key_message_is_not_tolerated(self, fake_run):
        # a tolerância vale só para /deletevalue
        cmd = ("bcdedit", "/set", "disabledynamictick", "yes")
        fake_run(responses={cmd: ("Element not found.\r\n", 1)})
        r = tweaks.boot_tweak_set("dynamictick", True)
        assert r["ok"] is False and r["msg"] == "Element not found."

    @pytest.mark.parametrize("out", [
        "O armazenamento de dados de configuração da inicialização não pôde ser aberto.\r\nAcesso negado.\r\n",
        "The boot configuration data store could not be opened.\r\nAccess is denied.\r\n",
        "A required privilege is not held by the client.\r\n",
    ])
    def test_access_denied_normalized(self, fake_run, out):
        cmd = ("bcdedit", "/set", "nx", "OptOut")
        fake_run(responses={cmd: (out, 1)})
        r = tweaks.boot_tweak_set("nx", True)
        assert r["ok"] is False
        assert r["msg"] == "Acesso negado. Execute como administrador."

    def test_empty_output_error_uses_code(self, fake_run):
        cmd = ("bcdedit", "/set", "nx", "OptOut")
        fake_run(responses={cmd: ("   \r\n", 7)})
        r = tweaks.boot_tweak_set("nx", True)
        assert r["ok"] is False and r["msg"] == "código 7"

    def test_run_exception_rc_minus_one(self, fake_run):
        cmd = ("bcdedit", "/set", "nx", "OptOut")
        fake_run(responses={cmd: ("[WinError 2] arquivo não encontrado", -1)})
        r = tweaks.boot_tweak_set("nx", True)
        assert r["ok"] is False and "WinError" in r["msg"]

    def test_bool_coercion_of_enable(self, fake_run):
        fr = fake_run()
        tweaks.boot_tweak_set("dynamictick", 0)
        assert fr.calls == [["bcdedit", "/deletevalue", "disabledynamictick"]]


# ============================================================================
# _run (real, mas com comando inofensivo) – verifica contrato (texto, rc)
# ============================================================================
class TestRunHelper:
    def test_returns_text_and_rc(self):
        out, rc = tweaks._run(["cmd", "/c", "echo", "ola"], timeout=10)
        assert rc == 0 and "ola" in out

    def test_failure_rc(self):
        out, rc = tweaks._run(["cmd", "/c", "exit", "3"], timeout=10)
        assert rc == 3 and isinstance(out, str)

    def test_missing_executable(self):
        out, rc = tweaks._run(["programa_que_nao_existe_syspulse.exe"], timeout=5)
        assert rc == -1 and isinstance(out, str)
