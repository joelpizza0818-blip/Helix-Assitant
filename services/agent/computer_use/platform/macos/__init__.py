"""Adaptador de macOS: AXUIElement, CoreGraphics y captura del sistema.

Todo el código nativo se importa de forma perezosa para que el paquete pueda
cargarse en Windows sin ``pyobjc``. Este adaptador está implementado pero no
fue ejecutado en este equipo (no hay macOS disponible); sus rutas críticas se
marcan explícitamente como no verificadas.
"""

from .backend import MacOSBackend

__all__ = ["MacOSBackend"]
