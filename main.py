# 庐山派 K230 考核视觉联调入口。USER 键模拟主控的阶段完成信号。
import gc
import os
import sys
import time

from machine import FPIOA, Pin
from media.display import Display
from media.uvc import UVC

sys.path.insert(0, "/sdcard/code")
from ball_position_preview import BALL_ROI, locate_balls
from qr_bomb_track import BOMB_COLORS, HEIGHT, WIDTH, track_bomb
from qr_task import parse_qr, rescue_colors
from rescue_color_preview import COLORS as RESCUE_COLORS, MIN_PIXELS, StopCheck


RESCUE_LABELS = {3: "GREEN", 4: "LIGHT BLUE", 5: "DARK BLUE"}
AREA_LABELS = {1: "RED", 2: "BLUE", 3: "BLACK"}
STAGES = ("BOMB", "RESCUE", "AREA")
SAMPLE_MS = 100
REPORT_MS = 250
BUTTON_DEBOUNCE_MS = 40


class StageButton:
    def __init__(self, pin):
        self.pin = pin
        self.raw = self.stable = pin.value()
        self.changed_at = time.ticks_ms()

    def pressed(self, now):
        value = self.pin.value()
        if value != self.raw:
            self.raw = value
            self.changed_at = now
        if value != self.stable and time.ticks_diff(now, self.changed_at) >= BUTTON_DEBOUNCE_MS:
            self.stable = value
            return value == 1
        return False


def mark_target(img, blob):
    cx, cy = blob.cx(), blob.cy()
    img.draw_rectangle(blob.rect(), color=(255, 255, 255), thickness=2)
    img.draw_cross(cx, cy, color=(255, 255, 255))
    return cx, cy, cx - img.width() // 2


class VisionTask:
    def __init__(self):
        self.task = None
        self.stage_index = 0
        self.rejected_payloads = ()
        self.stop_check = None

    @property
    def stage(self):
        return "SCAN" if self.task is None else STAGES[self.stage_index]

    def scan(self, img):
        payloads = tuple(code.payload() for code in img.find_qrcodes())
        if payloads == self.rejected_payloads:
            return
        for payload in payloads:
            print("扫码原文:", repr(payload))
            task = parse_qr(payload)
            if task is not None:
                self.task = task
                print("任务编码:", task, "阶段: BOMB", "目标:", BOMB_COLORS[task[0]][0])
                print("确认排爆完成后按 USER 进入 RESCUE")
                return
        self.rejected_payloads = payloads

    def advance(self):
        if self.task is None or self.stage_index == len(STAGES) - 1:
            return
        self.stage_index += 1
        if self.stage == "RESCUE":
            code = self.task[1]
            label = RESCUE_LABELS.get(code)
            if label is None:
                print("阶段: RESCUE", "B:", code, rescue_colors[code], "缺少已标定的转盘阈值")
            else:
                self.stop_check = StopCheck(label)
                print("阶段: RESCUE", "目标:", label)
            print("确认救援抓取完成后按 USER 进入 AREA")
        else:
            print("阶段: AREA", "目标:", AREA_LABELS[self.task[2]])

    def process(self, img, now):
        if self.task is None:
            if img is not None:
                self.scan(img)
            return None

        a, b, c = self.task
        if self.stage == "BOMB":
            label, threshold = BOMB_COLORS[a]
            coords = (None, None, None) if img is None else track_bomb(img, threshold, True)
            return label, coords, None

        if self.stage == "RESCUE":
            label = RESCUE_LABELS.get(b)
            if self.stop_check is None:
                return rescue_colors[b], (None, None, None), "UNCALIBRATED"
            if img is None:
                self.stop_check.update({}, now)
                return label, (None, None, None), "NO_FRAME"
            centers = {}
            target = None
            for color, threshold in RESCUE_COLORS:
                blobs = img.find_blobs([threshold], pixels_threshold=MIN_PIXELS)
                if len(blobs) == 1:
                    blob = blobs[0]
                    centers[color] = (blob.cx(), blob.cy())
                    if color == label:
                        target = blob
            state = self.stop_check.update(centers, now)
            coords = (None, None, None) if target is None else mark_target(img, target)
            return label, coords, state

        label = AREA_LABELS[c]
        coords = (None, None, None)
        if img is not None:
            for color, target, _ in locate_balls(img, BALL_ROI):
                if color == label and target is not None:
                    coords = mark_target(img, target)
                    break
            img.draw_rectangle(BALL_ROI, color=(0, 255, 255))
        return label, coords, None


def run_video(button):
    vision = VisionTask()
    print("请对准现场二维码。USER 键仅用于台架切换阶段。")
    last_sample = last_report = last_status = None
    while True:
        os.exitpoint()
        jpeg = UVC.snapshot(200)
        now = time.ticks_ms()
        if button.pressed(now):
            vision.advance()
        if last_sample is None or time.ticks_diff(now, last_sample) >= SAMPLE_MS:
            last_sample = now
            img = None if jpeg is None else jpeg.to_rgb565()
            stage = vision.stage
            result = vision.process(img, now)
            if result is not None:
                label, (cx, cy, error_x), stop_state = result
                status = (stage, cx is not None, stop_state)
                if status != last_status or time.ticks_diff(now, last_report) >= REPORT_MS:
                    print(stage, label, "detected:", cx is not None, "cx:", cx,
                          "cy:", cy, "error_x:", error_x, "stop_state:", stop_state)
                    last_status, last_report = status, now
            if img is not None:
                Display.show_image(img)
            del img
        del jpeg
        gc.collect()


def main():
    fpioa = FPIOA()
    fpioa.set_function(53, FPIOA.GPIO53)
    button = StageButton(Pin(53, Pin.IN, Pin.PULL_DOWN))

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
        run_video(button)
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    main()
