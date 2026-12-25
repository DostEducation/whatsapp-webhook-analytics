import logging
import os
import traceback
from typing import Optional

from flask import g
from google.cloud import logging as gcloud_logging

from api import app
from config import LOGGING_LEVEL, basedir

logger = logging.getLogger()
logging.basicConfig(level=LOGGING_LEVEL)

if os.environ.get("FLASK_ENV", "development"):
    log_handler = logger.handlers[0]
    logger.addHandler(log_handler)
else:
    log_client = gcloud_logging.Client()
    log_client.setup_logging()
    log_handler = log_client.get_default_handler()
    app.logger.addHandler(log_handler)


def user_for_log(phone: Optional[int], user_id: Optional[int]) -> str:
    """Name a user in a log line, e.g. ******6700 (user id 42)."""
    digits = str(phone or "")
    last_four = digits[-4:] if len(digits) >= 10 else ""
    return f"******{last_four} (user id {user_id})"


def describe_error(error: BaseException) -> str:
    """Leaves out the error's message: it can quote the webhook or a saved value."""
    name = type(error).__name__
    database_error = getattr(error, "orig", None)
    if database_error is not None:
        name += f" ({type(database_error).__name__})"
    places = [
        f"{os.path.relpath(frame.filename, basedir)}:{frame.lineno}"
        for frame in traceback.extract_tb(error.__traceback__)
        if frame.filename.startswith(basedir) and "site-packages" not in frame.filename
    ]
    webhook_id = g.get("webhook_id")
    webhook = f"webhook log id {webhook_id}" if webhook_id else "webhook not saved"
    return f"{name} at {' > '.join(places)} ({webhook})"
