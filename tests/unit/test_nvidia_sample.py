"""The GPU sample must survive the number formats the different nvidia-smi drivers print (a decimal temperature once hid a healthy RTX 4090)."""

import subprocess

import pytest
from assetforge_worker import nvidia


def _run(monkeypatch, line):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=line + "\n", stderr=""))
    return nvidia.sample()


def test_decimal_temperature_and_utilization_are_read(monkeypatch):
    got = _run(monkeypatch, "NVIDIA GeForce RTX 4090, 24564, 24131, 51.05, 0")
    assert got["temperature_c"] == 51 and got["utilization_percent"] == 0
    assert got["vram_total_mb"] == 24564 and got["vram_free_mb"] == 24131 and got["unified"] is False


def test_integer_output_still_works(monkeypatch):
    got = _run(monkeypatch, "NVIDIA GeForce RTX 4090, 24564, 100, 67, 96")
    assert (got["temperature_c"], got["utilization_percent"], got["vram_free_mb"]) == (67, 96, 100)


@pytest.mark.parametrize("value", ["[N/A]", "N/A", "", "nan", "inf"])
def test_unavailable_values_stay_none(monkeypatch, value):
    assert _run(monkeypatch, f"NVIDIA GeForce RTX 4090, 24564, 100, {value}, 5")["temperature_c"] is None


def test_unified_memory_gpu_is_still_detected(monkeypatch):
    got = _run(monkeypatch, "NVIDIA GB10, [N/A], [N/A], 67, 96")
    assert got["unified"] is True and got["vram_total_mb"] is None and got["temperature_c"] == 67
