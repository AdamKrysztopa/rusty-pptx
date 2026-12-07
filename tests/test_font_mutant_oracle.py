from scripts import gen_font_mutants as fonts


def test_live_font_width_oracle_measures_the_platform_sensitive_case(monkeypatch):
    changed = {"id": "platform-sensitive", "ft_long_32": {"recorded-native": 1}}
    ordinary = {"id": "ordinary"}
    measured = {"measured-by-pillow": 2}

    def mutated(entry):
        assert entry is changed
        return b"font data"

    def outcomes(data, *, basic):
        assert data == b"font data"
        assert basic is True
        return measured

    monkeypatch.setattr(fonts, "mutated", mutated)
    monkeypatch.setattr(fonts, "outcomes", outcomes)
    assert fonts.live_ft_long_outcomes([ordinary, changed]) == {changed["id"]: measured}
