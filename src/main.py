import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
import flet as ft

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
BASE = os.path.join(SAFE_HOME, "MC_Studio_Ultra")
PUBLIC_DL = "/storage/emulated/0/Download"
PUBLIC_STUDIO = "/storage/emulated/0/Download/MC_Studio_Ultra"
GAME = "/storage/emulated/0/Android/data/com.mojang.minecraftpe/files/games/com.mojang"
if not os.path.isdir(GAME) and os.path.isdir("/storage/emulated/0/games/com.mojang"):
    GAME = "/storage/emulated/0/games/com.mojang"

DIS = os.path.join(BASE, "Desactivados")
WBKP = os.path.join(BASE, "Respaldo_Mundos")
LOG_FILE = os.path.join(BASE, "diagnostic_log.txt")
BOOT_ERRORS = []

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

for d in [BASE, DIS + "/resource_packs", DIS + "/behavior_packs", WBKP]:
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as ex:
        log_event(f"No se pudo crear {d}: {ex}", is_err=True)

log_event(f"Python {sys.version.split()[0]} | Flet {getattr(ft, '__version__', 'unknown')}")

CF_API = "".join(["https://", "api.", "curseforge", ".com/v1"])
CF_CDN = "".join(["https://", "edge.", "forgecdn", ".net/files"])

def load_cf_vault():
    vp = os.path.join(BASE, "cf_keys_vault.json")
    vault = {"active_id": "", "keys": []}
    if os.path.isfile(vp):
        try:
            with open(vp, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, UnicodeError, json.JSONDecodeError) as ex:
            log_event(f"Error leyendo bóveda: {ex}", is_err=True)
            return vault

        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            log_event("Formato inválido en la bóveda de API Keys; se ignoró.", is_err=True)
            return vault

        keys = [
            entry for entry in data["keys"]
            if isinstance(entry, dict)
            and isinstance(entry.get("id"), str)
            and isinstance(entry.get("key"), str)
        ]
        if len(keys) != len(data["keys"]):
            log_event("Se ignoraron entradas inválidas de la bóveda de API Keys.", is_err=True)
        active_id = data.get("active_id", "")
        if not isinstance(active_id, str):
            log_event("El ID activo de la bóveda de API Keys no es válido.", is_err=True)
            active_id = ""
        vault = {"active_id": active_id, "keys": keys}
    return vault

def save_cf_vault(vault):
    vp = os.path.join(BASE, "cf_keys_vault.json")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=BASE, prefix=".cf_keys_", delete=False
        ) as fp:
            tmp_path = fp.name
            json.dump(vault, fp, ensure_ascii=False, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, vp)
        return True
    except (OSError, TypeError, ValueError) as ex:
        log_event(f"Error guardando bóveda: {ex}", is_err=True)
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as ex:
                log_event(f"Error limpiando archivo temporal de la bóveda: {ex}", is_err=True)

def get_cf_key():
    v = load_cf_vault()
    act = next((k["key"] for k in v["keys"] if k["id"] == v.get("active_id")), "")
    return act or (v["keys"][0]["key"] if v["keys"] else "")

def cf_headers():
    return {"User-Agent": "MCStudioUltraAndroid/1.0", "Accept": "application/json", "x-api-key": get_cf_key()}

def install_pack_to_folders(archive_path):
    if not zipfile.is_zipfile(archive_path):
        raise ValueError("El archivo no es un .mcpack/.mcaddon válido.")
    rp_dir, bp_dir = os.path.join(GAME, "resource_packs"), os.path.join(GAME, "behavior_packs")
    os.makedirs(rp_dir, exist_ok=True)
    os.makedirs(bp_dir, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="_tmp_ext_", dir=BASE)

    def _unpack(zp, out_d):
        with zipfile.ZipFile(zp, "r") as zf:
            zf.extractall(out_d)
        for r, _, fs in os.walk(out_d):
            for f in fs:
                if f.lower().endswith((".mcpack", ".mcaddon", ".zip")):
                    sub_p = os.path.join(r, f)
                    sub_out = sub_p + "_dir"
                    os.makedirs(sub_out, exist_ok=True)
                    _unpack(sub_p, sub_out)
                    os.remove(sub_p)

    try:
        _unpack(archive_path, tmp_dir)
        packs = []
        for r, _, fs in os.walk(tmp_dir):
            if "manifest.json" not in fs:
                continue
            manifest_path = os.path.join(r, "manifest.json")
            try:
                with open(manifest_path, "r", encoding="utf-8", errors="ignore") as fp:
                    raw = fp.read()
                clean = re.sub(r"/\*.*?\*/|(?<!:)//.*", "", raw, flags=re.S)
                data = json.loads(clean, strict=False)
            except (OSError, json.JSONDecodeError) as ex:
                raise ValueError(f"El manifiesto del pack no es JSON válido: {manifest_path}") from ex
            if not isinstance(data, dict) or not isinstance(data.get("modules"), list):
                raise ValueError(f"El manifiesto del pack no contiene una lista de módulos: {manifest_path}")
            if any(not isinstance(module, dict) for module in data["modules"]):
                raise ValueError(f"El manifiesto del pack contiene módulos inválidos: {manifest_path}")
            ptype = "data" if any(
                module.get("type") in ("data", "script") for module in data["modules"]
            ) else "resources"
            packs.append((r, ptype))

        if not packs:
            raise ValueError("No se encontró manifest.json dentro del paquete.")

        for installed, (pack_dir, ptype) in enumerate(packs, start=1):
            dst_base = bp_dir if ptype == "data" else rp_dir
            fname = os.path.basename(pack_dir)
            if fname.startswith("_tmp_ext_") or fname.endswith("_dir"):
                fname = os.path.splitext(os.path.basename(archive_path))[0] + f"_{installed}"
            dst_path = os.path.join(dst_base, fname)
            install_temp = tempfile.mkdtemp(prefix=".mcstudio_install_", dir=dst_base)
            staged_path = os.path.join(install_temp, "new")
            backup_path = os.path.join(install_temp, "previous")
            preserve_temp = False
            try:
                shutil.copytree(pack_dir, staged_path)
                had_previous = os.path.exists(dst_path)
                if had_previous:
                    os.replace(dst_path, backup_path)
                try:
                    os.replace(staged_path, dst_path)
                except OSError as install_error:
                    if had_previous:
                        try:
                            os.replace(backup_path, dst_path)
                        except OSError as restore_error:
                            preserve_temp = True
                            raise OSError(
                                f"No se pudo instalar el pack y el anterior quedó preservado en {backup_path}."
                            ) from restore_error
                    raise install_error
            finally:
                if not preserve_temp:
                    shutil.rmtree(install_temp, ignore_errors=True)
        return len(packs)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
def run_app_ui(page: ft.Page):
    page.title = "MC Studio Ultra — Android"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#050508"
    page.padding = 12
    lang = SYS_LANG
    dl_pending, dl_recent = [], []
    dl_state_lock = threading.Lock()

    def tr(k):
        return I18N.get(lang, I18N["es"]).get(k, k)

    def finish_download(pending_item, recent_item):
        with dl_state_lock:
            for index, item in enumerate(dl_pending):
                if item is pending_item:
                    del dl_pending[index]
                    break
            dl_recent.insert(0, recent_item)

    def install_recent_pack(pack_path):
        try:
            count = install_pack_to_folders(pack_path)
        except Exception as ex:
            log_event(f"Error instalando pack reciente {pack_path}: {ex}", is_err=True)
            notify("No se pudo instalar el pack descargado.", "#ef4444")
            return
        refresh_my_mods()
        notify(f"✅ Instalado ({count} pack/s)", "#10b981")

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

    def open_with_minecraft(file_path):
        if not os.path.isfile(file_path):
            log_event(f"Archivo no encontrado: {file_path}", is_err=True)
            notify("Archivo no encontrado", "#ef4444")
            return
        target_p = file_path
        try:
            os.makedirs(PUBLIC_STUDIO, exist_ok=True)
            pub_copy = os.path.join(PUBLIC_STUDIO, os.path.basename(file_path))
            shutil.copy2(file_path, pub_copy)
            target_p = pub_copy
        except Exception as ex:
            log_event(f"No se pudo copiar a Download/MC_Studio_Ultra: {ex}", is_err=True)
        try:
            page.launch_url(f"file://{target_p}")
            notify("🎮 Abriendo paquete con Minecraft...", "#38bdf8")
        except Exception as ex:
            log_event(f"Error launch_url: {ex}", is_err=True)
            notify(f"Guardado en Download/MC_Studio_Ultra: {os.path.basename(target_p)}", "#f59e0b")

    # Escaner nativo de archivos .mcpack / .mcaddon en Download y carpeta interna (sin plugins externos)
    def open_file_scanner(_=None):
        found_files = []
        for folder in [PUBLIC_DL, PUBLIC_STUDIO, BASE]:
            if os.path.isdir(folder):
                try:
                    for fn in sorted(os.listdir(folder)):
                        if fn.lower().endswith((".mcpack", ".mcaddon", ".zip")):
                            found_files.append(os.path.join(folder, fn))
                except Exception as ex:
                    log_event(f"Sin lectura en {folder}: {ex}", is_err=True)

        items_col = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, height=280)
        if not found_files:
            items_col.controls.append(ft.Text("No se encontraron archivos .mcpack o .mcaddon en Download/.\nDescarga uno desde CurseForge o guarda tu archivo en la carpeta Download del teléfono.", size=12, color="#94a3b8"))
        else:
            for fp in found_files[:30]:
                bn = os.path.basename(fp)
                def _inst_auto(e, p=fp):
                    try:
                        cnt = install_pack_to_folders(p)
                        with dl_state_lock:
                            dl_recent.insert(0, {"title": os.path.basename(p), "path": p, "status": f"✅ {cnt} pack(s) instalados"})
                        refresh_my_mods()
                        refresh_dl_tab()
                        close_modal(dlg_scan)
                        notify(f"✅ Instalado ({cnt} pack/s)", "#10b981")
                    except Exception as err:
                        log_event(f"Fallo auto-install ({err}), abriendo en MC...", is_err=True)
                        close_modal(dlg_scan)
                        open_with_minecraft(p)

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
            title=ft.Text(f"📂 Archivos encontrados ({len(found_files)})", color="#38bdf8", weight=ft.FontWeight.BOLD, size=15),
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
        nid = f"k_{int(time.time()*1000)}"
        v["keys"].append({"id": nid, "name": "Key Android", "key": kv})
        v["active_id"] = nid
        if not save_cf_vault(v):
            notify("No se pudo guardar la API Key en el dispositivo.", "#ef4444")
            return
        tutorial_banner.visible = False
        page.update()
        notify("✅ API Key guardada en tu teléfono", "#10b981")
        search_cf()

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
                ft.FilledButton("🌐 Ir a CurseForge", bgcolor="#334155", color="#ffffff", expand=True, on_click=lambda e: page.launch_url("https://curseforge.com")),
                ft.FilledButton(tr("tut_btn"), bgcolor="#10b981", color="#000000", expand=True, on_click=save_inline_key),
            ], spacing=8)
        ], spacing=8)
    )

    store_list = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True)
    search_box = ft.TextField(hint_text=tr("search"), bgcolor="#12121c", border_color="#f97316", border_radius=14, expand=True)

    def start_download(mod_item, open_in_mc=False):
        pending_item = {"title": mod_item["title"], "mode": "Minecraft" if open_in_mc else "Auto"}
        with dl_state_lock:
            dl_pending.append(pending_item)
        refresh_dl_tab()
        notify(f"⬇ Descargando {mod_item['title']}...", "#f97316")

        def _worker():
            temp_path = None
            try:
                fls = json.loads(urllib.request.urlopen(urllib.request.Request(f"{CF_API}/mods/{mod_item['id']}/files?pageSize=8", headers=cf_headers()), timeout=12).read().decode()).get("data", [])
                if not fls:
                    raise Exception("Sin archivos disponibles.")
                tg = next((x for x in fls if x.get("fileName", "").lower().endswith((".mcaddon", ".mcpack", ".zip"))), fls[0])
                fn = tg["fileName"]
                safe_name = os.path.basename(fn.replace("\\", "/"))
                safe_mod_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(mod_item["id"]))
                if not safe_name or safe_name in (".", "..") or not safe_mod_id:
                    raise ValueError("Nombre de archivo de descarga inválido.")
                url = tg.get("downloadUrl") or f"{CF_CDN}/{str(tg['id'])[:4]}/{int(str(tg['id'])[4:])}/{urllib.parse.quote(fn)}"
                out_file = os.path.join(BASE, f"{safe_mod_id}_{safe_name}")
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as req:
                    with tempfile.NamedTemporaryFile(
                        mode="wb", dir=BASE, prefix=f".download_{safe_mod_id}_", delete=False
                    ) as fp:
                        temp_path = fp.name
                        shutil.copyfileobj(req, fp)
                os.replace(temp_path, out_file)
                temp_path = None
                if open_in_mc:
                    finish_download(pending_item, {"title": mod_item["title"], "path": out_file, "status": "🎮 Listo para abrir en MC"})
                    refresh_dl_tab()
                    open_with_minecraft(out_file)
                else:
                    cnt = install_pack_to_folders(out_file)
                    finish_download(pending_item, {"title": mod_item["title"], "path": out_file, "status": f"✅ Instalado ({cnt} pack/s)"})
                    refresh_my_mods()
                    refresh_dl_tab()
                    notify(f"✅ Instalado: {mod_item['title']}", "#10b981")
            except Exception as ex:
                log_event(f"Error descarga {mod_item['title']}: {ex}", is_err=True)
                finish_download(pending_item, {"title": mod_item["title"], "path": "", "status": f"❌ Error: {str(ex)[:30]}"})
                refresh_dl_tab()
                notify(f"❌ Error: {str(ex)[:45]}", "#ef4444")
            finally:
                if temp_path and os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError as ex:
                        log_event(f"Error limpiando descarga temporal: {ex}", is_err=True)

        threading.Thread(target=_worker, daemon=True).start()

    def search_cf(_=None):
        if not get_cf_key():
            tutorial_banner.visible = True
            page.update()
            notify("Primero guarda tu API Key arriba 👆", "#f59e0b")
            return
        q = urllib.parse.quote((search_box.value or "").strip())
        store_list.controls.clear()
        store_list.controls.append(ft.ProgressBar(color="#f97316"))
        page.update()

        def _fetch():
            cards = []
            try:
                u = f"{CF_API}/mods/search?gameId=78022&searchFilter={q}&sortField=2&sortOrder=desc&pageSize=20"
                mods = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers=cf_headers()), timeout=12).read().decode()).get("data", [])
                for m in mods:
                    logo = (m.get("logo") or {}).get("thumbnailUrl") or ""
                    item = {"id": m["id"], "title": m.get("name", "Mod"), "desc": m.get("summary", ""), "pop": m.get("downloadCount", 0)}
                    cards.append(ft.Container(
                        bgcolor="#0f0f17", border=ft.Border.all(1, "#1e1e2e"), border_radius=16, padding=12,
                        content=ft.Column([
                            ft.Row([
                                ft.Image(src=logo, width=54, height=54, border_radius=10) if logo else ft.Icon(ft.Icons.EXTENSION, color="#f97316", size=44),
                                ft.Column([
                                    ft.Text(item["title"], size=15, weight=ft.FontWeight.BOLD, color="#ffffff"),
                                    ft.Text(f"Bedrock • ★ {item['pop']:,}", size=11, color="#34d399")
                                ], expand=True)
                            ]),
                            ft.Text(item["desc"][:110], size=12, color="#94a3b8"),
                            ft.Row([
                                ft.FilledButton(tr("auto_inst"), bgcolor="#10b981", color="#000000", expand=True, on_click=lambda e, it=item: start_download(it, False)),
                                ft.FilledButton(tr("open_mc"), bgcolor="#3b82f6", color="#ffffff", expand=True, on_click=lambda e, it=item: start_download(it, True))
                            ], spacing=8)
                        ], spacing=8)
                    ))
            except Exception as ex:
                log_event(f"Error búsqueda CurseForge: {ex}", is_err=True)
                cards.append(ft.Text(f"Error CurseForge: {ex}", color="#ef4444"))
            store_list.controls.clear()
            store_list.controls.extend(cards)
            page.update()

        threading.Thread(target=_fetch, daemon=True).start()
    mods_list = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, expand=True)

    def toggle_local_mod(name, ptype, active):
        sub = "resource_packs" if ptype == "Resource" else "behavior_packs"
        src_p = os.path.join(GAME if active else DIS, sub, name)
        dst_p = os.path.join(DIS if active else GAME, sub, name)
        try:
            os.makedirs(os.path.dirname(dst_p), exist_ok=True)
            if not os.path.exists(src_p):
                notify(f"No se encontró el pack: {name}", "#f59e0b")
                return
            if os.path.exists(dst_p):
                notify(f"Ya existe otro pack llamado {name} en el destino.", "#f59e0b")
                return
            shutil.move(src_p, dst_p)
            refresh_my_mods()
            notify(f"{'⏸ Pausado' if active else '▶ Activado'}: {name}", "#f59e0b" if active else "#10b981")
        except OSError as ex:
            log_event(f"Error cambiando estado del pack {name}: {ex}", is_err=True)
            notify(f"No se pudo cambiar el estado de {name}.", "#ef4444")

    def delete_local_mod(name, ptype, active):
        sub = "resource_packs" if ptype == "Resource" else "behavior_packs"
        pack_path = os.path.join(GAME if active else DIS, sub, name)
        try:
            shutil.rmtree(pack_path)
            refresh_my_mods()
            notify(f"🗑 Eliminado: {name}", "#ef4444")
        except FileNotFoundError:
            notify(f"No se encontró el pack: {name}", "#f59e0b")
        except OSError as ex:
            log_event(f"Error eliminando el pack {name}: {ex}", is_err=True)
            notify(f"No se pudo eliminar {name}.", "#ef4444")

    def refresh_my_mods(_=None):
        mods_list.controls.clear()
        found = 0
        for active, base_d in [(True, GAME), (False, DIS)]:
            for ptype, sub in [("Resource", "resource_packs"), ("Behavior", "behavior_packs")]:
                folder = os.path.join(base_d, sub)
                if not os.path.isdir(folder):
                    continue
                for item in sorted(os.listdir(folder)):
                    if not os.path.isdir(os.path.join(folder, item)):
                        continue
                    found += 1
                    mods_list.controls.append(ft.Container(
                        bgcolor="#0f0f17", border=ft.Border.all(1, "#10b981" if active else "#334155"), border_radius=14, padding=10,
                        content=ft.Row([
                            ft.Icon(ft.Icons.EXTENSION if ptype == "Behavior" else ft.Icons.PALETTE, color="#34d399" if active else "#94a3b8", size=28),
                            ft.Column([
                                ft.Text(item, size=13, weight=ft.FontWeight.BOLD, color="#ffffff"),
                                ft.Text(f"{ptype} • {'ACTIVO' if active else 'PAUSADO'}", size=10, color="#34d399" if active else "#fbbf24")
                            ], expand=True),
                            ft.IconButton(ft.Icons.PAUSE_CIRCLE if active else ft.Icons.PLAY_CIRCLE, icon_color="#f59e0b" if active else "#10b981", on_click=lambda e, n=item, t=ptype, a=active: toggle_local_mod(n, t, a)),
                            ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_color="#ef4444", on_click=lambda e, n=item, t=ptype, a=active: delete_local_mod(n, t, a))
                        ])
                    ))
        if found == 0:
            mods_list.controls.append(ft.Text("Sin mods aún. Usa '📂 Buscar .mcpack / .mcaddon' o explora CurseForge.", color="#94a3b8", size=12))
        page.update()

    dl_list = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, expand=True)

    def refresh_dl_tab():
        dl_list.controls.clear()
        dl_list.controls.append(ft.Text("⏳ DESCARGAS PENDIENTES", size=12, weight=ft.FontWeight.BOLD, color="#fbbf24"))
        with dl_state_lock:
            pending_items = list(dl_pending)
            recent_items = list(dl_recent[:20])
        if not pending_items:
            dl_list.controls.append(ft.Text("Sin descargas en cola", size=11, color="#64748b"))
        for it in pending_items:
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Row([ft.ProgressRing(width=18, height=18, color="#f97316"), ft.Text(f"Descargando: {it['title']}", color="#ffffff", size=12)])))
        dl_list.controls.append(ft.Divider(color="#1e1e2e"))
        dl_list.controls.append(ft.Text("✅ DESCARGAS RECIENTES", size=12, weight=ft.FontWeight.BOLD, color="#34d399"))
        if not recent_items:
            dl_list.controls.append(ft.Text("Sin descargas recientes", size=11, color="#64748b"))
        for it in recent_items:
            fp = it.get("path", "")
            btns = [
                ft.FilledButton("⚡ Auto", bgcolor="#10b981", color="#000000", on_click=lambda e, p=fp: install_recent_pack(p)),
                ft.FilledButton("🎮 Abrir MC", bgcolor="#3b82f6", color="#ffffff", on_click=lambda e, p=fp: open_with_minecraft(p))
            ] if (fp and os.path.isfile(fp)) else []
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Column([ft.Text(it["title"], size=13, weight=ft.FontWeight.BOLD, color="#ffffff"), ft.Text(it["status"], size=11, color="#34d399"), ft.Row(btns, spacing=8) if btns else ft.Container()], spacing=6)))
        page.update()

    def apply_chunks(ch):
        try:
            opt = os.path.join(GAME, "minecraftpe", "options.txt")
            os.makedirs(os.path.dirname(opt), exist_ok=True)
            lines = open(opt, "r", errors="ignore").readlines() if os.path.isfile(opt) else []
            out = [f"gfx_viewdistance:{ch*16}\n" if line.startswith("gfx_viewdistance:") else line for line in lines]
            if not any(line.startswith("gfx_viewdistance:") for line in out):
                out.append(f"gfx_viewdistance:{ch*16}\n")
            open(opt, "w").writelines(out)
            notify(f"🔭 Renderizado desbloqueado a {ch} chunks", "#38bdf8")
        except Exception as ex:
            log_event(f"Error editando chunks: {ex}", is_err=True)
            notify("Sin permiso en Android/data (requiere acceso)", "#ef4444")

    def boost_fps(_=None):
        try:
            opt = os.path.join(GAME, "minecraftpe", "options.txt")
            os.makedirs(os.path.dirname(opt), exist_ok=True)
            lines = open(opt, "r", errors="ignore").readlines() if os.path.isfile(opt) else []
            tw = {"gfx_viewdistance:": "gfx_viewdistance:128\n", "gfx_particleviewdistance:": "gfx_particleviewdistance:32\n", "gfx_vsync:": "gfx_vsync:0\n"}
            out = [next((v for k, v in tw.items() if line.startswith(k)), line) for line in lines]
            for k, v in tw.items():
                if not any(line.startswith(k) for line in out):
                    out.append(v)
            open(opt, "w").writelines(out)
            notify("🚀 options.txt optimizado a 60 FPS", "#06b6d4")
        except Exception as ex:
            log_event(f"Error boost FPS: {ex}", is_err=True)
            notify("Sin permiso en Android/data", "#ef4444")

    def backup_worlds(_=None):
        wdir = os.path.join(GAME, "minecraftWorlds")
        if not os.path.isdir(wdir):
            log_event("minecraftWorlds no accesible", is_err=True)
            notify("No se encontraron mundos", "#f59e0b")
            return
        backup_base = os.path.join(WBKP, f"Mundos_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}")
        suffix = 1
        while os.path.exists(f"{backup_base}.zip"):
            backup_base = os.path.join(WBKP, f"Mundos_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{suffix}")
            suffix += 1
        try:
            backup_path = shutil.make_archive(backup_base, "zip", wdir)
            notify(f"💾 Respaldo guardado: {os.path.basename(backup_path)}", "#10b981")
        except OSError as ex:
            log_event(f"Error creando respaldo de mundos: {ex}", is_err=True)
            notify("No se pudo crear el respaldo de mundos.", "#ef4444")

    def export_share_pack(_=None):
        tmp = tempfile.mkdtemp(prefix="_tmp_share_", dir=BASE)
        try:
            pack_files = []
            for sub, prefix in (("resource_packs", "RP"), ("behavior_packs", "BP")):
                source_dir = os.path.join(GAME, sub)
                if not os.path.isdir(source_dir):
                    continue
                for pack_name in sorted(os.listdir(source_dir)):
                    pack_dir = os.path.join(source_dir, pack_name)
                    if not os.path.isdir(pack_dir):
                        continue
                    pack_path = os.path.join(tmp, f"{prefix}_{pack_name}.mcpack")
                    with zipfile.ZipFile(pack_path, "w", zipfile.ZIP_DEFLATED) as pack_zip:
                        for current_dir, _, files in os.walk(pack_dir):
                            for filename in files:
                                file_path = os.path.join(current_dir, filename)
                                arcname = os.path.relpath(file_path, pack_dir)
                                pack_zip.write(file_path, arcname)
                    pack_files.append(pack_path)

            if not pack_files:
                notify("Sin mods activos", "#f59e0b")
                return

            final_mc = os.path.join(BASE, "Mi_Pack_Android.mcaddon")
            temp_addon = os.path.join(tmp, "Mi_Pack_Android.mcaddon")
            with zipfile.ZipFile(temp_addon, "w", zipfile.ZIP_DEFLATED) as addon_zip:
                for pack_path in pack_files:
                    addon_zip.write(pack_path, os.path.basename(pack_path))
            os.replace(temp_addon, final_mc)
            open_with_minecraft(final_mc)
        except (OSError, zipfile.BadZipFile) as ex:
            log_event(f"Error exportando el pack para compartir: {ex}", is_err=True)
            notify("No se pudo exportar el pack.", "#ef4444")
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
                with open(LOG_FILE, "w", encoding="utf-8"):
                    pass
            except OSError as ex:
                log_event(f"Error limpiando el registro: {ex}", is_err=True)
                notify("No se pudieron limpiar los logs.", "#ef4444")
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

    tools_view = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True, controls=[
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("🔭 Desbloquear Chunks en Android", size=14, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Row([ft.FilledButton(f"{c} Chunks", bgcolor="#06b6d4", color="#000000", on_click=lambda e, ch=c: apply_chunks(ch)) for c in (12, 16, 24, 32)], wrap=True, spacing=6)
        ])),
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("⚡ Rendimiento y Diagnóstico", size=14, weight=ft.FontWeight.BOLD, color="#f97316"),
            ft.FilledButton("🚀 Boost 60 FPS (options.txt)", bgcolor="#06b6d4", color="#000000", width=340, on_click=boost_fps),
            ft.FilledButton("💾 Respaldar Todos los Mundos", bgcolor="#2563eb", color="#ffffff", width=340, on_click=backup_worlds),
            ft.FilledButton("📤 Exportar Pack .mcaddon", bgcolor="#10b981", color="#000000", width=340, on_click=export_share_pack),
            ft.FilledButton(f"🐛 Ver y Copiar Logs ({len(BOOT_ERRORS)} avisos)", bgcolor="#ef4444" if BOOT_ERRORS else "#334155", color="#ffffff", width=340, on_click=open_logs_dialog),
        ], spacing=8))
    ])

    def toggle_tutorial_banner(_=None):
        tutorial_banner.visible = not tutorial_banner.visible
        page.update()

    tab0_view = ft.Column([tutorial_banner, ft.Row([search_box, ft.IconButton(ft.Icons.SEARCH, icon_color="#f97316", on_click=search_cf)]), store_list], expand=True)
    tab1_view = ft.Column([ft.Row([ft.FilledButton("📂 Buscar .mcpack / .mcaddon", bgcolor="#10b981", color="#000000", expand=True, on_click=open_file_scanner), ft.IconButton(ft.Icons.REFRESH, icon_color="#38bdf8", on_click=refresh_my_mods)]), mods_list], expand=True)
    tab2_view = ft.Column([ft.FilledButton("📂 Importar .mcpack / .mcaddon", bgcolor="#3b82f6", color="#ffffff", width=400, on_click=open_file_scanner), dl_list], expand=True)
    switcher = ft.AnimatedSwitcher(content=tab0_view, transition=ft.AnimatedSwitcherTransition.SCALE, duration=260, reverse_duration=200, expand=True)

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
            ft.IconButton(ft.Icons.VPN_KEY, icon_color="#f97316", tooltip="CF Key", on_click=toggle_tutorial_banner)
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
    page.add(switcher)
    if get_cf_key():
        search_cf()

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

if hasattr(ft, "run"):
    ft.run(main)
else:
    ft.app(target=main)
