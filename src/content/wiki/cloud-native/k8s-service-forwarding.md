---
title: "k8s Service 转发机制"
domain: "cloud-native"
domainLabel: "云原生"
created: "2026-11-14"
updated: "2026-12-06"
type: "concept"
tags:
  - "Kubernetes"
  - "网络"
  - "架构"
sources:
  - "https://kubernetes.io/docs/concepts/services-networking/service/"
  - "https://kubernetes.io/docs/reference/networking/virtual-ips/"
  - "https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/"
confidence: "high"
summary: "ClusterIP 是一块从未在网络上\"存在\"过的虚拟地址——它只存在于发起连接那台机器的内核规则里，由 kube-proxy 事先写好，负责把\"目标 = ClusterIP\"的包改写成\"目标 = 某个 Pod IP\"。转发按包进行，不看语义，也不记历史。"
---
## 一句话本质

**ClusterIP 是一块从未在网络上"存在"过的虚拟地址**——它只存在于发起连接那台机器的内核规则里，由 kube-proxy 事先写好，负责把"目标 = ClusterIP"的包改写成"目标 = 某个 Pod IP"。**转发按包进行，不看语义，也不记历史。**

## 一、ClusterIP 的物理实现

```
ClusterIP            = 一块假地址（不属于任何网卡，ping 不通，集群外不可达）
kube-proxy           = 在每个节点上编程内核规则（iptables 或 IPVS 模式）
Endpoints/EndpointSlice = 规则里的"候选后端名单"
```

**iptables 模式的规则链**（概率递减实现等权）：

```
KUBE-SERVICES                      匹配「目的 IP == ClusterIP」
   └→ KUBE-SVC-X7F2K               这个 Service 的选后端逻辑
        ├─ 33% 概率 → KUBE-SEP-AAA     -m statistic --mode random --probability 0.333
        ├─ 50% 概率 → KUBE-SEP-BBB     （在剩余里再取一半）
        └─ 100%     → KUBE-SEP-CCC
每个 KUBE-SEP-* 的动作为：DNAT --to-destination <PodIP>:<Port>
```

**IPVS 模式**：用内核 IPVS 做 LB，支持 `rr`/`lc`/`sh`（source hash）等调度算法，性能更好，大规模 Service 下规则管理成本更低。

> 关键：**选择是"按包随机"的，没有任何字段携带"这个请求属于哪个会话"**。所以 Service 只能回答"发给哪个 Pod"，不能回答"发给持有该状态的 Pod"。

## 二、conntrack：为什么"选一次定终身"

```
SYN 包 → 匹配 KUBE-SVC 随机规则 → DNAT 改写目标 → conntrack 建表项
                                                    ↓
                      表项内容：原目标 ClusterIP:Port → 实际 PodIP:Port
后续所有包 → 直接查 conntrack → 按表项走 → **不再过随机规则**
```

由此推出两条实用结论：

| 结论 | 含义 |
|---|---|
| **一条 TCP 连接生命周期内后端固定** | 不会"中途跳到别的副本"；出问题一定是**建连时**打偏 |
| **重连 = 新 conntrack 条目 = 重新抽签** | 随机模式下重试**可能**碰对；用了 ClientIP 亲和则永远打同一个错副本 |

> 排障判据：现象若是"连上就失败/连上后立刻异常"，怀疑**建连打偏**；若是"用了一会儿才断"，怀疑**空闲超时或连接被处决**（见 [长连接在中间层的生命周期](/wiki/cloud-native/long-connection-lifecycle)）。

## 三、Endpoints 与 headless：怎么"点对点"打到某个 Pod

| 形态 | 行为 |
|---|---|
| 普通 Service（有 ClusterIP）| kube-proxy 写规则，**随机**转发 |
| **Headless**（`clusterIP: None`）| **不写任何 iptables 规则**，DNS 直接返回后端 IP 列表，由客户端自己选 |
| **无 selector 的 Service + 手工 Endpoints** | Endpoints 里填什么 IP 都行（**甚至可以是集群外地址**）→ 可精确指向单个 Pod |

**"精确指向单副本"的标准做法**：

```
创建 Headless Service（clusterIP: None）
   + 手工 Endpoints { IP: <目标 Pod IP>, Port: <端口> }
   → ingress-controller 读 Service→Endpoints → upstream 只有这一个后端 → 点对点
```

代价与边界：

- **Pod IP 是易变的**：Pod 重建/驱逐/滚动更新后地址就变了，账本里的地址会指向不存在的 Pod
- 对象膨胀：每个"点对点路由"需要 Ingress + Service + Endpoints 三个对象；controller 的 model 是**全量重建**的，对象越多重建越重

## 四、sessionAffinity：为什么它常常救不了有状态路由

```yaml
spec:
  sessionAffinity: ClientIP      # 只有 None / ClientIP 两种
  sessionAffinityConfig:
    clientIP:
      timeoutSeconds: 10800      # 默认 3 小时
```

**原理**：按**客户端源 IP** 哈希，固定落同一副本。

**粒度错位**（最常见的失效原因）：

| | 按什么分 |
|---|---|
| Service 亲和 | **客户端源 IP**（你从哪来）|
| 实际需求 | **会话标识**（你要找谁）|

当客户端是**少数固定来源**（如几个服务端调用方），后果是：

```
所有请求 → 全部锁死到同一个副本 → 该副本只持有 1/N 的会话
→ 1/N 命中，其余全失败，且**重试无效**（永远回到同一副本）
```

> **一句话**：ClientIP 亲和把「概率性失败」升级成了「**确定性失败**」。
> 其他失效场景：一个客户端多个会话、NAT 后多客户端共用一个出口 IP、客户端 IP 漂移。

## 五、Ingress 的角色：声明，不是实现

```
Ingress 资源         = 一份 HTTP 路由声明（host/path → 后端）
                       **自己不实现任何转发**，只是 YAML 记录
ingress-controller   = 消费者：监听声明 → 翻译成 nginx.conf → reload → 才真正开始转发
```

两个必须记住的结构约束：

1. **Ingress 的 backend 只能指向 Service，不能直接指向 Pod IP** → 想点对点必须配 headless Service + 手工 Endpoints（见第三节）
2. **改 Endpoints 不触发 reload，改 Ingress 资源必触发 reload** → 详见 [长连接在中间层的生命周期](/wiki/cloud-native/long-connection-lifecycle)

## 一句话记住

**Service 转发是"按包随机"，不是"按会话路由"**；conntrack 让一次选择管一辈子；亲和方案只在"客户端 ≠ 会话"的粒度差异不存在时才有效。

## 相关

- [长连接在中间层的生命周期](/wiki/cloud-native/long-connection-lifecycle) — 路由问题之上的第二层：连接寿命（reload / worker 回收）
- [WebSocket 协议机制](/wiki/cloud-native/websocket-protocol) — 长连接为何"进入后再也搬不走"
- [K8s Label 与 Annotation](/wiki/cloud-native/k8s-label-vs-annotation) — selector 靠 Label 认领，这是 Endpoints 自动生成的来源
- [CIDR 编址](/wiki/cloud-native/cidr-addressing) — Pod IP / ClusterIP 所在的地址空间
- [DNS 解析流程](/wiki/cloud-native/dns-resolution) — headless Service 的 DNS 返回后端列表

