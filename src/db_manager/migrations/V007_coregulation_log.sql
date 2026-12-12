-- =============================================
-- Migration: V007_coregulation_log.sql
-- Version: HC_V007
-- Description: Create the hc_coregulation_log table for co-regulation channel events.
-- Source: docs/workbook/speka.md, Part VI (schema V007)
-- =============================================

-- Блок 1: Таблица журнала ко-регуляции.
-- Каждая строка — событие в канале связи с ко-регулятором.
CREATE TABLE homeostatic_core.hc_coregulation_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tick BIGINT NOT NULL,
    channel_id TEXT NOT NULL,
    event TEXT NOT NULL,
    proximity REAL NOT NULL,
    separation REAL NOT NULL,
    trust REAL NOT NULL,
    internalization REAL NOT NULL
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_coregulation_log IS 'Журнал ко-регуляции: контакт, разрыв, восстановление и рост автономии в канале.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.id IS 'Уникальный идентификатор события ко-регуляции.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.ts IS 'Момент события в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.tick IS 'Номер тика, к которому относится событие.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.channel_id IS 'Идентификатор канала связи с ко-регулятором.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.event IS 'Тип события ко-регуляции (contact, rupture, repair и т.п.).';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.proximity IS 'Близость к ко-регулятору от 0 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.separation IS 'Степень разрыва контакта от 0 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.trust IS 'Текущий уровень доверия к каналу от 0 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_coregulation_log.internalization IS 'Степень интернализации ко-регулятора от 0 до 1.';

-- Блок 2: Индексы.
-- В спеке для этой таблицы отдельных индексов нет.
