import pytest

from tests.interop.real import public_decks, run_deck


@pytest.fixture(scope="session")
def corpus_runs(tmp_path_factory):
    """{deck id: {level: LevelRun}} for every public corpus deck, opened and saved on both sides."""
    root = tmp_path_factory.mktemp("real-corpus")
    found = {}
    for deck in public_decks():
        folder = root / deck.id
        folder.mkdir()
        found[deck.id] = run_deck(deck, folder)
    return found
