"""Leitura dos atributos S.M.A.R.T. e resumo da saúde do disco (sem tocar no sistema)."""
import diskhealth


def _blob(attrs, version=10):
    """Monta o VendorSpecific (512 bytes): versão + entradas de 12 bytes."""
    b = [version, 0]
    for aid, cur, raw in attrs:
        e = [aid, 0x32, 0x00, cur, cur] + [(raw >> (8 * k)) & 0xFF for k in range(6)] + [0]
        b += e
    b += [0] * (512 - len(b))
    return ",".join(str(x) for x in b)


def _thr(pairs):
    b = [10, 0]
    for aid, t in pairs:
        b += [aid, t] + [0] * 10
    b += [0] * (512 - len(b))
    return ",".join(str(x) for x in b)


def test_parse_kingston_a400():
    raw = _blob([(9, 100, 12345), (194, 31, 31 | (45 << 16)), (231, 94, 94), (241, 100, 18000), (5, 100, 0)])
    d = diskhealth._summarize({"id": "0", "name": "KINGSTON SA400S37480G", "media": "SSD", "bus": "SATA",
                               "health": "Healthy", "smart": raw, "thresholds": _thr([(231, 0)]), "letters": "C"})
    assert d["status"] == "ok"
    assert d["hours"] == 12345
    assert d["temp_c"] == 31
    assert d["life_pct"] == 94
    assert d["written_gb"] == 18000
    assert d["letters"] == ["C"]
    assert d["has_smart"] and any(a["id"] == 231 for a in d["attrs"])


def test_reallocated_sectors_warn():
    raw = _blob([(5, 99, 8), (9, 100, 100)])
    d = diskhealth._summarize({"id": "1", "name": "HDD X", "media": "HDD", "health": "Healthy", "smart": raw})
    assert d["status"] == "warn"
    assert any("Setores realocados" in r for r in d["reasons"])


def test_predict_failure_is_critical():
    d = diskhealth._summarize({"id": "2", "name": "Disco", "media": "HDD", "health": "Healthy",
                               "smart": _blob([(9, 100, 1)]), "predict": True})
    assert d["status"] == "critical"


def test_below_threshold_is_critical():
    raw = _blob([(231, 3, 3)])
    d = diskhealth._summarize({"id": "3", "name": "SSD", "media": "SSD", "health": "Healthy", "smart": raw,
                               "thresholds": _thr([(231, 10)])})
    assert d["status"] == "critical"


def test_nvme_uses_wear_counter():
    d = diskhealth._summarize({"id": "4", "name": "NVMe", "media": "SSD", "bus": "NVMe", "health": "Healthy",
                               "wear": 7, "temp": 41, "hours": 900})
    assert d["life_pct"] == 93 and d["temp_c"] == 41 and d["hours"] == 900 and not d["has_smart"]


def test_no_data_is_ok_and_safe():
    d = diskhealth._summarize({"id": "5", "name": "Disco", "media": "SSD", "health": "Healthy"})
    assert d["status"] == "ok" and d["life_pct"] is None and d["reasons"]
