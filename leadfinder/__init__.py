import logging

__version__ = '0.3.11'

# httpx logs full request URLs at INFO, and the Telegram URL contains the bot token.
for _name in ('httpx', 'httpcore'):
    logging.getLogger(_name).setLevel(logging.WARNING)
