"""
src/homeostatic_core/state_store.py

Append-only history of agent state snapshots (stage 0.4).

The module provides one storage component, StateStore, that writes a
"photograph" of the loop state into homeostatic_core.hc_state_versions
and reads it back:

- every write stores tick, h_t, g_t, F_t, valence, mode, the separate
  prediction-error channels pe_user/pe_world, event type and metadata;
- every write links itself to the previous record through parent_id,
  so the table is a linear version chain, not a plain log;
- rollback is forbidden in production; in debug mode it appends a new
  record that carries the target state (history stays append-only).
"""

__version__ = "1.0.0"
__description__ = "Append-only state history store"


import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db_manager.db_manager import CoreDBManager
from homeostatic_core.errors import ReadOnlyError, StorageError
from homeostatic_core.types import (
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)


# Логгер для этого модуля
logger = logging.getLogger(__name__)


# Полное имя таблицы: схема указывается всегда, чтобы поведение
# не зависело от search_path конкретного подключения.
_TABLE = "homeostatic_core.hc_state_versions"

# Список колонок в фиксированном порядке. Один и тот же список
# используется во всех SELECT, чтобы преобразование строки было
# одинаковым для чтения последней записи, истории и одной версии.
_COLUMNS = (
    "id, ts, tick, h_vector, g_vector, f_t, valence_scalar, "
    "valence_label, mode, pe_user, pe_world, event_type, metadata, parent_id"
)


def _optional_float(value: Any) -> float:
    """Приводит значение REAL к float, а SQL NULL — к 0.0.

    Колонки pe_user и pe_world в схеме V001 допускают NULL: наш write
    всегда пишет число, но строки, созданные вручную или старой
    версией кода, не должны ломать чтение.
    """
    return 0.0 if value is None else float(value)


def _json_dict(value: Any) -> dict[str, Any]:
    """Гарантирует словарь из JSONB-колонки.

    psycopg3 сам разбирает JSONB в dict, но если в колонку когда-то
    попала JSON-строка, она разбирается здесь, чтобы чтение оставалось
    устойчивым.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        return json.loads(value)
    raise StorageError(f"Expected a JSON object in state history, got {type(value)!r}")


@dataclass
class StateRecord:
    """Полная запись истории версий состояния — одна строка таблицы.

    Это снимок «фотографии» контура: идентификатор версии, момент
    записи, номер тика, векторы h_t и g_t, свободная энергия,
    валентность, режим, раздельные ошибки предсказания, тип события,
    произвольные метаданные и ссылка на предыдущую версию.

    dataclass живёт здесь, а не в types.py, потому что содержит
    складские поля (id, ts, parent_id) и описывает строку БД,
    а не доменный тип контура.
    """

    id: int
    ts: datetime
    tick: int
    h: StateVector
    g: GainVector
    F_t: float
    valence: Valence
    mode: Mode
    pe: PredictionError
    event_type: str
    metadata: Optional[dict[str, Any]]
    parent_id: Optional[int]


class StateStore:
    """Append-only журнал версий состояния контура.

    Каждый вызов write дописывает новую версию и связывает её с
    предыдущей через parent_id. История не изменяется и не удаляется
    ни при каких обстоятельствах: откат в отладочном режиме тоже
    реализован как дозапись события «мы снова в состоянии версии X».

    prod_mode=True (по умолчанию) запрещает rollback: живой контур
    не откатывается, продолжение возможно только вперёд (репродукция,
    Фаза 5). prod_mode=False разрешён только для тестов и отладки.
    """

    def __init__(self, db: CoreDBManager, prod_mode: bool = True):
        """Запоминает менеджер БД и режим работы.

        db — объект CoreDBManager с context-manager connect();
        prod_mode по умолчанию True, то есть боевой режим с запретом
        отката. Передавать prod_mode=False можно только в тестах и
        отладочных скриптах.
        """
        self._db = db
        self._prod = prod_mode

    @property
    def prod_mode(self) -> bool:
        """True, если хранилище работает в боевом режиме.

        Свойство только для чтения: переключить режим после создания
        нельзя, иначе запрет отката можно было бы обойти случайно.
        """
        return self._prod

    # ------------------------------------------------------------------
    # Запись
    # ------------------------------------------------------------------
    def write(
        self,
        tick: int,
        h: StateVector,
        g: GainVector,
        F_t: float,
        valence: Valence,
        mode: Mode,
        pe: PredictionError,
        event_type: str,
        metadata: Optional[dict[str, Any]] = None,
        parent_id: Optional[int] = None,
    ) -> int:
        """Дописывает новую версию состояния и возвращает её id.

        tick — номер тика контура; h и g — векторы состояния и усилений;
        F_t — свободная энергия; valence — валентность (скаляр + метка);
        mode — режим контура; pe — раздельные ошибки предсказания
        pe_user/pe_world (§0.8); event_type — тип события, вызвавшего
        запись; metadata — произвольный JSON-объект.

        parent_id — внутренний параметр для точной сборки цепочки.
        Если он равен None (обычный путь), родитель определяется
        подзапросом «последняя запись таблицы» прямо внутри INSERT:
        выбор родителя и вставка выполняются одним атомарным
        оператором. Если parent_id задан, используется он — так
        rollback гарантирует, что metadata.previous_tip совпадает
        с фактическим parent_id даже при появлении второго писателя.

        Метод всегда только добавляет строку: UPDATE и DELETE здесь
        отсутствуют по архитектуре (§0.5).
        """
        # Нормализуем enum'ы в строки: в БД лежат TEXT-колонки, и
        # сравнение потом идёт по обычной строке, без сюрпризов
        # адаптации enum-объектов в psycopg.
        valence_label = (
            valence.label.value
            if isinstance(valence.label, ValenceLabel)
            else str(valence.label)
        )
        mode_value = mode.value if isinstance(mode, Mode) else str(mode)

        # Значения колонок в том же порядке, что и в INSERT ниже.
        values: list[Any] = [
            tick,
            Jsonb(h.to_dict()),
            Jsonb(g.to_dict()),
            float(F_t),
            float(valence.scalar),
            valence_label,
            mode_value,
            float(pe.pe_user),
            float(pe.pe_world),
            event_type,
            None if metadata is None else Jsonb(metadata),
        ]

        if parent_id is None:
            # Обычный путь: родитель — текущий хвост истории. Подзапрос
            # вычисляется в том же операторе, что и вставка, поэтому
            # отдельного окна гонки между SELECT и INSERT нет.
            parent_expression = (
                f"(SELECT id FROM {_TABLE} ORDER BY id DESC LIMIT 1)"
            )
        else:
            # Явный родитель: rollback передаёт сюда прочитанный tip.id,
            # чтобы аудиторское поле previous_tip было истинным.
            parent_expression = "%s"
            values.append(parent_id)

        sql = f"""
            INSERT INTO {_TABLE}
                (tick, h_vector, g_vector, f_t, valence_scalar,
                 valence_label, mode, pe_user, pe_world, event_type,
                 metadata, parent_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    {parent_expression})
            RETURNING id
        """

        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, values)
                row = cur.fetchone()

        if row is None:
            raise StorageError("state history INSERT returned no id")

        new_id = int(row["id"])
        logger.debug(
            "State version %s written: tick=%s event_type=%s",
            new_id,
            tick,
            event_type,
        )
        return new_id

    # ------------------------------------------------------------------
    # Чтение
    # ------------------------------------------------------------------
    def read_latest(self) -> Optional[tuple[int, StateVector]]:
        """Возвращает (id, h_t) последней версии или None.

        Если история пуста, возвращается None. Полную запись со всеми
        полями даёт read_full_latest().
        """
        record = self.read_full_latest()
        if record is None:
            return None
        return record.id, record.h

    def read_full_latest(self) -> Optional[StateRecord]:
        """Возвращает последнюю запись целиком или None.

        Включает g_t, F_t, валентность, режим, pe_user/pe_world,
        event_type, metadata и parent_id — всё, что нужно аудиту.
        """
        sql = f"SELECT {_COLUMNS} FROM {_TABLE} ORDER BY id DESC LIMIT 1"
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql)
                row = cur.fetchone()

        if row is None:
            return None
        return self._row_to_record(row)

    def read_at(self, version_id: int) -> Optional[StateVector]:
        """Возвращает вектор состояния конкретной версии или None.

        Это чистое чтение: если версии нет, возвращается None, и это
        намеренная асимметрия с rollback(). Rollback — мутирующее
        намерение, поэтому отсутствие цели там обязано быть громкой
        ошибкой StorageError. Не унифицировать эти два поведения.
        """
        record = self._read_record(version_id)
        if record is None:
            logger.debug("State version %s not found", version_id)
            return None
        return record.h

    def history(self, limit: int = 100) -> list[StateRecord]:
        """Возвращает последние записи истории, новые сверху.

        limit — максимальное количество записей (по умолчанию 100).
        Порядок — от нового к старому, как удобно для просмотра
        «что было недавно». Если нужно идти от старых к новым,
        результат можно развернуть.
        """
        if limit <= 0:
            raise ValueError(f"history limit must be positive, got {limit}")

        sql = f"SELECT {_COLUMNS} FROM {_TABLE} ORDER BY id DESC LIMIT %s"
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, (limit,))
                rows = cur.fetchall()

        return [self._row_to_record(row) for row in rows]

    def by_valence(
        self,
        label: ValenceLabel | str,
        limit: int = 100,
    ) -> list[StateRecord]:
        """Возвращает записи с заданной меткой валентности.

        label может быть ValenceLabel или обычной строкой. Сравнение
        идёт по строковому значению метки (positive/neutral/negative):
        в SQL уходит обычный str, а не enum-объект, чтобы psycopg не
        адаптировал его каким-то иным способом. Неизвестная метка —
        ValueError, чтобы опечатка не превращалась в пустой результат.
        Результат отсортирован новыми сверху, limit ограничивает выборку.
        """
        if limit <= 0:
            raise ValueError(f"by_valence limit must be positive, got {limit}")

        known_labels = {member.value for member in ValenceLabel}
        label_value = label.value if isinstance(label, ValenceLabel) else str(label)
        if label_value not in known_labels:
            raise ValueError(f"Unknown valence label: {label_value!r}")

        sql = (
            f"SELECT {_COLUMNS} FROM {_TABLE} "
            "WHERE valence_label = %s ORDER BY id DESC LIMIT %s"
        )
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, (label_value, limit))
                rows = cur.fetchall()

        return [self._row_to_record(row) for row in rows]

    def count(self) -> int:
        """Возвращает общее количество записей в истории."""
        sql = f"SELECT count(*) AS total FROM {_TABLE}"
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql)
                row = cur.fetchone()

        if row is None:
            raise StorageError("state history count query returned no row")
        return int(row["total"])

    # ------------------------------------------------------------------
    # Откат (только debug)
    # ------------------------------------------------------------------
    def rollback(self, version_id: int) -> StateVector:
        """Восстанавливает состояние версии — только при prod_mode=False.

        В боевом режиме сразу бросает ReadOnlyError: живой контур не
        откатывается, история необратима (§0.5).

        В отладочном режиме откат реализован append-only: метод не
        удаляет и не изменяет ни одной существующей строки. Он читает
        целевую версию и текущий хвост истории, затем дописывает НОВУЮ
        версию с состоянием цели:
        - event_type = "rollback";
        - tick = tip.tick + 1 (откатывается состояние, а не время:
          монотонность tick нужна окнам пластичности, гистерезису
          режимов и sleep_pressure);
        - parent_id = tip.id (цепь остаётся линейной, без ветвления);
        - metadata = {"rolled_back_to": version_id, "previous_tip": tip.id}.

        tip.id передаётся в write явно, поэтому previous_tip всегда
        совпадает с фактическим parent_id новой записи.

        Возвращает StateVector целевой версии. Если версии нет —
        StorageError: это мутирующее намерение, молчаливый None здесь
        запрещён (в отличие от чистого чтения read_at).
        """
        if self._prod:
            logger.warning(
                "Rollback of state version %s rejected: production mode",
                version_id,
            )
            raise ReadOnlyError(
                "rollback forbidden in production: history is irreversible"
            )

        target = self._read_record(version_id)
        if target is None:
            raise StorageError(f"state version not found: {version_id}")

        tip = self.read_full_latest()
        # Цель существует, значит таблица не пуста и хвост тоже есть.
        if tip is None:
            raise StorageError("state history is empty while a version exists")

        new_tick = tip.tick + 1
        new_id = self.write(
            tick=new_tick,
            h=target.h,
            g=target.g,
            F_t=target.F_t,
            valence=target.valence,
            mode=target.mode,
            pe=target.pe,
            event_type="rollback",
            metadata={
                "rolled_back_to": version_id,
                "previous_tip": tip.id,
            },
            parent_id=tip.id,
        )
        logger.info(
            "Debug rollback appended: target version %s restored as "
            "version %s at tick %s",
            version_id,
            new_id,
            new_tick,
        )
        return target.h

    # ------------------------------------------------------------------
    # Внутренние помощники
    # ------------------------------------------------------------------
    def _read_record(self, version_id: int) -> Optional[StateRecord]:
        """Читает полную запись по id версии или возвращает None."""
        sql = f"SELECT {_COLUMNS} FROM {_TABLE} WHERE id = %s"
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, (version_id,))
                row = cur.fetchone()

        if row is None:
            return None
        return self._row_to_record(row)

    def _row_to_record(self, row: dict[str, Any]) -> StateRecord:
        """Преобразует строку БД в StateRecord.

        Здесь важно собрать составные типы именно из отдельных колонок:
        - h_vector/g_vector (JSONB) -> StateVector/GainVector;
        - valence_scalar + valence_label -> Valence;
        - pe_user + pe_world -> PredictionError.

        Иначе легко потерять один из каналов PE или отдать в Valence
        строку вместо ValenceLabel.
        """
        return StateRecord(
            id=int(row["id"]),
            ts=row["ts"],
            tick=int(row["tick"]),
            h=StateVector.from_dict(_json_dict(row["h_vector"])),
            g=GainVector.from_dict(_json_dict(row["g_vector"])),
            F_t=float(row["f_t"]),
            valence=Valence(
                scalar=float(row["valence_scalar"]),
                label=ValenceLabel(str(row["valence_label"])),
            ),
            mode=Mode(str(row["mode"])),
            pe=PredictionError(
                pe_user=_optional_float(row["pe_user"]),
                pe_world=_optional_float(row["pe_world"]),
            ),
            event_type=str(row["event_type"]),
            metadata=row["metadata"],
            parent_id=(
                None if row["parent_id"] is None else int(row["parent_id"])
            ),
        )


__all__ = ["StateRecord", "StateStore"]
