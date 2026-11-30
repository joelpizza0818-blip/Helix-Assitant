"""Cliente UIA de Windows basado en UI Automation de .NET.

``comtypes`` no puede crear ``CUIAutomation`` en escritorios donde el ProgID no
está registrado, y el objeto COM devuelto no expone ``IUIAutomation``. El
Assembly ``UIAutomationClient`` de .NET sí consulta el árbol real en esos mismos
equipos. Este módulo mantiene un proceso PowerShell oculto y reutilizable que
responde JSON por stdin/stdout; el proveedor opcional no bloquea la percepción
si el proceso falla o tarda.
"""

from __future__ import annotations

import base64
import json
import logging
import queue
import shutil
import subprocess
import threading
from typing import Any

logger = logging.getLogger(__name__)


# Se pasa codificado en UTF-16LE a ``powershell -EncodedCommand``: ``-Command
# -`` ejecuta cada línea por separado y rompe los bucles multilínea.
_POWERSHELL_SCRIPT = r'''
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class HelixDpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }'
try { [void][HelixDpi]::SetProcessDPIAware() } catch {}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Get-HelixUIAElements([long]$hwnd, [int]$maxItems) {
  if ($hwnd -ne 0) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$hwnd)
  } else {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
  }
  if ($null -eq $root) { return @() }

  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $stack = New-Object System.Collections.Stack
  $stack.Push($root)
  $out = New-Object System.Collections.ArrayList

  while ($stack.Count -gt 0 -and $out.Count -lt $maxItems) {
    $node = $stack.Pop()
    try {
      $current = $node.Current
      $rect = $current.BoundingRectangle
      if (-not $current.IsOffscreen -and $rect.Width -gt 0 -and $rect.Height -gt 0) {
        $value = ""
        try {
          $pattern = $node.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
          if ($null -ne $pattern) { $value = [string]$pattern.Current.Value }
        } catch {}

        $type = [string]$current.ControlType.ProgrammaticName
        if ($type.StartsWith("ControlType.")) { $type = $type.Substring("ControlType.".Length) }

        [void]$out.Add([pscustomobject]@{
          name = [string]$current.Name
          control_type = $type
          automation_id = [string]$current.AutomationId
          x = [int][Math]::Round($rect.X)
          y = [int][Math]::Round($rect.Y)
          width = [int][Math]::Round($rect.Width)
          height = [int][Math]::Round($rect.Height)
          enabled = [bool]$current.IsEnabled
          focusable = [bool]$current.IsKeyboardFocusable
          has_keyboard_focus = [bool]$current.HasKeyboardFocus
          is_password = [bool]$current.IsPassword
          is_read_only = [bool]$current.IsReadOnly
          value = $value
        })
      }
      $child = $walker.GetFirstChild($node)
      while ($null -ne $child) {
        $stack.Push($child)
        $child = $walker.GetNextSibling($child)
      }
    } catch {
      continue
    }
  }
  return $out.ToArray()
}

function Set-HelixUIAFocus([long]$hwnd, [int]$maxItems) {
  if ($hwnd -ne 0) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$hwnd)
  } else {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
  }
  if ($null -eq $root) { return @{ ok = $false; focused = $false; reason = 'UIA root no disponible' } }

  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $stack = New-Object System.Collections.Stack
  $stack.Push($root)
  $candidates = New-Object System.Collections.ArrayList
  $fallbackCandidates = New-Object System.Collections.ArrayList
  while ($stack.Count -gt 0 -and $candidates.Count -lt $maxItems) {
    $node = $stack.Pop()
    try {
      $current = $node.Current
      $rect = $current.BoundingRectangle
      $type = [string]$current.ControlType.ProgrammaticName
      if ($type.StartsWith('ControlType.')) { $type = $type.Substring('ControlType.'.Length) }
      $editable = @('Edit', 'Document', 'RichEdit', 'Text', 'ComboBox') -contains $type
      $className = [string]$current.ClassName
      $autoId = [string]$current.AutomationId
      if (-not $current.IsOffscreen -and -not $current.IsPassword -and $current.IsEnabled -and $rect.Width -gt 0 -and $rect.Height -gt 0) {
        if ($current.IsKeyboardFocusable -and $editable) {
          [void]$candidates.Add([pscustomobject]@{ node = $node; type = $type; area = [double]($rect.Width * $rect.Height); name = [string]$current.Name })
        } elseif ($editable -or ($className -match '^(Edit|RichEdit|TextBox|Scintilla)') -or ($type -eq 'Pane' -and $autoId -eq '15')) {
          [void]$fallbackCandidates.Add([pscustomobject]@{ node = $node; type = $type; area = [double]($rect.Width * $rect.Height); name = [string]$current.Name })
        }
      }
      $child = $walker.GetFirstChild($node)
      while ($null -ne $child) {
        $stack.Push($child)
        $child = $walker.GetNextSibling($child)
      }
    } catch {
      continue
    }
  }
  if ($candidates.Count -eq 0) { $candidates = $fallbackCandidates }
  if ($candidates.Count -eq 0) { return @{ ok = $false; focused = $false; reason = 'no se encontró un control editable enfocable' } }

  # Preferir Document/Edit grandes (el área de un documento) antes que barras de
  # herramientas o cuadros pequeños; mantenemos el orden de descubrimiento UIA.
  $preferred = @($candidates | Where-Object { @('Document', 'Edit', 'RichEdit') -contains $_.type })
  if ($preferred.Count -gt 0) { $candidates = $preferred }
  $chosen = @($candidates | Sort-Object -Property area -Descending | Select-Object -First 1)[0]
  try {
    $chosen.node.SetFocus()
  } catch {
    return @{ ok = $false; focused = $false; reason = $_.Exception.Message }
  }
  $focused = [System.Windows.Automation.AutomationElement]::FocusedElement
  $hasFocus = $null -ne $focused -and [bool]$focused.Current.HasKeyboardFocus
  return @{
    ok = $true
    focused = $hasFocus
    control_type = [string]$chosen.type
    name = [string]$chosen.name
    reason = ''
  }
}

while ($true) {
  $line = [Console]::In.ReadLine()
  if ($null -eq $line) { break }
  try {
    $request = $line | ConvertFrom-Json
    if ($request.command -eq 'focus') {
      $payload = Set-HelixUIAFocus -hwnd ([long]$request.hwnd) -maxItems ([int]$request.maxItems)
    } else {
      $items = @(Get-HelixUIAElements -hwnd ([long]$request.hwnd) -maxItems ([int]$request.maxItems))
      $payload = @{ ok = $true; elements = $items }
    }
  } catch {
    $payload = @{ ok = $false; focused = $false; error = $_.Exception.Message }
  }
  [Console]::Out.WriteLine(($payload | ConvertTo-Json -Compress -Depth 6))
  [Console]::Out.Flush()
}
'''


class DotNetUIAClient:
    """Proceso PowerShell persistente que consulta el árbol UIA real."""

    def __init__(self, *, query_timeout_s: float = 8.0) -> None:
        self.query_timeout_s = max(0.1, float(query_timeout_s))
        self._lock = threading.RLock()
        self._process: subprocess.Popen[str] | None = None
        self._disabled = False

    @staticmethod
    def executable() -> str | None:
        return shutil.which("powershell") or shutil.which("powershell.exe")

    def is_available(self) -> bool:
        if self._disabled:
            return False
        return self.executable() is not None

    def elements(self, *, hwnd: int = 0, max_items: int = 400) -> list[dict[str, Any]]:
        """Devuelve elementos UIA serializados; lanza error si no son fiables."""

        with self._lock:
            if not self.is_available():
                return []
            process = self._ensure_process()
            try:
                assert process.stdin is not None and process.stdout is not None
                request = json.dumps(
                    {"hwnd": int(hwnd), "maxItems": max(1, min(4000, int(max_items)))}
                )
                process.stdin.write(request + "\n")
                process.stdin.flush()
                line = self._readline(process, self.query_timeout_s)
            except Exception as exc:
                logger.debug("UIA .NET no respondió: %s", exc)
                self._close_process(process)
                raise RuntimeError(f"UIA .NET no respondió: {exc}") from exc
            try:
                payload = json.loads(line)
            except Exception as exc:
                self._close_process(process)
                raise RuntimeError(f"UIA .NET devolvió JSON inválido: {exc}") from exc
            if not payload.get("ok"):
                raise RuntimeError(str(payload.get("error") or "consulta UIA fallida")[:200])
            elements = payload.get("elements") or []
            return elements if isinstance(elements, list) else []

    def focus_editable(self, *, hwnd: int = 0, max_items: int = 400) -> dict[str, Any]:
        """Enfoca el control editable UIA y devuelve si obtuvo el foco."""

        with self._lock:
            if not self.is_available():
                return {"ok": False, "focused": False, "reason": "UIA no disponible"}
            process = self._ensure_process()
            try:
                assert process.stdin is not None and process.stdout is not None
                request = json.dumps(
                    {
                        "command": "focus",
                        "hwnd": int(hwnd),
                        "maxItems": max(1, min(4000, int(max_items))),
                    }
                )
                process.stdin.write(request + "\n")
                process.stdin.flush()
                line = self._readline(process, self.query_timeout_s)
            except Exception as exc:
                logger.debug("UIA .NET focus no respondió: %s", exc)
                self._close_process(process)
                raise RuntimeError(f"UIA .NET focus no respondió: {exc}") from exc
            try:
                payload = json.loads(line)
            except Exception as exc:
                self._close_process(process)
                raise RuntimeError(f"UIA .NET focus devolvió JSON inválido: {exc}") from exc
            if not payload.get("ok"):
                return {
                    "ok": False,
                    "focused": False,
                    "reason": str(payload.get("reason") or payload.get("error") or "focus UIA fallido")[:200],
                }
            return {
                "ok": True,
                "focused": bool(payload.get("focused", False)),
                "control_type": str(payload.get("control_type") or ""),
                "name": str(payload.get("name") or ""),
                "reason": "",
            }

    def close(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            if process is not None:
                self._close_process(process)

    # --- internos --------------------------------------------------------

    def _ensure_process(self) -> subprocess.Popen[str]:
        if self._process is not None and self._process.poll() is None:
            return self._process
        executable = self.executable()
        if executable is None:
            self._disabled = True
            raise RuntimeError("PowerShell no está disponible para UIA.")
        encoded = base64.b64encode(_POWERSHELL_SCRIPT.encode("utf-16le")).decode("ascii")
        kwargs: dict[str, Any] = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self._process = subprocess.Popen(
            [executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **kwargs,
        )
        return self._process

    @staticmethod
    def _readline(process: subprocess.Popen[str], timeout_s: float) -> str:
        assert process.stdout is not None
        result: queue.Queue[str | None] = queue.Queue(maxsize=1)

        def reader() -> None:
            try:
                result.put(process.stdout.readline())
            except Exception:
                result.put(None)

        thread = threading.Thread(target=reader, name="helix-uia-reader", daemon=True)
        thread.start()
        try:
            line = result.get(timeout=timeout_s)
        except queue.Empty as exc:
            raise TimeoutError(f"UIA tardó más de {timeout_s:.1f}s") from exc
        if line is None:
            raise RuntimeError("El proceso UIA cerró su salida.")
        if not line:
            raise RuntimeError("El proceso UIA no devolvió respuesta.")
        return line

    @staticmethod
    def _close_process(process: subprocess.Popen[str]) -> None:
        try:
            if process.stdin is not None:
                process.stdin.close()
        except Exception:
            pass
        try:
            process.terminate()
            process.wait(timeout=2)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
