from celery import Celery

from .config import get_settings
from .models.output import QUEUES

app = Celery("stratum", broker=get_settings().redis_url)
app.conf.update(
    task_ignore_result=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    task_routes={"stratum.drain": {"queue": "interactive"}},
    broker_connection_retry_on_startup=True,
    broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 5},
)
ALL_QUEUES = QUEUES
