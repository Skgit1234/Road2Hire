# Road2Hire PostgreSQL setup

The backend uses PostgreSQL through SQLAlchemy. Create a local database and configure `Backend/.env` from `Backend/.env.example` with `DATABASE_URL` and `SECRET_KEY`. Keep credentials local and out of version control.

```sql
CREATE DATABASE road2hire;
```

## Database URLs

`Backend/Core/database.py` reads `DATABASE_URL` for the application. `Backend/alembic/env.py` uses `ALEMBIC_TEST_URL` when that environment variable is set; otherwise it uses `DATABASE_URL`. Alembic does not use the `sqlalchemy.url` value in `Backend/alembic.ini` for this connection. Set the selected URL deliberately before running migrations, and use an isolated target for tests.

## Migrations

From the repository root in PowerShell, with the backend environment and database URL configured:

```powershell
Set-Location Backend
..\.venv\Scripts\python.exe -m alembic -c alembic.ini upgrade head
```

Alembic owns schema creation and upgrades; `Database/schema.sql` is a reference snapshot, not a migration mechanism. Do not run migrations against a shared or production database without authorization.

## Verify migration state

From `Backend/`, inspect the connected database revision and repository history:

```powershell
.\.venv\Scripts\python.exe -m alembic -c alembic.ini current
.\.venv\Scripts\python.exe -m alembic -c alembic.ini heads
.\.venv\Scripts\python.exe -m alembic -c alembic.ini history
```
