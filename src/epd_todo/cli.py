"""epd-todo 命令行入口"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "epd-todo")
DEFAULT_STORE = os.path.join(CONFIG_DIR, "todos.json")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")


# ---------- 数据 ----------

def _legacy_stores() -> list[str]:
    """旧版本数据位置, 用于一次性迁移"""
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(os.getcwd(), "todos.json"), os.path.join(here, "todos.json")]


def load_items(store: str) -> list[dict]:
    if not os.path.exists(store) and store == DEFAULT_STORE:
        for legacy in _legacy_stores():
            if os.path.exists(legacy):
                os.makedirs(CONFIG_DIR, exist_ok=True)
                with open(legacy, encoding="utf-8") as f:
                    items = json.load(f)
                save_items(items, store)
                print(f"已从 {legacy} 迁移 {len(items)} 条待办到 {store}")
                return items
        return []
    if not os.path.exists(store):
        return []
    with open(store, encoding="utf-8") as f:
        return json.load(f)


def save_items(items: list[dict], store: str):
    os.makedirs(os.path.dirname(store) or ".", exist_ok=True)
    with open(store, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def next_id(items: list[dict]) -> int:
    return max((it["id"] for it in items), default=0) + 1


def find(items: list[dict], item_id: int) -> dict:
    for it in items:
        if it["id"] == item_id:
            return it
    raise SystemExit(f"找不到 #{item_id} 号待办")


def load_device_pref() -> str | None:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                return json.load(f).get("device")
        except Exception:
            pass
    return None


def save_device_pref(name: str):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    cfg["device"] = name
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ---------- 推送 ----------

async def push(items: list[dict], device: str | None, store: str, clear: bool = False):
    from .ble import EPDDevice
    from .render import render

    print("正在搜索墨水屏…")
    epd = await EPDDevice.connect(device)
    async with epd:
        print(f"已连接 {epd.info.name} | {epd.info.model_name} "
              f"{epd.info.width}x{epd.info.height} | 固件 0x{epd.firmware_version:02x}")
        if clear:
            await epd.init_display()
            await epd.clear()
            await epd.refresh()
            print("已清空屏幕")
            return
        t0 = time.time()
        img = render(items, epd.info.width, epd.info.height)
        if os.environ.get("EPD_TODO_DEBUG_IMG"):
            debug_path = os.path.join(os.path.dirname(store) or ".", "last_render.png")
            img.save(debug_path)
            print(f"调试图已保存: {debug_path}")
        await epd.send_image(img)
        print(f"推送完成, 耗时 {time.time() - t0:.1f}s (屏幕刷新还需几秒, 期间勿断电)")


# ---------- CLI ----------

def main():
    p = argparse.ArgumentParser(
        prog="epd-todo",
        description="把待办清单推送到 EPD-nRF5 蓝牙墨水屏")
    p.add_argument("--device", help="指定设备名或地址 (默认读配置, 否则自动选信号最强的)")
    p.add_argument("--store", default=DEFAULT_STORE,
                   help=f"待办数据文件 (默认 {DEFAULT_STORE})")
    p.add_argument("--no-push", action="store_true", help="只改数据不推送屏幕")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="查看待办")
    sp = sub.add_parser("devices", help="搜索附近墨水屏")
    sp.add_argument("--save", metavar="名称", help="记住该设备名, 以后免 --device")
    sub.add_parser("push", help="推送当前清单")
    sub.add_parser("clear", help="清空屏幕")
    sp = sub.add_parser("add", help="添加待办")
    sp.add_argument("text", nargs="+")
    sp = sub.add_parser("done", help="标记完成")
    sp.add_argument("id", type=int)
    sp = sub.add_parser("undone", help="取消完成")
    sp.add_argument("id", type=int)
    sp = sub.add_parser("rm", help="删除")
    sp.add_argument("id", type=int)
    sp = sub.add_parser("edit", help="修改内容")
    sp.add_argument("id", type=int)
    sp.add_argument("text", nargs="+")

    args = p.parse_args()
    items = load_items(args.store)
    need_push = False

    if args.cmd == "list":
        if not items:
            print("(空)")
        for it in items:
            mark = "✓" if it["done"] else "○"
            print(f"{mark} #{it['id']} {it['text']}")
        return

    if args.cmd == "devices":
        from .ble import scan
        devs = asyncio.run(scan())
        if not devs:
            print("未发现墨水屏 (广播名以 NRF_EPD 开头)")
            return
        for d in devs:
            print(f"{d.name}  {d.address}  rssi={d.rssi}")
        if args.save:
            save_device_pref(args.save)
            print(f"已记住设备: {args.save}")
        return

    if args.cmd == "add":
        it = {"id": next_id(items), "text": " ".join(args.text), "done": False}
        items.append(it)
        save_items(items, args.store)
        print(f"已添加 #{it['id']}: {it['text']}")
        need_push = True

    elif args.cmd == "done":
        it = find(items, args.id)
        it["done"] = True
        save_items(items, args.store)
        print(f"已完成 #{it['id']}: {it['text']}")
        need_push = True

    elif args.cmd == "undone":
        it = find(items, args.id)
        it["done"] = False
        save_items(items, args.store)
        print(f"已恢复 #{it['id']}: {it['text']}")
        need_push = True

    elif args.cmd == "rm":
        it = find(items, args.id)
        items.remove(it)
        save_items(items, args.store)
        print(f"已删除 #{it['id']}: {it['text']}")
        need_push = True

    elif args.cmd == "edit":
        it = find(items, args.id)
        it["text"] = " ".join(args.text)
        save_items(items, args.store)
        print(f"已修改 #{it['id']}: {it['text']}")
        need_push = True

    elif args.cmd == "push":
        need_push = True

    elif args.cmd == "clear":
        asyncio.run(push(items, args.device or load_device_pref(), args.store, clear=True))
        return

    if need_push and not args.no_push:
        asyncio.run(push(items, args.device or load_device_pref(), args.store))


if __name__ == "__main__":
    main()
