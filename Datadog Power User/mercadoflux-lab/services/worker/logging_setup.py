"""JSON logging for the application and its Python libraries."""
import json
import logging
import sys
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    _reserved = frozenset({
        'name', 'msg', 'args', 'levelname', 'levelno', 'pathname',
        'filename', 'module', 'exc_info', 'exc_text', 'stack_info',
        'lineno', 'funcName', 'created', 'msecs', 'relativeCreated',
        'thread', 'threadName', 'processName', 'process', 'taskName',
        'message', 'asctime', 'event_attrs'
    })

    def format(self, record):
        line = dict(getattr(record, 'event_attrs', {}))
        line.update({
            'timestamp': datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            'level': record.levelname.lower(),
            'logger': record.name,
            'message': record.getMessage(),
        })
        if hasattr(record, 'event_attrs'):
            line['event'] = record.getMessage()
        # Preserve any extra LogRecord attributes, regardless of their origin.
        line.update({key: value for key, value in vars(record).items()
                     if key not in self._reserved})
        if record.exc_info:
            line['exception'] = self.formatException(record.exc_info)
        if record.stack_info:
            line['stack'] = self.formatStack(record.stack_info)
        return json.dumps(line, ensure_ascii=False, default=str)


def configure_logging():
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def event_logger(name):
    logger = logging.getLogger(name)

    def log(level, event, **attrs):
        logger.log(getattr(logging, level.upper()), event,
                   extra={'event_attrs': attrs})

    return log
