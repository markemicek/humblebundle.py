import logging
import sys
import traceback
import inspect
from functools import wraps

def _get_caller_names(depth=2):
    frame = inspect.currentframe()
    for _ in range(depth):
        frame = frame.f_back
    module = inspect.getmodule(frame)
    modName = module.__name__ if module else 'Unknown'
    funcName = frame.f_code.co_name if frame else 'Unknown'
    return modName, funcName

def _setup_logger(name='HumbleBundle', level=logging.DEBUG):
    logger = logging.getLogger(name)
    if not logger.hasHandlers():
        logger.setLevel(level)
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(level)
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s.%(mod)s.%(func)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger

class Logger:
    def __init__(self, level=logging.DEBUG):
        self.logger = _setup_logger(level=level)
        self.update_context()

    def update_context(self, ofunc = None):
        mod, func = _get_caller_names(depth=3)
        func = ofunc.__name__ if ofunc else func
        
        self.extra = {
            'func': func,
            'mod': mod
        }

    def log(self, level, message, exc_info=None):
        self.logger.log(level, message, extra=self.extra, exc_info=exc_info)

    def info(self, message):
        self.log(logging.INFO, message)

    def debug(self, message):
        self.log(logging.DEBUG, message)

    def error(self, message, exception: bool = False):
        e = self._exception()
        if e and exception:
            eMessage = f"{message} - Exception details:\n\n{''.join(self._exception())}"
        else: eMessage = message

        self.log(logging.ERROR, eMessage)

    def _exception(self):
        exc_type, exc_value, exc_traceback = sys.exc_info()
        tb = traceback.format_exception(exc_type, exc_value, exc_traceback) if exc_type else None
        return tb

    def smart_log(self, message):
        e = self._exception()
        if e:
            self.log(logging.ERROR, f"{message} - Exception details:\n\n{''.join(e)}")
        else:
            self.log(logging.INFO, message)

    def __call__(self, func):
        self.update_context(func)
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                self.smart_log("An exception occurred")
                
        return wrapper

