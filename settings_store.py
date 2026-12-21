# -*- coding: utf-8 -*-
"""Armazenamento compartilhado de %APPDATA%\\SysPulse\\settings.json.

Vários módulos (sensors: "thresholds"; advanced: "timer_res_on_start") gravam
chaves diferentes no mesmo arquivo. Cada gravação aqui é um ciclo
trava → relê → mescla → grava atômico (arquivo temporário + os.replace), então
uma alteração nunca apaga a de outro módulo/thread, e chaves desconhecidas são
preservadas.

- Trava de processo: um RLock global (todas as threads do SysPulse).
- Trava entre processos (duas instâncias abertas): arquivo "settings.json.lock"
  com msvcrt.locking não bloqueante + timeout curto. Se não conseguir travar a
  tempo, grava assim mesmo (melhor esforço — nunca trava o app).

Todas as funções aceitam `path=None`; None = caminho padrão, recalculado a cada
chamada a partir de %APPDATA% (os testes trocam APPDATA / passam tmp_path).
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time

try:
    import msvcrt  # só Windows
except ImportError:  # pragma: no cover
    msvcrt = None

_LOCK = threading.RLock()
_IPC_TIMEOUT = 2.0      # segundos esperando a outra instância liberar o arquivo
_REPLACE_TRIES = 20     # os.replace pode falhar no Windows se alguém estiver lendo o destino


def default_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SysPulse", "settings.json")


def _p(path):
    return os.fspath(path) if path else default_path()


def _read(path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class _InterProcessLock:
    """Trava exclusiva em <settings>.lock (msvcrt). Melhor esforço: nunca levanta."""

    def __init__(self, path, timeout=_IPC_TIMEOUT):
        self.lock_path = path + ".lock"
        self.timeout = timeout
        self._fd = None
        self._locked = False

    def __enter__(self):
        if msvcrt is None:
            return self
        try:
            self._fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o666)
        except OSError:
            self._fd = None
            return self
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                self._locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.01)
        return self

    def __exit__(self, *exc):
        if self._fd is not None:
            try:
                if self._locked:
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._fd = None
        self._locked = False
        return False


def _atomic_write(path, data: dict):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        for i in range(_REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == _REPLACE_TRIES - 1:
                    raise
                time.sleep(0.01 * (i + 1))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---- API pública ------------------------------------------------------------
def load(path=None) -> dict:
    """Conteúdo atual (dict). Arquivo ausente/corrompido/não-dict → {}."""
    return _read(_p(path))


def get(key, default=None, path=None):
    return load(path).get(key, default)


def update_many(values: dict, path=None) -> dict:
    """Trava, relê, mescla `values` (chaves desconhecidas preservadas) e grava atômico.
    Devolve o dict gravado. Levanta OSError se não conseguir gravar."""
    p = _p(path)
    with _LOCK:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with _InterProcessLock(p):
            data = _read(p)
            data.update(dict(values))
            _atomic_write(p, data)
            return data


def update(key, value, path=None) -> dict:
    return update_many({key: value}, path)


def backups_enabled(path=None) -> bool:
    """Backups automáticos antes de mudanças (adv_backup.json, boot_backup.json, bcd-*.bak,
    startup_backup.json). DESLIGADOS por padrão: só valem com "backups": true em settings.json
    ou com a variável de ambiente SYSPULSE_FORCE_BACKUPS=1 (usada pelos testes)."""
    if os.environ.get("SYSPULSE_FORCE_BACKUPS") == "1":
        return True
    return get("backups", False, path) is True
