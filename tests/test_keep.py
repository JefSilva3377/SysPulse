"""Manter os ajustes ligados: lembrar, reaplicar ao abrir e ligar o timer."""
import os

import advanced
from tests.test_advanced import FakeSystem  # noqa: F401  (mesmo fake dos outros testes)


def _eng(tmp_path):
    fs = FakeSystem()
    eng = advanced.AdvancedTweaks(system=fs, backup_path=str(tmp_path / "b.json"),
                                  settings_path=str(tmp_path / "s.json"))
    return eng, fs


def test_keep_note_and_set(tmp_path):
    eng, fs = _eng(tmp_path)
    eng.keep_note("game_dvr", True)
    eng.keep_note("game_dvr", True)
    assert eng.keep_ids() == ["game_dvr"]
    eng.keep_note("game_dvr", False)
    assert eng.keep_ids() == []
    r = eng.keep_set(True)
    assert r["ok"] and eng.keep_on()
    assert eng._settings_load()["timer_res_on_start"] is True
    eng.keep_set(False)
    assert not eng.keep_on()


def test_reapply_kept_restores_undone_tweak(tmp_path):
    eng, fs = _eng(tmp_path)
    assert eng.apply("game_dvr", True)["ok"]
    eng.keep_note("game_dvr", True)
    # o Windows desfaz o ajuste
    eng.sys.reg_set("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 1, 4)
    eng.invalidate()
    r = eng.reapply_kept()
    assert r["done"] and not r["failed"]
    assert fs.val("HKCU", r"System\GameConfigStore", "GameDVR_Enabled") == 0
