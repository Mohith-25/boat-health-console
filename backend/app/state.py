"""Process-wide singletons shared by routes and background loops."""
import time

from .health.engine import HealthEngine
from .live import LiveHub

engine = HealthEngine()
hub = LiveHub()
started_at = time.time()
