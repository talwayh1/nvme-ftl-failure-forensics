# ESXi 8 独立主机 PCI 直通排错

面向 **ESXi 8.0 独立主机（无 vCenter）** 的 PCI 直通排错笔记。
本文的核心结论来自一次真实的 NVMe 直通失败排查。

---

## 一句话结论

> **`Passthru Capable: true` 不代表能直通。
> 必须检查设备的父 PCIe 根端口是否也可直通。**

---

## 典型错误链

```
Failed to generate predicates for pciPassthru0---invalid VM configuration
        ↓
Failed to find a suitable device for pciPassthru0
        ↓
Unreleased device: pciPassthru0
```

这三行出现在 `vmware.log` 里时，**先不要怀疑 vmx 格式**。

`AH` = Acquire Hardware，说明失败发生在**硬件筛选阶段**，
而不是配置解析阶段。配置解析失败会报 `Config file` 相关错误。

---

## 正确的排查顺序

### 第 1 步：确认设备本身可直通

```bash
esxcli hardware pci list | awk '/Address: 0000:02:00.0/,/^$/'
```

关注：

```
Passthru Capable: true        ← 设备本身 OK
Parent Device: PCI 0:0:1:1    ← 记下这个
Reset Method: Function reset  ← 有 reset 方法才能直通
```

### 第 2 步：确认父根端口可直通（决定性判据）

```bash
esxcli hardware pci list | awk '/Address: 0000:00:01.1/,/^$/'
```

关注：

```
Configured Owner: VMkernel
Passthru Capable: false       ← 如果是 false，到此为止
```

**父端口 `false` → 放弃直通，没有任何 vmx 写法能绕过。**

原因：直通要求把整个根端口的 MMIO/BAR 空间交给 VM，
但 VMkernel 自己要用那个根端口，所以拒绝。

### 第 3 步：只有前两步都通过，才去调 vmx

```bash
# 启用直通
esxcli hardware pci pcipassthru set -d 0000:02:00.0 -e true

# 验证
esxcli hardware pci pcipassthru list | grep 02:00.0
```

vmx 中需要：

```
pciPassthru0.present   = "TRUE"
pciPassthru0.deviceId  = "0x5216"
pciPassthru0.vendorId  = "0x1dbe"
pciPassthru0.systemId  = "0000:02:00.0"
```

**不要手写 `pciSlotNumber`**，让 ESXi 自己分配。

---

## 常见误判

| 误判 | 真相 |
|---|---|
| "vmx 格式错了" | 先看 `vmware.log` 里四行键值是否被加载。加载了就是硬件筛选问题 |
| "`pciSlotNumber` 冲突" | ESXi 会自动重分配，槽号几乎不是原因 |
| "内存预留不够" | 只影响启动，不影响 predicates 生成 |
| "swap 文件干扰" | 只影响内存预留，不影响 predicates |
| "`use64bitMMIO` 层级错" | 是 `pciPassthru0.use64bitMMIO`，但改对了也不解决问题 |

---

## 硬件版本要求

| 硬件版本 | PCIe 直通 |
|---|---|
| `vmx-08` 及更早 | ❌ 不支持 |
| `vmx-09` ~ `vmx-12` | ⚠️ 有限支持（PCI 而非 PCIe） |
| `vmx-13` 及以上 | ✅ 支持 PCIe 直通 |

查硬件版本：

```bash
grep virtualHW.version /vmfs/volumes/*/VM_NAME/VM_NAME.vmx
```

升级硬件版本（关机后）：

```bash
vmkfstools -U /vmfs/volumes/2T/VM_NAME/VM_NAME.vmx
```

---

## 卸载 VMFS 卷遇 `ref N`

```
Cannot deactivate volume: Resource busy (ref 91)
```

`ref N` 是**内核引用计数**，不是某个进程。检查顺序：

1. **coredump 是否指向该卷**
   ```bash
   esxcli system coredump file get
   esxcli system coredump file set -p /vmfs/volumes/2T/vmkdump/
   ```
2. **遍历所有 .vmx 的 ISO 引用**
   ```bash
   for f in /vmfs/volumes/*/*/*.vmx; do
     grep -H "fileName.*\.iso" "$f"
   done
   ```
3. **快照残留**
   ```bash
   find /vmfs/volumes/ -name "*-delta.vmdk" -o -name "*.vmsn"
   ```
4. 以上都干净 → **只能重启释放**

`ref N` 来自 VMFS 心跳/锁定机制（`healthd`、`vmkstoraged` 周期探测），
只要 ESXi 正常运行就存在，无法单独 kill。

---

## 替代方案：ESXi 上做不了底层诊断

想在 ESXi 里直接读 NVMe 裸信息，三条路都不通：

| 路线 | 结果 |
|---|---|
| VM 直通 | 父根端口不可直通时无解 |
| Python ctypes 下发 NVMe ioctl | `errno 38` ENOSYS，vmkernel 不实现 |
| `nvme-cli` / `smartctl` / `vmkfstools` | 均不存在或不支持裸设备 |

**结论：要读裸 NAND ID、错误日志页，必须物理拆盘接到 x86 Linux。**

---

## 检查清单

直通前逐项确认：

- [ ] `Passthru Capable: true`（设备）
- [ ] 父端口 `Passthru Capable: true` ← **最容易漏**
- [ ] `Reset Method` 不是 `none`
- [ ] VM 硬件版本 ≥ `vmx-13`
- [ ] 内存 100% 预留（`sched.mem.min = memSize`）
- [ ] 无 swap 文件（`sched.swap.derivedName` 不存在或指向可用卷）
- [ ] `esxcli hardware pci pcipassthru set -e true` 已执行
- [ ] 无其他 VM 占用该设备
