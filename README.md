# Traffic Intelligence System

An AI-powered Traffic Intelligence Platform designed to detect, track, count and analyse vehicles from traffic videos and live camera feeds.

The project combines computer vision, machine learning, backend development, database management and frontend development to create a scalable traffic monitoring and analytics application.

The current application runs locally on Windows and supports uploaded videos,
one live camera stream at a time, authenticated analytics, history, comparisons
and CSV reports. Multi-camera processing and deployment to a hosted environment
remain future work.

---

## 1. Project Objectives

The system aims to:

- Automatically detect and segment roads in video footage.
- Detect and classify vehicles.
- Track individual vehicles across video frames.
- Automatically count vehicles crossing a designated line.
- Analyse traffic flow and vehicle distribution.
- Estimate traffic congestion based on vehicle density.
- Process uploaded traffic videos and live camera streams.
- Support multiple cameras simultaneously.
- Store traffic information in a persistent database.
- Provide traffic analytics through a web dashboard.
- Offer secure user authentication and access control.

---

## 2. Current Features

The following components have been implemented in the initial computer vision pipeline.

### 2.1 Automatic Road Detection

**Technology:** SegFormer B2

Uses semantic segmentation to identify road regions within video footage.

Features:
- Automatically identifies the road region.
- Generates a road segmentation mask.
- Cleans the segmentation mask using morphological operations.
- Extracts the largest connected road region.
- Uses Principal Component Analysis (PCA) to estimate road orientation.

### 2.2 Automatic Counting-Line Placement

**Technology:** OpenCV, NumPy, PCA

Automatically determines the placement and orientation of the vehicle-counting line.

Features:
- Estimates the dominant road direction.
- Calculates a perpendicular counting line.
- Automatically positions the line based on the detected road.
- Extends the line across the video frame.

This eliminates the need to manually configure a counting line for every video.

### 2.3 Vehicle Detection

**Technology:** YOLO26m

Detects vehicles in individual video frames.

Supported vehicle categories:

- Cars
- Motorcycles
- Buses
- Trucks

Features:
- GPU-accelerated inference.
- Adjustable confidence threshold.
- Configurable image resolution.
- Bounding-box visualisation.
- Vehicle classification.

### 2.4 Vehicle Tracking

**Technology:** ByteTrack

Tracks detected vehicles across consecutive frames.

Features:
- Assigns unique tracking IDs.
- Maintains vehicle identity across frames.
- Tracks vehicle positions.
- Provides positional information for vehicle counting and analytics.

### 2.5 Automatic Vehicle Counting

Combines YOLO detection, ByteTrack tracking and the automatically positioned counting line.

Features:
- Detects vehicles crossing the counting line.
- Counts each tracked vehicle only once.
- Maintains a combined vehicle count.
- Tracks vehicle categories separately.
- Displays vehicle IDs, bounding boxes and counts in the processed video.

### 2.6 Traffic Flow Analytics

Records vehicle crossing events and calculates traffic statistics.

Individual vehicle events contain:

- Tracking ID.
- Vehicle category.
- Detection confidence.
- Video timestamp.
- Video-minute interval.

Traffic statistics include:

- Total vehicles per minute.
- Cars per minute.
- Motorcycles per minute.
- Buses per minute.
- Trucks per minute.

### 2.7 Congestion Analysis

Estimates traffic congestion using the number of visible tracked vehicles.

Features:
- Samples visible vehicles once per second.
- Calculates the number of simultaneously tracked vehicles.
- Classifies traffic conditions into three categories.

Congestion categories:

| Category | Description |
|---|---|
| Low | Relatively low vehicle density |
| Moderate | Increasing vehicle density |
| High | High vehicle density |

The current thresholds are configurable and will need calibration against real traffic footage.

**Note:** Current congestion classification is based on vehicle density, not vehicle speed.

### 2.8 CSV Data Export

The system currently generates:

| File | Description |
|---|---|
| `automatic_counted_traffic.mp4` | Processed video with vehicle detection, tracking and counting |
| `traffic_flow.csv` | Per-minute traffic statistics |
| `vehicle_events.csv` | Individual vehicle crossing events |
| `congestion_analysis.csv` | Per-second congestion measurements |

### 2.9 FastAPI Video Processing

The backend invokes the existing automatic counter in a separate process, so
the API process does not load the CV models. Authenticated uploads create a
Supabase processing session. The backend records the session status, individual
vehicle events, per-minute traffic flow and per-second congestion samples in
Supabase. One background worker runs video inference at a time. Uploaded files
are limited to 2 GB and stored under `data/uploads/`; per-session outputs are
stored under `data/output/jobs/`.

The authenticated `GET /processing/queue` endpoint shows the current local
worker queue. Job details are limited to the signed-in caller; positions and
queue totals reflect the shared local worker. The dashboard refreshes this view
while signed in. An
uploaded-video job can be cancelled with
`POST /processing/sessions/{session_id}/cancel`. A queued job is removed before
it starts; a running job receives a stop-file signal that the existing counter
checks between frames, then releases its video resources and records the
session as cancelled. Cancellation is unavailable once final output saving has
started. Camera streams continue to use their camera stop endpoint.

Queue state is held in the FastAPI process and is not durable: it is visible
while the backend is running, but jobs are not persisted for restart recovery
or distributed across multiple backend instances.

The existing OpenCV counter output is encoded as `mp4v`. Before a completed
video is served, the backend uses the FFmpeg executable from
`imageio-ffmpeg` to convert it to browser-compatible H.264. The conversion is
cached per session; this also converts outputs created before H.264 playback
was added.

Registered cameras with an OpenCV-compatible `source_url` can be started and
stopped through the authenticated `POST /processing/cameras/{camera_id}/start`
and `/stop` endpoints. Webcam indexes such as `0` are also accepted. A camera
session uses the same single worker as uploaded videos; the annotated video and
analytics are finalized and saved when the stream is stopped. While it runs,
the dashboard polls authenticated endpoints for counts, recent crossing events,
a rolling five-minute congestion chart and an annotated-frame preview refreshed
at up to approximately four frames per second. The preview endpoint reads each
JPEG into memory before responding, avoiding Windows file-lock conflicts while
the processing worker replaces the latest frame. A temporarily locked preview
frame is skipped without interrupting video analysis.

Before submitting videos, run
`backend/sql/001_processing_session_ownership.sql` in the Supabase SQL Editor.
It adds session ownership for uploaded videos and an error message field. The
API enforces the authenticated owner even though its Supabase Secret key can
bypass Row Level Security. If a backend restart interrupts a job, startup marks
its pending or processing session as failed.

Run the API from the project root with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload
```

`POST /auth/login` returns the access token, refresh token and access-token
expiry. When the access token needs renewal, the dashboard calls
`POST /auth/refresh` with `{"refresh_token":"<refresh-token>"}`. Supabase
rotates the token pair; if the refresh token is expired or rejected, the API
returns `401` and the user must sign in again.

Send the video bytes as the request body (rather than multipart form data):

```powershell
curl.exe -X POST "http://127.0.0.1:8000/processing/jobs?filename=traffic.mp4" `
  -H "Authorization: Bearer <access-token>" `
  -H "Content-Type: application/octet-stream" `
  --data-binary "@data/videos/traffic.mp4"
```

Poll `GET /processing/jobs/{session_id}` until its status is `completed` or
`failed`. `GET /processing/sessions/{session_id}/analytics` returns paginated
vehicle events and traffic statistics. Completed sessions include links to the
processed video and CSV outputs. Add `camera_id` as a query parameter when the
uploaded video belongs to one of the user's registered cameras. Uploaded files
and processed camera output remain on the backend machine in this local-
development stage; Supabase Storage is a later step.

`GET /processing/sessions?limit=25&offset=0` returns the authenticated user's
sessions, newest first, with pagination metadata. The dashboard's History page
can load more sessions and reopen a session's saved analytics. Completed
sessions can then use the existing protected video and CSV download actions.

### 2.10 React Dashboard

The dashboard is in `frontend/` and uses the authenticated FastAPI endpoints
for login, camera management, video submission, status polling, analytics and
output downloads. Overview, History, Compare, Reports and Cameras pages provide
the current dashboard navigation. Reports filter completed sessions by UTC
date range and optional camera, aggregate crossings and congestion by day, and
can be downloaded as CSV. History lists the signed-in user's past sessions and
reopens their saved analytics. The Cameras page can configure a stream source
and start or stop one live camera stream. The Vite development server proxies
`/api` to the backend on `127.0.0.1:8000`.

From the project root, install the frontend packages and start the dashboard:

```powershell
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run dev
```

Open the local address printed by Vite (normally `http://127.0.0.1:5173`).
The local Vite proxy avoids cross-origin requests. A separately hosted
frontend currently needs a same-origin reverse proxy or CORS middleware added
to FastAPI before setting `VITE_API_BASE_URL` to another origin. The dashboard
stores Supabase access and refresh tokens in browser local storage, so a page
reload restores the session. It refreshes access tokens before expiry, retries
a protected request once after a `401`, and clears the saved session if renewal
fails. Signing out clears the locally stored tokens.

## Local Setup and Run (Windows)

This guide runs the API and dashboard on one Windows development machine. The
backend and its video-processing subprocess use the same project `.venv`.

### Prerequisites

- Windows 10 or 11 with PowerShell.
- Python 3.14 and the Python launcher (`py`). The pinned project environment
  uses Python 3.14.
- A recent NVIDIA driver for GPU inference. The project pins PyTorch with the
  CUDA 13.2 runtime; a separate CUDA Toolkit installation is not normally
  required for that wheel. PyTorch's Windows wheels include Python 3.14 support
  for this build ([official installation guide](https://pytorch.org/get-started/locally/)).
- Node.js 20.19+ or 22.12+ and npm for the Vite 8 dashboard ([Vite requirements](https://v8.vite.dev/guide/)).
- A Supabase project with PostgreSQL and email/password authentication enabled.
- Network access for initial package and model downloads. The first analysis
  may download YOLO26m and SegFormer weights.

The CV code uses `torch.cuda.is_available()` and falls back to CPU if CUDA is
unavailable; processing on CPU will be much slower. The application does not
estimate vehicle speed.

### 1. Get the project and create the environment

Open PowerShell, clone the repository, and enter its root directory:

```powershell
git clone <repository-url>
cd Traffic_Intelligence
```

Create and activate the one project virtual environment, then install the
pinned requirements. The extra PyTorch index supplies the CUDA 13.2 wheels
listed in `requirements.txt`:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install --extra-index-url https://download.pytorch.org/whl/cu132 -r requirements.txt
```

If PowerShell blocks activation, skip activation and use
`.\.venv\Scripts\python.exe` in place of `python` in the commands below.
Check the installed GPU runtime:

```powershell
python -c "import torch; print('CUDA available:', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU fallback')"
```

### 2. Create and configure Supabase

1. Create a Supabase project and enable the Email provider under **Authentication → Providers**.
2. Open **SQL Editor**. For a new, empty project, run
   `backend/sql/000_initial_schema.sql`, then run
   `backend/sql/001_processing_session_ownership.sql`.
   The first script creates the camera, session, event and statistics tables;
   the second adds owner-scoped policies and ownership fields. If your project
   already has these tables and you previously ran migration `001`, do not
   recreate the database; keep the existing schema.
3. In **Authentication → Users**, create a user for local login. This app has
   no sign-up screen or registration endpoint. If email confirmation is
   enabled, confirm the account before logging in.
4. From **Project Settings → API**, copy the Project URL, the server-side
   Secret key (or legacy `service_role` key), and the Publishable key (or
   legacy `anon` key).
5. From the repository root, make the ignored local environment file and edit
   it with those values:

   ```powershell
   Copy-Item env_example.txt .env
   ```

   Set `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, and
   `SUPABASE_PUBLISHABLE_KEY` in `.env`. Keep the Secret key only on the
   backend. Never commit `.env` or put the Secret key in frontend variables.
   `HF_TOKEN` is optional; it can reduce Hugging Face download rate limits.

The backend uses the Supabase Secret key for server-side database operations
and checks user ownership on protected routes. Supabase Auth issues the user's
access and refresh tokens. For existing databases, only apply migrations that
have not already been run.

### 3. Model weights and inputs

The counter loads `yolo26m.pt` through Ultralytics and loads
`nvidia/segformer-b2-finetuned-ade-512-512` from Hugging Face. Ultralytics can
download YOLO26 weights on first use ([YOLO26 documentation](https://docs.ultralytics.com/models/yolo26));
the project `.gitignore` excludes `.pt` files, so model weights are not stored
in Git. Hugging Face weights are cached locally after download. When using the
backend, an optional `HF_TOKEN` in the root `.env` is inherited by the counter
process. Allow the first analysis time to download and initialize the models.

Uploaded videos are stored locally under `data/uploads/`; each session's
processed video and CSV files are written under `data/output/jobs/`. These
folders are ignored by Git. No video storage bucket is configured in Supabase.
For a camera, add an OpenCV-readable RTSP/HTTP stream URL or webcam index such
as `0` in the dashboard's Cameras page. The backend machine must be able to
reach the stream.

### 4. Start the FastAPI backend

Open a PowerShell window at the repository root and run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Keep this window running. Visit `http://127.0.0.1:8000/` for the basic health
response and `http://127.0.0.1:8000/docs` for the interactive API docs. The
counter is not a separate server: the backend launches
`src/tracking/automatic_vehicle_counter.py` in a subprocess, using the same
`.venv` Python interpreter, when a video or camera job starts. It loads its CV
models for that job; FastAPI itself does not load the models.

### 5. Start the React dashboard

Open a second PowerShell window at the repository root:

```powershell
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run dev
```

Open the Vite address shown in the terminal, normally
`http://127.0.0.1:5173`. Vite proxies `/api` requests to the local FastAPI
server. Log in with the Supabase user created above. Use **Overview** to upload
a video, **Cameras** to configure a stream, **History** to reopen completed
sessions, **Compare** to compare completed sessions, and **Reports** to build a
date/camera-filtered CSV report.

Use separate terminal windows for the backend and frontend. Stop each with
`Ctrl+C`. A development backend restart marks interrupted pending/processing
sessions as failed; its local job queue is not durable.

### Optional: run the counter without the web app

The default standalone input is `data/videos/traffic.mp4`, and the default
outputs are written to `data/output/`. Create the input directory, copy a
traffic video there, then run:

```powershell
New-Item -ItemType Directory -Force data/videos | Out-Null
Copy-Item C:\path\to\traffic.mp4 data/videos/traffic.mp4
.\.venv\Scripts\python.exe src/tracking/automatic_vehicle_counter.py
```

This direct command exercises the CV pipeline only; it does not create a
Supabase session or display results in the dashboard. The normal app flow is
to upload the video through Overview or start a configured camera stream. The
standalone script does not load `.env`; if Hugging Face requires a token for a
direct run, set `HF_TOKEN` in that PowerShell process first.

### Common setup issues

- **CUDA unavailable:** check the NVIDIA driver and the installed CUDA-enabled
  PyTorch wheel. The code falls back to CPU, but analysis will be slower.
- **Hugging Face rate-limit warning:** set an optional `HF_TOKEN` in `.env` and
  restart the backend before starting a job.
- **`No road detected`:** use footage with a clearly visible road region. The
  automatic line placement depends on SegFormer identifying the road.
- **Login or database errors:** check all three Supabase values in the root
  `.env`, verify the Auth user, and confirm the SQL scripts were applied in
  order.
- **Dashboard cannot reach the API:** start the backend on port 8000 and keep
  Vite's `/api` proxy enabled by running the frontend from this project.
- **Processed video is missing:** wait for the job to reach `completed`; output
  video and CSV files remain on the backend machine.

### Portfolio screenshot checklist

Capture real application screens with sample data. Avoid exposing access
tokens, refresh tokens, Supabase keys, personal email addresses, or private
camera stream URLs/IP addresses.

1. **Overview:** the dashboard with traffic charts, vehicle counts and recent
   crossing events after an analysis.
2. **Processed video:** the annotated video showing vehicle boxes, tracking IDs
   and the counting line, alongside the completed status.
3. **Live camera:** the annotated live preview and changing analytics while a
   stream is active (use a safe/local source and hide its URL).
4. **Camera management:** camera cards showing configured names and online or
   offline status, without revealing source URLs.
5. **Job queue:** queued/running jobs with queue positions and cancellation
   status, if you can stage more than one job.
6. **Session history:** multiple completed sessions with timestamps and counts.
7. **Session comparison:** selected sessions, the vehicle/congestion summary
   table, and overlaid traffic-flow chart.
8. **Historical report:** chosen date/camera filters, summary cards and daily
   breakdown; include the exported CSV only if it contains no private data.
9. **API docs:** FastAPI `/docs` showing the authentication and processing
   endpoints, with no live tokens or secrets in request examples.

For a polished portfolio, include one concise system-architecture diagram and
a short demo recording in addition to screenshots.

### Running the automated tests

The backend and data-processing unit tests use Python's built-in `unittest`
framework and mocked Supabase/FFmpeg calls. They do not download model weights,
run GPU inference, or access a live Supabase project. Run them from the project
root using the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 3. Technology Stack

### Computer Vision and Machine Learning

| Technology | Purpose |
|---|---|
| Python | Primary development language |
| PyTorch | Deep learning framework |
| YOLO26m | Vehicle detection |
| SegFormer B2 | Road segmentation |
| ByteTrack | Multi-object tracking |
| OpenCV | Video processing and image operations |
| NumPy | Numerical computation and PCA |

### Backend

| Technology | Purpose |
|---|---|
| FastAPI | REST API development |
| Python | Backend and processing-job orchestration |
| Supabase Python client | Supabase Auth and PostgreSQL access |
| Supabase Auth access tokens | Login and bearer-token authentication |
| FFmpeg via `imageio-ffmpeg` | H.264 encoding for browser playback |

### Database

**Supabase PostgreSQL**

Used for persistent storage of:

- User accounts through Supabase Auth.
- Camera information.
- Processing sessions.
- Vehicle events.
- Traffic statistics.

### Frontend

| Technology | Purpose |
|---|---|
| React | Frontend application |
| Vite | Development and build tooling |
| CSS | Dashboard styling |
| SVG | Dashboard charts |

### Infrastructure and Deployment

| Technology | Purpose |
|---|---|
| OpenCV | Uploaded-video processing in the existing CV pipeline |
| Supabase | Managed authentication and PostgreSQL database |

---

## 4. Current System Architecture

The React dashboard calls FastAPI through Vite's local `/api` proxy. FastAPI
uses Supabase Auth for login/token validation and Supabase PostgreSQL for
owner-scoped cameras, sessions and analytics. Uploaded input, processed video
and CSV artifacts remain on the backend machine.

```mermaid
flowchart TD
    Browser[React dashboard in browser] -->|Vite /api proxy| API[FastAPI]
    API -->|login and token validation| Auth[Supabase Auth]
    API -->|server-side database queries| DB[(Supabase PostgreSQL)]
    Browser -->|video upload| API
    API --> Uploads[(data/uploads)]
    API --> Queue[Single-worker local job manager]
    Uploads --> Queue
    Camera[Configured camera or webcam source] --> Queue
    Queue -->|launches with sys.executable| Counter[Counter subprocess in project .venv]
    Counter --> Segment[SegFormer B2 road segmentation]
    Segment --> PCA[PCA counting-line placement]
    PCA --> Detect[YOLO26m vehicle detections]
    Detect --> Track[ByteTrack vehicle tracking]
    Track --> Analytics[Crossings, flow and congestion]
    Analytics --> Artifacts[(Per-session MP4 and CSV files)]
    Artifacts --> API
    API -->|persist events and traffic statistics| DB
    Browser -->|poll status and analytics; request protected video| API
```

The manager runs one processing job at a time to share the GPU safely. The
counter loads its models in a separate process, so the FastAPI process does not
hold a second model copy. For uploaded video, the API saves the input locally,
starts the counter subprocess, persists its event/statistics CSV data to
Supabase, and keeps the processed MP4/CSVs in that session's output directory.
The dashboard polls FastAPI for job status and analytics; it does not use
WebSockets. Live camera previews are JPEG snapshots served by FastAPI while
the camera job is active. The local queue and video files are not durable or
shared between backend instances.

### Processing pipeline

1. The user uploads a video or starts a configured camera from the dashboard.
2. FastAPI verifies the Supabase user, creates an owned processing session,
   and queues one worker job.
3. The counter subprocess opens the video source, uses SegFormer B2 to find the
   road, then uses PCA to orient and place the counting line automatically.
4. YOLO26m detects cars, motorcycles, buses and trucks; ByteTrack maintains
   identities across frames.
5. A tracked vehicle is counted once when it crosses the line. The pipeline
   writes the annotated video, crossing-event CSV, per-minute flow CSV and
   per-second congestion CSV. Congestion uses visible vehicle density; no
   vehicle speed is estimated.
6. FastAPI converts completed video to browser-compatible H.264, stores event
   and traffic-statistic rows in Supabase, and serves protected output files
   from local disk.
7. The dashboard renders status, live camera snapshots, analytics, history,
   cross-session comparisons and filtered historical reports.

---

## 5. Supabase Data Model

The application uses Supabase Auth for users and Supabase PostgreSQL for
cameras, processing sessions, vehicle events and traffic statistics. The
backend also checks session and camera ownership before returning protected
data.

### 5.1 Users

User identities and credentials are managed by Supabase Auth; the application
does not maintain a separate password table.

| Column | Description |
|---|---|
| id | Supabase Auth user identifier |
| email | User email managed by Supabase Auth |

### 5.2 Cameras

Stores registered camera information.

| Column | Description |
|---|---|
| id | Unique camera identifier |
| name | Camera name |
| location | Camera location |
| source_url | Video stream source |
| status | Camera status |
| created_at | Registration timestamp |

### 5.3 Processing Sessions

Stores uploaded-video processing sessions and their ownership. Sessions may be
associated with a registered camera.

| Column | Description |
|---|---|
| id | Unique session identifier |
| camera_id | Associated camera |
| started_at | Processing start time |
| ended_at | Processing end time |
| status | Processing status |
| total_vehicles | Total vehicles counted |
| source_type | Input source type |
| owner_id | Supabase Auth user who owns the session |
| error_message | Processing failure details, if any |

### 5.4 Vehicle Events

Stores individual vehicle crossing events.

| Column | Description |
|---|---|
| id | Unique event identifier |
| session_id | Associated processing session |
| tracking_id | Vehicle tracking ID |
| vehicle_type | Vehicle category |
| confidence | Detection confidence |
| video_time_seconds | Time of the event in the source video |
| occurred_at | Event record timestamp |

### 5.5 Traffic Statistics

Stores traffic measurements over time.

| Column | Description |
|---|---|
| id | Unique statistics identifier |
| session_id | Associated processing session |
| video_time_seconds | Time of the sample in the source video |
| recorded_at | Database record timestamp |
| visible_vehicles | Number of visible tracked vehicles |
| cars | Number of cars |
| motorcycles | Number of motorcycles |
| buses | Number of buses |
| trucks | Number of trucks |
| congestion_level | Estimated congestion category |

The processing-session ownership migration is documented in
`backend/sql/001_processing_session_ownership.sql`.

The current Supabase `source_type` check rejects the value `camera`. Live
camera sessions are stored with the accepted `video` value, while the API
reports them as `camera` using a per-session output marker. This keeps the
current schema unchanged.

## 6. Implementation Status and Remaining Work

### Implemented

- Supabase-backed login and protected API requests.
- Camera create, read, update and delete operations.
- Authenticated video uploads associated with an optional registered camera.
- Processing-session status and failure reporting.
- One background worker that runs the existing automatic counter without
  loading its CV models into the FastAPI process.
- Persistence of vehicle events and traffic statistics to Supabase.
- Owner-scoped, paginated processing-session history, ordered newest first.
- Per-session analytics retrieval and processed-video/CSV downloads.
- React dashboard for login, camera management, video uploads, session status,
  charts, vehicle events, output downloads and processed-video playback.
- History page for browsing prior sessions and reopening saved analytics.
- Cross-session comparison for up to four completed sessions, including
  vehicle-class counts, congestion summaries and overlaid traffic-flow trends.
- Date-range and camera-filtered historical traffic reports with daily
  summaries and CSV export.
- Start/stop processing for one registered OpenCV-compatible camera source at
  a time, with session analytics saved when the stream stops.
- Owner-scoped visibility into queued/running local jobs and graceful
  cancellation for uploaded-video processing.

### Partially implemented

- **Authentication:** login and protected endpoints use Supabase Auth. Account
  registration is not exposed in this application. The dashboard persists the
  session in browser storage, refreshes access tokens before expiry, and signs
  the user out locally if Supabase rejects the refresh token.
- **Processing manager:** video jobs run sequentially in a local in-process
  worker. The API exposes active queue visibility and uploaded-video
  cancellation, but jobs are not stored in a durable queue and do not survive a
  backend restart.
- **Multi-camera foundation:** users can register cameras and associate an
  uploaded-video session with one. Only one live camera stream can be processed
  at a time; simultaneous feeds are not supported.
- **Live camera processing:** configured camera sources can be started and
  stopped, and live counts, crossing events and recent congestion samples are
  shown in the dashboard. The annotated preview refreshes at up to about four
  frames per second; the full video and analytics are finalized after stopping.
- **Analytics:** comparisons and date/camera-filtered daily reports are
  available. Reports currently summarize session analytics; scheduled reports
  and location-level aggregation are not available.

### Not implemented yet

- WebSocket or push-based live updates (the dashboard currently polls).
- Independent start/stop controls and health monitoring for cameras.
- Simultaneous multi-camera feeds and camera-to-camera comparisons.
- Scheduled reports and location-level historical aggregation.
- Durable/scalable processing workers and deployment/containerisation.
- Traffic speed estimation, which remains outside the project scope.

---

## 7. Development Roadmap

Current development status:

| Phase | Description | Status |
|---|---|---|
| 1 | Computer vision pipeline | Completed |
| 2 | Vehicle counting and traffic analytics | Completed |
| 3 | Supabase PostgreSQL integration | Implemented for current workflows |
| 4 | FastAPI backend | Initial endpoints implemented |
| 5 | Processing manager | Partial: sequential local worker, queue visibility and graceful video cancellation |
| 6 | React web dashboard | Initial dashboard implemented |
| 7 | User authentication | Partial: Supabase login and protected API |
| 8 | Live camera processing | Partial: start/stop, live analytics and snapshot preview |
| 9 | Multi-camera support | Partial: camera CRUD, one live stream at a time |
| 10 | Cross-session history browsing | Implemented: owner-scoped API and dashboard page |
| 11 | Cross-session comparison | Implemented: up to four sessions with traffic and congestion summaries |
| 12 | Historical traffic reports | Implemented: date/camera filters, daily summaries and CSV export |
| 13 | Integration, testing and deployment | In progress |

---

## 8. Project Structure

The current repository is organized as follows:

```text
Traffic_Intelligence/
|-- backend/
|   |-- app/
|   |   |-- routers/              # Authentication, camera and processing APIs
|   |   |-- services/             # Processing manager and persistence
|   |   |-- auth.py
|   |   |-- models.py
|   |   |-- supabase_client.py
|   |   `-- main.py
|   `-- sql/                       # Supabase schema and migrations
|-- frontend/
|   |-- src/
|   |   |-- App.jsx
|   |   |-- main.jsx
|   |   `-- styles.css
|   |-- package.json
|   `-- vite.config.js
|-- src/
|   |-- detection/
|   |-- segmentation/
|   `-- tracking/
|       `-- automatic_vehicle_counter.py
|-- data/
|   |-- uploads/                   # Ignored local uploaded videos
|   |-- output/jobs/               # Ignored per-session artifacts
|   `-- videos/                    # Optional standalone input
|-- tests/                         # Python unittest suite
|-- .venv/                         # Local project Python environment
|-- .env                           # Local secrets; do not commit
|-- env_example.txt
|-- requirements.txt
`-- README.md
```

Model weights and video/output files are ignored by Git and need to be
available on the machine that runs the application.
## 9. Development Environment

Current development environment:

| Component | Configuration |
|---|---|
| Operating System | Windows |
| Programming Language | Python |
| Python Environment | Project-specific `.venv` |
| GPU | NVIDIA GeForce RTX 5070 12GB |
| Local CUDA Toolkit | 13.5 |
| Pinned PyTorch runtime | CUDA 13.2 wheel (`torch==2.14.1+cu132`) |
| Deep Learning Framework | PyTorch with CUDA support |
| IDE | Visual Studio Code / compatible editor |

The project uses its own virtual environment:

```text
Traffic_Intelligence/.venv
```

All Python dependencies should be installed within this environment.

---

## 10. Future Improvements

Potential future enhancements include:

- Improved tracking reliability under heavy occlusion.
- Better handling of curved roads and intersections.
- Camera-specific congestion threshold calibration.
- Traffic queue-length estimation.
- Traffic pattern analysis.
- Scheduled reports and location-level historical aggregation.
- Scalable processing workers.
- Automated camera health monitoring.

Vehicle speed estimation is intentionally excluded from the current project scope.

---

## 11. Project Vision

The ultimate objective is to develop a small-scale Intelligent Traffic Monitoring Platform that combines computer vision and software engineering.

Rather than simply detecting vehicles in a video, the system will provide a complete workflow:

1. Connect traffic cameras or upload videos.
2. Automatically identify roads and vehicles.
3. Track and count vehicles.
4. Analyse traffic flow and congestion.
5. Store traffic information in a database.
6. Present historical and real-time information through a web dashboard.
7. Manage multiple cameras through a centralised application.

The project is intended as a practical demonstration of AI/ML engineering, computer vision, backend development, database engineering and frontend application development.
