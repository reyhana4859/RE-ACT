# RE:ACT — Self-Healing AI Operations

Initial backend foundation for the RE:ACT hackathon project. Failures and recovery actions are simulated; the project does not connect to production systems.

## Foundation

- FastAPI application with `GET /health` and interactive API docs.
- SQLite database setup with Incident, Workflow, AuditEntry, and RecoveryAction entities.
- Pydantic models for API representations.
- Modular application, database, model, schema, and error-handling packages.

## Run locally (PowerShell)

From the repository root:

```powershell
py -3.11 -m venv backend/.venv
backend/.venv/Scripts/Activate.ps1
python -m pip install -r requirements.txt
Copy-Item backend/.env.example backend/.env
Set-Location backend
python -m uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/health` to check the API and `http://127.0.0.1:8000/docs` for interactive documentation. SQLite creates `backend/react.db` on startup.

The React/Next.js frontend will be built later.
