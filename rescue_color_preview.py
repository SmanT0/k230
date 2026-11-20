# 庐山派 K230：用 USB 摄像头查看转盘上的绿、浅蓝、深蓝救援物。
import gc
import os
import time

from media.display import Display
from media.uvc import UVC


# 由五张转盘静止图取样估计的 LAB 初值。
COLORS = (
    ("GREEN", (39, 75, -61, -30, 8, 42)),
    ("LIGHT BLUE", (48, 81, -18, 12, -67, -35)),
    ("DARK BLUE", (17, 57, 13, 51, -86, -47)),
)
MIN_PIXELS = 150
WIDTH = 640
HEIGHT = 480
PREVIEW_INTERVAL_MS = 100
TARGET_COLOR = "DARK BLUE"
STOP_HOLD_MS = 800
STOP_SPAN_PX = 4
MIN_STABLE_FRAMES = 6
MAX_FRAME_GAP_MS = 250


class StopCheck:
    def __init__(self, target_color=TARGET_COLOR):
        self.target_color = target_color
        self.last_frame = None
        self.bounds = {}

    def update(self, centers, now):
        # 指定物料和至少一个参照物料都要有唯一的色块。
        if self.target_color not in centers or len(centers) < 2:
            self.bounds = {}
            self.last_frame = None
            return "TARGET_LOST" if self.target_color not in centers else "INSUFFICIENT_TRACKS"

        restart = (
            self.last_frame is None
            or time.ticks_diff(now, self.last_frame) > MAX_FRAME_GAP_MS
            or len(self.bounds) != len(centers)
            or any(label not in self.bounds for label in centers)
        )
        self.last_frame = now

        bounds = {}
        if not restart:
            for label, (x, y) in centers.items():
                x_min, x_max, y_min, y_max = self.bounds[label]
                limits = min(x_min, x), max(x_max, x), min(y_min, y), max(y_max, y)
                bounds[label] = limits
                if limits[1] - limits[0] > STOP_SPAN_PX or limits[3] - limits[2] > STOP_SPAN_PX:
                    restart = True
                    break

        if restart:
            self.bounds = {label: (x, x, y, y) for label, (x, y) in centers.items()}
            self.stable_since = now
            self.stable_frames = 1
        else:
            self.bounds = bounds
            self.stable_frames += 1

        if (self.stable_frames >= MIN_STABLE_FRAMES
                and time.ticks_diff(now, self.stable_since) >= STOP_HOLD_MS):
            return "STOPPED"
        return "CHECKING"


def show_detections(jpeg, stop_check, now):
    img = jpeg.to_rgb565()
    detections = []
    centers = {}
    for label, threshold in COLORS:
        blobs = img.find_blobs([threshold], pixels_threshold=MIN_PIXELS)
        for blob in blobs:
            detections.append((label, blob.rect(), blob.cx(), blob.cy()))
        if len(blobs) == 1:
            centers[label] = (blobs[0].cx(), blobs[0].cy())

    state = stop_check.update(centers, now)

    # 绘制前先找完所有色块，防止标注干扰颜色检测。
    for label, rect, cx, cy in detections:
        x, y, _, _ = rect
        img.draw_rectangle(rect, color=(255, 255, 255), thickness=2)
        img.draw_cross(cx, cy, color=(255, 255, 255))
        img.draw_string_advanced(x, max(0, y - 18), 16, label, color=(255, 255, 255))
    Display.show_image(img)
    return state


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
        print("救援物颜色测试: GREEN / LIGHT BLUE / DARK BLUE")
        print("停稳测试目标:", TARGET_COLOR)

        last_preview = None
        last_state = None
        stop_check = StopCheck()
        while True:
            os.exitpoint()
            jpeg = UVC.snapshot(200)
            if jpeg is None:
                if (stop_check.last_frame is not None
                        and time.ticks_diff(time.ticks_ms(), stop_check.last_frame) > MAX_FRAME_GAP_MS):
                    stop_check.update({}, time.ticks_ms())
                    last_state = "NO_FRAME"
                    print("转盘状态: NO_FRAME")
                continue
            now = time.ticks_ms()
            if last_preview is None or time.ticks_diff(now, last_preview) >= PREVIEW_INTERVAL_MS:
                state = show_detections(jpeg, stop_check, now)
                if state != last_state:
                    print("转盘状态:", state)
                    last_state = state
                last_preview = now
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
