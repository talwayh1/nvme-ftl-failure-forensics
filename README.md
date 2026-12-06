# NVMe FTL 早期失效取证复盘：Dahua C900 PLUS 1TB (InnoGrit IG5216)

> 一块 91 天通电、写入仅 552 GB 的 NVMe SSD，在 5 天内坏块从 5 个涨到 23 个。
> 本仓库记录从现象、只读全盘扫描、硬件归因，到 ESXi PCI 直通失败根因的**完整可复现过程**。
>
> **免责声明**：本文档为硬件故障诊断的方法论记录。文中的命令与判断均为**只读**操作，
> 不包含任何会写坏源盘或影响保修取证的步骤。所有涉及固件刷写、量产工具的部分仅为
> **公开资料索引**，本仓库不提供固件、密钥或量产工具镜像。

---

## 目录

- [1. 结论先行](#1-结论先行)
- [2. 设备与身份](#2-设备与身份)
- [3. 现象与 SMART 取证](#3-现象与-smart-取证)
- [4. 只读全盘扫描](#4-只读全盘扫描)
- [5. 成因判定](#5-成因判定)
- [6. 处置：ESXi 上的 VM 迁移](#6-处置esxi-上的-vm-迁移)
- [7. ESXi PCI 直通的失败解剖](#7-esxi-pci-直通的失败解剖)
- [8. 三条被封死的诊断路线](#8-三条被封死的诊断路线)
- [9. 主控逆向可行性（公开资料层）](#9-主控逆向可行性公开资料层)
- [10. 报废判定与建议](#10-报废判定与建议)
- [11. 复现清单](#11-复现清单)

---

## 1. 结论先行

| 项目 | 结论 |
|---|---|
| 故障性质 | **早期失效（infant mortality）**，非磨损寿命耗尽 |
| 严重度 | **S 级 — 建议报废 / 优先保修**，不再存放任何数据 |
| 主控状态 | 存活。SMART 仍能应答 3000 万次读操作统计，FTL 逻辑层损坏而非主控物理损坏 |
| 数据 | 已 100% 迁移，无丢失 |
| 可否续用 | 可实验性救盘（重建 FTL），但**原数据必丢**，不建议承载数据 |
| 保修注意 | **不要格式化**。格式化可能使盘掉入 `MN-5216` ROM 模式，影响取证与保修判定 |

核心事实：

- 通电 **2185 小时（91 天）**，通电次数 **仅 6 次**
- 总写 **552 GB**，总读 **5412 GB**，读:写 ≈ **47.7:1**
- 估算 P/E < **1**，远低于 3D TLC 的 1000–3000 次额定寿命
- 坏块 **23 个，集中在 8 个区域**，5 天内数量增长约 **4 倍**

> 一块几乎没写过东西的盘，在三个月内出现全局性读失败 —— 这是**主控固件缺陷**的
> 典型特征，不是用户使用导致。详见第 5 节的结构性判据。

---

## 2. 设备与身份

```
型号      Dahua C900 PLUS M.2 2280 NVMe 1TB SSD
序列号    33980900009743A8
固件版本  2.1.       （大华自有版本号，非英韧公版）
主控      InnoGrit IG5216  "Shasta+"
PCI ID    0x1dbe:0x5216
颗粒      美光 96 层 3D TLC（产品页标"长江颗粒"，多数批次实为美光 B47R）
ECC       LDPC
接口      PCIe Gen3 x4 @ 8 GT/s
```

主控规格（来自 InnoGrit 公开产品页）：

| 项目 | 参数 |
|---|---|
| 架构 | Dual ARM Cortex-R5 |
| 通道 | 4CH × 4CE |
| NAND 速率 | up to 1200 MT/s |
| DRAM | **DRAM-less**，依赖 HMB |
| 调试口 | 1 × UART、1 × JTAG、1 × SPI Master、2 × SMBus/I2C |
| 封装 | 256-ball 10×10mm TFBGA / 198-ball 7×11mm TFBGA |

> **DRAM-less 是个关键线索**。无本地 DRAM 意味着 FTL 映射表必须走主机内存缓冲（HMB），
> 且映射表的持久化高度依赖 NAND 上的 checkpoint 区域。HMB 链路异常或上下电时序不当
> 会直接造成映射表损坏 —— 这与"通电仅 6 次却已损坏"高度吻合。

---

## 3. 现象与 SMART 取证

原始 SMART 关键项：

| 属性 | 值 | 解读 |
|---|---|---|
| Health | OK | 固件自评仍为正常，**不可信** |
| Reallocated Sectors | **14** | 已有重映射发生 |
| Power On Hours | **2185** (91 天) | 使用时间很短 |
| Power Cycle Count | **6** | 几乎没关机过 |
| Total Read | **5412 GB** | — |
| Total Written | **552 GB** | 写入量极低 |
| Temperature | **43 °C** | 正常 |
| Failed Commands | **100**（99 读 / 0 写） | 读失败远多于写 |
| Write Failures | **0** | 写通道尚未崩 |
| Read Commands | 30,406,782 | — |
| Write Commands | 637,011 | 读写比 47.7:1 |

**关键观察**：

1. 写失败为 **0** —— 盘还"活着"，读路径在报错而不是整盘掉线。
2. 读失败 99 次而写失败 0 次 —— 典型的 **NAND 读重试失败**，不是写入通道问题。
3. 读写比 47.7:1 说明这是 **读多写少** 的负载（VM 镜像 / 系统盘），
   写入摊薄后 NAND 的编程压力极小。

---

## 4. 只读全盘扫描

扫描原则：**只读、不写源盘、扫描期间不跑任何 VM**。

范围：`0 .. 1024207094272` 字节 = **953.87 GiB**
速率：276 → 310 MiB/s
耗时：**39.7 分钟**

### 坏块分布

| 偏移 (GiB) | 坏块数 | 特征 |
|---|---|---|
| 0.000 / 0.003 / 0.006 | 3 | 间距 3 MiB，位于 MBR/GPT 区 |
| 6.768–6.873 | 6 | 连续 105 MiB 段 |
| 11.091–11.108 | 3 | 连续 17 MiB |
| 16.151–16.152 | 2 | 相邻 |
| 232.907–232.908 | 2 | 相邻 |
| 283.881–283.890 | 3 | 集中 9 MiB |
| 345.601 | 1 | 孤立 |
| 898.801–898.807 | 3 | 相邻 6 MiB |

**合计 23 个坏块 / 8 个区域。**

### 分布特征的正确读法（修订）

早期版本把"6/8 区域为连续段"读作"晶圆缺陷"，这个读法是错的。
连续段只是说坏块在**该区域内**相邻，不等于坏块在**全盘范围内**成簇。

真正的分布特征要看区域之间的间距：

```
区域位置(%容量): 0.0  0.7  1.2  1.7  24.4  29.8  36.2  94.2
相邻间距(%):        0.7  0.5  0.5  22.7   5.3   6.5  58.0
```

**最大间距 58%**，且 36.2% 到 94.2% 之间是大片空白。
若是单点晶圆缺陷，坏块应聚成少数几个邻接簇，不会这样均匀铺满整个逻辑地址空间。

### 错误增长时间线

```
12-01  5 次错误
12-06  27 次错误
12-06  扫描新增 898 GiB 区域
```

**5 天内增长约 4 倍**，且扫描本身又暴露了新的失效区域 —— 失效在**加速**。
这是判定"必须立即停用"的硬指标：早期失效的失效速率是单调上升的，
不存在"稳定在某个坏块数"的可能。

---

## 5. 成因判定

### 排除：磨损

| 判据 | 数据 | 结论 |
|---|---|---|
| 总写入 | 552 GB | 对 1TB 盘的 TBW 来说可忽略 |
| 估算 P/E 循环 | < 1 | 额定 1000–3000 次 |
| 通电次数 | 6 | 无频繁上下电磨损 |

**磨损（wear-out）被彻底排除。**

### 四项结构性判据

判断失效发生在 NAND 层还是 FTL 层，有三个直接可读的 SMART 字段和一个分布特征。

| 判据 | 实测值 | 若为 NAND 物理坏块，应观察到 | 是否吻合 |
|---|---|---|---|
| 失败的不对称性 | 读失败 99 / **写失败 0** | 写路径会命中同一块 → program fail > 0 | ❌ 严重不符 |
| 重分配扇区数 | **14** | 每个物理坏块必须重映射 → 应 ≥ 23 | ❌ 严重不符 |
| 空间分布 | 8 区域散布 0%–94%，最大间距 58% | 聚成少数物理邻接簇 | ❌ 不符 |
| 增长速率 | 5 天涨 4 倍 | 渐进增长，不会翻倍 | ❌ 不符 |

**四项判据全部与"NAND 物理坏块"相矛盾。**

第二项尤其关键：若真有 23 个物理坏块，FTL 必然把它们重映射到备用块池，
SMART 里的重分配计数不可能只有 14。**既然只有 14，说明大部分失败从未
被 FTL 识别为物理坏块** —— 失败发生在映射层，不是 NAND 层。

### 结论：FTL 映射表损坏

这块盘的 NVMe 主控是 **InnoGrit IG5216**，官方产品简报明确写明：

- DRAM-less 架构，**支持 HMB（Host Memory Buffer，主机内存缓存）**
- HMB 支持 2 个 namespace
- HMB 数据完整性保护

DRAM-less 意味着主控没有自己的 DRAM 存放映射表，而是把映射表缓存在**主机内存**里，
由主控周期性把快照（checkpoint）写进 NAND 作为冗余。
**两次 checkpoint 之间的映射增量，只存在于主机内存中。**

失效链如下：

```
某次掉电 / HMB 内容流失
    ↓
增量映射丢失，NAND 上只剩旧 checkpoint
    ↓
FTL 用旧映射 + 正向重放重建
    ↓
部分逻辑地址指向已作废的物理页
    ↓
读该地址 → ECC 过不了 → Medium Error（123 次 / 56 LBA）
    ↓
写该地址 → 重新分配物理页 → 成功（写失败 = 0）
    ↓
每轮重建都在扩大受损映射范围 → 5 天涨 4 倍
```

**为什么错误必然散落全盘**：因为映射表本身就是一个**全局数据结构**。
它一旦损坏，错误会均匀散布在整个逻辑地址空间 —— 与实测的 8 个区域
分布在 0%–94% 完全吻合。物理坏块不会这样，物理坏块只会待在晶圆的某一处。

### 可疑的放大器：定制固件

固件版本号是 `Revision: 2.1.`，这不是英韧（InnoGrit）的公版编号，是大华的自有版本。
厂商在定制 DRAM-less 固件时，若改动了 checkpoint 策略，或 HMB 分配失败后的
回退逻辑（fallback）有缺陷，就会让这个失效模式变得容易触发。

这块盘平均每 15 天才断电一次（2185 小时 / 6 次），掉电次数极少却已经出现失效，
说明容错窗口设计得可能过于激进 —— 正常设计的 DRAM-less 盘在偶发掉电下不应出现
永久性映射损坏。

### Medium Error 统计

```
123 次 Medium Error
 56 个不同 LBA
 11 个区域
```

Medium Error 表示主控尝试了所有 ECC / read-retry 手段仍然读不出正确数据。
注意它是**恢复失败**的信号，不是**物理坏块**的信号 —— 一个指向作废物理页的
映射项，每次被访问都会产生一次 Medium Error，同一个 LBA 被反复读就会反复计数。
这解释了为什么 56 个 LBA 产生了 123 次错误。

---

## 6. 处置：ESXi 上的 VM 迁移

坏盘上是 ESXi 的 VMFS-6 数据存储。处置流程：

### 6.1 前置约束

- 迁移完成前**不删除旧盘任何数据**
- 生产 VM **不做 PCI 直通**（全部走 `vmw_ahci`）
- ISO 镜像必须落到新卷 `2T` 且通过官方校验值

### 6.2 迁移结果

5 台 VM 全部克隆到 `2T` 卷：

| 原 ID | 新 ID | 名称 | IP | 状态 |
|---|---|---|---|---|
| 57 | VM68 | ubuntu-template-2T | — | 模板（关机） |
| 62 | VM69 | home-ubuntu1 | 192.168.50.97 | 诊断执行点 |
| 63 | VM71 | home-ubuntu2-docker | 192.168.50.240 | 11 个 redroid 容器 |
| 65 | VM70 | home-ubuntu3-mi | 192.168.50.61 | 180 GB |
| 64 | VM73 | kali-linux | — | 500 GB（关机） |

新的 `2T` 卷：VMFS-6，1.8 TB 总容量 / 504.9 GB 已用 / 27%。

### 6.3 克隆后的问题：VM71 启动完成但零端口

这是 VM 克隆最容易踩的坑，值得单列。

**表象**：VM71 克隆后能启动、能进系统，但所有网络端口消失（`node down`）。

**排除法走过的弯路**：
- 查 VirtualBox/VMware 网卡型号 —— 无关
- 查系统 systemd-networkd 状态 —— 无关
- 查 vmxnet3 驱动 —— 实际是 `e1000e`，无关

**真实根因（三层叠加）**：

1. **`multipathd` 抢占磁盘**。克隆出来的 VMware 磁盘同时被 multipathd 和设备驱动认领，
   导致根分区 I/O 间歇性阻塞，网络服务起不来。
2. **netplan 绑定了旧 MAC**。`/etc/netplan/50-cloud-init.yaml` 里是
   `match: macaddress: <旧MAC>` —— 克隆后 MAC 变了，网卡匹配失败，配置无处可用。
3. **cloud-init 重新接管网络**。即使改了 netplan，cloud-init 下一轮又会覆盖回去。

**修复动作（三步）**：

```bash
# 1. 根源：禁掉 multipathd
systemctl disable --now multipathd multipathd.socket

# 2. netplan 去 MAC 绑定（保留 dhcp4/dhcp6，删掉 match 段）
#    /etc/netplan/50-cloud-init.yaml
#    match: macaddress: <旧MAC>   ← 删除这行

# 3. 禁用 cloud-init 网络接管
#    /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
#    写入：network: {config: disabled}

# 4. 移除 fstab 中无效的 binderfs 挂载（redroid 相关残留）
```

**为什么原镜像没有这个问题**：原 VM 的 MAC 就是 netplan 里写的那个，
cloud-init 也不会在已初始化的实例上重新配置。克隆**同时破坏了 MAC 匹配和
cloud-init 的实例标识**，两个条件一起失效才暴露。

---

## 7. ESXi PCI 直通的失败解剖

这是本次最有价值的**新发现**，也是一个容易浪费时间 2 小时的技术陷阱。

### 7.1 目标

想让 VM69 直通这块 NVMe，好在虚拟机里跑 `nvme` / `ssd-flash-id` 读裸 NAND ID 与错误日志页。

### 7.2 一步步的失败与排除

**第一步：卸载 VMFS 卷 → 失败，`ref 91`**

```
Cannot deactivate volume: Resource busy (ref 91)
```

91 个内核引用持有着这个卷。先查了所有可能的持有者：

- `vmkdump`（coredump 目标）—— 已切换到 `2T` 卷，排除
- ISO 挂载残留 —— 遍历所有 `.vmx` 无引用，排除
- 隐藏快照 —— 无，排除

**结论**：`ref 91` 是 VMFS 的**心跳/锁定机制**在正常运行时持有的内核引用数，
不是某个可以 kill 掉的进程。`healthd` 在 23:34 仍在写日志、`vmkstoraged` 周期探测 ——
只要 ESXi 正常运行，这些引用就存在。

**唯一解法是重启。**

**第二步：重启释放引用 → 成功**

关掉全部 5 台 VM → `reboot` → 等待约 4 分钟主机回来。
重启后卷不再自动挂载，`ref 91` 消失。

**第三步：启用直通 → 标记成功但 VM 起不来**

```bash
esxcli hardware pci pcipassthru set -d 0000:02:00.0 -e true
# 查询确认：0000:02:00.0    true
```

标记成功了。VMX 里写：

```
pciPassthru0.present     = "TRUE"
pciPassthru0.deviceId    = "0x5216"
pciPassthru0.vendorId    = "0x1dbe"
pciPassthru0.systemId    = "0000:02:00.0"
```

**vmware.log 显示这四行全部被正确加载**（第 231–234 行），
`pciSlotNumber` 也由系统自动分配为 224。**vmx 语法完全没问题**。

然后：

```
2026-12-07T00:15:22.266Z In(05) vmx - AH Failed to generate predicates
    for pciPassthru0---invalid VM configuration.
2026-12-07T00:15:22.266Z In(05) vmx - AH Failed to find a suitable device for pciPassthru0
2026-12-07T00:15:22.374Z In(05) vmx - AH Unreleased device: pciPassthru0
```

`AH` = Acquire Hardware。设备在**硬件筛选阶段**就被拒绝，不是配置解析失败。

### 7.3 真正的根因

```
$ esxcli hardware pci list | awk '/Address: 0000:02:00.0/,/^$/'
Address: 0000:02:00.0            ← 这块 NVMe
Passthru Capable: true           ← 设备本身可直通 ✓
Parent Device: PCI 0:0:1:1       ← 关键
Dependent Device: PCI 0:2:0:0
FPT Sharable: true
Reset Method: Function reset

$ esxcli hardware pci list | awk '/Address: 0000:00:01.1/,/^$/'
Address: 0000:00:01.1            ← 它的父根端口
Configured Owner: VMkernel
Current Owner: VMkernel
Passthru Capable: false          ← 父端口不可直通 ✗
FPT Sharable: false
```

**这块 NVMe 挂在 `0000:00:01.1` 这个 PCIe 根端口下面，
而该根端口由 VMkernel 独占、`Passthru Capable: false`。**

ESXi 8 不允许把挂在"不可直通的根端口"下的设备直通给虚拟机 ——
因为直通意味着要把整个根端口的 MMIO/BAR 空间交给 VM，
而 VMkernel 自己还要用那个根端口。

**这就是 `Failed to generate predicates` 的真正含义：不是 vmx 写错了，
是 ESXi 在生成"设备是否满足直通条件"的谓词时，发现父端口不满足。**

### 7.4 试过并排除的补救手段

| 手段 | 结果 |
|---|---|
| 重启释放 `ref 91` | ✅ 卷成功卸载 |
| `esxcli ... pcipassthru set -e true` | ✅ 标记成功，但不足以通过筛选 |
| 手写 vmx `pciPassthru0.*` | ❌ predicates 失败 |
| 删除 `sched.swap.derivedName`（swap 指向坏盘卷） | ❌ 同一错误 |
| 设置内存 100% 预留（`memoryReservationLockedToMax`） | ❌ 同一错误 |
| 删除 `pciSlotNumber` 让系统重分配（→224） | ❌ 同一错误 |
| 换 VM70（另一个 VM）测试 | ❌ 同样被拒 |
| `esxcli` 官方 API 添加设备 | 无此命令 |

### 7.5 教训

> **`Passthru Capable: true` 只说明这块卡本身能直通，
> 不代表它挂在能直通的父端口下。真正的判据要往上看一层父设备。**

这个检查只需要一条命令：

```bash
# 查设备的父端口
esxcli hardware pci list | awk '/Address: <设备地址>/,/^$/' | grep "Parent Device"
# 再查父端口是否 Passthru Capable: true
esxcli hardware pci list | awk '/Address: <父地址>/,/^$/' | grep "Passthru Capable"
```

如果父端口是 `false`，**所有 vmx 调试都是无用功**，直接放弃直通路线。

---

## 8. 三条被封死的诊断路线

想在 ESXi 上直接读 NVMe 裸信息，三条路都试过了：

### 路线 A：VM 直通

**结果**：❌ 父根端口 `0000:00:01.1` 不可直通（见第 7 节）

### 路线 B：ESXi 侧 Python 下发 NVMe ioctl

ESXi 有 `/bin/python` 和 `/bin/python3`（无 perl）。直接用 ctypes 对块设备下发
NVMe passthrough ioctl：

```python
# libc.so.7 不存在，改 CDLL(None) 走 syscall
libc = ctypes.CDLL(None, use_errno=True)
# 对 /vmfs/devices/disks/t10.NVMe____... 下发 NVME_IOCTL_ADMIN_CMD
```

**结果**：❌ `errno 38` — **ENOSYS（Function not implemented）**

vmkernel 的块设备层**不实现 Linux 的 NVMe passthrough ioctl**。
`/vmfs/devices/char/vmkdriver/nvdManagement` 存在但没有暴露 ioctl 接口。
这条路是彻底堵死的。

### 路线 C：vmkfstools / nvme-cli

ESXi 上：

- `vmkfstools --help | grep -E "nvme|scsi|raw"` → **无输出**，不支持裸设备访问
- 无 `nvme-cli`、无 `smartctl`
- 只有 `lspci`

**结果**：❌ 没有可用工具

### 结论

**ESXi 不是做 NVMe 底层诊断的平台。** 要读裸 NAND ID 和错误日志页，
必须物理拆盘接到通用 x86 Linux 上。

---

## 9. 主控逆向可行性（公开资料层）

> 以下仅为公开资料的**索引与方法说明**。
> 本仓库不包含固件、密钥、量产工具镜像，也不提供任何绕过保修的手段。

### 9.1 三层结论

| 层面 | 结论 |
|---|---|
| **协议层** | 已经公开。InnoGrit 厂商命令集在社区有完整文档，可直接使用 |
| **工具层** | Linux 下有开源工具支持 IG5216（见下），可通过 NVMe ioctl 读裸 NAND ID |
| **物理层** | UART / JTAG / SPI 调试口在芯片规格上有，物理上可行但需要拆焊设备 |

**不需要真正"逆向固件"** —— 公开的厂商协议已经够用。

### 9.2 公开工具索引

| 项目 | 用途 |
|---|---|
| [pseudolabel/ssd-flash-id](https://github.com/pseudolabel/ssd-flash-id) | **原生支持 IG5216**，通过 NVMe ioctl 读裸 NAND ID，无需拆盘 |
| [Egorich-print/netac-nv7000-recovery](https://github.com/Egorich-print/netac-nv7000-recovery) | IG5236 unbrick，`docs/protocol.md` 含厂商命令集 |
| [DeuZLorD/universal_ssd_flash_tool](https://github.com/DeuZLorD/universal_ssd_flash_tool) | MPTool CLI 封装 |

### 9.3 厂商命令集要点（公开来源）

主控通过 NVMe Admin Command 接收厂商自定义命令，厂商标记写在 `cdw14` / `cdw15`：

```
cdw14 = 'GRIT' (0x54495247)
cdw15 = 'INNO' (0x4F4E4E49)
```

关键操作序列：

| 步骤 | 命令 | 说明 |
|---|---|---|
| 识别 | `Identify CNS=1` | 读 ROM / programmer / rdisk 三种状态 |
| 进恢复模式 | `0xF7 cdw12=1` | recovery 模式 |
| 下载 loader | `0x11` + `NSUID=0xFFFFFFFF` + `cdw10=NUMD=(len-1)>>2` | 20 KB loader |
| 提交 | `0x10 cdw10=0x19` | Commit |
| 刷 programmer | `0x11` + `0x10` | **626,688 字节** |
| DDR 训练 | `0xE4 cdw12=3` | — |
| 读 mpinfo | `0xF2 cdw10=0x400` | 返回 `INMW…` |
| **重建 FTL** | `0xE4 cdw12=1` (BrandNew) / `0xE4 cdw12=5` (RemoveCheckFtlBuild) | **会清空映射表** |
| 刷 runtime FW | `0x11`、`0xE5`、`0x10`，`NSID=0` | **888,832 字节** |
| 收尾 | `0xD0`、`0xE4 cdw12=1` | SmartClean + BrandNew |

> ⚠️ **完成后必须整盘断电重新上电，warm reboot 无效。**

### 9.4 三态识别示例

| 状态 | 标识 |
|---|---|
| ROM | `SN=SSD-5236 / MN=MN-5236 / FR=2.0.0.3` |
| programmer | `SN=SSD-DRAM-120216-V / INNOGRIT / 3.S.J.11` |
| rdisk | `SN=SSD-DRAM-120216-F / INNOGRIT / 3.S.J.11` |

如果 `Identify CNS=1` 返回 `MN-5216` 且容量显示 **2.1 GB**，
说明盘已掉入 ROM/programmer 模式 —— 这种状态下刷固件恢复概率较大。

### 9.5 现实限制（必须说清）

1. **`0xE4 cdw12=5` 重建 FTL 会清空整个映射表**。
   盘能当新盘用，但**原数据 100% 丢失**，没有任何恢复可能。
2. **如果主控物理损坏，所有软件方法全部无效**。
   本盘的判据是 SMART 仍能应答 3100 万次操作统计 —— 说明主控没死，
   当前更像 FTL 逻辑层损坏，所以软件救盘**有**理论可能。
3. **PC-3000 不支持 Innogrit**。查 [ACE Lab 官方支持列表](https://blog.acelab.eu.com/pc-3000-ssd-list-of-supported-ssd-drives-regularly-updated.html)
   确认无 Innogrit / IG52 系列 —— 不要抱有"送专业实验室用 PC-3000 直接修好"的幻想。
4. **专业数据恢复实验室报价**（仅作参考）：
   - Level 1（芯片级基础操作）：$250–$350
   - Level 3（MCU 转移）：$950–$2000

---

## 10. 报废判定与建议

### 判定：S 级报废

| 判据 | 依据 |
|---|---|
| 早期失效 | 91 天 / 6 次通电 / 写入 552 GB，P/E < 1 |
| 失效在加速 | 5 天增长 4 倍，扫描又发现新区域 |
| 分布全局化 | 8 个区域跨越 0–898 GiB 全地址空间 |
| 失效在映射层 | 读失败 99 / 写失败 0，重分配仅 14 —— 指向 FTL 而非 NAND |
| 介质错误 | 123 次 Medium Error / 56 LBA，恢复失败信号 |

### 建议

1. **立即停用，不再存任何数据。**
2. **优先走保修**。这是最有说服力的场景：写入 552 GB、P/E < 1 就出现
   全局性读失败，属于**固件级缺陷**而非使用损耗，厂商责任明确。
3. **不要格式化**。格式化可能让盘掉入 `MN-5216` ROM 模式，
   改变 `Identify` 返回值，**影响保修取证**。保持现状送修。
   更关键的是：格式化会重写 checkpoint，**固件缺陷的现场证据就此消失**。
4. **不要试图重建 FTL 后继续使用**。重建 FTL 能让盘重新可用，
   但原映射表全丢、数据必毁；且未修复的 checkpoint 缺陷会再次发作。
   若只想刷回可用状态作实验，必须接受"随时再坏"的前提。
5. 若要取下存放，**断电保存**（不要长期通电待机）。

### 救盘（实验性，可选）

如果只是想验证技术、不在乎数据：

1. 物理拆盘到 x86 Linux
2. `nvme id-ctrl` 确认当前状态
3. `ssd-flash-id` 读裸 NAND ID，验证颗粒是否如宣传
4. `nvme error-log` 导出完整错误日志页
5. 若确认 FTL 损坏且 NAND 健康，可用 `0xE4 cdw12=5` 重建 FTL
6. **重建后盘中数据全部丢失**，仅可作为小容量盘实验使用

---

## 11. 复现清单

### 只读扫描（任何 Linux）

```bash
# 只读全盘扫描，不写源盘
# 分块读取 + 记录读失败位置
python3 ssd_scan.py /dev/nvme0n1
```

扫描时必须保证：

- [ ] 源盘**不挂载**、不跑 VM
- [ ] 只读打开（`O_RDONLY`）
- [ ] 记录失败偏移与时间戳，用于计算增长速率

### ESXi 直通前必须先查

```bash
# 1. 设备可直通吗
esxcli hardware pci list | awk '/Address: 0000:XX:XX.X/,/^$/' | grep -E "Passthru|Parent"

# 2. 父端口可直通吗  ← 决定性判据
PARENT=$(esxcli hardware pci list | awk '/Address: 0000:XX:XX.X/,/^$/' \
         | grep "Parent Device" | awk '{print $3}')
esxcli hardware pci list | awk "/Address: 0000:${PARENT#0000:}/,/^\$/" \
         | grep "Passthru Capable"
```

父端口为 `false` → **放弃直通，直接拆盘**。

### 卸载卷遇 `ref N`

`ref N` 是内核引用计数，不是进程。检查顺序：

1. `esxcli system coredump file get` —— coredump 是否指向该卷
2. 遍历所有 `.vmx` 中的 ISO 引用
3. 快照残留
4. 以上都干净 → **只能重启释放**

---

## 附录：本仓库不包含的内容

出于合规与安全考虑，本仓库**故意不包含**：

- 任何固件文件（`programmer` / `runtime FW`）
- 任何密钥、序列号生成器
- MPTool 二进制镜像
- 可用于绕过厂商保修判定的工具

上述内容请在对应开源项目的官方仓库获取，并自行承担使用责任。

---

*记录时间：2026-12-06 / 2026-12-07*