import os, re, sys, json, time, shutil, zipfile, datetime, traceback, urllib.request, urllib.parse, urllib.error, tempfile, stat, asyncio, filecmp
import flet as ft
from html import unescape

SYS_LANG = "en" if str(os.environ.get("LANG", "es")).lower().startswith("en") else "es"

I18N = {
    "es": {
        "tab_store": "Explorar", "tab_mods": "Mis Mods", "tab_dl": "Descargas", "tab_tools": "Herramientas",
        "search": "Buscar en CurseForge...", "auto_inst": "⚡ Instalar Auto", "open_mc": "🎮 Abrir en MC",
        "tut_title": "👋 ¡Bienvenido a MC Studio Ultra!",
        "tut_sub": "Conecta tu API Key gratuita de CurseForge para descargar add-ons en 1 toque.",
        "tut_btn": "💾 Guardar y Empezar", "key_ph": "Pega tu x-api-key ($2a$10$...)"
    },
    "en": {
        "tab_store": "Explore", "tab_mods": "My Mods", "tab_dl": "Downloads", "tab_tools": "Tools",
        "search": "Search CurseForge...", "auto_inst": "⚡ Auto Install", "open_mc": "🎮 Open in MC",
        "tut_title": "👋 Welcome to MC Studio Ultra!",
        "tut_sub": "Connect your free CurseForge API Key to download add-ons in 1 tap.",
        "tut_btn": "💾 Save & Start", "key_ph": "Paste your x-api-key ($2a$10$...)"
    }
}

SAFE_HOME = os.path.expanduser("~") if os.path.expanduser("~") not in ("", "/") else os.getcwd()

def resolve_app_data_dir(app_storage_data=None, home=None, temp_dir=None):
    candidates = []
    if app_storage_data:
        candidates.append(app_storage_data)
    if home and home not in ("", "/"):
        candidates.append(os.path.join(home, "MC_Studio_Ultra"))
    candidates.append(os.path.join(temp_dir or tempfile.gettempdir(), "MC_Studio_Ultra"))
    for candidate in candidates:
        try:
            os.makedirs(candidate, exist_ok=True)
            fd, probe_path = tempfile.mkstemp(prefix=".mcstudio_write_test_", dir=candidate)
            os.close(fd)
            os.remove(probe_path)
            return os.path.abspath(candidate)
        except OSError:
            continue
    raise OSError("No se encontró almacenamiento privado escribible para MC Studio Ultra.")

BASE = resolve_app_data_dir(os.environ.get("FLET_APP_STORAGE_DATA"), SAFE_HOME)
PUBLIC_DL = "/storage/emulated/0/Download"
PUBLIC_STUDIO = "/storage/emulated/0/Download/MC_Studio_Ultra"
BEDROCK_GAME_CANDIDATES = [
    "/storage/emulated/0/Android/data/com.mojang.minecraftpe/files/games/com.mojang",
    "/storage/emulated/0/games/com.mojang",
]
GAME = next((path for path in BEDROCK_GAME_CANDIDATES if os.path.isdir(path)), BEDROCK_GAME_CANDIDATES[0])
JAVA_GAME_CANDIDATES = [
    "/storage/emulated/0/Android/data/net.kdt.pojavlaunch/files/.minecraft",
    "/storage/emulated/0/Android/data/net.kdt.pojavlaunch.debug/files/.minecraft",
    os.path.join(SAFE_HOME, ".minecraft"),
]
BEDROCK_PACK_DIRS = {
    "Resource": "resource_packs",
    "Behavior": "behavior_packs",
    "Skin": "skin_packs",
    "World": "minecraftWorlds",
    "Template": "world_templates",
}

DIS = os.path.join(BASE, "Desactivados")
WBKP = os.path.join(BASE, "Respaldo_Mundos")
LOG_FILE = os.path.join(BASE, "diagnostic_log.txt")
JAVA_SETTINGS_FILE = os.path.join(BASE, "java_settings.json")
GAME_PATHS_FILE = os.path.join(BASE, "game_paths.json")
DOWNLOAD_HISTORY_FILE = os.path.join(BASE, "download_history.json")
BOOT_ERRORS = []
MAX_ARCHIVE_ENTRIES = 10000
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_DEPTH = 3

def log_event(msg, is_err=False):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {'❌ ERROR' if is_err else 'ℹ️ INFO'}: {msg}"
    if is_err:
        BOOT_ERRORS.append(line)
    try:
        os.makedirs(BASE, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fp:
            fp.write(line + "\n")
    except Exception:
        pass

for d in [BASE, *(os.path.join(DIS, folder) for folder in BEDROCK_PACK_DIRS.values()), WBKP]:
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as ex:
        log_event(f"No se pudo crear {d}: {ex}", is_err=True)

log_event(f"Python {sys.version.split()[0]} | Flet {getattr(ft, '__version__', 'unknown')}")

CF_API = "".join(["https://", "api.", "curseforge", ".com/v1"])
CF_CDN = "".join(["https://", "edge.", "forgecdn", ".net/files"])

def load_download_history(path):
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if not isinstance(data, dict):
            return []
        recent = [
            item for item in data.get("recent", [])
            if isinstance(item, dict)
            and isinstance(item.get("title"), str)
            and isinstance(item.get("status"), str)
        ]
        for item in data.get("pending", []):
            if isinstance(item, dict) and isinstance(item.get("title"), str):
                recent.insert(0, {
                    "title": item["title"],
                    "path": "",
                    "edition": item.get("edition", "bedrock"),
                    "mod_id": item.get("mod_id"),
                    "status": "⚠️ Descarga interrumpida al cerrar la app; vuelve a intentarlo.",
                })
        return recent[:100]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError) as ex:
        log_event(f"Error leyendo el historial de descargas: {ex}", is_err=True)
        return []

def save_download_history(path, recent, pending):
    temp_path = ""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix="download_history_", dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(
                {"recent": recent[:100], "pending": pending},
                fp,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(temp_path, path)
        return True
    except (OSError, TypeError, ValueError) as ex:
        log_event(f"Error guardando el historial de descargas: {ex}", is_err=True)
        return False
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

def curseforge_cdn_url(file_id, file_name):
    file_id = str(file_id)
    if not file_id.isdigit() or len(file_id) < 5:
        return ""
    return f"{CF_CDN}/{file_id[:4]}/{file_id[4:]}/{urllib.parse.quote(file_name)}"

def open_url_with_retry(request, timeout, opener=None, sleep_fn=None, attempts=4):
    opener = opener or urllib.request.urlopen
    sleep_fn = sleep_fn or time.sleep
    last_error = None
    for attempt in range(attempts):
        try:
            return opener(request, timeout=timeout)
        except urllib.error.HTTPError as ex:
            if ex.code not in {408, 425, 429, 500, 502, 503, 504} or attempt == attempts - 1:
                raise
            last_error = ex
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as ex:
            if attempt == attempts - 1:
                raise urllib.error.URLError(
                    "No se pudo resolver el servidor o mantener la conexión. "
                    "Comprueba Internet/DNS e inténtalo de nuevo."
                ) from ex
            last_error = ex
        sleep_fn(min(0.6 * (2 ** attempt), 3.0))
    if last_error:
        raise last_error
    raise urllib.error.URLError("No fue posible conectar con CurseForge.")

def verify_zip_archive(path):
    if not zipfile.is_zipfile(path):
        raise ValueError("El archivo descargado no es un JAR/ZIP válido.")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            corrupt_entry = archive.testzip()
    except (OSError, zipfile.BadZipFile, EOFError) as ex:
        raise ValueError("El archivo descargado está incompleto o dañado; vuelve a intentarlo.") from ex
    if corrupt_entry:
        raise ValueError(f"El archivo descargado está dañado ({os.path.basename(corrupt_entry)}).")
    return True

def curseforge_download_url(mod_id, file_id, headers, open_url=None, sleep_fn=None):
    request = urllib.request.Request(
        f"{CF_API}/mods/{mod_id}/files/{file_id}/download-url",
        headers=headers,
    )
    with open_url_with_retry(request, 20, open_url, sleep_fn) as response:
        payload = json.loads(response.read().decode("utf-8"))
    url = payload.get("data") if isinstance(payload, dict) else None
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else ""

def download_curseforge_payload(
    mod_id, file_info, output_path, headers, max_bytes, open_url=None, sleep_fn=None
):
    opener = open_url or urllib.request.urlopen
    file_id = str(file_info.get("id", ""))
    file_name = os.path.basename(file_info.get("fileName", ""))
    direct_url = file_info.get("downloadUrl")
    urls = [direct_url] if isinstance(direct_url, str) and direct_url.startswith(("https://", "http://")) else []
    if not urls:
        try:
            resolved_url = curseforge_download_url(mod_id, file_id, headers, opener, sleep_fn)
            if resolved_url:
                urls.append(resolved_url)
        except urllib.error.HTTPError as ex:
            if ex.code != 404:
                raise
    cdn_url = curseforge_cdn_url(file_id, file_name)
    if not direct_url and cdn_url and cdn_url not in urls:
        urls.append(cdn_url)
    last_404 = None
    partial_path = output_path + ".part"
    index = 0
    while index < len(urls):
        url = urls[index]
        index += 1
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "MCStudioUltraAndroid/1.0", "Accept": "*/*"},
            )
            size = 0
            with open_url_with_retry(request, 45, opener, sleep_fn) as response, open(partial_path, "wb") as fp:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError("El archivo descargado supera el límite de 1 GB.")
                    fp.write(chunk)
            if size == 0:
                raise ValueError("CurseForge devolvió un archivo vacío.")
            verify_zip_archive(partial_path)
            os.replace(partial_path, output_path)
            return output_path
        except urllib.error.HTTPError as ex:
            if os.path.exists(partial_path):
                os.remove(partial_path)
            if ex.code != 404:
                raise
            last_404 = ex
            if direct_url and index == 1:
                try:
                    resolved_url = curseforge_download_url(mod_id, file_id, headers, opener, sleep_fn)
                    if resolved_url and resolved_url not in urls:
                        urls.append(resolved_url)
                except urllib.error.HTTPError as resolve_error:
                    if resolve_error.code != 404:
                        raise
                if cdn_url and cdn_url not in urls:
                    urls.append(cdn_url)
        except Exception:
            if os.path.exists(partial_path):
                os.remove(partial_path)
            raise
    if last_404:
        raise last_404
    raise ValueError("CurseForge no devolvió un enlace de descarga para este archivo.")

def plain_description(value):
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", str(value or ""))
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6])\s*>", "\n", text)
    text = re.sub(r"<[^>]*>", " ", text)
    text = unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())

def load_cf_vault():
    vp = os.path.join(BASE, "cf_keys_vault.json")
    vault = {"active_id": "", "keys": []}
    if os.path.isfile(vp):
        try:
            with open(vp, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict) and isinstance(data.get("keys"), list):
                vault = {
                    "active_id": str(data.get("active_id", "")),
                    "keys": [
                        key for key in data["keys"]
                        if isinstance(key, dict)
                        and isinstance(key.get("id"), str)
                        and isinstance(key.get("key"), str)
                    ],
                }
        except Exception as ex:
            log_event(f"Error leyendo bóveda: {ex}", is_err=True)
    if vault["keys"] and not any(key["id"] == vault["active_id"] for key in vault["keys"]):
        vault["active_id"] = vault["keys"][0]["id"]
    return vault

def save_cf_vault(vault):
    vp = os.path.join(BASE, "cf_keys_vault.json")
    try:
        with open(vp, "w", encoding="utf-8") as fp:
            json.dump(vault, fp, ensure_ascii=False, indent=2)
        return True
    except Exception as ex:
        log_event(f"Error guardando bóveda: {ex}", is_err=True)
        return False

def get_cf_key():
    v = load_cf_vault()
    act = next((k["key"] for k in v["keys"] if k["id"] == v.get("active_id")), "")
    return act or (v["keys"][0]["key"] if v["keys"] else "")

def cf_headers():
    return {"User-Agent": "MCStudioUltraAndroid/1.0", "Accept": "application/json", "x-api-key": get_cf_key()}

def is_bedrock_game_dir(path):
    if not isinstance(path, str) or not path or not os.path.isdir(path):
        return False
    expected = ("resource_packs", "behavior_packs", "minecraftWorlds", "minecraftpe", "skin_packs", "world_templates")
    return any(
        os.path.isdir(os.path.join(path, folder)) for folder in expected
    )

def is_bedrock_target_dir(path):
    return bool(
        isinstance(path, str)
        and os.path.isdir(path)
        and (
            os.path.basename(os.path.normpath(path)).lower() == "com.mojang"
            or is_bedrock_game_dir(path)
        )
    )

def update_bedrock_options_file(game_dir, backup_dir, updates):
    if not is_bedrock_game_dir(game_dir):
        raise FileNotFoundError(
            "No se detectó Bedrock. Configura su carpeta en Herramientas > Carpetas de juego."
        )
    options_dir = os.path.join(game_dir, "minecraftpe")
    options_path = os.path.join(options_dir, "options.txt")
    if not os.path.isfile(options_path):
        raise FileNotFoundError(
            "No existe minecraftpe/options.txt. Abre Minecraft Bedrock una vez y vuelve a intentarlo."
        )
    with open(options_path, "r", encoding="utf-8", errors="ignore") as fp:
        lines = fp.readlines()
    os.makedirs(backup_dir, exist_ok=True)
    shutil.copy2(options_path, os.path.join(backup_dir, f"options_{time.time_ns()}.txt"))
    output = []
    written = set()
    for line in lines:
        key = line.partition(":")[0]
        if key in updates:
            if key not in written:
                output.append(f"{key}:{updates[key]}\n")
                written.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in written:
            output.append(f"{key}:{value}\n")
    fd, temp_path = tempfile.mkstemp(prefix="options_", dir=options_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.writelines(output)
        os.replace(temp_path, options_path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

def detect_bedrock_game_dir():
    return next((path for path in BEDROCK_GAME_CANDIDATES if is_bedrock_game_dir(path)), "")

def is_java_game_dir(path):
    return bool(
        isinstance(path, str)
        and os.path.isdir(path)
        and (
            os.path.basename(os.path.normpath(path)).lower() == ".minecraft"
            or os.path.isdir(os.path.join(path, "versions"))
        )
    )

def detect_java_game_dir():
    return next((path for path in JAVA_GAME_CANDIDATES if is_java_game_dir(path)), "")

def default_java_game_dir():
    return detect_java_game_dir() or JAVA_GAME_CANDIDATES[0]

def load_java_game_dir():
    try:
        with open(JAVA_SETTINGS_FILE, "r", encoding="utf-8") as fp:
            path = json.load(fp).get("minecraft_dir", "")
        if isinstance(path, str) and path.strip():
            return os.path.abspath(os.path.expanduser(path.strip()))
    except FileNotFoundError:
        pass
    except Exception as ex:
        log_event(f"Error leyendo la ruta de PojavLauncher: {ex}", is_err=True)
    return default_java_game_dir()

def load_game_paths():
    paths = {
        "bedrock": detect_bedrock_game_dir() or GAME,
        "java": default_java_game_dir(),
        "downloads": PUBLIC_STUDIO,
        "bedrock_confirmed": False,
    }
    try:
        with open(GAME_PATHS_FILE, "r", encoding="utf-8") as fp:
            configured = json.load(fp)
        if isinstance(configured, dict):
            for key in paths:
                value = configured.get(key)
                if key == "bedrock_confirmed" and isinstance(value, bool):
                    paths[key] = value
                elif isinstance(value, str) and value.strip():
                    paths[key] = os.path.abspath(os.path.expanduser(value.strip()))
    except FileNotFoundError:
        legacy_java_path = load_java_game_dir()
        if legacy_java_path:
            paths["java"] = legacy_java_path
    except Exception as ex:
        log_event(f"Error leyendo rutas del juego: {ex}", is_err=True)
    return paths

def save_game_paths(paths):
    tmp_path = ""
    try:
        os.makedirs(BASE, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix="game_paths_", dir=BASE)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(paths, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, GAME_PATHS_FILE)
        return True
    except Exception as ex:
        log_event(f"Error guardando rutas del juego: {ex}", is_err=True)
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

def safe_extract_archive(archive_path, output_dir, budget=None, depth=0):
    if depth > MAX_ARCHIVE_DEPTH:
        raise ValueError("El paquete contiene demasiados archivos comprimidos anidados.")
    if budget is None:
        budget = {"entries": 0, "bytes": 0}
    root = os.path.realpath(output_dir)
    os.makedirs(root, exist_ok=True)
    with zipfile.ZipFile(archive_path, "r") as zf:
        for info in zf.infolist():
            budget["entries"] += 1
            if budget["entries"] > MAX_ARCHIVE_ENTRIES:
                raise ValueError("El paquete contiene demasiados archivos.")
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if name.startswith("/") or any(part == ".." for part in parts) or (parts and ":" in parts[0]):
                raise ValueError("El paquete contiene una ruta no permitida.")
            if not name or any(part == "." for part in parts) or any(part == "" for part in parts[:-1]):
                raise ValueError("El paquete contiene una ruta inválida.")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("El paquete contiene enlaces simbólicos no permitidos.")
            target = os.path.realpath(os.path.join(root, *parts))
            if os.path.commonpath((root, target)) != root:
                raise ValueError("El paquete intenta escribir fuera de su carpeta.")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info, "r") as source, open(target, "wb") as dest:
                while True:
                    remaining = MAX_EXTRACTED_BYTES - budget["bytes"]
                    chunk = source.read(min(65536, remaining + 1))
                    if not chunk:
                        break
                    if len(chunk) > remaining:
                        raise ValueError("El paquete supera el límite de extracción de 1 GB.")
                    dest.write(chunk)
                    budget["bytes"] += len(chunk)
    nested_archives = []
    for root_dir, _, files in os.walk(root):
        nested_archives.extend(
            os.path.join(root_dir, name)
            for name in files
            if name.lower().endswith((".mcpack", ".mcaddon", ".mcworld", ".mctemplate", ".zip"))
        )
    for nested_path in nested_archives:
        if not zipfile.is_zipfile(nested_path):
            continue
        unpacked_dir = nested_path + "_unpacked"
        safe_extract_archive(nested_path, unpacked_dir, budget, depth + 1)
        os.remove(nested_path)

def safe_pack_name(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(" .")
    return cleaned[:80] or "Minecraft_Pack"

def atomic_copytree(source_dir, destination_dir):
    parent_dir = os.path.dirname(destination_dir)
    os.makedirs(parent_dir, exist_ok=True)
    staging_parent = tempfile.mkdtemp(prefix=".mcstudio_stage_", dir=parent_dir)
    staging_dir = os.path.join(staging_parent, "payload")
    try:
        shutil.copytree(source_dir, staging_dir)
        if os.path.exists(destination_dir):
            raise FileExistsError(f"El destino ya existe: {destination_dir}")
        os.replace(staging_dir, destination_dir)
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)

def install_pack_to_folders(archive_path, game_dir=None):
    if not zipfile.is_zipfile(archive_path):
        raise Exception("El archivo no es un .mcpack/.mcaddon válido.")
    game_dir = game_dir or GAME
    tmp_dir = tempfile.mkdtemp(prefix="_tmp_ext_", dir=BASE)
    installed_paths = []
    try:
        safe_extract_archive(archive_path, tmp_dir)
        plans = []
        for root_dir, _, files in os.walk(tmp_dir):
            if "manifest.json" not in files:
                continue
            manifest_path = os.path.join(root_dir, "manifest.json")
            with open(manifest_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            modules = data.get("modules")
            if not isinstance(modules, list) or not modules:
                raise ValueError(f"Manifest sin módulos válidos: {manifest_path}")
            types = {str(module.get("type", "")).lower() for module in modules if isinstance(module, dict)}
            if types.intersection({"data", "script"}):
                dst_base = os.path.join(game_dir, "behavior_packs")
            elif "skin_pack" in types:
                dst_base = os.path.join(game_dir, "skin_packs")
            elif "world_template" in types:
                dst_base = os.path.join(game_dir, "world_templates")
            elif "resources" in types:
                dst_base = os.path.join(game_dir, "resource_packs")
            else:
                raise ValueError(f"Tipo de pack desconocido en {manifest_path}")
            header = data.get("header", {})
            display_name = header.get("name") if isinstance(header, dict) else None
            if isinstance(display_name, dict):
                display_name = next(iter(display_name.values()), None)
            plans.append((root_dir, dst_base, safe_pack_name(display_name or os.path.basename(root_dir))))
        if not plans:
            raise ValueError("No se encontró un manifest.json válido dentro del paquete.")
        for source_dir, dst_base, base_name in plans:
            os.makedirs(dst_base, exist_ok=True)
            dst_path = os.path.join(dst_base, base_name)
            suffix = 2
            while os.path.exists(dst_path):
                dst_path = os.path.join(dst_base, f"{base_name} ({suffix})")
                suffix += 1
            atomic_copytree(source_dir, dst_path)
            installed_paths.append(dst_path)
        return len(installed_paths)
    except Exception:
        for path in installed_paths:
            shutil.rmtree(path, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

def install_java_mod(file_path, minecraft_dir):
    if not file_path.lower().endswith(".jar"):
        raise ValueError("Para Minecraft Java se requiere un mod .jar.")
    if not os.path.isdir(minecraft_dir):
        raise ValueError("No se encontró la carpeta .minecraft de PojavLauncher. Configúrala en Herramientas.")
    verify_zip_archive(file_path)
    mods_dir = os.path.join(minecraft_dir, "mods")
    os.makedirs(mods_dir, exist_ok=True)
    file_name = os.path.basename(file_path)
    destination = os.path.join(mods_dir, file_name)
    if os.path.exists(destination):
        if os.path.getsize(destination) == os.path.getsize(file_path) and filecmp.cmp(destination, file_path, shallow=False):
            return destination
        raise FileExistsError(f"Ya existe {file_name} en mods/. No se sobrescribió.")
    fd, staging_path = tempfile.mkstemp(prefix=".mcstudio_mod_", suffix=".jar", dir=mods_dir)
    os.close(fd)
    try:
        shutil.copy2(file_path, staging_path)
        if os.path.getsize(staging_path) != os.path.getsize(file_path):
            raise OSError("La copia del mod quedó incompleta.")
        if os.path.exists(destination):
            raise FileExistsError(f"Ya existe {file_name} en mods/. No se sobrescribió.")
        os.replace(staging_path, destination)
    finally:
        if os.path.exists(staging_path):
            os.remove(staging_path)
    return destination

def install_world_archive(archive_path, game_dir, template=False):
    if not zipfile.is_zipfile(archive_path):
        raise ValueError("El archivo de mundo no es un ZIP válido.")
    tmp_dir = tempfile.mkdtemp(prefix="_tmp_world_", dir=BASE)
    installed_path = None
    try:
        safe_extract_archive(archive_path, tmp_dir)
        marker_names = {"world_template.json", "level.dat"} if template else {"level.dat"}
        candidates = []
        for root_dir, _, files in os.walk(tmp_dir):
            if marker_names.intersection(files):
                candidates.append(root_dir)
        if not candidates:
            kind = "plantilla" if template else "mundo"
            raise ValueError(f"No se encontró la estructura de un {kind} Bedrock en el archivo.")
        source_dir = min(candidates, key=lambda path: path.count(os.sep))
        target_dir = os.path.join(game_dir, "world_templates" if template else "minecraftWorlds")
        os.makedirs(target_dir, exist_ok=True)
        name = safe_pack_name(os.path.splitext(os.path.basename(archive_path))[0])
        installed_path = os.path.join(target_dir, name)
        suffix = 2
        while os.path.exists(installed_path):
            installed_path = os.path.join(target_dir, f"{name} ({suffix})")
            suffix += 1
        atomic_copytree(source_dir, installed_path)
        return 1, "plantilla" if template else "mundo"
    except Exception:
        if installed_path and os.path.exists(installed_path):
            shutil.rmtree(installed_path, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

def install_bedrock_file(archive_path, game_dir=None):
    game_dir = game_dir or GAME
    extension = os.path.splitext(archive_path)[1].lower()
    if extension == ".mcworld":
        return install_world_archive(archive_path, game_dir)
    if extension == ".mctemplate":
        try:
            return install_pack_to_folders(archive_path, game_dir), "pack"
        except ValueError as ex:
            if "No se encontró un manifest.json válido" not in str(ex):
                raise
            return install_world_archive(archive_path, game_dir, template=True)
    if extension in {".mcpack", ".mcaddon", ".zip"}:
        return install_pack_to_folders(archive_path, game_dir), "pack"
    raise ValueError(f"Formato Bedrock no compatible: {extension or 'sin extensión'}.")

def run_app_ui(page: ft.Page):
    global GAME
    page.title = "MC Studio Ultra — Android"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#050508"
    page.padding = 12
    lang = SYS_LANG
    configured_paths = load_game_paths()
    GAME = configured_paths["bedrock"]
    dl_pending = []
    dl_recent = load_download_history(DOWNLOAD_HISTORY_FILE)

    def persist_downloads():
        save_download_history(DOWNLOAD_HISTORY_FILE, dl_recent, dl_pending)

    edition = {"value": "bedrock"}
    java_game_dir = {"value": configured_paths["java"]}
    download_directory = {"value": configured_paths["downloads"]}
    game_path_fields = {}
    search_generation = {"value": 0}
    startup_search = {"complete": not bool(get_cf_key())}
    folder_picker = ft.FilePicker()
    share_service = ft.Share()
    try:
        if hasattr(page, "services"):
            for service in (folder_picker, share_service):
                if service not in page.services:
                    page.services.append(service)
    except Exception as ex:
        log_event(f"No se pudo registrar el selector de carpetas: {ex}", is_err=True)

    def tr(k):
        return I18N.get(lang, I18N["es"]).get(k, k)

    def notify(msg, color="#10b981"):
        try:
            sb = ft.SnackBar(ft.Text(msg, color="#ffffff", weight=ft.FontWeight.BOLD), bgcolor=color)
            if hasattr(page, "show_dialog"):
                page.show_dialog(sb)
            elif hasattr(page, "open"):
                page.open(sb)
            else:
                page.snack_bar = sb
                sb.open = True
                page.update()
        except Exception as ex:
            log_event(f"Notify fallback ({msg}): {ex}", is_err=True)

    def show_modal(dlg):
        try:
            if hasattr(page, "show_dialog"):
                page.show_dialog(dlg)
            elif hasattr(page, "open"):
                page.open(dlg)
            else:
                page.dialog = dlg
                dlg.open = True
                page.update()
        except Exception as ex:
            log_event(f"Error abriendo diálogo: {ex}", is_err=True)

    def persist_game_paths():
        paths = {
            "bedrock": GAME,
            "java": java_game_dir["value"],
            "downloads": download_directory["value"],
            "bedrock_confirmed": configured_paths["bedrock_confirmed"],
        }
        if not save_game_paths(paths):
            notify("No se pudieron guardar las rutas. Revisa el almacenamiento y los logs.", "#ef4444")
            return False
        configured_paths.update(paths)
        return True

    def set_game_path(kind, path):
        global GAME
        path = os.path.abspath(os.path.expanduser(path.strip()))
        if kind == "bedrock":
            if not is_bedrock_target_dir(path):
                notify("Selecciona la carpeta com.mojang de Minecraft Bedrock.", "#ef4444")
                return False
            GAME = path
            configured_paths["bedrock_confirmed"] = True
        elif kind == "java":
            if not is_java_game_dir(path):
                notify("Selecciona la carpeta .minecraft de PojavLauncher.", "#ef4444")
                return False
            java_game_dir["value"] = path
        elif kind == "downloads":
            if not os.path.isdir(path):
                notify("Selecciona una carpeta de descargas existente.", "#ef4444")
                return False
            download_directory["value"] = path
        else:
            raise ValueError(f"Tipo de ruta desconocido: {kind}")
        if not persist_game_paths():
            return False
        if kind in game_path_fields:
            game_path_fields[kind].value = path
        page.update()
        if kind == "bedrock" and not is_bedrock_game_dir(path):
            notify("Ruta guardada como destino; no se detectaron datos de Bedrock. El juego debe usar esta carpeta para ver lo instalado.", "#f59e0b")
        else:
            notify("✅ Carpeta guardada.", "#10b981")
        return True

    async def pick_game_path(kind, mod_item=None, after_select=None):
        initial = {
            "bedrock": GAME,
            "java": java_game_dir["value"],
            "downloads": download_directory["value"],
        }[kind]
        try:
            selected = await folder_picker.get_directory_path(
                dialog_title={
                    "bedrock": "Elige la carpeta com.mojang de Bedrock",
                    "java": "Elige la carpeta .minecraft de PojavLauncher",
                    "downloads": "Elige dónde guardar las descargas",
                }[kind],
                initial_directory=initial if os.path.isdir(initial) else None,
            )
        except Exception as ex:
            log_event(f"Error seleccionando carpeta {kind}: {ex}", is_err=True)
            notify(f"No se pudo abrir el selector: {str(ex)[:65]}", "#ef4444")
            return
        if not selected:
            return
        if set_game_path(kind, selected) and (mod_item or after_select):
            if kind != "bedrock" or bedrock_install_target_ready():
                if after_select:
                    after_select()
                elif mod_item:
                    start_download(mod_item, install_mod=True)

    def browse_game_path(kind, mod_item=None):
        page.run_task(pick_game_path, kind, mod_item)

    def save_path_from_field(kind):
        field = game_path_fields.get(kind)
        if field is None or not (field.value or "").strip():
            notify("Selecciona una carpeta válida primero.", "#f59e0b")
            return
        set_game_path(kind, field.value)

    def bedrock_install_target_ready():
        return is_bedrock_game_dir(GAME) or (
            configured_paths["bedrock_confirmed"] and is_bedrock_target_dir(GAME)
        )

    def detect_game_paths(_=None):
        global GAME
        found = False
        bedrock_path = detect_bedrock_game_dir()
        java_path = detect_java_game_dir()
        if bedrock_path:
            GAME = bedrock_path
            game_path_fields["bedrock"].value = bedrock_path
            found = True
        if java_path:
            java_game_dir["value"] = java_path
            game_path_fields["java"].value = java_path
            found = True
        if found and persist_game_paths():
            page.update()
            notify("✅ Carpetas detectadas y guardadas.", "#10b981")
        elif not found:
            notify("No se detectaron juegos. Usa Seleccionar carpeta para elegirlas manualmente.", "#f59e0b")

    url_launcher = ft.UrlLauncher()

    async def _launch_url(url, error_message):
        try:
            await url_launcher.launch_url(url)
        except Exception as ex:
            log_event(f"Error abriendo URL {url}: {ex}", is_err=True)
            notify(error_message, "#f59e0b")

    def launch_url(url, error_message):
        page.run_task(_launch_url, url, error_message)

    def close_modal(dlg):
        try:
            if hasattr(page, "pop_dialog"):
                page.pop_dialog()
            elif hasattr(page, "close"):
                page.close(dlg)
            else:
                dlg.open = False
                page.update()
        except Exception:
            dlg.open = False
            page.update()

    def open_key_manager(_=None):
        key_name_input = ft.TextField(
            label="Nombre para esta key",
            hint_text="Personal, prueba, respaldo…",
            bgcolor="#181828",
            border_color="#334155",
        )
        key_value_input = ft.TextField(
            label="API Key de CurseForge",
            hint_text="Pega tu API key",
            password=True,
            can_reveal_password=True,
            bgcolor="#181828",
            border_color="#334155",
        )
        key_entries = ft.Column(spacing=8)

        def persist_vault(vault):
            if not save_cf_vault(vault):
                notify("No se pudieron guardar las API keys. Revisa el almacenamiento y los logs.", "#ef4444")
                return False
            return True

        def activate_key(key_id):
            vault = load_cf_vault()
            if not any(item["id"] == key_id for item in vault["keys"]):
                notify("La key ya no está disponible.", "#ef4444")
                render_keys()
                return
            vault["active_id"] = key_id
            if persist_vault(vault):
                render_keys()
                notify("✅ API key activa. Se usará en las próximas consultas.", "#10b981")
                search_cf(initial=True)

        def delete_key(key_id):
            vault = load_cf_vault()
            vault["keys"] = [item for item in vault["keys"] if item["id"] != key_id]
            if vault.get("active_id") == key_id:
                vault["active_id"] = vault["keys"][0]["id"] if vault["keys"] else ""
            if persist_vault(vault):
                render_keys()
                if not vault["keys"]:
                    tutorial_banner.visible = True
                    store_list.controls.clear()
                    page.update()
                else:
                    search_cf(initial=True)
                notify("Key eliminada del almacenamiento de esta app.", "#f59e0b")

        def confirm_delete_key(key_id, display_name):
            confirm_dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text("Quitar API key"),
                content=ft.Text(f"¿Quitar «{display_name}» de este dispositivo?"),
                actions=[
                    ft.TextButton("Cancelar", on_click=lambda e: close_modal(confirm_dialog)),
                    ft.FilledButton(
                        "Quitar",
                        bgcolor="#ef4444",
                        color="#ffffff",
                        on_click=lambda e: (close_modal(confirm_dialog), delete_key(key_id)),
                    ),
                ],
            )
            show_modal(confirm_dialog)

        async def test_key(key_id):
            vault = load_cf_vault()
            key = next((item["key"] for item in vault["keys"] if item["id"] == key_id), "")
            if not key:
                notify("No se encontró esa API key.", "#ef4444")
                return
            params = urllib.parse.urlencode({"gameId": 432, "pageSize": 1, "index": 0})

            def validate():
                request = urllib.request.Request(
                    f"{CF_API}/mods/search?{params}",
                    headers={"User-Agent": "MCStudioUltraAndroid/1.0", "Accept": "application/json", "x-api-key": key},
                )
                with open_url_with_retry(request, 20) as response:
                    return response.status

            try:
                await asyncio.to_thread(validate)
                notify("✅ CurseForge aceptó la key.", "#10b981")
            except urllib.error.HTTPError as ex:
                if ex.code in (401, 403):
                    notify(f"CurseForge rechazó esta key (HTTP {ex.code}).", "#ef4444")
                else:
                    notify(f"No se pudo validar la key: HTTP {ex.code}.", "#f59e0b")
            except Exception as ex:
                notify(f"No se pudo conectar para probar la key: {str(ex)[:60]}", "#f59e0b")

        def render_keys():
            vault = load_cf_vault()
            key_entries.controls.clear()
            if not vault["keys"]:
                key_entries.controls.append(
                    ft.Text("Aún no hay keys guardadas. Añade una abajo.", color="#94a3b8", size=12)
                )
            for entry in vault["keys"]:
                active = entry["id"] == vault.get("active_id")
                key_name = entry.get("name") or "CurseForge"
                masked = f"{entry['key'][:5]}••••••{entry['key'][-4:]}" if len(entry["key"]) > 9 else "••••••••"
                key_entries.controls.append(
                    ft.Container(
                        bgcolor="#151522",
                        border=ft.Border.all(1, "#10b981" if active else "#262638"),
                        border_radius=12,
                        padding=10,
                        animate_opacity=ft.Animation(220, ft.AnimationCurve.EASE_OUT),
                        content=ft.Column([
                            ft.Row([
                                ft.Column([
                                    ft.Text(f"{'🟢 ACTIVA · ' if active else ''}{key_name}", color="#ffffff", weight=ft.FontWeight.BOLD, size=12),
                                    ft.Text(masked, color="#94a3b8", size=11),
                                ], expand=True, spacing=3),
                                ft.IconButton(
                                    ft.Icons.DELETE_OUTLINE,
                                    tooltip="Quitar key",
                                    icon_color="#f87171",
                                    on_click=lambda e, kid=entry["id"], name=key_name: confirm_delete_key(kid, name),
                                ),
                            ]),
                            ft.Row([
                                ft.OutlinedButton(
                                    "En uso" if active else "Usar",
                                    expand=True,
                                    disabled=active,
                                    on_click=lambda e, kid=entry["id"]: activate_key(kid),
                                ),
                                ft.TextButton("Probar", on_click=lambda e, kid=entry["id"]: page.run_task(test_key, kid)),
                            ], spacing=6),
                        ], spacing=5),
                    )
                )
            page.update()

        def add_key(_=None):
            name = (key_name_input.value or "").strip() or f"CurseForge {len(load_cf_vault()['keys']) + 1}"
            key = (key_value_input.value or "").strip()
            if len(key) < 12:
                notify("Pega una API key válida de CurseForge.", "#ef4444")
                return
            vault = load_cf_vault()
            if any(item["key"] == key for item in vault["keys"]):
                notify("Esa API key ya está guardada.", "#f59e0b")
                return
            key_id = f"k_{time.time_ns()}"
            vault["keys"].append({"id": key_id, "name": name, "key": key})
            vault["active_id"] = key_id
            if persist_vault(vault):
                key_name_input.value = ""
                key_value_input.value = ""
                render_keys()
                notify("✅ Key guardada de forma privada en este dispositivo.", "#10b981")
                search_cf(initial=True)

        render_keys()
        key_dialog = ft.AlertDialog(
            modal=True,
            bgcolor="#11111a",
            title=ft.Text("🔑 Administrar API keys", color="#38bdf8", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=340,
                height=500,
                content=ft.Column([
                    ft.Text(
                        "Guarda varias keys, prueba su acceso y elige cuál se enviará a CurseForge. Las keys se muestran ocultas.",
                        color="#94a3b8",
                        size=11,
                    ),
                    key_entries,
                    ft.Divider(color="#262638"),
                    key_name_input,
                    key_value_input,
                    ft.FilledButton(
                        "＋ Guardar key",
                        bgcolor="#10b981",
                        color="#000000",
                        expand=True,
                        on_click=add_key,
                    ),
                ], spacing=10, scroll=ft.ScrollMode.ADAPTIVE),
            ),
            actions=[ft.TextButton("Cerrar", on_click=lambda e: close_modal(key_dialog))],
        )
        show_modal(key_dialog)

    def open_with_minecraft(file_path):
        if not os.path.isfile(file_path):
            log_event(f"Archivo no encontrado: {file_path}", is_err=True)
            notify("Archivo no encontrado", "#ef4444")
            return
        async def share_package():
            try:
                await share_service.share_files(
                    [
                        ft.ShareFile(
                            path=os.path.abspath(file_path),
                            name=os.path.basename(file_path),
                            mime_type="application/zip",
                        )
                    ],
                    title="Abrir paquete con Minecraft",
                    text="Selecciona Minecraft para importar este paquete.",
                    download_fallback_enabled=False,
                    mail_to_fallback_enabled=False,
                )
                notify("Elige Minecraft en el menú de Android para importar el paquete.", "#38bdf8")
            except Exception as ex:
                log_event(f"No se pudo abrir el selector nativo para {file_path}: {ex}", is_err=True)
                notify(
                    f"No se pudo abrir el menú para Minecraft. El archivo sigue guardado en {file_path}",
                    "#f59e0b",
                )

        page.run_task(share_package)

    # Escaner nativo de archivos .mcpack / .mcaddon en Download y carpeta interna (sin plugins externos)
    def open_file_scanner(_=None):
        found_files = []
        for folder in dict.fromkeys([download_directory["value"], PUBLIC_DL, PUBLIC_STUDIO, BASE]):
            if os.path.isdir(folder):
                try:
                    for fn in sorted(os.listdir(folder)):
                        if fn.lower().endswith((".mcpack", ".mcaddon", ".mcworld", ".mctemplate", ".zip")):
                            found_files.append(os.path.join(folder, fn))
                except Exception as ex:
                    log_event(f"Sin lectura en {folder}: {ex}", is_err=True)

        items_col = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, height=280)
        if not found_files:
            items_col.controls.append(ft.Text("No se encontraron .mcpack, .mcaddon, .mcworld o .mctemplate.\nDescarga desde CurseForge o selecciona una carpeta de descargas en Herramientas.", size=12, color="#94a3b8"))
        else:
            for fp in found_files[:30]:
                bn = os.path.basename(fp)
                def _inst_auto(e, p=fp):
                    close_modal(dlg_scan)
                    install_local_bedrock_file(p)

                items_col.controls.append(ft.Container(
                    bgcolor="#181828", border_radius=12, padding=10,
                    content=ft.Column([
                        ft.Text(bn, size=12, weight=ft.FontWeight.BOLD, color="#ffffff"),
                        ft.Row([
                            ft.FilledButton("⚡ Auto", bgcolor="#10b981", color="#000000", expand=True, on_click=_inst_auto),
                            ft.FilledButton("🎮 Abrir MC", bgcolor="#3b82f6", color="#ffffff", expand=True, on_click=lambda e, p=fp: (close_modal(dlg_scan), open_with_minecraft(p)))
                        ], spacing=6)
                    ], spacing=6)
                ))

        dlg_scan = ft.AlertDialog(
            modal=True,
            bgcolor="#11111a",
            title=ft.Text(f"📂 Paquetes encontrados ({len(found_files)})", color="#38bdf8", weight=ft.FontWeight.BOLD, size=15),
            content=ft.Container(width=330, content=items_col),
            actions=[ft.TextButton("Cerrar", on_click=lambda e: close_modal(dlg_scan))]
        )
        show_modal(dlg_scan)

    # Banner interactivo de API Key visible en la pantalla principal si falta clave
    inline_key_input = ft.TextField(hint_text=tr("key_ph"), bgcolor="#181828", border_color="#f97316", password=True, can_reveal_password=True, expand=True)

    def save_inline_key(_=None):
        kv = (inline_key_input.value or "").strip()
        if len(kv) < 12:
            notify("Pega una API Key válida ($2a$10$...)", "#ef4444")
            return
        v = load_cf_vault()
        existing = next((key for key in v["keys"] if key["key"] == kv), None)
        nid = existing["id"] if existing else f"k_{time.time_ns()}"
        if not existing:
            v["keys"].append({"id": nid, "name": "Key Android", "key": kv})
        v["active_id"] = nid
        if not save_cf_vault(v):
            notify("No se pudo guardar la API Key. Revisa el almacenamiento y los logs.", "#ef4444")
            return
        tutorial_banner.visible = False
        page.update()
        notify("✅ API Key guardada en tu teléfono", "#10b981")
        search_cf(initial=True)

    tutorial_banner = ft.Container(
        visible=not bool(get_cf_key()),
        bgcolor="#161624",
        border=ft.Border.all(1, "#f97316"),
        border_radius=16,
        padding=12,
        content=ft.Column([
            ft.Text(tr("tut_title"), size=15, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Text(tr("tut_sub"), size=12, color="#e2e8f0"),
            ft.Text("1. Abre https://curseforge.com y crea tu API Key.\n2. Pégala aquí abajo y toca Guardar:", size=11, color="#94a3b8"),
            ft.Row([inline_key_input]),
            ft.Row([
                ft.FilledButton("🌐 Ir a CurseForge", bgcolor="#334155", color="#ffffff", expand=True, on_click=lambda e: launch_url("https://curseforge.com", "No se pudo abrir CurseForge")),
                ft.FilledButton(tr("tut_btn"), bgcolor="#10b981", color="#000000", expand=True, on_click=save_inline_key),
            ], spacing=8),
            ft.TextButton("🔑 Administrar varias API keys", on_click=open_key_manager),
        ], spacing=8)
    )

    store_list = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True)
    search_box = ft.TextField(hint_text=tr("search"), bgcolor="#12121c", border_color="#f97316", border_radius=14, expand=True)

    def download_mod_file(mod_item, game_edition, target_dir, private_fallback=False):
        request = urllib.request.Request(
            f"{CF_API}/mods/{mod_item['id']}/files?pageSize=50&index=0",
            headers=cf_headers(),
        )
        response = open_url_with_retry(request, 20)
        with response:
            files = json.loads(response.read().decode("utf-8")).get("data", [])
        valid_extensions = (".jar",) if game_edition == "java" else (
            ".mcaddon", ".mcpack", ".mcworld", ".mctemplate", ".zip"
        )
        candidates = [
            item for item in files
            if isinstance(item.get("fileName"), str)
            and item["fileName"].lower().endswith(valid_extensions)
        ]
        if not candidates:
            expected = ".jar" if game_edition == "java" else ".mcpack/.mcaddon/.mcworld/.mctemplate"
            raise ValueError(f"CurseForge no ofrece un archivo compatible ({expected}).")
        try:
            os.makedirs(target_dir, exist_ok=True)
            probe_fd, probe_path = tempfile.mkstemp(prefix=".mcstudio_write_test_", dir=target_dir)
            os.close(probe_fd)
            os.remove(probe_path)
        except OSError as ex:
            if not private_fallback:
                raise OSError(f"No se puede escribir en la carpeta de descargas: {ex}") from ex
            log_event(f"Sin permiso en {target_dir}; usando almacenamiento interno para la instalación: {ex}")
            target_dir = BASE
            os.makedirs(target_dir, exist_ok=True)
        last_error = None
        for file_info in candidates:
            file_name = os.path.basename(file_info["fileName"])
            stem, extension = os.path.splitext(file_name)
            base_name = f"{safe_pack_name(stem)}{extension.lower()}"
            out_file = os.path.join(target_dir, base_name)
            suffix = 2
            while os.path.exists(out_file):
                out_file = os.path.join(target_dir, f"{safe_pack_name(stem)} ({suffix}){extension.lower()}")
                suffix += 1
            try:
                return download_curseforge_payload(
                    mod_item["id"],
                    file_info,
                    out_file,
                    cf_headers(),
                    MAX_EXTRACTED_BYTES,
                )
            except urllib.error.HTTPError as ex:
                if os.path.exists(out_file):
                    os.remove(out_file)
                if ex.code != 404:
                    raise
                last_error = ex
            except urllib.error.URLError:
                if os.path.exists(out_file):
                    os.remove(out_file)
                raise
            except ValueError as ex:
                if os.path.exists(out_file):
                    os.remove(out_file)
                last_error = ex
        if isinstance(last_error, urllib.error.HTTPError):
            raise ValueError(
                f"CurseForge devolvió 404 para los {len(candidates)} archivos compatibles. "
                "Prueba más tarde o revisa que el proyecto siga disponible."
            ) from last_error
        if last_error:
            raise last_error
        raise ValueError("No se pudo encontrar un archivo descargable en CurseForge.")

    async def download_worker(job_id, mod_item, game_edition, open_in_mc, install_mod):
        out_file = ""
        try:
            out_file = await asyncio.to_thread(
                download_mod_file,
                mod_item,
                game_edition,
                download_directory["value"],
                install_mod,
            )
            used_private_storage = (
                os.path.abspath(os.path.dirname(out_file)) == os.path.abspath(BASE)
                and os.path.abspath(download_directory["value"]) != os.path.abspath(BASE)
            )
            if game_edition == "java":
                if install_mod:
                    install_java_mod(out_file, java_game_dir["value"])
                    status = "✅ Instalado en PojavLauncher (requiere loader/versión compatible)"
                    notify(f"✅ Mod Java instalado: {mod_item['title']}", "#10b981")
                else:
                    status = "📥 .jar guardado; no se instaló en PojavLauncher"
                    notify(f"📥 Mod Java descargado: {mod_item['title']}", "#38bdf8")
            elif open_in_mc:
                status = "📥 Descargado; enviado a Minecraft para importarlo"
                open_with_minecraft(out_file)
            elif install_mod:
                count, kind = install_bedrock_file(out_file, GAME)
                status = f"✅ Instalado ({count} {kind})"
                refresh_my_mods()
                notify(f"✅ {kind.capitalize()} instalado: {mod_item['title']}", "#10b981")
            else:
                status = "📥 Descargado sin instalar"
                notify(f"📥 Guardado en {download_directory['value']}", "#38bdf8")
            if used_private_storage:
                status += " • guardado en almacenamiento interno por falta de permiso en la carpeta elegida"
                notify("Sin permiso en la carpeta elegida; instalado desde el almacenamiento interno de la app.", "#f59e0b")
            dl_recent.insert(0, {
                "title": mod_item["title"],
                "path": out_file,
                "status": status,
                "edition": game_edition,
                "mod_id": mod_item.get("id"),
            })
        except urllib.error.URLError as ex:
            message = (
                "Sin conexión o DNS temporalmente disponible. Comprueba Internet y toca «Reintentar»."
            )
            log_event(f"Red/DNS al descargar {mod_item['title']}: {ex}")
            dl_recent.insert(0, {
                "title": mod_item["title"],
                "path": "",
                "status": f"⚠️ {message}",
                "edition": game_edition,
                "mod_id": mod_item.get("id"),
            })
            notify(message, "#f59e0b")
        except Exception as ex:
            log_event(f"Error descargando {mod_item['title']}: {ex}", is_err=True)
            dl_recent.insert(0, {
                "title": mod_item["title"],
                "path": out_file if os.path.isfile(out_file) else "",
                "status": f"❌ Error: {str(ex)[:80]}",
                "edition": game_edition,
                "mod_id": mod_item.get("id"),
            })
            notify(f"❌ {str(ex)[:80]}", "#ef4444")
        finally:
            dl_pending[:] = [job for job in dl_pending if job["id"] != job_id]
            persist_downloads()
            refresh_dl_tab()

    def install_local_bedrock_file(file_path):
        if not bedrock_install_target_ready():
            prompt_missing_game_path(None, "bedrock", file_path)
            return
        try:
            count, kind = install_bedrock_file(file_path, GAME)
            dl_recent.insert(0, {
                "title": os.path.basename(file_path),
                "path": file_path,
                "status": f"✅ Instalado ({count} {kind})",
                "edition": "bedrock",
            })
            persist_downloads()
            refresh_my_mods()
            refresh_dl_tab()
            notify(f"✅ {kind.capitalize()} instalado ({count}).", "#10b981")
        except Exception as ex:
            log_event(f"Error instalando archivo Bedrock {file_path}: {ex}", is_err=True)
            notify(f"No se pudo instalar: {str(ex)[:65]}", "#ef4444")

    def install_local_java_file(file_path):
        if not is_java_game_dir(java_game_dir["value"]):
            prompt_missing_game_path(None, "java", file_path)
            return
        try:
            install_java_mod(file_path, java_game_dir["value"])
            for entry in dl_recent:
                if entry.get("path") == file_path:
                    entry["status"] = "✅ Instalado en PojavLauncher (requiere loader/versión compatible)"
                    break
            persist_downloads()
            refresh_my_mods()
            refresh_dl_tab()
            notify("✅ Mod Java instalado en PojavLauncher.", "#10b981")
        except Exception as ex:
            log_event(f"Error instalando mod Java {file_path}: {ex}", is_err=True)
            notify(f"No se pudo instalar: {str(ex)[:65]}", "#ef4444")

    def prompt_missing_game_path(mod_item, game_edition, local_file=None):
        display_name = "PojavLauncher" if game_edition == "java" else "Minecraft Bedrock"
        local_bedrock = local_file and game_edition == "bedrock"
        download_only_label = "Abrir con Minecraft" if local_bedrock else "Descargar sin instalar"
        if local_bedrock:
            on_download_only = lambda e: (close_modal(dlg), open_with_minecraft(local_file))
        elif local_file:
            on_download_only = lambda e: close_modal(dlg)
        else:
            on_download_only = lambda e: (close_modal(dlg), start_download(mod_item, install_mod=False))
        if local_file and game_edition == "java":
            dialog_message = f"Selecciona la carpeta .minecraft de PojavLauncher para instalar {os.path.basename(local_file)}."
        elif local_bedrock:
            dialog_message = "Puedes seleccionar la carpeta de Bedrock para instalarlo o abrirlo con Minecraft para importarlo."
        else:
            dialog_message = "Configura la carpeta del juego para instalar automáticamente. También puedes descargar el archivo sin instalarlo."
        after_select = (
            (lambda: install_local_java_file(local_file))
            if local_file and game_edition == "java"
            else (lambda: install_local_bedrock_file(local_file)) if local_file else None
        )
        dialog_actions = [ft.TextButton("Cancelar", on_click=lambda e: close_modal(dlg))]
        if mod_item or local_bedrock:
            dialog_actions.append(ft.TextButton(download_only_label, on_click=on_download_only))
        dialog_actions.append(
            ft.FilledButton(
                "Elegir carpeta",
                bgcolor="#2563eb",
                color="#ffffff",
                on_click=lambda e: (
                    close_modal(dlg),
                    page.run_task(pick_game_path, game_edition, mod_item, after_select),
                ),
            )
        )
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"No se encontró {display_name}"),
            content=ft.Text(dialog_message),
            actions=dialog_actions,
        )
        show_modal(dlg)

    def start_download(mod_item, open_in_mc=False, install_mod=True):
        game_edition = mod_item.get("edition", edition["value"])
        if install_mod and not open_in_mc and (
            (game_edition == "java" and not is_java_game_dir(java_game_dir["value"]))
            or (game_edition == "bedrock" and not bedrock_install_target_ready())
        ):
            prompt_missing_game_path(mod_item, game_edition)
            return
        job_id = f"{time.time_ns()}_{len(dl_pending)}"
        mode = ("Instalar Java" if install_mod else "Descargar Java") if game_edition == "java" else ("Minecraft" if open_in_mc else "Auto")
        dl_pending.append({
            "id": job_id,
            "title": mod_item["title"],
            "mode": mode,
            "edition": game_edition,
            "mod_id": mod_item.get("id"),
        })
        persist_downloads()
        refresh_dl_tab()
        notify(f"⬇ Descargando {mod_item['title']}...", "#f97316")
        page.run_task(download_worker, job_id, mod_item, game_edition, open_in_mc, install_mod)

    def open_mod_details(mod_item):
        downloads_text = ft.Text(f"⬇ {mod_item.get('pop', 0):,}", color="#38bdf8", size=12)
        likes_text = ft.Text(f"♥ {mod_item.get('likes', 0):,}", color="#fb7185", size=12)
        summary_text = ft.Text(mod_item.get("desc") or "Cargando ficha del proyecto…", color="#cbd5e1", size=12)
        metadata_text = ft.Text("", color="#94a3b8", size=11)
        description_text = ft.Text("", color="#cbd5e1", size=12, selectable=True)
        category_text = ft.Text("", color="#94a3b8", size=11)
        gallery = ft.Column(spacing=6, visible=False)
        screenshot_image = ft.Image(
            src=mod_item.get("logo") or "https://placehold.co/640x360/11111a/94a3b8?text=CurseForge",
            width=280,
            height=180,
            fit=ft.BoxFit.CONTAIN,
            border_radius=12,
            animate_opacity=ft.Animation(260, ft.AnimationCurve.EASE_OUT),
        )
        screenshot_counter = ft.Text("", color="#94a3b8", size=11)
        screenshot_state = {"urls": [], "index": 0}

        def select_screenshot(direction):
            urls = screenshot_state["urls"]
            if not urls:
                return
            screenshot_state["index"] = (screenshot_state["index"] + direction) % len(urls)
            screenshot_image.opacity = 0.25
            screenshot_image.src = urls[screenshot_state["index"]]
            screenshot_counter.value = f"Imagen {screenshot_state['index'] + 1} de {len(urls)}"
            page.update()
            screenshot_image.opacity = 1
            page.update()

        gallery.controls.extend([
            screenshot_image,
            ft.Row([
                ft.IconButton(ft.Icons.CHEVRON_LEFT, tooltip="Imagen anterior", on_click=lambda e: select_screenshot(-1)),
                screenshot_counter,
                ft.IconButton(ft.Icons.CHEVRON_RIGHT, tooltip="Siguiente imagen", on_click=lambda e: select_screenshot(1)),
            ], alignment=ft.MainAxisAlignment.CENTER),
        ])
        logo_url = mod_item.get("logo")
        hero = ft.Image(
            src=logo_url,
            width=76,
            height=76,
            fit=ft.BoxFit.COVER,
            border_radius=14,
            error_content=ft.Container(
                width=76,
                height=76,
                bgcolor="#1e293b",
                border_radius=14,
                content=ft.Icon(ft.Icons.EXTENSION, color="#38bdf8", size=36),
            ),
        ) if logo_url else ft.Icon(ft.Icons.EXTENSION, color="#38bdf8", size=54)
        details_column = ft.Column(
            spacing=10,
            scroll=ft.ScrollMode.ADAPTIVE,
            controls=[
                ft.Row([
                    hero,
                    ft.Column([
                        ft.Text(mod_item["title"], size=17, weight=ft.FontWeight.BOLD, color="#ffffff"),
                        ft.Text(f"{'Java' if mod_item.get('edition') == 'java' else 'Bedrock'} • CurseForge", size=11, color="#94a3b8"),
                    ], expand=True, spacing=4),
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([downloads_text, likes_text], spacing=18),
                summary_text,
                gallery,
                metadata_text,
                category_text,
                ft.Text("Descripción completa", size=13, weight=ft.FontWeight.BOLD, color="#38bdf8"),
                description_text,
            ],
        )
        detail_dialog = ft.AlertDialog(
            modal=True,
            bgcolor="#11111a",
            title=ft.Text("🔎 Detalles del mod", color="#38bdf8", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=320,
                height=540,
                content=details_column,
                animate_opacity=ft.Animation(220, ft.AnimationCurve.EASE_OUT),
            ),
            actions=[
                ft.TextButton(
                    "Ver en CurseForge",
                    on_click=lambda e: launch_url(
                        mod_item.get("website_url") or "https://www.curseforge.com/minecraft",
                        "No se pudo abrir la página de CurseForge.",
                    ),
                ),
                ft.TextButton("Cerrar", on_click=lambda e: close_modal(detail_dialog)),
                ft.FilledButton(
                    "📥 Descargar / instalar",
                    bgcolor="#10b981",
                    color="#000000",
                    on_click=lambda e: (
                        close_modal(detail_dialog),
                        start_download(
                            mod_item,
                            open_in_mc=False,
                            install_mod=True,
                        ),
                    ),
                ),
            ],
        )
        show_modal(detail_dialog)

        async def fetch_details():
            try:
                def request_details():
                    request = urllib.request.Request(
                        f"{CF_API}/mods/{mod_item['id']}",
                        headers=cf_headers(),
                    )
                    with open_url_with_retry(request, 20) as response:
                        result = json.loads(response.read().decode("utf-8"))
                    data = result.get("data") if isinstance(result, dict) else None
                    if not isinstance(data, dict):
                        raise ValueError("CurseForge no devolvió los detalles del proyecto.")
                    return data

                data = await asyncio.to_thread(request_details)
                downloads = data.get("downloadCount", mod_item.get("pop", 0))
                likes = data.get("thumbsUpCount", mod_item.get("likes", 0))
                downloads_text.value = f"⬇ {downloads:,}" if isinstance(downloads, int) else "⬇ —"
                likes_text.value = f"♥ {likes:,}" if isinstance(likes, int) else "♥ —"
                summary_text.value = str(data.get("summary") or mod_item.get("desc") or "")
                description_text.value = plain_description(data.get("description") or "") or "Sin descripción detallada."
                latest_files = data.get("latestFiles") or []
                latest = latest_files[0] if latest_files and isinstance(latest_files[0], dict) else {}
                versions = latest.get("gameVersions") or []
                metadata = []
                if data.get("dateModified"):
                    metadata.append(f"Actualizado: {str(data['dateModified'])[:10]}")
                if versions:
                    metadata.append(f"Versiones: {', '.join(str(version) for version in versions[:8])}")
                if latest.get("fileName"):
                    metadata.append(f"Archivo reciente: {latest['fileName']}")
                metadata_text.value = " • ".join(metadata)
                categories = [
                    str(category.get("name"))
                    for category in (data.get("categories") or [])
                    if isinstance(category, dict) and category.get("name")
                ]
                authors = [
                    str(author.get("name"))
                    for author in (data.get("authors") or [])
                    if isinstance(author, dict) and author.get("name")
                ]
                category_text.value = " • ".join(
                    part for part in [
                        f"Categorías: {', '.join(categories[:6])}" if categories else "",
                        f"Autores: {', '.join(authors[:4])}" if authors else "",
                    ] if part
                )
                screenshots = [
                    screenshot.get("url")
                    for screenshot in (data.get("screenshots") or [])
                    if isinstance(screenshot, dict)
                    and isinstance(screenshot.get("url"), str)
                    and screenshot["url"].startswith(("https://", "http://"))
                ]
                if screenshots:
                    screenshot_state["urls"] = screenshots
                    screenshot_state["index"] = 0
                    screenshot_image.src = screenshots[0]
                    screenshot_counter.value = f"Imagen 1 de {len(screenshots)}"
                    gallery.visible = True
                page.update()
            except Exception as ex:
                log_event(f"Error cargando detalles CurseForge para {mod_item.get('title')}: {ex}", is_err=True)
                description_text.value = "No se pudo cargar la ficha completa. Puedes seguir viendo el resumen y las estadísticas de búsqueda."
                page.update()

        page.run_task(fetch_details)

    def search_cf(_=None, initial=False):
        if not get_cf_key():
            tutorial_banner.visible = True
            page.update()
            notify("Primero guarda tu API Key arriba 👆", "#f59e0b")
            return
        query = (search_box.value or "").strip()
        if not query and not initial:
            notify("Escribe el nombre del mod o addon que quieres buscar.", "#f59e0b")
            return
        startup_search["complete"] = False
        search_generation["value"] += 1
        generation = search_generation["value"]
        game_edition = edition["value"]
        game_id = 432 if game_edition == "java" else 78022
        params = urllib.parse.urlencode({
            "gameId": game_id,
            "searchFilter": query,
            "sortField": 2,
            "sortOrder": "desc",
            "pageSize": 20,
            "index": 0,
        })
        store_list.controls.clear()
        store_list.controls.append(ft.ProgressBar(color="#f97316"))
        page.update()

        async def _fetch():
            try:
                def request_search():
                    request = urllib.request.Request(f"{CF_API}/mods/search?{params}", headers=cf_headers())
                    with open_url_with_retry(request, 20) as response:
                        return json.loads(response.read().decode("utf-8")).get("data", [])
                mods = await asyncio.to_thread(request_search)
                if generation != search_generation["value"]:
                    return
                cards = []
                for m in mods:
                    logo_data = m.get("logo")
                    logo = logo_data.get("thumbnailUrl") if isinstance(logo_data, dict) else ""
                    links = m.get("links")
                    downloads = m.get("downloadCount", 0)
                    if not isinstance(downloads, int):
                        downloads = 0
                    likes = m.get("thumbsUpCount", 0)
                    if not isinstance(likes, int):
                        likes = 0
                    item = {
                        "id": m["id"],
                        "title": str(m.get("name") or "Mod"),
                        "desc": str(m.get("summary") or ""),
                        "pop": downloads,
                        "likes": likes,
                        "logo": logo,
                        "slug": str(m.get("slug") or ""),
                        "website_url": str(links.get("websiteUrl") or "") if isinstance(links, dict) else "",
                        "edition": game_edition,
                    }
                    card = ft.Container(
                        bgcolor="#0f0f17", border=ft.Border.all(1, "#1e1e2e"), border_radius=16, padding=12,
                        animate_opacity=ft.Animation(260, ft.AnimationCurve.EASE_OUT),
                        animate_size=ft.Animation(260, ft.AnimationCurve.EASE_OUT),
                        content=ft.Column([
                            ft.Row([
                                ft.Image(src=logo, width=54, height=54, border_radius=10) if logo else ft.Icon(ft.Icons.EXTENSION, color="#f97316", size=44),
                                ft.Column([
                                    ft.Text(item["title"], size=15, weight=ft.FontWeight.BOLD, color="#ffffff"),
                                    ft.Text(f"{'Java' if game_edition == 'java' else 'Bedrock'} • ⬇ {item['pop']:,} • ♥ {item['likes']:,}", size=11, color="#34d399")
                                ], expand=True)
                            ]),
                            ft.Text(item["desc"][:110], size=12, color="#94a3b8"),
                            ft.OutlinedButton(
                                "🔎 Ver detalles, imágenes y estadísticas",
                                expand=True,
                                on_click=lambda e, it=item: open_mod_details(it),
                            ),
                            ft.Row([
                                ft.FilledButton("⚡ Instalar Java" if game_edition == "java" else tr("auto_inst"), bgcolor="#10b981", color="#000000", expand=True, on_click=lambda e, it=item: start_download(it, False, True)),
                                ft.FilledButton("📥 Descargar .jar" if game_edition == "java" else tr("open_mc"), bgcolor="#3b82f6", color="#ffffff", expand=True, on_click=lambda e, it=item, java=(game_edition == "java"): start_download(it, not java, not java))
                            ], spacing=8)
                        ], spacing=8)
                    )
                    cards.append(card)
                if not cards:
                    cards.append(ft.Text("No se encontraron resultados para esta edición.", color="#94a3b8"))
                store_list.controls.clear()
                store_list.controls.extend(cards)
                page.update()
            except Exception as ex:
                if generation != search_generation["value"]:
                    return
                log_event(f"Error búsqueda CurseForge: {ex}", is_err=True)
                store_list.controls.clear()
                store_list.controls.append(ft.Text(f"Error CurseForge: {ex}", color="#ef4444"))
                page.update()
            finally:
                if generation == search_generation["value"]:
                    startup_search["complete"] = True

        page.run_task(_fetch)
    mods_list = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, expand=True)

    def toggle_local_mod(name, ptype, active):
        try:
            if ptype == "Java":
                mods_dir = os.path.join(java_game_dir["value"], "mods")
                src_name = name if active else f"{name}.disabled"
                dst_name = f"{name}.disabled" if active else name
                src_p, dst_p = os.path.join(mods_dir, src_name), os.path.join(mods_dir, dst_name)
            else:
                sub = BEDROCK_PACK_DIRS[ptype]
                src_p = os.path.join(GAME if active else DIS, sub, name)
                dst_p = os.path.join(DIS if active else GAME, sub, name)
                os.makedirs(os.path.dirname(dst_p), exist_ok=True)
            if not os.path.exists(src_p):
                raise FileNotFoundError(f"No se encontró {name}")
            if os.path.exists(dst_p):
                raise FileExistsError(f"Ya existe el destino para {name}; no se sobrescribió.")
            shutil.move(src_p, dst_p)
            refresh_my_mods()
            notify(f"{'⏸ Pausado' if active else '▶ Activado'}: {name}", "#f59e0b" if active else "#10b981")
        except Exception as ex:
            log_event(f"Error cambiando estado de {ptype} {name}: {ex}", is_err=True)
            notify(f"No se pudo cambiar el estado: {str(ex)[:65]}", "#ef4444")

    def delete_local_mod(name, ptype, active):
        try:
            if ptype == "Java":
                mods_dir = os.path.join(java_game_dir["value"], "mods")
                path = os.path.join(mods_dir, name if active else f"{name}.disabled")
                os.remove(path)
            else:
                sub = BEDROCK_PACK_DIRS[ptype]
                path = os.path.join(GAME if active else DIS, sub, name)
                shutil.rmtree(path)
            refresh_my_mods()
            notify(f"🗑 Eliminado: {name}", "#ef4444")
        except Exception as ex:
            log_event(f"Error eliminando {ptype} {name}: {ex}", is_err=True)
            notify(f"No se pudo eliminar: {str(ex)[:65]}", "#ef4444")

    def confirm_delete_local_mod(name, ptype, active):
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Eliminar mod"),
            content=ft.Text(f"¿Eliminar permanentemente «{name}»?"),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: close_modal(dlg)),
                ft.FilledButton(
                    "Eliminar",
                    bgcolor="#ef4444",
                    color="#ffffff",
                    on_click=lambda e: (close_modal(dlg), delete_local_mod(name, ptype, active)),
                ),
            ],
        )
        show_modal(dlg)

    def refresh_my_mods(_=None):
        mods_list.controls.clear()
        found = 0
        for active, base_d in [(True, GAME), (False, DIS)]:
            for ptype, sub in BEDROCK_PACK_DIRS.items():
                folder = os.path.join(base_d, sub)
                if not os.path.isdir(folder):
                    continue
                try:
                    items = sorted(os.listdir(folder))
                except OSError as ex:
                    log_event(f"Sin acceso a {folder}: {ex}", is_err=True)
                    mods_list.controls.append(ft.Text(f"No se pudo leer {folder}: {ex}", color="#ef4444", size=11))
                    continue
                for item in items:
                    if not os.path.isdir(os.path.join(folder, item)):
                        continue
                    found += 1
                    mods_list.controls.append(ft.Container(
                        bgcolor="#0f0f17", border=ft.Border.all(1, "#10b981" if active else "#334155"), border_radius=14, padding=10,
                        content=ft.Row([
                            ft.Icon(ft.Icons.PALETTE if ptype == "Resource" else ft.Icons.EXTENSION, color="#34d399" if active else "#94a3b8", size=28),
                            ft.Column([
                                ft.Text(item, size=13, weight=ft.FontWeight.BOLD, color="#ffffff"),
                                ft.Text(f"{ptype} • {'ACTIVO' if active else 'PAUSADO'}", size=10, color="#34d399" if active else "#fbbf24")
                            ], expand=True),
                            ft.IconButton(ft.Icons.PAUSE_CIRCLE if active else ft.Icons.PLAY_CIRCLE, icon_color="#f59e0b" if active else "#10b981", on_click=lambda e, n=item, t=ptype, a=active: toggle_local_mod(n, t, a)),
                            ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_color="#ef4444", on_click=lambda e, n=item, t=ptype, a=active: confirm_delete_local_mod(n, t, a))
                        ])
                    ))
        java_mods_dir = os.path.join(java_game_dir["value"], "mods")
        if os.path.isdir(java_mods_dir):
            try:
                java_files = sorted(os.listdir(java_mods_dir))
            except OSError as ex:
                log_event(f"Sin acceso a mods Java {java_mods_dir}: {ex}", is_err=True)
                mods_list.controls.append(ft.Text(f"No se pudo leer la carpeta de mods de PojavLauncher: {ex}", color="#ef4444", size=11))
                java_files = []
            for filename in java_files:
                if filename.lower().endswith(".jar"):
                    active, name = True, filename
                elif filename.lower().endswith(".jar.disabled"):
                    active, name = False, filename[:-9]
                else:
                    continue
                found += 1
                mods_list.controls.append(ft.Container(
                    bgcolor="#0f0f17",
                    border=ft.Border.all(1, "#10b981" if active else "#334155"),
                    border_radius=14,
                    padding=10,
                    content=ft.Row([
                        ft.Icon(ft.Icons.COFFEE, color="#34d399" if active else "#94a3b8", size=28),
                        ft.Column([
                            ft.Text(name, size=13, weight=ft.FontWeight.BOLD, color="#ffffff"),
                            ft.Text(f"Java • PojavLauncher • {'ACTIVO' if active else 'PAUSADO'}", size=10, color="#34d399" if active else "#fbbf24"),
                        ], expand=True),
                        ft.IconButton(ft.Icons.PAUSE_CIRCLE if active else ft.Icons.PLAY_CIRCLE, icon_color="#f59e0b" if active else "#10b981", on_click=lambda e, n=name, a=active: toggle_local_mod(n, "Java", a)),
                        ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_color="#ef4444", on_click=lambda e, n=name, a=active: confirm_delete_local_mod(n, "Java", a)),
                    ]),
                ))
        if found == 0:
            mods_list.controls.append(ft.Text("Sin mods aún. Importa paquetes Bedrock o instala mods Java desde CurseForge.", color="#94a3b8", size=12))
        page.update()

    dl_list = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, expand=True)

    def refresh_dl_tab():
        dl_list.controls.clear()
        dl_list.controls.append(ft.Text("⏳ DESCARGAS PENDIENTES", size=12, weight=ft.FontWeight.BOLD, color="#fbbf24"))
        if not dl_pending:
            dl_list.controls.append(ft.Text("Sin descargas en cola", size=11, color="#64748b"))
        for it in dl_pending:
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Row([ft.ProgressRing(width=18, height=18, color="#f97316"), ft.Text(f"{it['mode']}: {it['title']}", color="#ffffff", size=12)])))
        dl_list.controls.append(ft.Divider(color="#1e1e2e"))
        dl_list.controls.append(ft.Text("✅ DESCARGAS RECIENTES", size=12, weight=ft.FontWeight.BOLD, color="#34d399"))
        if not dl_recent:
            dl_list.controls.append(ft.Text("Sin descargas recientes", size=11, color="#64748b"))
        for it in dl_recent[:20]:
            fp = it.get("path", "")
            btns = []
            if fp and os.path.isfile(fp) and it.get("edition") == "java" and fp.lower().endswith(".jar"):
                def _install_java_recent(e, p=fp):
                    install_local_java_file(p)
                if not it.get("status", "").startswith("✅"):
                    btns.append(ft.FilledButton("⚡ Instalar en Pojav", bgcolor="#10b981", color="#000000", on_click=_install_java_recent))
            elif fp and os.path.isfile(fp):
                def _install_bedrock_recent(e, p=fp):
                    install_local_bedrock_file(p)
                btns = [
                    ft.FilledButton("⚡ Auto", bgcolor="#10b981", color="#000000", on_click=_install_bedrock_recent),
                    ft.FilledButton("🎮 Abrir MC", bgcolor="#3b82f6", color="#ffffff", on_click=lambda e, p=fp: open_with_minecraft(p)),
                ]
            if it.get("mod_id") and (not fp or not os.path.isfile(fp)) and (
                "Error" in it.get("status", "")
                or "interrumpida" in it.get("status", "")
                or it.get("status", "").startswith("⚠️")
            ):
                retry_item = {
                    "id": it["mod_id"],
                    "title": it["title"],
                    "edition": it.get("edition", "bedrock"),
                }
                btns.append(
                    ft.OutlinedButton(
                        "↻ Reintentar descarga",
                        on_click=lambda e, item=retry_item: start_download(item, install_mod=True),
                    )
                )
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Column([ft.Text(it["title"], size=13, weight=ft.FontWeight.BOLD, color="#ffffff"), ft.Text(it["status"], size=11, color="#34d399"), ft.Row(btns, spacing=8) if btns else ft.Container()], spacing=6)))
        page.update()

    def update_bedrock_options(updates):
        update_bedrock_options_file(GAME, os.path.join(BASE, "Respaldo_opciones"), updates)

    def apply_chunks(ch):
        try:
            update_bedrock_options({"gfx_viewdistance": ch})
            notify(f"🔭 Distancia configurada a {ch} chunks (el juego puede limitarla).", "#38bdf8")
        except FileNotFoundError as ex:
            notify(str(ex), "#f59e0b")
        except Exception as ex:
            log_event(f"Error editando chunks: {ex}", is_err=True)
            notify(f"No se pudo actualizar options.txt: {str(ex)[:65]}", "#ef4444")

    def boost_fps(_=None):
        try:
            update_bedrock_options({"gfx_viewdistance": 8, "gfx_particleviewdistance": 0})
            notify("🚀 Perfil ligero aplicado: 8 chunks y partículas reducidas. Se guardó una copia previa.", "#06b6d4")
        except FileNotFoundError as ex:
            notify(str(ex), "#f59e0b")
        except Exception as ex:
            log_event(f"Error boost FPS: {ex}", is_err=True)
            notify(f"No se pudo aplicar el perfil: {str(ex)[:65]}", "#ef4444")

    def restore_options(_=None):
        try:
            backup_dir = os.path.join(BASE, "Respaldo_opciones")
            options_dir = os.path.join(GAME, "minecraftpe")
            options_path = os.path.join(options_dir, "options.txt")
            if not is_bedrock_game_dir(GAME):
                raise FileNotFoundError(
                    "No se detectó Bedrock. Configura su carpeta en Herramientas > Carpetas de juego."
                )
            if not os.path.isdir(backup_dir):
                notify("Aún no hay una copia de options.txt para restaurar.", "#f59e0b")
                return
            backups = sorted(
                (os.path.join(backup_dir, name) for name in os.listdir(backup_dir) if name.startswith("options_") and name.endswith(".txt")),
                reverse=True,
            )
            if not backups:
                notify("Aún no hay una copia de options.txt para restaurar.", "#f59e0b")
                return
            if not os.path.isdir(options_dir):
                raise FileNotFoundError(
                    "No existe la carpeta minecraftpe. Abre Minecraft Bedrock una vez y vuelve a intentarlo."
                )
            shutil.copy2(backups[0], options_path)
            notify("✅ Se restauró la copia más reciente de options.txt.", "#10b981")
        except FileNotFoundError as ex:
            notify(str(ex), "#f59e0b")
        except Exception as ex:
            log_event(f"Error restaurando options.txt: {ex}", is_err=True)
            notify(f"No se pudo restaurar: {str(ex)[:65]}", "#ef4444")

    def backup_worlds(_=None):
        try:
            wdir = os.path.join(GAME, "minecraftWorlds")
            if not os.path.isdir(wdir):
                notify("No se encontraron mundos o Android no concedió acceso a sus archivos.", "#f59e0b")
                return
            os.makedirs(WBKP, exist_ok=True)
            shutil.make_archive(os.path.join(WBKP, f"Mundos_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"), "zip", wdir)
            notify("💾 Respaldo de mundos guardado en MC_Studio_Ultra/Respaldo_Mundos.", "#10b981")
        except Exception as ex:
            log_event(f"Error respaldando mundos: {ex}", is_err=True)
            notify(f"No se pudo respaldar: {str(ex)[:65]}", "#ef4444")

    def export_share_pack(_=None):
        tmp = tempfile.mkdtemp(prefix="_tmp_share_", dir=BASE)
        try:
            pack_files = []
            for sub in ("resource_packs", "behavior_packs"):
                source = os.path.join(GAME, sub)
                if not os.path.isdir(source):
                    continue
                for name in os.listdir(source):
                    pack_dir = os.path.join(source, name)
                    if not os.path.isdir(pack_dir) or not os.path.isfile(os.path.join(pack_dir, "manifest.json")):
                        continue
                    archive_base = os.path.join(tmp, safe_pack_name(f"{sub}_{name}"))
                    zip_path = shutil.make_archive(archive_base, "zip", pack_dir)
                    mcpack_path = archive_base + ".mcpack"
                    os.replace(zip_path, mcpack_path)
                    pack_files.append(mcpack_path)
            if not pack_files:
                notify("No hay packs Bedrock activos para exportar.", "#f59e0b")
                return
            final_mc = os.path.join(BASE, f"Mi_Pack_Android_{time.strftime('%Y%m%d_%H%M%S')}.mcaddon")
            with zipfile.ZipFile(final_mc, "w", compression=zipfile.ZIP_DEFLATED) as addon:
                for pack_file in pack_files:
                    addon.write(pack_file, os.path.basename(pack_file))
            open_with_minecraft(final_mc)
        except Exception as ex:
            log_event(f"Error exportando .mcaddon: {ex}", is_err=True)
            notify(f"No se pudo exportar el pack: {str(ex)[:65]}", "#ef4444")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def open_logs_dialog(_=None):
        try:
            full_log = open(LOG_FILE, "r", encoding="utf-8").read() if os.path.isfile(LOG_FILE) else "Sin registros aún."
        except Exception as ex:
            full_log = f"Error leyendo log: {ex}"
        summary_err = "\n".join(BOOT_ERRORS) if BOOT_ERRORS else "✅ 0 errores críticos al iniciar."
        log_box = ft.TextField(value=f"=== RESUMEN DE ERRORES ({len(BOOT_ERRORS)}) ===\n{summary_err}\n\n=== REGISTRO COMPLETO ===\n{full_log}", multiline=True, read_only=True, min_lines=10, max_lines=14, text_size=11, bgcolor="#0a0a12", border_color="#38bdf8")

        def copy_logs(e):
            if hasattr(page, "set_clipboard"):
                page.set_clipboard(log_box.value)
            notify("📋 Log completo copiado al portapapeles", "#38bdf8")

        def clear_logs(e):
            try:
                with open(LOG_FILE, "w", encoding="utf-8") as fp:
                    fp.write("")
            except Exception as ex:
                log_event(f"Error limpiando logs: {ex}", is_err=True)
                notify(f"No se pudieron limpiar los logs: {str(ex)[:65]}", "#ef4444")
                return
            BOOT_ERRORS.clear()
            log_box.value = "✅ Registro limpiado."
            page.update()

        dlg_log = ft.AlertDialog(
            modal=True,
            bgcolor="#11111a",
            title=ft.Text(f"🐛 Diagnóstico y Logs ({len(BOOT_ERRORS)} avisos)", color="#38bdf8", weight=ft.FontWeight.BOLD, size=15),
            content=ft.Container(width=330, content=log_box),
            actions=[
                ft.FilledButton("📋 Copiar Log", bgcolor="#38bdf8", color="#000000", on_click=copy_logs),
                ft.TextButton("🧹 Limpiar", on_click=clear_logs),
                ft.TextButton("Cerrar", on_click=lambda e: close_modal(dlg_log))
            ]
        )
        show_modal(dlg_log)

    bedrock_path_input = ft.TextField(
        label="Carpeta com.mojang de Bedrock",
        value=GAME,
        text_size=11,
        bgcolor="#12121c",
        border_color="#334155",
        expand=True,
    )
    java_path_input = ft.TextField(
        label="Carpeta .minecraft de PojavLauncher",
        value=java_game_dir["value"],
        text_size=11,
        bgcolor="#12121c",
        border_color="#334155",
        expand=True,
    )
    downloads_path_input = ft.TextField(
        label="Carpeta para guardar descargas",
        value=download_directory["value"],
        text_size=11,
        bgcolor="#12121c",
        border_color="#334155",
        expand=True,
    )
    game_path_fields.update({
        "bedrock": bedrock_path_input,
        "java": java_path_input,
        "downloads": downloads_path_input,
    })

    tools_view = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True, controls=[
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("📁 Carpetas de juego y descargas", size=14, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Text("Detecta automáticamente las rutas habituales o selecciónalas con el explorador del teléfono.", size=11, color="#94a3b8"),
            ft.FilledButton("🔎 Detectar carpetas", bgcolor="#334155", color="#ffffff", on_click=detect_game_paths),
            ft.Row([
                bedrock_path_input,
                ft.IconButton(ft.Icons.FOLDER_OPEN, tooltip="Elegir carpeta Bedrock", on_click=lambda e: browse_game_path("bedrock")),
                ft.IconButton(ft.Icons.SAVE_OUTLINED, tooltip="Guardar ruta Bedrock", on_click=lambda e: save_path_from_field("bedrock")),
            ]),
            ft.Row([
                java_path_input,
                ft.IconButton(ft.Icons.FOLDER_OPEN, tooltip="Elegir carpeta Java", on_click=lambda e: browse_game_path("java")),
                ft.IconButton(ft.Icons.SAVE_OUTLINED, tooltip="Guardar ruta Java", on_click=lambda e: save_path_from_field("java")),
            ]),
            ft.Row([
                downloads_path_input,
                ft.IconButton(ft.Icons.FOLDER_OPEN, tooltip="Elegir carpeta de descargas", on_click=lambda e: browse_game_path("downloads")),
                ft.IconButton(ft.Icons.SAVE_OUTLINED, tooltip="Guardar carpeta de descargas", on_click=lambda e: save_path_from_field("downloads")),
            ]),
        ], spacing=8)),
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("🎮 Importación Bedrock", size=14, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Text(".mcpack y .mcaddon se clasifican por su manifest; .mcworld va a mundos y .mctemplate a plantillas.", size=11, color="#94a3b8"),
        ], spacing=8)),
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("🔭 Distancia de renderizado (Bedrock)", size=14, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Row([ft.FilledButton(f"{c} Chunks", bgcolor="#06b6d4", color="#000000", on_click=lambda e, ch=c: apply_chunks(ch)) for c in (12, 16, 24, 32)], wrap=True, spacing=6)
        ])),
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("⚡ Rendimiento, respaldo y diagnóstico", size=14, weight=ft.FontWeight.BOLD, color="#f97316"),
            ft.Text("Las opciones de Bedrock requieren una carpeta configurada y un minecraftpe/options.txt ya creado por el juego.", size=11, color="#94a3b8"),
            ft.FilledButton("🚀 Perfil ligero Bedrock (reversible)", bgcolor="#06b6d4", color="#000000", expand=True, on_click=boost_fps),
            ft.OutlinedButton("↩ Restaurar options.txt anterior", on_click=restore_options),
            ft.FilledButton("💾 Respaldar Todos los Mundos", bgcolor="#2563eb", color="#ffffff", expand=True, on_click=backup_worlds),
            ft.FilledButton("📤 Exportar Pack .mcaddon", bgcolor="#10b981", color="#000000", expand=True, on_click=export_share_pack),
            ft.FilledButton(f"🐛 Ver y Copiar Logs ({len(BOOT_ERRORS)} avisos)", bgcolor="#ef4444" if BOOT_ERRORS else "#334155", color="#ffffff", expand=True, on_click=open_logs_dialog),
        ], spacing=8))
    ])

    java_hint = ft.Text(
        "Java instala .jar en PojavLauncher (requiere Fabric/Forge y versión compatibles). Bedrock instala packs, mundos y plantillas en su carpeta correspondiente.",
        size=11,
        color="#94a3b8",
    )
    java_hint.visible = False
    bedrock_choice = ft.FilledButton("📱 Bedrock", bgcolor="#10b981", color="#000000", expand=True)
    java_choice = ft.OutlinedButton("☕ Java", expand=True)

    def select_edition(value):
        edition["value"] = value
        bedrock_choice.bgcolor = "#10b981" if value == "bedrock" else "#1e293b"
        bedrock_choice.color = "#000000" if value == "bedrock" else "#cbd5e1"
        java_choice.bgcolor = "#10b981" if value == "java" else None
        java_choice.color = "#000000" if value == "java" else None
        java_hint.visible = value == "java"
        store_list.controls.clear()
        page.update()

    bedrock_choice.on_click = lambda e: select_edition("bedrock")
    java_choice.on_click = lambda e: select_edition("java")
    home_header = ft.Container(
        bgcolor="#111827",
        border=ft.Border.all(1, "#164e63"),
        border_radius=18,
        padding=14,
        animate_opacity=ft.Animation(360, ft.AnimationCurve.EASE_OUT),
        animate_size=ft.Animation(360, ft.AnimationCurve.EASE_OUT),
        content=ft.Row([
            ft.Container(
                width=48,
                height=48,
                bgcolor="#082f49",
                border_radius=14,
                alignment=ft.Alignment.CENTER,
                content=ft.Icon(ft.Icons.AUTO_AWESOME, color="#22d3ee", size=28),
            ),
            ft.Column([
                ft.Text("Tu próximo mundo empieza aquí", size=15, weight=ft.FontWeight.BOLD, color="#ffffff"),
                ft.Text("Explora mods y add-ons de CurseForge para móvil", size=11, color="#94a3b8"),
            ], spacing=4, expand=True),
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER, spacing=12),
    )
    tab0_view = ft.Column([
        home_header,
        tutorial_banner,
        ft.Row([bedrock_choice, java_choice], spacing=8),
        java_hint,
        ft.Row([search_box, ft.IconButton(ft.Icons.SEARCH, icon_color="#f97316", on_click=search_cf)]),
        store_list,
    ], expand=True)
    tab1_view = ft.Column([ft.Row([ft.FilledButton("📂 Importar pack, mundo o plantilla", bgcolor="#10b981", color="#000000", expand=True, on_click=open_file_scanner), ft.IconButton(ft.Icons.REFRESH, icon_color="#38bdf8", on_click=refresh_my_mods)]), mods_list], expand=True)
    tab2_view = ft.Column([ft.FilledButton("📂 Importar archivo Bedrock", bgcolor="#3b82f6", color="#ffffff", expand=True, on_click=open_file_scanner), dl_list], expand=True)
    loading_tips = [
        "Preparando tus rutas y preferencias guardadas…",
        "Las API keys se conservan privadas en este dispositivo.",
        "Los mods instalados y tus carpetas siguen vinculados a tu configuración.",
        "Buscando proyectos populares compatibles en CurseForge…",
        "Casi listo. No cierres la app mientras preparamos tu biblioteca.",
    ]
    loading_tip = ft.AnimatedSwitcher(
        content=ft.Text(loading_tips[0], size=12, color="#cbd5e1", text_align=ft.TextAlign.CENTER),
        transition=ft.AnimatedSwitcherTransition.FADE,
        duration=380,
        reverse_duration=260,
    )
    loading_icon = ft.Icon(
        ft.Icons.AUTO_AWESOME,
        size=54,
        color="#22d3ee",
        animate_rotation=ft.Animation(900, ft.AnimationCurve.EASE_IN_OUT),
        animate_scale=ft.Animation(700, ft.AnimationCurve.EASE_IN_OUT),
    )
    loading_progress = ft.ProgressBar(value=0, color="#22d3ee", bgcolor="#1e293b")
    loading_status = ft.Text("Cargando MC Studio Ultra · 0%", size=11, color="#94a3b8", text_align=ft.TextAlign.CENTER)
    loading_view = ft.Container(
        expand=True,
        bgcolor="#050508",
        alignment=ft.Alignment.CENTER,
        content=ft.Container(
            width=340,
            padding=24,
            border_radius=24,
            bgcolor="#0f172a",
            border=ft.Border.all(1, "#164e63"),
            animate_opacity=ft.Animation(420, ft.AnimationCurve.EASE_OUT),
            content=ft.Column([
                loading_icon,
                ft.Text("MC STUDIO ULTRA", size=20, weight=ft.FontWeight.BOLD, color="#ffffff"),
                ft.Text("Tu biblioteca de Minecraft para celular", size=11, color="#94a3b8"),
                loading_progress,
                loading_status,
                ft.Container(height=8),
                loading_tip,
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=12, tight=True),
        ),
    )
    switcher = ft.AnimatedSwitcher(content=loading_view, transition=ft.AnimatedSwitcherTransition.FADE, duration=520, reverse_duration=360, expand=True)

    def on_nav_change(e):
        idx = e.control.selected_index
        if idx == 0:
            switcher.content = tab0_view
        elif idx == 1:
            refresh_my_mods()
            switcher.content = tab1_view
        elif idx == 2:
            refresh_dl_tab()
            switcher.content = tab2_view
        else:
            switcher.content = tools_view
        page.update()

    page.appbar = ft.AppBar(
        title=ft.Text("⚡ MC STUDIO ULTRA", color="#f97316", weight=ft.FontWeight.BOLD, size=18),
        bgcolor="#0f0f17",
        actions=[
            ft.IconButton(ft.Icons.BUG_REPORT, icon_color="#ef4444" if BOOT_ERRORS else "#38bdf8", tooltip="Logs", on_click=open_logs_dialog),
            ft.IconButton(
                ft.Icons.VPN_KEY,
                icon_color="#f97316",
                tooltip=f"Administrar API keys ({len(load_cf_vault()['keys'])})",
                on_click=open_key_manager,
            )
        ]
    )
    page.navigation_bar = ft.NavigationBar(
        bgcolor="#0f0f17",
        indicator_color="#f97316",
        selected_index=0,
        on_change=on_nav_change,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.EXPLORE, label=tr("tab_store")),
            ft.NavigationBarDestination(icon=ft.Icons.INVENTORY_2, label=tr("tab_mods")),
            ft.NavigationBarDestination(icon=ft.Icons.DOWNLOAD, label=tr("tab_dl")),
            ft.NavigationBarDestination(icon=ft.Icons.BUILD, label=tr("tab_tools")),
        ]
    )
    page.navigation_bar.visible = False
    page.add(switcher)
    if get_cf_key():
        search_cf(initial=True)

    async def finish_startup():
        started = time.monotonic()
        tip_index = -1
        minimum_seconds = 5
        maximum_seconds = 35
        while True:
            elapsed = time.monotonic() - started
            tip_position = min(int(elapsed / 1.05), len(loading_tips) - 1)
            if tip_position != tip_index:
                tip_index = tip_position
                loading_tip.content = ft.Text(
                    loading_tips[tip_index],
                    size=12,
                    color="#cbd5e1",
                    text_align=ft.TextAlign.CENTER,
                )
                loading_icon.rotate = 0.18 if tip_index % 2 else -0.18
                loading_icon.scale = 1.08 if tip_index % 2 else 1.0
            progress = min(elapsed / minimum_seconds, 1)
            loading_progress.value = progress
            if elapsed < minimum_seconds:
                loading_status.value = f"Cargando MC Studio Ultra · {int(progress * 100)}%"
            elif not startup_search["complete"]:
                loading_status.value = "Conectando con CurseForge para preparar los resultados…"
            else:
                loading_status.value = "Preferencias y biblioteca listas"
            page.update()
            if elapsed >= minimum_seconds and (
                startup_search["complete"] or elapsed >= maximum_seconds
            ):
                break
            await asyncio.sleep(0.18)
        if not startup_search["complete"]:
            notify("La búsqueda tardó más de lo esperado; puedes seguir usando la app y volver a intentar.", "#f59e0b")
        switcher.content = tab0_view
        page.navigation_bar.visible = True
        page.update()

    page.run_task(finish_startup)

def main(page: ft.Page):
    try:
        run_app_ui(page)
    except Exception:
        tb = traceback.format_exc()
        log_event(f"CRASH EN ARRANQUE:\n{tb}", is_err=True)
        page.bgcolor = "#12070a"
        err_field = ft.TextField(value=tb, multiline=True, read_only=True, min_lines=12, text_size=11)
        page.add(
            ft.Text("⚠️ ERROR DETECTADO AL INICIAR", color="#ef4444", size=18, weight=ft.FontWeight.BOLD),
            err_field,
            ft.FilledButton("📋 Copiar Error Completo", bgcolor="#ef4444", color="#ffffff", on_click=lambda e: page.set_clipboard(tb) if hasattr(page, "set_clipboard") else None)
        )
        page.update()

if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
