# 用 USB 摄像头在 CanMV 预览中标出红、绿、蓝排爆物。
import gc
import os
import time

from media.display import Display
from media.uvc import UVC


# 根据两张实拍帧估计的 LAB 初值，按二维码排爆物编码 A 排列。
# 顺序为 L_min, L_max, A_min, A_max, B_min, B_max。
COLORS = (
    ("BLUE", (12, 48, 6, 42, -79, -31)),
    ("GREEN", (36, 76, -62, -30, 19, 55)),
    ("RED", (25, 57, 42, 80, 34, 75)),
)
MIN_PIXELS = 100
WIDTH = 640
HEIGHT = 480
# None 查看全部颜色。1 跟踪蓝色，2 跟踪绿色，3 跟踪红色。
TARGET_BOMB_CODE = 1
REPORT_INTERVAL_MS = 250
PREVIEW_INTERVAL_MS = 100
FPS_INTERVAL_MS = 1000


def process_frame(jpeg, target_color=None, show_preview=True):
    img = jpeg.to_rgb565()
    detections = []

    colors = COLORS if target_color is None else (target_color,)
    for label, threshold in colors:
        blobs = img.find_blobs([threshold], pixels_threshold=MIN_PIXELS)
        if target_color is not None and blobs:
            blobs = [max(blobs, key=lambda blob: blob.pixels())]
        for blob in blobs:
            detections.append((label, blob.rect(), blob.cx(), blob.cy()))

    if show_preview:
        # 先完成检测再画框，且只在需要推送预览的帧上绘图。
        for label, rect, cx, cy in detections:
            x, y, _, _ = rect
            img.draw_rectangle(rect, color=(255, 255, 255), thickness=2)
            img.draw_cross(cx, cy, color=(255, 255, 255))
            img.draw_string_advanced(x, max(0, y - 18), 16, label, color=(255, 255, 255))
        Display.show_image(img)

    if target_color is not None and detections:
        return detections[0][2] - img.width() // 2
    return None


def main():
    target_color = None
    if TARGET_BOMB_CODE is not None:
        if TARGET_BOMB_CODE not in (1, 2, 3):
            raise ValueError("TARGET_BOMB_CODE 只能是 None、1、2 或 3")
        target_color = COLORS[TARGET_BOMB_CODE - 1]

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

        if target_color is None:
            print("当前模式: 全色预览")
        else:
            print("当前模式: 单色跟踪", target_color[0], "任务码:", TARGET_BOMB_CODE)
        print("预览刷新间隔(ms):", PREVIEW_INTERVAL_MS)
        last_report = None
        last_preview = None
        fps_started = time.ticks_ms()
        processed_frames = 0
        while True:
            os.exitpoint()
            jpeg = UVC.snapshot()
            if jpeg is None:
                continue
            now = time.ticks_ms()
            show_preview = (
                last_preview is None
                or time.ticks_diff(now, last_preview) >= PREVIEW_INTERVAL_MS
            )
            error_x = process_frame(jpeg, target_color, show_preview)
            if show_preview:
                last_preview = now
            del jpeg
            gc.collect()

            processed_frames += 1
            now = time.ticks_ms()
            elapsed = time.ticks_diff(now, fps_started)
            if elapsed >= FPS_INTERVAL_MS:
                print("检测 FPS:", round(processed_frames * 1000 / elapsed, 1))
                fps_started = now
                processed_frames = 0

            if target_color is not None:
                if last_report is None or time.ticks_diff(now, last_report) >= REPORT_INTERVAL_MS:
                    print(target_color[0], "detected:", error_x is not None, "error_x:", error_x)
                    last_report = now
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    main()
