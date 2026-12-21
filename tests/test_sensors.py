# -*- coding: utf-8 -*-
"""Testes do sensors.py (SensorHub). Somente leitura; settings.json sempre em tmp_path."""
import json

import sensors
from sensors import Provider, SensorHub, _lhm_reading, _reading


class FakeProvider(Provider):
    def __init__(self, pid, readings, interval=sensors.INTERVAL):
        super().__init__()
        self.id = pid
        self.interval = interval
        self.readings = readings

    def sample(self):
        self.ok = True
        self.msg = "ok"
        r = self.readings
        return r() if callable(r) else list(r)


class Boom(Provider):
    id = "acpi"

    def sample(self):
        raise RuntimeError("falhou")


def _hub(tmp_path, providers):
    return SensorHub(settings_path=str(tmp_path / "settings.json"), providers=providers)


def test_merge_priority_isolation_and_json(tmp_path):
    a = FakeProvider("lhm", [_reading("cpu.load", "cpu", "CPU", "load", "Carga", 50.0, "%"),
                             _reading("cpu.package.temp", "cpu", "CPU", "temp", "Pacote", 60.0, "°C")])
    b = FakeProvider("pdh", [_reading("cpu.load", "cpu", "CPU", "load", "Carga", 10.0, "%")])
    h = _hub(tmp_path, [a, Boom(), b])
    h.sample_once()
    s = h.sensors()
    json.dumps(s)
    vals = {x["id"]: x["value"] for x in s["sensors"]}
    assert vals["cpu.load"] == 50.0            # lhm vence pdh
    assert s["cpu_temp_available"] is True
    src = {x["id"]: x for x in s["sources"]}
    assert src["acpi"]["ok"] is False and "falhou" in src["acpi"]["msg"]
    assert src["pdh"]["ok"] is True
    t = next(x for x in s["sensors"] if x["id"] == "cpu.package.temp")
    assert (t["warn"], t["crit"], t["level"]) == (80.0, 95.0, "ok")


def test_history_alignment_and_late_sensor(tmp_path):
    n = {"i": 0}

    def gen():
        n["i"] += 1
        out = [_reading("gpu0.temp", "gpu", "G", "temp", "T", 40.0 + n["i"], "°C")]
        if n["i"] >= 3:
            out.append(_reading("gpu0.fan", "gpu", "G", "fan", "F", 30.0, "%"))
        return out

    h = _hub(tmp_path, [FakeProvider("nvidia-smi", gen)])
    for _ in range(5):
        h.sample_once()
    hist = h.sensor_history(["gpu0.temp", "gpu0.fan", "nao.existe"], 3600)
    assert len(hist["t"]) == 5
    assert hist["series"]["gpu0.temp"] == [41.0, 42.0, 43.0, 44.0, 45.0]
    assert hist["series"]["gpu0.fan"] == [None, None, 30.0, 30.0, 30.0]
    assert hist["series"]["nao.existe"] == [None] * 5
    s = {x["id"]: x for x in h.sensors()["sensors"]}
    assert (s["gpu0.temp"]["min"], s["gpu0.temp"]["max"], s["gpu0.temp"]["avg"]) == (41.0, 45.0, 43.0)
    assert h.sensor_reset_minmax()["ok"]
    s = {x["id"]: x for x in h.sensors()["sensors"]}
    assert s["gpu0.temp"]["min"] == s["gpu0.temp"]["max"] == 45.0


def test_thresholds_persist_and_alerts(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{isto não é json", encoding="utf-8")
    h = _hub(tmp_path, [FakeProvider("nvidia-smi", [_reading("gpu0.temp", "gpu", "G", "temp", "T", 85.0, "°C")])])
    h.sample_once()
    s = h.sensors()
    assert s["alerts"][0]["level"] == "warn" and s["alerts"][0]["since"] > 0
    assert h.sensor_set_thresholds("gpu0.temp", 90, 80)["ok"] is False
    assert h.sensor_set_thresholds("gpu0.temp", 50, 70)["ok"] is True
    assert h.sensors()["alerts"][0]["level"] == "crit"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["thresholds"]["gpu0.temp"] == {"warn": 50.0, "crit": 70.0}
    # outro hub relê o arquivo
    h2 = _hub(tmp_path, [])
    assert h2._thr("gpu0.temp") == (50.0, 70.0)
    assert h.sensor_set_thresholds("gpu0.temp", None, None)["ok"]
    assert h.sensors()["alerts"][0]["level"] == "warn"


def test_lhm_mapping():
    used = set()
    r = _lhm_reading("cpu", 0, "Xeon", "CPU Package", "Temperature", 55.0, used)
    assert r["id"] == "cpu.package.temp"
    assert _lhm_reading("cpu", 0, "Xeon", "CPU Core #4", "Temperature", 50.0, used)["id"] == "cpu.core3.temp"
    assert _lhm_reading("cpu", 0, "Xeon", "CPU Total", "Load", 12.0, used)["id"] == "cpu.load"
    assert _lhm_reading("cpu", 1, "Xeon", "CPU Package", "Temperature", 50.0, used)["id"] == "cpu1.package.temp"
    assert _lhm_reading("cpu", 0, "Xeon", "CPU Core #1 Distance to TjMax", "Temperature", 40.0, used) is None
    assert _lhm_reading("memory", 0, "RAM", "Memory Used", "Data", 2.0, used)["value"] == 2048.0
    assert _lhm_reading("board", 0, "NCT", "Fan #1", "Fan", 900, used)["id"] == "board.fan_1.fan"
    assert _lhm_reading("board", 0, "NCT", "Fan #1", "Control", 40, used)["id"] == "board.fan_1.fanpct"
    assert _lhm_reading("board", 0, "NCT", "Fan #1", "Fan", 950, used)["id"] != "board.fan_1.fan"
    assert _lhm_reading("board", 0, "NCT", "x", "Throughput", 1, used) is None


def test_nvidia_parsing(monkeypatch):
    p = sensors.NvidiaSmiProvider(use_nvml=False)
    p.exe = "nvidia-smi"
    monkeypatch.setattr(sensors, "_run", lambda cmd, timeout=8: (
        "0, NVIDIA GeForce RTX 3060, 50.10, 34, 61.98, 32, 1807, 7501, 3535, [N/A]\n", 0))
    res = {r["id"]: r["value"] for r in p.run()}
    assert p.ok
    assert res["gpu0.temp"] == 50.1 and res["gpu0.vram"] == 3535.0 and res["gpu0.mem_temp"] is None


class _FakeNvml:
    def __init__(self, gpus):
        self.gpus = gpus

    def read(self):
        return None if self.gpus is None else [dict(g) for g in self.gpus]


def test_nvidia_via_nvml_spawns_nothing(monkeypatch):
    """Com NVML, nenhuma amostra abre o nvidia-smi; se a NVML falhar, volta ao nvidia-smi."""
    calls = []
    monkeypatch.setattr(sensors, "_run", lambda cmd, timeout=8: calls.append(cmd) or (
        "0, NVIDIA GeForce RTX 3060, 50.10, 34, 61.98, 32, 1807, 7501, 3535, [N/A]\n", 0))
    p = sensors.NvidiaSmiProvider(use_nvml=False)
    p.exe = "nvidia-smi"
    p.nvml = _FakeNvml([{"index": 0, "name": "RTX", "temp": 47.0, "fan": 0.0, "power": 18.9, "util": 3.0,
                         "clock_gr": 217, "clock_mem": 405, "mem_used": 1015, "mem_temp": None}])
    res = {r["id"]: r["value"] for r in p.run()}
    assert p.ok and not calls
    assert res["gpu0.temp"] == 47.0 and res["gpu0.vram"] == 1015.0 and res["gpu0.clock_core"] == 217.0
    assert "gpu0.mem_temp" not in res  # sem sensor de memória: não cria a série
    p.nvml = _FakeNvml(None)  # driver reiniciado / NVML indisponível
    res = {r["id"]: r["value"] for r in p.run()}
    assert len(calls) == 1 and res["gpu0.temp"] == 50.1 and p.nvml is None


def test_public_methods_never_raise(tmp_path):
    h = _hub(tmp_path, [])
    assert h.sensor_history(None, "abc") == {"t": [], "series": {}}
    assert h.sensor_set_thresholds("", 1, 2)["ok"] is False
    assert h.sensor_set_thresholds("x", "abc", 2)["ok"] is False
    st = h.lhm_status()
    assert set(st) == {"available", "dll", "msg"}
    json.dumps(h.sensors())


def test_real_hub_smoke(tmp_path):
    h = SensorHub(settings_path=str(tmp_path / "settings.json"))
    try:
        h.sample_once()
        h.sample_once()
        s = h.sensors()
        json.dumps(s)
        ids = {x["id"] for x in s["sensors"]}
        assert "cpu.load" in ids and "memory.load" in ids
        assert {x["id"] for x in s["sources"]} == {"nvidia-smi", "storage", "lhm", "lhm-wmi", "acpi", "pdh"}
    finally:
        h.stop()
