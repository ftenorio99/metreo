"""Compatibilidade com o caminho anterior do adaptador de cofre."""

import sys

from metreo import secret_store

sys.modules[__name__] = secret_store
