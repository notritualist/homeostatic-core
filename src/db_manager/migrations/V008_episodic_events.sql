-- =============================================
-- Migration: V008_episodic_events.sql
-- Version: HC_V008
-- Description: Create the hc_episodic_events table for episodic event history.
-- Source: docs/workbook/speka.md, Part VI (schema V008)
-- =============================================

-- Блок 1: Таблица эпизодической памяти.
-- Каждая строка — значимое событие, которое может быть проиграно повторно.
CREATE TABLE homeostatic_core.hc_episodic_events (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tick BIGINT NOT NULL,
    kind TEXT NOT NULL,
    payload JSONB NOT NULL,
    valence_scalar REAL NOT NULL,
    valence_label TEXT NOT NULL,
    surprise REAL NOT NULL,
    replay_priority REAL NOT NULL,
    replayed_count INT NOT NULL DEFAULT 0,
    consolidated BOOLEAN NOT NULL DEFAULT FALSE
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_episodic_events IS 'Эпизодическая память: события с валентностью, неожиданностью и приоритетом повторного проигрывания.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.id IS 'Уникальный идентификатор эпизодического события.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.ts IS 'Момент события в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.tick IS 'Номер тика, к которому относится событие.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.kind IS 'Тип эпизодического события.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.payload IS 'Содержимое события в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.valence_scalar IS 'Численная валентность события от -1 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.valence_label IS 'Метка валентности: positive, neutral или negative.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.surprise IS 'Неожиданность события (surprise).';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.replay_priority IS 'Приоритет повторного проигрывания события.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.replayed_count IS 'Сколько раз событие уже проигрывалось.';
COMMENT ON COLUMN homeostatic_core.hc_episodic_events.consolidated IS 'Признак того, что событие консолидировано в память.';

-- Блок 2: Индексы.
-- Индекс по убыванию приоритета ускоряет выборку событий для replay.
CREATE INDEX ON homeostatic_core.hc_episodic_events(replay_priority DESC);
