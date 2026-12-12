"""
scripts/check_substrate_availability.py

Pre-flight substrate availability check for homeostatic-core (Phase 0.6a).

This is a MANUAL pre-flight check run on a fresh machine before starting
Phase 0. It is intentionally NOT a pytest test. It reads the interoception
config, probes every configured sensor on every enabled server, and prints:

  1) a per-(server, sensor) table with STATUS, VALUE, NORM, static CRITICALITY
     and the dynamic EFFECTIVE outcome;
  2) a per-sensor aggregated verdict that tells whether Phase 0 would start
     in PROTECTION or is ready.

Core idea (see docs/hardware_requirements.md):
  * agency depends on a real substrate; a missing critical sensor does NOT lock
    the loop into PROTECTION as long as it falls back to hold_last (0.0);
  * a critical sensor forces PROTECTION only when it is carried by an enabled
    server AND is stale (on_stale: assume_danger) or reads danger (norm >= 1.0);
  * a critical sensor that no enabled server carries is SKIPPED (hold_last),
    not an error: an undeployed GPU node must not lock the loop forever.

Remote servers are not reached over the network in 0.6a (no transport yet);
the script prints the manual commands to run on them instead.

Exit code: 0 if Phase 0 would be ready, 1 if it would start in PROTECTION.
"""

import argparse
import json
import logging
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import psutil
import yaml

__version__ = "1.0.0"
__description__ = "Manual pre-flight substrate availability check for Phase 0.6a"

# Логгер для модуля
logger = logging.getLogger(__name__)

# Конфиг интероцепции лежит внутри пакета; путь вычисляется от корня репозитория.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "homeostatic_core"
    / "configs"
    / "interoception_config.yaml"
)

# Псевдонимы, означающие «эта же машина». Для них сенсоры проверяются локально.
_LOCAL_HOST_ALIASES = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def normalize(value: Optional[float], safe: Optional[float], danger: Optional[float]) -> Optional[float]:
    """Нормализует сырое значение по §9.2 спеки.

    0.0 — идеально; 0.5 — граница safe; 1.0 — граница danger; >1.0 — нарушение.
    Нужно только для отчёта; рабочие формулы контура живут в драйверах 0.6b.
    Возвращает None, если значения или границы не заданы.
    """
    if value is None or safe is None or danger is None:
        return None
    if value <= safe:
        return 0.5 * value / safe if safe != 0 else 0.0
    if value <= danger:
        if danger == safe:
            return 0.5
        return 0.5 + 0.5 * (value - safe) / (danger - safe)
    return 1.0 + (value - danger) / danger if danger != 0 else 1.0


def detect_virtualization() -> str:
    """Определяет окружение: none | kvm | docker | lxc | ... (для честного отчёта).

    Сначала пробуем systemd-detect-virt, затем эвристики по cgroup и гипервизору.
    "none" означает bare metal — целевая платформа проекта.
    """
    exe = shutil.which("systemd-detect-virt")
    if exe:
        try:
            out = subprocess.run(
                [exe], capture_output=True, text=True, timeout=5, check=False
            )
            virt = (out.stdout or "").strip()
            if virt:
                return virt
        except (OSError, subprocess.SubprocessError) as exc:  # noqa: BLE001 - предвылетный чек
            logger.debug("systemd-detect-virt failed: %s", exc)
    try:
        cgroup = Path("/proc/1/cgroup").read_text(encoding="utf-8", errors="ignore")
        if "docker" in cgroup or "kubepods" in cgroup:
            return "docker"
        if "lxc" in cgroup:
            return "lxc"
    except OSError:
        pass
    try:
        hv = Path("/sys/hypervisor/type")
        if hv.exists():
            return hv.read_text(encoding="utf-8").strip() or "unknown-vm"
    except OSError:
        pass
    return "none"


def is_local_host(host: Optional[str]) -> bool:
    """Локальный ли сервер: loopback, имя текущей машины или её hostname."""
    if not host:
        return True
    h = str(host).strip().lower()
    if h in _LOCAL_HOST_ALIASES:
        return True
    names = {platform.node().lower(), socket.gethostname().lower()}
    short = platform.node().lower().split(".")[0]
    names.add(short)
    try:
        names.add(socket.getfqdn().lower())
    except OSError:
        pass
    return h in names


def load_config(path: str) -> dict[str, Any]:
    """Читает YAML-конфиг интероцепции; при отсутствии — понятная ошибка."""
    config_path = Path(path)
    if not config_path.exists():
        raise SystemExit(f"config not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# ------------------------------------------------------------------------------
# Пробы датчиков. Каждая функция принимает описание сенсора (dict из YAML) и
# возвращает кортеж (value, status, note):
#   value  — сырое значение в единицах сенсора либо None;
#   status — "ok" | "missing" | "error";
#   note   — короткая поясняющая строка для колонки NOTE (или None).
# Функции не бросают исключений наружу: ошибка драйвера превращается в status="error".
# ------------------------------------------------------------------------------


def probe_thermal_zone(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Ищет thermal-зону по type_pattern (re.fullmatch) и читает температуру.

    type_pattern — регулярное выражение, проверяемое на ПОЛНОЕ совпадение с
    содержимым /sys/class/thermal/thermal_zoneN/type (x86_pkg_temp, k10temp).
    Сырое значение домножается на scale (обычно 0.001: миллиградусы → °C).
    """
    pattern = sensor.get("type_pattern")
    scale = float(sensor.get("scale", 1.0))
    if not pattern:
        return None, "error", "no type_pattern"
    base = Path("/sys/class/thermal")
    if not base.exists():
        return None, "missing", "no /sys/class/thermal"
    for zone in sorted(base.glob("thermal_zone*")):
        try:
            zone_type = (zone / "type").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if re.fullmatch(pattern, zone_type):
            try:
                raw = float((zone / "temp").read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                return None, "error", f"cannot read {zone.name}/temp"
            return raw * scale, "ok", f"{zone.name}:{zone_type}"
    return None, "missing", f"no zone matching {pattern!r}"


def _nvidia_query(field: str) -> float:
    """Один запрос к nvidia-smi (первая GPU), возвращает число.

    Бросает исключение, если бинарь недоступен, вернул ошибку или пустой вывод.
    """
    exe = shutil.which("nvidia-smi")
    if not exe:
        raise FileNotFoundError("nvidia-smi not found")
    out = subprocess.run(
        [exe, f"--query-gpu={field}", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=10, check=False,
    )
    if out.returncode != 0:
        raise RuntimeError((out.stderr or "nvidia-smi failed").strip())
    first = out.stdout.strip().splitlines()[0].strip()
    return float(first)


def probe_nvidia_smi(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Читает поле GPU через nvidia-smi; поддерживает denominator_query (отношение).

    На машине без проприетарного драйвера (или AMD) бинаря нет → status="missing".
    Поля "query" и "denominator_query" обязаны быть непустыми строками — проверяем
    это явно (isinstance), чтобы не передавать None в nvidia-smi и не ловить
    невнятную ошибку; заодно это сужает тип для статического анализатора.
    """
    if not shutil.which("nvidia-smi"):
        return None, "missing", "nvidia-smi not found"
    query = sensor.get("query")
    if not isinstance(query, str) or not query:
        return None, "error", "sensor has no 'query'"
    denom_query = sensor.get("denominator_query")
    try:
        num = _nvidia_query(query)
        if denom_query is not None:
            if not isinstance(denom_query, str) or not denom_query:
                return None, "error", "invalid 'denominator_query'"
            den = _nvidia_query(denom_query)
            value = (num / den) if den else None
        else:
            value = num
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, ZeroDivisionError) as exc:
        return None, "error", f"nvidia-smi: {exc}"
    return value, "ok", None


def probe_psutil(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Читает метрику через psutil — самый стабильный источник (работает и в VM)."""
    method = sensor.get("method")
    try:
        if method == "cpu_percent":
            # Короткий интервал даёт не мгновенный ноль, а реальное среднее.
            return float(psutil.cpu_percent(interval=0.1)), "ok", None
        if method == "virtual_memory":
            field = sensor.get("field", "percent")
            return float(getattr(psutil.virtual_memory(), field)), "ok", None
        if method == "disk_usage":
            field = sensor.get("field", "percent")
            usage = psutil.disk_usage(sensor.get("path", "/"))
            return float(getattr(usage, field)), "ok", None
    except Exception as exc:  # noqa: BLE001 - предвылетный чек ловит всё
        return None, "error", f"psutil: {exc}"
    return None, "error", f"unknown psutil method {method!r}"


def probe_disk_await(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Приблизительная задержка ввода-вывода из /sys/block/<dev>/stat.

    await = (read_ticks + write_ticks) / (read_ios + write_ios) в миллисекундах.
    device: auto → первое реальное блочное устройство (не loop/ram/dm/sr).
    """
    device = sensor.get("device", "auto")
    try:
        block = Path("/sys/block")
        if device and device != "auto":
            devs = [device]
        else:
            devs = []
            for entry in sorted(block.iterdir()):
                name = entry.name
                if name.startswith(("loop", "ram", "dm-", "sr")):
                    continue
                devs.append(name)
        if not devs:
            return None, "missing", "no block device"
        name = devs[0]
        stat = (block / name / "stat").read_text(encoding="utf-8").split()
        read_ios, read_ticks = float(stat[0]), float(stat[3])
        write_ios, write_ticks = float(stat[4]), float(stat[7])
        total_ios = read_ios + write_ios
        if total_ios <= 0:
            return 0.0, "ok", f"{name}: no io yet"
        return (read_ticks + write_ticks) / total_ios, "ok", name
    except (OSError, ValueError, IndexError) as exc:
        return None, "error", f"disk_await: {exc}"


def probe_http(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Меряет задержку до health-эндпоинта. endpoint=null → missing (hold_last)."""
    import urllib.request

    endpoint = sensor.get("endpoint")
    if not endpoint:
        return None, "missing", "endpoint not configured (LLM not deployed)"
    timeout = float(sensor.get("timeout_s", 5))
    try:
        start = time.perf_counter()
        with urllib.request.urlopen(endpoint, timeout=timeout) as resp:  # noqa: S310 - внутренний health-probe
            resp.read(1)
        return time.perf_counter() - start, "ok", str(endpoint)
    except Exception as exc:  # noqa: BLE001 - сетевые ошибки любые
        return None, "error", f"http_probe: {exc}"


def probe_instrumented(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Инструментированный замер (llm_bridge). На 0.6a источника нет → missing."""
    return None, "missing", f"source {sensor.get('source')!r} not available on 0.6a"


def probe_storage_health(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Риск хранилища. На 0.6a — заглушка (0.0), реальные проверки в 0.10b."""
    return 0.0, "ok", "stub: always healthy on 0.6a"


def probe_process_uptime(sensor: dict[str, Any]) -> tuple[Optional[float], str, Optional[str]]:
    """Давление перезапуска = uptime / restart_interval_s (счётчик, не датчик)."""
    try:
        uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError) as exc:
        return None, "error", f"process_uptime: {exc}"
    interval = float(sensor.get("restart_interval_s", 86400))
    return (uptime / interval if interval else 0.0), "ok", None


# Реестр проб по имени драйвера (driver: из конфига).
PROBES: dict[str, Callable[[dict[str, Any]], tuple[Optional[float], str, Optional[str]]]] = {
    "thermal_zone": probe_thermal_zone,
    "nvidia_smi": probe_nvidia_smi,
    "psutil": probe_psutil,
    "disk_await": probe_disk_await,
    "http_probe": probe_http,
    "instrumented": probe_instrumented,
    "storage_health": probe_storage_health,
    "process_uptime": probe_process_uptime,
}

# Подсказки «что починить» для отсутствующих/ошибочных драйверов.
HINTS = {
    "thermal_zone": "modprobe coretemp (Intel) / k10temp (AMD); sudo sensors-detect --auto",
    "nvidia_smi": "install proprietary nvidia-driver; check nvidia-smi -L",
    "disk_await": "check /sys/block for a real non-loop device",
    "http_probe": "set endpoint once LLM is deployed (loopback 0.1/1.0; LAN 0.01/0.5)",
    "instrumented": "LLM not deployed on 0.6a; hold_last 0.0 is expected",
    "process_uptime": "check /proc/uptime",
    "psutil": "psutil is the base substrate; if it fails something is fundamentally wrong",
}

@dataclass
class Row:
    """Одна строка отчёта: результат пробы одного сенсора на одном сервере.

    status      — сырой статус пробы: ok | missing | error | stale (или "-" для skipped);
    effective   — итоговое поведение контура: satisfied | hold_last | assume_danger | skipped;
    criticality — статическая метка из YAML (critical | important | diagnostic);
    value/norm  — сырое значение и его нормализация (§9.2) либо None.
    """

    server: str
    sensor: str
    status: str
    value: Optional[float]
    norm: Optional[float]
    criticality: str
    effective: str
    driver: str
    role: str
    note: str = ""


def _status_to_effective(status: str) -> str:
    """Переводит статус пробы в поведение контура (EFFECTIVE).

    ok → satisfied (значение идёт в контур);
    stale → assume_danger (датчик замолчал → угроза);
    missing/error → hold_last (держим последнее, старт 0.0);
    прочее → skipped.
    """
    if status == "ok":
        return "satisfied"
    if status == "stale":
        return "assume_danger"
    if status in ("missing", "error"):
        return "hold_last"
    return "skipped"


def build_rows(config: dict[str, Any]) -> list[Row]:
    """Обходит servers: → sensors: и собирает список строк отчёта.

    • enabled: false            → skipped (not deployed), сенсор не читается;
    • enabled: true, не локальный → skipped (remote: transport not implemented in 0.6a);
    • enabled: true, локальный    → реальная проба драйвера + нормализация.
    Логика «no enabled server carries it» получается сама: у disabled-серверов
    строки помечены skipped и не попадают в агрегацию.
    """
    rows: list[Row] = []
    for server in config.get("servers") or []:
        name = str(server.get("name", "?"))
        role = str(server.get("role", ""))
        enabled = bool(server.get("enabled", True))
        local = is_local_host(server.get("host"))
        for sensor in server.get("sensors") or []:
            key = str(sensor.get("key", "?"))
            crit = str(sensor.get("criticality", "important"))
            driver = str(sensor.get("driver", ""))
            if not enabled:
                rows.append(Row(name, key, "-", None, None, crit, "skipped", driver, role, "not deployed"))
                continue
            if not local:
                rows.append(Row(name, key, "-", None, None, crit, "skipped", driver, role,
                                "remote: transport not implemented in 0.6a"))
                continue
            probe = PROBES.get(driver)
            if probe is None:
                rows.append(Row(name, key, "error", None, None, crit, "hold_last", driver, role,
                                f"unknown driver {driver!r}"))
                continue
            value, status, note = probe(sensor)
            norm = normalize(value, sensor.get("safe_max"), sensor.get("danger_max")) if status == "ok" else None
            rows.append(Row(name, key, status, value, norm, crit, _status_to_effective(status),
                            driver, role, note or ""))
    return rows


def aggregate_and_verdict(
    rows: list[Row],
) -> tuple[list[tuple[str, str, str, Optional[float], str]], bool]:
    """Сводит строки по сенсору и решает, стартует ли Phase 0 в PROTECTION.

    Правило вердикта (см. docs/hardware_requirements.md §5.6):
      * critical-сенсор, который не несёт ни один enabled-сервер → skipped,
        hold_last 0.0, НЕ protection (например gpu_* без GPU-сервера);
      * critical-сенсор, несомый enabled-сервером, stale → assume_danger → PROTECTION;
      * critical-сенсор, несомый enabled-сервером, читает danger (norm >= 1.0) → PROTECTION;
      * critical-сенсор missing/error → hold_last 0.0, НЕ protection.
    Возвращает (summary, protection), где summary — список
    (sensor, criticality, effective, worst_norm, note).
    """
    by_sensor: dict[str, list[Row]] = {}
    for r in rows:
        by_sensor.setdefault(r.sensor, []).append(r)

    summary: list[tuple[str, str, str, Optional[float], str]] = []
    protection = False
    for sensor, rs in by_sensor.items():
        crit = rs[0].criticality
        enabled = [r for r in rs if r.effective != "skipped"]
        if not enabled:
            summary.append((sensor, crit, "skipped", None, "no enabled server carries it"))
            continue
        statuses = [r.status for r in enabled]
        if "stale" in statuses:
            eff, note = "assume_danger", "stale sensor -> PROTECTION"
        elif "ok" in statuses:
            eff = "satisfied"
            ok_notes = [r.note for r in enabled if r.status == "ok" and r.note]
            note = ok_notes[0] if ok_notes else ""
        else:
            eff, note = "hold_last", "missing/error -> hold_last 0.0"
        ok_norms = [r.norm for r in enabled if r.status == "ok" and r.norm is not None]
        worst = max(ok_norms) if ok_norms else None
        summary.append((sensor, crit, eff, worst, note))
        if crit == "critical":
            if eff == "assume_danger":
                protection = True
            if eff == "satisfied" and worst is not None and worst >= 1.0:
                protection = True

    summary.sort(key=lambda item: item[0])
    return summary, protection


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    """Печатает простую выровненную текстовую таблицу (вывод на английском)."""
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    fmt = "  ".join(f"{{:<{width}}}" for width in widths)
    print(fmt.format(*headers))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print(fmt.format(*[str(cell) for cell in row]))


def print_rows(rows: list[Row]) -> None:
    """Печатает таблицу по (server, sensor) с STATUS / VALUE / NORM / EFFECTIVE."""
    headers = ["SERVER", "SENSOR", "STATUS", "VALUE", "NORM", "CRITICALITY", "EFFECTIVE", "NOTE"]
    table: list[list[str]] = []
    for r in rows:
        value = "—" if r.value is None else f"{r.value:.2f}"
        norm = "—" if r.norm is None else f"{r.norm:.2f}"
        table.append([r.server, r.sensor, r.status, value, norm, r.criticality, r.effective, r.note])
    _print_table(headers, table)


def print_summary(
    summary: list[tuple[str, str, str, Optional[float], str]], protection: bool
) -> None:
    """Печатает агрегированный по сенсорам вердикт и итоговую строку."""
    headers = ["SENSOR", "CRITICALITY", "EFFECTIVE", "NORM", "NOTE"]
    table: list[list[str]] = []
    for sensor, crit, eff, worst, note in summary:
        norm = "—" if worst is None else f"{worst:.2f}"
        table.append([sensor, crit, eff, norm, note])
    _print_table(headers, table)
    print()
    if protection:
        print("VERDICT: Phase 0 will start in PROTECTION. Fix critical stale/danger sensors above.")
    else:
        print("VERDICT: Ready for Phase 0. No critical sensor is stale or in danger.")


def main(argv: Optional[list[str]] = None) -> int:
    """Точка входа: читает конфиг, пробует серверы, печатает отчёт и вердикт.

    Возвращает 0, если Phase 0 готова, и 1, если стартует в PROTECTION — это
    удобно использовать как предполётный гейт в CI.
    """
    parser = argparse.ArgumentParser(
        description="Manual pre-flight substrate availability check (Phase 0.6a)."
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH),
                        help="path to interoception_config.yaml")
    parser.add_argument("--json", action="store_true",
                        help="emit machine-readable JSON instead of tables")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    config = load_config(args.config)
    virt = detect_virtualization()
    rows = build_rows(config)
    summary, protection = aggregate_and_verdict(rows)

    if args.json:
        payload = {
            "environment": virt,
            "config": args.config,
            "rows": [asdict(r) for r in rows],
            "summary": [
                {"sensor": s, "criticality": c, "effective": e, "norm": n, "note": note}
                for (s, c, e, n, note) in summary
            ],
            "protection": protection,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if protection else 0

    print(f"Environment      : {virt}")
    if virt != "none":
        print("WARNING          : not bare metal; intero_* may not reflect real stakes.")
    print(f"Config           : {args.config}")
    print()
    print("Per (server, sensor) probe:")
    print_rows(rows)

    hints = []
    for r in rows:
        if r.status in ("missing", "error") and r.driver in HINTS:
            hints.append(f"  {r.server}/{r.sensor}: {HINTS[r.driver]}")
    if hints:
        print()
        print("Fixes:")
        for hint in sorted(set(hints)):
            print(hint)

    print()
    print("Per-sensor aggregated verdict:")
    print_summary(summary, protection)
    return 1 if protection else 0


if __name__ == "__main__":
    sys.exit(main())




