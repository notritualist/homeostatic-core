"""
tests/unit/test_interoception.py

Unit tests for the interoception layer (Phase 0.6b). Fully DB-free: drivers are
injected with fakes / tmp_path, and timing is injected via ``time_fn`` so stale
behaviour is tested without sleeping.

The scenario test is parametrized over 7 SubstrateSimulator scenarios, so this
file contributes 24 pytest items (17 single tests + 7 scenario params).
"""

import pytest

from homeostatic_core.debug.substrate_simulator import SCENARIOS, SubstrateSimulator
from homeostatic_core.interoception import InteroceptionManager, normalize
from homeostatic_core.interoception.drivers.base import BaseDriver, SensorReading
from homeostatic_core.interoception.drivers.disk_await import DiskAwaitDriver
from homeostatic_core.interoception.drivers.instrumented import InstrumentedDriver
from homeostatic_core.interoception.drivers.nvidia_smi import NvidiaSmiDriver
from homeostatic_core.interoception.drivers.psutil_driver import PsutilDriver
from homeostatic_core.interoception.drivers.thermal_zone import ThermalZoneDriver
from homeostatic_core.types import StateVector


# ---------------------------------------------------------------------------
# Вспомогательные объекты для тестов (фейковые драйверы и часы).
# ---------------------------------------------------------------------------
class FakeDriver(BaseDriver):
    """Драйвер, который на каждый read возвращает результат функции fn(sensor)."""

    def __init__(self, fn):
        self._fn = fn

    def read(self, sensor):
        return self._fn(sensor)


class SequenceDriver(BaseDriver):
    """Драйвер, отдающий заранее заданную последовательность показаний.

    Используется в stale/overwrite-тестах: каждый вызов read берёт следующий
    элемент; когда очередь кончилась — повторяет последний.
    """

    def __init__(self, seq):
        self._seq = list(seq)
        self._last = seq[-1]

    def read(self, sensor):
        if self._seq:
            self._last = self._seq.pop(0)
        return self._last


class Clock:
    """Фейковые часы: каждый вызов отдаёт следующее значение (последнее — повтор)."""

    def __init__(self, values):
        self._values = list(values)
        self._i = 0

    def __call__(self):
        value = self._values[min(self._i, len(self._values) - 1)]
        self._i += 1
        return value


def _sensor(key, *, driver="fake", safe=70.0, danger=90.0, aggregate="max", **extra):
    """Собирает минимальное описание сенсора для тестов."""
    sensor = {
        "key": key,
        "driver": driver,
        "safe_max": safe,
        "danger_max": danger,
        "aggregate": aggregate,
    }
    sensor.update(extra)
    return sensor


def _server(name="main-srv", *, host="127.0.0.1", enabled=True, weight=1.0, sensors=None):
    """Собирает минимальное описание сервера для тестов."""
    return {
        "name": name,
        "role": "brain",
        "weight": weight,
        "enabled": enabled,
        "host": host,
        "sensors": sensors or [],
    }


def _config(servers, *, stale_after_ms=30000):
    """Собирает минимальный конфиг интероцепции с fallback по умолчанию."""
    return {
        "version": 1,
        "servers": servers,
        "fallback": {
            "missing_sensor": "hold_last",
            "stale_after_ms": stale_after_ms,
            "on_stale": "assume_danger",
        },
    }


def _full_config():
    """Конфиг со всеми 13 сенсорами на одном enabled-локальном сервере (для симулятора)."""
    sensors = [
        _sensor("intero_cpu_temp", driver="thermal_zone", safe=70, danger=90),
        _sensor("intero_gpu_temp", driver="nvidia_smi", safe=80, danger=92),
        _sensor("intero_cpu_load", driver="psutil", safe=80, danger=97, aggregate="weighted_mean"),
        _sensor("intero_gpu_load", driver="nvidia_smi", safe=85, danger=98, aggregate="weighted_mean"),
        _sensor("intero_gpu_mem", driver="nvidia_smi", safe=0.85, danger=0.95),
        _sensor("intero_ram_pressure", driver="psutil", safe=80, danger=95),
        _sensor("intero_disk_space", driver="psutil", safe=85, danger=95),
        _sensor("intero_disk_io", driver="disk_await", safe=20, danger=100),
        _sensor("intero_power_draw", driver="nvidia_smi", safe=0.85, danger=0.98),
        _sensor("intero_net_latency", driver="http_probe", safe=0.1, danger=1.0),
        _sensor("intero_model_latency", driver="instrumented", safe=2.0, danger=10.0),
        _sensor("intero_storage_risk", driver="storage_health", safe=0.1, danger=0.3),
        _sensor("intero_restart_pressure", driver="process_uptime", safe=0.8, danger=1.0),
    ]
    return _config([_server("sim-srv", sensors=sensors)])


# ---------------------------------------------------------------------------
# Нормализация (§9.2)
# ---------------------------------------------------------------------------
def test_normalize_below_safe():
    assert normalize(50.0, 70.0, 90.0) == pytest.approx(0.5 * 50.0 / 70.0)


def test_normalize_between():
    # 80 лежит между safe=70 и danger=90 → 0.5 + 0.5*(80-70)/(90-70) = 0.75
    assert normalize(80.0, 70.0, 90.0) == pytest.approx(0.75)


def test_normalize_above_danger():
    # 100 > danger=90 → 1.0 + (100-90)/90
    assert normalize(100.0, 70.0, 90.0) == pytest.approx(1.0 + 10.0 / 90.0)


# ---------------------------------------------------------------------------
# Драйверы
# ---------------------------------------------------------------------------
def test_thermal_driver_reads_file(tmp_path):
    base = tmp_path / "thermal"
    zone0 = base / "thermal_zone0"
    zone0.mkdir(parents=True)
    (zone0 / "type").write_text("acpitz")
    (zone0 / "temp").write_text("27800")
    zone1 = base / "thermal_zone1"
    zone1.mkdir()
    (zone1 / "type").write_text("x86_pkg_temp")
    (zone1 / "temp").write_text("45000")

    driver = ThermalZoneDriver(base_dir=base)
    reading = driver.read(
        {"key": "intero_cpu_temp", "type_pattern": "x86_pkg_temp|k10temp", "scale": 0.001}
    )
    # acpitz пропущен (не матчится), выбрана x86_pkg_temp: 45000 * 0.001 = 45 °C
    assert reading.status == "ok"
    assert reading.value == pytest.approx(45.0)


class _FakeCompleted:
    """Минимальная замена subprocess.CompletedProcess для теста nvidia-smi."""

    def __init__(self, stdout, returncode=0, stderr=""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def test_nvidia_smi_parses_output():
    mapping = {"temperature.gpu": "65\n", "memory.used": "100\n", "memory.total": "1000\n"}

    def fake_run(cmd, **_kwargs):
        field = cmd[1].split("=", 1)[1]
        return _FakeCompleted(mapping[field])

    driver = NvidiaSmiDriver(which=lambda _name: "/usr/bin/nvidia-smi", run=fake_run)

    temp = driver.read({"key": "intero_gpu_temp", "query": "temperature.gpu"})
    assert temp.status == "ok"
    assert temp.value == pytest.approx(65.0)

    mem = driver.read(
        {"key": "intero_gpu_mem", "query": "memory.used", "denominator_query": "memory.total"}
    )
    assert mem.status == "ok"
    assert mem.value == pytest.approx(0.1)  # 100 / 1000


def test_nvidia_smi_missing_binary():
    driver = NvidiaSmiDriver(which=lambda _name: None)
    reading = driver.read({"key": "intero_gpu_temp", "query": "temperature.gpu"})
    assert reading.status == "missing"
    assert reading.value is None


def test_psutil_driver():
    class _Mem:
        percent = 42.0

    class _Ps:
        def cpu_percent(self, interval=None):
            return 12.5

        def virtual_memory(self):
            return _Mem()

    driver = PsutilDriver(psutil_module=_Ps())
    load = driver.read({"key": "intero_cpu_load", "method": "cpu_percent"})
    assert load.status == "ok"
    assert load.value == pytest.approx(12.5)

    ram = driver.read(
        {"key": "intero_ram_pressure", "method": "virtual_memory", "field": "percent"}
    )
    assert ram.value == pytest.approx(42.0)


def test_instrumented_driver():
    driver = InstrumentedDriver()
    reading = driver.read({"key": "intero_model_latency", "source": "llm_bridge"})
    assert reading.status == "missing"
    assert reading.value is None


def test_disk_await_first_poll_hold_last(tmp_path):
    """disk_await считает ДЕЛЬТУ: первый poll → None/ok, второй → средний await.

    Это защищает от наивной реализации «прочитать абсолютный счётчик»: на первом
    poll дельты нет, поэтому value=None ("здоров, но числа нет" → hold_last).
    """
    block = tmp_path / "block"
    device = block / "sda"
    device.mkdir(parents=True)
    stat = device / "stat"
    # Поля stat: [0]=read_ios [3]=read_ticks [4]=write_ios [7]=write_ticks
    stat.write_text("100 0 0 50 100 0 0 50 0 0 0")

    driver = DiskAwaitDriver(block_dir=block)
    first = driver.read({"key": "intero_disk_io", "device": "auto"})
    assert first.status == "ok"
    assert first.value is None  # первый poll — дельты ещё нет

    stat.write_text("120 0 0 60 120 0 0 60 0 0 0")
    second = driver.read({"key": "intero_disk_io", "device": "auto"})
    # Δread_ios=20, Δread_ticks=10, Δwrite_ios=20, Δwrite_ticks=10 → 20 / 40 = 0.5 мс
    assert second.status == "ok"
    assert second.value == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# Агрегация по активному подмножеству (§9.1/§9.2)
# ---------------------------------------------------------------------------
def test_aggregate_max_multi_server():
    config = _config([
        _server("a", sensors=[_sensor("intero_ram_pressure", driver="fa", safe=80, danger=95)]),
        _server("b", sensors=[_sensor("intero_ram_pressure", driver="fb", safe=80, danger=95)]),
    ])
    # raw 40 → 0.25 ; raw 90 → 0.5 + 0.5*(90-80)/15 = 0.8333 ; max = 0.8333
    drivers = {"fa": FakeDriver(lambda _s: SensorReading(40.0, "ok")),
               "fb": FakeDriver(lambda _s: SensorReading(90.0, "ok"))}
    manager = InteroceptionManager(config, drivers=drivers, time_fn=lambda: 0.0)
    snapshot = manager.collect(0)
    assert snapshot.values["intero_ram_pressure"] == pytest.approx(0.5 + 0.5 * 10.0 / 15.0)


def test_aggregate_weighted_mean_multi_server():
    config = _config([
        _server("a", weight=1.0,
                sensors=[_sensor("intero_cpu_load", driver="fa", safe=80, danger=97,
                                 aggregate="weighted_mean")]),
        _server("b", weight=3.0,
                sensors=[_sensor("intero_cpu_load", driver="fb", safe=80, danger=97,
                                 aggregate="weighted_mean")]),
    ])
    # raw 32 → 0.2 ; raw 83.4 → 0.6 ; weighted_mean = (0.2*1 + 0.6*3)/4 = 0.5
    drivers = {"fa": FakeDriver(lambda _s: SensorReading(32.0, "ok")),
               "fb": FakeDriver(lambda _s: SensorReading(83.4, "ok"))}
    manager = InteroceptionManager(config, drivers=drivers, time_fn=lambda: 0.0)
    snapshot = manager.collect(0)
    assert snapshot.values["intero_cpu_load"] == pytest.approx(0.5)


def test_add_server_does_not_change_formula():
    """Добавление сервера не меняет формулу: max остаётся max.

    Один сервер (raw 87 → 0.7333) против двух серверов (те же 0.7333 + нижний
    0.25). Результат остаётся максимумом, а не средним — формула (из конфига)
    не зависит от числа серверов.
    """
    one = _config([_server("a", sensors=[
        _sensor("intero_ram_pressure", driver="fa", safe=80, danger=95, aggregate="max")])])
    two = _config([
        _server("a", sensors=[
            _sensor("intero_ram_pressure", driver="fa", safe=80, danger=95, aggregate="max")]),
        _server("b", sensors=[
            _sensor("intero_ram_pressure", driver="fb", safe=80, danger=95, aggregate="max")]),
    ])
    m1 = InteroceptionManager(one, drivers={"fa": FakeDriver(lambda _s: SensorReading(87.0, "ok"))},
                              time_fn=lambda: 0.0)
    m2 = InteroceptionManager(two, drivers={
        "fa": FakeDriver(lambda _s: SensorReading(87.0, "ok")),
        "fb": FakeDriver(lambda _s: SensorReading(40.0, "ok")),
    }, time_fn=lambda: 0.0)
    v1 = m1.collect(0).values["intero_ram_pressure"]
    v2 = m2.collect(0).values["intero_ram_pressure"]
    assert v1 == pytest.approx(0.5 + 0.5 * 7.0 / 15.0)  # 0.7333
    assert v2 == pytest.approx(v1)  # нижний сервер не изменил max


# ---------------------------------------------------------------------------
# Fallback: missing/error → hold_last (не danger), stale → assume_danger
# ---------------------------------------------------------------------------
def test_missing_sensor_hold_last():
    """Отсутствующий/ошибочный датчик → hold_last (0.0), НЕ PROTECTION.

    На первом же poll (после этого — тем более) значение 0.0, статус hold_last.
    Тот же результат для status="error".
    """
    config = _config([_server(sensors=[
        _sensor("intero_ram_pressure", driver="fm", safe=80, danger=95)])])

    missing = InteroceptionManager(
        config, drivers={"fm": FakeDriver(lambda _s: SensorReading(None, "missing"))},
        time_fn=lambda: 0.0,
    )
    snap = missing.collect(0)
    assert snap.values["intero_ram_pressure"] == pytest.approx(0.0)
    assert snap.statuses["intero_ram_pressure"] == "hold_last"

    erroring = InteroceptionManager(
        config, drivers={"fm": FakeDriver(lambda _s: SensorReading(None, "error"))},
        time_fn=lambda: 0.0,
    )
    assert erroring.collect(0).statuses["intero_ram_pressure"] == "hold_last"


def test_stale_sensor_assume_danger():
    """Был ok → замолчал: < порога = hold_last, ≥ порога = assume_danger.

    Детерминированно через time_fn (без sleep): t=0 (ok 42), t=1 (missing, 1 c <
    30 c → hold_last), t=31 (missing, 31 c > 30 c → assume_danger 1.0).
    """
    config = _config([_server(sensors=[
        _sensor("intero_ram_pressure", driver="fs", safe=80, danger=95)])])
    seq = [SensorReading(42.0, "ok"), SensorReading(None, "missing"), SensorReading(None, "missing")]
    manager = InteroceptionManager(
        config, drivers={"fs": SequenceDriver(seq)}, time_fn=Clock([0.0, 1.0, 31.0])
    )
    expected_norm = 0.5 * 42.0 / 80.0

    first = manager.collect(0)
    assert first.values["intero_ram_pressure"] == pytest.approx(expected_norm)
    assert first.statuses["intero_ram_pressure"] == "satisfied"

    second = manager.collect(1)  # прошло 1 c < 30 c
    assert second.values["intero_ram_pressure"] == pytest.approx(expected_norm)
    assert second.statuses["intero_ram_pressure"] == "hold_last"

    third = manager.collect(2)  # прошло 31 c > 30 c
    assert third.values["intero_ram_pressure"] == pytest.approx(1.0)
    assert third.statuses["intero_ram_pressure"] == "assume_danger"


# ---------------------------------------------------------------------------
# Обновление h_t: перезапись, а не градиент
# ---------------------------------------------------------------------------
def test_update_state_overwrites_not_gradients():
    config = _config([_server(sensors=[
        _sensor("intero_cpu_temp", driver="ft", safe=70, danger=90)])])
    # 78 °C → 0.7 ; 88 °C → 0.95. Второе значение должно ПЕРЕЗАПИСАТЬ, не смешаться.
    manager = InteroceptionManager(
        config,
        drivers={"ft": SequenceDriver([SensorReading(78.0, "ok"), SensorReading(88.0, "ok")])},
        time_fn=lambda: 0.0,
    )
    h0 = StateVector()
    h1 = manager.apply(h0, 0)
    h2 = manager.apply(h1, 1)
    assert h0.intero_cpu_temp == pytest.approx(0.0)   # исходный вектор не мутирован
    assert h1.intero_cpu_temp == pytest.approx(0.7)
    assert h2.intero_cpu_temp == pytest.approx(0.95)  # полная перезапись


# ---------------------------------------------------------------------------
# Viability margin (§8.7): один высокий сенсор, остальные 0.0 (дефолт StateVector)
# ---------------------------------------------------------------------------
def test_margin_one_below_knee():
    # cpu_temp 78 °C → norm 0.7 < knee 0.8 ; остальные 12 полей = 0.0 → margin 1.0
    config = _config([_server(sensors=[
        _sensor("intero_cpu_temp", driver="ft", safe=70, danger=90)])])
    manager = InteroceptionManager(
        config, drivers={"ft": FakeDriver(lambda _s: SensorReading(78.0, "ok"))},
        time_fn=lambda: 0.0,
    )
    h = manager.apply(StateVector(), 0)
    assert h.viability_margin == pytest.approx(1.0)


def test_margin_zero_at_danger():
    # cpu_temp 90 °C → norm 1.0 → d=0 → margin 0.0
    config = _config([_server(sensors=[
        _sensor("intero_cpu_temp", driver="ft", safe=70, danger=90)])])
    manager = InteroceptionManager(
        config, drivers={"ft": FakeDriver(lambda _s: SensorReading(90.0, "ok"))},
        time_fn=lambda: 0.0,
    )
    h = manager.apply(StateVector(), 0)
    assert h.viability_margin == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Симулятор субстрата: 7 сценариев (параметризация)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Storage-health драйвер: write_probe append-only истории (§9.4)
# ---------------------------------------------------------------------------
def test_storage_health_driver_missing_without_db():
    """Без БД драйвер возвращает missing → менеджер даёт hold_last 0.0 (не danger)."""
    from homeostatic_core.interoception.drivers.storage_health import StorageHealthDriver

    driver = StorageHealthDriver()
    reading = driver.read({"key": "intero_storage_risk"})
    assert reading.status == "missing"
    assert reading.value == 0.0


def test_storage_health_driver_error_on_db_failure():
    """Падение БД → status=error, риск 1.0 (PROTECTION), без исключения наружу."""

    class _FailingDB:
        def connect(self):
            raise RuntimeError("db down")

    from homeostatic_core.interoception.drivers.storage_health import StorageHealthDriver

    driver = StorageHealthDriver(db=_FailingDB())
    reading = driver.read({"key": "intero_storage_risk"})
    assert reading.status == "error"
    assert reading.value == 1.0


def test_storage_health_driver_healthy_on_nonempty_db():
    """Непустая история → status=ok, риск 0.0 (append-only история здорова)."""

    class _Cursor:
        def fetchone(self):
            return (5, "2026-01-01T00:00:00")

    class _Conn:
        def execute(self, *_args, **_kwargs):
            return _Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    class _DB:
        def connect(self):
            return _Conn()

    from homeostatic_core.interoception.drivers.storage_health import StorageHealthDriver

    driver = StorageHealthDriver(db=_DB())
    reading = driver.read({"key": "intero_storage_risk"})
    assert reading.status == "ok"
    assert reading.value == 0.0


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_simulator_scenarios(scenario):
    """Опасные сценарии → margin 0; нормальные/отказ/high_load_below_knee → margin 1."""
    simulator = SubstrateSimulator(scenario)
    manager = InteroceptionManager(
        _full_config(), drivers=simulator.drivers(), time_fn=lambda: 0.0
    )
    snapshot = manager.collect(0)
    if scenario in ("gpu_overheat", "ram_pressure", "disk_full", "model_slow"):
        assert snapshot.margin == pytest.approx(0.0)
    else:  # normal, sensor_failure, high_load_below_knee
        assert snapshot.margin == pytest.approx(1.0)



