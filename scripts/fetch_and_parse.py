import io
import json
import os
import tempfile
import zipfile
from datetime import datetime, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

OUTPUT_PATH = "activities-dec-2026.json"
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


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


def parse_archive_entries(zip_path: str) -> list[dict]:
    activities = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        print("Archive entries:", names)

        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                data = json.loads(zf.read(name).decode("utf-8"))
            except Exception:
                continue

            rows = data if isinstance(data, list) else data.get("records", [])
            if not isinstance(rows, list):
                continue

            for row in rows:
                start = str(row.get("startTime") or row.get("start_time") or "")
                if not start:
                    continue

                dist_m = row.get("distanceMeters") or row.get("distance_meters")
                kcal = row.get("energyKcal") or row.get("calories")
                activities.append(
                    {
                        "date": start[:10],
                        "name": row.get("title") or row.get("exerciseType") or "Activity",
                        "url": None,
                        "distanceMi": round(float(dist_m) / 1609.344, 2)
                        if isinstance(dist_m, (int, float))
                        else None,
                        "duration": row.get("duration") or "—",
                        "calories": round(float(kcal))
                        if isinstance(kcal, (int, float))
                        else None,
                        "caloriesSource": "health_connect"
                        if isinstance(kcal, (int, float))
                        else None,
                    }
                )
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

        parsed = parse_archive_entries(zip_path)
        if not parsed:
            if os.path.exists(OUTPUT_PATH):
                print("No records parsed from ZIP; preserving existing JSON.")
                return
            raise RuntimeError("No activity records parsed from archive")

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
