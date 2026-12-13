# RE:ACT Frontend

This folder contains the React/Next.js operations dashboard for the RE:ACT FastAPI backend.

## Run locally (PowerShell)

Start the backend first from the repository root in another terminal:

```powershell
Set-Location backend
python -m uvicorn app.main:app --reload
```

Then start the dashboard:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open `http://localhost:3000`. API calls use the Next.js same-origin proxy and default to `http://127.0.0.1:8000`. Set `REACT_API_URL` before starting the frontend to target another backend URL.

## Checks

```powershell
npm run lint
npm test
npm run build
```

Frontend component tests use Vitest, Testing Library, and jsdom. Backend responses are mocked in these tests; browser checks can be run against the local simulated API.

The dashboard includes incident overview and details, orchestration status/history, simulated workflow scenarios, pending human approvals, and safety audit history. Recovery actions remain simulated and governed by the existing backend safety service.
