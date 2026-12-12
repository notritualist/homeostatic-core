# Требования к субстрату (hardware requirements)

Документ описывает, на каком железе homeostatic-core может работать честно,
что именно читают датчики интероцепции, какие пакеты/модули нужны и как
проверить машину до запуска. Он дополняет спеку (§9) и фиксирует то, чего в
спеке изначально не было: доступность датчиков — это **предусловие агентности**,
а не «удобство разработки».

---

## §1. Целевая платформа

**Целевая платформа — Debian x86-64 (amd64) bare metal.**

Запуск в VM/контейнере технически возможен, но агентность ограничена:
`intero_*` не отражают реальные ставки (виртуализированные датчики,
отсутствие thermal, отсутствие GPU). Для разработки/CI — допустимо.
Для боевого контура — только bare metal.

Почему это важно. Агентность в смысле спеки держится на одном столпе —
интероцепции индексической (принцип #16). Цепочка жёсткая:

```
реальный датчик → intero_* → viability_margin → threat_gain → threat → mode → actions
```

Без датчиков нет `intero_*`; без `intero_*` нет `viability_margin`; без margin
нет `threat_gain`; без threat нет PROTECTION. Всё, что ниже (F_t, valence,
gains, modes, controller), **наследует** от этого столпа.

Поэтому если субстрат не даёт данных — зазоры не закрываются. Мы не
«доказываем Я», мы «закрываем функциональные зазоры на доступном субстрате».
Если субстрат недоступен, система либо уходит в PROTECTION навсегда (если
считать отказ датчика угрозой), либо честно держит `hold_last 0.0` (если
различать «нет датчика» и «датчик отказал»). Ниже описано, как именно.

> ⚠️ Не запускайте боевой контур в Docker/VM и не удивляйтесь PROTECTION.
> Виртуализированные датчики либо отсутствуют, либо показывают хост. Это не
> баг кода — это свойство субстрата. Перед запуском на новой машине выполните
> `scripts/check_substrate_availability.py` и устраните `missing` critical.

---

## §2. Minimum viable substrate (5.1)

Минимальный субстрат, на котором контур агентен, — это машина, где работает
`psutil` и доступны хотя бы критичные датчики своего узла.

- **`psutil` — единственный стабильный датчик.** `cpu_percent`,
  `virtual_memory`, `disk_usage`, `disk_io_counters` работают везде, включая
  VM и контейнеры. Это базовый минимум: если даже `psutil` не работает —
  что-то катастрофически не так с окружением, и запускать контур нельзя.
- **Температуры (CPU/GPU), питание, диск-IO** — зависят от железа и драйверов
  (см. §3–§4). Их отсутствие на 0.6 не обязано блокировать: сенсор получает
  `hold_last 0.0` и не тянет контур в PROTECTION (см. §5.6).
- **LLM (`intero_model_latency`) и GPU (`intero_gpu_*`)** — опциональны на
  Фазе 0. Пока LLM/GPU-узел не развёрнуты, соответствующие сенсоры `skipped`
  (см. §5.6), а не «угроза».

Итог: **bare metal Debian x86-64 + рабочий `psutil`** — это минимально
достаточный субстрат для старта Фазы 0. Всё остальное добавляет точность, но
не является жёстким блокером, если правильно настроена семантика fallback.

---

## §3. Debian setup recipe

### 3.1. Базовые утилиты

```bash
# lm-sensors — диагностика чипсета/вентиляторов/напряжений
# nvme-cli    — диагностика NVMe (опционально)
# nvidia-driver — ТОЛЬКО если есть NVIDIA GPU (проприетарный драйвер, не nouveau)
sudo apt install lm-sensors nvme-cli
# sudo apt install nvidia-driver   # если NVIDIA
```

### 3.2. Определение чипов и модулей ядра

```bash
# 1. Автопоиск датчиков (создаст /etc/modules-load.d/ и подскажет модули)
sudo sensors-detect --auto

# 2. Применить загрузку модулей
sudo systemctl restart kmod

# 3. Проверить, что видит lm-sensors
sensors
```

### 3.3. `thermal_zone` — источник `intero_cpu_temp`; `sensors` — диагностика

Это два РАЗНЫХ инструмента, и их нельзя путать:

| Инструмент | Что даёт | Роль на 0.6a |
|---|---|---|
| `/sys/class/thermal/thermal_zoneN/temp` (по `type`) | температура CPU-пакета (`x86_pkg_temp`, `k10temp`) | **источник** `intero_cpu_temp` |
| `sensors` / lm-sensors | чипсет (`nct6798` и т.п.), вентиляторы, напряжения | **диагностика**; в `intero_*` НЕ идёт |

Внимание: `nct6798` (Nuvoton, модуль `nct6775`) — это **чипсет**, а не CPU.
Температура чипсета не является `intero_cpu_temp`. `intero_cpu_temp` берётся
исключительно из thermal-зоны по типу (см. §5.5 про `type_pattern`).

### 3.4. `modprobe recipes` — таблица модулей

`lm-sensors` сам модули не грузит. `coretemp`/`k10temp` обычно грузятся
автоматически на современных ядрах; чипсетные модули — часто нет.

| Семейство чипа | Модуль | Параметры / примечание | Альтернатива |
|---|---|---|---|
| Intel CPU | `coretemp` | обычно авто; зона `x86_pkg_temp` | — |
| AMD CPU | `k10temp` | обычно авто; зона `k10temp` | — |
| Nuvoton (nct67xx) | `nct6775` | иногда нужен `modprobe nct6775` | `sensors` |
| ITE (it87xx) | `it87` | часто `force_id=0x8628` (значение из `sensors-detect`) | BIOS Super IO |
| Серверы (SuperMicro/Dell) | `ipmi` | `ipmitool sensor`, а не lm-sensors | SMC/IPMI |
| NVIDIA GPU | `nvidia` | только проприетарный драйвер; `nvidia-smi` при nouveau НЕ работает | `hwmon` GPU (AMD) |

Диагностика «почему нет зоны»:

```bash
ls /sys/class/thermal/
for z in /sys/class/thermal/thermal_zone*/type; do echo "$z: $(cat $z)"; done
```

## §4. Hardware profiles

Таблица известных конфигураций. Профиль заполняется по результатам
`scripts/check_substrate_availability.py` на конкретной машине.

| Платформа | thermal_zone | CPU temp | Chipset temp | GPU | Power | Заметки |
|---|---|---|---|---|---|---|
| Desktop Intel + NVIDIA | `x86_pkg_temp` | `coretemp` ✓ | `nct6775` (часто нужен modprobe) | `nvidia-smi` ✓ | `intel-rapl` ✓ | Мин. проблем |
| Desktop AMD + NVIDIA | `k10temp` | `k10temp` ✓ | `it87 force_id=0x8628` | `nvidia-smi` ✓ | `amd_energy` (часто ✗) | Chipset — боль |
| Laptop Intel (Optimus) | `x86_pkg_temp` | `coretemp` ✓ | ✗ | `nvidia-smi` (нужен `prime-select nvidia`) | `power_supply` | prime-select |
| Server SuperMicro/Dell | `acpitz` часто | ✗ | IPMI (`ipmitool`) | `nvidia-smi` если GPU | IPMI | lm-sensors бесполезен |
| VM KVM/VirtualBox | пусто | ✗ | ✗ | ✗ (или passthrough) | ✗ | Только psutil |
| Docker на bare metal | read-only / хост | хост | ✗ | `--gpus` + runtime | ✗ | mount'ы |

### §4.1. Эталон-профиль машины разработки (0.6a)

Снято `scripts/check_substrate_availability.py` + `sensors` + `nvidia-smi`.
Колонка «На что влияет» связывает каждый параметр с конкретным `intero_*`
(или показывает, что параметр идёт только в диагностику).

| Параметр | Значение | На что влияет |
|---|---|---|
| Окружение | `systemd-detect-virt` → `none` | bare metal, все датчики доступны |
| thermal_zone0 | `acpitz` (~27.8 °C) | не `intero_cpu_temp`; чипсет |
| thermal_zone1 | `iwlwifi_1` (N/A) | не `intero_cpu_temp`; Wi-Fi |
| thermal_zone2 | `x86_pkg_temp` (~43–45 °C) | `intero_cpu_temp` (`re.fullmatch`) |
| CPU | Intel `coretemp`, package id 0 | диагностика в `sensors` |
| Chipset | `nct6798` (Nuvoton, `nct6775`) | диагностика, не `intero_*` |
| GPU | NVIDIA RTX 5060 Ti | `intero_gpu_*` через `nvidia-smi` |
| GPU power | 16 W / 180 W (norm ≈ 0.09) | `intero_power_draw` (diagnostic) |
| Powercap | `intel-rapl:0` = `package-0` | не `power_draw`; CPU-power в 0.7+ |
| Отсутствуют | `rocm-smi`, `ipmitool` | ожидаемо для desktop NVIDIA |

Этот профиль — «Desktop Intel + NVIDIA, минимально проблемный». На нём
`check_substrate_availability.py` даёт вердикт **Ready for Phase 0**.

### §4.2. Дифф-эталон: дословный вывод чек-скрипта

Так выглядит вывод на эталонной машине (13 строк по `(SERVER, SENSOR)` + итоговый
вердикт). На новой машине запустите скрипт и сравните построчно.

> **Важно про дрейф значений.** Колонки `VALUE`/`NORM` зависят от момента
> (температура, загрузка, uptime) — они меняются между запусками. **Стабильный**
> дифф-эталон — это колонки `STATUS` / `CRITICALITY` / `EFFECTIVE`, поле `NOTE`
> (например `thermal_zone2:x86_pkg_temp`, `stub: always healthy on 0.6a`) и
> итоговый `VERDICT`. Строка `Config` содержит путь конкретной машины.

```text
Environment      : none
Config           : /mnt/work/homeostatic-core/src/homeostatic_core/configs/interoception_config.yaml

Per (server, sensor) probe:
SERVER    SENSOR                   STATUS   VALUE  NORM  CRITICALITY  EFFECTIVE  NOTE
--------  -----------------------  -------  -----  ----  -----------  ---------  ------------------------------------------
main-srv  intero_cpu_temp          ok       42.00  0.30  critical     satisfied  thermal_zone2:x86_pkg_temp
main-srv  intero_cpu_load          ok       11.20  0.07  important    satisfied
main-srv  intero_ram_pressure      ok       17.80  0.11  critical     satisfied
main-srv  intero_disk_space        ok       34.50  0.20  critical     satisfied
main-srv  intero_disk_io           ok       0.50   0.01  important    satisfied  nvme0n1
main-srv  intero_net_latency       missing  —      —     diagnostic   hold_last  endpoint not configured (LLM not deployed)
main-srv  intero_storage_risk      ok       0.00   0.00  critical     satisfied  stub: always healthy on 0.6a
main-srv  intero_restart_pressure  ok       0.62   0.39  diagnostic   satisfied
gpu-srv   intero_gpu_temp          -        —      —     critical     skipped    not deployed
gpu-srv   intero_gpu_load          -        —      —     important    skipped    not deployed
gpu-srv   intero_gpu_mem           -        —      —     critical     skipped    not deployed
gpu-srv   intero_power_draw        -        —      —     diagnostic   skipped    not deployed
gpu-srv   intero_model_latency     -        —      —     critical     skipped    not deployed

Fixes:
  main-srv/intero_net_latency: set endpoint once LLM is deployed (loopback 0.1/1.0; LAN 0.01/0.5)

Per-sensor aggregated verdict:
SENSOR                   CRITICALITY  EFFECTIVE  NORM  NOTE
-----------------------  -----------  ---------  ----  ------------------------------
intero_cpu_load          important    satisfied  0.07
intero_cpu_temp          critical     satisfied  0.30  thermal_zone2:x86_pkg_temp
intero_disk_io           important    satisfied  0.01  nvme0n1
intero_disk_space        critical     satisfied  0.20
intero_gpu_load          important    skipped    —     no enabled server carries it
intero_gpu_mem           critical     skipped    —     no enabled server carries it
intero_gpu_temp          critical     skipped    —     no enabled server carries it
intero_model_latency     critical     skipped    —     no enabled server carries it
intero_net_latency       diagnostic   hold_last  —     missing/error -> hold_last 0.0
intero_power_draw        diagnostic   skipped    —     no enabled server carries it
intero_ram_pressure      critical     satisfied  0.11
intero_restart_pressure  diagnostic   satisfied  0.39
intero_storage_risk      critical     satisfied  0.00  stub: always healthy on 0.6a

VERDICT: Ready for Phase 0. No critical sensor is stale or in danger.
```

Что должно совпасть при построчном сравнении на bare-metal desktop Intel+NVIDIA:
`intero_cpu_temp → ok / satisfied / NOTE=thermal_zoneN:x86_pkg_temp`; `cpu_load`,
`ram_pressure`, `disk_space`, `disk_io`, `storage_risk` — `ok / satisfied`;
`intero_net_latency → hold_last` (пока нет LLM); все `gpu-srv` строки — `skipped /
not deployed`; итог — `Ready for Phase 0`. Расхождения `STATUS` для temperature/psutil
датчиков — повод идти в §3 (`modprobe`) и §5.5.

---

## §5. Источники данных по датчикам

### §5.1. psutil — базовый минимум

`psutil` покрывает `cpu_load` (cpu_percent), `ram_pressure`
(virtual_memory().percent), `disk_space` (disk_usage().percent). Работает в
любом окружении. Если он недоступен — окружение непригодно.

### §5.2. thermal_zone → `intero_cpu_temp`

Читаем `/sys/class/thermal/thermal_zoneN/temp` (миллиградусы, `scale 0.001`),
выбирая зону по `type`. Нумерация зон на разных машинах разная, поэтому:
**маппинг по типу, а не по номеру** (см. §5.5).

### §5.3. nvidia_smi → `intero_gpu_*`, `intero_power_draw`

`nvidia-smi --query-gpu=<field> --format=csv,noheader,nounits`.
Работает только с проприетарным драйвером NVIDIA (не nouveau). На гибридной
графике нужен `prime-select nvidia` или `__NV_PRIME_RENDER_OFFLOAD=1`.
Для AMD GPU `nvidia-smi` бесполезен — там нужен `rocm-smi` или
`/sys/class/drm/card0/device/hwmon/hwmonN/temp1_input` (см. §5.5).

### §5.4. disk_io, disk_space, net_latency, storage_risk, restart_pressure

- `intero_disk_io` — из `/sys/block/<dev>/stat` по **ДЕЛЬТЕ** между poll'ами (счётчики накопительные с момента загрузки): `await = (Δread_ticks+Δwrite_ticks)/(Δread_ios+Δwrite_ios)`. Первый poll → дельты нет → `(None,"ok")` → `hold_last` (не «всё время с загрузки»).
- `intero_disk_space` — `psutil.disk_usage("/")`.
- `intero_net_latency` — HTTP-probe до health-эндпоинта LLM; `endpoint: null` пока LLM нет.
- `intero_storage_risk` — на 0.6a ЗАГЛУШКА (см. §5.5).
- `intero_restart_pressure` — `uptime / restart_interval_s` из `/proc/uptime` (счётчик).

### §5.5. Ключевые решения по источникам

**`intero_power_draw` = ТОЛЬКО GPU.** Берём `nvidia-smi power.draw / power.limit`
(мгновенная мощность, ватт/ватт). Один сенсор — одна физическая величина.

**`intel-rapl` — ДРУГАЯ физика, в `power_draw` не входит.** `intel-rapl` отдаёт
`energy_uj` (накопленная энергия, мкДж) и `constraint_0_power_limit_uw` (лимит,
мкВт). Это не мгновенная мощность. На 0.6a `intel-rapl` доступен, но **не
используется в `power_draw`**. CPU-power — отдельный сенсор
`intero_cpu_power_draw` в 0.7+, если понадобится.

**`intel-rapl energy_uj` — счётчик с переполнением.** `energy_uj` — монотонный
счётчик с wrap-around (~60 c, uint32): для «накопленной энергии» надо
**интегрировать дельты** с обработкой переполнения, а не читать абсолют. На
0.6a не используется (спасает от наивной реализации «прочитать и нормализовать»
в 0.7+).

**`type_pattern` — регулярное выражение через `re.fullmatch`.** Применяется к
содержимому `thermal_zoneN/type` на ПОЛНОЕ совпадение (не «содержит», не
«начинается с»). На эталонной машине `zone2 = x86_pkg_temp` матчится, а
`zone0 = acpitz` и `zone1 = iwlwifi_1` — нет. Шаблон:
`"x86_pkg_temp|k10temp"` (Intel / AMD).

**`intero_storage_risk` на 0.6a = 0.0 (заглушки).** Чек честно проверяет
`wal_lag`/`checksum_sample`/`write_probe`, но они возвращают 0.0 («здорово»).
Реальные проверки — этап 0.10b (требуют БД). Важно: сенсор **не должен** тянуть
PostgreSQL в тесты 0.6b (`test_interoception.py` идёт без БД).

**`intero_gpu_temp` не жёстко `nvidia_smi`.** На 0.6a используем `nvidia_smi`,
но в документации фиксируем: для AMD GPU заменить на `hwmon`/`rocm-smi`
(0.7+). Драйвер не должен быть захардкожен под NVIDIA.

**`intero_model_latency` живёт там, где LLM.** Сконфигурирован на `gpu-srv`
(роль `gpu`). Пока `gpu-srv.enabled: false`, сенсор `skipped` → `hold_last 0.0`;
при развёртывании LLM на `gpu-srv` → `enabled: true` и сенсор начнёт отдавать
реальные значения.

**Иерархия критичности** (`criticality` в конфиге, документальная метка):

| criticality | Сенсоры |
|---|---|
| `critical` | `cpu_temp`, `gpu_temp`, `gpu_mem`, `ram_pressure`, `disk_space`, `model_latency`, `storage_risk` |
| `important` | `cpu_load`, `gpu_load`, `disk_io` |
| `diagnostic` | `power_draw`, `net_latency`, `restart_pressure` (счётчик, не датчик) |

### §5.6. Семантика fallback: missing ≠ stale ≠ error ≠ skipped

Принципиально различать «нет данных» и «датчик отказал во время работы»:

| Состояние | Что значит | Поведение | PROTECTION? |
|---|---|---|---|
| `missing` | датчик физически отсутствует | `hold_last` (старт 0.0) + подсказка | **нет** |
| `error` | драйвер бросил исключение | `hold_last` + WARNING | **нет** |
| `skipped` | сенсор не сконфигурирован ни на одном enabled-сервере | `hold_last` (0.0) | **нет** |
| `stale` | датчик был, но молчит дольше `stale_after_ms` (30 c) | `assume_danger` | **да** |

Плюс: если несомый критический сенсор **читает** значение `norm ≥ 1.0` (status
`ok`, но реальная опасность) — это настоящий PROTECTION по существу.

**Правило критичности «есть ли носитель».** Эффективная критичность сенсора
зависит от того, есть ли хоть один enabled-сервер, который его несёт:

- нет enabled-сервера с этим сенсором → `skipped` → `hold_last 0.0` (не
  PROTECTION). Например, `gpu_*` без GPU-сервера, `model_latency` без LLM;
- есть → по статусу пробы (см. таблицу выше).

Это закрывает дыру «gpu-srv не развёрнут → PROTECTION навсегда».

**Две колонки отчёта.** Чек-скрипт печатает:

- `CRITICALITY` — статическая метка из YAML (`critical|important|diagnostic`);
- `EFFECTIVE` — динамический итог (`satisfied | hold_last | assume_danger | skipped`).

Вердикт скрипта: **PROTECTION**, если (любой critical-сенсор `assume_danger`)
или (любой critical-сенсор `satisfied` при `norm ≥ 1.0`). Иначе «Ready».

### §5.7. Топологии кластера

- **T1 (цель Фазы 0):** `main-srv` = brain + GPU + LLM + БД на одной машине.
  Все сенсоры локальны, `servers:` — один элемент.
- **T2 (пример):** `main-srv` (brain) + `gpu-srv` (GPU + LLM). `intero_gpu_*`
  только на `gpu-srv`; `ram_pressure` — на обоих (max); `model_latency` — там,
  где LLM (`gpu-srv`). Агрегация — по активному подмножеству `(server, sensor)`.
- **T3 (Фаза 4):** динамическое добавление узлов и весов. **Формула не меняется**,
  меняется только список `servers:`.

Добавление `vector-srv`, `voice-srv` и т.д. — **та же схема**: отдельный элемент
`servers:` с `host`, `enabled`, `role`, `sensors`. Транспорт до удалённых узлов
на 0.6a не реализован: чек-скрипт для них печатает `skipped (remote …)` и
команды для ручной проверки.

---

## §6. Агентность ограничена субстратом (честно)

Агентность ограничена доступностью субстрата. Если critical-сенсоры `missing`
(VM, контейнер без `--gpus`, старое железо без lm-sensors), система запустится
в PROTECTION с первого тика — **только если** трактовать `missing` как угрозу.
Мы этого НЕ делаем: `missing`/`skipped`/`error` → `hold_last 0.0` (не
PROTECTION), а `stale` → `assume_danger` (PROTECTION). Это не «ослабление
критичности», а честный учёт того, что на Фазе 0 LLM/GPU — опциональные
компоненты.

Мы не «доказываем Я», мы «закрываем функциональные зазоры на доступном
субстрате». Если субстрат не даёт данных — зазоры не закрываются, и это надо
признавать открыто. Перед запуском на новой машине:

```bash
.venv/bin/python scripts/check_substrate_availability.py
```

Скрипт **не** часть pytest — это ручной предполётный чек (exit code 0 = ready,
1 = стартует в PROTECTION). Результат вставляется в таблицу профилей §4.

---

## §7. Что установить

### pip-зависимости

Для 0.6a **новых pip-пакетов не требуется**. Уже объявлены и установлены:
`pyyaml` (парсинг конфигов) и `psutil` (базовые датчики). Чек-скрипт использует
только stdlib + `psutil` + `pyyaml`.

### системные пакеты (apt)

| Пакет | Нужен | Зачем |
|---|---|---|
| `lm-sensors` | рекомендуется | диагностика чипсета/вентиляторов (`sensors`) |
| `nvidia-driver` | если NVIDIA | `nvidia-smi` для `gpu_*`/`power_draw` (не `nouveau`) |
| `nvme-cli` | опционально | диагностика NVMe |
| `ipmitool` | только серверы | датчики SuperMicro/Dell через IPMI |

После установки: `sudo sensors-detect --auto && sudo systemctl restart kmod`,
проверить `sensors`, затем прогнать `check_substrate_availability.py`.



