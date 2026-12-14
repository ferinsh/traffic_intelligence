import torch
from ultralytics import YOLO

# Check GPU
device = 0 if torch.cuda.is_available() else "cpu"

print("Using:", torch.cuda.get_device_name(0) if device == 0 else "CPU")

# Load YOLO model
model = YOLO("yolo26m.pt")

# COCO vehicle classes
vehicle_classes = [2, 3, 5, 7]

# Run tracking
results = model.track(
    source="data/videos/traffic.mp4",
    tracker="bytetrack.yaml",
    device=device,
    conf=0.25,
    imgsz=1280,
    classes=vehicle_classes,
    persist=True,
    save=True,
    verbose=False
)

# Display tracking results
for result in results:

    if result.boxes is None or result.boxes.id is None:
        continue

    boxes = result.boxes

    track_ids = boxes.id.int().cpu().tolist()
    class_ids = boxes.cls.int().cpu().tolist()
    confidences = boxes.conf.cpu().tolist()

    for track_id, class_id, confidence in zip(
        track_ids, class_ids, confidences
    ):

        class_name = model.names[class_id]

        print(
            f"Vehicle ID: {track_id:4} | "
            f"Type: {class_name:12} | "
            f"Confidence: {confidence:.2f}"
        )

print("Tracking completed!")