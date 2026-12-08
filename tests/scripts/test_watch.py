from pathlib import Path

import pytest

from scripts.watch import (
    newest_package,
    newest_php,
    newest_release,
    parse_index,
    summary,
    update_pins,
)

INDEX = {
    "git": {"2.56.1-r4", "2.56.1-r10"},
    "composer": {"2.11.3-r0"},
    "php-8.6": {"8.6.0-r0", "8.6.1-r0"},
    "php-8.7": {"8.7.0-r0"},
}


def test_newest_release_orders_by_number_and_uses_the_peeled_commit():
    out = newest_release(
        "aaa\trefs/tags/v26.09.3\n"
        "bbb\trefs/tags/v26.12\n"
        "ccc\trefs/tags/v26.12^{}\n"
        "ddd\trefs/tags/v26.9\n"
        "eee\trefs/tags/v27.01-beta\n"
    )
    assert out == ("v26.12", "ccc")


def test_a_patch_release_is_newer_than_its_first_release():
    assert newest_release("a\trefs/tags/v26.12\nb\trefs/tags/v26.12.1\n")[0] == "v26.12.1"


def test_parse_index_keeps_every_version():
    text = "P:git\nV:2.56.1-r4\n\nP:git\nV:2.56.1-r10\n\nP:composer\nV:2.11.3-r0\n"
    assert parse_index(text) == {"git": {"2.56.1-r4", "2.56.1-r10"}, "composer": {"2.11.3-r0"}}


def test_newest_package_needs_every_architecture():
    assert newest_package("git", [INDEX, INDEX]) == "2.56.1-r10"
    assert newest_package("git", [INDEX, {"git": {"2.56.1-r4"}}]) == "2.56.1-r4"
    assert newest_package("git", [INDEX, {}]) is None


def test_newest_php_is_tested_upstream_and_in_wolfi():
    matrix = "      matrix:\n        php: ['8.4', '8.5', '8.6']\n"
    assert newest_php(matrix, [INDEX, INDEX]) == "8.6"


def test_newest_php_fails_when_the_matrix_moves():
    with pytest.raises(ValueError):
        newest_php("jobs: {}\n", [INDEX])


def test_update_pins_changes_only_pins_in_the_real_recipe():
    recipe = Path("image/bookstack.yaml").read_text()
    out = update_pins(recipe, "8.7", [INDEX, INDEX])
    assert "      - git=2.56.1-r10\n" in out
    assert '  php: "8.7"\n' in out
    assert "  php-build: 8.7.0-r0\n" in out
    assert "      - php-${{vars.php}}-zip=${{vars.php-build}}\n" in out
    assert len(out.splitlines()) == len(recipe.splitlines())


def test_summary_mentions_php_only_when_it_changes():
    assert "PHP moves" not in summary("v26.12", "v26.12.1", "abc", "8.6", "8.6")
    assert "PHP moves from 8.6 to 8.7" in summary("v26.12", "v27.03", "abc", "8.6", "8.7")
