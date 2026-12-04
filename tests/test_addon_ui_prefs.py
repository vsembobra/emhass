"""Panel preferences kept by the add-on per Home Assistant user."""

import json
import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "app"))

import ui_prefs  # noqa: E402


def test_preferences_are_merged_and_kept_per_user(tmp_path):
    ui_prefs.save(tmp_path, "alice", {"lang": "en"})
    ui_prefs.save(tmp_path, "alice", {"hidden": {"day": ["band", "grid_plan"]}})
    ui_prefs.save(tmp_path, "bob", {"lang": "ru"})
    assert ui_prefs.load(tmp_path, "alice") == {"lang": "en", "hidden": {"day": ["band", "grid_plan"]}}
    assert ui_prefs.load(tmp_path, "bob") == {"lang": "ru"}
    assert ui_prefs.load(tmp_path, "carol") == {}
    # Showing every line again clears the chart entry.
    assert ui_prefs.save(tmp_path, "alice", {"hidden": {"day": []}}) == {"lang": "en", "hidden": {}}


def test_only_the_known_shape_is_stored(tmp_path):
    saved = ui_prefs.save(tmp_path, "alice", {
        "lang": "de",
        "hidden": {"day": ["band", "../etc", 5, "x" * 41], "Bad Chart": ["band"], "optchart": "floor"},
        "script": "<script>",
    })
    assert saved == {"hidden": {"day": ["band"]}}
    assert json.loads((tmp_path / ui_prefs.FILE).read_text()) == {"alice": saved}


def test_unreadable_file_and_odd_user_ids_fall_back(tmp_path):
    (tmp_path / ui_prefs.FILE).write_text("{not json")
    assert ui_prefs.load(tmp_path, "alice") == {}
    assert ui_prefs.user_key("0123abcd-ef") == "0123abcd-ef"
    assert ui_prefs.user_key(None) == "default"
    assert ui_prefs.user_key("../../etc/passwd") == "default"
