# -*- coding: utf-8 -*-
"""Teste de velocidade da internet (ping, oscilação, download e upload).

Usa os endpoints públicos de teste da Cloudflare (speed.cloudflare.com):
  GET  /__down?bytes=N   → devolve N bytes
  POST /__up             → recebe e descarta o corpo
  GET  /meta             → cidade/provedor do servidor e da conexão

Roda numa thread; a interface lê o andamento com status() a cada ~200 ms.
Nenhum dado do usuário é enviado além das próprias requisições de teste.
"""
import http.client
import json
import os
import ssl
import statistics
import threading
import time

HOST = "speed.cloudflare.com"
UA = "SysPulse-SpeedTest/1.0"
DL_SECONDS = 9.0
UL_SECONDS = 8.0
WARMUP = 1.5          # ignora o início (o TCP ainda está acelerando)
DL_STREAMS = 6
UL_STREAMS = 4
CHUNK = 64 * 1024
DL_BYTES = 50_000_000
UL_BYTES = 8_000_000


def _ctx():
    c = ssl.create_default_context()
    try:
        c.load_default_certs()
    except Exception:
        pass
    return c


def _conn(timeout=10):
    return http.client.HTTPSConnection(HOST, 443, timeout=timeout, context=_ctx())


class _Counter:
    def __init__(self):
        self.n = 0
        self.lock = threading.Lock()

    def add(self, k):
        with self.lock:
            self.n += k

    def get(self):
        with self.lock:
            return self.n


class SpeedTest:
    def __init__(self, settings_path=None):
        self._lock = threading.Lock()
        self._thread = None
        self._cancel = threading.Event()
        self.settings_path = settings_path
        self._st = self._idle()

    @staticmethod
    def _idle():
        return {"running": False, "phase": "idle", "phase_label": "Pronto", "progress": 0.0,
                "live_mbps": 0.0, "ping_ms": None, "jitter_ms": None, "down_mbps": None, "up_mbps": None,
                "server": "", "isp": "", "error": "", "finished": None, "samples": []}

    # ---- API ------------------------------------------------------------------------
    def status(self):
        with self._lock:
            st = dict(self._st)
            st["samples"] = list(self._st["samples"])
        st["history"] = self.history()
        return st

    def start(self):
        with self._lock:
            if self._st["running"]:
                return {"ok": False, "msg": "Um teste já está em andamento."}
            self._cancel.clear()
            self._st = self._idle()
            self._st.update(running=True, phase="meta", phase_label="Conectando ao servidor…")
            self._thread = threading.Thread(target=self._run, name="speedtest", daemon=True)
            self._thread.start()
        return {"ok": True, "msg": "Teste iniciado."}

    def cancel(self):
        self._cancel.set()
        return {"ok": True, "msg": "Cancelando…"}

    def history(self):
        try:
            import settings_store
            v = settings_store.load(self.settings_path).get("speedtests")
            return v if isinstance(v, list) else []
        except Exception:
            return []

    # ---- execução ---------------------------------------------------------------------
    def _set(self, **kw):
        with self._lock:
            self._st.update(kw)

    def _sample(self, phase, mbps):
        with self._lock:
            self._st["live_mbps"] = round(mbps, 2)
            s = self._st["samples"]
            s.append([phase, round(mbps, 2)])
            if len(s) > 200:
                del s[:-200]

    def _run(self):
        try:
            self._meta()
            self._check()
            self._ping()
            self._check()
            down = self._transfer("down")
            self._set(down_mbps=round(down, 2), live_mbps=0.0)
            self._check()
            up = self._transfer("up")
            self._set(up_mbps=round(up, 2), live_mbps=0.0)
            self._finish()
        except _Cancelled:
            self._set(running=False, phase="cancelled", phase_label="Teste cancelado", live_mbps=0.0)
        except Exception as e:  # noqa: BLE001
            msg = str(e) or e.__class__.__name__
            if "getaddrinfo" in msg or "11001" in msg or "Name or service" in msg:
                msg = "Sem conexão com a internet (não foi possível encontrar o servidor de teste)."
            self._set(running=False, phase="error", phase_label="Falhou", error=msg, live_mbps=0.0)

    def _check(self):
        if self._cancel.is_set():
            raise _Cancelled()

    _COLO = {"GRU": "São Paulo", "GIG": "Rio de Janeiro", "FOR": "Fortaleza", "POA": "Porto Alegre",
             "CWB": "Curitiba", "BSB": "Brasília", "BEL": "Belém", "CNF": "Belo Horizonte", "SSA": "Salvador",
             "REC": "Recife", "FLN": "Florianópolis", "CGB": "Cuiabá", "MAO": "Manaus", "VCP": "Campinas",
             "SJP": "São José do Rio Preto", "ITJ": "Itajaí", "CFC": "Caçador", "JOI": "Joinville",
             "UDI": "Uberlândia", "QWJ": "Americana", "RAO": "Ribeirão Preto", "SOD": "Sorocaba",
             "EZE": "Buenos Aires", "SCL": "Santiago", "MIA": "Miami", "LIS": "Lisboa"}

    def _meta(self):
        """Servidor = código do datacenter no cabeçalho CF-RAY (ex.: …-GRU = São Paulo)."""
        try:
            c = _conn(6)
            c.request("GET", "/__down?bytes=0", headers={"User-Agent": UA, "Cache-Control": "no-cache"})
            r = c.getresponse()
            r.read()
            ray = r.getheader("CF-RAY") or ""
            c.close()
            code = ray.rsplit("-", 1)[-1].upper() if "-" in ray else ""
            city = self._COLO.get(code, code)
            self._set(server="Cloudflare" + (" · " + city if city else ""))
        except Exception:
            self._set(server="Cloudflare")

    def _ping(self):
        self._set(phase="ping", phase_label="Medindo ping…", progress=0.02)
        c = _conn(6)
        times = []
        for i in range(12):
            self._check()
            t = time.perf_counter()
            c.request("GET", "/__down?bytes=0", headers={"User-Agent": UA, "Cache-Control": "no-cache"})
            r = c.getresponse()
            r.read()
            dt = (time.perf_counter() - t) * 1000
            if i > 1:                     # 2 primeiras aquecem a conexão (TLS, DNS)
                times.append(dt)
            self._set(progress=0.02 + 0.08 * (i + 1) / 12, ping_ms=round(min(times), 1) if times else None)
        c.close()
        ping = min(times)
        jitter = statistics.mean(abs(times[i] - times[i - 1]) for i in range(1, len(times))) if len(times) > 1 else 0.0
        self._set(ping_ms=round(ping, 1), jitter_ms=round(jitter, 1))

    def _transfer(self, kind):
        down = kind == "down"
        secs = DL_SECONDS if down else UL_SECONDS
        streams = DL_STREAMS if down else UL_STREAMS
        p0, p1 = (0.10, 0.55) if down else (0.55, 1.0)
        self._set(phase=kind, phase_label="Medindo download…" if down else "Medindo upload…", progress=p0)
        counter = _Counter()
        stop = threading.Event()
        errors = []
        start = time.perf_counter()
        deadline = start + secs

        def dl_worker():
            while not stop.is_set():
                try:
                    c = _conn(10)
                    c.request("GET", "/__down?bytes=%d" % DL_BYTES,
                              headers={"User-Agent": UA, "Cache-Control": "no-cache"})
                    r = c.getresponse()
                    while not stop.is_set():
                        b = r.read(CHUNK)
                        if not b:
                            break
                        counter.add(len(b))
                    c.close()
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
                    if len(errors) > 12:
                        return
                    time.sleep(0.2)

        payload = os.urandom(CHUNK)

        def body():
            sent = 0
            while sent < UL_BYTES and not stop.is_set():
                yield payload
                sent += CHUNK
                counter.add(CHUNK)

        def ul_worker():
            while not stop.is_set():
                try:
                    c = _conn(10)
                    c.putrequest("POST", "/__up")
                    c.putheader("User-Agent", UA)
                    c.putheader("Content-Type", "application/octet-stream")
                    c.putheader("Content-Length", str(UL_BYTES))
                    c.endheaders()
                    for part in body():
                        c.send(part)
                    if stop.is_set():
                        c.close()
                        return
                    c.getresponse().read()
                    c.close()
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
                    if len(errors) > 12:
                        return
                    time.sleep(0.2)

        ths = [threading.Thread(target=dl_worker if down else ul_worker, daemon=True) for _ in range(streams)]
        for t in ths:
            t.start()

        base_b, base_t = None, None
        win = []                        # (t, bytes) para a velocidade ao vivo (janela de 1 s)
        try:
            while True:
                if self._cancel.is_set():
                    raise _Cancelled()
                now = time.perf_counter()
                n = counter.get()
                win.append((now, n))
                while len(win) > 2 and now - win[0][0] > 1.0:
                    win.pop(0)
                if now - start >= WARMUP and base_b is None:
                    base_b, base_t = n, now
                if len(win) >= 2 and win[-1][0] > win[0][0]:
                    live = (win[-1][1] - win[0][1]) * 8 / (win[-1][0] - win[0][0]) / 1e6
                    self._sample(kind, live)
                self._set(progress=p0 + (p1 - p0) * min(1.0, (now - start) / secs))
                if now >= deadline:
                    break
                if errors and len(errors) > 12 and counter.get() == 0:
                    raise RuntimeError("Não foi possível conectar ao servidor de teste.")
                time.sleep(0.2)
        finally:
            stop.set()
        end_b, end_t = counter.get(), time.perf_counter()
        if base_b is None or end_t <= base_t:
            base_b, base_t = 0, start
        mbps = (end_b - base_b) * 8 / (end_t - base_t) / 1e6
        if end_b == 0:
            raise RuntimeError("Nenhum dado transferido. Verifique a conexão.")
        return mbps

    def _finish(self):
        with self._lock:
            st = self._st
            res = {"t": time.time(), "ping_ms": st["ping_ms"], "jitter_ms": st["jitter_ms"],
                   "down_mbps": st["down_mbps"], "up_mbps": st["up_mbps"], "server": st["server"], "isp": st["isp"]}
            st.update(running=False, phase="done", phase_label="Concluído", progress=1.0, finished=res["t"])
        try:
            import settings_store
            hist = [res] + self.history()
            settings_store.update("speedtests", hist[:15], self.settings_path)
        except Exception:
            pass


class _Cancelled(Exception):
    pass
