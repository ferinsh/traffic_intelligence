import cv2
import torch
import numpy as np

from pathlib import Path
from ultralytics import YOLO
from transformers import (
    AutoImageProcessor,
    SegformerForSemanticSegmentation
)
from torch.nn.functional import interpolate

import csv
import json
import os
import time
from collections import defaultdict


# ==========================================
# CONFIGURATION
# ==========================================

VIDEO_PATH = os.getenv("TRAFFIC_VIDEO_PATH", "data/videos/traffic.mp4")
VIDEO_SOURCE = int(VIDEO_PATH) if VIDEO_PATH.isdecimal() else VIDEO_PATH
STOP_FILE_PATH = os.getenv("TRAFFIC_STOP_FILE")
PROGRESS_PATH = os.getenv("TRAFFIC_PROGRESS_PATH")
LIVE_FRAME_PATH = os.getenv("TRAFFIC_LIVE_FRAME_PATH")
OUTPUT_PATH = os.getenv(
    "TRAFFIC_OUTPUT_PATH", "data/output/automatic_counted_traffic.mp4"
)

SEGMENTATION_MODEL = "nvidia/segformer-b2-finetuned-ade-512-512"
DETECTION_MODEL = "yolo26m.pt"

VEHICLE_CLASSES = [2, 3, 5, 7]

LINE_POSITION = 0.65

CONFIDENCE = 0.25
IMAGE_SIZE = 1280

FLOW_CSV_PATH = os.getenv("TRAFFIC_FLOW_CSV_PATH", "data/output/traffic_flow.csv")
EVENTS_CSV_PATH = os.getenv(
    "TRAFFIC_EVENTS_CSV_PATH", "data/output/vehicle_events.csv"
)

CONGESTION_CSV_PATH = os.getenv(
    "TRAFFIC_CONGESTION_CSV_PATH", "data/output/congestion_analysis.csv"
)

# Initial thresholds — we'll calibrate these using actual footage.
LOW_TRAFFIC_MAX = 5
MODERATE_TRAFFIC_MAX = 15

device = 0 if torch.cuda.is_available() else "cpu"

print("Using:", torch.cuda.get_device_name(0) if device == 0 else "CPU")


# ==========================================
# LOAD ROAD SEGMENTATION MODEL
# ==========================================

print("\nLoading road segmentation model...")

processor = AutoImageProcessor.from_pretrained(
    SEGMENTATION_MODEL
)

segmentation_model = SegformerForSemanticSegmentation.from_pretrained(
    SEGMENTATION_MODEL
).to("cuda" if device == 0 else "cpu")

segmentation_model.eval()

road_class_id = next(
    (
        class_id
        for class_id, label in segmentation_model.config.id2label.items()
        if label.lower() == "road"
    ),
    None
)

if road_class_id is None:
    raise RuntimeError("Road class not found.")


# ==========================================
# LOAD VIDEO AND READ FIRST FRAME
# ==========================================

cap = cv2.VideoCapture(VIDEO_SOURCE)

if not cap.isOpened():
    raise RuntimeError("Could not open input video.")

ret, first_frame = cap.read()

if not ret:
    raise RuntimeError("Could not read first video frame.")

height, width = first_frame.shape[:2]

initial_frames = [first_frame]
if STOP_FILE_PATH:
    # Live streams can deliver a stale/blank first frame while the camera settles.
    for _ in range(4):
        sample_ok, sample_frame = cap.read()
        if sample_ok:
            initial_frames.append(sample_frame)

cap.release()


# ==========================================
# DETECT ROAD
# ==========================================

print("\nDetecting road...")

best_frame = None
best_road_mask = None
best_road_area = 0
segmentation_device = next(segmentation_model.parameters()).device
kernel = np.ones((9, 9), np.uint8)

for candidate_frame in initial_frames:
    candidate_height, candidate_width = candidate_frame.shape[:2]
    rgb_frame = cv2.cvtColor(candidate_frame, cv2.COLOR_BGR2RGB)
    inputs = processor(images=rgb_frame, return_tensors="pt")
    inputs = {key: value.to(segmentation_device) for key, value in inputs.items()}

    with torch.inference_mode():
        outputs = segmentation_model(**inputs)

    logits = interpolate(
        outputs.logits,
        size=(candidate_height, candidate_width),
        mode="bilinear",
        align_corners=False,
    )
    prediction = logits.argmax(dim=1)[0]
    candidate_road_mask = (prediction == road_class_id).cpu().numpy().astype(np.uint8)
    candidate_road_mask = cv2.morphologyEx(
        candidate_road_mask,
        cv2.MORPH_CLOSE,
        kernel,
    )

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
        candidate_road_mask,
        connectivity=8,
    )
    if num_labels <= 1:
        continue

    largest_label = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
    candidate_road_mask = (labels == largest_label).astype(np.uint8)
    candidate_road_area = int(np.count_nonzero(candidate_road_mask))
    if candidate_road_area > best_road_area:
        best_frame = candidate_frame
        best_road_mask = candidate_road_mask
        best_road_area = candidate_road_area

if best_frame is None or best_road_area < 100:
    if STOP_FILE_PATH:
        raise RuntimeError(
            f"No road detected in {len(initial_frames)} initial camera frames "
            f"({width}x{height}). Confirm the stream shows a clear view of a road."
        )
    raise RuntimeError("No road detected.")

first_frame = best_frame
height, width = first_frame.shape[:2]
road_mask = best_road_mask

ys, xs = np.where(road_mask == 1)

points = np.column_stack(
    (xs, ys)
).astype(np.float64)

if len(points) < 100:
    raise RuntimeError("Insufficient road pixels.")


# ==========================================
# PCA ROAD ORIENTATION
# ==========================================

print("Calculating road orientation...")

mean, eigenvectors = cv2.PCACompute(
    points,
    mean=None
)

road_center = mean[0]

road_direction = eigenvectors[0]

# Direction perpendicular to the road.
cross_direction = np.array([
    -road_direction[1],
    road_direction[0]
])

relative_points = points - road_center

longitudinal = (
    relative_points @ road_direction
)

minimum = np.percentile(longitudinal, 1)
maximum = np.percentile(longitudinal, 99)

road_length = maximum - minimum

if road_length < 20:
    raise RuntimeError("Road region is too small.")

target_position = (
    minimum + LINE_POSITION * road_length
)

target_point = (
    road_center + target_position * road_direction
)


# ==========================================
# CALCULATE FULL-FRAME COUNTING LINE
# ==========================================

print("Calculating counting line...")

dx, dy = cross_direction

intersections = []

if abs(dx) > 1e-8:
    for x in [0, width - 1]:
        t = (x - target_point[0]) / dx
        y = target_point[1] + t * dy

        if 0 <= y <= height - 1:
            intersections.append((x, y))

if abs(dy) > 1e-8:
    for y in [0, height - 1]:
        t = (y - target_point[1]) / dy
        x = target_point[0] + t * dx

        if 0 <= x <= width - 1:
            intersections.append((x, y))

unique_intersections = []

for point in intersections:
    if not any(
        np.linalg.norm(
            np.array(point) - np.array(existing)
        ) < 1
        for existing in unique_intersections
    ):
        unique_intersections.append(point)

if len(unique_intersections) < 2:
    raise RuntimeError("Could not calculate full-frame line.")

pairs = [
    (a, b)
    for i, a in enumerate(unique_intersections)
    for b in unique_intersections[i + 1:]
]

point_a, point_b = max(
    pairs,
    key=lambda pair: np.linalg.norm(
        np.array(pair[0]) - np.array(pair[1])
    )
)

point_a = tuple(np.round(point_a).astype(int))
point_b = tuple(np.round(point_b).astype(int))

print("Counting line:", point_a, point_b)


# ==========================================
# LOAD YOLO MODEL
# ==========================================

print("\nLoading vehicle detection model...")

model = YOLO(DETECTION_MODEL)


# ==========================================
# PREPARE OUTPUT VIDEO
# ==========================================

cap = cv2.VideoCapture(VIDEO_SOURCE)

fps = cap.get(cv2.CAP_PROP_FPS)

if fps <= 0:
    fps = 30

Path(OUTPUT_PATH).parent.mkdir(
    parents=True,
    exist_ok=True
)

fourcc = cv2.VideoWriter_fourcc(*"mp4v")

writer = cv2.VideoWriter(
    OUTPUT_PATH,
    fourcc,
    fps,
    (width, height)
)

if not writer.isOpened():
    raise RuntimeError("Could not create output video.")


# ==========================================
# VEHICLE COUNTING AND ANALYTICS
# ==========================================

vehicle_positions = {}
counted_ids = set()

total_count = 0

congestion_records = []
last_sampled_second = -1

counts = {
    "car": 0,
    "motorcycle": 0,
    "bus": 0,
    "truck": 0
}

# Number of vehicles crossing in each video minute.
minute_counts = defaultdict(int)

# Vehicle counts by type and minute.
minute_class_counts = defaultdict(
    lambda: defaultdict(int)
)

# Individual crossing records.
vehicle_events = []

# ==========================================
# SIGNED DISTANCE FUNCTION
# ==========================================

def signed_distance(point, line_start, line_end):

    x, y = point

    x1, y1 = line_start
    x2, y2 = line_end

    dx = x2 - x1
    dy = y2 - y1

    return (
        dx * (y - y1) - dy * (x - x1)
    ) / np.sqrt(dx ** 2 + dy ** 2)

# ===========================================
# CLASSIFY CONGESTION FUNCTION
# ===========================================

def classify_congestion(vehicle_count):

    if vehicle_count <= LOW_TRAFFIC_MAX:
        return "Low"

    elif vehicle_count <= MODERATE_TRAFFIC_MAX:
        return "Moderate"

    else:
        return "High"


def write_live_progress(video_second, visible_vehicle_count, congestion_level):
    if not PROGRESS_PATH:
        return

    traffic_statistics = []
    first_minute = max(0, video_second // 60 - 59)
    for minute in range(first_minute, video_second // 60 + 1):
        class_counts = minute_class_counts[minute]
        traffic_statistics.append({
            "video_time_seconds": minute * 60,
            "visible_vehicles": 0,
            "cars": class_counts["car"],
            "motorcycles": class_counts["motorcycle"],
            "buses": class_counts["bus"],
            "trucks": class_counts["truck"],
            "congestion_level": None,
        })

    traffic_statistics.extend(congestion_records[-300:])
    recent_events = [
        {
            "id": f"{event['track_id']}-{event['video_time_seconds']}",
            "tracking_id": event["track_id"],
            "vehicle_type": event["vehicle_type"],
            "confidence": event["confidence"],
            "video_time_seconds": event["video_time_seconds"],
        }
        for event in vehicle_events[-50:]
    ]
    progress = {
        "video_time_seconds": video_second,
        "total_vehicles": total_count,
        "vehicle_counts": counts,
        "visible_vehicles": visible_vehicle_count,
        "congestion_level": congestion_level,
        "high_congestion_samples": sum(
            row["congestion_level"] == "High" for row in congestion_records
        ),
        "vehicle_events": recent_events,
        "traffic_statistics": traffic_statistics,
    }
    progress_path = Path(PROGRESS_PATH)
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = progress_path.with_name(f"{progress_path.name}.tmp")
    temporary_path.write_text(json.dumps(progress), encoding="utf-8")
    temporary_path.replace(progress_path)


def write_live_frame(frame):
    if not LIVE_FRAME_PATH:
        return

    height, width = frame.shape[:2]
    scale = min(1.0, 1280 / max(height, width))
    if scale < 1.0:
        frame = cv2.resize(
            frame,
            (int(width * scale), int(height * scale)),
            interpolation=cv2.INTER_AREA,
        )

    success, encoded = cv2.imencode(
        ".jpg",
        frame,
        [cv2.IMWRITE_JPEG_QUALITY, 75],
    )
    if not success:
        return

    frame_path = Path(LIVE_FRAME_PATH)
    frame_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = frame_path.with_name(f"{frame_path.name}.tmp")
    temporary_path.write_bytes(encoded.tobytes())
    for attempt in range(5):
        try:
            temporary_path.replace(frame_path)
            return
        except PermissionError:
            if attempt < 4:
                time.sleep(0.02)

# ==========================================
# PROCESS VIDEO
# ==========================================

print("\nStarting vehicle tracking and counting...")

frame_number = 0
last_progress_second = -1
visible_vehicle_count = 0
congestion_level = "Low"

while True:

    if STOP_FILE_PATH and frame_number > 0 and Path(STOP_FILE_PATH).is_file():
        print("Processing stop requested.")
        break

    ret, frame = cap.read()

    if not ret:
        break

    frame_number += 1

    results = model.track(
        frame,
        persist=True,
        tracker="bytetrack.yaml",
        device=device,
        classes=VEHICLE_CLASSES,
        conf=CONFIDENCE,
        imgsz=IMAGE_SIZE,
        verbose=False
    )

    # ==========================================
    # CONGESTION ANALYSIS
    # ==========================================

    current_second = int(frame_number / fps)

    # Sample once per second.
    if current_second != last_sampled_second:

        result = results[0]

        visible_vehicle_count = 0

        if result.boxes is not None and result.boxes.id is not None:
            visible_vehicle_count = len(result.boxes.id)

        congestion_level = classify_congestion(
            visible_vehicle_count
        )

        # SAVE THE SAMPLE
        congestion_records.append({
            "video_time_seconds": current_second,
            "visible_vehicles": visible_vehicle_count,
            "congestion_level": congestion_level
        })

        last_sampled_second = current_second

        print(
            f"Time: {current_second}s | "
            f"Visible vehicles: {visible_vehicle_count} | "
            f"Congestion: {congestion_level}"
        )

    result = results[0]

    # Draw full-frame counting line.
    cv2.line(
        frame,
        point_a,
        point_b,
        (0, 0, 255),
        4
    )

    if result.boxes is not None and result.boxes.id is not None:

        boxes = result.boxes

        track_ids = boxes.id.int().cpu().tolist()
        class_ids = boxes.cls.int().cpu().tolist()
        confidences = boxes.conf.cpu().tolist()
        coordinates = boxes.xyxy.cpu().numpy()

        for track_id, class_id, confidence, box in zip(
            track_ids,
            class_ids,
            confidences,
            coordinates
        ):

            x1, y1, x2, y2 = map(int, box)

            center_x = (x1 + x2) // 2
            center_y = (y1 + y2) // 2

            center = (center_x, center_y)

            class_name = model.names[class_id]

            current_distance = signed_distance(
                center,
                point_a,
                point_b
            )

            previous_distance = vehicle_positions.get(
                track_id
            )

            # Check whether the vehicle crossed the line.
            if previous_distance is not None:

                crossed_line = (
                    (previous_distance < 0 and current_distance >= 0)
                    or
                    (previous_distance > 0 and current_distance <= 0)
                )

                if crossed_line and track_id not in counted_ids:
                    counted_ids.add(track_id)

                    total_count += 1

                    if class_name in counts:
                        counts[class_name] += 1

                    # Calculate video timestamp.
                    video_time = frame_number / fps

                    # Determine which minute this crossing belongs to.
                    minute = int(video_time // 60)

                    # Update traffic flow statistics.
                    minute_counts[minute] += 1
                    minute_class_counts[minute][class_name] += 1

                    # Save individual vehicle event.
                    vehicle_events.append({
                        "track_id": track_id,
                        "vehicle_type": class_name,
                        "confidence": round(confidence, 3),
                        "video_time_seconds": round(video_time, 2),
                        "minute": minute + 1
                    })

                    print(
                        f"Vehicle {track_id} crossed | "
                        f"Type: {class_name} | "
                        f"Time: {video_time:.2f}s | "
                        f"Total: {total_count}"
                    )

            vehicle_positions[track_id] = current_distance

            # Draw vehicle bounding box.
            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            # Draw tracking ID.
            label = f"ID {track_id} | {class_name}"

            cv2.putText(
                frame,
                label,
                (x1, max(y1 - 10, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (255, 255, 255),
                2
            )

            cv2.circle(
                frame,
                center,
                4,
                (255, 0, 0),
                -1
            )

    # Display total count.
    cv2.rectangle(
        frame,
        (10, 10),
        (280, 160),
        (0, 0, 0),
        -1
    )

    cv2.putText(
        frame,
        f"Total Vehicles: {total_count}",
        (20, 40),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (255, 255, 255),
        2
    )

    y_offset = 75

    for vehicle_type, count in counts.items():

        cv2.putText(
            frame,
            f"{vehicle_type}: {count}",
            (20, y_offset),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            1
        )

        y_offset += 22

    writer.write(frame)

    if LIVE_FRAME_PATH and frame_number % max(1, int(fps / 5)) == 0:
        write_live_frame(frame)

    if current_second != last_progress_second:
        write_live_progress(
            current_second,
            visible_vehicle_count,
            congestion_level,
        )
        last_progress_second = current_second

    if frame_number % 100 == 0:
        print(f"Processed {frame_number} frames.")


# ==========================================
# CLEANUP
# ==========================================

cap.release()
writer.release()

# ==========================================
# EXPORT TRAFFIC ANALYTICS
# ==========================================

print("\nExporting traffic analytics...")

# Export individual vehicle events.
with open(
    EVENTS_CSV_PATH,
    "w",
    newline="",
    encoding="utf-8"
) as file:

    fieldnames = [
        "track_id",
        "vehicle_type",
        "confidence",
        "video_time_seconds",
        "minute"
    ]

    writer_csv = csv.DictWriter(
        file,
        fieldnames=fieldnames
    )

    writer_csv.writeheader()
    writer_csv.writerows(vehicle_events)


# Export per-minute traffic statistics.
total_minutes = int(np.ceil(frame_number / fps / 60))

with open(
    FLOW_CSV_PATH,
    "w",
    newline="",
    encoding="utf-8"
) as file:

    fieldnames = [
        "minute",
        "cars",
        "motorcycles",
        "buses",
        "trucks",
        "total_vehicles"
    ]

    writer_csv = csv.DictWriter(
        file,
        fieldnames=fieldnames
    )

    writer_csv.writeheader()

    for minute in range(total_minutes):

        class_counts = minute_class_counts[minute]

        row = {
            "minute": minute + 1,
            "cars": class_counts["car"],
            "motorcycles": class_counts["motorcycle"],
            "buses": class_counts["bus"],
            "trucks": class_counts["truck"],
            "total_vehicles": minute_counts[minute]
        }

        writer_csv.writerow(row)

# Export congestion analysis.
with open(
    CONGESTION_CSV_PATH,
    "w",
    newline="",
    encoding="utf-8"
) as file:

    fieldnames = [
        "video_time_seconds",
        "visible_vehicles",
        "congestion_level"
    ]

    writer_csv = csv.DictWriter(
        file,
        fieldnames=fieldnames
    )

    writer_csv.writeheader()
    writer_csv.writerows(congestion_records)

print(f"Congestion analysis: {CONGESTION_CSV_PATH}")


print("Analytics exported successfully!")
print(f"Traffic flow: {FLOW_CSV_PATH}")
print(f"Vehicle events: {EVENTS_CSV_PATH}")

cv2.destroyAllWindows()

print("\n================================")
print("TRAFFIC ANALYSIS COMPLETE")
print("================================")

print("Total vehicles:", total_count)

for vehicle_type, count in counts.items():
    print(f"{vehicle_type}: {count}")

print("\nOutput saved to:", OUTPUT_PATH)
