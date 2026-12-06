# 只读全盘扫描器

用于定位 NVMe/SATA SSD 的读失败区域，判断失效是**分散磨损**还是**成簇缺陷**。

## 为什么需要它

SMART 只告诉你"有多少次失败命令"，不告诉你**失败在哪些地址**。
坏块的**空间分布**才是判断成因的关键：

| 分布特征 | 含义 |
|---|---|
| 分散、随机、数量缓慢增长 | 正常磨损（wear-out） |
| 成簇、连续段、跨全盘 | 晶圆缺陷 / 封装不良 |
| 集中在特定区域 | 局部划伤或分区表损坏 |

## 安全原则

- **严格只读**：`os.open(dev, os.O_RDONLY)`，全程不写源盘
- **不中断**：遇到 `EIO` 记录偏移后继续，保证扫完全盘
- **可复现**：输出 JSON 含时间戳，多次扫描可对比增长速率

## 使用

```bash
# 1. 先卸载源盘
sudo umount /dev/nvme0n1* 2>/dev/null

# 2. 记录 SMART 快照
sudo smartctl -a /dev/nvme0n1 > smart_before.txt

# 3. 扫描（默认 32 MiB 块）
sudo python3 ssd_scan.py /dev/nvme0n1 --out scan_$(date +%m%d).json

# 4. 再记录一次 SMART
sudo smartctl -a /dev/nvme0n1 > smart_after.txt
```

## 输出示例

```json
{
  "device": "/dev/nvme0n1",
  "size_gib": 953.87,
  "chunk_bytes": 33554432,
  "bad_chunks": 23,
  "bad_regions": [
    {"offset_gib": 0.0, "errno": 5, "error": "[Errno 5] Input/output error"},
    {"offset_gib": 6.768, "errno": 5, "error": "[Errno 5] Input/output error"}
  ],
  "elapsed_sec": 2382.4,
  "avg_mib_s": 310.2
}
```

## 分析建议

```python
import json

d = json.load(open("scan_1206.json"))
regions = d["bad_regions"]

# 判断是否成簇：相邻区域间隔 < 128 MiB 视为同一簇
regions.sort(key=lambda r: r["offset_gib"])
clusters = []
for r in regions:
    if clusters and r["offset_gib"] - clusters[-1][-1]["offset_gib"] < 0.125:
        clusters[-1].append(r)
    else:
        clusters.append([r])

print(f"坏块 {len(regions)} 个，聚成 {len(clusters)} 簇")
for c in clusters:
    print(f"  {c[0]['offset_gib']:.3f} - {c[-1]['offset_gib']:.3f} GiB  ({len(c)} 块)")
```

## 风险提示

扫描濒死盘会**加速失效**。如果盘上还有未备份的数据：

1. **先备份**，再扫描
2. 或者只扫描未使用区域
3. 扫描期间不要对盘做任何写操作

本工具用于**已经备份完毕、准备报废取证**的盘。
