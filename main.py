"""Командный интерфейс расчёта и сравнения сценариев."""

import argparse
import sqlite3
import tempfile
from contextlib import contextmanager
import pandas as pd
from pathlib import Path
from contextlib import closing
from history import open_history, save_run, list_runs, compare_runs
from utils.calculation import calculate, format_usd, load_costs, to_cents
from utils.report import save_results

ROOT = Path(__file__).resolve().parent
# CLI и Streamlit используют одни и те же функции расчёта и хранения.


def show_history(folder, pair):
    """Показать историю или выгрузить разницу двух сценариев."""
    # Если пара ID не задана, выводится журнал; иначе строится сравнение сценариев.
    with closing(open_history(folder / "history.db")) as db:
        if pair is None:
            runs = list_runs(db)
            print("История пуста." if runs.empty else runs.to_string(index=False))
            return
        changes = compare_runs(db, *pair)

    lost = (changes["Стало"] == 0).sum()
    difference = changes["Изменение"].sum()
    print(f"Строк с изменением: {len(changes)}. Вышли из превышения: {lost}.")
    print(f"Изменение суммы к перестрахованию: {format_usd(difference)} USD")
    for column in ["Было", "Стало", "Изменение"]:
        changes[column] = changes[column] / 100
    print(changes.head(5).to_string(index=False))
    path = folder / f"compare_{pair[0]}_{pair[1]}.csv"
    changes.to_csv(
        path,
        sep=";",
        decimal=",",
        float_format="%.2f",
        index=False,
        encoding="utf-8-sig",
    )
    print(f"Все изменившиеся строки: {path}")


def main():
    """Обработать команду из терминала."""
    parser = argparse.ArgumentParser(
        description="Расчёт по реестру и история сценариев"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--history", action="store_true", help="показать сохранённые запуски"
    )
    modes.add_argument(
        "--compare",
        type=int,
        nargs=2,
        metavar=("A", "B"),
        help="сравнить два запуска по ID",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=ROOT / "data" / "insurance.csv",
        help="путь к CSV со столбцом charges",
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "output", help="каталог результатов"
    )
    parser.add_argument("--retention", help="удержание в USD без интерактивного ввода")
    args = parser.parse_args()
    try:
        execute(args)
    except EOFError:
        parser.exit(
            1, "Укажите удержание через --retention или введите его в терминале.\n"
        )
    except (ValueError, OSError, sqlite3.Error, pd.errors.DatabaseError) as error:
        parser.exit(1, f"Операция не выполнена: {error}\n")


@contextmanager
def publish_reports(staging, folder):
    """Вернуть прежние файлы, если публикация или запись сценария прервётся."""
    # Сначала сохраняем предыдущие файлы, чтобы не оставить пользователю
    # частично обновлённый комплект CSV/PNG при ошибке записи в базу.
    installed = []
    backups = []
    try:
        for name in ("register.csv", "amounts.png"):
            target = folder / name
            if target.exists():
                if not target.is_file():
                    raise ValueError(
                        f"Вместо файла результата найден каталог: {target}"
                    )
                backup = staging / (name + ".bak")
                target.replace(backup)
                backups.append((backup, target))
            (staging / name).replace(target)
            installed.append(target)
        yield
    except BaseException:
        for target in installed:
            target.unlink(missing_ok=True)
        for backup, target in backups:
            backup.replace(target)
        raise


def execute(args):
    """Выполнить один режим CLI и передать ошибки общей точке обработки."""
    folder = args.output
    folder.mkdir(parents=True, exist_ok=True)
    if args.history or args.compare:
        show_history(folder, args.compare)
        return
    costs = load_costs(args.input)
    while True:
        value = (
            args.retention
            if args.retention is not None
            else input("Удержание по случаю в долларах [20000]: ").strip()
        )
        try:
            retention = to_cents(
                value if args.retention is not None else (value or "20000")
            )
            break
        except ValueError as error:
            if args.retention is not None:
                raise
            print(error)

    # После проверки входа единая функция рассчитывает доли по всем строкам.
    register = calculate(costs, retention)
    selected = register[register["К перестрахованию"] > 0]
    print(f"Строк: {len(register)}. Выше порога: {len(selected)}.")
    if not selected.empty:
        print(
            f"Средний расход по отобранным строкам: {selected['Расход'].mean() / 100:,.2f} USD"
        )
    for column in ["Расход", "У страховщика", "К перестрахованию"]:
        print(f"{column}: {format_usd(register[column].sum())} USD")
    with (
        tempfile.TemporaryDirectory(dir=folder) as temp,
        closing(open_history(folder / "history.db")) as db,
    ):
        staging = Path(temp)
        save_results(register, staging)
        # Сериализовать публикацию общей пары файлов при параллельных запусках CLI.
        # Блокировка записи не позволяет двум CLI-запускам одновременно
        # перезаписать общие файлы отчётов и нарушить согласованность истории.
        db.execute("BEGIN IMMEDIATE")
        with publish_reports(staging, folder):
            run_id = save_run(db, register, retention)
    print(f"Расчёт сохранён в SQLite под номером {run_id}.")
    print(f"Результаты: {folder / 'register.csv'} и {folder / 'amounts.png'}")


if __name__ == "__main__":
    main()
