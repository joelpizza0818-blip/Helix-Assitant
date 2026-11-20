"""Computer Use Engine de HELIX.

El motor es común a Windows y macOS. La planificación, la verificación, las
políticas de seguridad, el registro y los contratos de herramientas viven en
este paquete; cada operación que toca el sistema operativo se resuelve en un
adaptador de plataforma.

La entrada del usuario (ratón/teclado físicos) nunca es el mecanismo
principal: se prefiere accesibilidad semántica y APIs de aplicación. La entrada
nativa solo se usa como respaldo autorizado y siempre se verifica.
"""

from .engine import ComputerUseEngine
from .models import ActionOutcome, ActionRequest, Mechanism
from .runtime import get_engine, reset_engine

__all__ = [
    "ActionOutcome",
    "ActionRequest",
    "ComputerUseEngine",
    "Mechanism",
    "get_engine",
    "reset_engine",
]
