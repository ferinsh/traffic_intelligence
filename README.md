# Traffic Intelligence System

An AI-powered Traffic Intelligence Platform designed to detect, track, count and analyse vehicles from traffic videos and live camera feeds.

The project combines computer vision, machine learning, backend development, database management and frontend development to create a scalable traffic monitoring and analytics application.

The long-term goal is to build a platform capable of monitoring multiple traffic cameras, analysing traffic conditions and presenting actionable insights through an interactive web dashboard.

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
For a deployed frontend, set `VITE_API_BASE_URL` to the backend URL and
configure FastAPI CORS for that frontend origin. The dashboard stores the
Supabase access and refresh tokens in browser local storage, so a page reload
restores the session. It refreshes the access token about one minute before
expiry, retries a protected request once after a `401`, and clears the saved
session if renewal fails. Signing out clears the locally stored tokens.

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

## 4. Target System Architecture

The long-term architecture separates the computer vision engine, backend API,
database and frontend. The current implementation supports uploaded-video jobs
and one live camera stream through a local background worker. Dedicated workers
and WebSocket updates shown below are planned, not implemented.

```text
                  REACT FRONTEND
                        |
                  FASTAPI BACKEND
                        |
          +-------------+-------------+
          |             |             |
       AUTH API     CAMERA API    ANALYTICS API
          |             |             |
          +-------------+-------------+
                        |
                  SUPABASE
                 POSTGRESQL
                        |
               PROCESSING MANAGER
                        |
          +-------------+-------------+
          |             |             |
       CAMERA 1      CAMERA 2      CAMERA 3
          |             |             |
          +-------------+-------------+
                        |
               COMPUTER VISION ENGINE
                        |
                YOLO + SEGFORMER
                        |
                    BYTETRACK
                        |
                TRAFFIC ANALYTICS
                        |
                 DATABASE UPDATES
                        |
                   WEBSOCKETS
                        |
                  REACT DASHBOARD
```

The computer vision engine will operate independently of FastAPI.

Dedicated processing workers will handle video analysis, allowing the backend to manage requests without being blocked by computationally intensive video processing.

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

The intended project structure will evolve towards:

```text
Traffic_Intelligence/
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── database/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   └── main.py
│   │
│   └── requirements.txt
│
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── hooks/
│   │   ├── services/
│   │   └── App.jsx
│   │
│   └── package.json
│
├── src/
│   ├── detection/
│   ├── tracking/
│   ├── segmentation/
│   ├── analytics/
│   └── processing/
│
├── models/
│
├── data/
│   ├── videos/
│   └── output/
│
├── .env
├── .gitignore
├── README.md
└── requirements.txt
```

This is the target structure. The existing project will be refactored into it incrementally rather than recreated from scratch.

---

## 9. Development Environment

Current development environment:

| Component | Configuration |
|---|---|
| Operating System | Windows |
| Programming Language | Python |
| Python Environment | Project-specific `.venv` |
| GPU | NVIDIA GeForce RTX 5070 12GB |
| CUDA Toolkit | 13.5 |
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
- Historical traffic comparisons.
- Traffic pattern analysis.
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
