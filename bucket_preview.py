# K230 CanMV：用 USB 摄像头验证黑色比赛物料桶能否从背景中找出。
import gc
import os
import time

from media.display import Display
from media.uvc import UVC


WIDTH = 640
HEIGHT = 480
BUCKET_THRESHOLD = (0, 22, -16, 16, -16, 20)
DEEP_BLACK_THRESHOLD = (0, 8, -16, 16, -16, 20)
MIN_PIXELS = 800
DEEP_BLACK_MIN_PIXELS = 2500
PREVIEW_INTERVAL_MS = 100
REPORT_INTERVAL_MS = 500


def bucket_candidates(img, threshold, min_pixels, min_density):
    candidates = []
    for blob in img.find_blobs([threshold], pixels_threshold=min_pixels):
        x, y, w, h = blob.rect()
        # 俯视近拍时桶底可以出画，其他边界仍用于排除赛道和背景。
        if x <= 0 or y <= 0 or x + w >= img.width():
            continue
        if not (40 <= w <= 240 and 28 <= h <= 220):
            continue
        density_limit = min_density - 0.05 if y + h >= img.height() else min_density
        if 0.65 <= w / h <= 2.8 and blob.pixels() / (w * h) >= density_limit:
            candidates.append(blob)
    return candidates


def find_bucket(img):
    candidates = bucket_candidates(img, BUCKET_THRESHOLD, MIN_PIXELS, 0.55)
    if not candidates:
        # 桶身与线材连成一片时，只复查较大的深黑区域。
        candidates = bucket_candidates(img, DEEP_BLACK_THRESHOLD, DEEP_BLACK_MIN_PIXELS, 0.43)
    return candidates[0] if len(candidates) == 1 else None, len(candidates)


def show_frame(jpeg, report):
    img = jpeg.to_rgb565()
    bucket, count = find_bucket(img)
    rect = None
    if bucket is not None:
        rect = bucket.rect()
        img.draw_rectangle(rect, color=(0, 255, 255), thickness=2)
    if report:
        print("BUCKET detected:", bucket is not None, "rect:", rect, "candidates:", count)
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
        print("黑桶识别测试，已启用深黑区域复查。请露出桶口。")
        last_preview = last_report = None
        while True:
            os.exitpoint()
            jpeg = UVC.snapshot(200)
            now = time.ticks_ms()
            if jpeg is not None and (
                last_preview is None or time.ticks_diff(now, last_preview) >= PREVIEW_INTERVAL_MS
            ):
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
