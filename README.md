# Downloader App

Quick notes to resolve the yt-dlp EJS warning and avoid duplicate downloads.

## Install a JavaScript runtime (Windows)

- Install Node (recommended):

```powershell
winget install OpenJS.Node
```

- Or install Deno:

```powershell
winget install deno
```

After installing, restart your terminal/OS so the runtime is available on `PATH`.

## Run the app

```powershell
python -m pip install -r requirements.txt
python main.py
```

## What changed in `main.py`

- Output file template set to `%(id)s - %(title)s.%(ext)s` to avoid leading empty-title underscores.
- The downloader now extracts metadata first and skips downloading if the expected file already exists.
- `overwrites` set to `False` so existing files won't be overwritten.
- `js_runtimes` hint set to prefer `node` if available; installing Node/Deno is still required to eliminate the yt-dlp EJS warning.
