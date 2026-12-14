import cv2
import torch
import numpy as np

from pathlib import Path
from transformers import AutoImageProcessor, SegformerForSemanticSegmentation
from torch.nn.functional import interpolate


# -----------------------------
# Configuration
# -----------------------------

VIDEO_PATH = "data/videos/traffic.mp4"
OUTPUT_PATH = "data/output/road_segmentation.jpg"

MODEL_NAME = "nvidia/segformer-b2-finetuned-ade-512-512"

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

print(f"Using device: {device}")

if device.type == "cuda":
    print(f"GPU: {torch.cuda.get_device_name(0)}")


# -----------------------------
# Load segmentation model
# -----------------------------

print("Loading segmentation model...")

processor = AutoImageProcessor.from_pretrained(MODEL_NAME)

model = SegformerForSemanticSegmentation.from_pretrained(
    MODEL_NAME
).to(device)

model.eval()

# Find the road class automatically.
road_class_id = next(
    (
        class_id
        for class_id, label in model.config.id2label.items()
        if label.lower() == "road"
    ),
    None
)

if road_class_id is None:
    raise RuntimeError(
        f"Road class not found. Available labels: {model.config.id2label}"
    )

print(f"Road class ID: {road_class_id}")


# -----------------------------
# Read video frame
# -----------------------------

cap = cv2.VideoCapture(VIDEO_PATH)

if not cap.isOpened():
    raise RuntimeError(f"Could not open video: {VIDEO_PATH}")

ret, frame = cap.read()
cap.release()

if not ret:
    raise RuntimeError("Could not read a frame from the video.")

height, width = frame.shape[:2]

# OpenCV uses BGR; the model expects RGB.
rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


# -----------------------------
# Run segmentation
# -----------------------------

print("Detecting road area...")

inputs = processor(
    images=rgb_frame,
    return_tensors="pt"
)

inputs = {
    key: value.to(device)
    for key, value in inputs.items()
}

with torch.inference_mode():
    outputs = model(**inputs)

# Resize model output to original frame dimensions.
logits = interpolate(
    outputs.logits,
    size=(height, width),
    mode="bilinear",
    align_corners=False
)

prediction = logits.argmax(dim=1)[0]

road_mask = (
    prediction == road_class_id
).cpu().numpy().astype(np.uint8)


# -----------------------------
# Create visualization
# -----------------------------

overlay = frame.copy()

# Highlight detected road pixels.
overlay[road_mask == 1] = (0, 200, 0)

# Blend original frame and segmentation overlay.
result = cv2.addWeighted(
    frame,
    0.6,
    overlay,
    0.4,
    0
)

# Display road coverage.
road_pixels = np.count_nonzero(road_mask)
total_pixels = height * width

coverage = (road_pixels / total_pixels) * 100

print(f"Road coverage: {coverage:.2f}%")

# Save output.
Path(OUTPUT_PATH).parent.mkdir(
    parents=True,
    exist_ok=True
)

cv2.imwrite(OUTPUT_PATH, result)

print(f"Saved result to: {OUTPUT_PATH}")

# Display result.
cv2.imshow("Road Segmentation", result)

print("Press any key to close the window.")
cv2.waitKey(0)
cv2.destroyAllWindows()