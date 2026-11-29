---
title: "可观测信号取舍与 Trace 成立条件"
domain: "cloud-native"
domainLabel: "云原生"
created: "2026-11-29"
updated: "2026-11-29"
type: "concept"
tags:
  - "可观测性"
  - "监控"
  - "trace"
  - "SLO"
sources:
  - "https://zacharyxue.github.io/blog/observability-skeleton/"
confidence: "high"
summary: "三种信号的成本递增、信息密度递减，所以取舍不是\"多接几个\"，而是\"从便宜的层发现、往贵的层钻取\"；而一条 trace 能不能成立，只取决于三件事：同一 trace_id、parent 链成树、跨进程传播不断。"
---
## 一句话本质
**三种信号的成本递增、信息密度递减，所以取舍不是"多接几个"，而是"从便宜的层发现、往贵的层钻取"；而一条 trace 能不能成立，只取决于三件事：同一 trace_id、parent 链成树、跨进程传播不断。**

## 一、信号取舍判据

| 对象类型 | 方法 | 理由 |
|---|---|---|
| 请求型（服务、API） | RED：Rate / Errors / Duration | 看"别人调我，我答得好不好"（契约视角） |
| 资源型（节点、磁盘、连接池） | USE：Utilization / Saturation / Errors | 看"我自己被压到什么程度"（资源视角） |

- **成本阶梯**：metrics（聚合，最便宜，可全量长存）≪ traces（采样，中）< logs（原文，最贵，短存+归档）。设计永远是"指标发现异常 → trace 定位到那一跳 → 日志看具体报错"。
- **告警 5 分钟判据**：收到告警的人 5 分钟内能做出一个具体动作 → 才配叫告警；否则降级成看板。
- **没有参照系的数字只能看、不能告**：计数类（如 QPS）看趋势，比例/偏离类（如兜底率）才能做告警。
- **变更事件优先**：发布/配置/扩缩容必须打到时间线上——投入产出比最高的单项。
- **一致性 > 完备性**：`service` / `env` / `instance` / `version` 命名统一，比多接一个数据源重要。

## 二、Trace 成立的三条件（缺一不成树）

1. 同一 `trace_id`：根 span 生成，下游全部继承
2. `parent_id` 连成一棵树：**恰好一个根、不闭环**
3. 跨进程传播：上下文跟请求走（HTTP `traceparent`、gRPC metadata、MQ header、DB 注释）

**树不是存出来的，是查询时按 `parent_id` 现场拼的**——后端只存 span，所以任何能存 span 的库都能画瀑布图。

## 三、两种断链的指纹（排障先数根 span，比逐跳查快）

| 指纹 | 成因 | 修法 |
|---|---|---|
| 同一请求出现 2 个根 span、trace 数翻倍 | header 名大小写不匹配（`traceparent` vs `Traceparent`）导致 extract 失败；Go 侧全局 propagator 默认 no-op 未设置 | carrier 统一小写；显式 `SetTextMapPropagator` |
| client span 的 self time ≈ 整段耗时 | `inject` 写在 CLIENT span **外面**，header 带的是父 span 的 id → 下游挂到父节点，client span 变成无子叶子 | inject 必须在 CLIENT span 内部执行 |

## 四、self time 归因三步（别把子调用耗时算给网络）

```
① 内部慢？  看每个 span 的 self time（= 自身时长 − 子 span 覆盖并集），取最大值
② 网络慢？  server.start − client.start（请求侧）、client.end − server.end（响应侧）
③ 客户端慢？client span self time（扣掉 server 那段后剩下的）
```
**自检：四项相加应等于 client span 总耗时（核平）**；不核平说明有未被 span 覆盖的时间洞（锁等待、GC、线程池排队）。

## 五、契约先行
没有 SLO，指标无法决定任何事。SLO 必须含**分母 + 窗口 + 目标**；告警应从错误预算的燃烧率推导，而不是从原始阈值（CPU>80%）推导。

## 记住点
先契约后信号；指标发现、trace 定位、日志定性；两个根 span = 断链；client self time 暴涨 = inject 位置错；四项不核平 = 有观测黑洞。

## 相关
- [降级即告警](/wiki/cloud-native/alerting-on-degradation)（兜底率才是这类系统的第一告警项）
- [Linux 运维判据](/wiki/cloud-native/linux-ops-heuristics)（排障顺序与判据）
- [代理是管道不是解析器](/wiki/cloud-native/proxy-as-pipeline)（跨进程边界上的观测对象）
