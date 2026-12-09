"""跨任务的浏览器页面互斥锁。

🔴 为什么需要它：
   类目展开、详情补全、榜单采集是三个独立的后台任务，都能开自己的页面。
   它们各自「看到调度器没跑」就一起打亚马逊，瞬时并发请求会显著提高验证码概率。
   这里用一把进程内锁把所有「抓一页」的动作串起来：
   每个任务在真正导航前拿锁，抓完立即释放，不阻塞整体队列。

   与 scheduler 的关系：scheduler 有自己的 `_run_lock`，三个任务仍然会
   在调度器运行时让路（各自检查 scheduler.is_running），这层锁只解决
   非调度任务之间的并发。
"""

from __future__ import annotations

import threading

page_lock = threading.Lock()
