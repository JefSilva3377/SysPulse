# -*- coding: utf-8 -*-
"""Testes do settings_store.py. Sempre em tmp_path (nunca o %APPDATA% real)."""
import json
import os
import threading

import settings_store


def test_missing_file_returns_empty(tmp_path):
    p = tmp_path / "nada" / "settings.json"
    assert settings_store.load(p) == {}
    assert settings_store.get("x", 7, path=p) == 7


def test_corrupt_file_tolerated_and_overwritten(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{isto não é json", encoding="utf-8")
    assert settings_store.load(p) == {}
    settings_store.update("a", 1, p)
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": 1}
    p.write_text("[1, 2, 3]", encoding="utf-8")  # JSON válido mas não-dict
    assert settings_store.load(p) == {}


def test_unknown_keys_kept_and_unicode(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"futuro": {"x": [1, 2]}, "thresholds": {"a": 1}}), encoding="utf-8")
    settings_store.update_many({"timer_res_on_start": True, "nome": "ação"}, p)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d == {"futuro": {"x": [1, 2]}, "thresholds": {"a": 1}, "timer_res_on_start": True, "nome": "ação"}
    assert "ação" in p.read_text(encoding="utf-8")  # ensure_ascii=False, como antes
    assert settings_store.get("thresholds", path=p) == {"a": 1}
    # nenhum temporário sobrando
    assert sorted(f for f in os.listdir(tmp_path) if f.endswith(".tmp")) == []


def test_default_path_honors_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings_store.default_path() == os.path.join(str(tmp_path), "SysPulse", "settings.json")
    settings_store.update("k", "v")
    assert json.loads((tmp_path / "SysPulse" / "settings.json").read_text(encoding="utf-8")) == {"k": "v"}
    assert settings_store.get("k") == "v"


def test_concurrent_updates_lose_nothing(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"keep": 1}), encoding="utf-8")
    n, per = 20, 10
    start = threading.Barrier(n)
    errors = []

    def worker(i):
        try:
            start.wait()
            for j in range(per):
                settings_store.update("t%d_%d" % (i, j), i * 100 + j, p)
                settings_store.load(p)  # leituras concorrentes não podem quebrar nada
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert errors == []
    d = settings_store.load(p)
    assert d["keep"] == 1
    for i in range(n):
        for j in range(per):
            assert d["t%d_%d" % (i, j)] == i * 100 + j
    assert len(d) == n * per + 1


def test_sensors_and_advanced_share_file(tmp_path):
    """sensors.py ("thresholds") e advanced.py ("timer_res_on_start") gravando ao mesmo tempo."""
    import advanced
    from sensors import SensorHub

    p = str(tmp_path / "settings.json")
    hub = SensorHub(settings_path=p, providers=[])
    eng = advanced.AdvancedTweaks(backup_path=str(tmp_path / "b.json"), settings_path=p)
    errors = []

    def thr():
        try:
            for k in range(30):
                with hub._lock:
                    hub._thresholds["s%d" % k] = {"warn": 1.0, "crit": 2.0}
                hub._save_thresholds()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def timer():
        try:
            for k in range(30):
                assert eng.timer_autostart(k % 2 == 0)["ok"]
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=thr), threading.Thread(target=timer)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert errors == []
    d = settings_store.load(p)
    assert len(d["thresholds"]) == 30
    assert d["timer_res_on_start"] is False  # última gravação: k=29
