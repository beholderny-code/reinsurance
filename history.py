"""Сохранение и сравнение результатов в локальной базе SQLite."""

import hashlib
import sqlite3

import pandas as pd


def open_history(path):
    """Открыть файл SQLite и создать таблицы при первом запуске."""
    # Внешний сервер БД не нужен: SQLite хранит историю в локальном файле.
    db = sqlite3.connect(path)
    # Включаем проверку связи cases.run_id -> runs.id для каждого соединения.
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            retention INTEGER NOT NULL, source_key TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cases (
            run_id INTEGER NOT NULL REFERENCES runs(id),
            case_no INTEGER NOT NULL, cost INTEGER NOT NULL, ceded INTEGER NOT NULL,
            PRIMARY KEY (run_id, case_no)
        );
    """)
    return db


def save_run(db, register, retention):
    """Атомарно записать параметры сценария и все его строки."""
    # Контекст транзакции гарантирует: либо сохраняется весь сценарий, либо ничего.
    # Номер случая задан порядком строк. Сверяем и суммы, и их порядок.
    amounts = ",".join(str(cost) for cost in register["Расход"])
    source_key = hashlib.sha256(amounts.encode()).hexdigest()
    with db:
        run_id = db.execute(
            "INSERT INTO runs(retention, source_key) VALUES (?, ?)",
            (retention, source_key),
        ).lastrowid
        records = register[["Случай", "Расход", "К перестрахованию"]].itertuples(
            index=False, name=None
        )
        db.executemany(
            "INSERT INTO cases VALUES (?, ?, ?, ?)",
            ((run_id, number, cost, ceded) for number, cost, ceded in records),
        )
    return run_id


def list_runs(db):
    """Вернуть историю запусков в порядке сохранения, суммы в долларах."""
    return pd.read_sql_query(
        """
        SELECT r.id AS ID, r.created_at AS UTC,
               r.retention / 100.0 AS Удержание, COUNT(*) AS Строк,
               SUM(c.ceded > 0) AS Выше_порога,
               SUM(c.ceded) / 100.0 AS К_перестрахованию
        FROM runs r JOIN cases c ON r.id = c.run_id
        GROUP BY r.id ORDER BY r.id
    """,
        db,
    )


def compare_runs(db, first, second):
    """Сопоставить строки одного реестра, разницу вернуть в центах."""
    # Сравнивать разные реестры нельзя: номер строки имеет смысл только
    # при совпадении исходных сумм и их порядка.
    if not all(0 < number <= 2**63 - 1 for number in (first, second)):
        raise ValueError(
            "ID должен быть положительным целым числом в диапазоне SQLite."
        )
    if first == second:
        raise ValueError("Выберите два разных запуска.")
    keys = db.execute(
        "SELECT source_key FROM runs WHERE id IN (?, ?)", (first, second)
    ).fetchall()
    if len(keys) != 2:
        raise ValueError("Такого номера запуска нет в истории.")
    if keys[0] != keys[1]:
        raise ValueError(
            "Суммы или порядок строк отличаются. Для сравнения нужен один реестр."
        )
    return pd.read_sql_query(
        """
        SELECT a.case_no AS Случай, a.ceded AS Было, b.ceded AS Стало,
               b.ceded - a.ceded AS Изменение
        FROM cases a JOIN cases b ON a.case_no = b.case_no
        WHERE a.run_id = ? AND b.run_id = ? AND a.ceded != b.ceded
        ORDER BY a.case_no
    """,
        db,
        params=(first, second),
    )
