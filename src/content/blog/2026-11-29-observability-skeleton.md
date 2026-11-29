---
title: 可观测性的骨架：先有契约，才有信号
date: 2026-11-29
tags: [可观测性, SRE, Kubernetes, 平台工程]
draft: false
description: 三支柱各回答什么、信号的成本阶梯、RED/USE/SLO/DORA 的出处与适用边界，以及从零建立观测体系的六步路径。一篇先立理念、再动手的笔记。
---

> 这篇文章不教怎么配 Collector。它只回答一个问题：**为什么「想到一个指标就加一个」永远建不成观测体系。**

## 一、先分清两个词：监控 ≠ 可观测性

- **监控（monitoring）**：采集、处理、聚合、展示系统的实时量化数据。它回答的是**你已经知道要问的问题**——CPU 高不高、错误率涨没涨 [1]。
- **可观测性（observability）**：从系统的外部输出推断其内部状态的能力。这个词来自控制论（R. E. Kálmán, 1960），工程语境下被《Observability Engineering》（Majors / Fong-Jones / Miranda, O'Reilly, 2022）推广为——**能回答你事先没想到的问题**（unknown unknowns）[2]。
- **三大支柱**：OpenTelemetry 当前定义的信号是 Traces / Metrics / Logs / Baggage，而 Events 与 Profiles 仍在提案或开发中 [3]。所以"三支柱"是当下的事实标准，不是永恒天条。

一句话：**监控是"我知道要盯什么"，可观测性是"我出了没见过的问题，还能查出来"。**

## 二、三支柱各回答什么

| 信号 | 数据形态 | 回答的问题 | 采集成本 | 盲区 |
|---|---|---|---|---|
| Metrics | 数值聚合（时间序列） | 整体正不正常、趋势、容量 | 最低，可全量长存 | 只有统计没有个体，答不出"是哪几次请求" |
| Traces | 一次请求的 span 树 | 慢/挂在哪一跳、因果顺序 | 中（需要采样） | 以框架级属性为主，业务细节要回日志 |
| Logs | 离散事件原文 | 具体报错、参数、堆栈 | 最高，必须短存 + 归档 | 缺"串"，跨服务关联只能靠时间戳猜 |

三者的关系不是"选一个"，而是**漏斗**：指标发现异常 → 链路定位到那一跳 → 日志看具体报错 [1]。

## 三、一条物理事实，决定了所有取舍

**采集成本递增，信息密度递减。**

```
metrics   1 个数值  ≈ 百万次请求的聚合结果      ← 便宜、可全量、可长存
traces    1 条记录  ≈ 整棵调用树的拓扑          ← 中等，必须采样
logs      1 次请求  ≈ 几十行原始文本            ← 最贵，必须短存 + 冷归档
```

由此得到设计的第一条律：**永远从便宜的层发现异常，再往贵的层钻取。**

反例：没有指标入口，出事直接让 grep 日志找问题——这不叫"重视日志"，这叫没有入口。

## 四、六条取舍原则（每条都带判据和反例）

![信号取舍的六条原则与钻取阶梯](/observability-signal-tradeoff.png)

| # | 原则 | 判据 | 反例 |
|---|---|---|---|
| 1 | 决策价值 | 信号必须能触发一个动作（告警→有人处理；看板→有人判断；trace→有人定位） | 给每个 HTTP 客户端建一张 QPS 看板，没人看还占基数预算 |
| 2 | 成本阶梯 | 先粗后细，逐级钻取，不跳层 | 跳过指标直接看日志 |
| 3 | 先发现、后定位 | 覆盖率优先于精细度；发现便宜，定位贵 | 核心服务还没一条 SLO 告警，先把 trace 采样调到 100% |
| 4 | 告警的 5 分钟判据 | 收到告警的人，5 分钟内能否做出一个具体动作？不能就降级成看板 | CPU>80% 就叫醒人，起来看一眼又睡了 |
| 5 | 变更事件优先 | 发布、配置变更、扩缩容、镜像更新都必须打到时间线上 | 只看指标曲线，靠人肉回忆"昨天发版了吗" |
| 6 | 一致性 > 完备性 | `service` / `env` / `instance` / `version` 命名统一，比多接一个数据源重要得多 | A 服务叫 `my-app`、B 服务叫 `myapp`，永远拼不出全局图 |

第 5 条是投入产出比最高的单项：经验上大多数线上故障与变更相关，把变更事件叠到时间线上，成本只是一个事件，收益是"一眼看出故障从 14:03 开始、14:02 有一次发布"。

另外两条偏体系级的：

- **先做减法**：默认什么都不建，只在**一次真实排障被卡住之后**才加信号。凭想象加的指标，九成不会被用第二次。
- **区分发现与定位的成本**：服务 5 个指标 + 1 条告警就能"发现"；而"定位"要字段统一 + 全链路 trace + 日志结构化。先把发现铺满，再挑关键链路做深度。

## 五、成熟的方法学：不要自己发明指标

| 方法学 | 适用对象 | 内容 | 出处 |
|---|---|---|---|
| 四大黄金信号 | 服务与集群通用 | 延迟、流量、错误、饱和度 | Google《SRE》第 6 章 [1] |
| RED | 请求型对象（服务、API） | Rate / Errors / Duration | Tom Wilkie 2015 年提出，Grafana Labs [4] |
| USE | 资源型对象（节点、磁盘、连接池） | Utilization / Saturation / Errors | Brendan Gregg [5] |
| SLO + 错误预算 | 契约层（不是信号） | 设定目标 → 用错误预算决定发布节奏 | Google《SRE Workbook》[6] |
| SLO 告警 | 告警规则 | 多窗口、多燃烧率（multi-window, multi-burn-rate） | 同上 Workbook [7] |
| DORA 五指标 | 交付链路 | 部署频率、变更前置时间、变更失败率、失败部署恢复时间、部署返工率 | DORA [8] |
| PSI | 节点/容器饱和度 | CPU/mem/io 的"卡住比例"，比 load average 更精确 | Linux 4.20+；K8s v1.33 引入、v1.34 Beta、v1.36 起 Stable [9] |

**三个最容易搞混、必须分清的点：**

1. **RED 和 USE 不是二选一。** RED 看"别人调我，我答得好不好"（契约视角）；USE 看"我自己被压到什么程度"（资源视角）。同一个服务两套都要。
2. **黄金信号里的 Saturation 就是 USE 的 Saturation。** CPU 80% 不一定是问题；CPU 80% 且 PSI 显示大量时间在等 CPU 才是问题 [9]。
3. **SLO 是骨架，不是补充。** 没有 SLO，指标无法决定任何事。告警应当从 SLO 的错误预算燃烧率推导，而不是从原始阈值（如 CPU>80%）推导 [7]。

## 六、Trace 该关注什么

### A. 单条 trace 上，看 5 件事

1. **关键路径**：从根到叶最长的那条链，不是"总耗时最长的那个服务"。
2. **Self time（自身耗时）**＝ span 总时长 − 子 span 覆盖时长。只看总时长会永远冤枉中间层。
3. **首个错误 span**：按时间序第一个 `status=ERROR`，而不是日志里最显眼的那个。
4. **异常形态**：同类 span 出现 N 次 = N+1 查询；同名 span 重复 = 重试；span 数量暴增 = 扇出失控。
5. **时间洞**：父 span 时长减去子 span 覆盖区间剩下的空档——那里是锁等待、GC、线程池排队。**没有 span 覆盖的时间，就是没有观测的时间。**

### B. 把 trace 当数据集分析（这层才叫"提前发现"）

6. **延迟的 span 级分解**：整体 P95 涨 200ms，可能只是某一条 DB 查询涨的。
7. **依赖拓扑**：从 trace 自动生成调用关系，比人肉画架构图准。
8. **错误传播路径**：哪个下游错误导致上游哪批失败。
9. **版本对比**：发布前后同一操作的延迟分布对比——这是"变更事件"和 trace 结合的地方。

### C. 两个前置条件（不满足，以上全废）

- **上下文传播**：`trace_id` 要沿 HTTP header（W3C `traceparent`，2021 年成为 W3C Recommendation）、gRPC metadata、MQ header、DB 注释一路传下去。**任何一环没传，一棵树就裂成几棵** [10]。
- **采样策略要能"错误必留"**：要满足"从任何一条错误日志反查完整链路"，随机采样在数学上不成立。要么用 tail sampling（注意：同一条 trace 的所有 span 必须送到**同一个** Collector 实例，否则无法决策）[11]，要么在入口强制保留错误/慢请求。

### D. 顺着说清：三支柱靠什么串起来

融合不是买一个工具，而是让三种信号共享同一把钥匙：

- **日志**必须打印 `trace_id` / `span_id`；**Traces** 天然具备；**Metrics** 靠 exemplar 携带 trace 引用——注意 exemplar 存储要显式开启（Prometheus 侧 `--enable-feature=exemplar-storage`），且只适用于 histogram / counter [14]。
- **字段统一**（`service` / `env` / `instance`）是跨信号聚合的前提 [13]。
- 查询侧的统一入口（如 Grafana 的 derived fields、internal links、exemplars）只是**体验层**；数据层的关联字段没统一，再漂亮的跳转也是空链接。

## 七、Span 与一条完整的 Trace（Python / Go 双语言 demo）

### 7.1 Span 到底是什么

Span 是一条数据结构：**一段被计时、被命名的操作记录**。

| 字段 | 含义 | 本文 demo 中的实际值 |
|---|---|---|
| trace_id | 整条链路共享的 32 位十六进制 | 9a9aa3ae...caba1187 |
| span_id | 这一跳自己的 16 位十六进制 | 2493cfc0155f5ccc |
| parent_id（parent span id） | 上一跳的 span_id，树就靠它连起来 | 服务端 span 指向上游的 client span |
| name | 操作名 | db.query INSERT payment |
| start_ns / end_ns | 起止时间戳（纳秒） | 决定横条的位置和长度 |
| kind | SERVER / CLIENT / INTERNAL / PRODUCER / CONSUMER | 跨进程的两端分别是 CLIENT 和 SERVER |
| attributes | 键值对 | db.system=mysql、http.response.status_code=200 |
| events | span 内部的时间点事件 | retry（带 attempt=1） |
| status | UNSET / OK / ERROR | 失败才标 ERROR |

一句话：**span 是节点，trace 是这棵树里的全部节点**。而这些"树"并不是谁存下来的——后端只存 span，查询时按 parent_id 现场拼。这也是为什么只要能把 span 存住，任何后端都能画出瀑布图 [3]。

### 7.2 一条"完整"的流程要满足三个条件

1. 同一 trace_id：根 span 生成，下游全部继承
2. parent 链连成一棵树：一个根、不闭环
3. 跨进程传播：上下文跟着请求走，靠 W3C `traceparent` header [10]

实跑出来的 header（真实输出）：

```text
格式：<版本>-<trace_id>-<parent_span_id>-<flags>
实跑：00-9a9aa3aeaec8eed0e3cf4b57caba1187-2493cfc0155f5ccc-03
```

四段分别是：版本号、32 位十六进制的 trace_id（整条链路不变）、上一跳的 span_id（parent 段）、采样标记（01/03 表示已采样）。

进入子 span 后再 inject：**trace_id 不变，parent 段换成子 span 的 id** —— 这就是树能连上的全部秘密。

### 7.3 Python 版：两个进程，一条链路

结构：`order-service`(:8100) 收请求 → 调 `payment-service`(:8101) → 后者查一次"数据库"。全链 5 个 span。

核心只有两行（完整代码见文末 demo 包）：

```python
# 服务 A：发请求前 —— inject 把上下文写进 header，且必须在 CLIENT span 内部
with tracer.start_as_current_span("HTTP POST payment-service /pay", kind=SpanKind.CLIENT):
    propagate.inject(headers)                                   # ★ 写出 traceparent
    urllib.request.urlopen(Request(URL, data=b"{}", headers=headers))

# 服务 B：收请求后 —— extract 把上游上下文接过来
carrier = {k.lower(): v for k, v in self.headers.items()}       # 大小写归一，见 7.5
parent_ctx = propagate.extract(carrier)                          # ★ 读回 traceparent
with tracer.start_as_current_span("payment-service /pay", context=parent_ctx,
                                  kind=SpanKind.SERVER):
    ...
```

实跑还原出来的树（`python show_tree.py` 的真实输出）：

```text
trace_id=f658030f...b960c9d4   span=5   总耗时=514.7ms   [一棵树]
order-service /checkout               [SERVER]    起始=  0.0ms  耗时=514.7ms  自身=  0.9ms
  └─ lock inventory                   [INTERNAL]  起始=  0.1ms  耗时= 60.1ms  自身= 60.1ms
  └─ HTTP POST payment-service /pay   [CLIENT]    起始= 60.5ms  耗时=453.7ms  自身=  3.0ms
    └─ payment-service /pay           [SERVER]    起始= 62.7ms  耗时=450.7ms  自身=  0.5ms
      └─ db.query INSERT payment      [INTERNAL]  起始= 62.8ms  耗时=450.2ms  自身=450.2ms   events=['retry']
```

渲染成后端 UI 的样子，就是 Jaeger / Tempo 里那张瀑布图：

![一次 /checkout 请求的瀑布图，红框是 self time 最大的那一跳](/observability-trace-waterfall.png)

这张树立刻能回答"时间花在哪"。把 client span 的 453.7ms 按时间戳精确拆开，四项核平：

```text
client span 总耗时              = 453.69 ms
  ├ 请求侧间隙（网络+服务端排队） =   2.29 ms  ( 0.5%)
  ├ 服务端自身（非子 span）       =   0.53 ms  ( 0.1%)
  ├ DB 子 span                   = 450.17 ms  (99.2%)   ← 真凶
  └ 响应侧间隙（网络+客户端解析） =   0.71 ms  ( 0.2%)
  四项相加                       = 453.69 ms  ✓
```

由此得到一条可复用的归因顺序：**先看谁的自耗时最大（内部慢），再用 client 与 server 的时间差看网络，最后才怀疑客户端逻辑。**

### 7.4 Go 版：同一条链路，两个语言特有的坑

核心代码同样是两行（`inject` 与 `extract`），但 Go 有两个必踩的坑：

```go
// 两行传播
otel.GetTextMapPropagator().Inject(ctx, propagation.HeaderCarrier(req.Header))          // 单元一：发出
ctx := otel.GetTextMapPropagator().Extract(r.Context(), propagation.HeaderCarrier(r.Header))  // 单元二：接入

// 坑 1：全局 propagator 默认是 no-op —— 不显式设置，链路 100% 断
otel.SetTextMapPropagator(propagation.NewCompositeTextMapPropagator(
    propagation.TraceContext{}, propagation.Baggage{}))

// 坑 2：必须用 NewRequestWithContext，否则 span 不串
req, _ := http.NewRequestWithContext(ctx, http.MethodPost, url, nil)
```

Python 的全局 propagator 默认已是 TraceContext + Baggage，所以坑 1 只在 Go 出现。

实跑输出与 Python 版结构完全一致（`自身` 单位毫秒）：

```text
trace_id=61e765ab...e15b09cd   span=5   总耗时=513.9ms   [一棵树]
order-service /checkout               [server]    耗时=513.9ms  自身=  0.1ms
  └─ lock inventory                   [internal]  耗时= 61.0ms  自身= 61.0ms
  └─ HTTP POST payment-service /pay   [client]    耗时=452.8ms  自身=  2.0ms
    └─ payment-service /pay           [server]    耗时=450.8ms  自身=  0.1ms
      └─ db.query INSERT payment      [internal]  耗时=450.7ms  自身=450.7ms
```

### 7.5 两个实测踩到的断链坑

| 现象 | 成因 | 修法 |
|---|---|---|
| 下游自起一条新 trace，整条链路裂成两棵 | 默认 dict getter 大小写敏感：上游发 `traceparent`，Python http.server 解析成 `Traceparent`，extract 拿不到 | 取 header 时先统一小写，或用框架自带的大小写不敏感 carrier |
| 下游挂到了根 span 上，跳过了 client span 这一层 | `inject` 写在了 CLIENT span 外面，header 里带的是根 span 的 id | inject 必须在 CLIENT span 内部执行 |

这两个坑的指纹很好识别：**同一个业务请求出现两个根 span、trace 数突然翻倍**，就是传播断了；**client span 的 self time 突然等于整段耗时**，就是 inject 位置错了。

### 7.6 生产里不用手写

| 语言 | 自动埋点 |
|---|---|
| Python | 一行命令包住启动：`opentelemetry-instrument --traces_exporter otlp python app.py`（自动抓 FastAPI/Flask/requests/SQLAlchemy） |
| Go | 两个中间件：服务端 `otelhttp.NewHandler(mux, "checkout")`、客户端 `&http.Client{Transport: otelhttp.NewTransport(...)}` |

Collector 侧最小骨架（统一收口、补元数据、再转后端）：

```yaml
receivers:  { otlp: { protocols: { grpc: {}, http: {} } } }
processors: { memory_limiter: {}, k8sattributes: {}, batch: {} }
exporters:  { otlp: { endpoint: tempo:4317, tls: { insecure: true } } }
service:    { pipelines: { traces: {
              receivers: [otlp], processors: [memory_limiter, k8sattributes, batch], exporters: [otlp] } } }
```

本节 demo 是自包含的：两个 HTTP 服务 + OTel SDK，不依赖 Collector 即可跑出上面那些树（span 直接落成 NDJSON 再还原）。完整源码与三个复现实验见文末附录。

## 八、两个维度：服务 vs 集群

![服务维度与集群维度各自要看什么](/observability-service-vs-cluster.png)

| 维度 | Metrics | Logs | Traces | 契约 |
|---|---|---|---|---|
| 服务<br>（请求型，用 RED） | Rate/Errors/Duration + 饱和度（连接池、线程池、队列、GC）+ 依赖健康 | 请求边界、错误（堆栈+错误码）、业务状态迁移、审计；不打函数级流水 | 每个跨进程边界一个 span；有 SLA 的业务步骤一个 span | 每个对外接口：可用性 + 延迟 |
| 集群<br>（资源型，用 USE） | 节点（CPU/working set/PSI/磁盘 await/网络丢包）+ 控制面（apiserver 延迟与 429、etcd fsync、scheduler pending、workqueue 深度）+ 工作负载（重启/OOMKilled/Pending/水位） | 审计日志（谁删了什么）、kubelet/containerd 事件、内核 OOM、ingress；不追业务日志 | kube-apiserver 内置 OTel tracing（KEP-647：1.22 Alpha、1.27 Beta、1.34 Stable）[12]、入口 span、CI/CD 每个 step | 平台承诺：Pod 可调度率、镜像拉取 P95、PVC 绑定时间 |

**一条实操规则（回答"哪里加什么"）：观测边界 = 进程/网络边界。**

- 每跨一次边界（HTTP / RPC / MQ / DB）→ 一个 span + 一组 RED 指标
- 边界内部（同一进程内）→ 不打 span，只在"决策点"打日志

字段命名遵循 OpenTelemetry 语义约定（`service.name`、`k8s.pod.name` 等）[13]，别自己造一套。

## 九、从零落地的六步

| 步骤 | 产出 | 耗时量级 |
|---|---|---|
| 0. 写契约 | 1 条 SLO，必须含分母 + 窗口 + 目标（例：下单接口，30 天内 99% 请求 < 300ms，可用性 ≥ 99.9%） | 半天 |
| 1. 画边界 | 这个服务的输入、每个出站依赖、每个 MQ 生产/消费——这张图就是观测范围的定义 | 1 小时 |
| 2. 每个边界 3~5 个指标 | 请求型用 RED、资源型用 USE；多一个都要写理由 | 1 天 |
| 3. 叠变更事件 | 部署/配置/扩缩容/镜像更新打到时间线上（annotation） | 半天 |
| 4. 打通一次闭环 | 1 个 SLO + 1 条告警 + 1 个看板 + 1 次真实排障走通：告警 → 点开 → trace → 日志 → 结论 | 1 周 |
| 5. 模板化 | 一个服务接入 = 看板 JSON + 告警规则 + 接入 checklist，用 helm/kustomize 生成 | 持续 |
| 6. 复盘驱动增量 | 每次故障只问一句："这次定位慢，是哪个信号缺失导致的？"补那一个 | 长期 |

第 4 步是分水岭：**这一圈跑不通，后面全是纸面体系；跑通了，哪怕只有一个服务，体系就算成立。**

成熟度阶梯（判断自己在哪，别跳级）：

- **L0** 有什么看什么，出事靠 grep
- **L1** 有指标看板，告警噪声大、没人信
- **L2** 有 SLO，告警可行动（满足 5 分钟判据）← 多数团队该停在这层把地基打实
- **L3** 告警能一键跳到 trace 再跳到日志
- **L4** 平台自助接入，模板自动生成

## 十、一句话收束

> **观测体系不是设计出来的，是被事故雕刻出来的。**
> 设计只能给你骨架（契约 → 决策 → 信号 → 采集），长肉靠一次次复盘。

---

## 参考

1. Rob Ewaschuk (ed. Betsy Beyer), *Monitoring Distributed Systems*, Google SRE Book, Ch.6 — https://sre.google/sre-book/monitoring-distributed-systems/
2. Charity Majors, Liz Fong-Jones, George Miranda, *Observability Engineering*, O'Reilly, 2022（可观测性的控制论定义源自 R. E. Kálmán, 1960）
3. OpenTelemetry Docs, *Signals* — https://opentelemetry.io/docs/concepts/signals/
4. Tom Wilkie, *The RED Method: How to Instrument Your Services*, Grafana Labs Blog — https://grafana.com/blog/2019/08/27/the-red-method-how-to-instrument-your-services/
5. Brendan Gregg, *The USE Method* — https://www.brendangregg.com/usemethod.html
6. Google SRE Workbook, *Implementing SLOs* — https://sre.google/workbook/implementing-slos/
7. Google SRE Workbook, *Alerting on SLOs* — https://sre.google/workbook/alerting-on-slos/
8. DORA, *Software delivery performance metrics*（由四指标演进为五指标模型）— https://dora.dev/guides/dora-metrics/
9. Kubernetes Docs, *Understand Pressure Stall Information (PSI) Metrics*（Stable since v1.36；内核 4.20+；v1.33 首次引入）— https://kubernetes.io/docs/reference/instrumentation/understand-psi-metrics/
10. W3C, *Trace Context*, W3C Recommendation, 2021-11-23 — https://www.w3.org/TR/trace-context/
11. OpenTelemetry Collector Contrib, *Tail Sampling Processor*（"All spans for a given trace MUST be received by the same collector instance"）— https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor
12. Kubernetes Enhancement Proposal KEP-647, *APIServer Tracing*（Alpha v1.22 / Beta v1.27 / Stable v1.34）— https://www.kubernetes.dev/resources/keps/647/
13. OpenTelemetry, *Semantic Conventions* — https://opentelemetry.io/docs/specs/semconv/
14. Grafana Mimir Docs, *Before you begin using exemplars*（Prometheus 侧需 `--enable-feature=exemplar-storage`，exemplar 仅适用于 histogram/counter）— https://grafana.com/docs/mimir/latest/manage/use-exemplars/before-you-begin/

> 说明：文中"六条取舍原则""先做减法""观测边界 = 进程边界""体系被事故雕刻"等表述属于经验性总结，非引用文献结论；方法论部分的定义与边界均按上列出处标注。

## 附录：demo 源码与复现实验

配套一个自包含 demo（两个 HTTP 服务 + OTel SDK，Python 与 Go 各一份，span 直接落 NDJSON 再由脚本还原成树）：

完整源码打包在站点上（两个 HTTP 服务 + 还原树的脚本，无 Collector 依赖）：
[demo 源码包](https://zacharyxue.github.io/exports/otel-trace-demo.tar.gz)

```bash
tar -xzf otel-trace-demo.tar.gz && cd otel-demo
uv venv .venv && . .venv/bin/activate && uv pip install opentelemetry-sdk

bash run_py.sh && python py/show_tree.py              # Python：正常链路（一棵树 5 个 span）
python py/attribute.py                                # 把 client 耗时按四项拆开并核平
INJECT_OUTSIDE=1 bash run_py.sh && python py/show_tree.py   # 实验①：inject 位置错 → 树形状错
BREAK=1 bash run_py.sh && python py/show_tree.py      # 实验②：不 inject → 裂成两条 trace
bash run_go.sh && python py/show_tree.py              # Go 版（需 go1.24+）
python py/gen_waterfall.py                            # 由真实 span 生成瀑布图 HTML
```

三个实验分别对应的知识点：

| 实验 | 观察到的现象 | 对应知识点 |
|---|---|---|
| 正常 | 一棵树、5 个 span、四项耗时核平 | span 的父子关系与 self time |
| INJECT_OUTSIDE=1 | client span 的 self time 从 3ms 变成 453ms | inject 位置决定树的形状 |
| BREAK=1 | 同一请求出现两个根 span | 断链的指纹 |
