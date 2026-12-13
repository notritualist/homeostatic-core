# Журнал разработки (кратко)

## 2026-12-13 — Фикс: рестарт восстанавливает ВСЁ крайнее состояние (координатор + PE)

- **проблема:** P0-фикс «рестарт продолжает контур» восстанавливал только фасадный `_tick_counter`, но НЕ счётчик `LayerCoordinator._tick` (daemon-путь `start()/stop()`), поэтому в фоне после рестарта medium-слой писал `tick=1,…` вместо `record.tick+1`. Плюс раздельные PE-каналы `pe_user`/`pe_world` (персистентны в V001) сбрасывались в `(0,0)` — фасад, контроллер (PE-бонус G(a)) и medium-слой.
- **`coordinator.py` (1.1.0):** `restore_tick(tick)` — потокобезопасно ставит `_tick` к номеру последней записи.
- **`medium_layer.py` (1.9.0):** `restore_pe(pe)` — следующая medium-запись несёт восстановленный PE, а не 0.
- **`__init__.py` `_restore_from_record`:** вызывает `self._coordinator.restore_tick(record.tick)` и восстанавливает PE (`self._pe = record.pe`, `controller.record_prediction_error`, `medium.restore_pe`).
- **`scripts/check_restart.py`:** консольный чек (§0.5) — ручной путь (10 тиков → рестарт → `tick=11`, g/mode/F/PE совпали) и daemon-путь (счётчик координатора + продолжение), PASS/FAIL по каждому элементу.
- **тесты:** `test_layers::test_coordinator_restore_tick`, `test_layers::test_medium_restore_pe`, `test_restart::test_restart_restores_coordinator_tick`, `test_restart::test_restart_restores_pe_channels`. Проверки: `pytest tests/` → **377 passed, 5 xfailed**; `python scripts/check_restart.py` → RESULT: PASS.
- **осознанно НЕ восстанавливаем (§0.5):** trust/calibration/predictor — производные артефакты (artifact_store, Часть 2b); `_delta_plus_window`, `_prev_sigma_mean`, `_last_prediction`, `_last_h`, `ticks_in_current` — транзиентные счётчики/предикторы.



## 2026-12-13 — Фикс: калибровка замкнута по обоим каналам + вес мира по фактическому source

- **проблема (наблюдательная дуга §8.3):** раздельная калибровка была разделена на записи, но в контур замкнута только по миру: `kappa_calibration = get_calibration_error_world()`. Пользовательский EMA (`get_calibration_error_user`) читался лишь в `get_calibration_errors()` → `pe_user_smoothing` инертен. Плюс `observe(source="internet")` обновлял `trust["internet"]`, а PE_world и `compute_F` брали хардкод `trust.get("model")` → канал `internet` write-only (`initial_internet` мёртв).
- **`__init__.py` (фасад):** `target_kappa = max(err_user, err_world)` — худший канал определяет позыв к проверке (§15.2: обе метрики калибровки с порогом < 0.10). Пользовательский EMA теперь замкнут в контур.
- **`controller.py` (1.6.0):** `compute_prediction_errors(..., world_source="model")` — PE_world взвешивается `trust[world_source]` (internet/model), а не хардкодом "model". **`medium_layer.py` (1.8.0):** `record_prediction_errors(..., world_source="model")` пробрасывает источник. **`observe()`:** `world_source = "model" if source == "user" else source`.
- **`tests/known_inert.py`:** сняты `pe_user_smoothing` и `initial_internet` (класс A закрыт). **`test_genome_params_effective.py`:** новый сценарий `trust_internet` (одно интернет-наблюдение при пустом предсказании → trust = initial → масштабирует PE_world). **`harness.py` (A10):** `collapsed(...)` принимает `world_source`.
- **тесты:** `test_facade::test_kappa_reflects_worst_calibration_channel`, `test_controller::test_pe_world_uses_actual_world_source`. Проверки: `pytest tests/` → **373 passed, 5 xfailed**.
- **осознанно НЕ трогаем:** `sigma_world → "model"` в F (`_EPISTEMIC_SOURCE_CHANNEL`): `sigma_world` — единое поле, снижаемое и CALL_MODEL, и CALL_INTERNET; per-source трекинг для него не нужен (спека трактует «мир» как один канал, §8.1 q(i)=world).


## 2026-12-13 — Онтогенез: пер-переменный support в зондах (треть автономии)

- **проблема:** `sigma_self/world.{initial,target}_support` были инертны: support масштабировал только QUERY_USER, а SELF_PROBE/SAFE_PROBE/CALL_MODEL/CALL_INTERNET снижали `sigma_*` на фиксированные величины без множителя support. При этом `_I` рос для всех трёх — автономия нарастала только в «спрашивать пользователя».
- **`predictor.py` (1.1.0):** `predict(..., support: Callable[[str], float] | None)`. SELF_PROBE/SAFE_PROBE масштабируют sigma_self на `support("sigma_self")`, CALL_MODEL/CALL_INTERNET — sigma_world на `support("sigma_world")`, симметрично QUERY_USER. Fallback (`support=None`) — инлайн по агрегату `h.coreg_internalization` (модульный `_inline_support`).
- **`controller.py` (1.5.0):** `expected_free_energy` передаёт `support=self._coreg.regulatory_support` (пер-переменный `_I[variable]`, §8.6). **`medium_layer.py` (1.7.0):** то же для `predicted_next`/эфферентного замыкания.
- **`harness.py`:** `_NullCoreg.regulatory_support → 1.0` (A6 не обнуляет эффекты действий). **`known_inert.py`:** удалены 4 записи `sigma_self/world.{initial,target}_support`.
- **проверка:** `pytest tests/` → **369 passed, 7 xfailed**; `-k support` → 6 passed; ablations → 7 passed. Живой замер: I=0 → эффекты 0.040/0.085, I=1 → 0.015/0.025 (эффект зонда падает с ростом интернализации).


## 2026-12-13 — P1: страж действенности параметров генома

- **проблема:** `test_genome_params_consumed` проверяет лишь присутствие строкового литерала; `b2` читается, но умножается на `r_policy=0.0` → эффекта нет, тест зелёный (ложное «потребление»).
- **`tests/unit/test_genome_params_effective.py` (новый):** мутационный страж — для каждого Phase-0 **числового** листа ±20% (связанные листья — вместе), фиксированные сценарии (healthy+наблюдения, мягкий PROTECTION по threat, реальный `InteroceptionManager`+`SubstrateSimulator`, бюджет/предсон/сепарация/колеблющийся субстрат), расширенный вектор метрик (TV действий/режимов/валентности; F/sp/threat/сны/confidence; PE-каналы, калибровка, интернализация). `layers.*` — отдельный прямой тест `fast_interval_ms`. Бюджет ≤10с (кэш YAML через `CSafeLoader`, раннее завершение при первом эффекте).
- **`tests/known_inert.py` (новый):** реестр инертных параметров с классом (A — дефект проводки; B — пробел сценария). Тест xfail(strict=True): починят проводку — XPASS→FAIL (долг-страж).
- **ложный аттрактор STABILITY (Эшби) — исправлен (d):** агрегат E_band<0.15 при ОДНОЙ essential variable вне полосы (`sigma_user=0.9`, ρ=0.09) держал STABILITY, где `query_user` недоступен → переменная застревала (замер: σ=0.90, F=0.099). Новый `tier_1.modes.exploration_unresolved_ticks: 50` + счётчик в `ModeSystem` (`any(ρ>0)`) форсируют EXPLORATION; `metadata.unresolved` для аудита.
- **g2 (b1/b2/b3) → класс D** (phase_gate 1; потребители `θ_act`/`η_policy` — Фаза 1/2; b1 `avg_delta_plus` — заготовка Фазы 1).
- **g3 (c1/S_ref) — проводка сделана** (`observe()`: arousal>0.7 → α_obs×2, §4.3). С g4-dwell `c1` ожил (g3→ĝ⁴→dwell); `S_ref` — класс B.
- **g4 (d1/d2) — FIXED вариантом A:** `dwell = max(min_dwell_ticks, 1+⌊10·g4⌋)`, включён ПОСЛЕ (d).
- **прочий класс A:** `pe_calibration_window`, `initial_internet`, `separation_repair_threshold`, `pe_user_smoothing`, `sigma_self/world.{initial,target}_support` (`regulatory_support` не зовётся).
- **класс B:** `S_ref`, `lambda_affiliation`, `micro_sleep_force_delta` — нужен отдельный детерминированный сценарий.
- **критерий #24 ужесточён:** `final_F<0.01` И ни один сетпоинт не вне полосы в конце (здоровая диада: F=0.0, out={}).
- **`genome.yaml`:** `phase_gate` b1/b2/b3→1, `max_candidates→2`; `modes.exploration_unresolved_ticks: 50`.
- **тесты:** `pytest tests/` → **363 passed, 11 xfailed**; новый файл — **53 passed, 11 xfailed** за ~9.4с.
- **A4-оговорка:** абляция «заморозка всех gains» PASS засчитан за счёт g1/g5/g6/g7 и не проверяет причинность отдельных осей.
- **не делалось:** `S_ref`/`lambda_affiliation`/`micro_sleep_force_delta` — класс B (нужен сценарий); расщепление A4 — отдельный этап.

## 2026-12-13 — P1: chi_contradictions убран из Tier 0 (Фаза 3)

- **проблема:** `chi = |PE_world − PE_user|` писался наблюдательной дугой и при законной асимметрии (user≈0.05, world≈0.95 → chi≈0.90 > 0.80) ложно валил Tier-0 `coherence_ceiling` → PROTECTION + валентность −1.
- **`__init__.py`:** `observe()` пишет только `kappa_calibration`; удалён `_pending_chi`; `tick()` применяет к `h` только kappa; `chi_contradictions` остаётся 0.0 (в полосе), restore chi убран.
- **`medium_layer.py` (1.6.0):** `metadata.pe_channel_divergence = |PE_world − PE_user|` — производная в лог (не сетпоинт, не Tier 0).
- **`genome.yaml`:** `coherence_ceiling` оставлен, но помечен инертным до Фазы 3 (chi пишет `contradiction_tracker`).
- **спека §3:** «Кто пишет chi_contradictions» (Фаза 3, как `proprio_*` в Фазе 0), `pe_channel_divergence` в группе F, абзац в §0.6.
- **тесты:** `test_state_coverage` — chi в исключения по фазам (25 → 24); новый `test_chi_proxy_removal.py` (3: chi=0, PE-рассинхрон в metadata, асимметрия 0.05/0.95 → 0 PROTECTION). Проверки: `pytest tests/ -q` → **306 passed**.

## 2026-12-13 — P0: рестарт продолжает контур (§0.5)

- **проблема:** при рестарте `h` восстанавливался, а `_tick_counter=0`, `GainSystem` без `initial_gains`, режим STABILITY, sleep-счётчики/`_last_F`/каналы ко-регуляции терялись — контур «начинал заново» (tick с 1, `S_t = полный F`).
- **`__init__.py`:** читает `read_full_latest()` до сборки gains (`initial_gains=record.g`); `_restore_from_record` восстанавливает `_tick_counter`, `ModeSystem.restore`, `RuleController.restore(last_F)`, sleep-счётчики medium (`metadata.slept=True`), каналы ко-регуляции (V007) и `_I` (`metadata.internalization_detail`). В историю при restore ничего не пишется.
- **`modes.py` (1.1.0):** `restore(mode, ticks_in_current=0)` без evaluate. **`coregulation.py` (1.1.0):** `log_event` → пер-канальные значения; `restore_from_log(db)`, `restore_internalization`, `internalization_detail`. **`controller.py` (1.4.0):** `restore(last_F)`, свойство `coreg`. **`medium_layer.py` (1.5.0):** `restore_sleep_counters`, `internalization_detail` в metadata.
- **спека §0.5:** абзац «Рестарт продолжает контур, а не начинает заново».
- **тесты:** `tests/integration/test_restart.py` (7, live PG). Проверки: `pytest tests/ -q` → **303 passed**.
- **отложено:** `trust/calibration/predictor` — Часть 2b (`artifact_store`); `LayerCoordinator._tick` (daemon) и автозапись V007 — follow-up.



## 2026-12-13 — P0: провенанс исхода medium-тика (суррогат эвристики)

- **проблема:** §8.3 `h_next = HeuristicTransition.predict(h,a)` — то же предсказание, что в `G(a)`, значит исход ≡ предсказание: `ownership_error ≡ 0`, yoked-критерий Фазы 1.5 тривиален (доказывает структуру данных, не авторство).
- **`medium_layer.py` (1.4.0):** metadata теперь несёт провенанс исхода — `outcome_source="heuristic_surrogate"`, `efferent_fields` (4 `sigma_*`, константа `_EFFERENT_FIELDS`), `exogenous_fields` (изменённые не-эфферентные поля от датчиков/`coreg`/`observe`, = diff входного `h` и `prev_h`). Эфферентная дуга не менялась.
- **спека:** §8.3 абзац «Ограничение суррогата»; §0.6 — новые ключи metadata; Фаза 1.5 шаг 8 — `val` без `outcome_source="heuristic_surrogate"` (суррогат только в train + отдельный отчёт).
- **тесты:** `test_layers` (+3: `outcome_source`, `efferent_fields`, `exogenous excludes sigma`). Проверки: `pytest tests/ -q` → **296 passed**; live `HomeostaticCore` → exogenous `["intero_cpu_temp","kappa_calibration","chi_contradictions","coreg_internalization"]`.
- **отложено:** реальный исход — Фаза 2 (адаптер/наблюдательная дуга), не трогали.


## 2026-12-13 — Этап 0.10e: абляции Фазы 0 (A1/A4/A5/A6/A7/A9/A10) + инфраструктура

- **зачем:** §15.3 требует «все 11 абляций дают ожидаемый эффект»; до этапа абляций не было. Реализованы 7 из 11, выполнимых без Фазы 1.
- **`tests/ablations/harness.py`:** общий харнесс — `AblationResult`, `ablation_a1..a10()`, `run_all()`; каждая абляция = baseline vs выключенный механизм на одном сценарии (подмены: константный store, заморозка gains, shuffle replay, null-корегуляция, «здоровая» интероцепция, paused micro-sleep, единый PE).
- **`tests/ablations/test_ablations.py`:** 7 pytest-кейсов. **`scripts/run_ablations.py`:** CLI для скептиков, PASS/FAIL + exit 0/1.
- **спека:** §15.1a (матрица 7 абляций), §15.4 (инфраструктура/методология), критерий #25, шаг 0.10e в ЧАСТИ XI; деревья `architect_ru`/`architect` обновлены.
- **отложено:** A2/A3/A3b/A11 (нужны Фаза-1 модели), A8 (длинное накопление sp в STABILITY).
- **проверка «на реальном ядре»:** `_build_core()` собирает настоящий `HomeostaticCore` — все прод-компоненты (`GainSystem`, `ModeSystem`, `TrustScorer`, `CoregulationManager`, `ValenceComputer`, `RuleController`, `ViabilityShield`, `HeuristicTransition`, `EndogenousActivity`, слои, `LayerCoordinator`) `real=True`; baseline = живой механизм, ablation = тот же контур с одним выключенным. A6: реальная coreg → `sep=1.0/repair/PROTECTION`, `_NullCoreg` → `sep=0/repair=False/PROTECTION=False`. Мокается только интероцепция (детерминированный субстрат) и используется in-memory store (без PG); реальные датчики/PG покрыты отдельными тестами.
- Проверки: `pytest tests/ablations/ -q` → **7 passed**; `python scripts/run_ablations.py` → **7/7 PASS**; `pytest tests/ -q` → **293 passed**.

## 2026-12-13 — Фикс: наблюдательная дуга (kappa/chi), интернализация в цикле, phase_gate + два теста покрытия

- **наблюдательная дуга kappa/chi (§8.3):** фасад `__init__.py` выводит `kappa_calibration` (ошибка калибровки мира из `CalibrationTracker`) и `chi_contradictions` (рассинхрон PE user/world) из внешних наблюдений `observe()` (EMA `α = min(1, alpha_observation·g1)`) и применяет их к `h` на ближайшем medium-тике. Оба поля больше не мёртвые; `alpha_observation` теперь потребляется.
- **интернализация в цикле (§8.6):** `tick()` зовёт `coreg.advance_internalization` при снижении средней сигмы (δΣ>0) — `coreg_internalization` реально растёт (раньше застревал в 0: метод не вызывался из цикла).
- **viability потребляется:** `knee`/`danger_norm` из `get_viability_params()` идут в `InteroceptionManager` (§8.7); секция читается runtime, а не только тестами.
- **`tau_confidence`:** controller 1.3.0 масштабирует уверенность `1/(1+τ·G)` (было присвоено в неиспользуемое поле).
- **phase_gate (гибрид):** genome_registry 1.6.0 валидирует и отдаёт `tier_1.phase_gate`; будущие параметры (`yoked.*`, `llm_gate.*`, `lambda_blend_*`/`llm_*`, `twitch_magnitude`, `prune_threshold`, `viability.budget_floor`/`budget_band_min`) остаются в полном геноме (единица наследования), но помечены фазой; параметры Фазы 0 обязаны потребляться.
- **тесты:** `tests/unit/test_genome_params_consumed.py` (AST: каждый лист генома Фазы 0 читается в `src/` вне `genome_registry.py`; ловятся «пути-призраки» в phase_gate) + `tests/integration/test_state_coverage.py` (500 тиков, время-зависимый субстрат + наблюдения; все 25 не-gated полей `h` меняются; поля Фаз 1/2 исключены).
- Проверки: `pytest tests/ -q` → **286 passed**.

## 2026-12-13 — Фикс: закрыты 4 дыры (band_entry, storage_risk, w_source/калибровка, g7 twitches)

- **band_entry:** `medium_layer.py` (1.3.0) считает валентность ПОСЛЕ эфферентного замыкания; `_band_entry_occurred(prev_h, h_next)` → вход переменной в полосу даёт +0.2 (`band_entry_bonus` больше не мёртвый).
- **storage_risk:** `storage_health.py` (2.0.0) — реальный write_probe (read-probe append-only истории `hc_state_versions`) при наличии `db`; без БД → missing → hold_last 0.0; ошибка → error/риск 1.0 (PROTECTION). Tier-0 `storage_integrity` больше не инертен. `wal_lag`/`checksum_sample` — Фаза 1+.
- **w_source + калибровка:** `compute_F(h, gains, trust)` (controller 1.2.0) взвешивает эпистемические поля по каналу-источнику; `CalibrationTracker` подключён к фасаду (кормится из `observe()` только наблюдавшимся каналом); `kappa_calibration` остаётся 0.0 на Фазе 0 (внешний referent — Фаза 1).
- **g7 в twitches:** `endogenous.py` (1.2.0) `_twitches(g7)` берёт живой `exploration_gain`; дубль `GainSystem.get_twitch_count` удалён (gains 1.1.0).
- Спека/журналы: убрано ложное «0.10b», реальные отложения помечены «Фаза 1/1.3».
- Проверки: `pytest tests/ -q` → **283 passed**.

## 2026-12-13 — Фикс: положительное подкрепление (avg_delta_plus из δ⁺)

- **Проблема:** `RuleController.tick` жёстко передавал `avg_delta_plus=0.0, r_policy=0.0`, поэтому `ĝ² = 1 − 0.7·g5`: `action_precision` только падала от угрозы и не росла от успеха; `b1=1.20`, `b2=0.50` не потреблялись.
- `controller.py` (1.1.0): δ⁺ = max(0, F_{t-1} − F_t) считается в `tick` ДО обновления `_last_F`; среднее по окну 30 тиков (`deque`) подаётся в `GainStats.avg_delta_plus`. `r_policy` остаётся заглушкой до Фазы 1.
- `gains.py`: докстринги `avg_delta_plus`/модуля обновлены (не заглушка); `compute_targets` не менялся.
- Тесты: `test_gains` (+`test_action_precision_rises_with_positive_reinforcement`), `test_controller` (+`test_positive_reinforcement_raises_action_precision`). Проверки: `pytest tests -q` → 278 passed.


## 2026-12-13 — Фикс: закрыта эфферентная дуга (группа C больше не заперта в дефолтах)

- **Проблема (рецензия):** группу C (`sigma_self/user/world`, `kappa_calibration`, `sigma_meta`, `chi_contradictions`) и группу E не обновлял никто: fast пишет только `intero_*`/`viability_margin`, `coreg.update` — `coreg_*`, medium — только `sleep_pressure`; эффект действия из `HeuristicTransition.predict` уходил лишь в `metadata.predicted_next`. С дефолтами `sigma`/`kappa` вне полос `E_band≈0.39>0.15` → вечный EXPLORATION, пол F≈1.83, g7≈0.18, ΔF≈0 → NEUTRAL. Действия, выбранные для снижения неопределённости, её не снижали — эфферентная дуга разомкнута («Сизиф»).
- `types.py`: `kappa_calibration` дефолт `0.5` → `0.0` (в полосе; растёт только на реальном `|conf−acc|` снаружи в Фазе 1).
- `medium_layer.py` (1.2.0): эфферентное замыкание (§8.3) на medium-тике — эффект ИСПОЛНЕННОГО (после щита) действия переносится в реальное `h`: только четыре `sigma_*` (не `coreg_separation`/`budget`/`sleep_pressure` — у них свои модули). Нижний пол C/E по полосам (`max(h, band.min)`), верх не клампится (высокая sigma — легитимный приор, снижается действиями).
- Спека §0.6/§3/§8.3/§15 обновлены: две дуги §8.3 (эфферентная с 0.10 + наблюдательная Фаза 1+), инвариант сходимости, критерий 24.
- Тесты: `test_layers` (+2: эфферентный эффект SELF_PROBE; сепарация не обнуляется), `test_controller` (+`test_F_nonzero_on_default_state`), `test_phase0_diad` (+`test_stability_reached_at_rest`: 1000 тиков здоровой диады → boot-F>0, F↓≈0, STABILITY доминирует, 0 PROTECTION). `test_types` дефолт `kappa` → 0.0.
- Проверки: `pytest tests/ -q` → 276 passed. Демо-прогон: boot F 0.23 → final ≈0.001, STABILITY 500/500 в конце.


## 2026-12-13 — Фикс: сон по триггерам sleep_pressure, а не по таймеру slow-слоя

- **Проблема:** четыре триггера §8.8 (`sleep_pressure_trigger`, `micro_sleep_pressure_trigger`, `micro_sleep_interval_ticks`, `micro_sleep_force_delta`) объявлены в геноме, но не читались, а slow-слой безусловно звал `sleep_cycle` каждые 600 с. В STABILITY накопление за 300 medium-тиков ≈ 0.027, full sleep разгружал 0.75 → sp не доходил до 0.55; гомеостат сна был инертен по арифметике.
- `endogenous.py` (1.1.0): читает все четыре триггера; добавлены чистые предикаты `full_sleep_due(sp)` и `micro_sleep_due(sp, ticks_since_last, sp_delta_since_last)`.
- `medium_layer.py` (1.1.0): gating на каждом medium-тике (интервал считается в medium-тиках, а не в wall-clock): full — по `sleep_pressure_trigger`; micro — по `micro_sleep_pressure_trigger` ИЛИ (интервал 500 + накопление ≥ `micro_sleep_force_delta`). При срабатывании — `sleep_cycle` и разгрузка sp той же формулой §8.8; `metadata.slept/sleep_mode/sleep_replayed/sleep_twitches/sleep_pressure_*` делают сон аудируемым.
- `slow_layer.py` (2.0.0): сон не исполняет, возвращает пустой `SleepReport`; зарезервирован под медленные задачи (модели/артефакты Фазы 1+).
- `genome_registry.py` (1.5.0): `_REQUIRED_ENDOGENOUS` включает все читаемые ключи (в т.ч. `sleep_pressure_trigger`); валидация `0 < sleep_pressure_trigger < micro_sleep_pressure_trigger < 1`, `interval > 0`, `force_delta > 0`.
- `__init__.py`: ручной `sleep_cycle()` остаётся принудительным (сон + разгрузка + запись `event_type="sleep"`), демо печатает `sp before/after`.
- Спека §6/§8.8/§15.1/§15.2 и блоки 0.10a/0.10b обновлены; таблица баланса исправлена (STABILITY +0.045/500 → 0.55 за ~6111 тиков; PROTECTION +0.105 − 0.15 = −0.045).
- Тесты: `test_endogenous` (+3 теста предикатов), `test_layers` (medium gating + slow no-op), `test_phase0_diad::test_protection_does_not_starve_memory` переписан на автономный gating. Проверки: `pytest tests/ -q` → 272 passed; `run_phase0_demo.py` → demo complete (`sp 0.0024->0.0000`).

## 2026-12-13 — Фикс: действие medium-тика в журнале версий (metadata V001)

- `CoreAction` получает `was_explore: bool = False` (`to_dict`/`from_dict`); `RuleController.choose` ставит `was_explore=True` в ε-greedy ветке.
- `MediumLayer.tick` пишет в `hc_state_versions.metadata` (V001): `action`, `source`, `shield_blocked`, `was_explore`, `predicted_next`. `predicted_next = controller.heuristic.predict(h, final_action, genome, F=f_t)` — то же значение, что `h_next` в `G(a)`, но для действия ПОСЛЕ щита (принцип #29).
- Триплет (h_t, action, predicted_next, was_explore) восстановим из одной истории версий; `h_next` — из следующей версии. `hc_training_log` (V004) остаётся пустой до Фазы 1 — данные больше не одноразовые.
- Схема/миграции не менялись (использован существующий `metadata JSONB`). Обновлены `speka.md` (§0.6 заметка, §10.3 `CoreAction`), `project.md`.
- Тесты: `test_types` (+1), `test_controller` (+assert `was_explore`), `test_layers` (+2, моки). Проверки: `pytest tests/unit … → 222 passed`, `test_facade → 6 passed`, DB `test_pe_user_pe_world_recorded → 1 passed`.

## 2026-12-13 — Фаза 0, этап 0.10d «Интеграционные тесты Фазы 0 + фиксы 0.10c»

- **Фиксы 0.10c:** (1) `LayerCoordinator._medium_loop` теперь зовёт `coreg.update(h, time.time())` перед `medium.tick` (диада не «заморожена» в daemon-режиме, #17); вынесено в `_medium_tick_once()` для детерминированного теста; координатор принимает `coreg`. (2) `observe()` передаёт `None` для ненаблюдаемого PE-канала, `RuleController.compute_prediction_errors` сохраняет предыдущее `self._pe_user`/`self._pe_world` (не 0) — PE_user/PE_world не протекают (§0.8/§8.9).
- **Фикс 0.10d:** `HomeostaticCore.tick()` использует ОДИН `_next_tick()` для fast и medium.
- **12 интеграционных тестов** `tests/integration/test_phase0_diad.py`: full_pipeline, separation_distress_and_repair (явный `now_ts`), real_stakes_gating (Tier 0 vs budget-panic), gain_modulation_measurable, valence_tags_all_events, sensor_failure_is_threat, protection_does_not_starve_memory (sp из `SleepReport.sleep_pressure_after`), rollback_forbidden_in_prod, refuse_blocked_before_phase_3, protection_not_entered_at_normal_load, pe_user_pe_world_recorded (единственный DB-тест, `StateRecord`), predictive_goals_tracked. 11 на in-memory, 1 на live PG.
- **Покрытие:** `tests/unit/test_daemon.py` (3, без потоков) + `tests/unit/test_in_memory_store.py` (9, read_at/history/count/debug-rollback).
- **`pyproject.toml`:** `addopts = "-p no:xdist"` (последовательно; снимает TRUNCATE-гонки DB-тестов в CI).
- **Отложено в Фазу 1:** запись triplet в `hc_training_log` (`training_log.py`); реальный `g7` в `_twitches(g7)`.
- Проверки: `pytest tests/ -q` → 265 passed; `pytest --cov=homeostatic_core --cov-fail-under=75` → 89%; `run_phase0_demo.py` → demo complete.

## 2026-12-13 — Фаза 0, этап 0.10c «Фасад, демон, демо, ArtifactStore»

- `__init__.py`: фасад `HomeostaticCore(config_dir=None, db_config=None, prod_mode=True)` — собирает все компоненты; публичный API `observe/tick/fast_tick/sleep_cycle`, `get_state/gains/valence/mode/prediction_errors`, `register_caregiver/notify_contact/notify_separation`, `start/stop`, `export_genome`. `tick(now_ts=None)` = coreg.update→fast.tick→medium.tick (medium сам зовёт controller.tick; medium получает свежий h2, не старый h из store). Ленивые импорты; `db_config=None` → `_InMemoryStateStore`. `observe()`: число → trust+PE, строка → только сохранение.
- `artifact_store.py`: `ArtifactStore(db)` — версии производных артефактов (V011); `rollback` = НОВАЯ версия (max+1) с данными цели, старые строки не удаляются (`is_active=FALSE`).
- `daemon.py`: `Daemon(core, coordinator)` — обёртка, `start()/stop()` делегируют в LayerCoordinator, своих потоков нет.
- `genome_registry.py` → 1.4.0: `export() -> dict`.
- `scripts/run_phase0_demo.py` — демо только через фасад (in-memory).
- Тесты: `tests/integration/test_facade.py` (5, моки) + `tests/unit/test_artifact_store.py` (7, live PG).
- Проверки: `pytest tests/unit/test_artifact_store.py tests/integration/test_facade.py -q` → 12 passed; `pytest tests/ -q` → 239 passed; `run_phase0_demo.py` → demo complete.

## 2026-12-13 — Фаза 0, этап 0.10b «Слои и координатор»

- `layers/` (новый пакет; импорт store только под TYPE_CHECKING, без psycopg на импорте):
  - `fast_layer.py`: `FastLayer(interoception, shield, genome, gains)`, `tick(h, tick) -> (StateVector, ShieldResult)`. Только `interoception.apply` + `shield.check(h2, WAIT, g)`; в store НЕ пишет (иначе flood 200 мс и порча окна replay §5).
  - `medium_layer.py`: `MediumLayer(controller, valence, shield, endogenous, state_store, genome)`, `tick(h, tick, phase) -> CoreAction`. Цикл controller.tick → valence §5 → shield → накопление sp §8.8 (n_replayed=0) → `write(F_t/valence/gains/sp/mode/PE)`. PE по умолчанию (0,0), никогда None; внешние — через `record_prediction_errors` (pe_world → trust.get("model")).
  - `slow_layer.py`: `SlowLayer(endogenous, genome, state_store)`, `tick(mode, tick) -> SleepReport`. sleep_cycle + разгрузка `update_sleep_pressure(n_replayed=report.replayed>0)`; заполняет sleep_pressure_before/after.
  - `coordinator.py`: `LayerCoordinator(fast, medium, slow, store, genome, gains, modes)`. `fast_interval_ms(mode)=get_fast_interval(base, multiplier)`; `start()` 3 daemon-потока, `stop()` Event+join(1.0). fast-поток держит свежий h в слоте, medium читает слот, slow читает mode из store.
- Общение слоёв только через state_store; AST-тест `test_no_direct_calls_between_layers` запрещает импорты между слоями.
- Тесты (без БД, мок StateStore): `tests/unit/test_layers.py` — 11 тестов.
- Проверки: `pytest tests/unit/test_layers.py -q` → 11 passed; `pytest tests/ -q` → 227 passed.

## 2026-12-13 — Фаза 0, этап 0.10a «Endogenous»

- `endogenous.py`: `EndogenousActivity(genome, state_store, training_log=None, predictor=None, self_model=None)` — эндогенная активность (§7, §8.8). Единая формула `update_sleep_pressure(sp, F_t, S_t, n_replayed)` = `clip(sp + kappa_accum·(1+min(F,f_saturation)+S) − kappa_relief_per_episode·n, 0, 1)`. `sleep_cycle(mode=STABILITY)`: PROTECTION → `_micro_sleep` (replay+consolidate+prune, без twitches), иначе `_full_sleep` (replay→twitches→consolidate→prune→recalibrate). `_replay(batch)` читает окно `state_store.history(1000)`, сортирует по `|v|·0.5^(age/1000)·(1+0)` (S=0, half_life=1000) и отрезает топ-batch; возвращает список, вызывающие пишут `replayed=len(...)`. `_twitches(g7=0.1) = max(1, floor(twitch_base·g7))`. `_prune`/`_consolidate` → 0, `_recalibrate` → 0.0 — заглушки 0.10a.
- Главный риск — арифметика §8.8: обязательный `min(F, f_saturation)` и `kappa_relief_per_episode=0.0075` (не 0.00075). `test_sleep_pressure_bounded_in_protection` (4×500 тиков + micro-разгрузка) ловит опечатку: при 0.00075 sp растёт к 1.0.
- `training_log.py` не существует (только `state_store`), поэтому `_replay` работает из `history()`; `StateStore.by_priority()` не добавляли. `StateRecord` без `replay_priority`/surprise → приоритет считается на месте, `S=0.0`.
- Тесты (без БД): `tests/unit/test_endogenous.py` — 11 тестов (мок `state_store` с `history(limit)`).
- Проверки: `pytest tests/unit/test_endogenous.py -q` → `11 passed`; `pytest tests/ -q` → `216 passed`.

## 2026-12-13 — Фаза 0, этап 0.9b «RuleController + калибровка»

- `controller.py`: `RuleController(genome, gains, modes, coreg, trust, heuristic)` — `compute_F(h, gains)` (§8.1: 13 интеро-полей односторонней `4·max(0,h−0.5)²` под `tier0_intero` + ошибки полос под весами групп; `coreg_internalization` и производные поля исключены; допущение `w_source=1.0` до 0.10b). `expected_free_energy(h, a, gains)` = §8.2 с `predict(..., F=F_cur)` (WAIT корректно штрафуется при высоком F) и новым `λ_pe·PE_world`-бонусом для `call_model`/`call_internet`. `choose` перебирает `allowed_actions ∩ ACTIVE_ACTIONS` (никогда REFUSE), repair-override по `coreg.needs_repair`, ε-greedy `ε=g7`, иначе argmin G. `compute_prediction_errors(h, predicted, actual_user, actual_world)` читает только внешние исходы (принцип #22). `tick` → `(CoreAction, GainVector, Mode, F)`, `F_hat≈прошлое F`.
- `calibration.py`: `CalibrationTracker(genome)` — два независимых EMA-канала `record_pe_user`/`record_pe_world` (PE снаружи), `get_calibration_error_*`, `is_calibrated_*`, `get_predictive_goal_errors(h)` (read-out четырёх целевых переменных §8.10), `reset`.
- Геном §8.2/§10.2: `controller.lambda_pe: 0.50`. `genome_registry.py` → 1.3.0: `_validate_controller` (`lambda_pe >= 0`).
- Тесты (без БД): контроллер 15, калибровка 9 = 24 item (всего 205).
- Проверки: `pytest tests/` → `205 passed`.

## 2026-12-13 — Фаза 0, этап 0.9a «Периферия контроллера»

- `predictor.py`: `HeuristicTransition` — stateless `predict(h, action, genome, F=0.0)` на 6 активных действий; REFUSE → `ValueError`; `replace(h)` (вход не мутируется); не клипает h' (выход за полосу штрафуется через `ρ_i` в §8.1). `F` входит только в ветку WAIT (`min(F, f_sat)`).
- `viability_shield.py`: `ViabilityShield(genome, interoception=None, heuristic, phase=0)`; `check(h, action, gains, phase=None)` в фиксированном порядке Tier 0 → бюджет → threat → REFUSE. `heuristic` инжектируется (принцип #29); `phase` — параметр (None → self._phase).
- `fallback_policy.py`: `FallbackPolicy(genome)`; `choose(h)` без predictor/self_model/controller (принцип #11); порог `separation_repair_threshold` и `safe_actions` из `tier_1.fallback`.
- `trust_scorer.py`: `TrustScorer(genome)`; `_weights` по `{user,internet,model,self_probe}`; дискретное согласие `1[ô=o]`, непрерывное `1−min(1,|ô−o|/pe_epsilon)`; клип `[theta_min,1.0]`.
- Геном §10.2: `trust.pe_epsilon: 0.1`, `fallback.separation_repair_threshold: 0.50`. `genome_registry.py` → 1.2.0: `get_fallback_params()`, `_validate_trust`, `_validate_fallback`.
- Тесты (без БД): эвристика 11 item, щит 9, fallback 5, trust 6 = 31 item (всего 181).
- Проверки: `pytest tests/` → `181 passed`.


## 2026-12-13 — Фаза 0, этап 0.8 «Ко-регуляция»

- `coregulation.py`: `TrustedChannel` (data-only, 5 полей) + внутренний `_ChannelState` + `CoregulationManager` (register/on_contact/on_separation/on_breach/reactivate/update/needs_repair/repair_action/regulatory_support/advance_internalization/internalization/channel_snapshot/log_event).
- Динамика по РЕАЛЬНОМУ времени (`now_ts`, секунды): separation линейно вверх, proximity экспоненциально вниз; `update` иммутабелен (возвращает `replace(h, ...)`), агрегаты `sep=min`, `prox=max`, `trust=mean`.
- `breach` живёт в `trust`: `ĝ⁶ = f1·coreg_trust·coreg_proximity` (множитель `(1−breach)` убран в `gains.py`). `breach_count` — float-диагностика, затухает.
- `is_active`/`reactivate`: разрыв не останавливает время; контакт на неактивном канале запрещён. `needs_repair` True только если ВСЕ caregivers далеко.
- `regulatory_support` использует `initial_support`: `support = initial + (target−initial)·I` (§8.6 обновлён). `advance_internalization(..., tick)` — окна пластичности по тикам.
- `configs/coregulation_config.yaml` — новая схема (§10.2b); `debug/caregiver_simulator.py`; `tests/unit/test_coregulation.py` — 11 тестов (без БД).
- Проверки: `pytest tests/unit/test_coregulation.py -q` → `11 passed`; `pytest tests/ -q` → `150 passed`.

## 2026-12-13 — Фаза 0, этап 0.7 «Gains, Valence, Modes»

- `gains.py`: `GainSystem`/`GainStats` — 7 целей по §4.2 (g1/g2 с обязательным +1, g3–g7 без), `step` с клипом по tau, точки применения §4.3 (`apply_to_learning_rate` вместо `apply_to_policy_rate`; порог действия — деление), тонкий `log`. `GainStats.t_stable` хранится уже нормализованным в [0,1] (сырые тики насыщали бы inhibition_gain).
- `valence.py`: `ValenceComputer` — `compute` (§5, override −1 при нарушении, бонус полосы +0.2, метка по deadzone) и `replay_priority` (`half_life` — параметр).
- `modes.py`: `ModeSystem` — гистерезис min_dwell, НЕМЕДЛЕННЫЙ PROTECTION при Tier 0 нарушении, `allowed_actions ⊆ ACTIVE_ACTIONS` (никогда REFUSE), `layer_schedule`, `ticks_in_current`.
- `invariants.py`: `band_errors(h, setpoints)` (ρ_i, сумма) — единая точка правды для band-члена; `genome_registry.py`: `get_setpoints()`; обе версии 1.1.0.
- Тесты: 22 + 8 + 11 = 41 (всего 139 passed), без БД (геном из YAML).
- Проверки: `pytest tests/unit/test_gains.py test_valence.py test_modes.py` → 41 passed; `pytest tests/` → 139 passed.

## 2026-12-13 — Фаза 0, этап 0.6b «Драйверы интероцепции»

- Добавлены драйверы `interoception/drivers/`: base + thermal_zone (type_pattern/fullmatch), nvidia_smi (инъекция which/run), psutil, disk_await (ДЕЛЬТА между poll'ами), http_probe (endpoint null→missing), storage_health (заглушка 0.0), process_uptime, instrumented (missing на 0.6b) + реестр `build_default_drivers()`.
- `interoception/normalizer.py` — `normalize()` по §9.2 (канон).
- `interoception/manager.py` — `InteroceptionManager`: агрегация по активному подмножеству (max/weighted_mean), fallback missing/error/skipped/None→hold_last, stale→assume_danger, `viability_margin` (§8.7), перезапись `h.intero_*`; `time_fn` инжектируется (stale-тесты без sleep).
- `debug/substrate_simulator.py` — `SubstrateSimulator` (7 сценариев) + `drivers()`.
- `scripts/monitor_interoception.py` — живой монитор реального железа.
- `tests/unit/test_interoception.py` — 17 функций → 24 item (симулятор параметризован по 7), без БД. Переименован `test_missing_sensor_hold_last`; добавлен `test_disk_await_first_poll_hold_last`.
- Спека (Этап 0.6) и `hardware_requirements.md` §5.4 обновлены: дельта disk_await, time_fn, параметризация симулятора.
- Проверки: `pytest tests/unit/test_interoception.py` → 24 passed; `pytest tests/` → 98 passed; `monitor_interoception.py --once` → cpu_temp 0.40, disk_io hold_last, margin 1.0.


## 2026-12-13 — Фаза 0, этап 0.6a «Субстрат: документация + предполётный чек»

- 0.6 разбит на 0.6a (документация + конфиг + чек) и 0.6b (драйверы + нормализация + тесты). Доступность датчиков — предусловие агентности, а не удобство.
- Добавлен `docs/hardware_requirements.md`: платформа (Debian x86-64 bare metal), minimum substrate (psutil), Debian recipe + modprobe, профили (вкл. реальный), §5.5 решения, §5.6 `missing≠stale≠skipped`, §5.7 топологии, §6 агентность↔субстрат.
- Добавлен `scripts/check_substrate_availability.py` (ручной чек, НЕ pytest): virt-детект, проба по (server, sensor), колонки STATUS/VALUE/NORM/CRITICALITY/EFFECTIVE, агрегированный вердикт; exit 0=ready / 1=PROTECTION.
- Добавлен `src/homeostatic_core/configs/interoception_config.yaml`: multi-server, `criticality`, `type_pattern` (re.fullmatch), `host`, `enabled`, `endpoint: null`, `model_latency` на gpu-srv, `fallback`.
- Решения: `power_draw` = только GPU (intel-rapl `energy_uj` — другая физика/wrap-around, отдельный сенсор в 0.7+); `storage_risk` = 0.0 заглушка (0.10b); условная критичность (нет enabled-носителя → skipped/hold_last, не PROTECTION).
- Спека: §0.1 платформа, §9.1 T1/T2/T3, §9.2 агрегация по активному подмножеству, §9.4 конфиг+семантика, ЧАСТЬ XI 6a/6b, §10.1 дерево.
- Обновлены `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`.
- Проверки: `check_substrate_availability.py` → `Ready for Phase 0` (bare metal; `cpu_temp` из `thermal_zone2:x86_pkg_temp`; gpu-srv skipped); `pytest tests/ -q` → `74 passed` (код пакета не менялся).


## 2026-12-12 — Фаза 0, этап 0.5 «Genome Registry + инварианты»

- Добавлен `src/homeostatic_core/configs/genome.yaml` — геном ядра дословно по §10.2 (проверено `diff` со спекой). Конфиги ядра перенесены внутрь пакета; корневой `configs/` остаётся для DB/docker.
- `src/homeostatic_core/genome_registry.py`: `InvariantSpec`/`SetpointSpec`/`GainSpec`/`PlasticityWindow`/`PredictiveGoal` и `GenomeRegistry` — one-shot `load_yaml`/`load_from_db`, `save_to_db` (6 строк в V002), `freeze`, `validate() -> list[str]`, типизированные `get_*` с `deepcopy`.
- `src/homeostatic_core/invariants.py`: `_OPS`, `check_all`, `is_viable`; запрещены `eval/exec/compile/__import__` (проверяется AST-тестом).
- Валидация: `threat_knee ∈ (0,1)` и `viability.knee == threat_knee`, 7 gain'ов, `micro_sleep_*`, `f_saturation > 0`, `yoked`, 4 reproduction-слота, 4 predictive goals с референтами, 3 PE-параметра, `close: null → None`, bool `llm_gate`.
- `save_to_db`: `generation` аргумента обязан совпадать с `generation` генома; `load_from_db` проверяет то же после сборки. `tier=0` для `version`/`generation` — техническое заполнение, не Tier 0.
- Тесты: `tests/unit/test_genome_registry.py` — 30 тестов; autouse `TRUNCATE hc_genome_registry`.
- `pyproject.toml`: package-data `"homeostatic_core" = ["configs/*.yaml"]`.
- Обновлены `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`.
- Проверки: `pytest tests/unit/test_genome_registry.py -v` → `30 passed`; `pytest tests/ -q` → `74 passed`.


## 2026-12-12 — Фаза 0, этап 0.4 «State Store»

- Добавлен `src/homeostatic_core/state_store.py`: `StateRecord` и `StateStore` — append-only история `hc_state_versions` (`write`, `read_latest`, `read_full_latest`, `read_at`, `history`, `by_valence`, `count`, `rollback`).
- `write` пишет `tick/h/g/F_t/valence/mode/pe_user/pe_world/event_type/metadata`; в обычном пути `parent_id` строится атомарным подзапросом внутри `INSERT`, для отката есть необязательный явный `parent_id`.
- `rollback`: в prod — `ReadOnlyError("rollback forbidden in production: history is irreversible")`; в debug — append-only откат (новая запись `event_type="rollback"`, `tick=tip.tick+1`, `parent_id=tip.id`, `metadata={"rolled_back_to", "previous_tip"}`), история не удаляется и не изменяется.
- `_row_to_record` собирает `Valence` (scalar+label) и `PredictionError` (pe_user+pe_world) из отдельных колонок; `by_valence` сравнивает по строковому значению метки.
- Тесты: `tests/unit/test_state_store.py` — 14 живых тестов PostgreSQL (фикстуры `store_prod`/`store_debug`, очистка таблицы через `TRUNCATE ... RESTART IDENTITY`).
- Спека §0.5 дополнена механизмом debug-отката; обновлены `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.
- Проверки: `pytest tests/unit/test_state_store.py -v` → `14 passed`; `pytest tests/ -q` → `44 passed`.

## 2026-12-12 — Фаза 0, этап 0.3 «Менеджер БД»

- Общий слой PostgreSQL в `src/db_manager/`: `load_db_config`, `load_postgres_config`, `CoreDBManager`, `_read_dotenv`, `ensure_postgres_schema_ready`, `PGMigrationManager`.
- Миграции `V001..V011`: все объекты через схемы, подробные комментарии таблиц/колонок, триггер `updated_at`, версии журнала `HC_V...`.
- `V009` ставит pgvector в `public` и использует `halfvec(2560)`; пропускается при `pgvector.enabled: false`.
- Добавлены `configs/postgres_config.yaml` с `password_env: AGENT_DB_PASSWORD`, `.env.example` и `configs/docker-compose.yaml`.
- Добавлены `tests/unit/test_db_manager.py`: 4 живых теста PostgreSQL через `CoreDBManager` и 3 offline-теста парсера `.env`; DB-тесты падают при недоступной БД, без skip.
- `pyproject.toml`: `db_manager*` включён в пакет, `*.sql` — package data.
- Проверки: `pytest tests/unit/test_db_manager.py -v` → `7 passed`; `pytest tests/ -q` → `30 passed`.
- Обновлены `docs/architect.md`, `docs/architect_ru.md`, `README.md`, `README_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.

## 2026-12-12 — Замена драйвера PostgreSQL: psycopg2 → psycopg3

`psycopg2 2.9.13` удалён из окружения, установлены `psycopg 3.3.10`, нативное расширение `psycopg-c 3.3.10` (`pip install "psycopg[c]"`) и `psycopg-pool 3.3.4` (ConnectionPool).

- `pyproject.toml`: extra `postgres` теперь `["psycopg[c]>=3.3.10", "psycopg-pool>=3.3.4"]`.
- Python-код не менялся: импортов драйвера в `src/` и `tests/` ещё нет, `db_manager/` остаётся заготовкой до этапа 0.3.
- `ConnectionPool` из `psycopg_pool` доступен сразу: отдельная установка перед этапом 0.3 не нужна.
- Проверки: `pytest tests/` → `23 passed`; `pip check` → `No broken requirements found`.

## 2026-12-12 — Фаза 0, этап 0.2 «Типы»

Добавлен модуль общих типов данных `src/homeostatic_core/types.py` (без логики).

- `Action`/`ACTIVE_ACTIONS`/`RESERVED_ACTIONS` (REFUSE только в зарезервированных), `Mode`, `ValenceLabel` — строковые enum'ы; `GenomeTier` — обычный Enum.
- `StateVector` — 28 полей групп A–E с дефолтами §3, методы сериализации, `__add__`/`__sub__`, `distance_to`, `clamp`, `field_names`, `group_of`, `max_intero`.
- `GainVector` — ровно 7 операционных полей с дефолтами §4, `clamp`, `field_names`.
- `Valence`, `PredictionError` (раздельные `pe_user`/`pe_world`), `CoreAction`, `Triplet` (с `pe_user`/`pe_world`), `ShieldResult`, `SleepReport.empty()`.
- `__init__.py` пакета экспортирует ключевые типы: работает `from homeostatic_core import Action`.
- Тесты: `tests/unit/test_types.py` (21 тест) и AST-тест `tests/unit/test_no_bio_names.py` (правило имён §0.4).
- Обновлены `docs/architect.md`, `docs/architect_ru.md`.
- Проверки: `pytest tests/` → `23 passed`.

## 2026-12-12 — Фаза 0, этап 0.1 «Скелет», версия 0.1.0

Сделан минимальный устанавливаемый каркас пакета homeostatic-core.

- Исходники переведены на src-layout: `src/homeostatic_core/`.
- Созданы `version.py` (0.1.0), `__init__.py` и `errors.py` (6 исключений).
- Заготовки `db_manager/migrations` и `interoception/drivers` перенесены внутрь пакета и оставлены пустыми.
- `pyproject.toml` настроен: setuptools, src-layout, зависимости `pyyaml`/`psutil`, extras `postgres` (сейчас `psycopg[c]`, изначально `psycopg2`) и `dev` (pytest, pytest-cov), `testpaths` для pytest.
- Добавлены smoke-тест (1 тест), `.gitkeep` в `configs/` и `scripts/`, артефакты сборки/тестов в `.gitignore`.
- Созданы `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, `RELEASES.md`.
- Проверки: импорт → `0.1.0`; `pytest` → `1 passed`.
