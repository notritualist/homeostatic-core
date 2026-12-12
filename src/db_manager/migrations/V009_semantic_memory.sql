-- =============================================
-- Migration: V009_semantic_memory.sql
-- Version: HC_V009
-- Description: Install pgvector in the public schema and create the hc_semantic_memory table (Phase 3).
-- Source: docs/workbook/speka.md, Part VI (schema V009)
-- Skipped while pgvector.enabled is false (see configs/postgres_config.yaml).
-- =============================================

-- Блок 1: Расширение pgvector.
-- Ставим расширение в public; типы halfvec и оператор-классы будут доступны из public.
CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
COMMENT ON EXTENSION vector IS 'pgvector: векторный поиск и тип halfvec для семантической памяти.';

-- Блок 2: Таблица семантической памяти.
-- Каждая строка — знание с вектором содержания и источником происхождения.
CREATE TABLE homeostatic_core.hc_semantic_memory (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    content TEXT NOT NULL,
    embedding halfvec(2560),
    provenance JSONB NOT NULL,
    confidence REAL NOT NULL,
    valence_mean REAL NOT NULL DEFAULT 0,
    valence_count INT NOT NULL DEFAULT 0,
    source_ids BIGINT[] NOT NULL,
    is_contradicted BOOLEAN NOT NULL DEFAULT FALSE
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_semantic_memory IS 'Семантическая память: знания с векторным представлением, уверенностью и связью с эпизодами.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.id IS 'Уникальный идентификатор семантической записи.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.created_at IS 'Момент создания записи в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.content IS 'Текстовое содержание семантической записи.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.embedding IS 'Векторное представление содержания (halfvec, 2560 измерений).';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.provenance IS 'Источник и контекст получения знания в JSONB.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.confidence IS 'Уверенность в знании от 0 до 1.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.valence_mean IS 'Средняя валентность связанных событий.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.valence_count IS 'Количество событий, учтённых в средней валентности.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.source_ids IS 'Идентификаторы эпизодических событий-источников.';
COMMENT ON COLUMN homeostatic_core.hc_semantic_memory.is_contradicted IS 'Признак того, что запись противоречит другим знаниям.';

-- Блок 3: Векторный индекс.
-- halfvec_cosine_ops — отдельный оператор-класс для halfvec (не vector_cosine_ops).
CREATE INDEX ON homeostatic_core.hc_semantic_memory
    USING ivfflat (embedding halfvec_cosine_ops) WITH (lists = 100);
