# Архитектура homeostatic-core

Текущее состояние: Фаза 0, этап 0.10c завершён — фасад, демон, демо, ArtifactStore. `HomeostaticCore` в `__init__.py` собирает все компоненты (геном→хранилища→общий HeuristicTransition→gains/modes/trust/coreg/valence→интероцепция→щит→контроллер→эндогенная активность→FastLayer/MediumLayer/SlowLayer→LayerCoordinator→Daemon) и даёт публичный API: `observe/tick/fast_tick/sleep_cycle`, `get_state/gains/valence/mode/prediction_errors`, `register_caregiver/notify_contact/notify_separation`, `start/stop`, `export_genome`. `tick(now_ts=None)` = coreg.update→fast.tick→medium.tick (medium сам зовёт controller.tick — без двойного шага gains; medium получает свежий h2 от fast, а не старое h из store). Ленивые импорты внутри `__init__` держат `import homeostatic_core` лёгким; `db_config=None` → лёгкий `_InMemoryStateStore` (без БД). `ArtifactStore` (V011) версионирует производные артефакты; rollback = НОВАЯ версия (max+1) с данными цели, старые строки не удаляются (is_active=FALSE). `Daemon` — обёртка над LayerCoordinator (своих потоков нет). `scripts/run_phase0_demo.py` работает только через фасад. 12 новых тестов (5 фасадных + 7 ArtifactStore), всего 239. Пакет 0.1.0. Этап 0.10d (интеграционные тесты) и 0.10e (7 абляций Фазы 0: A1/A4/A5/A6/A7/A9/A10, §15.1a/§15.4) завершены. P0-фикс «рестарт продолжает контур» (§0.5): при наличии записи `HomeostaticCore.__init__` восстанавливает ВСЁ крайнее состояние — `_tick_counter` и отдельный счётчик координатора (`LayerCoordinator.restore_tick`, daemon-путь start/stop), `g_t` (`GainSystem(initial_gains=record.g)`), режим/гистерезис (`ModeSystem.restore`), `_last_F` (`RuleController.restore`), раздельные PE-каналы (`pe_user`/`pe_world` → фасад/контроллер/`MediumLayer.restore_pe`), sleep-счётчики medium из `metadata.slept=True` (`MediumLayer.restore_sleep_counters`), каналы ко-регуляции из V007 (`CoregulationManager.restore_from_log`) и `_I` из `metadata.internalization_detail`; в историю при restore ничего не пишется. Скрипт `scripts/check_restart.py` печатает PASS/FAIL по каждому элементу (ручной и daemon-путь). Всего 377 passed + 5 xfailed.

homeostatic-core/
├── pyproject.toml                 # Метаданные пакета, setuptools src-layout, pytest
├── requirements.txt               # Пинованные зависимости рантайма (из .venv)
├── requirements-dev.txt           # Dev/test пины (pytest, pytest-cov)
├── .env.example                   # Шаблон AGENT_DB_PASSWORD (.env в .gitignore)
├── .gitignore                     # Игнор сборки/тестов; /drivers/ = корневой jar-каталог
├── README.md / README_ru.md       # README (EN / RU)
├── LICENSE                        # PolyForm Noncommercial 1.0.0
├── configs/                       # Инфраструктурные конфиги (DB/docker)
│   ├── postgres_config.yaml       # database + password_env
│   └── docker-compose.yaml        # Локальный контейнер pgvector/pgvector
├── docs/
│   ├── architect.md               # Архитектурное дерево (EN)
│   ├── architect_ru.md            # Архитектурное дерево (RU)
│   ├── hardware_requirements.md   # Требования к субстрату: датчики, modprobe, профили, fallback
│   ├── CHANGELOG.md               # История изменений
│   ├── DEVLOG.md / DEVLOG_ru.md   # Краткий журнал разработки (EN / RU)
│   └── RELEASES.md                # Релизы
├── src/
│   ├── db_manager/                # Общий слой PostgreSQL (переиспользуется main-srv)
│   │   ├── __init__.py
│   │   ├── db_manager.py          # load_db_config, CoreDBManager, ensure_postgres_schema_ready
│   │   └── migrations/
│   │       ├── __init__.py
│   │       ├── pg_migration_manager.py  # Журнал HC_V... и применение миграций
│   │       └── V001..V011.sql           # Схема, комментарии, триггер, pgvector V009
│   └── homeostatic_core/
│       ├── __init__.py            # Пакет+фасад (0.10c): HomeostaticCore (сборка компонентов, публичный API), _InMemoryStateStore, типы; ленивые импорты; рестарт: restore из журнала (§0.5)
│       ├── version.py             # Версия ядра 0.1.0 (синхронизирована с pyproject.toml)
│       ├── types.py               # Типы: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│       │                          #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│       ├── errors.py              # Иерархия исключений: CoreError и наследники
│       ├── state_store.py         # Append-only история версий h_t/g_t (0.4)
│       ├── genome_registry.py     # Read-only реестр генома (0.5–0.10c): три Tier, геттеры, get_setpoints(), validate(), export()
│       ├── invariants.py          # Проверки без eval (0.5/0.7): _OPS, check_all, is_viable, band_errors
│       ├── gains.py               # Система усилений (0.7): 7 целей/шаг (§4.2), применение (§4.3), GainStats
│       ├── valence.py             # Валентность (0.7): compute() + replay_priority() (§5)
│       ├── modes.py               # Гейт режимов (0.7): гистерезис, немедленный PROTECTION при нарушении (§6), restore(mode, ticks)
│       ├── coregulation.py        # Ко-регуляция (0.8): каналы, separation/trust, repair, интернализация; restore_from_log/restore_internalization/internalization_detail (рестарт)
│       ├── predictor.py           # Эвристика переходов (0.9a): HeuristicTransition, predict(h,a,genome,F=0)
│       ├── viability_shield.py    # Жёсткий гейт (0.9a): check(h,a,gains,phase) → ShieldResult
│       ├── fallback_policy.py     # Безопасный fallback (0.9a): choose(h) → Action, без predictor/self_model
│       ├── trust_scorer.py        # Доверие (0.9a): веса по {user,internet,model,self_probe}, pe_epsilon
│       ├── controller.py          # Контроллер (0.9b/1.6.0): compute_F (§8.1), argmin G(a) с PE_world-бонусом (§8.2), раздельные PE (PE_world по фактическому source internet/model), ε-greedy, tick(), положительное подкрепление (avg_delta_plus из δ⁺), restore(last_F), свойство coreg
│       ├── calibration.py         # Калибровка (0.9b): два независимых EMA-канала PE_user/PE_world против внешнего референта
│       ├── endogenous.py          # Эндогенная активность (0.10a/0.10d): триггеры сна (full_sleep_due/micro_sleep_due §8.8), циклы сна, update_sleep_pressure, replay по приоритету (§5), twitches (§4.3), заглушки prune/consolidate/recalibrate
│       ├── artifact_store.py      # Версии производных артефактов (0.10c, V011): save_version/load_latest/load_at_version/rollback(новая версия, не DELETE)/list_versions
│       ├── daemon.py              # Daemon (0.10c): тонкая обёртка LayerCoordinator, start()/stop() делегируют, своих потоков нет
│       ├── layers/                # Слои тика (0.10b): разделение §0.6
│       │   ├── __init__.py        # API слоёв: FastLayer, MediumLayer, SlowLayer, LayerCoordinator
│       │   ├── fast_layer.py      # FastLayer (0.10b): intero_* + margin + щит, БЕЗ записи в store
│       │   ├── medium_layer.py    # MediumLayer (0.10b/0.10d): F/gains/valence/mode/sp(накопл.)+gating сна/разгрузка, read+write store; restore_sleep_counters, internalization_detail в metadata
│       │   ├── slow_layer.py      # SlowLayer (0.10b/0.10d): зарезервирован под медленные задачи (сон перенесён в medium)
│       │   └── coordinator.py     # LayerCoordinator (0.10b): 3 daemon-потока, fast_interval_ms(mode), restore_tick (рестарт)
│       ├── configs/
│       │   ├── genome.yaml        # Геном ядра: Tier 0/1/2 + ontogeny (дословно §10.2)
│       │   ├── interoception_config.yaml  # Датчики (0.6): servers, criticality, type_pattern, fallback
│       │   └── coregulation_config.yaml   # Ко-регуляция (0.8): caregivers, separation, proximity, trust, breach, repair
│       ├── interoception/         # Реальные датчики субстрата (0.6)
│       │   ├── __init__.py        # Публичный API: normalize, InteroceptionManager, драйверы
│       │   ├── manager.py         # InteroceptionManager: poll→normalize→aggregate→h_t, margin, time_fn
│       │   ├── normalizer.py      # normalize() по §9.2
│       │   └── drivers/
│       │       ├── __init__.py    # build_default_drivers(), DRIVER_NAMES, DRIVERS
│       │       ├── base.py        # SensorReading, BaseDriver
│       │       ├── thermal_zone.py     # CPU temp по type_pattern (re.fullmatch)
│       │       ├── nvidia_smi.py       # GPU: query/denominator_query (which/run инъектируются)
│       │       ├── psutil_driver.py    # cpu_percent / virtual_memory / disk_usage
│       │       ├── disk_await.py       # await по ДЕЛЬТЕ /sys/block/<dev>/stat
│       │       ├── http_probe.py       # latency до health (endpoint null → missing)
│       │       ├── storage_health.py   # storage_risk (заглушка 0.0 до 0.10b)
│       │       ├── process_uptime.py   # restart_pressure = uptime / interval
│       │       └── instrumented.py     # model_latency (llm_bridge, missing на 0.6b)
│       └── debug/                 # Отладочные помощники (не в prod)
│           ├── __init__.py
│           ├── substrate_simulator.py  # SubstrateSimulator: 7 сценариев + фейковые драйверы
│           └── caregiver_simulator.py  # CaregiverSimulator (0.8): contact/separation/breach
├── tests/
│   ├── __init__.py
│   ├── known_inert.py                  # реестр инертных к Фазе 0 параметров (класс A/B) + xfail(strict) (P1)
│   ├── unit/
│   │   ├── __init__.py
│   │   ├── test_smoke.py               # Smoke: установка и импорт
│   │   ├── test_types.py               # 21 тест типов: дефолты, сериализация, clamp, группы
│   │   ├── test_db_manager.py          # 4 живых теста PostgreSQL + 3 теста парсера .env
│   │   ├── test_state_store.py         # 14 живых тестов PostgreSQL: запись/чтение, rollback
│   │   ├── test_genome_registry.py     # 30 тестов генома: YAML, Tier 0/2, validate, roundtrip
│   │   ├── test_no_bio_names.py        # AST-проверка правила имён (§0.4)
│   │   ├── test_interoception.py       # 24 item (17 функций + 7 сценариев), без БД
│   │   ├── test_gains.py               # 23 теста: цели, шаг, точки применения, клип, положительное подкрепление
│   │   ├── test_valence.py             # 8 тестов: compute + replay priority
│   │   ├── test_modes.py               # 11 тестов: гистерезис, allowed_actions, schedule
│   │   ├── test_coregulation.py        # 11 тестов: каналы, separation/trust, интернализация
│   │   ├── test_heuristic_transition.py # 11 item: 6 действий, F-масштаб, REFUSE, неизменяемость
│   │   ├── test_viability_shield.py     # 9 тестов: порядок гейта, бюджет, threat, REFUSE/phase
│   │   ├── test_fallback.py             # 5 тестов: wait/query_user, пороги из генома
│   │   ├── test_trust_scorer.py         # 6 тестов: per-query-type, дискрет/непрерыв, клип
│   │   ├── test_controller.py           # 17 тестов: F, argmin G(a), ε-greedy, раздельные PE, PE_world-бонус, порядок C(a), tick, положительное подкрепление
│   │   ├── test_calibration.py          # 9 тестов: два канала, сходимость, предсказательные цели, reset, внешний референт
│   │   ├── test_endogenous.py           # 14 тестов: sleep_pressure §8.8, триггеры сна, micro/full, replay-порядок, twitches, SleepReport
│   │   ├── test_layers.py               # 12 тестов (0.10b/0.10d): split, store, AST-импорты, coordinator start/stop, coreg в medium-цикле, внешние PE
│   │   ├── test_artifact_store.py       # 7 тестов (0.10c): save/load/latest/at_version, rollback=новая версия, list, монотонность (live PG)
│   │   ├── test_daemon.py               # 3 теста (0.10d): Daemon start/stop/is_running guard (без БД, без потоков)
│   │   ├── test_in_memory_store.py      # 9 тестов (0.10d): in-memory store read_at/history/count/pe=None/debug-rollback
│   │   └── test_genome_params_effective.py # страж действенности (P1): мутационный ±20% тест листьев генома, реестр known_inert (без БД)
│   ├── integration/
│   │   ├── __init__.py
│   │   ├── test_chi_proxy_removal.py    # 3 теста (P1): chi — не прокси Tier 0 — chi=0 до Фазы 3, PE-рассинхрон в metadata, асимметрия каналов без PROTECTION (без БД)
│   │   ├── test_facade.py               # 6 тестов (0.10c/0.10d): tick/fast_tick/observe фасада, medium-only, h2 от fast, PE без протечек (без БД, моки)
│   │   ├── test_phase0_diad.py          # 12 тестов (0.10d): полный pipeline, separation/repair, gating, PE в БД (1 live PG), предсказательные цели
│   │   └── test_restart.py              # 7 тестов (0.5/P0, live PG): рестарт продолжает tick/g/режим/sleep/ко-регуляцию, без записи в историю
│   └── ablations/
│       ├── __init__.py
│       ├── harness.py                   # 7 абляций Фазы 0 (baseline vs disabled): A1/A4/A5/A6/A7/A9/A10 + run_all()
│       └── test_ablations.py            # 7 pytest-кейсов: каждая абляция даёт ожидаемый эффект (§15.1a)
└── scripts/
    ├── check_substrate_availability.py  # Предполётный чек субстрата (0.6a; ручной, не pytest)
    ├── monitor_interoception.py         # Живой монитор интероцепции (0.6b, реальное железо)
    ├── run_phase0_demo.py               # Демо Фазы 0 (0.10c): только через HomeostaticCore (in-memory)
    ├── check_restart.py                 # Проверка непрерывности рестарта (§0.5): ручной + daemon-путь, PASS/FAIL
    └── run_ablations.py                 # CLI абляций Фазы 0 (0.10e, §15.4): таблица PASS/FAIL, exit 0/1

Личные каталоги (`docs/workbook/`, `ideas/`, `tasks/`, `interesting/`) и `.clinerules` — в `.gitignore`; в дерево и в пакет не входят. Спецификация `docs/workbook/speka.md` — локальная (личный workbook), не коммитится.
