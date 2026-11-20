# K230：用同一个 USB 视频流读取任务码并定位指定排爆物。
import gc
import os
import sys
import time

from media.display import Display
from media.uvc import UVC

sys.path.insert(0, "/sdcard/code")
from qr_task import parse_qr


# 沿用排爆物板测阈值，键为任务码第一项 A。
BOMB_COLORS = {
    1: ("BLUE", (12, 48, 6, 42, -79, -31)),
    2: ("GREEN", (36, 76, -62, -30, 19, 55)),
    3: ("RED", (25, 57, 42, 80, 34, 75)),
}
WIDTH = 640
HEIGHT = 480
MIN_PIXELS = 100
PREVIEW_INTERVAL_MS = 100
REPORT_INTERVAL_MS = 250


def track_bomb(img, threshold, preview):
    blobs = img.find_blobs([threshold], pixels_threshold=MIN_PIXELS)
    if not blobs:
        return None, None, None

    target = max(blobs, key=lambda blob: blob.pixels())
    cx, cy = target.cx(), target.cy()
    if preview:
        img.draw_rectangle(target.rect(), color=(255, 255, 255), thickness=2)
        img.draw_cross(cx, cy, color=(255, 255, 255))
    return cx, cy, cx - img.width() // 2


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
        print("请对准现场任务二维码")
        target_color = None
        last_payload = None
        last_preview = None
        last_report = None

        while True:
            os.exitpoint()
            jpeg = UVC.snapshot(200)
            now = time.ticks_ms()
            report = last_report is None or time.ticks_diff(now, last_report) >= REPORT_INTERVAL_MS
            if jpeg is None:
                if target_color is not None and report:
                    print(target_color[0], "detected: False cx: None cy: None error_x: None")
                    last_report = now
                continue

            img = jpeg.to_rgb565()
            preview = last_preview is None or time.ticks_diff(now, last_preview) >= PREVIEW_INTERVAL_MS

            if target_color is None:
                for code in img.find_qrcodes():
                    payload = code.payload()
                    if payload == last_payload:
                        continue
                    last_payload = payload
                    print("扫码原文:", repr(payload))
                    task = parse_qr(payload)
                    if task is not None:
                        target_color = BOMB_COLORS[task[0]]
                        print("任务编码:", task, "跟踪颜色:", target_color[0])
                        break

            if target_color is not None:
                label, threshold = target_color
                cx, cy, error_x = track_bomb(img, threshold, preview)
                if report:
                    print(label, "detected:", cx is not None,
                          "cx:", cx, "cy:", cy, "error_x:", error_x)
                    last_report = now

            if preview:
                Display.show_image(img)
                last_preview = now
            del img, jpeg
            gc.collect()
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    main()
