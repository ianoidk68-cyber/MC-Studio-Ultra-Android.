import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile


_test_home = tempfile.TemporaryDirectory(prefix="mcstudio-test-home-")
_original_home = os.environ.get("HOME")
os.environ["HOME"] = _test_home.name
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main as app
if _original_home is None:
    os.environ.pop("HOME", None)
else:
    os.environ["HOME"] = _original_home


def make_pack(name, module_type):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps({"header": {"name": name}, "modules": [{"type": module_type}]}),
        )
        archive.writestr("content.txt", name)
    return buffer.getvalue()


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="mcstudio-install-")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        app.BASE = str(self.root / "appdata")
        app.GAME = str(self.root / "bedrock")
        Path(app.BASE).mkdir()

    def test_prefers_flet_application_storage_and_falls_back_when_it_is_unwritable(self):
        private_storage = self.root / "app-private"
        resolved = app.resolve_app_data_dir(
            app_storage_data=str(private_storage),
            home=str(self.root / "home"),
            temp_dir=str(self.root / "temp"),
        )
        self.assertEqual(resolved, str(private_storage))
        self.assertTrue(Path(resolved).is_dir())

        blocked_path = self.root / "not-a-directory"
        blocked_path.write_text("block mkdir here", encoding="utf-8")
        fallback_home = self.root / "fallback-home"
        resolved = app.resolve_app_data_dir(
            app_storage_data=str(blocked_path),
            home=str(fallback_home),
            temp_dir=str(self.root / "temp"),
        )
        self.assertEqual(resolved, str(fallback_home / "MC_Studio_Ultra"))

    def test_bedrock_tools_do_not_create_options_for_a_missing_game(self):
        game_dir = self.root / "not-installed"
        game_dir.mkdir()
        with self.assertRaisesRegex(FileNotFoundError, "No se detectó Bedrock"):
            app.update_bedrock_options_file(str(game_dir), str(self.root / "backups"), {"gfx_viewdistance": 8})
        self.assertFalse((game_dir / "minecraftpe").exists())

    def test_bedrock_options_update_keeps_backup_and_modifies_existing_options(self):
        game_dir = self.root / "bedrock-options"
        minecraftpe = game_dir / "minecraftpe"
        minecraftpe.mkdir(parents=True)
        (game_dir / "resource_packs").mkdir()
        options = minecraftpe / "options.txt"
        options.write_text("gfx_viewdistance:10\nother:value\n", encoding="utf-8")
        backup_dir = self.root / "backups"

        app.update_bedrock_options_file(
            str(game_dir), str(backup_dir), {"gfx_viewdistance": 8, "gfx_particleviewdistance": 0}
        )

        self.assertEqual(
            options.read_text(encoding="utf-8"),
            "gfx_viewdistance:8\nother:value\ngfx_particleviewdistance:0\n",
        )
        backups = list(backup_dir.glob("options_*.txt"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "gfx_viewdistance:10\nother:value\n")

    def test_installs_nested_addon_packs_without_overwriting_existing_packs(self):
        addon_path = self.root / "test.mcaddon"
        with zipfile.ZipFile(addon_path, "w") as addon:
            addon.writestr("resources.mcpack", make_pack("Example Resources", "resources"))
            addon.writestr("behavior.mcpack", make_pack("Example Behavior", "data"))

        self.assertEqual(app.install_bedrock_file(str(addon_path)), (2, "pack"))
        self.assertTrue(Path(app.GAME, "resource_packs", "Example Resources", "content.txt").is_file())
        self.assertTrue(Path(app.GAME, "behavior_packs", "Example Behavior", "content.txt").is_file())
        self.assertEqual(app.install_bedrock_file(str(addon_path)), (2, "pack"))
        self.assertTrue(Path(app.GAME, "resource_packs", "Example Resources (2)").is_dir())

    def test_installs_mcpack_into_folder_selected_by_its_manifest(self):
        resource_pack = self.root / "example.mcpack"
        resource_pack.write_bytes(make_pack("Example Resources", "resources"))

        self.assertEqual(app.install_bedrock_file(str(resource_pack)), (1, "pack"))
        self.assertTrue(
            Path(app.GAME, "resource_packs", "Example Resources", "content.txt").is_file()
        )

        behavior_pack = self.root / "example_behavior.mcpack"
        behavior_pack.write_bytes(make_pack("Example Behavior", "data"))
        self.assertEqual(app.install_bedrock_file(str(behavior_pack)), (1, "pack"))
        self.assertTrue(
            Path(app.GAME, "behavior_packs", "Example Behavior", "content.txt").is_file()
        )

    def test_rejects_unknown_bedrock_file_extension(self):
        invalid_path = self.root / "example.txt"
        invalid_path.write_bytes(make_pack("Not a pack", "resources"))

        with self.assertRaisesRegex(ValueError, "Formato Bedrock no compatible"):
            app.install_bedrock_file(str(invalid_path))

    def test_rejects_archive_path_traversal(self):
        archive_path = self.root / "malicious.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("../escaped.txt", "not allowed")

        with self.assertRaises(ValueError):
            app.install_pack_to_folders(str(archive_path))
        self.assertFalse((self.root / "escaped.txt").exists())

    def test_java_install_is_idempotent_and_does_not_overwrite_a_different_mod(self):
        minecraft_dir = self.root / ".minecraft"
        mods_dir = minecraft_dir / "mods"
        mods_dir.mkdir(parents=True)
        source = self.root / "example.jar"
        source.write_bytes(b"mod contents")
        installed = app.install_java_mod(str(source), str(minecraft_dir))
        self.assertEqual(app.install_java_mod(str(source), str(minecraft_dir)), installed)

        source.write_bytes(b"replacement contents")
        with self.assertRaises(FileExistsError):
            app.install_java_mod(str(source), str(minecraft_dir))
        self.assertEqual(Path(installed).read_bytes(), b"mod contents")

    def test_installs_mcworld_and_mctemplate_into_their_own_folders(self):
        world_path = self.root / "example.mcworld"
        with zipfile.ZipFile(world_path, "w") as archive:
            archive.writestr("Example World/level.dat", b"world")
            archive.writestr("Example World/db/data", b"world data")
        count, kind = app.install_bedrock_file(str(world_path), app.GAME)
        self.assertEqual((count, kind), (1, "mundo"))
        self.assertTrue(Path(app.GAME, "minecraftWorlds", "example", "level.dat").is_file())

        template_path = self.root / "example.mctemplate"
        with zipfile.ZipFile(template_path, "w") as archive:
            archive.writestr("Example Template/world_template.json", b"{}")
            archive.writestr("Example Template/level.dat", b"template")
        count, kind = app.install_bedrock_file(str(template_path), app.GAME)
        self.assertEqual((count, kind), (1, "plantilla"))
        self.assertTrue(Path(app.GAME, "world_templates", "example", "world_template.json").is_file())

    def test_game_paths_are_saved_and_loaded(self):
        app.GAME_PATHS_FILE = str(self.root / "game_paths.json")
        paths = {
            "bedrock": str(self.root / "com.mojang"),
            "java": str(self.root / ".minecraft"),
            "downloads": str(self.root / "Downloads"),
            "bedrock_confirmed": False,
        }
        self.assertTrue(app.save_game_paths(paths))
        self.assertEqual(app.load_game_paths(), paths)

    def test_bedrock_detection_distinguishes_an_empty_target_from_game_data(self):
        target = self.root / "com.mojang"
        target.mkdir()
        self.assertFalse(app.is_bedrock_game_dir(str(target)))
        self.assertTrue(app.is_bedrock_target_dir(str(target)))
        (target / "resource_packs").mkdir()
        self.assertTrue(app.is_bedrock_game_dir(str(target)))

    def test_routes_skin_and_template_manifests_to_their_game_folders(self):
        skin_pack = self.root / "skins.mcpack"
        with zipfile.ZipFile(skin_pack, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"header": {"name": "Example Skins"}, "modules": [{"type": "skin_pack"}]}),
            )
        self.assertEqual(app.install_bedrock_file(str(skin_pack), app.GAME), (1, "pack"))
        self.assertTrue(Path(app.GAME, "skin_packs", "Example Skins").is_dir())

        template_pack = self.root / "template.mctemplate"
        with zipfile.ZipFile(template_pack, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"header": {"name": "Manifest Template"}, "modules": [{"type": "world_template"}]}),
            )
        self.assertEqual(app.install_bedrock_file(str(template_pack), app.GAME), (1, "pack"))
        self.assertTrue(Path(app.GAME, "world_templates", "Manifest Template").is_dir())


if __name__ == "__main__":
    unittest.main()
