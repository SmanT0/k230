# 庐山派 K230：用 USB 摄像头查看转盘上的绿、浅蓝、深蓝救援物。
import gc
import os
import time

from media.display import Display
from media.uvc import UVC


# 由五张转盘静止图取样估计的 LAB 初值。
COLORS = (
    ("RED", ((8, 70, 17, 85, 11, 41),)),
    ("YELLOW", ((35, 80, -5, 22, 42, 76),)),
    ("GREEN", ((17, 75, -61, -22, 8, 45),)),
    ("LIGHT BLUE", ((27, 81, -18, 15, -67, -32),)),
    ("DARK BLUE", ((17, 57, 16, 51, -86, -47), (3, 26, 0, 42, -75, -18))),
    ("BLACK", ((0, 13, -15, -3, 1, 15),)),
)
MIN_PIXELS = 150
MIN_BLOB_HEIGHT = 16
MIN_DENSITY = 0.30
# 当前俯视机位下的红黑候选过滤，用来排除台面后方的杂物。
RED_BLACK_TOP_MIN = 85
WIDTH = 640
HEIGHT = 480
PREVIEW_INTERVAL_MS = 100
TARGET_COLOR = "GREEN"
STOP_HOLD_MS = 1000
STOP_SPAN_PX = 8
MIN_STABLE_FRAMES = 6
MAX_FRAME_GAP_MS = 250
# 当前录像的 640x480 机位试测值。安装调整后重新标定。
RESCUE_SEARCH_RECT = (115, 184, 456, 296)
PICK_RECT = (345, 330, 41, 37)


def point_in_rect(x, y, rect):
    left, top, width, height = rect
    return left <= x < left + width and top <= y < top + height


def pick_ready(state, cx, cy):
    return state == "STOPPED" and cx is not None and cy is not None and point_in_rect(cx, cy, PICK_RECT)


class StopCheck:
    def __init__(self, target_color=TARGET_COLOR):
        self.target_color = target_color
        self.last_frame = None
        self.tracks = {}

    def update(self, centers, now):
        # 指定物料和至少一个参照物料都要有唯一的色块。
        if self.target_color not in centers or len(centers) < 2:
            self.tracks = {}
            self.last_frame = None
            return "TARGET_LOST" if self.target_color not in centers else "INSUFFICIENT_TRACKS"

        if self.last_frame is not None and time.ticks_diff(now, self.last_frame) > MAX_FRAME_GAP_MS:
            self.tracks = {}
        self.last_frame = now

        tracks = {}
        stable = []
        # 参照物各自计时。第三个物料短时漏检时，已连续跟踪的两个物料可以继续计时。
        for label, (x, y) in centers.items():
            x_min, x_max, y_min, y_max, since, frames = self.tracks.get(
                label, (x, x, y, y, now, 0)
            )
            x_min, x_max = min(x_min, x), max(x_max, x)
            y_min, y_max = min(y_min, y), max(y_max, y)
            if x_max - x_min > STOP_SPAN_PX or y_max - y_min > STOP_SPAN_PX:
                x_min, x_max, y_min, y_max, since, frames = x, x, y, y, now, 0
            frames += 1
            tracks[label] = (x_min, x_max, y_min, y_max, since, frames)
            if frames >= MIN_STABLE_FRAMES and time.ticks_diff(now, since) >= STOP_HOLD_MS:
                stable.append(label)
        self.tracks = tracks

        if self.target_color in stable and len(stable) >= 2:
            return "STOPPED"
        return "CHECKING"


def find_rescue_blobs(img, thresholds, label=None):
    blobs = img.find_blobs(list(thresholds), pixels_threshold=MIN_PIXELS,
                           merge=len(thresholds) > 1)
    candidates = []
    for blob in blobs:
        if not point_in_rect(blob.cx(), blob.cy(), RESCUE_SEARCH_RECT):
            continue
        x, y, w, h = blob.rect()
        if h < MIN_BLOB_HEIGHT or blob.pixels() < MIN_DENSITY * w * h:
            continue
        if label in ("RED", "BLACK"):
            if not (y >= RED_BLACK_TOP_MIN and w >= 25 and h >= 30 and 0.4 <= w / h <= 1.0):
                continue
            if (x <= 0 or x + w >= img.width() or y + h >= img.height()
                    or blob.pixels() < 0.52 * w * h):
                continue
        candidates.append(blob)
    return candidates


def show_detections(jpeg, stop_check, now):
    img = jpeg.to_rgb565()
    detections = []
    centers = {}
    for label, thresholds in COLORS:
        blobs = find_rescue_blobs(img, thresholds, label)
        for blob in blobs:
            detections.append((label, blob.rect(), blob.cx(), blob.cy()))
        if len(blobs) == 1:
            centers[label] = (blobs[0].cx(), blobs[0].cy())

    state = stop_check.update(centers, now)
    cx, cy = centers.get(stop_check.target_color, (None, None))
    ready = pick_ready(state, cx, cy)

    # 绘制前先找完所有色块，防止标注干扰颜色检测。
    img.draw_rectangle(PICK_RECT, color=(0, 255, 255), thickness=2)
    for label, rect, cx, cy in detections:
        x, y, _, _ = rect
        img.draw_rectangle(rect, color=(255, 255, 255), thickness=2)
        img.draw_cross(cx, cy, color=(255, 255, 255))
        img.draw_string_advanced(x, max(0, y - 18), 16, label, color=(255, 255, 255))
    Display.show_image(img)
    return state, ready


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
        print("救援物颜色测试: RED / YELLOW / GREEN / LIGHT BLUE / DARK BLUE / BLACK")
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
                    last_state = ("NO_FRAME", False)
                    print("转盘状态: NO_FRAME pick_ready: False")
                continue
            now = time.ticks_ms()
            if last_preview is None or time.ticks_diff(now, last_preview) >= PREVIEW_INTERVAL_MS:
                status = show_detections(jpeg, stop_check, now)
                if status != last_state:
                    state, ready = status
                    print("转盘状态:", state, "pick_ready:", ready)
                    last_state = status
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
