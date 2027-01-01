import os, re, json, time, shutil, zipfile, datetime, threading, urllib.request, urllib.parse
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
PUBLIC_DL = "/storage/emulated/0/Download/MC_Studio_Ultra"
GAME = "/storage/emulated/0/Android/data/com.mojang.minecraftpe/files/games/com.mojang"
if not os.path.isdir(GAME) and os.path.isdir("/storage/emulated/0/games/com.mojang"):
    GAME = "/storage/emulated/0/games/com.mojang"

DIS = os.path.join(BASE, "Desactivados")
WBKP = os.path.join(BASE, "Respaldo_Mundos")
for d in [BASE, DIS + "/resource_packs", DIS + "/behavior_packs", WBKP]:
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass

CF_API = "".join(["https://", "api.", "curseforge", ".com/v1"])
CF_CDN = "".join(["https://", "edge.", "forgecdn", ".net/files"])

def load_cf_vault():
    vp = os.path.join(BASE, "cf_keys_vault.json")
    vault = {"active_id": "", "keys": []}
    if os.path.isfile(vp):
        try:
            data = json.loads(open(vp, "r", encoding="utf-8").read())
            if isinstance(data, dict) and isinstance(data.get("keys"), list):
                vault = data
        except Exception:
            pass
    return vault

def save_cf_vault(vault):
    vp = os.path.join(BASE, "cf_keys_vault.json")
    try:
        open(vp, "w", encoding="utf-8").write(json.dumps(vault, ensure_ascii=False, indent=2))
    except Exception:
        pass

def get_cf_key():
    v = load_cf_vault()
    act = next((k["key"] for k in v["keys"] if k["id"] == v.get("active_id")), "")
    return act or (v["keys"][0]["key"] if v["keys"] else "")

def cf_headers():
    return {"User-Agent": "MCStudioUltraAndroid/1.0", "Accept": "application/json", "x-api-key": get_cf_key()}

def install_pack_to_folders(archive_path):
    if not zipfile.is_zipfile(archive_path):
        raise Exception("El archivo no es un .mcpack/.mcaddon válido.")
    rp_dir, bp_dir = os.path.join(GAME, "resource_packs"), os.path.join(GAME, "behavior_packs")
    os.makedirs(rp_dir, exist_ok=True)
    os.makedirs(bp_dir, exist_ok=True)
    tmp_dir = os.path.join(BASE, f"_tmp_ext_{int(time.time()*1000)}")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir, exist_ok=True)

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

    _unpack(archive_path, tmp_dir)
    installed = 0
    for r, _, fs in os.walk(tmp_dir):
        if "manifest.json" in fs:
            mp = os.path.join(r, "manifest.json")
            ptype = "resources"
            try:
                raw = open(mp, "r", encoding="utf-8", errors="ignore").read()
                clean = re.sub(r"/\*.*?\*/|(?<!:)//.*", "", raw, flags=re.S)
                data = json.loads(clean, strict=False)
                if any(m.get("type") in ("data", "script") for m in data.get("modules", [])):
                    ptype = "data"
            except Exception:
                pass
            dst_base = bp_dir if ptype == "data" else rp_dir
            fname = os.path.basename(r)
            if fname.startswith("_tmp_ext_") or fname.endswith("_dir"):
                fname = os.path.splitext(os.path.basename(archive_path))[0] + f"_{installed+1}"
            dst_path = os.path.join(dst_base, fname)
            shutil.rmtree(dst_path, ignore_errors=True)
            shutil.copytree(r, dst_path)
            installed += 1
    shutil.rmtree(tmp_dir, ignore_errors=True)
    if installed == 0:
        raise Exception("No se encontró manifest.json dentro del paquete.")
    return installed
def main(page: ft.Page):
    page.title = "MC Studio Ultra — Android"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#050508"
    page.padding = 12
    lang = SYS_LANG
    dl_pending, dl_recent = [], []

    def tr(k):
        return I18N.get(lang, I18N["es"]).get(k, k)

    def notify(msg, color="#10b981"):
        sb = ft.SnackBar(ft.Text(msg, color="#ffffff", weight=ft.FontWeight.BOLD), bgcolor=color)
        if hasattr(page, "open"):
            page.open(sb)
        else:
            page.snack_bar = sb
            sb.open = True
            page.update()

    def open_with_minecraft(file_path):
        if not os.path.isfile(file_path):
            notify("Archivo no encontrado", "#ef4444")
            return
        target_p = file_path
        try:
            os.makedirs(PUBLIC_DL, exist_ok=True)
            pub_copy = os.path.join(PUBLIC_DL, os.path.basename(file_path))
            shutil.copy2(file_path, pub_copy)
            target_p = pub_copy
        except Exception:
            pass
        try:
            page.launch_url(f"file://{target_p}")
            notify("🎮 Abriendo paquete con Minecraft...", "#38bdf8")
        except Exception:
            notify(f"Guardado en Download/MC_Studio_Ultra: {os.path.basename(target_p)}", "#f59e0b")

    def on_file_picked(e: ft.FilePickerResultEvent):
        if not e.files:
            return
        for f in e.files:
            if not f.path:
                continue
            dst_copy = os.path.join(BASE, os.path.basename(f.path))
            if os.path.abspath(f.path) != os.path.abspath(dst_copy):
                shutil.copy2(f.path, dst_copy)
            try:
                cnt = install_pack_to_folders(dst_copy)
                dl_recent.insert(0, {"title": os.path.basename(dst_copy), "path": dst_copy, "status": f"✅ {cnt} pack(s) instalados"})
                refresh_my_mods()
                refresh_dl_tab()
                notify(f"✅ Instalado en carpetas ({cnt} pack/s)", "#10b981")
            except Exception:
                dl_recent.insert(0, {"title": os.path.basename(dst_copy), "path": dst_copy, "status": "🎮 Listo para abrir en MC"})
                refresh_dl_tab()
                open_with_minecraft(dst_copy)

    file_picker = ft.FilePicker(on_result=on_file_picked)
    page.overlay.append(file_picker)

    def pick_local_mod(_=None):
        file_picker.pick_files(allow_multiple=True, allowed_extensions=["mcpack", "mcaddon", "zip"])

    store_list = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True)
    search_box = ft.TextField(hint_text=tr("search"), bgcolor="#12121c", border_color="#f97316", border_radius=14, expand=True)

    def start_download(mod_item, open_in_mc=False):
        dl_pending.append({"title": mod_item["title"], "mode": "Minecraft" if open_in_mc else "Auto"})
        refresh_dl_tab()
        notify(f"⬇ Descargando {mod_item['title']}...", "#f97316")

        def _worker():
            try:
                fls = json.loads(urllib.request.urlopen(urllib.request.Request(f"{CF_API}/mods/{mod_item['id']}/files?pageSize=8", headers=cf_headers()), timeout=12).read().decode()).get("data", [])
                if not fls:
                    raise Exception("Sin archivos disponibles.")
                tg = next((x for x in fls if x.get("fileName", "").lower().endswith((".mcaddon", ".mcpack", ".zip"))), fls[0])
                fn = tg["fileName"]
                url = tg.get("downloadUrl") or f"{CF_CDN}/{str(tg['id'])[:4]}/{int(str(tg['id'])[4:])}/{urllib.parse.quote(fn)}"
                out_file = os.path.join(BASE, fn)
                req = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30)
                with open(out_file, "wb") as fp:
                    shutil.copyfileobj(req, fp)
                if dl_pending:
                    dl_pending.pop(0)
                if open_in_mc:
                    dl_recent.insert(0, {"title": mod_item["title"], "path": out_file, "status": "🎮 Listo para abrir en MC"})
                    refresh_dl_tab()
                    open_with_minecraft(out_file)
                else:
                    cnt = install_pack_to_folders(out_file)
                    dl_recent.insert(0, {"title": mod_item["title"], "path": out_file, "status": f"✅ Instalado ({cnt} pack/s)"})
                    refresh_my_mods()
                    refresh_dl_tab()
                    notify(f"✅ Instalado: {mod_item['title']}", "#10b981")
            except Exception as ex:
                if dl_pending:
                    dl_pending.pop(0)
                dl_recent.insert(0, {"title": mod_item["title"], "path": "", "status": f"❌ Error: {str(ex)[:30]}"})
                refresh_dl_tab()
                notify(f"❌ Error: {str(ex)[:45]}", "#ef4444")

        threading.Thread(target=_worker, daemon=True).start()

    def search_cf(_=None):
        if not get_cf_key():
            open_tutorial_dialog()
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
                        bgcolor="#0f0f17", border=ft.border.all(1, "#1e1e2e"), border_radius=16, padding=12,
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
                                ft.ElevatedButton(tr("auto_inst"), bgcolor="#10b981", color="#000000", expand=True, on_click=lambda e, it=item: start_download(it, False)),
                                ft.ElevatedButton(tr("open_mc"), bgcolor="#3b82f6", color="#ffffff", expand=True, on_click=lambda e, it=item: start_download(it, True))
                            ], spacing=8)
                        ], spacing=8)
                    ))
            except Exception as ex:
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
        os.makedirs(os.path.dirname(dst_p), exist_ok=True)
        if os.path.exists(src_p):
            shutil.move(src_p, dst_p)
            refresh_my_mods()
            notify(f"{'⏸ Pausado' if active else '▶ Activado'}: {name}", "#f59e0b" if active else "#10b981")

    def delete_local_mod(name, ptype, active):
        sub = "resource_packs" if ptype == "Resource" else "behavior_packs"
        shutil.rmtree(os.path.join(GAME if active else DIS, sub, name), ignore_errors=True)
        refresh_my_mods()
        notify(f"🗑 Eliminado: {name}", "#ef4444")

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
                        bgcolor="#0f0f17", border=ft.border.all(1, "#10b981" if active else "#334155"), border_radius=14, padding=10,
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
            mods_list.controls.append(ft.Text("Sin mods aún. Usa '📂 Abrir archivo' o explora CurseForge.", color="#94a3b8", size=12))
        page.update()

    dl_list = ft.Column(spacing=8, scroll=ft.ScrollMode.ADAPTIVE, expand=True)

    def refresh_dl_tab():
        dl_list.controls.clear()
        dl_list.controls.append(ft.Text("⏳ DESCARGAS PENDIENTES", size=12, weight=ft.FontWeight.BOLD, color="#fbbf24"))
        if not dl_pending:
            dl_list.controls.append(ft.Text("Sin descargas en cola", size=11, color="#64748b"))
        for it in dl_pending:
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Row([ft.ProgressRing(width=18, height=18, color="#f97316"), ft.Text(f"Descargando: {it['title']}", color="#ffffff", size=12)])))
        dl_list.controls.append(ft.Divider(color="#1e1e2e"))
        dl_list.controls.append(ft.Text("✅ DESCARGAS RECIENTES", size=12, weight=ft.FontWeight.BOLD, color="#34d399"))
        if not dl_recent:
            dl_list.controls.append(ft.Text("Sin descargas recientes", size=11, color="#64748b"))
        for it in dl_recent[:20]:
            fp = it.get("path", "")
            btns = [
                ft.ElevatedButton("⚡ Auto", bgcolor="#10b981", color="#000000", on_click=lambda e, p=fp: (install_pack_to_folders(p), refresh_my_mods(), notify("Instalado", "#10b981"))),
                ft.ElevatedButton("🎮 Abrir MC", bgcolor="#3b82f6", color="#ffffff", on_click=lambda e, p=fp: open_with_minecraft(p))
            ] if (fp and os.path.isfile(fp)) else []
            dl_list.controls.append(ft.Container(bgcolor="#11111a", border_radius=12, padding=10, content=ft.Column([ft.Text(it["title"], size=13, weight=ft.FontWeight.BOLD, color="#ffffff"), ft.Text(it["status"], size=11, color="#34d399"), ft.Row(btns, spacing=8) if btns else ft.Container()], spacing=6)))
        page.update()

    def apply_chunks(ch):
        opt = os.path.join(GAME, "minecraftpe", "options.txt")
        os.makedirs(os.path.dirname(opt), exist_ok=True)
        lines = open(opt, "r", errors="ignore").readlines() if os.path.isfile(opt) else []
        out = [f"gfx_viewdistance:{ch*16}\n" if l.startswith("gfx_viewdistance:") else l for l in lines]
        if not any(l.startswith("gfx_viewdistance:") for l in out):
            out.append(f"gfx_viewdistance:{ch*16}\n")
        open(opt, "w").writelines(out)
        notify(f"🔭 Renderizado desbloqueado a {ch} chunks", "#38bdf8")

    def boost_fps(_=None):
        opt = os.path.join(GAME, "minecraftpe", "options.txt")
        os.makedirs(os.path.dirname(opt), exist_ok=True)
        lines = open(opt, "r", errors="ignore").readlines() if os.path.isfile(opt) else []
        tw = {"gfx_viewdistance:": "gfx_viewdistance:128\n", "gfx_particleviewdistance:": "gfx_particleviewdistance:32\n", "gfx_vsync:": "gfx_vsync:0\n"}
        out = [next((v for k, v in tw.items() if l.startswith(k)), l) for l in lines]
        for k, v in tw.items():
            if not any(l.startswith(k) for l in out):
                out.append(v)
        open(opt, "w").writelines(out)
        notify("🚀 options.txt optimizado a 60 FPS", "#06b6d4")

    def backup_worlds(_=None):
        wdir = os.path.join(GAME, "minecraftWorlds")
        if not os.path.isdir(wdir):
            notify("No se encontraron mundos", "#f59e0b")
            return
        shutil.make_archive(os.path.join(WBKP, f"Mundos_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}"), "zip", wdir)
        notify("💾 Respaldo guardado", "#10b981")

    def export_share_pack(_=None):
        tmp = os.path.join(BASE, "_tmp_share")
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp, exist_ok=True)
        cnt = 0
        for sub in ("resource_packs", "behavior_packs"):
            sp = os.path.join(GAME, sub)
            if os.path.isdir(sp):
                for m in os.listdir(sp):
                    shutil.copytree(os.path.join(sp, m), os.path.join(tmp, f"{sub[:2]}_{m}"), dirs_exist_ok=True)
                    cnt += 1
        if cnt == 0:
            shutil.rmtree(tmp, ignore_errors=True)
            notify("Sin mods activos", "#f59e0b")
            return
        out_p = os.path.join(BASE, "Mi_Pack_Android")
        shutil.make_archive(out_p, "zip", tmp)
        final_mc = out_p + ".mcaddon"
        if os.path.exists(final_mc):
            os.remove(final_mc)
        shutil.move(out_p + ".zip", final_mc)
        shutil.rmtree(tmp, ignore_errors=True)
        open_with_minecraft(final_mc)

    tools_view = ft.Column(spacing=10, scroll=ft.ScrollMode.ADAPTIVE, expand=True, controls=[
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("🔭 Desbloquear Chunks en Android", size=14, weight=ft.FontWeight.BOLD, color="#38bdf8"),
            ft.Row([ft.ElevatedButton(f"{c} Chunks", bgcolor="#06b6d4", color="#000000", on_click=lambda e, ch=c: apply_chunks(ch)) for c in (12, 16, 24, 32)], wrap=True, spacing=6)
        ])),
        ft.Container(bgcolor="#0f0f17", border_radius=16, padding=14, content=ft.Column([
            ft.Text("⚡ Rendimiento y Respaldos", size=14, weight=ft.FontWeight.BOLD, color="#f97316"),
            ft.ElevatedButton("🚀 Boost 60 FPS (options.txt)", bgcolor="#06b6d4", color="#000000", width=340, on_click=boost_fps),
            ft.ElevatedButton("💾 Respaldar Todos los Mundos", bgcolor="#2563eb", color="#ffffff", width=340, on_click=backup_worlds),
            ft.ElevatedButton("📤 Exportar Pack .mcaddon", bgcolor="#10b981", color="#000000", width=340, on_click=export_share_pack),
        ], spacing=8))
    ])

    def open_tutorial_dialog(_=None):
        key_in = ft.TextField(hint_text=tr("key_ph"), bgcolor="#181828", border_color="#38bdf8", password=True, can_reveal_password=True)

        def save_k(e):
            kv = (key_in.value or "").strip()
            if len(kv) < 12:
                notify("API Key inválida", "#ef4444")
                return
            v = load_cf_vault()
            nid = f"k_{int(time.time()*1000)}"
            v["keys"].append({"id": nid, "name": "Key Android", "key": kv})
            v["active_id"] = nid
            save_cf_vault(v)
            if hasattr(page, "close"):
                page.close(dlg)
            else:
                dlg.open = False
                page.update()
            notify("✅ API Key guardada", "#10b981")
            search_cf()

        dlg = ft.AlertDialog(
            modal=True,
            bgcolor="#11111a",
            title=ft.Text(tr("tut_title"), color="#38bdf8", weight=ft.FontWeight.BOLD),
            content=ft.Column([ft.Text(tr("tut_sub"), size=12, color="#e2e8f0"), key_in], tight=True, spacing=10),
            actions=[
                ft.TextButton("🌐 CurseForge Console", on_click=lambda e: page.launch_url("https://curseforge.com")),
                ft.ElevatedButton(tr("tut_btn"), bgcolor="#10b981", color="#000000", on_click=save_k)
            ]
        )
        if hasattr(page, "open"):
            page.open(dlg)
        else:
            page.dialog = dlg
            dlg.open = True
            page.update()

    tab0_view = ft.Column([ft.Row([search_box, ft.IconButton(ft.Icons.SEARCH, icon_color="#f97316", on_click=search_cf)]), store_list], expand=True)
    tab1_view = ft.Column([ft.Row([ft.ElevatedButton("📂 Abrir archivo (.mcpack / .mcaddon)", bgcolor="#10b981", color="#000000", expand=True, on_click=pick_local_mod), ft.IconButton(ft.Icons.REFRESH, icon_color="#38bdf8", on_click=refresh_my_mods)]), mods_list], expand=True)
    tab2_view = ft.Column([ft.ElevatedButton("📂 Importar .mcpack / .mcaddon", bgcolor="#3b82f6", color="#ffffff", width=400, on_click=pick_local_mod), dl_list], expand=True)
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
        actions=[ft.IconButton(ft.Icons.VPN_KEY, icon_color="#f97316", on_click=open_tutorial_dialog)]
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
    if not get_cf_key():
        open_tutorial_dialog()
    else:
        search_cf()

if hasattr(ft, "run"):
    ft.run(main)
else:
    ft.app(target=main)
