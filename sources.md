# Delever Vision — Data sources

[Project and demo](README.md) · [Team checklist](tasks.md)

## 1. Dilshod — Visitor tracking and heatmaps

| Source | Contents | Use |
| --- | --- | --- |
| [CAVIAR](https://groups.inf.ed.ac.uk/vision/DATASETS/CAVIAR/CAVIARDATA1/) · CC BY-SA | Shopping centre video with person IDs and bounding boxes | Test entry, exit, re-entry and movement heatmaps |
| [MICC People Counting](https://micc.unifi.it/resources/datasets/micc-people-counting/) | Flow, queue and group sequences | Check tracking through occlusions |
| [Café footage](https://drive.google.com/drive/folders/1yQQ03QTiPByaR2OxxSNZ-Scf-xsJaUfQ) | Counter and dining area from two angles | Check trajectories and cashier zones within a single view |

Use consented footage for the public demo. Check reuse terms for external clips and retain source credits.

```mermaid
flowchart TD
    A["Video recording"] --> B["YOLO person detection"]
    B --> C["ByteTrack tracking"]
    C --> D["Person coordinates and timestamps"]
    D --> E["Movement heatmap"]
    D --> F["Entrance and exit counts"]
    D --> G["Cashier zone visits"]
    D --> H["Visitor trajectories"]
```

## 2. Otabek — Table model training

**Start with Clean Table v4 on the Colab L4.** Its annotated images teach the detector three table states. Use a separate fixed-camera video to validate transitions and the 30-second alert.

### Labeled images

| Dataset · CC BY 4.0 | Contents | Use |
| --- | --- | --- |
| [Clean Table v4](https://universe.roboflow.com/rohith-vr9nb/clean-table/dataset/4) | 857 images, split 613 train / 182 validation / 62 test | Export in YOLO format. Train on `occupied`, `unoccupied_clean`, `unoccupied_dirty`. |
| [Restaurant FOH V1](https://universe.roboflow.com/fyp-0xnal/restaurant-foh-v1-knsgk) | 1,945 project images, including the three table states | Inspect a second dining environment. Check version size and remap class IDs before use. |
| [AI Smart Restaurant Surveillance](https://universe.roboflow.com/wassimas-workspace/ai-smart-restaurant-surveillance-veh3i-44wnt) | 2,996 images with staff, guests and tables | Inspect staff occlusion and guest confusion. An empty table may still be dirty. |
| [Table Cleanliness Detection](https://universe.roboflow.com/parth-more/table-cleanliness-detection) | 1,749 images with clean, dirty and food labels | Supplement difficult examples after checking label definitions. |

### Video sources

| Video | What it contains | Training use |
| --- | --- | --- |
| [Kehlsteinhaus dining room · direct WebM](https://upload.wikimedia.org/wikipedia/commons/1/1e/Kehlsteinhaus_restaurant_dining_room_%282026-09-25%29.webm) · [Source and credit](https://commons.wikimedia.org/wiki/File:Kehlsteinhaus_restaurant_dining_room_%282026-09-25%29.webm) | 19 seconds, moving camera, crowded indoor seating | Optional extra examples of partly hidden occupied tables. Label clear frames manually. Unsuitable for timing a cleaning cycle. |
| [Café angle 20 · 2 min](https://drive.google.com/file/d/1qJyeaHiM9OXyjXzQqbYBnpIlLUpeeZFw/view) · [Angle 18 · 4 min](https://drive.google.com/file/d/1EMac73deVPviO16a36p-f0YQxUl2zS7J/view) · [Folder](https://drive.google.com/drive/folders/1yQQ03QTiPByaR2OxxSNZ-Scf-xsJaUfQ) | Overlapping café views. Angle 20 shows more tables. Angle 18 includes the counter. | Candidate occupancy frames. Confirm permission before training or public use. Keep both angles in the same split. |
| [RestaurantTest.mp4](https://github.com/sarah-majdoub/SmartRestaurantService/blob/main/RestaurantTest.mp4) | 10 seconds, 720p, elevated camera | Short playback and zone check only. Watermarked, reuse terms unconfirmed. |

Credit the Kehlsteinhaus video to Jared Neaves (HistoryReviewerYT), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Link the original and describe any extracted or annotated frames. All three video sources above lack verified frame-by-frame table-state labels.

### Record the missing sequence

1. Fix a phone above two to four tables. With consenting volunteers, film a meal, a departure with dishes left for at least 40 seconds, and clearing. Repeat with a guest returning early, someone walking past and a table cleared before 30 seconds.
2. Keep whole recordings in separate splits. Sample training frames at about 1 fps, remove near-duplicates and label each visible table. Keep ambiguous views for testing the backend’s `unknown` logic.
3. Keep one continuous recording unseen until the weights are frozen. Hand-label state-change times and compare the service at 1× and 5×. Use original video timestamps.
4. Send Dilshod the [model handoff bundle](README.md#model-handoff). Save it outside the Colab runtime before disconnecting.
