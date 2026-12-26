"""Minimal adapter test."""


def test_simple():
    from mahavishnu.engines.llamaindex import LlamaIndexAdapter

    adapter = LlamaIndexAdapter()
    assert adapter.name == "llamaindex"
