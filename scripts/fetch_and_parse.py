import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

OUTPUT_PATH = "activities-dec-2026.json"
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

# Common Health Connect ExerciseSessionRecord exercise_type codes
EXERCISE_TYPES = {
    8: "Biking",
    9: "Biking (Stationary)",
    37: "Hiking",
    56: "Running",
    57: "Running (Treadmill)",
    70: "Strength Training",
    74: "Swimming (Pool)",
    79: "Walking",
    83: "Yoga",
}


def get_drive_service():
    raw_json = os.environ.get("GCP_SA_JSON", "").strip()
    if not raw_json:
        raise RuntimeError("Missing GCP_SA_JSON secret")
    info = json.loads(raw_json)
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds)


def find_latest_zip(service, folder_id: str) -> dict:
    query = (
        f"'{folder_id}' in parents "
        "and mimeType = 'application/zip' "
        "and trashed = false"
    )
    res = (
        service.files()
        .list(
            q=query,
            fields="files(id, name, modifiedTime)",
            orderBy="modifiedTime desc",
            pageSize=1,
        )
        .execute()
    )
    files = res.get("files", [])
    if not files:
        raise RuntimeError(f"No ZIP files found in Drive folder {folder_id}")
    return files[0]


def download_file(service, file_id: str, dest_path: str) -> None:
    request = service.files().get_media(fileId=file_id)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def format_duration(ms: int | float | None) -> str:
    if not ms or ms <= 0:
        return "—"
    total_sec = int(ms // 1000)
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"


def ms_to_date(ms: int | float | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    cur = conn.execute(f"PRAGMA table_info({table_name})")
    return {row[1] for row in cur.fetchall()}


def sum_metric_in_window(
    conn: sqlite3.Connection,
    table_name: str,
    value_col: str,
    start_ms: int,
    end_ms: int,
) -> float | None:
    try:
        cur = conn.execute(
            f"""
            SELECT SUM({value_col})
            FROM {table_name}
            WHERE start_time >= ? AND end_time <= ?
            """,
            (start_ms, end_ms),
        )
        val = cur.fetchone()[0]
        return float(val) if val is not None else None
    except sqlite3.Error:
        return None


def parse_sqlite_db(db_path: str) -> list[dict]:
    activities = []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        print("SQLite tables found:", sorted(tables))

        session_table = "exercise_session_record_table"
        if session_table not in tables:
            raise RuntimeError(
                f"Expected table '{session_table}' not found in DB. Available tables: {sorted(tables)}"
            )

        cols = table_columns(conn, session_table)
        has_title = "title" in cols
        has_type = "exercise_type" in cols
        has_dist_table = "distance_record_table" in tables
        has_cal_table = "total_calories_burned_record_table" in tables

        select_cols = ["start_time", "end_time"]
        if has_title:
            select_cols.append("title")
        if has_type:
            select_cols.append("exercise_type")

        rows = conn.execute(
            f"SELECT {', '.join(select_cols)} FROM {session_table} ORDER BY start_time DESC"
        ).fetchall()
        print(f"Found {len(rows)} exercise session rows")

        for row in rows:
            start_ms = row["start_time"]
            end_ms = row["end_time"]
            date_str = ms_to_date(start_ms)
            if not date_str:
                continue

            title = row["title"] if has_title and row["title"] else None
            ex_type = row["exercise_type"] if has_type else None
            name = title or EXERCISE_TYPES.get(ex_type, f"Activity ({ex_type})" if ex_type is not None else "Activity")

            dist_m = (
                sum_metric_in_window(conn, "distance_record_table", "distance", start_ms, end_ms)
                if has_dist_table and start_ms and end_ms
                else None
            )
            kcal = (
                sum_metric_in_window(conn, "total_calories_burned_record_table", "energy", start_ms, end_ms)
                if has_cal_table and start_ms and end_ms
                else None
            )

            activities.append(
                {
                    "date": date_str,
                    "name": name,
                    "url": None,
                    "distanceMi": round(dist_m / 1609.344, 2) if dist_m else None,
                    "duration": format_duration(end_ms - start_ms) if (start_ms and end_ms) else "—",
                    "calories": round(kcal / 1000.0) if kcal and kcal > 10000 else (round(kcal) if kcal else None),
                    "caloriesSource": "health_connect" if kcal else None,
                }
            )
    finally:
        conn.close()

    return activities


def main() -> None:
    folder_id = os.environ.get("HC_DRIVE_FOLDER_ID", "").strip()
    if not folder_id:
        raise RuntimeError("Missing HC_DRIVE_FOLDER_ID secret")

    service = get_drive_service()
    latest = find_latest_zip(service, folder_id)
    print(f"Downloading {latest['name']} (modified {latest['modifiedTime']})")

    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = os.path.join(tmpdir, "export.zip")
        download_file(service, latest["id"], zip_path)

        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            print("Archive entries:", names)
            db_files = [n for n in names if n.endswith(".db")]
            if not db_files:
                raise RuntimeError(f"No .db file found in archive. Entries: {names}")
            extracted_db = zf.extract(db_files[0], tmpdir)

        parsed = parse_sqlite_db(extracted_db)
        if not parsed:
            if os.path.exists(OUTPUT_PATH):
                print("No records parsed from SQLite DB; preserving existing JSON.")
                return
            raise RuntimeError("No activity records parsed from SQLite DB")

        parsed.sort(key=lambda x: x["date"], reverse=True)

        # Optional: uncomment the two lines below to keep only the most recent month present in the file
        # latest_month = parsed[0]["date"][:7]
        # parsed = [a for a in parsed if a["date"].startswith(latest_month)]

    payload = {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "sourceFile": latest["name"],
        "activities": parsed,
    }
    with open(OUTPUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    print(f"Wrote {len(parsed)} activities to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
