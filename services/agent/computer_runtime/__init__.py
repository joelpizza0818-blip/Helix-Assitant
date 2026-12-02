"""Computer Use Runtime de HELIX.

Runtime independiente para percepción y control del escritorio Windows. No
depende de Browser Use, Playwright ni Browser Companion: la fuente de verdad es
lo que está pintado en pantalla, complementado con UI Automation cuando es
confiable.

La arquitectura separa explícitamente:

* percepción (``perception``),
* selección de objetivo (``targeting``),
* planificación (``planning``),
* ejecución de entrada (``execution``),
* verificación posterior (``verification``),
* feedback visual (``feedback``),
* cancelación y recuperación (``states``, ``recovery``, ``runtime``).
"""

from __future__ import annotations

from .runtime import ComputerUseRuntime, get_runtime, reset_runtime

__all__ = ["ComputerUseRuntime", "get_runtime", "reset_runtime"]
