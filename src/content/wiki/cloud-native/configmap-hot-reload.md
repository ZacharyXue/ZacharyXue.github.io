---
title: "ConfigMap 热更新：三段路与三种挂法"
domain: "cloud-native"
domainLabel: "云原生"
created: "2026-12-06"
updated: "2026-12-06"
type: "concept"
tags:
  - "Kubernetes"
  - "运维"
  - "架构"
sources:
  - "https://kubernetes.io/docs/concepts/configuration/configmap/"
  - "讨论：2026-12-06 深挖池「Helm configmap 哈希滚动」条目（子皓先答，纠偏后成稿）"
confidence: "high"
summary: "从「改了 ConfigMap」到「服务用上新值」要走三段路：① 文件换没换（kubelet 管）→ ② 进程读没读（应用管）→ ③ 实例重不重建（K8s 故意不管）。 三段里只有第一段是 K8s 的责任，而大多数人卡在「第一段看起来做了，第二段其实没做」，却跑去怀疑第三段。"
---
## 一句话本质

**从「改了 ConfigMap」到「服务用上新值」要走三段路：① 文件换没换（kubelet 管）→ ② 进程读没读（应用管）→ ③ 实例重不重建（K8s 故意不管）。
三段里只有第一段是 K8s 的责任，而大多数人卡在「第一段看起来做了，第二段其实没做」，却跑去怀疑第三段。**

## 判据（排障先定位在哪一段，别跳）

| 段 | 归谁 | 会变吗 | 观察点 |
|:--:|---|---|---|
| ① 文件 | kubelet | **只有「整目录挂载」会变** | `ls -l /etc/app/`、`md5sum` 文件、看 `..data` 链接 |
| ② 进程 | **你的应用** | 默认**不会**——读一次就缓存 | `/proc/<pid>/fd`、日志里有没有 reload、`stat` 的 mtime |
| ③ 实例 | Deployment 控制器 | **不会**——除非 pod template 变了 | `rollout history`、`get rs -o wide`、template 里的 checksum 注解 |

> 排障顺序固定：先证 ①（源头与文件），再证 ②（进程真读了），最后才谈 ③（要不要重建）。
> 反过来做 = 在改一个可能根本不是病因的东西。

## 为什么「改了 ConfigMap，Pod 不重建」（常见错误解释）

❌ 常见说法：**「K8s 不监控 ConfigMap 变更」** —— 错。**kubelet 恰恰在监控**（默认 `configMapAndSecretChangeDetectionStrategy: Watch`）。

✅ 真实原因：**两个 owner 各管一段，没人管「重建」**。

1. **Deployment 控制器**只比对 `pod template`。template 变了 → 生成新 ReplicaSet → 滚动。ConfigMap **不在 template 里**，template 字节没变，控制器就认为"无事发生"。它也不维护「谁引用了这个 ConfigMap」的反向索引。
2. **kubelet** 管挂载内容的同步：内容变了就换文件（下一节）。
3. 于是「配置变了」这件事被切成两半：**内容层有人管，实例层没人管。**

**这是刻意设计，不是遗漏**：一个 ConfigMap 可能被 N 个工作负载共享，K8s 无法判断该滚谁、用什么策略滚、滚动时要不要保容量——那是**应用语义**。所以它只提供原子操作（换文件），把决策权留给你（checksum 注解 / rollout restart / 应用自读）。

> 一句话：**不是没人看见，是看见的那一层没有"重建实例"的权限。**

## 三种挂法，三种结局（最容易记反的一段）

| 挂法 | 会热更新？ | 机制 |
|---|:--:|---|
| **整目录挂载**（`mountPath: /etc/app`，volume=configMap） | ✅ | kubelet 把新内容写进一个**带时间戳的新目录**，然后**原子切换 `..data` 符号链接**指向它。容器里路径不变，底层 inode 换了 |
| **subPath 挂单文件**（`mountPath: /etc/app/x.conf` + `subPath: x.conf`） | ❌ **永不** | 容器启动时这一路径被 **bind mount 钉到某个具体 inode**；之后 kubelet 换的是目录里的 symlink 目标，subPath 还指向旧 inode。官方原话：「A container using a ConfigMap as a subPath volume mount will not receive ConfigMap updates.」 |
| **env / envFrom** | ❌ | 启动时注入进程环境，官方：「require a pod restart」 |

记忆锚：**目录里那层是"链接"（能换），subPath 那层是"绑定"（换不了）。**

关于延迟：官方措辞是 **"eventually updated"**，总延迟 ≈ **kubelet sync 周期（默认 1m）+ 缓存传播延迟**。所以「改完 30 秒没生效」在正常范围，别当故障。

## 坑（都是验证时容易骗过自己的）

1. **inotify 事件不是 MODIFY**：kubelet 是原子换 symlink，watcher 收到的是 DELETE / MOVED_TO / 目录属性变化。只监听 `IN_MODIFY` 的热加载实现会**静默失效**（看着装好了，其实一次都没触发）。
2. **已打开的文件描述符仍读旧 inode**：进程若持有 fd（配置文件句柄、mmap），文件换了它也还是旧内容。必须**重新 open 路径**才拿到新值。
3. **`subPath` 想热更新只有一个办法**：别用 subPath。挂整目录，代码里读目录下的文件名；或者接受重启。
4. **`immutable: true` 的 ConfigMap 改不了**：想更新必须删了重建，这时「改了不生效」其实是「根本没改成」。
5. **挂载会覆盖目录原内容**：往镜像里已有内容的目录上挂 ConfigMap，原文件被盖掉（不是合并）。
6. **ConfigMap 单对象上限 1 MiB**（etcd 请求限制）：大配置要么拆多个，要么走外部配置中心。
7. **改的是副本，不是生产**：多环境时先确认 `kubectl config current-context` 和 namespace —— 这条经常比上面所有机制都更常见。

## 该怎么做：按「能不能容忍一次全量重启」选

| 方案 | 做法 | 生效延迟 | 要重启 | 代价 / 适用 |
|---|---|:--:|:--:|---|
| **A 整目录挂载 + 应用自读** | 应用 watch 文件变化或每次请求比对 mtime 懒加载 | 秒~1min | 否 | 要改应用；适合长连接、有状态、启动慢的服务 |
| **B subPath 单文件** | 挂单文件 | 永不 | 是 | 只在「反正会重启」时可用，别指望热更 |
| **C checksum 注解触发滚动** | ConfigMap 内容 sha256 塞进 `pod template` 的 annotation（Helm 惯用 `checksum/config`） | 一次滚动 | 是（滚动替换） | **零应用改造**，代价是每次改配置都全量滚动 |
| **D 显式触发** | `kubectl rollout restart` 或 Reloader 类组件监听 ConfigMap 变化自动触发 | 一次滚动 | 是 | 需要纪律或额外组件 |
| **E 配置中心** | Apollo / Nacos / Consul 直连，配置不进 K8s | 秒级 | 否 | 多一个组件、多一个失败面；要解决「启动时怎么拿到配置中心地址」 |

**判据一句话**：能容忍全量重启 → **C**（最省事）；不能 → **A**（自己重读）或 **E**（改架构）。

> Helm 的 checksum 方案本质：**把"配置内容"折叠进"实例模板"**，让第二段路绕过 K8s 的限制——既然控制器只看 template，那就让配置变的时候 template 也变。

## 自测（面试级三问）

> 「我们改了 ConfigMap，服务没生效，你怎么查？」
> 要求分三段答，每段给一个能落地的观察点：
> ① 文件到底有没有新？② 进程到底有没有读到新的？③ 实例到底该不该重建？

<details>
<summary>要点</summary>

- ① `kubectl get cm x -o yaml`（源头）→ `kubectl exec -- ls -l /etc/app/..data; md5sum /etc/app/x.conf`（落地）。挂法决定这一步成不成：subPath/env 直接死在门口。
- ② `ls -l /proc/1/fd | grep /etc/app` 看打开的 inode；对比 `stat -c %i` 新文件的 inode；看应用日志有没有 reload 记录。
- ③ `kubectl get deploy x -o jsonpath='{.spec.template.metadata.annotations}'`（checksum 有没有变）、`rollout history`、`get rs -o wide`（有没有新 RS）。
- 加分：先确认「配置真的来自这个 ConfigMap」——可能是配置中心覆盖、镜像内置默认值、或改在了另一个 namespace。

</details>

## 记住点

**三段路：换文件 → 读文件 → 换实例。**
只有第一段是 K8s 的；第二段永远是应用的责任（**K8s 只保证文件是新的，保证不了进程用了新的**）；第三段 K8s 故意不做，因为它不知道你在业务上想怎么滚。
三种挂法记死：**整目录能换、subPath 换不了、环境变量从头到尾不行。**

## 相关

- [K8s Label 与 Annotation](/wiki/cloud-native/k8s-label-vs-annotation)（同一个「谁在比对什么」的视角：控制器只认它关心的那部分元数据）
- [变更安全与回滚](/wiki/cloud-native/change-safety-and-rollback)（配置变更也是一次变更：影响半径与回滚形态）
- [容器运行时链路](/wiki/cloud-native/container-runtime-chain)（挂载最终落到 runtime 的 bind mount，理解 inode 层的前提）
- [长连接生命周期](/wiki/cloud-native/long-connection-lifecycle)（为什么长连接服务不能靠"重启生效"）
