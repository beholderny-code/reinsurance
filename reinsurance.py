"""Прежняя точка входа для запуска и импорта расчёта."""

from main import main
from utils.calculation import calculate, load_costs, to_cents
from utils.report import save_results

__all__ = ["main", "calculate", "load_costs", "to_cents", "save_results"]

if __name__ == "__main__":
    main()
