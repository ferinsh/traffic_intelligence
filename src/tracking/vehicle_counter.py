import cv2
import torch
from ultralytics import YOLO
from collections import defaultdict

# Configuration
VIDEO_PATH = "data/videos/traffic.mp4"
OUTPUT_PATH = "data/output/counted_traffic.mp4"

device = 0 if torch.cuda.is_available() else "cpu"

# Load model
model = YOLO("yolo26m.pt")

# Vehicle classes
vehicle_classes = [2, 3, 5, 7]

# Tracking
cap = cv2.VideoCapture(VIDEO_PATH)

fps = cap.get(cv2.CAP_PROP_FPS)
width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

# Output video
fourcc = cv2.VideoWriter_fourcc(*"mp4v")

out = cv2.VideoWriter(
    OUTPUT_PATH,
    fourcc,
    fps,
    (width, height)
)

# Counting line
LINE_Y = int(height * 0.75)

# Tracking data
vehicle_positions = {}
counted_ids = set()

counts = defaultdict(int)

while cap.isOpened():

    ret, frame = cap.read()

    if not ret:
        break

    results = model.track(
        frame,
        persist=True,
        tracker="bytetrack.yaml",
        device=device,
        classes=vehicle_classes,
        conf=0.25,
        imgsz=1280,
        verbose=False
    )

    result = results[0]

    # Draw counting line
    cv2.line(
        frame,
        (0, LINE_Y),
        (width, LINE_Y),
        (0, 255, 255),
        2
    )

    if result.boxes.id is not None:

        boxes = result.boxes

        ids = boxes.id.int().cpu().tolist()
        classes = boxes.cls.int().cpu().tolist()
        coordinates = boxes.xyxy.cpu().tolist()

        for track_id, class_id, box in zip(ids, classes, coordinates):

            x1, y1, x2, y2 = map(int, box)

            center_y = (y1 + y2) // 2

            class_name = model.names[class_id]

            # Draw bounding box
            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                f"{class_name} ID:{track_id}",
                (x1, y1 - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 255, 0),
                2
            )

            # Previous position
            previous_y = vehicle_positions.get(track_id)

            if previous_y is not None:

                crossed_line = (
                    previous_y < LINE_Y <= center_y
                    or previous_y > LINE_Y >= center_y
                )

                if crossed_line and track_id not in counted_ids:

                    counts[class_name] += 1
                    counted_ids.add(track_id)

                    print(f"Counted {class_name}: ID {track_id}")

            vehicle_positions[track_id] = center_y

    # Display counters
    y_offset = 40

    for vehicle, count in counts.items():

        cv2.putText(
            frame,
            f"{vehicle}: {count}",
            (20, y_offset),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2
        )

        y_offset += 35

    # Write frame
    out.write(frame)

cap.release()
out.release()

print("\nFinal Traffic Counts:")

for vehicle, count in counts.items():
    print(f"{vehicle}: {count}")

print("Saved:", OUTPUT_PATH)