# Backend development

## Configure and run

Create `Backend/.env` from `Backend/.env.example` and set `DATABASE_URL` and `SECRET_KEY` locally. Do not commit their values. The backend requires PostgreSQL at the configured URL.

From the repository root in PowerShell, activate the existing environment, install runtime and ordinary test dependencies, and run the API:

```powershell
.\Backend\.venv\Scripts\Activate.ps1
python -m pip install -r Backend/Requirements-dev.txt
Set-Location Backend
python -m uvicorn Main:app --reload --port 8001
```

Uvicorn's default port is 8000. Port 8001 is used above to match `Frontend/.env.example`; the frontend base URL can be configured for the server's actual port. The API docs are available at `/docs`.

## Tests

From the repository root with the backend environment active:

```powershell
python -m pytest Tests/Backend -q
```

`Requirements-dev.txt` includes the backend runtime manifest and ordinary test dependencies. AI-specific tests may require the optional dependencies listed in `Requirements-ai-test.txt`; they are not required for the backend suite above.
