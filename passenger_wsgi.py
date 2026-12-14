import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config.wsgi import application
