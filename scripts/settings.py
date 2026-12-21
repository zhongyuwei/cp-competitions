"""日历时间窗口与赛程过滤规则。"""

from datetime import timedelta

KEEP_AFTER_END = timedelta(days=30)
MAX_DURATION = timedelta(hours=12)
