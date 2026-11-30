from services.agent.core.conversation_execution import (
    _is_direct_background_search_candidate,
)


def test_explicit_browser_multi_source_request_skips_background_search():
    request = "usa el navegador para buscar los top juegos actuales y sus precios"

    assert not _is_direct_background_search_candidate(request, {})


def test_ranking_and_price_comparison_skips_background_search():
    request = "busca los mejores juegos actuales y compara precios en sitios relevantes"

    assert not _is_direct_background_search_candidate(request, {})


def test_simple_factual_search_can_still_use_background_search():
    request = "busca el significado de resiliencia"

    assert _is_direct_background_search_candidate(request, {})
