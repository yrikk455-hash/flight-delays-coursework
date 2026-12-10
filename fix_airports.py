from pathlib import Path

import duckdb


def main():
    project_dir = Path(__file__).resolve().parent
    database_path = project_dir / "flights.duckdb"
    map_path = project_dir / "airport_id_map.csv"
    for path in (database_path, map_path):
        if not path.is_file():
            raise FileNotFoundError(f"Не найден файл: {path}")

    connection = duckdb.connect(str(database_path))
    transaction_started = False
    try:
        print("Проверка справочника соответствий...", flush=True)
        connection.execute("""
            CREATE TEMP TABLE candidate_map AS
            SELECT * FROM read_csv(?, header = true, all_varchar = true)
        """, [str(map_path)])

        invalid = connection.execute("""
            SELECT airport_id FROM candidate_map
            GROUP BY airport_id
            HAVING COUNT(*) <> 1
               OR airport_id IS NULL
               OR COUNT(airport_code) <> 1
        """).fetchall()
        if invalid:
            raise ValueError("В справочнике есть повторы ID или пустые значения.")

        # Этот справочник подготовлен по историческим данным за октябрь 2015.
        unexpected = connection.execute("""
            SELECT DISTINCT YEAR, MONTH
            FROM raw.flights
            WHERE (
                regexp_full_match(TRIM(ORIGIN_AIRPORT), '[0-9]+')
                OR regexp_full_match(TRIM(DESTINATION_AIRPORT), '[0-9]+')
            ) AND (
                TRY_CAST(YEAR AS INTEGER) IS DISTINCT FROM 2015
                OR TRY_CAST(MONTH AS INTEGER) IS DISTINCT FROM 10
            )
        """).fetchall()
        if unexpected:
            raise ValueError(f"Числовые коды найдены вне октября 2015: {unexpected}")

        # Проверяем все нужные ID, а не только примеры со скриншота.
        missing = connection.execute("""
            WITH used_codes AS (
                SELECT TRIM(ORIGIN_AIRPORT) AS code FROM raw.flights
                UNION
                SELECT TRIM(DESTINATION_AIRPORT) FROM raw.flights
            )
            SELECT u.code, m.airport_code
            FROM used_codes u
            LEFT JOIN candidate_map m ON u.code = m.airport_id
            WHERE regexp_full_match(u.code, '[0-9]+')
              AND (m.airport_id IS NULL OR NOT EXISTS (
                  SELECT 1 FROM raw.airports a
                  WHERE UPPER(TRIM(a.IATA_CODE)) = m.airport_code
              ))
            ORDER BY u.code
        """).fetchall()
        if missing:
            raise ValueError(f"Не удалось однозначно сопоставить ID: {missing}")

        connection.execute("BEGIN TRANSACTION")
        transaction_started = True
        connection.execute("CREATE SCHEMA IF NOT EXISTS ref")
        connection.execute("CREATE SCHEMA IF NOT EXISTS core")
        connection.execute("""
            CREATE OR REPLACE TABLE ref.airport_id_map AS
            SELECT * FROM candidate_map
        """)
        connection.execute("""
            CREATE OR REPLACE VIEW core.flights_airports AS
            SELECT
                f.*,
                COALESCE(o.airport_code, UPPER(TRIM(f.ORIGIN_AIRPORT)))
                    AS origin_airport_code,
                COALESCE(d.airport_code, UPPER(TRIM(f.DESTINATION_AIRPORT)))
                    AS destination_airport_code
            FROM raw.flights f
            LEFT JOIN ref.airport_id_map o
                ON TRIM(f.ORIGIN_AIRPORT) = o.airport_id
            LEFT JOIN ref.airport_id_map d
                ON TRIM(f.DESTINATION_AIRPORT) = d.airport_id
        """)

        print("Проверка числа рейсов и покрытия кодов...", flush=True)
        before = connection.execute("SELECT COUNT(*) FROM raw.flights").fetchall()[0][0]
        after = connection.execute("SELECT COUNT(*) FROM core.flights_airports").fetchall()[0][0]
        if before != after:
            raise ValueError(f"Изменилось количество рейсов: {before} -> {after}")

        coverage = connection.execute("""
            SELECT
                TRY_CAST(f.MONTH AS INTEGER) AS month,
                COUNT(*) FILTER (WHERE NOT EXISTS (
                    SELECT 1 FROM raw.airports a
                    WHERE UPPER(TRIM(a.IATA_CODE)) = f.origin_airport_code
                )) AS origin_unmatched,
                COUNT(*) FILTER (WHERE NOT EXISTS (
                    SELECT 1 FROM raw.airports a
                    WHERE UPPER(TRIM(a.IATA_CODE)) = f.destination_airport_code
                )) AS destination_unmatched
            FROM core.flights_airports f
            GROUP BY month
            ORDER BY month NULLS LAST
        """).fetchall()
        if any(origin or destination for _, origin, destination in coverage):
            raise ValueError(f"Остались несопоставленные аэропорты: {coverage}")

        examples = connection.execute("""
            SELECT DISTINCT ORIGIN_AIRPORT, origin_airport_code
            FROM core.flights_airports
            WHERE regexp_full_match(TRIM(ORIGIN_AIRPORT), '[0-9]+')
            ORDER BY ORIGIN_AIRPORT
            LIMIT 10
        """).fetchall()
        connection.execute("COMMIT")
        transaction_started = False

        print(f"Рейсов до: {before:,}; после: {after:,}")
        print("Месяц | Не найден вылет | Не найден прилёт")
        for month, origin, destination in coverage:
            print(f"{str(month):>5} | {origin:>14,} | {destination:>15,}")
        print("\nПримеры ID -> код:")
        for airport_id, code in examples:
            print(f"{airport_id} -> {code}")
        print("\nГотово: представление core.flights_airports.")
        print("Новые поля: origin_airport_code и destination_airport_code.")
        print("Исходные таблицы raw не изменены.")
    except Exception:
        if transaction_started:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    main()
