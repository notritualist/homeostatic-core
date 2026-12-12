-- =============================================
-- Migration: V010_reproduction_log.sql
-- Version: HC_V010
-- Description: Create the hc_reproduction_log table for the Phase 5 reproduction journal.
-- Source: docs/workbook/speka.md, Part VI (schema V010)
-- =============================================

-- Блок 1: Таблица журнала репродукции.
-- Каждая строка — обоснованный акт создания следующего поколения.
CREATE TABLE homeostatic_core.hc_reproduction_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    parent_generation INT NOT NULL,
    child_generation INT NOT NULL,
    initiator TEXT NOT NULL,
    genome_contributors JSONB NOT NULL,
    caregivers JSONB NOT NULL,
    modifications JSONB NOT NULL,
    evidence TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    verification TEXT,
    approved_by TEXT NOT NULL,
    genome_hash TEXT NOT NULL
);

-- Подробные комментарии к таблице.
COMMENT ON TABLE homeostatic_core.hc_reproduction_log IS 'Журнал репродукции: кто, когда и на каком основании создал следующее поколение.';

-- Комментарии к колонкам.
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.id IS 'Уникальный идентификатор записи о репродукции.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.ts IS 'Момент создания записи в UTC.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.parent_generation IS 'Поколение родителя.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.child_generation IS 'Поколение потомка.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.initiator IS 'Кто инициировал репродукцию.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.genome_contributors IS 'Вклад участников в геном потомка (JSONB).';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.caregivers IS 'Ко-регуляторы, участвовавшие в выращивании (JSONB).';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.modifications IS 'Обоснованные изменения генома (JSONB).';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.evidence IS 'Свидетельства, обосновывающие репродукцию.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.hypothesis IS 'Гипотеза о причинах репродукции.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.verification IS 'Способ проверки результата.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.approved_by IS 'Кто утвердил репродукцию.';
COMMENT ON COLUMN homeostatic_core.hc_reproduction_log.genome_hash IS 'Хеш генома потомка.';

-- Блок 2: Индексы.
-- В спеке для этой таблицы отдельных индексов нет.
