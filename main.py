# 庐山派 K230 考核视觉联调入口。STM32 通过 UART2 推进阶段。
import gc
import os
import sys
import time

from machine import FPIOA, Pin, UART
from media.display import Display
from media.uvc import UVC

sys.path.insert(0, "/sdcard/code")
from ball_position_preview import AREA_PRESENCE, show_area_patch
from bucket_preview import find_bucket
from qr_bomb_track import BOMB_COLORS, HEIGHT, WIDTH, track_bomb
from qr_task import parse_qr, rescue_colors
from rescue_color_preview import COLORS as RESCUE_COLORS, PICK_RECT, StopCheck, find_rescue_blobs, pick_ready
from rescue_color_preview import point_in_rect


RESCUE_LABELS = {1: "RED", 2: "YELLOW", 3: "GREEN", 4: "LIGHT BLUE", 5: "DARK BLUE", 6: "BLACK"}
AREA_LABELS = {1: "RED", 2: "BLUE", 3: "BLACK"}
# 以抓取参考点 (596, 359) 为中心，两轴各 ±20 像素。
BOMB_PICK_RECT = (576, 339, 41, 41)
STAGES = ("BOMB", "BUCKET", "RESCUE", "AREA")
COMMAND_TARGETS = {
    b"GRAB_DONE": "BUCKET",
    b"DROP_DONE": "RESCUE",
    b"RESCUE_DONE": "AREA",
}
UART_READ_BYTES = 256
MAX_COMMAND_BYTES = 288  # STM32 台架回显包含前缀和原始报文。
SCAN_WIDTH = 1920
SCAN_HEIGHT = 1080
MODE_SWITCH_WAIT_MS = 300
MAX_JPEG_ERRORS = 10
SAMPLE_MS = 100
REPORT_MS = 250
BUTTON_DEBOUNCE_MS = 40
CALIBRATION_SAMPLES = 5
CALIBRATION_TIMEOUT_MS = 3000
CALIBRATION_SPAN_PX = 8


class CalibrationButton:
    def __init__(self, pin):
        self.pin = pin
        self.raw = self.stable = pin.value()
        self.changed_at = time.ticks_ms()

    def pressed(self, now):
        value = self.pin.value()
        if value != self.raw:
            self.raw = value
            self.changed_at = now
        if value == self.stable or time.ticks_diff(now, self.changed_at) < BUTTON_DEBOUNCE_MS:
            return False
        self.stable = value
        return value == 1


class GrabCalibration:
    def __init__(self):
        self.references = {}
        self.stage = None
        self.samples = []
        self.started_at = 0

    def update_stage(self, stage):
        if self.stage is not None and self.stage != stage:
            self.stage = None
            print("抓取标定取消：阶段已切换")

    def start(self, stage, now):
        if stage not in ("BOMB", "RESCUE") or self.stage is not None:
            return
        self.stage = stage
        self.samples = []
        self.started_at = now
        print("抓取标定开始", stage, "请保持目标和相机不动")

    def sample(self, cx, cy, now):
        if self.stage is None:
            return
        if time.ticks_diff(now, self.started_at) >= CALIBRATION_TIMEOUT_MS:
            self.stage = None
            print("抓取标定超时：未采到 5 帧连续有效坐标")
            return
        if cx is None or cy is None:
            self.samples = []
            return
        self.samples.append((cx, cy))
        if len(self.samples) < CALIBRATION_SAMPLES:
            return

        stage = self.stage
        self.stage = None
        xs, ys = zip(*self.samples)
        if max(xs) - min(xs) > CALIBRATION_SPAN_PX or max(ys) - min(ys) > CALIBRATION_SPAN_PX:
            print("抓取标定失败：目标坐标波动过大，请固定后重试")
            return
        ref_x = (sum(xs) + CALIBRATION_SAMPLES // 2) // CALIBRATION_SAMPLES
        ref_y = (sum(ys) + CALIBRATION_SAMPLES // 2) // CALIBRATION_SAMPLES
        self.references[stage] = (ref_x, ref_y)
        print("抓取标定成功", stage, "ref_x:", ref_x, "ref_y:", ref_y)

    def offset(self, stage, cx, cy):
        ref = self.references.get(stage)
        if self.stage is not None or ref is None or cx is None or cy is None:
            return None, None
        return cx - ref[0], cy - ref[1]


class StageSerial:
    def __init__(self, uart):
        self.uart = uart
        self.pending = bytearray()

    def poll(self, vision):
        available = self.uart.any()
        if not available:
            return
        data = self.uart.read(min(available, UART_READ_BYTES))
        if not data:
            return
        for byte in data:
            if byte == 10:  # LF：一条命令结束。
                if self.pending is not None:
                    command = bytes(self.pending).rstrip(b"\r")
                    print("UART RX", repr(command))
                    target = vision.accept_command(command)
                    if target is not None:
                        reply = "ACK," + target + "\n"
                        self.uart.write(reply.encode())
                        print("UART TX", repr(reply))
                self.pending = bytearray()
            elif self.pending is not None:
                if len(self.pending) < MAX_COMMAND_BYTES:
                    self.pending.append(byte)
                else:
                    # 丢弃整条超长命令，直到下一个换行。
                    self.pending = None

    def report(self, stage, label, found, coords, stop_state, ready, offset):
        cx, cy, error_x = (str(value) if value is not None else "NA" for value in coords)
        dx, dy = (str(value) if value is not None else "NA" for value in offset)
        line = "VIS,{},{},{},{},{},{},{},{},{},{}\n".format(
            stage, label, int(found), cx, cy, error_x, stop_state or "NA", int(ready), dx, dy
        )
        self.uart.write(line.encode())
        print("UART TX", repr(line))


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
                print("任务编码:", task)
                return
        self.rejected_payloads = payloads

    def advance(self):
        if self.task is None or self.stage_index == len(STAGES) - 1:
            return
        self.stage_index += 1
        if self.stage == "BUCKET":
            print("阶段: BUCKET", "目标: 黑色物料桶")
            print("等待 STM32 发送 DROP_DONE")
        elif self.stage == "RESCUE":
            code = self.task[1]
            label = RESCUE_LABELS.get(code)
            if label is None:
                print("阶段: RESCUE", "B:", code, rescue_colors[code], "缺少已标定的转盘阈值")
            else:
                self.stop_check = StopCheck(label)
                print("阶段: RESCUE", "目标:", label)
            print("等待 STM32 发送 RESCUE_DONE")
        else:
            print("阶段: AREA", "目标:", AREA_LABELS[self.task[2]])

    def accept_command(self, command):
        target = COMMAND_TARGETS.get(command)
        if self.task is None or target is None:
            return None
        target_index = STAGES.index(target)
        if target_index > self.stage_index + 1:
            return None
        if target_index == self.stage_index + 1:
            self.advance()
        # 已执行过的命令只补发原 ACK，避免 ACK 丢失后重发导致跳阶段。
        return target

    def process(self, img, now):
        a, b, c = self.task
        if self.stage == "BOMB":
            label, threshold = BOMB_COLORS[a]
            coords = (None, None, None) if img is None else track_bomb(img, threshold, True)
            if img is not None:
                img.draw_rectangle(BOMB_PICK_RECT, color=(0, 255, 255), thickness=2)
            return label, coords, None, None

        if self.stage == "BUCKET":
            bucket, _ = (None, 0) if img is None else find_bucket(img)
            if bucket is not None:
                img.draw_rectangle(bucket.rect(), color=(0, 255, 255), thickness=2)
            return "BLACK", (None, None, None), None, bucket is not None

        if self.stage == "RESCUE":
            label = RESCUE_LABELS.get(b)
            if self.stop_check is None:
                return rescue_colors[b], (None, None, None), "UNCALIBRATED", None
            if img is None:
                self.stop_check.update({}, now)
                return label, (None, None, None), "NO_FRAME", None
            centers = {}
            target = None
            for color, thresholds in RESCUE_COLORS:
                blobs = find_rescue_blobs(img, thresholds, color)
                if len(blobs) == 1:
                    blob = blobs[0]
                    centers[color] = (blob.cx(), blob.cy())
                    if color == label:
                        target = blob
            state = self.stop_check.update(centers, now)
            img.draw_rectangle(PICK_RECT, color=(0, 255, 255), thickness=2)
            coords = (None, None, None) if target is None else mark_target(img, target)
            return label, coords, state, None

        label = AREA_LABELS[c]
        present = img is not None and show_area_patch(img, label, AREA_PRESENCE[label]) > 0
        return label, (None, None, None), None, present


def select_video_mode(width, height):
    mode = UVC.video_mode(width, height, UVC.FOURCC_MJPEG, 30)
    selected, actual_mode = UVC.select_video_mode(mode)
    if not selected:
        raise RuntimeError("无法选择 {}x{} MJPEG 模式".format(width, height))
    if (actual_mode.width, actual_mode.height) != (width, height):
        raise RuntimeError("实际取图尺寸与请求不一致: {}".format(actual_mode))
    print("视频模式:", actual_mode)


def scan_at_start(vision):
    select_video_mode(SCAN_WIDTH, SCAN_HEIGHT)
    try:
        if not UVC.start(cvt=False):
            raise RuntimeError("无法启动扫码视频流")
        print("请对准现场二维码，当前使用 1080p 扫码")
        while vision.task is None:
            os.exitpoint()
            jpeg = UVC.snapshot(500)
            if jpeg is not None:
                img = jpeg.to_rgb565()
                vision.scan(img)
                del img, jpeg
                gc.collect()
    finally:
        UVC.stop()
        time.sleep_ms(MODE_SWITCH_WAIT_MS)


def run_video(vision, stage_serial, button):
    calibration = GrabCalibration()
    last_sample = last_report = last_status = None
    jpeg_errors = 0
    while True:
        os.exitpoint()
        jpeg = UVC.snapshot(200)
        now = time.ticks_ms()
        stage_serial.poll(vision)
        stage = vision.stage
        calibration.update_stage(stage)
        if button.pressed(now):
            calibration.start(stage, now)
        if last_sample is None or time.ticks_diff(now, last_sample) >= SAMPLE_MS:
            last_sample = now
            img = None
            if jpeg is not None:
                try:
                    img = jpeg.to_rgb565()
                except OSError as exc:
                    if "JPEG decoder failed" not in str(exc):
                        raise
                    jpeg_errors += 1
                    if jpeg_errors == 1:
                        print("定位阶段收到无法解码的 JPEG 帧，跳过并继续取图")
                    if jpeg_errors >= MAX_JPEG_ERRORS:
                        raise RuntimeError("640x480 视频流连续 10 帧 JPEG 解码失败")
                else:
                    if jpeg_errors:
                        print("640x480 JPEG 解码已恢复")
                    jpeg_errors = 0
            result = vision.process(img, now)
            if result is not None:
                label, (cx, cy, error_x), stop_state, present = result
                ready = False
                if calibration.stage is None:
                    if stage == "BOMB" and cx is not None and cy is not None:
                        ready = point_in_rect(cx, cy, BOMB_PICK_RECT)
                    elif stage == "RESCUE":
                        ready = pick_ready(stop_state, cx, cy)
                calibration.sample(cx, cy, now)
                dx, dy = calibration.offset(stage, cx, cy)
                found = cx is not None if present is None else present
                status = (stage, found, stop_state, ready, dx is not None)
                if status != last_status or time.ticks_diff(now, last_report) >= REPORT_MS:
                    stage_serial.report(stage, label, found, (cx, cy, error_x), stop_state, ready, (dx, dy))
                    if stage == "BUCKET":
                        print("BUCKET detected:", present)
                    elif stage == "AREA":
                        print(stage, label, "present:", present, "cx:", cx,
                              "cy:", cy, "error_x:", error_x)
                    else:
                        print(stage, label, "detected:", cx is not None, "cx:", cx,
                              "cy:", cy, "error_x:", error_x, "stop_state:", stop_state,
                              "pick_ready:", ready, "dx:", dx, "dy:", dy)
                    last_status, last_report = status, now
            if img is not None:
                Display.show_image(img)
            del img
        del jpeg
        gc.collect()


def main():
    connected, name = UVC.probe()
    if not connected:
        raise RuntimeError("未检测到 USB 摄像头")
    print("USB 摄像头:", name)
    vision = VisionTask()
    scan_at_start(vision)

    print("扫码完成，切回 640x480 定位")
    select_video_mode(WIDTH, HEIGHT)
    Display.init(Display.VIRT, width=WIDTH, height=HEIGHT, to_ide=True)
    try:
        if not UVC.start(cvt=False):
            raise RuntimeError("无法启动 USB 视频流")
        fpioa = FPIOA()
        # 40Pin 排针：物理第 11 针 TX、第 13 针 RX。
        fpioa.set_function(5, FPIOA.UART2_TXD)
        fpioa.set_function(6, FPIOA.UART2_RXD)
        fpioa.set_function(53, FPIOA.GPIO53)
        button = CalibrationButton(Pin(53, Pin.IN, Pin.PULL_DOWN))
        uart = UART(UART.UART2, baudrate=115200, bits=UART.EIGHTBITS,
                    parity=UART.PARITY_NONE, stop=UART.STOPBITS_ONE)
        try:
            print("UART2 115200 8N1 (40Pin: GPIO5 TX / GPIO6 RX)")
            print("阶段: BOMB", "目标:", BOMB_COLORS[vision.task[0]][0])
            print("等待 STM32 发送 GRAB_DONE")
            run_video(vision, StageSerial(uart), button)
        finally:
            uart.deinit()
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    main()
