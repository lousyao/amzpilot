# 亚马逊类目树与排名逻辑（美国站实测）

> 数据来源：本机 Chrome（CDP 连接用户真实浏览器）逐步打开 Amazon New Releases / 商品详情页，
> 控制节奏（每次导航后等待 2~3 秒），不并发、不批量刷页。

## 1. 类目树到底有几层

亚马逊没有固定层数，**同一站点不同分支深度不同**：

| 分支 | 实测层级 |
| --- | --- |
| Patio, Lawn & Garden › Patio Furniture & Accessories › Picnic Baskets | 3 层（叶子） |
| Office Products › Presentation Boards › Bulletin Boards | 3 层（叶子，曾误以为只有 2 层） |
| Home & Kitchen › Kitchen & Dining › Bakeware | 3 层 |
| 部分 Automotive / Industrial 分支 | 4~6 层 |

结论：**不能按固定层级判断叶子**。正确做法是「打开该类目页，看左侧类目导航里还有没有它的子节点」：

- `#zg-left-col` 里当前节点下面还有子链接 → 不是叶子；
- 当前节点下面没有子链接 → 叶子。

本项目的实现：类目树节点增加 `expanded_at`（已确认展开过）与 `is_leaf`
（`expanded_at` 非空且无子节点）。前端只在 `is_leaf != true` 时显示「+」，
已确认的叶子不再出现展开按钮。

采集目标也改成**只取当前树里没有子节点的节点**（`collection_targets` 过滤）。
树继续往下长时，原来的中间节点会自动退出采集队列，不会重复采中间层。

## 2. 排名到底挂在哪

商品详情页的 Best Sellers Rank 是**多行**，每行对应一个类目节点：

```
Best Sellers Rank:
#2,809 in Sports & Outdoors (See Top 100 in Sports & Outdoors)
#22 in Camping Coolers
```

- `#2,809 in Sports & Outdoors` = **大类排名**（根类目）；
- `#22 in Camping Coolers` = **子类/叶子排名**（ASIN 真正参与竞争、最贴近出单的榜单）。

规则与影响：

1. 排名是**按类目节点分别计算**的，同一个 ASIN 在不同节点有不同名次；
2. 亚马逊排名本质是「该节点内的近期销售表现」，所以**叶子节点排名比赛道更准**；
3. 一个 ASIN 可以同时挂在多个节点（父类目 + 叶子类目，甚至多个叶子），
   项目里用 `product_categories` 关系表记录，`is_direct=1` 表示直接命中；
4. 只采大类会拿到聚合排名，对选品判断价值低；只采叶子才拿得到真实竞争位次。

## 3. 对数据模型的要求（已实现）

- `products.bsr_root` / `bsr_root_name`：大类名次与类目名；
- `products.bsr_sub` / `bsr_sub_name`：子类名次与类目名；
- `bsr` 保留首次/主排名，兼容旧逻辑；
- 每次详情补全写一条快照，快照同样保存这四个字段，
  K 线因此可以切换「价格 / 类目排名 / 大类 / 子类」四条曲线；
- 榜单采集的 `rank` 是「当前采集节点内的名次」，与商品页 BSR 互补。

## 4. 采集节奏（防风控）

- 类目树展开：每页 6~11 秒，命中验证码立即暂停；
- 商品详情：每页 4~7 秒，采集任务运行时自动让路；
- 所有抓页动作共用一把进程内锁，任意时刻只有一个页面在请求亚马逊；
- 每轮采集 6 个类目、30 分钟一轮，日预算 360 次请求。

这套节奏下，全站叶子节点是「按天/周补全」的量级，不适合一次性扫完。
