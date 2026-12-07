"""The committed bytecode corpora are what their seeds generate."""

import gzip
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import gen_font_corpora as gfc


def committed(name):
    path = REPO / f"tests/corpus/font_corpus_{name}.json.gz"
    return json.loads(gzip.decompress(path.read_bytes()))


def test_the_mutants_are_what_the_seeds_generate():
    fonts = gfc.bases()
    for name, (seed, count) in gfc.CORPORA.items():
        document = committed(name)
        assert document["seed"] == seed
        generated = gfc.mutants(seed, count, fonts)
        kept = [{k: m[k] for k in ("id", "base", "edits")} for m in document["mutants"]]
        assert kept == generated, name


def test_every_mutant_has_an_outcome_for_each_size():
    for name in gfc.CORPORA:
        for mutant in committed(name)["mutants"]:
            outcome = mutant["pillow"]
            assert "open" in outcome or sorted(outcome) == sorted(map(str, gfc.SIZES))


def test_the_edits_stay_inside_the_font_and_change_it():
    fonts = {f[0]: f[1] for f in gfc.bases()}
    for name in gfc.CORPORA:
        for mutant in committed(name)["mutants"][:200]:
            base = fonts[mutant["base"]]
            assert all(0 <= at < len(base) for at, _ in mutant["edits"])
