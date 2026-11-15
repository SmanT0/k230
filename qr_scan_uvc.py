# 庐山派 K230：用 USB 摄像头读取一条有效的二维码任务。
import gc
import os
import sys
import time

from media.display import Display
from media.uvc import UVC

sys.path.insert(0, "/sdcard/code")
from qr_task import parse_qr


def scan_frame(jpeg):
    # MJPEG 帧是压缩图像，先解码成 RGB565，再查找二维码。
    img = jpeg.to_rgb565()
    Display.show_image(img)
    for code in img.find_qrcodes():
        payload = code.payload()
        print("扫码原文:", repr(payload))
        task = parse_qr(payload)
        if task is not None:
            return task
    return None


def scan_task():
    connected, name = UVC.probe()
    if not connected:
        raise RuntimeError("未检测到 USB 摄像头")
    print("USB 摄像头:", name)

    mode = UVC.video_mode(640, 480, UVC.FOURCC_MJPEG, 30)
    selected, actual_mode = UVC.select_video_mode(mode)
    if not selected:
        raise RuntimeError("无法选择 640x480 MJPEG 模式")
    print("视频模式:", actual_mode)

    # 把解码后的画面送到 CanMV 预览窗口。
    Display.init(Display.VIRT, width=640, height=480, to_ide=True)
    try:
        if not UVC.start(cvt=False):
            raise RuntimeError("无法启动 USB 视频流")

        first_frame = True
        while True:
            os.exitpoint()
            jpeg = UVC.snapshot()
            if jpeg is None:
                continue

            if first_frame:
                print("已收到 USB 图像，请在 CanMV 预览中对准任务二维码")
                first_frame = False

            task = scan_frame(jpeg)
            del jpeg
            gc.collect()
            if task is not None:
                return task
    finally:
        try:
            UVC.stop()
            time.sleep_ms(100)
        finally:
            Display.deinit()


if __name__ == "__main__":
    print("任务编码:", scan_task())
