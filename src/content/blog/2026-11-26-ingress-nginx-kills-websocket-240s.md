---
title: ingress-nginx 为什么会在 240 秒后杀掉你的 WebSocket
date: 2026-11-26
tags: [Kubernetes, nginx, WebSocket, 排障]
description: 长连接连上后约 4 分钟必断，加心跳也没用。这不是空闲超时，而是 nginx 的配置模型决定的——换配置只能换进程，旧 worker 退休时 worker_shutdown_timeout（默认 240 秒）到点强制关闭它身上的所有连接。讲透为什么必须换 worker、reload 全过程、reload 触发条件，附 10 分钟自查清单和三条不推荐的救法。
draft: false
---

## 现象

WebSocket 连上之后，大约 4 分钟被断开，而且**极其规律**。

客户端侧的表现通常是：没有收到 close frame，就是突然断了（`code=1006`，"no close frame received or sent"）。重连之后再来一遍，还是 4 分钟左右。

**把应用层心跳加上去，ping/pong 一直在正常来回——照样在固定时刻被切断。**

这个"心跳正常但连接还是断"的特征，是整条线索的起点。

---

## 先排除：这不是空闲超时

多数人第一反应是调 `proxy-read-timeout` / `proxy-send-timeout`（ingress-nginx 默认 60 秒）。

但空闲超时的特征很明确：**有流量就不断，安静一段时间才断**，心跳能完全解决它。

| 类型 | 触发条件 | 心跳能否救 |
|---|---|---|
| 空闲超时 | 一段时间没有数据流过 | ✅ 能 |
| **进程/worker 回收** | 到点就关，与活跃度无关 | ❌ **不能** |
| RST / 进程崩溃 | 立即断 | ❌ 不能 |

看到"心跳正常 + 固定时刻断"，直接怀疑第二类。

而第二类之所以存在，要回到 nginx 的配置模型。

---

## 机制一：为什么 nginx 换配置必须换进程

这是全文最核心的一环。**不是 nginx 懒得做热更新，是它的内存模型决定了做不到。**

### 原因一：配置被编译成了「无锁只读」的内存结构

```
nginx.conf（文本）
   ↓ 启动时解析
一堆 C 结构体：location 树、upstream 列表、限流桶、TLS 上下文…
   ↓ 被所有请求共享
为了性能，这些结构**没有加锁**
```

**"只读 + 无锁共享"是 nginx 高性能的基础**（加了锁，每个请求都要抢一次）。而一旦要在运行期改它，就变成"一边改一边被读"——可能读到只改了一半的路由树。

### 原因二：不知道谁正拿着旧配置

一个请求处理到一半，手上握着指向旧结构的指针。要安全替换，必须知道"还有多少请求在用旧的"——也就是**引用计数**。

nginx 的内存模型里没有这套东西（省内存、省原子操作开销）。

### 原因三：进程隔离是最便宜的版本隔离

```
master 校验新配置
   ↓ fork 新 worker（继承 master 的 listen fd，读新配置）
新 worker：一套全新的配置结构，开始 accept 新连接
旧 worker：关掉自己的 listen fd（不再接新连接），用旧结构服务存量连接
   ↓
两个版本的配置天然共存，零同步成本
```

> **一句话**：nginx 用**进程**来做配置版本隔离，因为它在**数据结构层面没做**版本隔离。

**顺带解答一个常见疑问**：为什么新老 worker 能同时监听同一个端口？因为 listen fd 是 master 创建、fork 时被子进程继承的。这是"新老并存"能成立的实现基础。

### 对比：Envoy 为什么能热更新

```
Envoy：配置是带引用计数的对象
   新配置到达 → 构建新快照 → 原子切换指针 → 旧快照等引用归零再释放
   → 存量连接无感

nginx：配置是进程私有的结构
   换配置 → 换进程 → 存量连接跟着旧进程一起死
```

代价很清楚：Envoy 那套多付内存和复杂度，nginx 那套多付"换配置就要断长连接"。**不是谁更先进，是取舍不同。**

---

## 机制二：reload 全过程，旧 worker 为什么死不掉

reload 不是重启。那一刻两条时间线并行：

```
1. controller 生成新 nginx.conf
2. 向 master 发 HUP 信号
3. master 校验新配置 → fork 新 worker → 新 worker 开始 accept 新连接
4. master 告诉旧 worker：停止 accept 新连接，但把手上的存量连接服务完
   ↓ 此刻：
   · 新 worker 接管所有新流量
   · 旧 worker 进入 "worker process is shutting down"，端着存量长连接继续跑
5. 存量连接陆续结束 → 旧 worker 变空 → 自然退出
6. **只要还有一条长连接不放，旧 worker 就死不掉**
```

正常 HTTP 场景下这个设计很优雅：请求几毫秒结束，旧 worker 很快就空了。

**但 WebSocket 只要用户还开着终端，就不会自己结束。**

---

## 机制三：连接为什么搬不走

旧 worker 为什么不能把连接"交接"给新 worker？

```
一条 TCP 连接的 fd 属于某一个 worker 的 epoll 实例
协议状态机、读写缓冲区都在那个 worker 的进程内存里
   ↓
连接没法在进程之间搬家
```

这里有个容易被混淆的对照：**数据可以复制，连接不能复制。**

| | 是什么 | 能否迁移 |
|---|---|---|
| session 数据 | 一段字节 | ✅ 放 Redis，任何进程都能读 |
| TCP 连接 | 内核 socket 对象（四元组 + 缓冲区 + 状态机）| ❌ 只在这一个内核里存在 |

所以"状态外置"能解决**路由**问题（谁都能服务这个会话），但解决不了**寿命**问题（连接本身搬不走）。

**graceful shutdown 在长连接面前天然无解**：旧 worker 只有两条路——等它自己结束，或者强制结束它。

---

## 机制四：worker_shutdown_timeout 到点处决

nginx 官方对 `worker_shutdown_timeout` 的定义：

> Configures a timeout for a graceful shutdown of worker processes. **When the time expires, nginx will try to close all the connections currently open** to facilitate shutdown.

而 ingress-nginx 把这个值默认设成了 **240 秒**。

于是完整因果链闭合：

```
新建 Ingress 资源
   → controller 重建 model → 生成新 nginx.conf → reload
   → 旧 worker 进入 shutting down，端着你的 WebSocket
   → 240 秒到点 → 强制关闭该 worker 上所有还开着的连接
   → 你的长连接被砍
```

---

## 为什么"4 分钟"这么准

断开时刻的公式是：

**断开时刻 = 最近一次 reload 的时刻 + 240 秒**

- reload 稀疏时：连接可能活很久才撞上下一次 reload，时长看起来随机
- **reload 极密集时**（每个任务新建一条路由）：连接建立后几乎立刻遇上下一次 reload，时长稳定收敛到 240 秒

**你看到的"规律"，本质是 reload 频率足够高时的必然结果。**

---

## 什么操作会触发 reload

ingress-nginx 官方列出的触发条件：

- **新建 Ingress 资源**
- 给已有 Ingress 加 TLS 段
- 影响 upstream 之外的 annotation 变更（`load-balance` 这类不需要）
- path 增删
- Ingress / Service / Secret 被删除
- Secret 更新

这里有个反直觉的细节：

> **改 Endpoints 不触发 reload。**

ingress-nginx 内嵌 Lua，把后端列表放共享内存区。Endpoint/EndpointSlice 变化时，controller 直接把新列表 POST 给 nginx 内部的 Lua handler 写进 shared dict，`balancer_by_lua` 每次选后端时实时读——**worker 进程完全不动，长连接毫发无伤**。

但这条路只对 Endpoints 开放。Ingress 资源本身的变更必须重新生成配置文件，那就是 reload。

**所以会出现一个奇怪的结论：「改后端地址」不杀连接，「加一条路由」才杀连接。**

如果你的用法是"每个任务创建一条动态路由"，恰好踩在唯一无法热更的那一类变更上。

---

## 三条"救法"，都不推荐

| 救法 | 效果 | 代价 |
|---|---|---|
| 调大 `worker-shutdown-timeout` | 连接能活更久 | 旧 worker 迟迟不能回收，持续 reload 下 draining worker 越堆越多 → 内存上涨甚至 OOM |
| 给长连接单独部署一套 ingress controller | 减少 reload 频率 | 触发源还在（你自己的路由逻辑），只是变稀；还多一套 controller 要运维 |
| 客户端自动重连 | 用户勉强无感 | 治标；会话状态可能丢，重连后还要重新找后端 |

三条都是缓冲，不是解法。

**什么时候该认真考虑换架构**：当"路由变更的频率"和"连接数量"成正比时（任务越多、路由越多、连接越多），这个问题是**结构性**的，调参数解决不了。这时候要么把长连接从 ingress 摘出去，要么自建一个路由层——路由表热更新、进程不重启。

> 完整的架构推演（长连接依次死在 k8s Service / Ingress / nginx / WebSocket 四层）见：
> [《一条 WebSocket 穿过四层基础设施，会死在哪里》](/blog/websocket-four-layers)

---

## 10 分钟自查清单

**1. 确认存活时长是否稳定**

```
连 3 次，记录每次"建立时间"和"断开时间"
三次都落在 240s 附近（±10s）→ 高度可疑
```

**2. 抓包看断开形态**

```bash
tcpdump -i any -w ws.pcap host <后端IP> and port <端口>
# 用 Wireshark 打开，看最后几个包
```

| 抓到什么 | 结论 |
|---|---|
| 有 `WebSocket Close` 帧 | 应用层主动关闭，不是这个问题 |
| **只有 `FIN, ACK`、无 Close 帧** | 不是应用侧关的，往下查 |
| 有 `RST, ACK` | 强制重置 |

**3. 查实际的 worker_shutdown_timeout**

```bash
kubectl exec -n ingress-nginx <controller-pod> -- \
  grep worker_shutdown_timeout /etc/nginx/nginx.conf
# 期望看到 240s（默认值）
```

**4. 数 reload 频率**

```bash
kubectl logs -n ingress-nginx <controller-pod> | grep -c "Backend successfully reloaded"
# 一天几百次 → 密集，问题成立
```

**5. 对齐时间戳（最关键）**

```
断连时刻 − 最近一次 reload 时刻 ≈ 240s ？
```

对得上，问题就闭环了。

---

## 参考

- [nginx `worker_shutdown_timeout` 官方定义](https://nginx.org/en/docs/ngx_core_module.html#worker_shutdown_timeout)
- [ingress-nginx configmap 默认值（`worker-shutdown-timeout: 240s`）](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/configmap/)
- [ingress-nginx "When a reload is required"](https://kubernetes.github.io/ingress-nginx/how-it-works/)
- [ingress-nginx issue #11515：reload 触发 worker 优雅退出导致 WebSocket 断连的复现与讨论](https://github.com/kubernetes/ingress-nginx/issues/11515)
