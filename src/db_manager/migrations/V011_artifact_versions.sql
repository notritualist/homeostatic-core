-- =============================================
-- Migration: V011_artifact_versions.sql
-- Version: HC_V011
-- Description: Create the hc_artifact_versions table for versioned derived artifacts.
-- Source: docs/workbook/speka.md, Part VI (schema V011)
-- =============================================

-- Блок 1: Таблица версий производных артефактов.
-- Позволяет откатить тихий дрейф предиктора, self-model и других артефактов.
CREATE TABLE homeostatic_core.hc_artifact_versions (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    artifact_type TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    version INT NOT NULL,
    data BYTEA NOT NULL,
    metadata JSONB NOT NULL,
    created_by TEXT NOT NULL DEFAULT 'system',
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_artifact_versions IS 'Версии производных артефактов: predictor, self_model, semantic_index, calibration, trust_weights.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.id IS 'Уникальный идентификатор версии артефакта.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.ts IS 'Момент создания версии в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.artifact_type IS 'Тип артефакта: predictor, self_model, semantic_index, calibration, trust_weights.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.artifact_id IS 'Идентификатор конкретного артефакта.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.version IS 'Номер версии артефакта (монотонно растёт).';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.data IS 'Сериализованные данные артефакта в BYTEA.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.metadata IS 'Контекст создания артефакта: тик, причина, метрики (JSONB).';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.created_by IS 'Кто создал версию: system, sleep_cycle или manual.';
COMMENT ON COLUMN homeostatic_core.hc_artifact_versions.is_active IS 'Признак текущей активной версии артефакта.';

-- Блок 2: Индексы.
-- Индекс для поиска версий артефакта по типу и идентификатору.
CREATE INDEX ON homeostatic_core.hc_artifact_versions(artifact_type, artifact_id, version);
-- Уникальный индекс: одна версия артефакта не может повторяться.
CREATE UNIQUE INDEX ON homeostatic_core.hc_artifact_versions(artifact_type, artifact_id, version);
