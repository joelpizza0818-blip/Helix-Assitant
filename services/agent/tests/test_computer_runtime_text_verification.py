"""Verificación de texto escrito cuando Windows OCR recorta palabras cortas."""

from types import SimpleNamespace

from services.agent.computer_runtime.geometry import Rect
from services.agent.computer_runtime.perception import (
    PerceptionResult,
    UIAElement,
    VisualElement,
)
from services.agent.computer_runtime.planning import (
    ActionPlan,
    ActionRequest,
    ActionType,
    PlanStep,
    RiskLevel,
)
from services.agent.computer_runtime.verification import (
    OutcomeStatus,
    VerificationEngine,
)


class _FakePerception:
    @staticmethod
    def region_changed(_before, _after, **_kwargs):
        return True, 0.01


def _observation(ocr_text: str) -> PerceptionResult:
    return PerceptionResult(
        frame=SimpleNamespace(digest="after"),
        elements=[
            VisualElement(
                text=ocr_text,
                bbox=Rect(10, 10, 80, 20),
                confidence=0.85,
                source="ocr",
            )
        ],
        uia_elements=[
            UIAElement(
                name="Editor de texto",
                control_type="Document",
                bbox=Rect(0, 0, 200, 100),
                has_keyboard_focus=True,
            )
        ],
    )


def test_partial_ocr_confirms_typed_text_with_focus_and_pixels():
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.TYPE_TEXT, text="ENVIAR"),
        steps=[PlanStep("type_text")],
        risk=RiskLevel.LOW,
        confirmation_required=False,
        confirmation_reasons=[],
    )
    engine = VerificationEngine(perception=_FakePerception())
    engine._compare_regions = lambda _before, _after, _region: (True, 0.02)

    status, confidence, evidence, reasons = engine._verify_type_text(
        plan,
        _observation("npm run typecheck ENVI"),
        _observation("npm run typecheck ENVI"),
        SimpleNamespace(native_result={"typed_chars": 6}),
    )

    assert status is OutcomeStatus.VERIFIED
    assert confidence >= 0.8
    assert evidence["text_partial_in_ocr"] is True
    assert evidence["typed_chars_match"] is True
    assert evidence["text_confirmed_in_pixels"] is True
    assert evidence["focused_editable_region"] is not None
    assert reasons


def test_exact_text_still_verifies_without_pixel_change():
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.TYPE_TEXT, text="ENVIAR"),
        steps=[PlanStep("type_text")],
        risk=RiskLevel.LOW,
        confirmation_required=False,
        confirmation_reasons=[],
    )
    engine = VerificationEngine(perception=_FakePerception())
    engine._compare_regions = lambda _before, _after, _region: (False, 0.0)

    status, _confidence, evidence, _reasons = engine._verify_type_text(
        plan,
        _observation("ENVIAR"),
        _observation("ENVIAR"),
        SimpleNamespace(native_result={"typed_chars": 6}),
    )

    assert status is OutcomeStatus.VERIFIED
    assert evidence["text_found_in_ocr"] is True


def test_multiword_sentence_with_accents_confirms_via_partial_ocr():
    sentence = "Hola, este texto fue escrito automáticamente utilizando la sesión de HELIX."
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.TYPE_TEXT, text=sentence),
        steps=[PlanStep("type_text")],
        risk=RiskLevel.LOW,
        confirmation_required=False,
        confirmation_reasons=[],
    )
    engine = VerificationEngine(perception=_FakePerception())
    engine._compare_regions = lambda _before, _after, _region: (True, 0.03)

    # Simula OCR real de Word con zoom reducido: pierde tildes y tiene ruido en alguna palabra.
    ocr_after = "Archivo Inicio Hola este texto fue escrito automaticamente utilizando la sesion de HEUX"
    status, confidence, evidence, _reasons = engine._verify_type_text(
        plan,
        _observation("Archivo Inicio"),
        _observation(ocr_after),
        SimpleNamespace(native_result={"typed_chars": len(sentence)}),
    )

    assert status is OutcomeStatus.VERIFIED
    assert confidence >= 0.8
    assert evidence["text_partial_in_ocr"] is True
    assert evidence["typed_chars_match"] is True
    assert evidence["text_confirmed_in_pixels"] is True


def test_unrelated_ocr_tokens_do_not_confirm_multiword_text():
    sentence = "Hola, este texto fue escrito automáticamente."
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.TYPE_TEXT, text=sentence),
        steps=[PlanStep("type_text")],
        risk=RiskLevel.LOW,
        confirmation_required=False,
        confirmation_reasons=[],
    )
    engine = VerificationEngine(perception=_FakePerception())
    engine._compare_regions = lambda _before, _after, _region: (True, 0.01)

    status, _confidence, evidence, _reasons = engine._verify_type_text(
        plan,
        _observation("Archivo Inicio Insertar"),
        _observation("Archivo Inicio Insertar"),
        SimpleNamespace(native_result={"typed_chars": len(sentence)}),
    )

    assert status is OutcomeStatus.UNVERIFIABLE
    assert evidence["text_partial_in_ocr"] is False
