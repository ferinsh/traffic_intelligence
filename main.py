import torch
from ultralytics import YOLO

# Check GPU
device = 0 if torch.cuda.is_available() else "cpu"

print("Using:", torch.cuda.get_device_name(0) if device == 0 else "CPU")

# Load YOLO model
model = YOLO("yolo26m.pt")

# COCO vehicle classes
vehicle_classes = [2, 3, 5, 7]

# Run inference
results = model.predict(
    source="data/traffic.jpg",
    device="0",
    conf=0.15,
    imgsz=1280,
    classes=vehicle_classes,
    save=True
)

# Display detected objects
for result in results:
    for box in result.boxes:
        class_id = int(box.cls[0])
        confidence = float(box.conf[0])

        x1, y1, x2, y2 = map(int, box.xyxy[0])

        print(
            f"Class: {model.names[class_id]:12} "
            f"Confidence: {confidence:.3f} "
            f"Bounding Box: {(x1, y1, x2, y2)}"
        )