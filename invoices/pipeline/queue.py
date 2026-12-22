"""The RQ queue. Jobs carry only a document id, never document content."""

from __future__ import annotations

from redis import Redis
from rq import Queue, Retry

from invoices.config import Settings

PROCESS_TIMEOUT_S = 1800  # a local model on a CPU can take minutes per invoice


def get_queue(
    settings: Settings, connection: Redis | None = None, *, is_async: bool = True
) -> Queue:
    return Queue(
        settings.queue_name,
        connection=connection or Redis.from_url(settings.redis_url),
        is_async=is_async,
    )


def enqueue_processing(queue: Queue, document_id: int, settings: Settings) -> None:
    intervals = settings.job_retry_intervals_s
    queue.enqueue(
        "invoices.pipeline.jobs.process_document",
        document_id,
        retry=Retry(max=len(intervals), interval=intervals) if intervals else None,
        job_timeout=PROCESS_TIMEOUT_S,
        description=f"process document {document_id}",
    )


def enqueue_erp_post(queue: Queue, document_id: int, settings: Settings) -> None:
    intervals = settings.job_retry_intervals_s
    queue.enqueue(
        "invoices.pipeline.jobs.post_to_erp",
        document_id,
        retry=Retry(max=len(intervals), interval=intervals) if intervals else None,
        job_timeout=60,
        description=f"post document {document_id} to the ERP",
    )
