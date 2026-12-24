"""RQ worker for the SODIET See reading queue (/api/v2 photo uploads)."""

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env", override=False)

from services.food_id_worker import FAILED_SENTINEL  # noqa: E402

logger = logging.getLogger("backend.services.see_reading_worker")

READING_QUEUE_NAME = os.getenv("READING_QUEUE_NAME", "see-reading")
# Covers four attempts of 45 s plus recipe matching.
READING_JOB_TIMEOUT_SECONDS = int(os.getenv("READING_JOB_TIMEOUT_SECONDS", "900"))

_FIELDS = {"pre": "tracked_foods_by_ai", "post": "tracked_foods_by_ai_post"}


def run_see_reading_job(review_id: str, image_url: str, image: str = "pre") -> None:
    from core.supabase import get_supabase
    from see_reading.service import read_review_image

    logger.info("Reading job starting: review_id=%s image=%s", review_id, image)
    try:
        value = json.dumps(read_review_image(review_id, image_url, image))
    except Exception:
        logger.exception("Reading job failed: review_id=%s image=%s", review_id, image)
        value = FAILED_SENTINEL
    get_supabase().table("MealImageReview").update({_FIELDS[image]: value}).eq("id", review_id).execute()


def enqueue_reading_job(review_id: str, image_url: str, image: str = "pre") -> str:
    from rq import Queue
    from core.redis_client import get_redis_fast

    queue = Queue(READING_QUEUE_NAME, connection=get_redis_fast(), default_timeout=READING_JOB_TIMEOUT_SECONDS)
    job = queue.enqueue(run_see_reading_job, review_id, image_url, image)
    logger.info("Enqueued reading job %s: review_id=%s image=%s", job.id, review_id, image)
    return job.id


def _run_worker() -> None:
    logging.basicConfig(
        format="[%(asctime)s] %(levelname)s %(name)s: %(message)s",
        level=os.getenv("LOG_LEVEL", "INFO"),
    )
    from rq import Queue, Worker
    from core.redis_client import get_redis

    redis = get_redis()
    queue = Queue(READING_QUEUE_NAME, connection=redis, default_timeout=READING_JOB_TIMEOUT_SECONDS)
    logger.info("Reading worker started on queue '%s'", READING_QUEUE_NAME)
    Worker([queue], connection=redis).work(with_scheduler=False)


if __name__ == "__main__":
    _run_worker()
