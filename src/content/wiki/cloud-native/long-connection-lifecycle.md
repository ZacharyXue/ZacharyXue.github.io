---
title: "长连接在中间层的生命周期"
domain: "cloud-native"
domainLabel: "云原生"
created: "2026-11-14"
updated: "2026-12-06"
type: "concept"
tags:
  - "网络"
  - "Kubernetes"
  - "运维"
  - "架构"
sources:
  - "https://kubernetes.github.io/ingress-nginx/how-it-works/"
  - "https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/configmap/"
  - "https://nginx.org/en/docs/ngx_core_module.html#worker_shutdown_timeout"
confidence: "high"
summary: "长连接穿过负载均衡/入口网关时，会撞上两个完全独立的问题：路由（这条连接该打到哪个实例）和寿命（这条连接能活多久）。归因时必须先分清是哪一类，否则会在错误的层上折腾。"
---
## 一句话本质

长连接穿过负载均衡/入口网关时，会撞上**两个完全独立的问题**：**路由**（这条连接该打到哪个实例）和**寿命**（这条连接能活多久）。归因时必须先分清是哪一类，否则会在错误的层上折腾。

## 一、问题一：路由 —— 有状态会话 × 无状态 LB

典型场景：进程把会话状态放在**自己内存**里（session 只活在"持有它的那个实例"上），但对外只有一个 Service / CLB。

```
客户端 → Service/CLB → 无状态转发 → 可能落到任意副本
                                      ↓
                          落到「没有这个 session」的副本 → 失败
```

**根本矛盾**：需要**会话粘性**，但负载均衡只做**无状态转发**。

| 解法 | 做法 | 适用/代价 |
|---|---|---|
| LB 层会话亲和 | sticky cookie / source IP hash | 只在会话建立时可路由；实例重启后仍会打偏 |
| 状态外置 | session 存 Redis/DB，任意副本都能服务 | 要改造有状态组件，很多现成服务改不了 |
| **自建路由层** | 自己维护「会话 → 实例地址」映射表，代理按标识查表转发 | 把路由权从 LB 拿回自己手里；代价是自研一个代理 |

> 第三种是"**有状态路由表 + 无状态数据面**"：路由表放 Redis（多副本共享），代理本身无状态可横向扩。**粘性由应用自己做，不对 LB 抱期望。**

## 二、问题二：寿命 —— 中间层会杀连接，原因有四种

| # | 原因 | 特征 | 心跳能否救 |
|---|---|---|---|
| 1 | **空闲超时**（`proxy-read-timeout`、LB idle timeout） | 有流量就不断；安静一段时间才断 | ✅ 能 |
| 2 | **进程回收**（worker/实例被重启） | 与活跃度**无关**，到点就断 | ❌ **不能** |
| 3 | **配置重载引发的优雅退出** | 与活跃度无关，且**频率与配置变更频率正相关** | ❌ **不能** |
| 4 | RST / 进程崩溃 | 立即断，无 Close 帧 | ❌ 不能 |

**关键区分**：1 是「安静太久」，2/3 是「**到期处决**」。**心跳只对 1 有效**。这就是"加了心跳、加了打印，问题依旧"的常见原因。

## 三、ingress-nginx：配置重载如何杀掉长连接（机制全文）

### 3.1 nginx 的进程模型：为什么必须"换 worker"

```
        ┌──────────┐
        │  master  │   只做管理：读配置、管 worker、处理信号，不处理连接
        └────┬─────┘
     ┌───────┼───────┐
   ┌─▼─┐   ┌─▼─┐   ┌─▼─┐
   │w1 │   │w2 │   │w3 │   真正干活：accept 连接、跑各自的事件循环（epoll）
   └───┘   └───┘   └───┘
```

**关键事实**：配置是 worker **启动时**读取并编译进内存结构的（路由表、upstream 列表）。**worker 运行期间不会重读配置文件。**

→ 所以「不改配置、只改后端列表」这个需求，**OSS nginx 做不到**。这是架构决定的，不是版本问题。对比：Envoy 用 xDS、HAProxy 用 runtime API，都能运行时更新 upstream，**进程不动**。

### 3.2 reload 的完整过程（"新老并存"）

```
1. controller 生成新 nginx.conf
2. 向 master 发 HUP 信号
3. master 校验新配置 → 起新 worker（读新配置）→ 新 worker 开始 accept 新连接
4. master 指令旧 worker：**停止 accept 新连接，但把手上的存量连接服务完**
   ↓ 此刻两条时间线并行：
   · 新 worker 接管所有新流量
   · 旧 worker 进入 "worker process is shutting down"，端着存量长连接继续跑
5. 存量连接陆续结束后，旧 worker 变空 → 自然退出
6. **只要还有一条长连接不放，旧 worker 就死不掉**
   ↓
7. worker_shutdown_timeout 到点 → 强制 close 它身上**所有还开着的连接**
```

### 3.3 为什么连接"搬不走"（graceful shutdown 在长连接上天然无解）

```
一条 TCP 连接的 fd 属于**某一个** worker 的 epoll 实例
协议状态机、读写缓冲区都在**那个 worker 的进程内存**里
   ↓
连接没法在进程之间"搬家"（不像会话数据可以放 Redis）
   ↓
旧 worker 只有两条路：等它自己结束，或者强制结束它
```

**抽象成一句话**：**数据可复制，连接不可复制。** 数据是一段字节，任何进程都能读；连接是内核里的 socket 对象（四元组 + 缓冲区 + 状态机），只能在"这一个内核"里存在。

### 3.4 Lua 免 reload 的边界（哪些变更能热更，哪些不能）

ingress-nginx 嵌了 Lua（OpenResty），做了一块**共享内存区**存后端列表：

```
Endpoint / EndpointSlice 变化
   ↓ controller 不走 reload，而是 HTTP POST 给 nginx 内部的 Lua handler
   ↓ Lua 把新后端列表写进 shared dict
   ↓ balancer_by_lua 每次选后端时实时读这块共享内存
   ↓ worker 进程完全不动 → 长连接毫发无伤 ✅
```

**但这条路只对 Endpoints 开放。** Ingress 资源本身（host / path / annotation / TLS）的变化仍然要**重新生成配置文件**，那就必须 reload。

> **由此得出一个反直觉的结论**：
> **「改后端地址」不杀连接，「加一条路由」杀连接。**
> 所以"每个任务创建一条动态路由"的模式，恰好踩在**唯一无法热更**的那一类变更上。

### 3.5 三段机制拼起来才完整：

**① 什么时候 reload**（ingress-nginx 官方 "When a reload is required"）
> ① **New Ingress Resource Created** ② TLS 段被加到已有 Ingress ③ 影响 upstream 之外的 annotation 变更 ④ path 增删 ⑤ Ingress/Service/Secret 被删 ⑥ Secret 更新

注意：**Endpoint 变化已由 Lua 实现免 reload**，但**新建 Ingress 资源仍然必须 reload**。

**② reload 时旧 worker 怎么了**
reload 不是"立即换"，新旧 worker 并存，旧 worker 进入 **graceful shutdown**，继续服务已建立的连接。

**③ 到点强制关闭**（nginx 官方 `worker_shutdown_timeout`）
> Configures a timeout for a graceful shutdown of worker processes. **When the time expires, nginx will try to close all the connections currently open** to facilitate shutdown.

ingress-nginx 把它默认设成 **`240s`**。

### 完整因果链

```
每建一条新路由（Ingress 资源）
   → controller 重建 nginx 模型 → reload
   → 旧 worker 进入 graceful shutdown，继续端着 WebSocket
   → 240s 到点 → 强制关闭该 worker 上所有打开的连接
   → 长连接被砍（客户端侧：无 Close 帧的突断）
```

**"断开时长非常规律"的数学解释**：断开时刻 = 最近一次 reload + 240s。**reload 越密集，连接建立到被杀的时长越稳定地收敛到 240s**。所以"3–5 分钟且极其规律"不是巧合，而是 reload 频率足够高时的必然结果。

### 最反直觉的一点

如果业务模式是「**每个任务创建一条动态路由**」，那么**业务自己就是 reload 的持续制造者**——高频路由变更 × 共享 ingress controller 的 reload 模型，是**结构性不相容**，不是配置能调好的问题。

三条"救法"及其代价：

| 救法 | 代价 |
|---|---|
| 调大 `worker-shutdown-timeout` | 旧 worker 无法回收，持续 reload 下 draining worker 堆积 → 内存上涨甚至 OOM |
| 给长连接单独部署一套 ingress controller | 只减少 reload，触发源仍在；多一套 controller 运维成本 |
| 客户端自动重连 | 治标，会话状态丢失 |

→ 结论：**把长连接从"配置重载模型"里解放出来，自建代理持有连接**，才是对症的结构性解法。

## 四、归因方法：先排除应用层，再逐层剥离

```
第 1 步：现象定性
   「到点就断、与活跃度无关」 ⇒ 立刻怀疑"进程/连接回收"，而不是空闲超时
   在应用层加打印 ⇒ 断开不在业务逻辑（但仅此不足以定位）

第 2 步：分层剥离（每层单独验证，逐层排除）
   · 集群内直连后端        ← 绕过入口
   · 集群内走 Service       ← 只测负载均衡
   · 集群外直连入口 IP      ← 测入口
   · 去掉 LB 直连 NodePort  ← 把 LB 摘掉

第 3 步：抓包坐实
   看最后几个包：有 Close 帧 = 应用层主动；只有 FIN = 不是应用层；RST = 强制
   （机制细节见 [[websocket-protocol|WebSocket 协议机制]]）

第 4 步：对齐时间戳
   断连时刻 − 最近一次 reload/config 变更时刻 ≈ 240s ？ ⇒ 坐实是 reload 导致
   命令：kubectl logs <controller-pod> | grep "Backend successfully reloaded"
        kubectl exec <controller-pod> -- grep worker_shutdown_timeout /etc/nginx/nginx.conf
```

**结论边界**：「没有 Close 帧」只能排除"应用层主动关闭"，**不能定位是哪一跳关的**。必须配合分层剥离才能落到具体组件。

## 一句话记住

**长连接被断，先问"是安静太久，还是到期处决"**——前者加心跳，后者只能换架构；**配置重载型入口天生不适合承载高频动态路由下的长连接**。

## 相关

- [WebSocket 协议机制](/wiki/cloud-native/websocket-protocol) — 101 升级、Hijack、帧与控制帧、三种关闭形态
- [k8s Service 转发机制](/wiki/cloud-native/k8s-service-forwarding) — ClusterIP 是虚拟地址、iptables 随机规则、conntrack 定终身、亲和粒度错位、headless 点对点
- [代理是管道不是解析器](/wiki/cloud-native/proxy-as-pipeline) — 自建代理为什么不解析协议才能与协议解耦
- [Fleeting 插件架构](/wiki/cloud-native/fleeting-plugin-architecture) — 同一套"有状态 vs 无状态"的权衡在另一个场景的应用
- [降级即告警](/wiki/cloud-native/alerting-on-degradation) — 兜底让故障静默，长连接重连成功也会掩盖问题

