from api import db
from api.utils.loggingutils import describe_error, logger


def save(data):
    try:
        db.session.add(data)
        db.session.commit()
    except Exception as e:
        logger.error(
            f"Error occurred while saving {type(data).__name__}. {describe_error(e)}"
        )
        db.session.rollback()
