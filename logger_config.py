import logging
import os
from logging.handlers import RotatingFileHandler

def setup_logger(name, log_file="bot.log", level=logging.INFO):
    """
    Sets up a persistent logger with rotating file handler and console output.
    """
    formatter = logging.Formatter('%(asctime)s %(levelname)s [%(name)s] %(message)s')

    # Ensure log directory or file exists
    # Using absolute path for consistency
    log_path = os.path.join(os.getcwd(), log_file)

    # Rotating handler: max 5MB per file, keeps last 3 logs
    file_handler = RotatingFileHandler(log_path, maxBytes=5*1024*1024, backupCount=3)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    logger = logging.getLogger(name)
    logger.setLevel(level)
    
    # Avoid duplicate handlers if setup is called multiple times
    if not logger.handlers:
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    return logger

# Global instance for easy use
bot_logger = setup_logger("PolFiBot")
