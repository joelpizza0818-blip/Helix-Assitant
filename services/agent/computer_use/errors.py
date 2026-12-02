"""Errores tipados del Computer Use Engine.

Los errores distinguen entre una capacidad no disponible, una política de
seguridad y un fallo de ejecución. La interfaz convierte cada uno en un
resultado tipado; ninguno debe propagarse hasta tumbar el proceso del agente.
"""


class ComputerUseError(RuntimeError):
    """Error base del motor."""


class PlatformUnsupported(ComputerUseError):
    """El sistema operativo actual no tiene adaptador de Computer Use."""


class BackendUnavailable(ComputerUseError):
    """El adaptador o una dependencia nativa no está disponible."""


class PermissionMissing(ComputerUseError):
    """Falta un permiso del sistema (TCC en macOS) o fue revocado."""

    def __init__(self, permission: str, guidance: str = "") -> None:
        self.permission = permission
        self.guidance = guidance
        message = f"Permiso del sistema no concedido: {permission}."
        if guidance:
            message = f"{message} {guidance}"
        super().__init__(message)


class SensitiveAppBlocked(ComputerUseError):
    """La aplicación o ventana está bloqueada por política."""

    def __init__(self, app: str, reason: str) -> None:
        self.app = app
        self.reason = reason
        super().__init__(f"Acceso bloqueado a '{app}': {reason}")


class ConfirmationRequired(ComputerUseError):
    """La acción necesita una confirmación conversacional del usuario."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Confirmación requerida: {reason}")


class ElementNotFound(ComputerUseError):
    """El elemento no existe en la instantánea actual."""


class ElementStale(ComputerUseError):
    """El elemento cambió o la instantánea caducó; hay que observar de nuevo."""


class PatternUnavailable(ComputerUseError):
    """El control no expone un patrón semántico seguro."""


class ActionFailed(ComputerUseError):
    """La acción se envió pero no se pudo completar."""


class ActionUnverifiable(ComputerUseError):
    """La acción pudo enviarse pero no existe una señal observable para verificar."""


class StepBudgetExceeded(ComputerUseError):
    """La tarea superó el presupuesto configurado de pasos."""


class TaskCancelled(ComputerUseError):
    """La tarea fue cancelada por el usuario o por la parada de emergencia."""


class UnsafeAction(ComputerUseError):
    """La acción exige entrada compartida o un permiso que no está autorizado."""
