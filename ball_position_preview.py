# 庐山派 K230：定位红、蓝、黑球，并在 CanMV 中预览检测结果。
import gc
import os
import time

from media.display import Display
from media.uvc import UVC


WIDTH = 640
HEIGHT = 480
# 依据目前照片设置。装车后按三个球实际出现的范围重新调整。
BALL_ROI = (0, 130, 640, 200)
THRESHOLDS = (
    ("RED", (25, 68, 41, 85, 32, 83)),
    ("BLUE", (18, 79, -22, 12, -64, -22)),
    ("BLACK", (0, 28, -15, 13, -16, 18)),
)
MIN_PIXELS = 150
REPORT_INTERVAL_MS = 500
# 独立运行时选择 RED、BLUE、BLACK，或用 None 查看原整球定位。
PREVIEW_COLOR = "RED"
# 三种球共用同一安置区，坐标基于 640×480。
AREA_ROI = (535, 265, 105, 110)
# 各颜色的像素门槛分别标定。
AREA_PRESENCE = {
    "RED": (AREA_ROI, 500),
    "BLUE": (AREA_ROI, 200),
    "BLACK": (AREA_ROI, 1000),
}
THRESHOLD_BY_COLOR = dict(THRESHOLDS)
CALIBRATION_MIN_PIXELS = 20


def is_ball_candidate(blob, roi):
    x, y, w, h = blob.rect()
    rx, ry, rw, rh = roi
    if x <= rx or y <= ry or x + w >= rx + rw or y + h >= ry + rh:
        return False
    if not (22 <= w <= 100 and 22 <= h <= 100):
        return False
    return 0.68 <= w / h <= 1.47 and 0.55 <= blob.pixels() / (w * h) <= 0.92


def locate_balls(img, roi):
    results = []
    for label, threshold in THRESHOLDS:
        candidates = []
        for blob in img.find_blobs([threshold], roi=roi, pixels_threshold=MIN_PIXELS):
            if is_ball_candidate(blob, roi):
                candidates.append(blob)
        # 同色候选不唯一时，坐标无效。
        target = candidates[0] if len(candidates) == 1 else None
        results.append((label, target, len(candidates)))
    return results


def show_area_patch(img, label, settings, calibration=False):
    roi, min_pixels = settings
    blobs = img.find_blobs([THRESHOLD_BY_COLOR[label]], roi=roi,
                           pixels_threshold=min(min_pixels, CALIBRATION_MIN_PIXELS)
                           if calibration else min_pixels)
    img.draw_rectangle(roi, color=(0, 255, 255))
    if blobs:
        patch = max(blobs, key=lambda blob: blob.pixels())
        pixels = patch.pixels()
        color = (255, 255, 255) if pixels >= min_pixels else (255, 255, 0)
        img.draw_rectangle(patch.rect(), color=color, thickness=2)
        return pixels
    return 0


def show_frame(jpeg, report):
    img = jpeg.to_rgb565()
    if PREVIEW_COLOR is not None:
        calibration = PREVIEW_COLOR in ("RED", "BLACK")
        settings = AREA_PRESENCE[PREVIEW_COLOR]
        pixels = show_area_patch(img, PREVIEW_COLOR, settings, calibration)
        if report:
            min_pixels = settings[1]
            print("AREA", PREVIEW_COLOR, "present:", pixels >= min_pixels, "pixels:", pixels)
            if calibration:
                print("标定预览，像素门槛:", min_pixels, "ROI:", settings[0])
        Display.show_image(img)
        return

    results = locate_balls(img, BALL_ROI)
    ref_x = img.width() // 2
    img.draw_rectangle(BALL_ROI, color=(0, 255, 255))

    for label, target, count in results:
        if target is None:
            if report:
                print(label, "detected:", False, "error_x:", None, "candidates:", count)
            continue

        rect = target.rect()
        cx, cy = target.cx(), target.cy()
        img.draw_rectangle(rect, color=(255, 255, 255), thickness=2)
        img.draw_cross(cx, cy, color=(255, 255, 255))
        img.draw_string_advanced(rect[0], max(0, rect[1] - 18), 16, label)
        if report:
            print(label, "detected:", True, "center:", (cx, cy), "error_x:", cx - ref_x)

    Display.show_image(img)


def main():
    connected, name = UVC.probe()
    if not connected:
        raise RuntimeError("未检测到 USB 摄像头")
    print("USB 摄像头:", name)

    mode = UVC.video_mode(WIDTH, HEIGHT, UVC.FOURCC_MJPEG, 30)
    selected, actual_mode = UVC.select_video_mode(mode)
    if not selected:
        raise RuntimeError("无法选择 640x480 MJPEG 模式")
    print("视频模式:", actual_mode)

    Display.init(Display.VIRT, width=WIDTH, height=HEIGHT, to_ide=True)
    try:
        if not UVC.start(cvt=False):
            raise RuntimeError("无法启动 USB 视频流")
        if PREVIEW_COLOR is not None:
            print("安置区在位测试，青框内检测目标颜色", PREVIEW_COLOR)
        else:
            print("球定位测试: RED / BLUE / BLACK")
        last_preview = None
        last_report = None
        while True:
            os.exitpoint()
            jpeg = UVC.snapshot(200)
            if jpeg is None:
                continue

            now = time.ticks_ms()
            if last_preview is None or time.ticks_diff(now, last_preview) >= 100:
                report = last_report is None or time.ticks_diff(now, last_report) >= REPORT_INTERVAL_MS
                show_frame(jpeg, report)
                last_preview = now
                if report:
                    last_report = now
            del jpeg
            gc.collect()
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    main()
