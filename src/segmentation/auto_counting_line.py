import cv2
import torch
import numpy as np

from pathlib import Path
from transformers import AutoImageProcessor, SegformerForSemanticSegmentation
from torch.nn.functional import interpolate


# --------------------------------
# Configuration
# --------------------------------

VIDEO_PATH = "data/videos/traffic.mp4"
OUTPUT_PATH = "data/output/automatic_counting_line.jpg"

MODEL_NAME = "nvidia/segformer-b2-finetuned-ade-512-512"

# Position along the road: 0.0 = one end, 1.0 = other end
LINE_POSITION = 0.65

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

print(f"Using device: {device}")

if device.type == "cuda":
    print(f"GPU: {torch.cuda.get_device_name(0)}")


# --------------------------------
# Load segmentation model
# --------------------------------

print("Loading segmentation model...")

processor = AutoImageProcessor.from_pretrained(MODEL_NAME)

model = SegformerForSemanticSegmentation.from_pretrained(
    MODEL_NAME
).to(device)

model.eval()

road_class_id = next(
    (
        class_id
        for class_id, label in model.config.id2label.items()
        if label.lower() == "road"
    ),
    None
)

if road_class_id is None:
    raise RuntimeError("Road class not found in model labels.")


# --------------------------------
# Read video frame
# --------------------------------

cap = cv2.VideoCapture(VIDEO_PATH)

if not cap.isOpened():
    raise RuntimeError(f"Could not open video: {VIDEO_PATH}")

ret, frame = cap.read()
cap.release()

if not ret:
    raise RuntimeError("Could not read video frame.")

height, width = frame.shape[:2]

rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


# --------------------------------
# Road segmentation
# --------------------------------

print("Segmenting road...")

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


# --------------------------------
# Clean segmentation mask
# --------------------------------

kernel = np.ones((9, 9), np.uint8)

road_mask = cv2.morphologyEx(
    road_mask,
    cv2.MORPH_CLOSE,
    kernel
)

# Keep the largest connected road region.
num_labels, labels, stats, centroids = (
    cv2.connectedComponentsWithStats(road_mask, 8)
)

if num_labels <= 1:
    raise RuntimeError("No road region detected.")

largest_label = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])

road_mask = (labels == largest_label).astype(np.uint8)

if np.count_nonzero(road_mask) < 100:
    raise RuntimeError("Detected road region is too small.")


# --------------------------------
# Extract road coordinates
# --------------------------------

ys, xs = np.where(road_mask == 1)

points = np.column_stack((xs, ys)).astype(np.float64)

if len(points) < 100:
    raise RuntimeError("Not enough road pixels for PCA.")


# --------------------------------
# PCA: estimate road orientation
# --------------------------------

mean, eigenvectors = cv2.PCACompute(
    points,
    mean=None
)

center = mean[0]

# First eigenvector = dominant road direction.
road_direction = eigenvectors[0]

# Perpendicular direction.
cross_direction = np.array([
    -road_direction[1],
    road_direction[0]
])

# Project road pixels onto the road direction.
relative_points = points - center

longitudinal = relative_points @ road_direction

minimum = np.percentile(longitudinal, 1)
maximum = np.percentile(longitudinal, 99)

road_length = maximum - minimum

if road_length < 20:
    raise RuntimeError("Road region is too short for line placement.")


# --------------------------------
# Find counting line position
# --------------------------------

target_position = (
    minimum + LINE_POSITION * road_length
)

target_point = (
    center + target_position * road_direction
)

# --------------------------------
# Extend counting line across frame
# --------------------------------

# The line passes through target_point and follows
# the perpendicular direction to the road.

dx, dy = cross_direction

intersections = []

# Intersections with left and right image boundaries.
if abs(dx) > 1e-8:
    for x in [0, width - 1]:
        t = (x - target_point[0]) / dx
        y = target_point[1] + t * dy

        if 0 <= y <= height - 1:
            intersections.append((x, y))

# Intersections with top and bottom image boundaries.
if abs(dy) > 1e-8:
    for y in [0, height - 1]:
        t = (y - target_point[1]) / dy
        x = target_point[0] + t * dx

        if 0 <= x <= width - 1:
            intersections.append((x, y))

# Remove duplicate intersections.
unique_intersections = []

for point in intersections:
    if not any(
        np.linalg.norm(np.array(point) - np.array(existing)) < 1
        for existing in unique_intersections
    ):
        unique_intersections.append(point)

if len(unique_intersections) < 2:
    raise RuntimeError("Could not extend counting line across frame.")

# Use the two furthest intersections.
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

# --------------------------------
# Visualize results
# --------------------------------

overlay = frame.copy()

# Highlight road.
overlay[road_mask == 1] = (0, 200, 0)

result = cv2.addWeighted(
    frame,
    0.65,
    overlay,
    0.35,
    0
)

# Draw counting line.
cv2.line(
    result,
    point_a,
    point_b,
    (0, 0, 255),
    5
)

# Draw endpoints.
cv2.circle(result, point_a, 8, (255, 0, 0), -1)
cv2.circle(result, point_b, 8, (255, 0, 0), -1)

cv2.putText(
    result,
    "AUTOMATIC COUNTING LINE",
    (30, 50),
    cv2.FONT_HERSHEY_SIMPLEX,
    0.8,
    (255, 255, 255),
    2
)

# --------------------------------
# Save and display
# --------------------------------

Path(OUTPUT_PATH).parent.mkdir(
    parents=True,
    exist_ok=True
)

cv2.imwrite(OUTPUT_PATH, result)

print("\nRoad analysis complete.")
print(f"Road direction: {road_direction}")
print(f"Counting line endpoints: {point_a}, {point_b}")
print(f"Saved to: {OUTPUT_PATH}")

cv2.imshow("Automatic Counting Line", result)

print("Press any key to close.")
cv2.waitKey(0)
cv2.destroyAllWindows()