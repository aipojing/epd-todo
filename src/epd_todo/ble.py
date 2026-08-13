"""EPD-nRF5 蓝牙墨水屏客户端库。

适配固件: tsl0922/EPD-nRF5 及衍生版本 (如 YCD12/EPD-nRF5_DYC)，
固件版本 >= 0x19 (CRC 分块传输)。

协议摘要
--------
BLE 服务:
  Service        62750001-d828-918d-fb46-b6c11c675aec
  数据特征       62750002-d828-918d-fb46-b6c11c675aec  (write / write-without-response / notify)
  版本特征       62750003-d828-918d-fb46-b6c11c675aec  (read)

命令 (写入数据特征, 首字节为命令字):
  0x01 INIT          无参数=用设备已保存的屏幕型号; 带 1 字节=指定型号
  0x02 CLEAR         清屏
  0x05 REFRESH       刷新显示 (发送完整图像后必须调用)
  0x20 SET_TIME      [ts:4 字节 BE][时区:int8 小时][模式]
  0x31 WRITE_BLOCK   [cmd][block_id:2LE][total:2LE][cfg:1][payload][crc16:2LE]
                     cfg = (本层首块 ? 0x00 : 0xF0) | layer
                     layer: 黑白层=0x0F, 彩色层=0x00
                     crc16 = CRC16-CCITT(poly 0x8408, init 0xFFFF) 仅对 payload
  0x32 QUERY_STATUS  查询传输进度
  0x33 RESET_TRANSFER [session_id]  重置传输状态 (每一层图像开始前调用)
  0x91 SYS_RESET     MCU 复位

通知 (设备 -> 主机):
  订阅通知后立即收到设备配置: [pins:7][model_id][wakeup][led][en][display_mode][week_start]
  INIT 后收到 "mtu=<N>" 和 "t=<timestamp>" 文本
  块应答:   [0xA0, id_L, id_H, status]  status: 0=ACK 1=CRC 错 2=参数错 3=未初始化
  状态查询: [0xA1, total_L, total_H, recv_L, recv_H, session, active, bitmap...]

图像格式 (行主序, 自上而下, MSB 为左像素):
  黑白屏   : 单层 1bpp, bit 1=白 0=黑
  三色屏   : 两层 1bpp —— 黑白层 bit 1=白 0=黑/红位; 红色层 bit 1=无红 0=红
  四色屏   : 单层 2bpp, 每字节 4 像素, 值 黑=0x0 白=0x1 黄=0x2 红=0x3
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from bleak import BleakClient, BleakScanner

EPD_SERVICE_UUID = "62750001-d828-918d-fb46-b6c11c675aec"
EPD_CHAR_UUID = "62750002-d828-918d-fb46-b6c11c675aec"
EPD_VERSION_UUID = "62750003-d828-918d-fb46-b6c11c675aec"
DEVICE_NAME_PREFIX = "NRF_EPD"

# 命令字
CMD_INIT = 0x01
CMD_CLEAR = 0x02
CMD_REFRESH = 0x05
CMD_SET_TIME = 0x20
CMD_WRITE_BLOCK = 0x31
CMD_QUERY_STATUS = 0x32
CMD_RESET_TRANSFER = 0x33
CMD_SYS_RESET = 0x91

RSP_BLOCK_ACK = 0xA0
RSP_STATUS = 0xA1

LAYER_BW = 0x0F
LAYER_COLOR = 0x00

MAX_RETRIES = 3
BATCH_SIZE = 20          # 每批块数, 批末用带应答写入做流控
BATCH_DELAY_S = 0.2      # 批后等待 MCU 处理

# model_id -> (名称, 宽, 高, 颜色模式)
MODELS = {
    1: ("4.2寸黑白 UC8176", 400, 300, "bw"),
    2: ("4.2寸三色 SSD1619", 400, 300, "bwr"),
    3: ("4.2寸三色 UC8176", 400, 300, "bwr"),
    4: ("4.2寸黑白 SSD1619", 400, 300, "bw"),
    5: ("4.2寸四色 JD79668", 400, 300, "bwry"),
    6: ("7.5寸黑白 UC8179", 800, 480, "bw"),
    7: ("7.5寸三色 UC8179", 800, 480, "bwr"),
    8: ("7.5寸低分黑白 UC8159", 640, 384, "bw"),
    9: ("7.5寸低分三色 UC8159", 640, 384, "bwr"),
    10: ("7.5寸HD黑白 SSD1677", 880, 528, "bw"),
    11: ("7.5寸HD三色 SSD1677", 880, 528, "bwr"),
    12: ("7.5寸四色 JD79668", 800, 480, "bwry"),
}


def crc16_ccitt(data: bytes) -> int:
    """CRC16-CCITT, poly 0x8408 (reflected), init 0xFFFF — 与固件一致"""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc & 0xFFFF


@dataclass
class EPDInfo:
    """设备信息: 名称/地址/型号/分辨率"""
    name: str
    address: str          # macOS 上是 CoreBluetooth UUID, 其他平台是 MAC
    rssi: int = 0
    model_id: int = 0
    width: int = 0
    height: int = 0
    color: str = ""       # bw / bwr / bwry
    raw_config: bytes = field(default=b"", repr=False)

    @property
    def model_name(self) -> str:
        return MODELS.get(self.model_id, ("未知", 0, 0, ""))[0]


async def scan(timeout: float = 10.0) -> list[EPDInfo]:
    """扫描附近的 EPD 墨水屏设备 (按 NRF_EPD 前缀 + 服务 UUID 识别), 按信号排序"""
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    result = []
    for addr, (dev, adv) in devices.items():
        name = adv.local_name or dev.name or ""
        if EPD_SERVICE_UUID in [str(u).lower() for u in adv.service_uuids] or \
           name.startswith(DEVICE_NAME_PREFIX):
            result.append(EPDInfo(name=name, address=addr, rssi=adv.rssi))
    result.sort(key=lambda d: -d.rssi)
    return result


class EPDDevice:
    """EPD 墨水屏设备客户端。

    用法:
        async with await EPDDevice.connect() as epd:
            await epd.send_image(pil_image)
    """

    def __init__(self, info: EPDInfo):
        self.info = info
        self.firmware_version = 0
        self._client: BleakClient | None = None
        self._status_queue: asyncio.Queue = asyncio.Queue()
        self._mtu_event = asyncio.Event()
        self._max_data_len = 20  # 保守默认, INIT 后设备会通知真实值

    # ---------- 连接 ----------

    @classmethod
    async def connect(cls, target: str | None = None, timeout: float = 10.0) -> "EPDDevice":
        """连接设备。target 可以是地址或设备名; 为 None 时取信号最强的。

        设备断连后可能处于低功耗广播, 单次扫描未必抓到, 因此自动重试几轮。
        """
        devices: list[EPDInfo] = []
        for attempt in range(3):
            devices = await scan(timeout=timeout)
            if devices:
                break
            await asyncio.sleep(2)
        if not devices:
            raise RuntimeError(
                "未找到 EPD 墨水屏设备 (广播名以 NRF_EPD 开头)。\n"
                "请确认设备已通电且在蓝牙范围内。")
        dev = None
        if target:
            for d in devices:
                if d.address == target or d.name == target:
                    dev = d
                    break
            if dev is None:
                raise RuntimeError(f"未找到设备 {target!r}, 当前可见: {[d.name for d in devices]}")
        else:
            dev = devices[0]
        epd = cls(dev)
        await epd._open()
        return epd

    async def _open(self):
        self._client = BleakClient(self.info.address)
        await self._client.connect()
        # 订阅通知: 设备会立即回传配置
        cfg_received = asyncio.Event()

        def on_notify(_sender, data: bytearray):
            data = bytes(data)
            if not data:
                return
            if data[0] == RSP_STATUS:
                self._status_queue.put_nowait(data)
            elif data[0] == RSP_BLOCK_ACK:
                pass  # 批量模式下不逐块等待 ACK
            elif data.startswith(b"mtu="):
                try:
                    self._max_data_len = int(data[4:].decode())
                except ValueError:
                    pass
                self._mtu_event.set()
            elif data.startswith(b"t="):
                pass  # 设备时间, 此处不需要
            elif len(data) >= 8:
                # 设备配置
                self.info.raw_config = data
                self.info.model_id = data[7]
                m = MODELS.get(self.info.model_id)
                if m:
                    _, self.info.width, self.info.height, self.info.color = m
                cfg_received.set()

        await self._client.start_notify(EPD_CHAR_UUID, on_notify)
        try:
            await asyncio.wait_for(cfg_received.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass  # 部分固件不回传配置也不影响使用
        # 读取固件版本
        try:
            ver = await self._client.read_gatt_char(EPD_VERSION_UUID)
            self.firmware_version = ver[0]
        except Exception:
            self.firmware_version = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        if self._client and self._client.is_connected:
            try:
                await self._client.disconnect()
            except Exception:
                pass

    # ---------- 基础命令 ----------

    async def _write(self, payload: bytes, response: bool = True):
        if response:
            await self._client.write_gatt_char(EPD_CHAR_UUID, payload, response=True)
        else:
            await self._client.write_gatt_char(EPD_CHAR_UUID, payload, response=False)

    async def init_display(self):
        """初始化显示驱动 (使用设备保存的型号), 并等待设备通知 MTU"""
        self._mtu_event.clear()
        await self._write(bytes([CMD_INIT]))
        try:
            await asyncio.wait_for(self._mtu_event.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass

    async def refresh(self):
        await self._write(bytes([CMD_REFRESH]))

    async def clear(self):
        await self._write(bytes([CMD_CLEAR]))

    async def set_time(self, ts: float | None = None, tz_hours: int = 8, mode: int = 1):
        """同步时间。mode: 设备显示模式 (由固件定义)"""
        ts = int(ts if ts is not None else time.time())
        await self._write(bytes([
            CMD_SET_TIME,
            (ts >> 24) & 0xFF, (ts >> 16) & 0xFF, (ts >> 8) & 0xFF, ts & 0xFF,
            tz_hours & 0xFF, mode,
        ]))

    async def sys_reset(self):
        await self._write(bytes([CMD_SYS_RESET]))

    # ---------- CRC 分块传输 ----------

    async def _reset_transfer(self, session: int):
        await self._write(bytes([CMD_RESET_TRANSFER, session & 0xFF]))

    async def _query_status(self, timeout: float = 3.0):
        """查询传输进度 -> dict(total, received, active, bitmap)"""
        while not self._status_queue.empty():
            self._status_queue.get_nowait()
        await self._write(bytes([CMD_QUERY_STATUS]))
        data = await asyncio.wait_for(self._status_queue.get(), timeout=timeout)
        return {
            "total": data[1] | (data[2] << 8),
            "received": data[3] | (data[4] << 8),
            "session": data[5],
            "active": data[6] == 1,
            "bitmap": data[7:],
        }

    @staticmethod
    def _missing_blocks(status: dict, total: int) -> list[int]:
        bitmap = status["bitmap"]
        missing = []
        for i in range(total):
            byte_i, bit_i = divmod(i, 8)
            if byte_i >= len(bitmap) or not (bitmap[byte_i] & (1 << bit_i)):
                missing.append(i)
        return missing

    async def _send_layer(self, data: bytes, layer: int, session: int):
        """用 CRC 分块协议发送一层图像数据, 带断点重传"""
        chunk = max(self._max_data_len - 8, 20)  # 包头 6 + CRC 2
        total = (len(data) + chunk - 1) // chunk
        await self._reset_transfer(session)
        first_block_sent = False

        for round_no in range(MAX_RETRIES):
            if round_no == 0:
                missing = list(range(total))
            else:
                try:
                    status = await self._query_status()
                except asyncio.TimeoutError:
                    status = {"bitmap": b""}
                missing = self._missing_blocks(status, total)
                if not missing:
                    return

            for i, block_id in enumerate(missing):
                payload = data[block_id * chunk: (block_id + 1) * chunk]
                if not payload:
                    continue
                cfg = (0x00 if not first_block_sent else 0xF0) | layer
                first_block_sent = True
                crc = crc16_ccitt(payload)
                packet = (
                    bytes([CMD_WRITE_BLOCK, block_id & 0xFF, block_id >> 8,
                           total & 0xFF, total >> 8, cfg])
                    + payload
                    + bytes([crc & 0xFF, crc >> 8])
                )
                last_in_batch = (i + 1) % BATCH_SIZE == 0
                last_block = i == len(missing) - 1
                await self._write(packet, response=(last_in_batch or last_block))

            await asyncio.sleep(BATCH_DELAY_S)
            if round_no == 0:
                try:
                    status = await self._query_status()
                    if not self._missing_blocks(status, total):
                        return
                except asyncio.TimeoutError:
                    pass

        raise RuntimeError(f"图层传输失败 (layer={layer:#x}, 共 {total} 块, "
                           f"重试 {MAX_RETRIES} 轮后仍有缺失)")

    # ---------- 高层接口 ----------

    async def send_image(self, image, rotate: int = 0):
        """发送 PIL Image 到屏幕并刷新。

        自动按设备分辨率缩放裁切、阈值化, 并按屏幕颜色模式编码:
        黑白屏单层 1bpp; 三色屏黑/红双层 1bpp; 四色屏单层 2bpp。
        """
        from PIL import Image

        if self.info.width == 0 or self.info.height == 0:
            raise RuntimeError("未知屏幕分辨率, 无法发送图像")

        w, h = self.info.width, self.info.height
        if rotate:
            image = image.rotate(rotate, expand=True)
        img = image.convert("RGB")
        # 等比缩放 + 居中裁切到屏幕尺寸
        scale = max(w / img.width, h / img.height)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        left = (img.width - w) // 2
        top = (img.height - h) // 2
        img = img.crop((left, top, left + w, top + h))

        await self.init_display()
        session = int(time.time()) & 0xFF

        if self.info.color == "bwr":
            bw_layer, red_layer = self._split_bwr(img)
            await self._send_layer(bw_layer, LAYER_BW, session)
            await self._send_layer(red_layer, LAYER_COLOR, session ^ 0xFF)
        elif self.info.color == "bwry":
            await self._send_layer(self._to_bwry(img), LAYER_COLOR, session)
        else:
            await self._send_layer(self._to_bw(img), LAYER_BW, session)

        await self.refresh()

    @staticmethod
    def _to_bw(img) -> bytes:
        """RGB -> 黑白 1bpp 位图 (bit 1=白, 0=黑), 与固件网页端算法一致"""
        w, h = img.size
        px = img.load()
        byte_width = (w + 7) // 8
        out = bytearray(byte_width * h)
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if 0.299 * r + 0.587 * g + 0.114 * b >= 140:
                    out[y * byte_width + (x >> 3)] |= 0x80 >> (x & 7)
        return bytes(out)

    @staticmethod
    def _split_bwr(img) -> tuple[bytes, bytes]:
        """RGB -> (黑白层, 红色层) 两个 1bpp 位图, 与固件网页端 threeColor 算法一致。

        黑白层: gray >= 140 -> 1 (白), 否则 0 (黑/红位)
        红色层: 红色像素 -> 0 (显示红), 其余 -> 1 (无红)
        """
        w, h = img.size
        px = img.load()
        byte_width = (w + 7) // 8
        bw = bytearray(byte_width * h)
        red = bytearray(byte_width * h)
        for y in range(h):
            base = y * byte_width
            for x in range(w):
                r, g, b = px[x, y]
                mask = 0x80 >> (x & 7)
                idx = base + (x >> 3)
                if 0.299 * r + 0.587 * g + 0.114 * b >= 140:
                    bw[idx] |= mask
                if not (r > 160 and r > g and r > b):
                    red[idx] |= mask
        return bytes(bw), bytes(red)

    @staticmethod
    def _to_bwry(img) -> bytes:
        """RGB -> 四色 2bpp 单层位图 (JD79668), 与固件网页端 fourColor 编码一致。

        每字节 4 像素, MSB 优先; 值映射: 黑=0x0 白=0x1 黄=0x2 红=0x3。
        量化规则: 红色 (r>160 且主导) -> 红; 黄色 (r,g 高且 b 低) -> 黄;
        亮色 -> 白; 其余 -> 黑。
        """
        w, h = img.size
        px = img.load()
        out = bytearray((w * h + 3) // 4)
        i = 0
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if r > 160 and g > 160 and b < 100:
                    v = 0x2                     # 黄
                elif r > 160 and r > g and r > b:
                    v = 0x3                     # 红
                elif 0.299 * r + 0.587 * g + 0.114 * b >= 140:
                    v = 0x1                     # 白
                else:
                    v = 0x0                     # 黑
                out[i >> 2] |= v << (6 - ((i & 3) * 2))
                i += 1
        return bytes(out)
