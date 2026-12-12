-- =============================================
-- Migration: V001_state_versions.sql
-- Version: HC_V001
-- Description: Create the homeostatic_core and architect schemas and the hc_state_versions append-only history table.
-- Source: docs/workbook/speka.md, Part VI (schema V001)
-- =============================================

-- Блок 1: Схемы БД.
-- homeostatic_core — все таблицы ядра; architect — журнал применённых миграций.
CREATE SCHEMA IF NOT EXISTS homeostatic_core;
CREATE SCHEMA IF NOT EXISTS architect;

COMMENT ON SCHEMA homeostatic_core IS 'Схема ядра: история состояния, геном, обучение, память и артефакты.';
COMMENT ON SCHEMA architect IS 'Служебная схема: журнал применённых миграций.';

-- Блок 2: Общие функции.
-- Функция автоматически обновляет колонку updated_at при UPDATE.
CREATE OR REPLACE FUNCTION homeostatic_core.update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION homeostatic_core.update_updated_at_column() IS 'Триггерная функция для автоматического обновления колонки updated_at.';

-- Блок 3: Таблица истории версий состояния.
-- Каждая строка — снимок состояния агента на конкретном тике.
-- История append-only: старые записи не изменяются и не удаляются.
CREATE TABLE homeostatic_core.hc_state_versions (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tick BIGINT NOT NULL,
    h_vector JSONB NOT NULL,
    g_vector JSONB NOT NULL,
    F_t REAL NOT NULL,
    valence_scalar REAL NOT NULL,
    valence_label TEXT NOT NULL,
    mode TEXT NOT NULL,
    pe_user REAL,                    -- раздельные ошибки предсказания
    pe_world REAL,                   -- раздельные ошибки предсказания
    event_type TEXT NOT NULL,
    metadata JSONB,
    parent_id BIGINT REFERENCES homeostatic_core.hc_state_versions(id)
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_state_versions IS 'История версий состояния агента. Append-only: каждая запись — снимок h_t и g_t на тике.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_state_versions.id IS 'Уникальный идентификатор версии состояния (автоинкремент).';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.ts IS 'Момент записи версии в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.tick IS 'Номер тика контура, к которому относится состояние.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.h_vector IS 'Вектор состояния h_t в формате JSONB (группы A–E).';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.g_vector IS 'Вектор усилений g_t в формате JSONB (7 операционных параметров).';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.F_t IS 'Значение свободной энергии F_t на этом тике.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.valence_scalar IS 'Численная валентность события от -1 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.valence_label IS 'Метка валентности: positive, neutral или negative.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.mode IS 'Режим работы контура: protection, exploration или stability.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.pe_user IS 'Ошибка предсказания по пользователю (PE_user), отдельный канал.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.pe_world IS 'Ошибка предсказания по миру (PE_world), отдельный канал.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.event_type IS 'Тип события, вызвавшего запись состояния.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.metadata IS 'Дополнительные структурированные данные события в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_state_versions.parent_id IS 'Ссылка на предыдущую версию состояния (цепочка истории).';

-- Блок 4: Индексы для выборки истории.
-- Индекс по тику ускоряет чтение последних состояний.
CREATE INDEX ON homeostatic_core.hc_state_versions(tick);
-- Индекс по метке валентности ускоряет выборки «позитивных» и «негативных» состояний.
CREATE INDEX ON homeostatic_core.hc_state_versions(valence_label);
