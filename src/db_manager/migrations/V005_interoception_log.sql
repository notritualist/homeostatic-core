-- =============================================
-- Migration: V005_interoception_log.sql
-- Version: HC_V005
-- Description: Create the hc_interoception_log table for substrate sensor readings.
-- Source: docs/workbook/speka.md, Part VI (schema V005)
-- =============================================

-- Блок 1: Таблица журнала интероцепции.
-- Каждая строка — одно показание датчика реального субстрата.
CREATE TABLE homeostatic_core.hc_interoception_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tick BIGINT NOT NULL,
    server TEXT NOT NULL,
    sensor TEXT NOT NULL,
    raw REAL,
    norm REAL,
    status TEXT NOT NULL
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_interoception_log IS 'Журнал показаний датчиков субстрата: температура, нагрузка, память, диск и другие метрики.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.id IS 'Уникальный идентификатор записи датчика.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.ts IS 'Момент измерения в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.tick IS 'Номер тика, к которому относится измерение.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.server IS 'Имя сервера или узла, с которого снято показание.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.sensor IS 'Имя датчика или метрики (например, intero_cpu_load).';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.raw IS 'Сырое значение датчика в его собственных единицах.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.norm IS 'Нормализованное значение от 0 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_interoception_log.status IS 'Статус показания: ok, warning, danger или stale.';

-- Блок 2: Индексы.
-- Индекс по тику ускоряет сборку снимка состояния на тике.
CREATE INDEX ON homeostatic_core.hc_interoception_log(tick);
