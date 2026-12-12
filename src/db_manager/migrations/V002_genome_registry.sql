-- =============================================
-- Migration: V002_genome_registry.sql
-- Version: HC_V002
-- Description: Create the hc_genome_registry table for the genome parameter registry.
-- Source: docs/workbook/speka.md, Part VI (schema V002)
-- =============================================

-- Блок 1: Таблица реестра генома.
-- Хранит текущие значения параметров генома и их происхождение.
CREATE TABLE homeostatic_core.hc_genome_registry (
    param_path TEXT PRIMARY KEY,
    tier SMALLINT NOT NULL,
    value JSONB NOT NULL,
    provenance TEXT NOT NULL,
    generation INT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_genome_registry IS 'Реестр параметров генома: текущее значение, уровень Tier, происхождение и поколение.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.param_path IS 'Путь параметра генома, например predictor.learning_rate.';
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.tier IS 'Уровень генома Tier 0/1/2, определяющий права на изменение параметра.';
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.value IS 'Текущее значение параметра в формате JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.provenance IS 'Происхождение значения: initial, tier1, tier2, manual и т.п.';
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.generation IS 'Номер поколения, в котором установлено текущее значение.';
COMMENT ON COLUMN homeostatic_core.hc_genome_registry.updated_at IS 'Момент последнего обновления записи в UTC.';

-- Блок 2: Индексы.
-- Отдельные индексы не нужны: param_path уже является первичным ключом.

-- Блок 3: Триггер автоматического обновления updated_at.
-- Функция создана в V001 в схеме homeostatic_core.
DROP TRIGGER IF EXISTS trg_hc_genome_registry_updated_at ON homeostatic_core.hc_genome_registry;
CREATE TRIGGER trg_hc_genome_registry_updated_at
    BEFORE UPDATE ON homeostatic_core.hc_genome_registry
    FOR EACH ROW
    EXECUTE FUNCTION homeostatic_core.update_updated_at_column();

COMMENT ON TRIGGER trg_hc_genome_registry_updated_at ON homeostatic_core.hc_genome_registry IS 'Автоматически обновляет updated_at при изменении параметра генома.';
