-- =============================================
-- Migration: V004_training_log.sql
-- Version: HC_V004
-- Description: Create the hc_training_log table for triplet training records.
-- Source: docs/workbook/speka.md, Part VI (schema V004)
-- =============================================

-- Блок 1: Таблица обучающих троек.
-- Каждая строка — одна тройка (h_t, действие, h_next) для обучения предиктора.
CREATE TABLE homeostatic_core.hc_training_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tick BIGINT NOT NULL,
    phase TEXT NOT NULL,
    h_t JSONB NOT NULL,
    g_t JSONB NOT NULL,
    action TEXT NOT NULL,
    h_next JSONB NOT NULL,
    predicted_next JSONB,
    F_before REAL NOT NULL,
    F_after REAL NOT NULL,
    valence_scalar REAL NOT NULL,
    valence_label TEXT NOT NULL,
    ownership_error REAL,
    was_own_action BOOLEAN NOT NULL,
    was_explore BOOLEAN NOT NULL,
    pe_user REAL,                    -- раздельные ошибки предсказания
    pe_world REAL,                   -- раздельные ошибки предсказания
    session_id TEXT,
    context JSONB
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_training_log IS 'Журнал обучающих троек: состояние до действия, действие, состояние после и ошибки предсказания.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_training_log.id IS 'Уникальный идентификатор обучающей записи.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.ts IS 'Момент записи тройки в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.tick IS 'Номер тика, на котором получена тройка.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.phase IS 'Фаза обучения или работы контура.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.h_t IS 'Состояние до действия (h_t) в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.g_t IS 'Вектор усилений (g_t) в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.action IS 'Действие, выбранное контроллером.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.h_next IS 'Состояние после действия (h_next) в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.predicted_next IS 'Предсказанное следующее состояние в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.F_before IS 'Свободная энергия до действия.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.F_after IS 'Свободная энергия после действия.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.valence_scalar IS 'Численная валентность события от -1 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.valence_label IS 'Метка валентности: positive, neutral или negative.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.ownership_error IS 'Ошибка присвоения действия (ownership error).';
COMMENT ON COLUMN homeostatic_core.hc_training_log.was_own_action IS 'Было ли действие собственным действием агента.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.was_explore IS 'Было ли действие исследовательским.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.pe_user IS 'Ошибка предсказания по пользователю (PE_user).';
COMMENT ON COLUMN homeostatic_core.hc_training_log.pe_world IS 'Ошибка предсказания по миру (PE_world).';
COMMENT ON COLUMN homeostatic_core.hc_training_log.session_id IS 'Идентификатор сессии, в которой получена тройка.';
COMMENT ON COLUMN homeostatic_core.hc_training_log.context IS 'Дополнительный контекст в JSONB.';

-- Блок 2: Индексы для выборки обучающих данных.
-- Индекс по времени ускоряет выборку последних троек.
CREATE INDEX ON homeostatic_core.hc_training_log(ts);
-- Индекс по фазе ускоряет выборку троек конкретной фазы.
CREATE INDEX ON homeostatic_core.hc_training_log(phase);
-- Индекс по признаку собственного действия нужен для yoked-анализа.
CREATE INDEX ON homeostatic_core.hc_training_log(was_own_action);
