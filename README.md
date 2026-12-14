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
uploaded video belongs to one of the user's registered cameras. Video files
remain on the backend machine in this local-development stage; live camera
processing and Supabase Storage are later steps.

### 2.10 React Dashboard

The dashboard is in `frontend/` and uses the authenticated FastAPI endpoints
for login, camera management, video submission, status polling, analytics and
output downloads. The Vite development server proxies `/api` to the backend on
`127.0.0.1:8000`.

From the project root, install the frontend packages and start the dashboard:

```powershell
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run dev
```

Open the local address printed by Vite (normally `http://127.0.0.1:5173`).
For a deployed frontend, set `VITE_API_BASE_URL` to the backend URL and
configure FastAPI CORS for that frontend origin. The access token remains in
browser memory and is cleared when the page reloads or the user signs out.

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
| Python | Backend development |
| SQLAlchemy | Database ORM |
| JWT | Authentication tokens |
| Password hashing | Secure password storage |
| WebSockets | Real-time communication |

### Database

**Supabase PostgreSQL**

Used for persistent storage of:

- User accounts.
- Camera information.
- Processing sessions.
- Vehicle events.
- Traffic statistics.

### Frontend

| Technology | Purpose |
|---|---|
| React | Frontend application |
| Vite | Development and build tooling |
| Tailwind CSS | UI styling |
| Recharts | Analytics visualisation |

### Infrastructure and Deployment

| Technology | Purpose |
|---|---|
| Docker | Application containerisation |
| OpenCV | Live camera stream processing |
| Supabase | Managed PostgreSQL database |

---

## 4. Proposed System Architecture

The application will use a modular architecture separating the computer vision engine, backend API, database and frontend.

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

## 5. Database Design

The initial database will use PostgreSQL through Supabase.

### 5.1 Users

Stores application user information.

| Column | Description |
|---|---|
| id | Unique user identifier |
| username | Username |
| email | User email |
| password_hash | Hashed password |
| created_at | Account creation timestamp |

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

Stores individual video or camera processing sessions.

| Column | Description |
|---|---|
| id | Unique session identifier |
| camera_id | Associated camera |
| started_at | Processing start time |
| ended_at | Processing end time |
| status | Processing status |
| total_vehicles | Total vehicles counted |

### 5.4 Vehicle Events

Stores individual vehicle crossing events.

| Column | Description |
|---|---|
| id | Unique event identifier |
| session_id | Associated processing session |
| tracking_id | Vehicle tracking ID |
| vehicle_type | Vehicle category |
| confidence | Detection confidence |
| timestamp | Event timestamp |

### 5.5 Traffic Statistics

Stores traffic measurements over time.

| Column | Description |
|---|---|
| id | Unique statistics identifier |
| session_id | Associated processing session |
| timestamp | Measurement timestamp |
| visible_vehicles | Number of visible tracked vehicles |
| cars | Number of cars |
| motorcycles | Number of motorcycles |
| buses | Number of buses |
| trucks | Number of trucks |
| congestion_level | Estimated congestion category |

The schema will be refined during database implementation.

---

## 6. Planned Features

The following capabilities are part of the development roadmap.

### 6.1 Database Integration

- Connect the application to Supabase PostgreSQL.
- Create and manage database tables.
- Store vehicle events and traffic statistics.
- Associate processing sessions with cameras.
- Retrieve historical traffic information.

### 6.2 Backend API

**Technology: FastAPI**

Develop REST API endpoints for:

- User authentication.
- Camera registration and management.
- Video uploads.
- Processing job management.
- Traffic analytics retrieval.
- Historical traffic information.

### 6.3 Processing Manager

Create an independent processing manager responsible for:

- Starting and stopping processing jobs.
- Managing video-processing sessions.
- Assigning cameras to processing workers.
- Handling processing failures.
- Saving analytics to PostgreSQL.

### 6.4 Web Dashboard

**Technology: React, Vite, Tailwind CSS and Recharts**

The dashboard will provide:

- Processed traffic video.
- Vehicle counts.
- Vehicle category distribution.
- Traffic flow charts.
- Congestion levels over time.
- Historical traffic statistics.
- Camera status and management.
- Multiple-camera monitoring.

### 6.5 User Authentication

Implement secure user authentication.

Planned capabilities:

- User registration.
- User login.
- Password hashing.
- JWT-based authentication.
- Protected API endpoints.
- Protected dashboard routes.
- User session management.

### 6.6 Live Camera Processing

Extend the existing computer vision pipeline to process live video streams.

Planned capabilities:

- Webcam support.
- CCTV and RTSP stream support.
- Live vehicle detection.
- Live vehicle tracking.
- Continuous traffic counting.
- Live congestion analysis.
- Real-time dashboard updates.

### 6.7 Multi-Camera Support

Allow the platform to manage and process multiple cameras.

Planned capabilities:

- Register multiple cameras.
- Configure individual camera sources.
- Start and stop camera processing independently.
- Monitor camera connection status.
- Store camera-specific traffic statistics.
- Compare traffic conditions between cameras.
- Display multiple camera feeds.

---

## 7. Development Roadmap

Development will follow these phases:

| Phase | Description | Status |
|---|---|---|
| 1 | Computer vision pipeline | Completed |
| 2 | Vehicle counting and traffic analytics | Completed |
| 3 | Supabase PostgreSQL integration | Planned |
| 4 | FastAPI backend | Planned |
| 5 | Processing manager | Planned |
| 6 | React web dashboard | Planned |
| 7 | User authentication | Planned |
| 8 | Live camera processing | Planned |
| 9 | Multi-camera support | Planned |
| 10 | Integration, testing and deployment | Planned |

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
