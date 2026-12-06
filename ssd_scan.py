#!/usr/bin/env python3
"""
只读全盘扫描器 —— 用于定位 NVMe/SATA SSD 的读失败区域。

设计原则：
  1. 严格只读（O_RDONLY），绝不写入源盘
  2. 分块读取，遇到 EIO 记录偏移并继续，不中断
  3. 输出 JSON 便于计算坏块增长速率

用法：
  sudo python3 ssd_scan.py /dev/nvme0n1
  sudo python3 ssd_scan.py /dev/nvme0n1 --chunk-mib 16 --out scan.json

注意：
  - 扫描前必须卸载源盘、停止所有 VM
  - 扫描本身会产生大量读操作，对濒死盘有加速失效风险
  - 建议先做 SMART 快照，再扫描
"""

import argparse
import json
import os
import sys
import time

GiB = 1024 ** 3
MiB = 1024 ** 2


def get_size(dev: str) -> int:
    """通过 blockdev 或 sysfs 获取设备字节数。"""
    import subprocess
    try:
        out = subprocess.check_output(
            ["blockdev", "--getsize64", dev], text=True
        ).strip()
        return int(out)
    except Exception:
        # 回退：读 sysfs
        name = os.path.basename(dev)
        with open(f"/sys/block/{name}/size") as f:
            sectors = int(f.read().strip())
        return sectors * 512


def scan(dev: str, chunk: int, out_path: str):
    size = get_size(dev)
    total_chunks = (size + chunk - 1) // chunk

    print(f"设备    : {dev}")
    print(f"容量    : {size} 字节 = {size / GiB:.2f} GiB")
    print(f"块大小  : {chunk / MiB:.0f} MiB")
    print(f"总块数  : {total_chunks}")
    print(f"输出    : {out_path}")
    print("-" * 60)

    bad_regions = []
    bad_chunks = 0
    read_errors = 0
    t0 = time.time()

    # 严格只读打开
    fd = os.open(dev, os.O_RDONLY)

    try:
        for i in range(total_chunks):
            offset = i * chunk
            length = min(chunk, size - offset)
            try:
                os.pread(fd, length, offset)
            except OSError as e:
                read_errors += 1
                bad_chunks += 1
                bad_regions.append({
                    "offset": offset,
                    "offset_gib": round(offset / GiB, 3),
                    "length": length,
                    "errno": e.errno,
                    "error": str(e),
                })
                print(f"  [ERR] {offset / GiB:10.3f} GiB  errno={e.errno} {e}")

            # 进度
            if (i + 1) % max(1, total_chunks // 40) == 0 or i + 1 == total_chunks:
                elapsed = time.time() - t0
                done = (i + 1) * chunk
                speed = done / elapsed / MiB if elapsed else 0
                pct = (i + 1) / total_chunks * 100
                print(f"  进度 {pct:5.1f}%  {speed:6.1f} MiB/s  "
                      f"坏块 {bad_chunks}  用时 {elapsed:6.1f}s")
    finally:
        os.close(fd)

    elapsed = time.time() - t0
    result = {
        "device": dev,
        "size_bytes": size,
        "size_gib": round(size / GiB, 3),
        "chunk_bytes": chunk,
        "total_chunks": total_chunks,
        "bad_chunks": bad_chunks,
        "bad_regions": bad_regions,
        "elapsed_sec": round(elapsed, 1),
        "avg_mib_s": round(size / elapsed / MiB, 1) if elapsed else 0,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }

    with open(out_path, "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print("-" * 60)
    print(f"完成：{elapsed:.1f}s  平均 {result['avg_mib_s']} MiB/s")
    print(f"坏块：{bad_chunks} 个，分布在 {len(bad_regions)} 个区域")
    print(f"结果已写入 {out_path}")
    return result


def main():
    ap = argparse.ArgumentParser(description="只读全盘扫描器")
    ap.add_argument("device", help="块设备路径，如 /dev/nvme0n1")
    ap.add_argument("--chunk-mib", type=int, default=32,
                    help="每块大小 MiB（默认 32）")
    ap.add_argument("--out", default="scan.json", help="输出 JSON 路径")
    args = ap.parse_args()

    if os.geteuid() != 0:
        print("需要 root 权限读取块设备", file=sys.stderr)
        sys.exit(1)

    scan(args.device, args.chunk_mib * MiB, args.out)


if __name__ == "__main__":
    main()
