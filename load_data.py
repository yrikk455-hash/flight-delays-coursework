from pathlib import Path
from time import perf_counter

import duckdb


def main():
    # CSV и база находятся рядом с этим скриптом.
    project_dir = Path(__file__).resolve().parent
    tables = ("airlines", "airports", "flights")

    for table in tables:
        csv_path = project_dir / f"{table}.csv"
        if not csv_path.is_file():
            raise FileNotFoundError(f"Не найден файл: {csv_path}")

    started = perf_counter()
    database_path = project_dir / "flights.duckdb"
    connection = duckdb.connect(str(database_path))

    try:
        connection.execute("BEGIN TRANSACTION")
        connection.execute("CREATE SCHEMA IF NOT EXISTS raw")

        for table in tables:
            csv_path = str(project_dir / f"{table}.csv")
            print(f"Подготовка raw.{table}...", flush=True)

            # На первом этапе сохраняем исходные значения как текст.
            # Если таблица уже есть, повторно данные не добавляются.
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS raw.{table} AS
                SELECT *
                FROM read_csv(?, header = true, delim = ',', all_varchar = true)
                """,
                [csv_path],
            )

            count = connection.execute(
                f"SELECT COUNT(*) FROM raw.{table}"
            ).fetchall()[0][0]
            print(f"raw.{table}: {count:,} строк", flush=True)

        connection.execute("COMMIT")
        print(f"\nБаза сохранена: {database_path}")
        print(f"Время работы: {perf_counter() - started:.1f} сек.")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
