-- =============================================
-- Migration: V006_gain_log.sql
-- Version: HC_V006
-- Description: Create the hc_gain_log table for gain vector history.
-- Source: docs/workbook/speka.md, Part VI (schema V006)
-- =============================================

-- Блок 1: Таблица журнала усилений.
-- Каждая строка — снимок вектора усилений и целей на тике.
CREATE TABLE homeostatic_core.hc_gain_log (
    id BIGSERIAL PRIMARY KEY,
    tick BIGINT NOT NULL,
    gains JSONB NOT NULL,
    targets JSONB NOT NULL,
    mode TEXT NOT NULL
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_gain_log IS 'Журнал вектора усилений: текущие значения, цели и режим контура на тике.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_gain_log.id IS 'Уникальный идентификатор записи усилений.';
COMMENT ON COLUMN homeostatic_core.hc_gain_log.tick IS 'Номер тика, на котором зафиксированы усиления.';
COMMENT ON COLUMN homeostatic_core.hc_gain_log.gains IS 'Текущий вектор усилений g_t в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_gain_log.targets IS 'Целевые значения усилений в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_gain_log.mode IS 'Режим контура на этом тике.';

-- Блок 2: Индексы.
-- Индекс по тику ускоряет выборку истории усилений.
CREATE INDEX ON homeostatic_core.hc_gain_log(tick);
