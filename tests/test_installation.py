import atexit
import asyncio
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import socket
from unittest.mock import AsyncMock, patch
import zipfile


_test_home = tempfile.TemporaryDirectory(prefix="mcstudio-test-home-")
atexit.register(_test_home.cleanup)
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

    def test_download_history_survives_restart_and_marks_interrupted_jobs(self):
        history_path = self.root / "download_history.json"
        recent = [{"title": "Saved mod", "path": "/downloads/saved.mcpack", "edition": "bedrock", "status": "✅ Instalado"}]
        pending = [{"id": "job-1", "title": "Interrupted mod", "edition": "java"}]
        self.assertTrue(app.save_download_history(str(history_path), recent, pending))

        loaded = app.load_download_history(str(history_path))

        self.assertEqual(loaded[1], recent[0])
        self.assertEqual(loaded[0]["title"], "Interrupted mod")
        self.assertIn("interrumpida", loaded[0]["status"])
        self.assertEqual(loaded[0]["edition"], "java")

    def test_download_retries_temporary_dns_failures_before_saving_valid_file(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("mod.txt", "complete mod")
        archive_bytes = payload.getvalue()
        calls = []

        class FakeResponse:
            def __init__(self, content):
                self.content = content
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                if size == -1:
                    return self.content
                chunk, self.content = self.content[:size], self.content[size:]
                return chunk

        def flaky_open(request, timeout):
            calls.append(request.full_url)
            if len(calls) < 4:
                raise urllib.error.URLError(socket.gaierror("No address associated with hostname"))
            return FakeResponse(archive_bytes)

        destination = self.root / "retried.jar"
        result = app.download_curseforge_payload(
            77,
            {"id": 123456, "fileName": "retried.jar", "downloadUrl": "https://cdn.example/retried.jar"},
            str(destination),
            {},
            1024 * 1024,
            open_url=flaky_open,
            sleep_fn=lambda _: None,
        )

        self.assertEqual(result, str(destination))
        self.assertEqual(len(calls), 4)
        self.assertTrue(zipfile.is_zipfile(destination))
        self.assertFalse(Path(str(destination) + ".part").exists())

    def test_failed_network_download_leaves_no_partial_file(self):
        destination = self.root / "partial.jar"

        def offline(_request, timeout):
            raise urllib.error.URLError(socket.gaierror("No address associated with hostname"))

        with self.assertRaises(urllib.error.URLError):
            app.download_curseforge_payload(
                77,
                {"id": 123456, "fileName": "partial.jar", "downloadUrl": "https://cdn.example/partial.jar"},
                str(destination),
                {},
                1024 * 1024,
                open_url=offline,
                sleep_fn=lambda _: None,
            )

        self.assertFalse(destination.exists())
        self.assertFalse(Path(str(destination) + ".part").exists())

    def test_open_with_minecraft_uses_android_share_provider_without_public_storage(self):
        import flet as ft
        from types import SimpleNamespace

        package = self.root / "sample.mcpack"
        package.write_bytes(make_pack("Sample", "resources"))
        app.DOWNLOAD_HISTORY_FILE = str(self.root / "history.json")
        app.save_download_history(
            app.DOWNLOAD_HISTORY_FILE,
            [{"title": "Sample", "path": str(package), "status": "📥 Descargado", "edition": "bedrock"}],
            [],
        )

        class Page:
            def __init__(self):
                self.services, self.controls, self.tasks = [], [], []
                self.navigation_bar = None
            def add(self, *controls):
                self.controls.extend(controls)
            def update(self):
                pass
            def show_dialog(self, _dialog):
                pass
            def run_task(self, fn, *args):
                self.tasks.append((fn, args))

        async def open_share_task(fn, args):
            await fn(*args)

        page = Page()
        with patch.object(ft.Share, "share_files", new_callable=AsyncMock) as share_files:
            app.run_app_ui(page)
            page.navigation_bar.on_change(SimpleNamespace(control=SimpleNamespace(selected_index=2)))
            controls = list(page.controls[0].content.controls)
            download_view = page.controls[0].content

            def walk(control):
                yield control
                for child in getattr(control, "controls", []) or []:
                    yield from walk(child)
                child = getattr(control, "content", None)
                if child is not None and not isinstance(child, str):
                    yield from walk(child)

            open_button = next(
                control for control in walk(download_view)
                if isinstance(control, ft.FilledButton) and control.content == "🎮 Abrir MC"
            )
            open_button.on_click(None)
            share_task, share_args = page.tasks[-1]
            asyncio.run(open_share_task(share_task, share_args))

        share_files.assert_awaited_once()
        shared_file = share_files.await_args.args[0][0]
        self.assertEqual(shared_file.path, str(package))
        self.assertEqual(shared_file.mime_type, "application/zip")
        self.assertEqual(share_files.await_args.kwargs["download_fallback_enabled"], False)

    def test_api_key_vault_recovers_when_active_key_was_removed(self):
        app.save_cf_vault({
            "active_id": "missing",
            "keys": [
                {"id": "first", "name": "First", "key": "first-key-value"},
                {"id": "second", "name": "Second", "key": "second-key-value"},
            ],
        })

        vault = app.load_cf_vault()

        self.assertEqual(vault["active_id"], "first")
        self.assertEqual(app.get_cf_key(), "first-key-value")

    def test_retries_curseforge_download_after_stale_url_returns_404(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("mod.txt", "valid mod archive")
        archive_bytes = payload.getvalue()
        requests = []

        class FakeResponse:
            def __init__(self, content):
                self.content = content
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                if size == -1:
                    return self.content
                content, self.content = self.content[:size], self.content[size:]
                return content

        def fake_open(request, timeout):
            url = request.full_url
            requests.append(url)
            if url == "https://stale.example/mod.jar":
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if url.endswith("/files/123456/download-url"):
                return FakeResponse(json.dumps({"data": "https://fresh.example/mod.jar"}).encode())
            if url == "https://fresh.example/mod.jar":
                return FakeResponse(archive_bytes)
            raise AssertionError(f"Unexpected URL requested: {url}")

        output_path = self.root / "downloaded.jar"
        result = app.download_curseforge_payload(
            77,
            {"id": 123456, "fileName": "mod.jar", "downloadUrl": "https://stale.example/mod.jar"},
            str(output_path),
            {"x-api-key": "test-key"},
            1024 * 1024,
            open_url=fake_open,
        )

        self.assertEqual(result, str(output_path))
        self.assertTrue(zipfile.is_zipfile(output_path))
        self.assertIn("https://fresh.example/mod.jar", requests)

    def test_uses_curseforge_cdn_when_download_url_endpoint_is_not_found(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("mod.txt", "valid mod archive")
        archive_bytes = payload.getvalue()
        cdn_url = "https://edge.forgecdn.net/files/1234/56/mod.jar"

        class FakeResponse:
            def __init__(self, content):
                self.content = content
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                if size == -1:
                    return self.content
                content, self.content = self.content[:size], self.content[size:]
                return content

        def fake_open(request, timeout):
            url = request.full_url
            if url.endswith("/files/123456/download-url"):
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if url == cdn_url:
                return FakeResponse(archive_bytes)
            raise AssertionError(f"Unexpected URL requested: {url}")

        output_path = self.root / "downloaded-from-cdn.jar"
        app.download_curseforge_payload(
            77,
            {"id": 123456, "fileName": "mod.jar"},
            str(output_path),
            {"x-api-key": "test-key"},
            1024 * 1024,
            open_url=fake_open,
        )

        self.assertTrue(zipfile.is_zipfile(output_path))

    def test_description_preview_strips_html_and_preserves_paragraphs(self):
        self.assertEqual(
            app.plain_description("<p>First &amp; best</p><script>hidden</script><p>Second</p>"),
            "First & best\nSecond",
        )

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
        source.write_bytes(make_pack("Example Java Mod", "resources"))
        installed = app.install_java_mod(str(source), str(minecraft_dir))
        self.assertEqual(app.install_java_mod(str(source), str(minecraft_dir)), installed)

        replacement = io.BytesIO()
        with zipfile.ZipFile(replacement, "w") as archive:
            archive.writestr("replacement.txt", "replacement contents")
        source.write_bytes(replacement.getvalue())
        with self.assertRaises(FileExistsError):
            app.install_java_mod(str(source), str(minecraft_dir))
        self.assertEqual(Path(installed).read_bytes(), make_pack("Example Java Mod", "resources"))

    def test_java_install_rejects_a_truncated_jar_and_leaves_no_staging_file(self):
        minecraft_dir = self.root / ".minecraft"
        minecraft_dir.mkdir()
        source = self.root / "broken.jar"
        source.write_bytes(b"PK\x03\x04incomplete")

        with self.assertRaises(ValueError):
            app.install_java_mod(str(source), str(minecraft_dir))

        self.assertFalse((minecraft_dir / "mods" / "broken.jar").exists())
        self.assertFalse((minecraft_dir / "mods").exists())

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
