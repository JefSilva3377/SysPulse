"""Perfil: exportar as configurações e aplicá-las num PC novo."""
import json

import advanced
from tests.test_advanced import FakeSystem


def _eng(tmp_path, name="s.json"):
    return advanced.AdvancedTweaks(system=FakeSystem(), backup_path=str(tmp_path / "b.json"),
                                   settings_path=str(tmp_path / name))


def test_export_then_new_pc_gets_pending_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(advanced.AdvancedTweaks, "profile_dirs", staticmethod(lambda: [str(tmp_path)]))
    old = _eng(tmp_path, "old.json")
    old.keep_note("game_dvr", True)
    old.keep_note("game_mode", True)
    old.keep_set(True)
    r = old.profile_export()
    assert r["ok"] and r["count"] >= 2
    data = json.load(open(tmp_path / "perfil.json", encoding="utf-8"))
    assert data["app"] == "SysPulse" and "game_dvr" in data["keep"] and data["keep_on_start"] is True
    assert old.profile_pending() is None            # o PC que exportou já está com o perfil

    new = _eng(tmp_path, "new.json")                # PC novo: settings vazio
    pend = new.profile_pending()
    assert pend is not None
    ids = new.profile_load(pend)
    assert "game_dvr" in ids and new.keep_on()
    assert new._settings_load()["timer_res_on_start"] is True
    assert new.profile_pending() is None            # não aplica de novo na próxima abertura
    rep = new.reapply_kept()
    assert not rep["failed"]


def test_profile_ignores_unknown_ids(tmp_path):
    eng = _eng(tmp_path)
    ids = eng.profile_load({"app": "SysPulse", "keep": ["game_dvr", "nao_existe"], "created": "x"})
    assert ids == ["game_dvr"]


def test_invalid_profile_rejected(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"foo": 1}', encoding="utf-8")
    try:
        advanced.AdvancedTweaks.profile_read(str(p))
    except advanced.AdvError:
        pass
    else:
        raise AssertionError("perfil inválido aceito")
