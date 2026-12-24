"""Интерфейс проверки реестра и сравнения сохранённых сценариев."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
import tempfile
import os
import sqlite3
import pandas as pd

import streamlit as st

from history import compare_runs, list_runs, open_history, save_run
from utils.calculation import calculate, format_usd, load_costs, to_cents
from utils.report import save_results

ROOT = Path(__file__).resolve().parent
# Каталог базы можно переопределить переменной окружения: это удобно для Docker и тестов.
DATABASE = Path(os.environ.get("REINS_OUTPUT", ROOT / "output")) / "history.db"


def history_view():
    """Показать сохранённые сценарии и построчное изменение в USD."""
    # История читается из SQLite; сравнение доступно только при наличии двух запусков.
    with closing(open_history(DATABASE)) as db:
        runs = list_runs(db)
        if runs.empty:
            st.info("Выполните первый расчёт, чтобы сохранить сценарий.")
            return
        st.dataframe(runs, hide_index=True)
        ids = runs["ID"].tolist()
        if len(ids) < 2:
            st.info("Для сравнения сохраните ещё один расчёт на том же реестре.")
            return
        left, right = st.columns(2)
        first = left.selectbox("Базовый запуск", ids, index=len(ids) - 2)
        second = right.selectbox("Сравнить с запуском", ids, index=len(ids) - 1)
        if st.button("Сравнить"):
            try:
                changes = compare_runs(db, first, second)
            except ValueError as error:
                st.warning(str(error))
                return
            st.write(
                f"Изменились {len(changes)} строк. "
                f"Изменение переданной суммы: {format_usd(changes['Изменение'].sum())} USD."
            )
            for col in ["Было", "Стало", "Изменение"]:
                changes[col] = changes[col] / 100
            st.dataframe(changes, hide_index=True)
            st.download_button(
                "Скачать сравнение",
                changes.to_csv(
                    index=False, sep=";", decimal=",", float_format="%.2f"
                ).encode("utf-8-sig"),
                "comparison.csv",
                on_click="ignore",
            )


def calculation_view():
    """Проверить ввод и сохранить сценарий после отправки формы."""
    # Форма отделяет ввод параметров от выполнения расчёта: код ниже запускается
    # только после явного нажатия пользователем кнопки.
    with st.form("scenario"):
        uploaded = st.file_uploader("Реестр CSV со столбцом charges", type=["csv"])
        st.caption(
            "Без загрузки используется учебный реестр из 1 338 строк. Все суммы в USD."
        )
        retention = st.text_input("Собственное удержание на случай, USD", "20000")
        submitted = st.form_submit_button("Рассчитать и сохранить")
    if submitted:
        st.session_state.pop("last_result", None)
        try:
            cents = to_cents(retention)
            source = (
                BytesIO(uploaded.getvalue())
                if uploaded
                else ROOT / "data" / "insurance.csv"
            )
            # Загрузка и проверка CSV выполняются до расчёта; при ошибке сценарий не сохраняется.
            register = calculate(load_costs(source), cents)
            # У каждой сессии свои файлы для скачивания.
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                save_results(register, folder)
                report = (folder / "register.csv").read_bytes()
                chart = (folder / "amounts.png").read_bytes()
            # В историю попадает только успешно рассчитанный и подготовленный результат.
            with closing(open_history(DATABASE)) as db:
                run_id = save_run(db, register, cents)
            st.session_state.last_result = (run_id, register, report, chart)
        except (ValueError, OSError) as error:
            st.error(str(error))
    if "last_result" in st.session_state:
        run_id, register, report, chart = st.session_state.last_result
        st.success(f"Сценарий № {run_id} сохранён. Обработано строк: {len(register)}.")
        ceded = register["К перестрахованию"]
        st.metric("К перестрахованию, USD", f"{format_usd(ceded.sum())}")
        st.write(
            f"Выше порога: {(ceded > 0).sum()}. "
            f"У страховщика: {format_usd(register['У страховщика'].sum())} USD."
        )
        above = register.loc[ceded > 0, "Расход"]
        if not above.empty:
            st.write(f"Средний расход выше порога: {above.mean()/100:,.2f} USD.")
        st.image(chart)
        display = register.copy()
        for column in register.columns[1:]:
            display[column] = register[column] / 100
        st.dataframe(display, hide_index=True)
        st.download_button("Скачать реестр", report, "register.csv")
        st.download_button("Скачать диаграмму", chart, "amounts.png")


def main():
    """Запустить форму расчёта и экран истории."""
    st.set_page_config(page_title="Перестрахование", layout="wide")
    st.title("Расчёт суммы к перестрахованию")
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    screen = st.radio("Раздел", ["Расчёт", "История и сравнение"], horizontal=True)
    if screen == "Расчёт":
        calculation_view()
    else:
        history_view()


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, pd.errors.DatabaseError, OSError) as error:
        st.error(f"Ошибка доступа к данным: {error}")
