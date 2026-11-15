# 三轮考核：二维码任务解析

bomb_colors = {
    1: "蓝色",
    2: "绿色",
    3: "红色"
}

rescue_colors = {
    1: "红色",
    2: "黄色",
    3: "绿色",
    4: "浅蓝色",
    5: "深蓝色",
    6: "黑色"
}

areas = {
    1: "红色",
    2: "蓝色",
    3: "黑色"
}


def parse_qr(qr_text):
    parts = qr_text.strip().split("+")

    # 检查是否有三个字段
    if len(parts) != 3:
        print("二维码格式错误")
        return None

    try:
        a = int(parts[0])
        b = int(parts[1])
        c = int(parts[2])
    except ValueError:
        print("二维码包含非法字符")
        return None

    # 检查编码是否在允许范围内
    if a not in bomb_colors or \
       b not in rescue_colors or \
       c not in areas:
        print("二维码编码超出范围")
        return None

    print("二维码解析成功")
    print("排爆物:", bomb_colors[a])
    print("救援目标:", rescue_colors[b])
    print("安置区:", areas[c])

    return (a, b, c)


# 暂时模拟摄像头识别的结果
if __name__ == "__main__":
    task = parse_qr("2+5+3")
    if task is not None:
        print("任务编码:", task)