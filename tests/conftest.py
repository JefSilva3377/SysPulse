# -*- coding: utf-8 -*-
"""Fixtures compartilhadas. Nenhum teste aqui altera a máquina: tudo que escreve
usa tmp_path e tudo que é perigoso em backend/tweaks é substituído por mocks."""
import os
import sys
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Nunca reaplicar o timer de 0,5 ms (preferência do usuário) ao criar a Api nos testes.
os.environ["SYSPULSE_NO_ADV_STARTUP"] = "1"
# Os testes não abrem o LibreHardwareMonitor (driver/Super I/O reais): ele roda em
# threads nativas que o pytest não controla e já derrubou o processo dos testes.
os.environ.setdefault("SYSPULSE_NO_LHM", "1")
# Backups automáticos vêm desligados no app; a suíte liga para continuar testando esse caminho.
# Os testes do modo sem backup removem a variável com monkeypatch.delenv.
os.environ.setdefault("SYSPULSE_FORCE_BACKUPS", "1")

import backend  # noqa: E402
import tweaks  # noqa: E402
import advanced  # noqa: E402

CREATE_NO_WINDOW = 0x08000000

# Métodos da Api que mudam o estado da máquina. Qualquer chamada real a eles
# durante a suíte é um erro de teste; a fixture `api` os bloqueia.
DANGEROUS_API = [
    "kill_process", "kill_tree", "suspend_process", "resume_process", "set_priority",
    "open_location", "search_online", "restart_explorer", "flush_dns", "service_action",
    "service_set_start", "startup_toggle", "startup_remove", "free_memory", "clear_clipboard",
    "run_tool", "relaunch_as_admin", "power_action", "power_cancel", "autostart_set", "speed_start", "profile_import", "pawnio_install", "boot_tweaks_apply_safe", "close_browsers",
    "clear_print_queue", "boot_tweak_set",
]
DANGEROUS_MODULE = ["trim_working_sets", "purge_standby_list", "empty_recycle_bin", "clear_delivery_optimization"]
DANGEROUS_TWEAKS = ["clear_print_queue", "close_browsers"]
# Aba Avançado: toda escrita real passa por RealSystem.<método de escrita>; bloqueamos todos.
# Os wrappers adv_* da Api também (só se já existirem no backend).
DANGEROUS_ADV_SYSTEM = list(advanced.RealSystem.WRITE_METHODS)
DANGEROUS_ADV_API = ["adv_apply", "adv_revert", "adv_revert_all", "adv_create_restore_point", "adv_msi_set",
                     "adv_appx_remove", "adv_open_tool", "adv_timer_autostart"]

# Corpos originais, para testes que os exercitam com dependências mockadas.
ORIGINAL_API = {n: getattr(backend.Api, n) for n in DANGEROUS_API}
ORIGINAL_MODULE = {n: getattr(backend, n) for n in DANGEROUS_MODULE}
ORIGINAL_TWEAKS = {n: getattr(tweaks, n) for n in DANGEROUS_TWEAKS}


def _blocked(name):
    def fn(*a, **k):
        raise AssertionError(f"{name} foi chamado de verdade durante os testes (proibido)")
    return fn


@pytest.fixture(scope="session")
def api():
    """Uma única instância de Api (o __init__ aquece cpu_percent de todos os processos)."""
    return backend.Api()


@pytest.fixture(autouse=True)
def _guard_dangerous(monkeypatch):
    """Garante que nenhum teste execute ações destrutivas por engano.
    Testes que precisam de um dublê fazem seu próprio monkeypatch por cima."""
    for name in DANGEROUS_API:
        monkeypatch.setattr(backend.Api, name, _blocked(f"Api.{name}"), raising=True)
    for name in DANGEROUS_MODULE:
        monkeypatch.setattr(backend, name, _blocked(f"backend.{name}"), raising=True)
    for name in DANGEROUS_TWEAKS:
        monkeypatch.setattr(tweaks, name, _blocked(f"tweaks.{name}"), raising=True)
    for name in DANGEROUS_ADV_SYSTEM:
        monkeypatch.setattr(advanced.RealSystem, name, _blocked(f"advanced.RealSystem.{name}"), raising=True)
    for name in DANGEROUS_ADV_API:
        if hasattr(backend.Api, name):
            monkeypatch.setattr(backend.Api, name, _blocked(f"Api.{name}"), raising=True)
    yield


def make_junction(link, target):
    """Cria uma junção NTFS (não exige admin). Devolve True se conseguiu."""
    try:
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except Exception:
        return False
    return r.returncode == 0 and os.path.lexists(str(link))
