---
title: ingress-nginx 为什么会在 240 秒后杀掉你的 WebSocket
date: 2026-11-26
tags: [K8s, nginx, WebSocket, 排障]
description: WebSocket 连上之后约 4 分钟必断，心跳加了也没用。这不是空闲超时，是 ingress-nginx 的配置重载把旧 worker 退休，worker_shutdown_timeout 默认 240 秒到点强制关闭所有连接。附 10 分钟自查清单和三条不推荐的救法。
draft: false
---

## 现象

WebSocket 连上之后，大约 4 分钟被断开，而且**极其规律**。

客户端侧的表现通常是：没有收到 close frame，就是突然断了（`code=1006`，"no close frame received or sent"）。重连之后再来一遍，还是 4 分钟左右。

如果你把应用层心跳加上去，ping/pong 一直在正常来回——**照样在固定时刻被切断**。

这个"心跳正常但连接还是断"的特征，是整条线索的起点。

---

## 先排除：这不是空闲超时

大多数人第一反应是调 `proxy-read-timeout` / `proxy-send-timeout`（ingress-nginx 里默认 60 秒）。

但空闲超时的特征很明确：**有流量就不断，安静一段时间才断**。心跳能完全解决它。

而我们遇到的是另一种东西——**到期处决**：

| 类型 | 触发条件 | 心跳能否救 |
|---|---|---|
| 空闲超时 | 一段时间没有数据流过 | ✅ 能 |
| **进程/worker 回收** | 到点就关，与活跃度无关 | ❌ **不能** |
| RST / 进程崩溃 | 立即断 | ❌ 不能 |

看到"心跳正常 + 固定时刻断"，就该直接怀疑第二类。

---

## 机制：reload 让旧 worker 退休，到点处决

### 第一步：配置改动会触发 reload

ingress-nginx 的工作方式是：controller 监听 K8s 里的 Ingress 等对象，把它们翻译成 `nginx.conf`，然后让 nginx 生效。

**nginx 的配置是 worker 进程启动时读取并编译进内存的，运行期间不会重读文件。**

所以哪怕只改一行配置，唯一的办法也是：起一批新 worker 读新配置，让旧 worker 退休。这就是 reload。

### 第二步：旧 worker 不会立刻死

reload 不是重启。那一刻两条时间线并行：

```
新 worker：开始 accept 新连接，接管所有新流量
旧 worker：**停止 accept 新连接，但把手上的存量连接服务完**
```

正常 HTTP 场景下这很优雅——请求几毫秒就结束，旧 worker 很快空了就退出。

**但长连接不会自己结束。**

### 第三步：连接搬不走

一条 TCP 连接的 fd 属于**某一个** worker 的 epoll 实例，协议状态机和读写缓冲区都在那个进程的内存里。

**连接没法在进程之间搬家。**

所以旧 worker 只有两条路：等它自己结束，或者强制结束它。

### 第四步：worker_shutdown_timeout 到点处决

nginx 官方对 `worker_shutdown_timeout` 的定义：

> Configures a timeout for a graceful shutdown of worker processes. **When the time expires, nginx will try to close all the connections currently open** to facilitate shutdown.

而 ingress-nginx 把这个值默认设成了 **240 秒**。

完整因果链：

```
新建 Ingress 资源
   → controller 重建 model → 生成新 nginx.conf → reload
   → 旧 worker 进入 shutting down，端着你的 WebSocket 继续服务
   → 240s 到点 → 强制关闭该 worker 上所有还开着的连接
   → 你的长连接被砍
```

---

## 为什么"4 分钟"这么准

断开时刻的公式是：

**断开时刻 = 最近一次 reload 的时刻 + 240 秒**

如果 reload 很稀疏，那连接可能活很久才碰到下一次 reload，时长看起来是随机的。

但如果 **reload 极其密集**——比如每个任务都要新建一条路由——那么连接建立后几乎立刻就会赶上下一次 reload，从建立到被杀的时长就稳定收敛在 240 秒附近。

**你看到的"规律"，本质是 reload 频率够高时的一个必然结果。**

---

## 什么操作会触发 reload

ingress-nginx 官方列出的触发条件：

- **新建 Ingress 资源**
- 给已有 Ingress 加 TLS 段
- 影响 upstream 之外的 annotation 变更（比如 `load-balance` 就不需要 reload）
- path 增删
- Ingress / Service / Secret 被删除
- Secret 更新

这里有个很反直觉的细节：

> **改 Endpoints 不触发 reload。**

ingress-nginx 内嵌了 Lua，把后端列表放在共享内存区里。Endpoint/EndpointSlice 变化时，controller 直接把新列表 POST 给 nginx 内部的 Lua handler 写进 shared dict，`balancer_by_lua` 每次选后端时实时读——**worker 进程完全不动，长连接毫发无伤**。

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

**什么时候该认真考虑换架构**：当"路由变更的频率"和"连接的数量"成正比时（任务越多、路由越多、连接越多），这个问题是**结构性**的，调参数解决不了。这时候要么把长连接从 ingress 摘出去，要么自建一个路由层（路由表热更新、进程不重启）。

---

## 10 分钟自查清单

按顺序做，基本能确认是不是这个问题：

**1. 确认存活时长是否稳定**

```
连 3 次，每次记录"建立时间"和"断开时间"
如果三次都在 240s 附近（±10s），高度可疑
```

**2. 抓包看断开形态**

```bash
tcpdump -i any -w ws.pcap host <后端IP> and port <端口>
# 用 Wireshark 打开，看最后几个包
```

判据：

- 有 `WebSocket Close` 帧 → 应用层主动关闭，不是这个问题
- **只有 `FIN, ACK`、没有 Close 帧** → 不是应用侧关的，往下查
- 有 `RST, ACK` → 强制重置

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

**5. 对齐时间戳（最关键一步）**

```
断连时刻 − 最近一次 reload 时刻 ≈ 240s ？
```

对得上，问题就闭环了。

---

## 一句话总结

> 不是 nginx "想"断你，是**它的配置模型决定了「改路由 = 换进程」，而换进程就必然要处理掉旧进程身上的连接**。

对比一下其他网关：Envoy 用 xDS、HAProxy 用 runtime API，都能在运行时更新 upstream 而进程不动，所以它们没有这个问题。这不是版本差异，是架构差异。

---

## 参考

- [nginx `worker_shutdown_timeout` 官方定义](https://nginx.org/en/docs/ngx_core_module.html#worker_shutdown_timeout)
- [ingress-nginx configmap 默认值（`worker-shutdown-timeout: 240s`）](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/configmap/)
- [ingress-nginx "When a reload is required"](https://kubernetes.github.io/ingress-nginx/how-it-works/)
- [ingress-nginx issue #11515：reload 触发 worker 优雅退出导致 WebSocket 断连的复现与讨论](https://github.com/kubernetes/ingress-nginx/issues/11515)
