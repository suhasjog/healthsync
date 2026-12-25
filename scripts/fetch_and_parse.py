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
    sa_raw = os.environ.get("GCP_SA_JSON")
    if not sa_raw:
        raise RuntimeError("Missing GCP_SA_JSON secret")
    creds = service_account.Credentials.from_service_account_info(
        json.loads(sa_raw), scopes=SCOPES
    )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def download_latest_zip(service, folder_id: str, dest_path: str) -> str:
    clean_id = (folder_id or "").strip()
    if not clean_id:
        raise RuntimeError("HC_DRIVE_FOLDER_ID is empty after stripping whitespace")

    escaped_id = clean_id.replace("'", "\\'")
    query = (
        f"'{escaped_id}' in parents and mimeType = 'application/zip' and trashed = false"
    )
    res = (
        service.files()
        .list(
            q=query,
            orderBy="modifiedTime desc",
            pageSize=1,
            fields="files(id, name, modifiedTime)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        .execute()
    )
    files = res.get("files", [])
    if not files:
        raise RuntimeError("No ZIP backup found in the specified Google Drive folder")

    target = files[0]
    request = service.files().get_media(fileId=target["id"], supportsAllDrives=True)
    with open(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    return target["modifiedTime"]


def parse_archive_entries(zip_path: str) -> list[dict]:
    activities = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        print("Archive entries:", names)

        # Health Connect ZIP layouts vary; parse any JSON files that look like records.
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                data = json.loads(zf.read(name).decode("utf-8"))
            except Exception as exc:
                print(f"Skipping unreadable JSON entry {name}: {exc}")
                continue

            rows = data if isinstance(data, list) else data.get("records", [])
            if not isinstance(rows, list):
                continue

            for row in rows:
                start = str(row.get("startTime") or row.get("start_time") or "")
                if not start.startswith("2026-12"):
                    continue

                dist_m = row.get("distanceMeters") or row.get("distance_meters")
                kcal = row.get("energyKcal") or row.get("calories")
                activities.append(
                    {
                        "date": start[:10],
                        "name": row.get("title") or row.get("exerciseType") or "Activity",
                        "url": None,
                        "distanceMi": (
                            round(float(dist_m) / 1609.344, 2)
                            if isinstance(dist_m, (int, float))
                            else None
                        ),
                        "duration": row.get("duration") or "—",
                        "calories": (
                            round(float(kcal))
                            if isinstance(kcal, (int, float))
                            else None
                        ),
                        "caloriesSource": (
                            "health_connect"
                            if isinstance(kcal, (int, float))
                            else None
                        ),
                    }
                )

    return activities


def main():
    folder_id = (os.environ.get("HC_DRIVE_FOLDER_ID") or "").strip()
    if not folder_id:
        raise RuntimeError("Missing or empty HC_DRIVE_FOLDER_ID secret")

    service = get_drive_service()
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = os.path.join(tmp, "HealthConnect.zip")
        modified_time = download_latest_zip(service, folder_id, zip_path)
        parsed = parse_archive_entries(zip_path)

    if not parsed:
        # Guard against overwriting a good file when the ZIP schema is unrecognized
        # or contains no December 2026 JSON records.
        if os.path.exists(OUTPUT_PATH):
            print("No December records parsed from ZIP; preserving existing JSON.")
            return
        raise RuntimeError("No December 2026 records parsed from archive")

    parsed.sort(key=lambda x: x["date"], reverse=True)
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "archiveModifiedTime": modified_time,
        "sourceLabel": "Health Connect Google Drive ZIP",
        "activities": parsed,
    }
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
