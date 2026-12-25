# HealthSync

Automatically syncs workout and activity data from Android **Health Connect** (via Google Drive) into a JSON file and displays it in a lightweight HTML widget hosted on GitHub Pages.

## High-Level Flow

1. **Export from Android:** Health Connect creates a backup archive (`Health Connect.zip` containing `health_connect_export.db`, a SQLite database) and saves it to a designated Google Drive folder.
2. **Scheduled / Manual Sync (GitHub Actions):** The workflow in `.github/workflows/` runs `scripts/fetch_and_parse.py` using two repository secrets:
   - `HC_DRIVE_FOLDER_ID`: ID of the Google Drive folder containing the ZIP export.
   - `GCP_SA_JSON`: Google Cloud service account JSON key with read access to that folder.
3. **Parse SQLite to JSON:** `scripts/fetch_and_parse.py` downloads the newest ZIP from Drive, extracts `health_connect_export.db`, queries `exercise_session_record_table` (along with distance and total calories burned tables) using Python's built-in `sqlite3` module, sorts all valid sessions newest-first (no hardcoded month filter), and writes the parsed records to `activities-dec-2026.json`.
4. **Commit & Display:** The workflow commits any updated JSON file back to `main`, and `index.html` reads `./activities-dec-2026.json` directly to render the summary cards and activity table.

## How to Export Data from Health Connect

Android's built-in Health Connect export always produces a `.zip` file containing a SQLite database (`health_connect_export.db`).

1. On your Android device, open **Settings** → **Security & privacy** → **Privacy controls** → **Health Connect** (or open the **Health Connect** app directly).
2. Go to **Manage data** → **Backup and restore** (or **Data and access** → **Export data**, depending on Android version).
3. Tap **Export data**.
4. Choose your **Google Drive** folder (the same folder whose ID is stored in the `HC_DRIVE_FOLDER_ID` repository secret) as the save destination.
5. Wait for the upload to finish, then trigger the workflow from the **Actions** tab (or wait for the next scheduled run).

## Repository Structure

- `.github/workflows/` — GitHub Actions workflow that fetches, parses, and commits updated activity JSON.
- `scripts/fetch_and_parse.py` — Downloads the latest Health Connect ZIP from Google Drive and parses `health_connect_export.db` with `sqlite3`.
- `activities-dec-2026.json` — Parsed activity output consumed by the widget (contains all parsed sessions sorted newest-first).
- `index.html` — Standalone HTML/JS widget displaying workouts, distance, duration, and calories.

## Required GitHub Secrets

Add these under **Settings → Secrets and variables → Actions → Repository secrets**:

| Secret | Description |
| :--- | :--- |
| `HC_DRIVE_FOLDER_ID` | Folder ID from the Google Drive URL after `/folders/` |
| `GCP_SA_JSON` | Full JSON credentials for the Google service account with Viewer access to the Drive folder |

## Embedding the Widget

Once GitHub Pages is enabled (**Settings → Pages → Deploy from a branch → `main` / `(root)`**; note that GitHub Free requires the repo to be public), embed the live widget on another site with:

```html
<iframe
  src="[https://suhasjog.github.io/healthsync/](https://suhasjog.github.io/healthsync/)"
  title="Recent Activities"
  style="width: 100%; max-width: 760px; height: 520px; border: none; overflow: hidden;"
  loading="lazy"
></iframe>
