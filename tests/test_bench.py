# -*- coding: utf-8 -*-
"""Testes rápidos de bench.py. Nada aqui escreve fora de tmp_path; o único teste que
roda carga real (cpu_single) é cancelado em ~1,5 s e confere que não sobra processo filho."""
import json
import os
import time

import psutil
import pytest

import bench


@pytest.fixture
def runner(tmp_path):
    r = bench.BenchRunner(history_path=str(tmp_path / "bench_history.json"))
    yield r
    r.stress_stop()
    r.bench_cancel()


def _children():
    """Só processos de trabalho do benchmark (python/pythonw). Outros módulos do Api
    (sensores → nvidia-smi, assinaturas → powershell) abrem filhos legítimos de curta duração."""
    out = []
    for c in psutil.Process().children(recursive=True):
        try:
            if c.is_running() and c.name().lower() in ("python.exe", "pythonw.exe"):
                out.append(c)
        except psutil.Error:
            pass
    return out


def test_list_ids_and_shape(runner):
    items = runner.bench_list()
    assert [t["id"] for t in items] == ["cpu_single", "cpu_multi", "ram_bw", "disk_seq", "disk_rand", "gpu_webgl", "suite"]
    for t in items:
        assert set(t) >= {"id", "name", "desc", "kind", "est_s", "needs"}
        assert t["kind"] in ("cpu", "ram", "disk", "gpu", "suite")


def test_gpu_webgl_runs_in_ui(runner):
    assert runner.bench_start("gpu_webgl", {}) == {"ok": False, "msg": "executado pela interface"}


def test_unknown_test(runner):
    assert runner.bench_start("nope", {})["ok"] is False


def test_status_idle_shape(runner):
    st = runner.bench_status()
    assert set(st) >= {"running", "id", "step", "phase", "progress", "eta_s", "live", "result", "error"}
    assert st["running"] is False


def test_save_result_validation_and_history(runner):
    assert runner.bench_save_result("x")["ok"] is False
    assert runner.bench_save_result({"id": "gpu_webgl"})["ok"] is False  # sem score
    assert runner.bench_save_result({"id": "zzz", "score": 1})["ok"] is False
    r = {"id": "gpu_webgl", "score": 1234.6, "metrics": {"fps": {"value": 144, "unit": "FPS", "label": "FPS"},
                                                          "renderer": "ANGLE"}}
    assert runner.bench_save_result(r) == {"ok": True}
    runner.bench_save_result({"id": "gpu_webgl", "score": 10, "ts": 1.0, "metrics": {}})
    h = runner.bench_history("gpu_webgl")
    assert [x["score"] for x in h] == [1235, 10]  # mais recente primeiro
    first = h[0]
    assert first["metrics"]["renderer"] == {"value": "ANGLE", "unit": "", "label": "renderer"}
    assert set(first["machine"]) == {"cpu", "ram_gb", "gpu"}
    assert first["ts"] > 1e9
    assert runner.bench_history("cpu_single") == []
    assert len(runner.bench_history(None)) == 2
    assert runner.bench_clear_history() == {"ok": True}
    assert runner.bench_history(None) == []


def test_history_limit_and_corrupt_file(runner, tmp_path):
    p = tmp_path / "bench_history.json"
    p.write_text("{isto não é json", encoding="utf-8")
    assert runner.bench_history(None) == []
    for i in range(bench.HISTORY_MAX + 5):
        runner.bench_save_result({"id": "gpu_webgl", "score": i, "ts": 1000 + i, "metrics": {}})
    data = json.loads(p.read_text(encoding="utf-8"))
    assert len(data) == bench.HISTORY_MAX
    assert runner.bench_history("gpu_webgl")[0]["score"] == bench.HISTORY_MAX + 4


def test_disk_free_space_error(runner):
    r = runner.bench_start("disk_seq", {"drive": os.environ.get("SystemDrive", "C:"), "size_mb": 10 ** 9})
    assert r["ok"] is False and "Espaço livre insuficiente" in r["msg"]
    assert runner.bench_status()["running"] is False


def test_disk_invalid_drive(runner):
    missing = next((f"{c}:\\" for c in "QRSTUVWXYZ" if not os.path.exists(f"{c}:\\")), None)
    if missing is None:
        pytest.skip("todas as letras de teste existem")
    assert runner.bench_start("disk_rand", {"drive": missing, "size_mb": 256})["ok"] is False
    assert runner.bench_start("disk_rand", {"drive": "xyz", "size_mb": 256})["ok"] is False


def test_disk_drives_shape(runner):
    d = runner.disk_drives()
    assert d, "nenhuma unidade encontrada"
    for x in d:
        assert set(x) == {"mount", "label", "fs", "free", "total", "media"}
        assert x["media"] in ("SSD", "HDD", "?")


def test_scores_monotonic():
    assert bench.cpu_score(100, 2.5, 5) == 500
    assert bench.cpu_score(200, 5, 10) == 1000
    assert bench.ram_score(10, 10, 10) == 1000
    assert bench.disk_seq_score(400, 400) == 2000
    assert bench.disk_rand_score(4000, 4000) == 1000
    assert bench.suite_score({k: 1000 for k in bench.SUITE_WEIGHTS}) == 1000


def test_stress_requires_target(runner):
    assert runner.stress_start({"cpu": False, "ram": False})["ok"] is False
    assert runner.stress_stop()["ok"] is False


def test_cpu_single_cancel_leaves_no_children(runner):
    assert runner.bench_start("cpu_single", {})["ok"] is True
    assert runner.bench_start("cpu_single", {})["ok"] is False  # um por vez
    time.sleep(1.5)
    t = time.time()
    assert runner.bench_cancel()["ok"] is True
    assert time.time() - t < 3.0
    st = runner.bench_status()
    assert st["running"] is False and st["error"] and st["result"] is None
    time.sleep(0.3)
    assert _children() == []
    assert runner.bench_history(None) == []
