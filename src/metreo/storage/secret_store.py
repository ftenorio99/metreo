"""Caminho de armazenamento do adaptador compartilhado de cofre."""

import sys

from metreo import secret_store

sys.modules[__name__] = secret_store
