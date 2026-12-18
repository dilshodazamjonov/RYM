"""Generate validated per-clip CameraConfig JSON files under configs/clips/."""

from __future__ import annotations

from pathlib import Path

from delever_vision.config import (
    CameraConfig,
    Resolution,
    SeatZone,
    StateMachineConfig,
    TableConfig,
)


def build_all_clip_configs() -> list[CameraConfig]:
    return [
        CameraConfig(
            camera_id="cam_clip01",
            clip_id="clip01_street_cafe_seated",
            video_path="data/clips/clip01_street_cafe_seated.mp4",
            split="dev",
            resolution=Resolution(width=1920, height=1080),
            fps_hint=23.976,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="terrace_front",
                    seat_count=2,
                    table_outline=[[0.63, 0.59], [0.86, 0.59], [0.86, 0.64], [0.63, 0.64]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_S1",
                            polygon=[[0.59, 0.28], [0.79, 0.28], [0.80, 0.96], [0.59, 0.96]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="terrace_mid",
                    seat_count=2,
                    table_outline=[[0.52, 0.58], [0.61, 0.58], [0.61, 0.63], [0.52, 0.63]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_S1",
                            polygon=[[0.50, 0.45], [0.62, 0.45], [0.62, 0.85], [0.50, 0.85]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T03",
                    zone="terrace_rear",
                    seat_count=2,
                    table_outline=[[0.35, 0.57], [0.49, 0.57], [0.49, 0.63], [0.35, 0.63]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T03_S1",
                            polygon=[[0.30, 0.45], [0.49, 0.45], [0.49, 0.85], [0.30, 0.85]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip02",
            clip_id="clip02_waiters_cleaning",
            video_path="data/clips/clip02_waiters_cleaning.mp4",
            split="eval",
            resolution=Resolution(width=2048, height=1080),
            fps_hint=25.0,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="center",
                    seat_count=4,
                    table_outline=[[0.26, 0.74], [0.48, 0.72], [0.70, 0.74], [0.68, 0.85], [0.27, 0.85]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_L",
                            polygon=[[0.06, 0.65], [0.30, 0.65], [0.30, 0.98], [0.06, 0.98]],
                        ),
                        SeatZone(
                            seat_id="T01_R",
                            polygon=[[0.58, 0.65], [0.80, 0.65], [0.80, 0.98], [0.58, 0.98]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="window",
                    seat_count=4,
                    table_outline=[[0.76, 0.59], [0.99, 0.59], [0.99, 0.68], [0.76, 0.66]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_L",
                            polygon=[[0.68, 0.55], [0.85, 0.55], [0.85, 0.92], [0.68, 0.92]],
                        ),
                        SeatZone(
                            seat_id="T02_R",
                            polygon=[[0.86, 0.50], [0.99, 0.50], [0.99, 0.92], [0.86, 0.92]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip03",
            clip_id="clip03_dining_room_guests",
            video_path="data/clips/clip03_dining_room_guests.mp4",
            split="dev",
            resolution=Resolution(width=1920, height=1080),
            fps_hint=24.0,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="counter_left",
                    seat_count=2,
                    table_outline=[[0.01, 0.57], [0.21, 0.60], [0.21, 0.68], [0.01, 0.64]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_S1",
                            polygon=[[0.01, 0.56], [0.22, 0.56], [0.22, 0.92], [0.01, 0.92]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="counter_mid",
                    seat_count=2,
                    table_outline=[[0.22, 0.60], [0.42, 0.64], [0.42, 0.72], [0.22, 0.68]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_S1",
                            polygon=[[0.19, 0.44], [0.40, 0.44], [0.40, 0.96], [0.19, 0.96]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T03",
                    zone="counter_front",
                    seat_count=2,
                    table_outline=[[0.42, 0.64], [0.62, 0.67], [0.59, 0.76], [0.40, 0.72]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T03_S1",
                            polygon=[[0.37, 0.65], [0.55, 0.65], [0.55, 0.98], [0.37, 0.98]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip04",
            clip_id="clip04_cafe_waitress_passing",
            video_path="data/clips/clip04_cafe_waitress_passing.mp4",
            split="eval",
            resolution=Resolution(width=3840, height=2160),
            fps_hint=24.0,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="foreground",
                    seat_count=4,
                    table_outline=[[0.33, 0.76], [0.79, 0.77], [0.78, 0.85], [0.34, 0.85]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_N",
                            polygon=[[0.34, 0.65], [0.55, 0.65], [0.55, 0.78], [0.34, 0.78]],
                        ),
                        SeatZone(
                            seat_id="T01_R",
                            polygon=[[0.58, 0.65], [0.80, 0.65], [0.80, 0.95], [0.58, 0.95]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="rear_center",
                    seat_count=2,
                    table_outline=[[0.52, 0.69], [0.60, 0.69], [0.60, 0.76], [0.52, 0.76]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_S1",
                            polygon=[[0.52, 0.60], [0.60, 0.60], [0.60, 0.75], [0.52, 0.75]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip05",
            clip_id="clip05_cafe_booths_couple",
            video_path="data/clips/clip05_cafe_booths_couple.mp4",
            split="dev",
            resolution=Resolution(width=1920, height=1080),
            fps_hint=29.97,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="window_front",
                    seat_count=2,
                    table_outline=[[0.58, 0.76], [0.99, 0.76], [0.99, 0.89], [0.58, 0.86]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_S1",
                            polygon=[[0.48, 0.68], [0.85, 0.68], [0.85, 0.98], [0.48, 0.98]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="window_booth",
                    seat_count=4,
                    table_outline=[[0.25, 0.66], [0.73, 0.66], [0.73, 0.77], [0.25, 0.74]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_L",
                            polygon=[[0.17, 0.36], [0.35, 0.36], [0.35, 0.72], [0.17, 0.72]],
                        ),
                        SeatZone(
                            seat_id="T02_R",
                            polygon=[[0.54, 0.33], [0.74, 0.33], [0.74, 0.74], [0.54, 0.74]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip06",
            clip_id="clip06_empty_patio_tables",
            video_path="data/clips/clip06_empty_patio_tables.mp4",
            split="dev",
            resolution=Resolution(width=1920, height=1080),
            fps_hint=30.0,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="patio_left_front",
                    seat_count=4,
                    table_outline=[[0.02, 0.78], [0.16, 0.67], [0.34, 0.67], [0.25, 0.80]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_S",
                            polygon=[[0.02, 0.72], [0.38, 0.72], [0.38, 0.99], [0.02, 0.99]],
                        ),
                        SeatZone(
                            seat_id="T01_N",
                            polygon=[[0.18, 0.58], [0.34, 0.58], [0.34, 0.70], [0.18, 0.70]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="patio_right_front",
                    seat_count=4,
                    table_outline=[[0.66, 0.67], [0.85, 0.67], [0.98, 0.80], [0.74, 0.82]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_S",
                            polygon=[[0.58, 0.68], [0.96, 0.68], [0.96, 0.99], [0.58, 0.99]],
                        ),
                        SeatZone(
                            seat_id="T02_N",
                            polygon=[[0.65, 0.56], [0.76, 0.56], [0.76, 0.69], [0.65, 0.69]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T03",
                    zone="patio_left_mid",
                    seat_count=4,
                    table_outline=[[0.22, 0.58], [0.44, 0.58], [0.44, 0.65], [0.22, 0.65]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T03_ALL",
                            polygon=[[0.18, 0.50], [0.45, 0.50], [0.45, 0.72], [0.18, 0.72]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T04",
                    zone="patio_right_mid",
                    seat_count=4,
                    table_outline=[[0.73, 0.59], [0.87, 0.59], [0.87, 0.66], [0.73, 0.66]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T04_ALL",
                            polygon=[[0.65, 0.50], [0.91, 0.50], [0.91, 0.70], [0.65, 0.70]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
        CameraConfig(
            camera_id="cam_clip07",
            clip_id="clip07_couple_leaving_glasses",
            video_path="data/clips/clip07_couple_leaving_glasses.mp4",
            split="eval",
            resolution=Resolution(width=2048, height=1080),
            fps_hint=25.0,
            sample_fps=2.0,
            tables=[
                TableConfig(
                    table_id="T01",
                    zone="window_center",
                    seat_count=2,
                    table_outline=[[0.27, 0.85], [0.55, 0.83], [0.66, 0.90], [0.38, 0.98]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T01_L",
                            polygon=[[0.24, 0.50], [0.44, 0.50], [0.44, 0.92], [0.24, 0.92]],
                        ),
                        SeatZone(
                            seat_id="T01_R",
                            polygon=[[0.52, 0.45], [0.85, 0.45], [0.85, 0.95], [0.52, 0.95]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T02",
                    zone="rear_left",
                    seat_count=2,
                    table_outline=[[0.12, 0.71], [0.31, 0.71], [0.31, 0.76], [0.12, 0.76]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T02_ALL",
                            polygon=[[0.11, 0.62], [0.32, 0.62], [0.32, 0.92], [0.11, 0.92]],
                        ),
                    ],
                ),
                TableConfig(
                    table_id="T03",
                    zone="rear_center",
                    seat_count=2,
                    table_outline=[[0.40, 0.74], [0.55, 0.74], [0.55, 0.82], [0.40, 0.82]],
                    seat_zones=[
                        SeatZone(
                            seat_id="T03_ALL",
                            polygon=[[0.38, 0.62], [0.57, 0.62], [0.57, 0.86], [0.38, 0.86]],
                        ),
                    ],
                ),
            ],
            thresholds=StateMachineConfig(),
        ),
    ]


def main() -> None:
    out_dir = Path("configs/clips")
    out_dir.mkdir(parents=True, exist_ok=True)
    configs = build_all_clip_configs()
    for cfg in configs:
        cfg.to_json_file(out_dir / f"{cfg.clip_id}.json")
    print(f"Wrote and validated {len(configs)} clip camera configs in {out_dir}.")


if __name__ == "__main__":
    main()
