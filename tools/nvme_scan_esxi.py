#!/usr/bin/env python3
"""
NVMe 坏块只读扫描器（ESXi 版）
================================
在 ESXi 上用只读方式逐块读取整盘，记录 EIO/读失败位置。

设计原则：
- O_RDONLY 打开，绝不写入盘（保护固件缺陷现场）
- 分块顺序读，记录每次失败对应的 LBA 区间
- 输出 JSON 供后续分析，同时打印进度

用法（在 ESXi 上）：
    /bin/python3 nvme_scan.py /dev/disks/<naa> [chunk_mb] [max_gb]

注意：ESXi 的 python 是精简版，仅用标准库。
"""

import os
import sys
import json
import time
import errno

def scan(dev, chunk_mb=4, max_bytes=None, out_path=None):
    chunk = chunk_mb * 1024 * 1024
    result = {
        "device": dev,
        "chunk_bytes": chunk,
        "start_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "size_bytes": None,
        "bytes_read_ok": 0,
        "chunks_total": 0,
        "chunks_failed": 0,
        "failures": [],
        "duration_s": None,
        "status": "running",
    }

    try:
        fd = os.open(dev, os.O_RDONLY)
    except OSError as e:
        result["status"] = "open_failed"
        result["error"] = "%s: %s" % (errno.errorcode.get(e.errno, "E?" + str(e.errno)), e.strerror)
        print(json.dumps(result, ensure_ascii=False))
        return result

    try:
        result["size_bytes"] = os.lseek(fd, 0, os.SEEK_END)
        total = result["size_bytes"]
        if max_bytes:
            total = min(total, max_bytes)
        result["scan_bytes"] = total
        n_chunks = (total + chunk - 1) // chunk
        result["chunks_total_planned"] = n_chunks

        t0 = time.time()
        off = 0
        idx = 0
        while off < total:
            n = min(chunk, total - off)
            idx += 1
            try:
                os.lseek(fd, off, os.SEEK_SET)
                buf = os.read(fd, n)
                if len(buf) != n:
                    raise IOError("short read %d/%d" % (len(buf), n))
                result["bytes_read_ok"] += n
            except OSError as e:
                result["chunks_failed"] += 1
                result["failures"].append({
                    "lba_offset_bytes": off,
                    "offset_gib": round(off / (1024.0**3), 4),
                    "length": n,
                    "errno": e.errno,
                    "errno_name": errno.errorcode.get(e.errno, "E?" + str(e.errno)),
                    "strerror": e.strerror,
                })
                # 逐 512B 细分，定位精确失败扇区
                sub = 512
                bad_sub = []
                for s in range(0, n, sub):
                    try:
                        os.lseek(fd, off + s, os.SEEK_SET)
                        b = os.read(fd, min(sub, n - s))
                        if len(b) != min(sub, n - s):
                            raise IOError("short")
                    except OSError:
                        bad_sub.append(off + s)
                if bad_sub:
                    result["failures"][-1]["bad_sectors"] = bad_sub[:256]
                    result["failures"][-1]["bad_sector_count"] = len(bad_sub)
            off += n

            if idx % 2000 == 0:
                el = time.time() - t0
                pct = 100.0 * off / total if total else 0
                sys.stderr.write("  %5.1f%%  %.2f GiB  failed=%d  %.0fs\n" % (
                    pct, off / (1024.0**3), result["chunks_failed"], el))
                sys.stderr.flush()

        result["duration_s"] = round(time.time() - t0, 1)
        result["status"] = "complete"
    finally:
        os.close(fd)

    result["end_time"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if out_path:
        with open(out_path, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
    return result


if __name__ == "__main__":
    dev = sys.argv[1] if len(sys.argv) > 1 else None
    if not dev:
        sys.stderr.write("usage: nvme_scan.py <device> [chunk_mb] [max_gb]\n")
        sys.exit(2)
    chunk_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    max_bytes = int(float(sys.argv[3]) * (1024**3)) if len(sys.argv) > 3 else None
    r = scan(dev, chunk_mb, max_bytes, "/tmp/nvme_scan_result.json")
    print(json.dumps(r, indent=2, ensure_ascii=False))
