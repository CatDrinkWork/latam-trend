import logging
try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
except ImportError:
    class BackgroundScheduler:
        def add_job(self, *args, **kwargs):
            return None
        def start(self):
            logger.warning("未安装 APScheduler，定时任务未启动")
        def shutdown(self, wait=False):
            return None
    class CronTrigger:
        def __init__(self, *args, **kwargs):
            pass
from .research import run_research
from .settings import settings

logger = logging.getLogger(__name__)

def start_scheduler() -> BackgroundScheduler:
    hour, minute = [int(value) for value in settings.research_time.split(":", 1)]
    scheduler = BackgroundScheduler(timezone=settings.research_timezone)
    scheduler.add_job(run_research, CronTrigger(hour=hour, minute=minute, timezone=settings.research_timezone), id="daily-research", kwargs={"market": settings.research_market}, replace_existing=True, max_instances=1, coalesce=True)
    scheduler.start()
    logger.info("每日研究任务已启动：%s %s", settings.research_timezone, settings.research_time)
    return scheduler
