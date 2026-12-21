# -*- coding: utf-8 -*-
"""fastproc / helpers de baixo custo do backend: concorrência (o pywebview atende cada chamada
JS numa thread nova) e equivalência com o psutil. Somente leitura."""
import os
import sys
import threading
import time

import psutil
import pytest

import backend
import fastproc

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="somente Windows")


def test_concurrent_snapshots_are_consistent():
    """Várias threads lendo ao mesmo tempo não podem corromper o buffer compartilhado."""
    snap = fastproc.ProcessSnapshot()
    base = snap.snapshot()
    assert base, "snapshot indisponível"
    n0 = len(base)
    errors, sizes = [], []

    def worker():
        for _ in range(25):
            rows = snap.snapshot()
            if rows is None:
                errors.append("None")
                continue
            sizes.append(len(rows))
            for r in rows:
                if not isinstance(r["name"], str) or r["cpu"] < 0 or r["cpu"] > 100:
                    errors.append(r)
                    break

    ths = [threading.Thread(target=worker) for _ in range(6)]
    for t in ths:
        t.start()
    for t in ths:
        t.join(60)
    assert not errors
    assert sizes and all(abs(s - n0) < 60 for s in sizes)


def test_back_to_back_calls_repeat_cpu():
    """Chamadas a menos de MIN_CPU_WINDOW_S repetem o último % (sem ruído de janelas de poucos ms)
    e não consomem a base da próxima medição."""
    snap = fastproc.ProcessSnapshot()
    snap.snapshot()
    time.sleep(fastproc.MIN_CPU_WINDOW_S + 0.1)
    a = snap.snapshot()
    base_wall = snap._prev_wall
    b = snap.snapshot()
    assert snap._prev_wall == base_wall
    cpu_a = {(r["pid"], r["started"]): r["cpu"] for r in a}
    for r in b:
        k = (r["pid"], r["started"])
        if k in cpu_a:
            assert r["cpu"] == cpu_a[k]


def test_process_names_has_current_process():
    names = fastproc.process_names()
    assert names.get(os.getpid(), "").lower().startswith("python")
    assert names.get(0) == "System Idle Process"


def test_swap_memory_matches_psutil():
    ours = backend.swap_memory()
    ref = psutil.swap_memory()
    assert ours.total == ref.total
    assert abs(ours.percent - ref.percent) < 5.0
    assert 0 <= ours.used <= ours.total and ours.free == ours.total - ours.used


def test_machine_arch_without_spawning(monkeypatch):
    import subprocess
    calls = []
    orig = subprocess.Popen.__init__

    def hook(self, *a, **k):
        calls.append(a)
        return orig(self, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "__init__", hook)
    assert backend._machine_arch() in ("AMD64", "ARM64", "X86", "IA64")
    assert not calls


def test_image_path_cache_matches_procmeta():
    """O snapshot guarda o caminho do executável (mesmo OpenProcess do usuário), igual ao que o
    procmeta leria sozinho."""
    import procmeta
    snap = fastproc.ProcessSnapshot()
    rows = snap.snapshot()
    assert rows
    procmeta._bind()
    mine = next(r for r in rows if r["pid"] == os.getpid())
    p = fastproc.image_path(mine["pid"], mine["started"])
    assert p and os.path.normcase(p) == os.path.normcase(procmeta._exe_path(os.getpid()))
    assert fastproc.image_path(0, 0.0) in (None, "")
    assert fastproc.image_path(-1, -1) is None


def test_thread_status_matches_per_thread_scan():
    """Status calculado com um Struct por nº de threads == varredura thread a thread."""
    snap = fastproc.ProcessSnapshot()
    assert fastproc._bind()
    buf, used = snap._query()
    rows = snap._parse(buf, used)
    S = fastproc
    off, ref = 0, []
    while True:
        p = S.SYSTEM_PROCESS_INFORMATION.from_buffer(buf, off)
        n, status = p.NumberOfThreads, "running"
        if n:
            states = [S._STATE_REASON.unpack_from(buf, off + S._SPI_SIZE + i * S._STI_SIZE + S._STI_STATE_OFF)
                      for i in range(n)]
            if any(s in (S.THREAD_RUNNING, S.THREAD_READY) for s, _ in states):
                status = "running"
            elif all(s == S.THREAD_WAITING and w == S.WAIT_SUSPENDED for s, w in states):
                status = "stopped"
            else:
                status = "sleeping"
        ref.append(status)
        if not p.NextEntryOffset:
            break
        off += p.NextEntryOffset
    assert [r["status"] for r in rows] == ref
