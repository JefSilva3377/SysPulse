# -*- coding: utf-8 -*-
"""Testes do procmeta.py (ADENDO 3). Somente leitura: nada é finalizado nem alterado.
O cache de assinaturas de cada teste vai para tmp_path (nunca o %APPDATA% real)."""
import base64
import json
import os
import sys
import threading
import time

import pytest

import procmeta

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows apenas")

FIELDS = ("path", "dir", "desc", "company", "icon", "origin", "publisher")
SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


def _rows():
    import fastproc
    rows = fastproc.processes_fast_or_none()
    if rows is None:
        pytest.skip("snapshot nativo indisponível")
    return rows


@pytest.fixture(autouse=True)
def _no_worker(monkeypatch):
    """Sem thread de assinaturas em segundo plano (não deixa powershell.exe rodando após a suíte);
    details() continua verificando de forma síncrona."""
    monkeypatch.setattr(procmeta.ProcMeta, "_ensure_worker", lambda self: None)


@pytest.fixture
def meta(tmp_path):
    return procmeta.ProcMeta(cache_path=str(tmp_path / "sigcache.json"))


def test_parse_cn_and_classify():
    assert procmeta.parse_cn("CN=NVIDIA Corporation, O=NVIDIA Corporation, L=Santa Clara") == "NVIDIA Corporation"
    assert procmeta.parse_cn('CN="Foo, Inc.", O=Foo') == "Foo, Inc."
    assert procmeta.parse_cn("") == ""
    c = procmeta.classify
    assert c("Valid", True, "CN=Microsoft Windows, O=Microsoft Corporation")[0] == "windows"
    assert c("Valid", False, "CN=Microsoft Windows Publisher, O=Microsoft Corporation")[0] == "windows"
    assert c("Valid", False, "CN=Microsoft Corporation, O=Microsoft Corporation") == ("microsoft", "Microsoft Corporation")
    assert c("Valid", False, "CN=NVIDIA Corporation, O=NVIDIA Corporation") == ("signed", "NVIDIA Corporation")
    assert c("NotSigned", False, "") == ("unsigned", "")
    assert c("HashMismatch", False, "CN=X")[0] == "invalid"
    assert c("NotTrusted", False, "CN=X")[0] == "invalid"
    assert c("UnknownError", False, "")[0] == "unknown"
    assert c("Error", False, "")[0] == "unknown"


def test_annotate_shape_and_speed(meta):
    rows = _rows()
    meta.annotate(rows)
    for r in rows:
        for f in FIELDS:
            assert isinstance(r[f], str), (f, r)
        assert r["origin"] in procmeta.ORIGINS
        if r["path"]:
            assert r["dir"] == os.path.dirname(r["path"])
            assert r["icon"] == r["path"].lower()
    by_pid = {r["pid"]: r for r in rows}
    assert by_pid[0]["origin"] == "kernel" and by_pid[0]["desc"] == "Núcleo do Windows"
    assert by_pid[4]["origin"] == "kernel"
    mine = by_pid.get(os.getpid())
    assert mine is not None and mine["path"] and os.path.isfile(mine["path"])
    # quente: < 5 ms (folga para máquinas carregadas: mediana de várias rodadas)
    times = []
    for _ in range(9):
        rows = _rows()
        t = time.perf_counter()
        meta.annotate(rows)
        times.append(time.perf_counter() - t)
    assert sorted(times)[4] < 0.010
    s = meta.summary(rows)
    assert set(s) == set(procmeta.ORIGINS) and sum(s.values()) == len(rows)
    assert sum(meta.summary().values()) == len(rows)


def test_annotate_never_raises(meta):
    rows = [{"pid": 0, "name": "System Idle Process", "started": 0}, {"pid": "x"}, {}, {"pid": 999999999, "started": 1}]
    assert meta.annotate(rows) is rows
    assert rows[0]["origin"] == "kernel"
    assert all(r["origin"] in procmeta.ORIGINS for r in rows)
    assert meta.annotate([]) == []
    assert meta.annotate(None) is None


def test_details_system_binary(meta):
    p = os.path.join(SYS32, "notepad.exe")
    if not os.path.isfile(p):
        pytest.skip("notepad.exe ausente")
    d = meta.details(p)
    assert set(d) >= {"desc", "company", "product", "version", "publisher", "origin", "sig_status"}
    assert d["company"] == "Microsoft Corporation" and d["version"]
    assert d["origin"] == "windows" and d["sig_status"] == "Valid", d
    k = meta.details("", pid=4, name="System")
    assert k["origin"] == "kernel"
    assert meta.details("C:\\nao\\existe\\x.exe")["origin"] == "unknown"


def test_icons_png_alpha_and_no_gdi_leak(meta):
    keys = [os.path.join(SYS32, n).lower() for n in ("cmd.exe", "notepad.exe", "svchost.exe")]
    keys = [k for k in keys if os.path.isfile(k)] + ["c:\\nao\\existe.exe"]
    out = meta.icons(keys)
    assert "c:\\nao\\existe.exe" not in out
    assert out, "nenhum ícone extraído"
    for uri in out.values():
        assert uri.startswith("data:image/png;base64,")
        png = base64.b64decode(uri.split(",", 1)[1])
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
        assert (w, h) == (32, 32) and png[25] == 6  # RGBA
    g0 = procmeta.gui_resources()
    for _ in range(100):
        for k in keys[:-1]:
            meta.icon_png(k)
    g1 = procmeta.gui_resources()
    assert g1[0] - g0[0] <= 2 and g1[1] - g0[1] <= 2, (g0, g1)


def test_sig_cache_persist_corrupt_and_invalidate(tmp_path):
    cp = tmp_path / "sigcache.json"
    cp.write_text("{corrompido", encoding="utf-8")
    m = procmeta.ProcMeta(cache_path=str(cp))  # não pode lançar
    p = os.path.join(SYS32, "cmd.exe")
    d = m.details(p)
    assert d["origin"] == "windows"
    m._save_cache()
    data = json.loads(cp.read_text(encoding="utf-8"))
    e = data["e"][p.lower()]
    assert e["sig"]["origin"] == "windows" and e["size"] == os.stat(p).st_size
    # reinício: vem do cache, sem PowerShell
    m2 = procmeta.ProcMeta(cache_path=str(cp))
    with m2._lock:
        mm = m2._load_meta(p, p.lower())
    assert mm["sig"] and mm["fields"]["origin"] == "windows"
    # mtime/tamanho diferentes invalidam
    data["e"][p.lower()]["mtime"] = 1
    cp.write_text(json.dumps(data), encoding="utf-8")
    m3 = procmeta.ProcMeta(cache_path=str(cp))
    with m3._lock:
        mm = m3._load_meta(p, p.lower())
    assert mm["sig"] is None and mm["fields"]["origin"] == "pending"


def test_thread_safety(meta):
    errors = []

    def work():
        try:
            for _ in range(5):
                meta.annotate(_rows())
                meta.summary()
                meta.icons([os.path.join(SYS32, "cmd.exe")])
        except Exception as e:  # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=work) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert not errors


def test_annotate_defers_versioninfo_to_background(tmp_path, monkeypatch):
    """annotate() não lê o VERSIONINFO (E/S de disco) na thread chamadora: com leitura lenta,
    a 1ª chamada continua rápida, desc chega depois pela thread procmeta-vi e fica persistida."""
    calls = []
    real = procmeta._version_info

    def slow(path):
        calls.append(threading.current_thread().name)
        time.sleep(0.05)
        return real(path)

    monkeypatch.setattr(procmeta, "_version_info", slow)
    m = procmeta.ProcMeta(cache_path=str(tmp_path / "sigcache.json"))
    rows = _rows()
    t = time.perf_counter()
    m.annotate(rows)
    assert time.perf_counter() - t < 1.0  # dezenas de executáveis x 50 ms seriam segundos
    assert threading.current_thread().name not in calls
    end = time.time() + 60  # (wait_idle esperaria a fila de assinaturas, parada nestes testes)
    while time.time() < end and (m._vi_queue or m._vi_thread is not None):
        time.sleep(0.05)
    assert calls and set(calls) == {"procmeta-vi"}
    rows = _rows()
    m.annotate(rows)
    mine = next(r for r in rows if r["pid"] == os.getpid())
    assert mine["path"] and mine["desc"], mine  # python.exe tem FileDescription
    m._save_cache()
    e = json.loads((tmp_path / "sigcache.json").read_text(encoding="utf-8"))["e"][mine["path"].lower()]
    assert e["vi"] == 1 and e["desc"] == mine["desc"]


def test_details_reads_versioninfo_synchronously(tmp_path, monkeypatch):
    monkeypatch.setattr(procmeta.ProcMeta, "_enqueue_vi", lambda self, lp, path, m: None)
    m = procmeta.ProcMeta(cache_path=str(tmp_path / "sigcache.json"))
    p = os.path.join(SYS32, "cmd.exe")
    with m._lock:
        mm = m._load_meta(p, p.lower())
    assert mm["vi_pending"] and mm["fields"]["desc"] == ""
    monkeypatch.setattr(procmeta, "_run_authenticode", lambda paths, timeout: {})
    d = m.details(p)
    assert d["company"] == "Microsoft Corporation" and d["version"]
    assert m._meta[p.lower()]["fields"]["desc"] == d["desc"]


def test_old_cache_entries_without_vi_flag_are_trusted(tmp_path):
    p = os.path.join(SYS32, "cmd.exe")
    st = os.stat(p)
    cp = tmp_path / "sigcache.json"
    cp.write_text(json.dumps({"v": procmeta.CACHE_VERSION, "e": {p.lower(): {
        "size": st.st_size, "mtime": int(st.st_mtime), "desc": "X", "company": "Y", "product": "",
        "version": "1", "sig": None, "seen": 0}}}), encoding="utf-8")
    m = procmeta.ProcMeta(cache_path=str(cp))
    with m._lock:
        mm = m._load_meta(p, p.lower())
    assert not mm["vi_pending"] and mm["fields"]["desc"] == "X" and not m._vi_queue
