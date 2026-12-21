# Road2Hire backend API integration guide

This is the frontend-facing reference for the routes currently registered by `Backend/Main.py`. The API has no global `/api` prefix. Use the running server's `/docs` or `/openapi.json` to inspect the live OpenAPI document.

## Setup and authentication

The backend reads `DATABASE_URL` and `SECRET_KEY` from its environment or `Backend/.env`. The frontend must not contain either value. Uvicorn defaults to port `8000`; this repository's `Frontend/.env.example` points to port `8001`, so start the backend on that port when using that frontend configuration:

```powershell
cd Backend
.\.venv\Scripts\python.exe -m uvicorn Main:app --reload --port 8001
```

`Backend/Main.py` allows browser origins `http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:3001`, `http://127.0.0.1:3001`, `http://localhost:3158`, and `http://127.0.0.1:3158`. It allows GET, POST, PATCH, DELETE, OPTIONS and the Authorization, Content-Type, and Accept headers; credentials are disabled.

Registration and login are public. Login returns an access token; send it on protected requests as `Authorization: Bearer <access_token>`. Tokens use HS256 and expire after 60 minutes. A missing Bearer header is rejected by FastAPI's HTTP Bearer dependency (normally 403); invalid or expired tokens and tokens for a missing user return 401. There is no refresh-token endpoint.

## Authentication

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `POST /auth/register` | JSON `{ "name": string, "email": string, "password": string }` | 200: `{id, name, email}` | 400 duplicate email; 409 concurrent duplicate; 422 invalid fields; 500 persistence failure |
| `POST /auth/login` | JSON `{ "email": string, "password": string }` | 200: `{ "access_token": string, "token_type": "bearer" }` | 401 invalid credentials; 422 invalid fields |

Passwords and token values must not be logged or committed.

## Profile

All profile routes require authentication and operate on the current user.

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `GET /profile` | None | 200: `{id, name, email}` | Authentication errors |
| `PATCH /profile` | JSON with optional `name` and/or `email`; at least one nonblank value | 200: updated `{id, name, email}` | 400 empty update/value; 409 email already registered; 422 invalid email/body; authentication errors |
| `GET /profile/candidate` | None | 200: `{id, user_id, resume_id, skills, education, experience, projects, certifications, updated_at}`; `resume_id` may be null | 404 profile absent; 500 database failure; authentication errors |

## Resumes

All resume routes require authentication and scope records to the current user.

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `POST /resume/upload` | `multipart/form-data`: required `file`; optional integer `user_id` (if supplied, it must match the authenticated user) | 200: `{message, resume: {id, user_id, original_name, stored_name, uploaded_at}}` | 400 invalid PDF extension/content type/signature or filename over 255 characters; 403 mismatched `user_id`; 413 over 5 MiB; 422 missing/invalid multipart fields; 500 storage/database failure; authentication errors |
| `GET /resumes` | None | 200: array of `{id, user_id, original_name, stored_name, uploaded_at, download_url}` | Authentication errors |
| `GET /resume/{resume_id}/download` | Integer path parameter | 200: PDF stream | 404 not owned/found or file unavailable; 422 invalid ID; authentication errors |
| `DELETE /resumes/{resume_id}` | Integer path parameter | 200: `{message, resume_id}` | 404 not owned/found; 500 storage/database failure; 422 invalid ID; authentication errors |
| `GET /resume/{resume_id}/analysis` | Integer path parameter | 200: legacy resume extraction and candidate-profile data | 404 not owned/found; 422 OCR required or parsing failure; 500 other processing/persistence failure; authentication errors |

The upload response never exposes the backend filesystem path. The analysis endpoint updates the latest candidate-profile snapshot; it is separate from job-specific assessment history.

## Job assessments

These routes create and retrieve job-description-specific assessments. All require authentication and are restricted to the current user's records.

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `POST /assessments` | JSON `{ "resume_id": positive integer, "job_description": string }`; nonblank, at most 20,000 characters | 201: `AssessmentResponse` | 404 resume absent/not owned; 422 invalid request or resume file; 500 assessment processing failure; authentication errors |
| `GET /assessments` | Optional query `limit` (default 10, range 1–50), `offset` (default 0, nonnegative) | 200: `{total, assessments: AssessmentResponse[]}` | 422 invalid pagination; 500 database failure; authentication errors |
| `GET /assessments/{run_id}` | Integer path parameter | 200: `AssessmentResponse` | 404 missing, not owned, or not a job-description assessment; 422 invalid ID; 500 database failure; authentication errors |

`AssessmentResponse` contains `id`, `user_id`, `resume_id`, `status`, `analysis_mode`, nullable `pipeline_version` and `schema_version`, `canonical_output`, nullable `error_code`, `error_stage`, and `error_message`, `created_at`, and nullable `completed_at`. `status` is `pending`, `running`, `completed`, or `failed`. History and detail can include non-completed runs; clients should inspect `status` and display failure information safely.

## Career assistant

`POST /assistant/messages` requires authentication and accepts JSON:

```json
{
  "message": "What should I learn next?",
  "session_id": null,
  "pipeline_run_id": null
}
```

`message` is trimmed and must contain 1–2,000 characters. `session_id` is optional. Omit it to create a server-controlled session; retain the returned `session_id` and send it on subsequent turns. Sessions are user-bound and expire after 30 minutes of inactivity. A foreign user's session returns 403; missing or expired sessions return 404.

`pipeline_run_id` is optional and must be a positive integer. Supply the ID of an owned, completed job assessment to create a personalized session. For an existing session, supplying a different valid ID switches its assessment context. Missing, foreign, or non-completed assessments return 404; malformed stored assessment output returns 422. Omit the field for a general career question or to keep the current context.

On success, the endpoint returns the validated RAG JSON response, including fields such as `schema_version`, `pipeline_version`, `status`, `session_id`, `intent`, `answer`, `sources`, `warnings`, and `limitations`; response sections such as roadmap and retrieval/generation metadata depend on the answer. The endpoint currently has no explicit FastAPI response model, so this response is not represented as a typed OpenAPI schema.

Errors include 422 for invalid request fields or malformed stored assessment data, 403 for another user's session, 404 for a missing/expired session or inaccessible assessment, 502 for an invalid RAG response, and 503 when RAG initialization, session handling, assessment switching, or generation fails. Present server errors as temporary failures; do not expose or depend on internal exception details.

## Operational routes

`GET /` and `GET /health` are public. `/health` is a process-level check and does not verify database connectivity.
