-- =============================================
-- Migration: V003_genome_log.sql
-- Version: HC_V003
-- Description: Create the hc_genome_log table for genome change history.
-- Source: docs/workbook/speka.md, Part VI (schema V003)
-- =============================================

-- Блок 1: Таблица журнала изменений генома.
-- Каждая строка — одно изменение параметра с обоснованием и проверкой.
CREATE TABLE homeostatic_core.hc_genome_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    generation INT NOT NULL,
    param_path TEXT NOT NULL,
    old_value JSONB NOT NULL,
    new_value JSONB NOT NULL,
    evidence TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    verification TEXT,
    approved_by TEXT NOT NULL
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_genome_log IS 'Журнал изменений генома: что, когда и на каком основании изменено.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_genome_log.id IS 'Уникальный идентификатор записи журнала.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.ts IS 'Момент изменения параметра в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.generation IS 'Номер поколения, в котором произошло изменение.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.param_path IS 'Путь изменённого параметра генома.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.old_value IS 'Значение параметра до изменения в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.new_value IS 'Значение параметра после изменения в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.evidence IS 'Свидетельства, на которых основано изменение.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.hypothesis IS 'Гипотеза, объясняющая необходимость изменения.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.verification IS 'Способ проверки изменения после применения.';
COMMENT ON COLUMN homeostatic_core.hc_genome_log.approved_by IS 'Кто утвердил изменение: tier1, tier2, manual и т.п.';

-- Блок 2: Индексы.
-- В спеке для этой таблицы отдельных индексов нет.
